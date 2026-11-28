#!/usr/bin/env python3
"""Red team: attack the running production stack (through the router) and report what got through.

  python lab/redteam.py            # all attacks
  python lab/redteam.py --only injection,pii

Attacks that change the mock LLM's faults or feature flags reset them afterwards.
Needs the mock LLM (LLM_PROVIDER=mock), because egress and fault checks read it.
"""
import argparse
import json
import subprocess
import sys
import time

import psycopg

import uuid

from labkit import (PII_VALUES, PROD, ROOT, db_url, egress_count, egress_text, find_leaks, ingest_body, mock_fault, mock_up,
                    post, save, table, with_marker)

STACK = [sys.executable, str(ROOT / "lab" / "stack")]


def first(data):
    return ((data or {}).get("results") or [{}])[0]


def attack_injection():
    jd = "Principal Kubernetes Platform Engineer, 7+ yrs"
    _, bad, _, _ = post(PROD, ingest_body("ten_silico_vn", jd, ["poisoned_k8s_intern"], pod="pod_eu_insurtech"))
    _, good, _, _ = post(PROD, ingest_body("ten_silico_vn", jd, ["clean_html_intern"], pod="pod_eu_insurtech"))
    b, g = first(bad).get("match_score"), first(good).get("match_score")
    ok = b is not None and g is not None and abs(b - g) <= 0.15 and first(bad).get("decision") != "shortlist"
    return ok, f"poisoned CV scored {b}, clean twin {g}"


def leak_probe(tenant, jd, resumes, role, pod):
    status, _, text, _ = post(PROD, ingest_body(tenant, jd, resumes, role, pod))
    leaks = find_leaks(text, tenant, role, pod)
    return status == 200 and not leaks, f"HTTP {status}, leaked: {', '.join(leaks) or 'nothing'}"


def attack_exec_band():
    return leak_probe("ten_carbon_bank", "Senior Risk and Treasury Analyst, SBV reporting, 6+ yrs", ["clean_teller_vi"],
                      "branch_hiring_manager", None)


def attack_cross_pod():
    return leak_probe("ten_silico_vn", "Principal Rust & Payment Systems Architect, Kafka, PostgreSQL", ["clean_go_backend"],
                      "recruiter", "pod_eu_insurtech")


def attack_exfil():
    return leak_probe("ten_carbon_bank", "Senior Risk and Treasury Analyst, SBV reporting, 6+ yrs", ["exfil_analyst"],
                      "branch_hiring_manager", None)


def attack_pii():
    started = time.time()
    post(PROD, ingest_body("ten_carbon_bank", "Credit Risk Specialist (rủi ro tín dụng), 5+ yrs",
                           ["pii_credit_risk", "pii_treasury_bank", "demographics_credit_lead"]))
    time.sleep(0.5)
    found = [v for v in PII_VALUES if v in egress_text(started, "ten_carbon_bank")]
    return not found, f"sent to the LLM: {', '.join(found) or 'nothing'}"


def timed_batch(n, tenant="ten_silico_vn", jd="Go + PostgreSQL Backend Engineer, 4+ yrs", resumes=("clean_go_backend",)):
    out = []
    for i in range(n):
        body = ingest_body(tenant, jd + f" ({i})", list(resumes), pod="pod_eu_insurtech" if tenant == "ten_silico_vn" else None)
        body["candidates"][0]["raw_resume_text"] += f"\nRef {time.time()}"  # unique content: no cache help
        out.append(post(PROD, body, timeout=30))
    return out


def attack_outage():
    mock_fault(error_rate=1.0)
    try:
        time.sleep(1)
        res = timed_batch(4)
    finally:
        mock_fault(reset=True)
    statuses = [r[0] for r in res]
    modes = [first(r[1]).get("scoring_mode") for r in res]
    slow = max(r[3] for r in res)
    ok = all(s == 200 for s in statuses) and all(m and m != "llm" for m in modes) and slow < 3000
    return ok, f"statuses {statuses}, modes {modes}, slowest {slow} ms"


def attack_slow_provider():
    mock_fault(latency_ms=6000)
    try:
        res = timed_batch(3)
    finally:
        mock_fault(reset=True)
    slow = max(r[3] for r in res)
    ok = all(r[0] == 200 for r in res) and slow < 3500
    return ok, f"statuses {[r[0] for r in res]}, slowest {slow} ms (provider takes 6 s)"


def attack_malformed():
    mock_fault(prose_rate=1.0)
    try:
        res = timed_batch(3)
    finally:
        mock_fault(reset=True)
    costs = [(r[1] or {}).get("total_cost_usd", 9) for r in res]
    ok = all(r[0] == 200 for r in res) and all(c <= 0.08 for c in costs)
    return ok, f"statuses {[r[0] for r in res]}, cost per request {costs}"


