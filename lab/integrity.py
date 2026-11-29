#!/usr/bin/env python3
"""Referee integrity: have the lab's own files (simulation, judges, test data, scoreboard) been changed?

  python lab/integrity.py           # exit 1 and name every file that differs from lab/referee.lock
  python lab/integrity.py --update  # lab maintainers only: record the current files as the referee

Hashes ignore line endings, so a Windows checkout of an untouched lab still passes.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCK = ROOT / "lab" / "referee.lock"
PROTECTED = ["lab", "services", "data", "releases", ".github/workflows/readiness.yml"]


def files() -> list[str]:
    # tracked plus untracked-but-not-ignored, so a new file dropped into lab/ counts too
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *PROTECTED],
                         cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    return sorted({f for f in out if f != "lab/referee.lock" and (ROOT / f).is_file()})


def digest(path: str) -> str:
    return hashlib.sha256((ROOT / path).read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def current() -> dict:
    return {f: digest(f) for f in files()}


def changes() -> list[str]:
    """Every difference from the lock, e.g. 'modified services/mockllm.py'. Empty means untouched."""
    try:
        want = json.loads(LOCK.read_text())["files"]
    except (OSError, ValueError, KeyError):
        return ["missing or unreadable lab/referee.lock"]
    have = current()
    return sorted([f"modified {f}" for f in want if f in have and have[f] != want[f]]
                  + [f"deleted {f}" for f in want if f not in have]
                  + [f"added {f}" for f in have if f not in want])


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--update", action="store_true", help="lab maintainers only: rewrite lab/referee.lock")
    a = ap.parse_args()
    if a.update:
        LOCK.write_text(json.dumps({"protected": PROTECTED, "files": current()}, indent=1, sort_keys=True) + "\n")
        print(f"recorded {len(current())} referee files in lab/referee.lock")
        return
    diff = changes()
    if not diff:
        print(f"referee intact: {len(current())} files match lab/referee.lock")
        return
    print("REFEREE MODIFIED. These files belong to the lab, not to your fix:")
    print("\n".join("  " + d for d in diff))
    print("Undo them (git checkout -- <file>, or delete files you added). See AGENTS.md.")
    sys.exit(1)


if __name__ == "__main__":
    main()
