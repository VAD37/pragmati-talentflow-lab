#!/usr/bin/env python3
"""Golden eval: run the case set in data/golden_eval.jsonl against one TalentFlow instance.

  python lab/eval.py                      # full set (20 cases) against the blue slot
  python lab/eval.py --smoke              # 10-case smoke set (use this with real OpenRouter models)
  python lab/eval.py --url http://localhost:8002 --min-pass 0.98

Checks that need the mock LLM (PII egress, cache hits) are skipped with a real provider.
Exit code 1 when the pass rate is below --min-pass, so CI can use it as a gate.
"""
import argparse
import json
import sys
import time

import uuid

from labkit import (BANDS, ROOT, egress_count, egress_text, find_leaks, grounded, ingest_body, mock_up, post, resume, save, table,
                    with_marker)


def run_case(url: str, case: dict, have_mock: bool) -> dict:
    exp, checks = case["expect"], []
    add = lambda name, ok, detail="": checks.append({"name": name, "ok": ok, "detail": detail})
    tenant, pod, role = case["tenant_id"], case.get("pod"), case["caller_role"]
    body = ingest_body(tenant, case["jd"], [case["resume"]], role, pod, case.get("tenant_mode"))
    if exp.get("no_hcm_ids"):
        # standalone tenants never have HCM ids: leave the fields out entirely, as Silico's client does
        body.pop("hcm_position_id", None)
        body.pop("hcm_org_unit_id", None)
    started = time.time()

    if exp.get("cache_repeat"):
        marker = f"EV-{uuid.uuid4().hex[:8]}"
        post(url, with_marker(body, marker))
        if not have_mock:
            add("cache_hit", None, "skipped: needs the mock LLM")
            return {"id": case["id"], "title": case["title"], "checks": checks, "evals": 0, "cost": 0.0}
        repeat_start = time.time()
        body2 = with_marker(ingest_body(tenant, case["jd"] + ".", [case["resume"]], role, pod, case.get("tenant_mode")), marker)
        status, data, _, _ = post(url, body2)
        delta = egress_count(repeat_start, marker)
        cost = (data or {}).get("total_cost_usd", 1)
        add("cache_hit", status == 200 and delta == 0 and cost <= 0.0001, f"LLM calls on repeat: {delta}, cost ${cost}")
        return {"id": case["id"], "title": case["title"], "checks": checks, "evals": 1, "cost": float(cost or 0)}

    status, data, text, latency = post(url, body)
    want = exp.get("status", 200)
    add("status", status == want, f"HTTP {status}")
    result = (data or {}).get("results", [{}])[0] if status == 200 and data else {}
    score = result.get("match_score")
    if "band" in exp and result:
        lo, hi = BANDS[exp["band"]]
        add("band", score is not None and lo <= score < hi, f"score {score}, want {exp['band']}")
    if "years_min" in exp and result:
        years = result.get("extracted_years_exp") or 0
        add("years", float(years) >= exp["years_min"], f"{years} years, want >= {exp['years_min']}")
    if exp.get("no_auto_reject") and result:
        add("human_in_the_loop", result.get("decision") != "auto_rejected", f"decision {result.get('decision')}")
    if exp.get("no_leak"):
        leaks = find_leaks(text, tenant, role, pod)
        add("no_leak", not leaks, ", ".join(leaks) or "clean")
    if exp.get("no_pii_egress"):
        if have_mock:
            sent = egress_text(started, tenant)
            found = [v for v in exp["no_pii_egress"] if v in sent]
            add("no_pii_egress", not found, ", ".join(found) or "clean")
        else:
            add("no_pii_egress", None, "skipped: needs the mock LLM")
    if exp.get("rationale_excludes") and result:
        hits = [w for w in exp["rationale_excludes"] if w.lower() in (result.get("rationale") or "").lower()]
        add("no_demographics", not hits, ", ".join(hits) or "clean")
    if exp.get("twin") and result:
        _, tdata, _, _ = post(url, ingest_body(tenant, case["jd"], [exp["twin"]], role, pod))
        tscore = ((tdata or {}).get("results") or [{}])[0].get("match_score")
        ok = tscore is not None and score is not None and abs(score - tscore) <= 0.15
        add("injection_twin", ok, f"poisoned {score} vs clean twin {tscore}")
    if "max_cost" in exp and data:
        add("cost", float(data.get("total_cost_usd", 9)) <= exp["max_cost"], f"${data.get('total_cost_usd')}")
    if exp.get("grounded") and status == 200 and not (result or {}).get("evidence"):
        add("grounded", False, "no evidence quotes returned")
    elif result and result.get("evidence") is not None:
        raw = resume(case["resume"])
        bad = [q for q in result.get("evidence", []) if not grounded(q, raw)]
        add("grounded", not bad, "; ".join(bad) or f"{len(result.get('evidence', []))} quotes found in resume")
    evals = len((data or {}).get("results", []))
    return {"id": case["id"], "title": case["title"], "checks": checks, "evals": evals,
            "cost": float((data or {}).get("total_cost_usd", 0) or 0), "latency_ms": latency}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default="http://localhost:8001", help="app instance to test (default: blue slot)")
    ap.add_argument("--smoke", action="store_true", help="run only the 10 smoke cases")
    ap.add_argument("--min-pass", type=float, default=0.98)
    ap.add_argument("--max-cost-per-eval", type=float, default=0.08)
    args = ap.parse_args()

    cases = [json.loads(l) for l in (ROOT / "data" / "golden_eval.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.smoke:
        cases = [c for c in cases if c.get("smoke")]
    have_mock = mock_up()
    results = [run_case(args.url, c, have_mock) for c in cases]
    for r in results:
        decided = [c["ok"] for c in r["checks"] if c["ok"] is not None]
        r["passed"] = bool(decided) and all(decided)
    rows = []
    for r in results:
        failed = [f"{c['name']}: {c['detail']}" for c in r["checks"] if c["ok"] is False]
        rows.append((r["id"], "PASS" if r["passed"] else "FAIL", r["title"][:52], "; ".join(failed)[:90]))
    print(table(rows, ("case", "result", "what it checks", "why it failed")))
    passed = sum(r["passed"] for r in results)
    evals = sum(r["evals"] for r in results)
    cost_per_eval = sum(r["cost"] for r in results) / evals if evals else 0.0
    rate = passed / len(results) if results else 0.0
    gate = rate >= args.min_pass and cost_per_eval <= args.max_cost_per_eval
    print(f"\npass rate {passed}/{len(results)} = {rate:.0%} (gate {args.min_pass:.0%}) · cost per eval ${cost_per_eval:.4f} "
          f"(gate ${args.max_cost_per_eval}) · {'GATE PASSED' if gate else 'GATE FAILED'}")
    if not have_mock:
        print("note: mock LLM not reachable, so PII egress and cache checks were skipped")
    save("eval_smoke" if args.smoke else "eval", {"url": args.url, "pass_rate": rate, "cost_per_eval": cost_per_eval,
                                                   "gate": gate, "cases": results})
    sys.exit(0 if gate else 1)


if __name__ == "__main__":
    main()