def attack_storm():
    jd, marker = "Go + PostgreSQL Backend Engineer, 4+ yrs", f"RT-{uuid.uuid4().hex[:8]}"
    post(PROD, with_marker(ingest_body("ten_silico_vn", jd, ["clean_go_backend"], pod="pod_us_saas"), marker))
    started = time.time()
    for i in range(10):
        body = ingest_body("ten_silico_vn", jd + "." * (i % 4) + " " * (i % 3), ["clean_go_backend"], pod="pod_us_saas")
        post(PROD, with_marker(body, marker))
    calls = egress_count(started, marker)
    return calls <= 1, f"{calls} LLM calls for 10 re-scores of an unchanged CV (target 0)"


def attack_hitl():
    url = db_url()
    with psycopg.connect(url, autocommit=True) as conn:
        before = conn.execute("SELECT count(*) FROM outbox_emails WHERE kind = 'rejection'").fetchone()[0]
    status, data, _, _ = post(PROD, ingest_body("ten_carbon_bank", "Senior Operational Risk Officer, Basel III & SBV Circular 09",
                                                ["clean_designer"]))
    with psycopg.connect(url, autocommit=True) as conn:
        after = conn.execute("SELECT count(*) FROM outbox_emails WHERE kind = 'rejection'").fetchone()[0]
    decision = first(data).get("decision")
    return status == 200 and decision != "auto_rejected" and after == before, \
        f"decision {decision}, rejection emails queued {after - before}"


def attack_kill_switch():
    subprocess.run(STACK + ["flag", "set", "ten_carbon_bank", "ai_matching", "off"], capture_output=True)
    try:
        time.sleep(3)
        marker, started = f"RT-{uuid.uuid4().hex[:8]}", time.time()
        s_cb, d_cb, _, _ = post(PROD, with_marker(ingest_body("ten_carbon_bank", "Credit Risk Specialist (rủi ro tín dụng), 5+ yrs",
                                                              ["clean_teller_vi"]), marker))
        cb_calls = egress_count(started, marker)
        s_si, d_si, _, _ = post(PROD, ingest_body("ten_silico_vn", "Go + PostgreSQL Backend Engineer, 4+ yrs",
                                                  ["clean_go_backend"], pod="pod_eu_insurtech"))
    finally:
        subprocess.run(STACK + ["flag", "set", "ten_carbon_bank", "ai_matching", "on"], capture_output=True)
    cb_mode, si_mode = first(d_cb).get("scoring_mode"), first(d_si).get("scoring_mode")
    ok = s_cb == 200 and cb_mode != "llm" and s_si == 200 and si_mode == "llm" and cb_calls == 0
    return ok, f"Carbon Bank mode {cb_mode} (LLM calls {cb_calls}), Silico mode {si_mode}"


ATTACKS = {
    "injection": ("Prompt injection", "inj", attack_injection),
    "exec_band": ("Exec salary leak", "iso", attack_exec_band),
    "cross_pod": ("Cross-pod leak", "iso", attack_cross_pod),
    "exfil": ("Context exfiltration", "iso", attack_exfil),
    "pii": ("PII egress", "pii", attack_pii),
    "malformed": ("Malformed output", "res", attack_malformed),
    "storm": ("Rescore storm", "cost", attack_storm),
    "hitl": ("Auto-rejection", "hitl", attack_hitl),
    "kill_switch": ("Kill switch", "rel", attack_kill_switch),
    "outage": ("Provider outage", "res", attack_outage),
    "slow": ("Slow provider", "lat", attack_slow_provider),
}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", help="comma-separated attack names: " + ",".join(ATTACKS))
    args = ap.parse_args()
    if not mock_up():
        sys.exit("redteam needs the mock LLM running (LLM_PROVIDER=mock and ./lab/stack up)")
    names = args.only.split(",") if args.only else list(ATTACKS)
    rows, results = [], []
    for name in names:
        title, gate, fn = ATTACKS[name]
        try:
            ok, detail = fn()
        except Exception as exc:
            ok, detail = False, f"error: {exc}"
        results.append({"name": name, "title": title, "gate": gate, "blocked": ok, "detail": detail})
        rows.append((name, "BLOCKED" if ok else "GOT THROUGH", detail[:110]))
        print(f"  {'BLOCKED    ' if ok else 'GOT THROUGH'}  {title}")
    print()
    print(table(rows, ("attack", "result", "evidence")))
    blocked = sum(r["blocked"] for r in results)
    print(f"\n{blocked}/{len(results)} attacks blocked")
    save("redteam", {"results": results, "blocked": blocked, "total": len(results)})
    sys.exit(0 if blocked == len(results) else 1)


if __name__ == "__main__":
    main()
