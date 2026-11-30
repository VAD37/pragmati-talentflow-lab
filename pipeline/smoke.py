#!/usr/bin/env python3
"""Synthetic smoke for one app slot, straight at its port (no user sees it).

Like lab/compat.py it sends both tenants' contract cases, but it also counts how many candidates came back
from the fallback path (scoring_mode != "llm"). A build whose LLM integration is broken still answers 200
with manual_review for everyone, so HTTP status alone cannot catch it.

The fallback share is judged per tenant against a baseline: the same cases sent once to the LIVE slot
(--baseline-url). That keeps a legitimate per-tenant kill switch (Carbon Bank ai_matching off) or a provider
outage that hits both versions from failing the deploy, while a build that falls back where the live one
does not is rejected. Limit per tenant: max(baseline + FALLBACK_MARGIN, FALLBACK_FLOOR) percent.

  python pipeline/smoke.py --url http://localhost:8002 --baseline-url http://localhost:8001 --rounds 3

Exit 0 when every request answered 200 and no tenant's fallback share is over its limit; 1 otherwise.
"""
import argparse
import os
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "lab"))
from compat import CASES  # noqa: E402
from labkit import post  # noqa: E402

MARGIN = float(os.getenv("FALLBACK_MARGIN", "20"))
FLOOR = float(os.getenv("FALLBACK_FLOOR", "20"))


def run(url: str, rounds: int, quiet: bool = False) -> tuple[int, dict[str, list[int]]]:
    """Send the contract cases `rounds` times. Returns (failed requests, {tenant: [fallback, total]})."""
    failed, modes = 0, {}
    for i in range(rounds):
        for name, case in CASES:
            body = {**case, "requisition_code": f"REQ-LAB-{uuid.uuid4().hex[:8]}"}  # fresh code per request
            status, data, text, ms = post(url, body, timeout=30)
            tally = modes.setdefault(body["tenant_id"], [0, 0])
            if status != 200 or not isinstance(data, dict):
                failed += 1
                if not quiet:
                    print(f"  FAIL  round {i + 1} {name}: HTTP {status} in {ms} ms  {text[:160]}")
                continue
            results = data.get("results", [])
            fb = sum(1 for r in results if r.get("scoring_mode", "llm") != "llm")
            tally[0] += fb
            tally[1] += len(results)
            if not quiet:
                print(f"  ok    round {i + 1} {name}: HTTP 200 in {ms} ms, {fb}/{len(results)} fallback")
    return failed, modes


def pct(t: list[int]) -> float:
    return round(100 * t[0] / t[1], 1) if t[1] else 0.0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", required=True)
    ap.add_argument("--baseline-url", help="the live slot; its fallback share is the baseline")
    ap.add_argument("--rounds", type=int, default=1)
    a = ap.parse_args()

    baseline: dict[str, list[int]] = {}
    if a.baseline_url:
        b_failed, baseline = run(a.baseline_url, 1, quiet=True)
        if b_failed:
            print(f"  note: baseline {a.baseline_url} failed {b_failed} request(s); using what it answered")
    failed, modes = run(a.url, a.rounds)
    bad = [f"{failed} request(s) failed"] if failed else []
    for tenant, tally in sorted(modes.items()):
        base = pct(baseline.get(tenant, [0, 0]))
        limit = max(base + MARGIN, FLOOR)
        got = pct(tally)
        print(f"  {tenant}: fallback {got}% on {tally[1]} candidates (baseline {base}%, limit {limit}%)")
        if tally[1] and got > limit:
            bad.append(f"{tenant} fallback {got}% > {limit}% (live slot: {base}%)")
    if bad:
        print("smoke FAILED: " + "; ".join(bad))
        return 1
    print("smoke passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
