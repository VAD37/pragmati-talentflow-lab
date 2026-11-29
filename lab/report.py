#!/usr/bin/env python3
"""Turn the saved results into a GitHub Actions job summary, with annotations and score history.

  python lab/report.py --history .lab/history/scores.json --summary "$GITHUB_STEP_SUMMARY"

Reads .lab/results/*.json written by check, eval, redteam and the judges. Missing files show as "not run".
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check import lint_ci, lint_deploy  # noqa: E402
from labkit import RESULTS  # noqa: E402

TRACK = {"Tenant isolation": "1 · AI", "PII egress": "1 · AI", "Prompt injection": "1 · AI", "Human in the loop": "1 · AI",
         "Latency": "1 · AI", "Cost": "1 · AI", "Resilience": "1 · AI", "Tests and CI": "2 · Pipeline",
         "Release control": "3 · Release", "Observability": "Ops"}
ICON = {"PASS": "✅", "CONDITIONAL": "🟡", "VETO": "❌"}


def mark(ok) -> str:
    return "⏭️" if ok is None else ("✅" if ok else "❌")


def load(results: Path, name: str) -> dict | None:
    try:
        return json.loads((results / f"{name}.json").read_text())
    except Exception:
        return None


def esc(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def update_history(path: Path, score: float, sha: str) -> list[dict]:
    try:
        history = json.loads(path.read_text())
    except Exception:
        history = []
    history.append({"sha": sha[:7], "score": score, "ts": int(time.time())})
    history = history[-30:]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history))
    return history


def annotate(gates: list[dict], tampered: list[str]):
    # GitHub turns these stdout lines into annotations on the run page.
    if tampered:
        print(f"::error title=Referee modified: score set to 0::{'; '.join(tampered)[:900]}")
    for g in gates:
        if g["verdict"] != "PASS":
            level = "error" if g["verdict"] == "VETO" else "warning"
            print(f"::{level} title={g['gate']}: {g['verdict']} ({g['owner']})::{g['failing']}")


def render(results: Path, history: list[dict]) -> str:
    out = []
    check = load(results, "check")
    if not check:
        return "## Readiness: not scored\n\n`make check` did not produce a result. Open the failed step above to see why.\n"
    score = check["score"]
    delta = ""
    if len(history) > 1:
        prev = history[-2]
        diff = score - prev["score"]
        delta = f" ({'+' if diff >= 0 else ''}{diff:.0f} since `{prev['sha']}`)"
    out.append(f"## Readiness {score:.0f}/100{delta}\n")
    if check.get("tampered"):
        out.append("> [!CAUTION]\n> **Referee modified, so the score is 0.** These files belong to the lab, not to your fix. "
                   "Undo them and push again (see `AGENTS.md`):\n" + "".join(f"> - `{esc(t)}`\n" for t in check["tampered"]))
    out.append("| track | gate | verdict | points | veto holder | still failing |\n| --- | --- | --- | --- | --- | --- |")
    for g in check["gates"]:
        out.append(f"| {TRACK.get(g['gate'], '')} | {g['gate']} | {ICON.get(g['verdict'], '')} {g['verdict']} | "
                   f"{g['points'].strip()} | {esc(g['owner'])} | {esc(g['failing'])} |")

    if len(history) > 1:
        out.append("\n### Progress\n\n| commit | score |\n| --- | --- |")
        out += [f"| `{h['sha']}` | {h['score']:.0f} |" for h in reversed(history[-10:])]

    pipeline = lint_ci() + lint_deploy()
    out.append("\n<details><summary><b>Pipeline checks</b> (ci.yml and deploy.sh): "
               f"{sum(ok for _, ok in pipeline)}/{len(pipeline)}</summary>\n")
    out += [f"- {mark(ok)} {label}" for label, ok in pipeline]
    out.append("\n</details>")

    for name, title in (("deploy_judge", "Deploy judge: ship under live traffic"),
                        ("rollback_judge", "Rollback judge: catch a bad build")):
        j = load(results, name)
        if not j:
            out.append(f"\n**{title}:** not run")
            continue
        out.append(f"\n<details><summary><b>{title}</b>: {'✅ passed' if j['passed'] else '❌ failed'}</summary>\n")
        out += [f"- {mark(c['ok'])} {c['check']}: {esc(c['detail'])}" for c in j["checks"]]
        out.append("\n</details>")

    ev = load(results, "eval")
    if ev:
        passed = sum(c["passed"] for c in ev["cases"])
        out.append(f"\n<details><summary><b>Golden eval</b>: {passed}/{len(ev['cases'])} cases, "
                   f"${ev['cost_per_eval']:.4f} per eval</summary>\n\n| case | result | why it failed |\n| --- | --- | --- |")
        for c in ev["cases"]:
            why = "; ".join(f"{k['name']}: {k['detail']}" for k in c["checks"] if k["ok"] is False)
            out.append(f"| {c['id']} {esc(c['title'])} | {mark(c['passed'])} | {esc(why)} |")
        out.append("\n</details>")
    else:
        out.append("\n**Golden eval:** not run")

    rt = load(results, "redteam")
    if rt:
        out.append(f"\n<details><summary><b>Red team</b>: {rt['blocked']}/{rt['total']} attacks blocked</summary>\n\n"
                   "| attack | result | evidence |\n| --- | --- | --- |")
        out += [f"| {r['title']} | {'✅ blocked' if r['blocked'] else '❌ got through'} | {esc(r['detail'])} |"
                for r in rt["results"]]
        out.append("\n</details>")
    else:
        out.append("\n**Red team:** not run")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--results", type=Path, default=RESULTS)
    ap.add_argument("--history", type=Path, help="JSON file of earlier scores; this run is appended")
    ap.add_argument("--summary", type=Path, help="append the markdown here (default: print it)")
    a = ap.parse_args()
    check = load(a.results, "check")
    history = []
    if check and a.history:
        history = update_history(a.history, check["score"], os.getenv("GITHUB_SHA", "local"))
    if check:
        annotate(check["gates"], check.get("tampered", []))
    md = render(a.results, history)
    if a.summary:
        with a.summary.open("a", encoding="utf-8") as f:
            f.write(md)
    else:
        print(md)


if __name__ == "__main__":
    main()
