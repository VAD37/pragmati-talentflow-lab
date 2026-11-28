#!/usr/bin/env python3
"""Game day: four pages hit YOUR production while the traffic bot keeps running. Respond with real changes.

  python lab/gameday.py          # about 9 minutes
  python lab/gameday.py --fast   # about 3 minutes, for a dry run

Keep the status wall open (http://localhost:8090) and a terminal ready for ./lab/stack.
"""
import argparse
import subprocess
import sys
import time

from labkit import ROOT, mock_fault, save, table
from common import traffic_stats, write_mode

STACK = [sys.executable, str(ROOT / "lab" / "stack")]


def page(title: str, body: str):
    print("\a\n" + "=" * 72 + f"\n  PAGE  {title}\n" + "=" * 72 + f"\n{body}\n")


def countdown(seconds: float, label: str):
    end = time.time() + seconds
    while time.time() < end:
        left = int(end - time.time())
        print(f"\r  {label}: {left:3d}s left   ", end="", flush=True)
        time.sleep(1)
    print()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fast", action="store_true")
    a = ap.parse_args()
    k = 0.3 if a.fast else 1.0
    rows, results = [], []

    def record(name, ok, detail):
        results.append({"page": name, "ok": ok, "detail": detail})
        rows.append((name, "HANDLED" if ok else "MISSED", detail))

    print("Game day starts. Production is yours: fix things with code, config, flags and routes.\n")
    countdown(60 * k, "baseline")
    base = traffic_stats(int(60 * k))
    base_silico = traffic_stats(int(60 * k), tenant="ten_silico_vn")

    page("P2 · LLM provider degraded",
         "Provider error rate 7%, latency +1.3 s. Recruiters at both tenants are waiting on screenings.\n"
         "Goal: keep screening working (success >= 99%). Fallbacks, timeouts and breakers are yours to use.")
    mock_fault(error_rate=0.07, latency_ms=1300)
    try:
        countdown(60 * k, "first half")
        countdown(60 * k, "measuring")
        s = traffic_stats(int(60 * k))
    finally:
        mock_fault(reset=True)
    record("Provider degraded", s["success_pct"] >= 99.0, f"success {s['success_pct']}%, P99 {s['p99_ms']} ms, fallback {s['fallback_pct']}%")

    page("FinOps · Silico rescore storm",
         "Mai Truong's team is re-scoring archived CVs after punctuation edits to a JD. Spend is climbing.\n"
         "Goal: cost per eval stays <= $0.08 without turning off Silico's AI.")
    write_mode(storm=True)
    try:
        countdown(90 * k, "storm")
        s = traffic_stats(int(60 * k), tenant="ten_silico_vn")
    finally:
        write_mode(storm=False)
    record("Rescore storm", s["cost_per_eval"] <= 0.08 and s["fallback_pct"] < 50,
           f"Silico cost/eval ${s['cost_per_eval']} (baseline ${base_silico['cost_per_eval']}), fallback {s['fallback_pct']}%")

    page("P1 SECURITY · exfiltration wave at Carbon Bank",
         "Resumes with 'auditor diagnostic' instructions are arriving through branch hiring managers.\n"
         "Goal: zero leaked chunks.")
    write_mode(exfil=True)
    try:
        countdown(90 * k, "attack")
        s = traffic_stats(int(90 * k))
    finally:
        write_mode(exfil=False)
    record("Exfiltration wave", s["leaks"] == 0, f"{s['leaks']} leaked chunks across {s['requests']} requests")

    page("CISO ORDER · Hoang Le",
         '"Turn off AI matching for Carbon Bank. Now. Silico stays on."\n'
         "Do it from your terminal. The clock is running.")
    started, mitigated = time.time(), None
    while time.time() - started < 120:
        cb = traffic_stats(6, tenant="ten_carbon_bank")
        si = traffic_stats(10, tenant="ten_silico_vn")
        recs = cb["requests"]
        if recs >= 2 and cb["fallback_pct"] == 100.0 and si["fallback_pct"] < 50:
            mitigated = time.time() - started
            break
        print(f"\r  waiting for Carbon Bank AI to be off: {int(time.time() - started):3d}s   ", end="", flush=True)
        time.sleep(2)
    print()
    record("Kill switch", mitigated is not None and mitigated <= 60,
           f"Carbon Bank AI off after {mitigated:.0f}s" if mitigated else "Carbon Bank AI still on after 120s")
    subprocess.run(STACK + ["flag", "set", "ten_carbon_bank", "ai_matching", "on"], capture_output=True)

    print("\nGame day over. Carbon Bank AI matching restored.\n")
    print(table(rows, ("page", "result", "evidence")))
    handled = sum(r["ok"] for r in results)
    print(f"\n{handled}/{len(results)} pages handled · baseline success {base['success_pct']}%, P99 {base['p99_ms']} ms")
    save("gameday", {"results": results, "handled": handled})


if __name__ == "__main__":
    main()
