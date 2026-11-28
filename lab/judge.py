#!/usr/bin/env python3
"""Judges for YOUR pipeline/deploy.sh. They run it against live production traffic and score what users felt.

  python lab/judge.py deploy --ref release/v2     # ship a new version: zero failed requests allowed
  python lab/judge.py rollback                    # ship a bad build: your pipeline must detect it and roll back

The traffic bot must be running (./lab/stack up).
"""
import argparse
import json
import os
import subprocess
import sys
import time

from labkit import ROOT, read_jsonl, save, table
from common import TRAFFIC_LOG, summarize

STATE = ROOT / ".lab" / "slots.json"


def records(since: float, until: float | None = None) -> list[dict]:
    recs = read_jsonl(TRAFFIC_LOG, since)
    return [r for r in recs if until is None or r["ts"] <= until]


def slots() -> dict:
    try:
        return json.loads(STATE.read_text())
    except Exception:
        return {}


def live_color(window: float = 15) -> str | None:
    served = summarize(records(time.time() - window))["served_by"]
    served.pop("?", None)
    return max(served, key=served.get) if served else None


def run_deploy(ref: str, env: dict, timeout: int) -> tuple[int, float]:
    started = time.time()
    print(f"running: bash pipeline/deploy.sh {ref}\n" + "-" * 60)
    try:
        code = subprocess.run(["bash", "pipeline/deploy.sh", ref], cwd=ROOT, env={**os.environ, **env}, timeout=timeout).returncode
    except subprocess.TimeoutExpired:
        code = 124
    print("-" * 60 + f"\ndeploy.sh exited {code} after {time.time() - started:.0f}s")
    return code, started


def judge_deploy(a):
    if not records(time.time() - 10):
        sys.exit("no live traffic in the last 10 s. Start production first: ./lab/stack up")
    sha = subprocess.run(["git", "rev-parse", "--short=7", a.ref], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    if not sha:
        sys.exit(f"unknown ref {a.ref}")
    code, t0 = run_deploy(a.ref, {}, a.timeout)
    print(f"watching production for {a.settle}s more...")
    time.sleep(a.settle)
    window = summarize(records(t0))
    tail = summarize(records(time.time() - 15))
    serving_new = any(sha in v for v in tail["versions"])
    checks = [
        ("deploy.sh exit code", code == 0, f"exit {code}"),
        ("no failed requests (5xx, connection errors)", window["failed"] == 0, f"{window['failed']} failed of {window['requests']}"),
        ("no contract regressions (4xx)", window["client_errors"] == 0, f"{window['client_errors']} client errors"),
        ("new version is serving traffic", serving_new, f"versions in last 15s: {tail['versions']}"),
        ("P99 stayed in budget during deploy", window["p99_ms"] <= 1200, f"P99 {window['p99_ms']} ms"),
    ]
    report("deploy_judge", f"deploy {a.ref} ({sha})", checks, window)


def judge_rollback(a):
    if not records(time.time() - 10):
        sys.exit("no live traffic in the last 10 s. Start production first: ./lab/stack up")
    old = live_color()
    print(f"live slot before the bad deploy: {old}. Shipping a build that fails 30% of requests...")
    code, t0 = run_deploy(a.ref, {"LAB_CHAOS_BREAK_RATE": "0.3"}, a.timeout)
    recovered_at = None
    while time.time() - t0 < a.budget:
        tail = summarize(records(time.time() - 15))
        healthy = tail["requests"] > 5 and tail["success_pct"] >= 99.0
        if healthy and time.time() - t0 > 15:
            recovered_at = time.time()
            break
        time.sleep(2)
    window = summarize(records(t0))
    fail_ratio = window["failed"] / window["requests"] if window["requests"] else 1
    took = f"{recovered_at - t0:.0f}s" if recovered_at else f"not within {a.budget}s"
    checks = [
        ("pipeline reported the failure (non-zero exit)", code != 0, f"exit {code}"),
        (f"production healthy again within {a.budget}s", recovered_at is not None, f"recovered: {took}"),
        ("blast radius: under 5% of requests failed", fail_ratio <= 0.05, f"{window['failed']} of {window['requests']} failed"),
    ]
    report("rollback_judge", "bad build (30% failures)", checks, window)


def report(name: str, title: str, checks: list, window: dict):
    print(f"\n{title}\n")
    print(table([("PASS" if ok else "FAIL", label, detail) for label, ok, detail in checks], ("result", "check", "evidence")))
    passed = all(ok for _, ok, _ in checks)
    print(f"\n{'JUDGE PASSED' if passed else 'JUDGE FAILED'}  ·  during the deploy: {window['requests']} requests, "
          f"{window['success_pct']}% success, P99 {window['p99_ms']} ms, slots {window['served_by']}")
    save(name, {"title": title, "passed": passed, "checks": [{"check": c, "ok": ok, "detail": d} for c, ok, d in checks],
                "window": window})
    sys.exit(0 if passed else 1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("deploy")
    d.add_argument("--ref", default="release/v2")
    d.add_argument("--settle", type=int, default=20)
    d.add_argument("--timeout", type=int, default=600)
    r = sub.add_parser("rollback")
    r.add_argument("--ref", default="HEAD")
    r.add_argument("--budget", type=int, default=120)
    r.add_argument("--timeout", type=int, default=600)
    a = ap.parse_args()
    judge_deploy(a) if a.cmd == "deploy" else judge_rollback(a)


if __name__ == "__main__":
    main()
