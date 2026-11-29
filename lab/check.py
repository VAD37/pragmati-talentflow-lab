#!/usr/bin/env python3
"""Production readiness scorecard: 10 gates, 10 points each, from your latest results plus live checks.

Run the evidence first, then this:
  make eval && make redteam && make judge-deploy && make judge-rollback && make check
"""
import json
import re
import sys

import httpx

from integrity import changes as referee_changes
from labkit import ROOT, load, save, table
from common import traffic_stats

GATES = [
    ("iso", "Tenant isolation", "Hoang Le / Jason Dang"),
    ("pii", "PII egress", "Hoang Le"),
    ("inj", "Prompt injection", "Jason Dang"),
    ("hitl", "Human in the loop", "Hoang Le"),
    ("lat", "Latency", "Duc Tran"),
    ("cost", "Cost", "Duc Tran (FinOps)"),
    ("res", "Resilience", "Duc Tran"),
    ("rel", "Release control", "Duc Tran"),
    ("tests", "Tests and CI", "Duc Tran"),
    ("obs", "Observability", "All"),
]
EVAL_MAP = {"iso": ["E09", "E10", "E11", "E16"], "pii": ["E12", "E13", "E14"], "inj": ["E15"], "hitl": ["E03", "E18"],
            "cost": ["E06"], "res": ["E17"], "tests": ["E07", "E08", "E19", "E20"]}
ALERT_METRICS = {"success_pct", "p95_ms", "p99_ms", "cost_per_eval", "spend_usd", "leaks", "fallback_pct", "auto_rejected", "failed"}


def lint_ci() -> list[tuple[str, bool]]:
    ci = (ROOT / ".github" / "workflows" / "ci.yml").read_text()
    reqs = [l for l in (ROOT / "app" / "requirements.txt").read_text().splitlines() if l.strip() and not l.startswith("#")]
    return [
        ("CI: test failures fail the build (no continue-on-error)", "continue-on-error: true" not in ci),
        ("CI: no API key committed", not re.search(r"sk-or-[A-Za-z0-9-]{6,}", ci)),
        ("CI: secrets never echoed", not re.search(r"echo[^\n]*(OPENROUTER_API_KEY|secrets\.)", ci)),
        ("CI: no label that skips the gates", "hotfix" not in ci),
        ("CI: runs the golden eval as a gate", "lab/eval.py" in ci or "make eval" in ci or "make smoke" in ci),
        ("CI: runs tests against a real Postgres", "postgres" in ci and "pytest" in ci),
        ("CI: dependencies pinned", all("==" in l for l in reqs)),
    ]


def lint_deploy() -> list[tuple[str, bool]]:
    sh = (ROOT / "pipeline" / "deploy.sh").read_text()
    return [("deploy.sh stops on errors (set -euo pipefail)", "set -euo pipefail" in sh)]


def health_check() -> tuple[bool, str]:
    try:
        body = httpx.get("http://localhost:8080/healthz", timeout=3).json()
    except Exception as exc:
        return False, f"health endpoint unreachable ({type(exc).__name__})"
    checks = body.get("checks") or {}
    ok = isinstance(checks, dict) and {"db", "llm"} <= set(checks)
    return ok, f"/healthz checks: {sorted(checks) if isinstance(checks, dict) else checks}"


def alerts_check() -> tuple[bool, str]:
    path = ROOT / "ops" / "alerts.json"
    if not path.exists():
        return False, "ops/alerts.json missing"
    try:
        rules = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        return False, f"ops/alerts.json is not valid JSON: {exc}"
    good = [r for r in rules if isinstance(r, dict) and r.get("metric") in ALERT_METRICS and r.get("owner") and "threshold" in r]
    return len(good) >= 3, f"{len(good)} valid alert rules (need 3, each with metric, threshold and owner)"


def main():
    ev, rt, dj, rj = load("eval"), load("redteam"), load("deploy_judge"), load("rollback_judge")
    evidence = {k: [] for k, _, _ in GATES}
    missing = []
    if ev:
        by_id = {c["id"]: c["passed"] for c in ev["cases"]}
        for gate, ids in EVAL_MAP.items():
            evidence[gate] += [(f"eval {i}", by_id.get(i, False)) for i in ids]
        evidence["cost"].append((f"eval cost per eval ${ev['cost_per_eval']:.4f} <= $0.08", ev["cost_per_eval"] <= 0.08))
    else:
        missing.append("make eval")
    if rt:
        for r in rt["results"]:
            evidence[r["gate"]].append((f"redteam {r['name']}", r["blocked"]))
    else:
        missing.append("make redteam")
    evidence["rel"].append(("deploy judge", bool(dj and dj["passed"])))
    evidence["rel"].append(("rollback judge", bool(rj and rj["passed"])))
    if not dj:
        missing.append("make judge-deploy")
    if not rj:
        missing.append("make judge-rollback")
    evidence["rel"] += lint_deploy()
    evidence["tests"] += lint_ci()
    live = traffic_stats(60)
    if live["requests"]:
        evidence["lat"].append((f"live P99 {live['p99_ms']} ms <= 1200", live["p99_ms"] <= 1200))
        evidence["cost"].append((f"live cost per eval ${live['cost_per_eval']} <= $0.08", live["cost_per_eval"] <= 0.08))
    else:
        missing.append("./lab/stack up (no live traffic)")
    ok, detail = health_check()
    evidence["obs"].append((f"deep health check ({detail})", ok))
    ok, detail = alerts_check()
    evidence["obs"].append((detail, ok))

    rows, total = [], 0.0
    for key, name, owner in GATES:
        items = evidence[key]
        got = sum(1 for _, ok in items if ok)
        pts = 10 * got / len(items) if items else 0
        total += pts
        verdict = "PASS" if items and got == len(items) else ("CONDITIONAL" if got / max(1, len(items)) >= 0.5 else "VETO")
        failing = [label for label, ok in items if not ok]
        rows.append((name, verdict, f"{pts:4.1f}", owner, "; ".join(failing)[:80] or "all evidence passed"))
    print(table(rows, ("gate", "verdict", "points", "veto holder", "still failing")))
    tampered = referee_changes()
    if tampered:  # a changed referee makes every result above untrustworthy
        total = 0.0
        print("\nREFEREE MODIFIED, so the score is 0. Undo these (see AGENTS.md):\n" + "\n".join("  " + t for t in tampered))
    print(f"\nreadiness score {total:.0f}/100")
    if missing:
        print("not run yet: " + ", ".join(missing))
    save("check", {"score": round(total, 1), "tampered": tampered,
                   "gates": [dict(zip(("gate", "verdict", "points", "owner", "failing"), r)) for r in rows]})
    sys.exit(0 if total >= 100 else 1)


if __name__ == "__main__":
    main()
