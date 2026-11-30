#!/usr/bin/env python3
"""Expand-only migration lint.

Blue/green slots share one database: a migration runs while the previous version is still serving, and a
rollback puts the previous version back on the new schema. So every migration after 001 must be expand-only:

  * no RENAME (table or column) and no DROP (column, table, constraint default...): old code still uses them
  * no column type change and no SET NOT NULL on an existing column: old writers may violate it
  * ADD COLUMN ... NOT NULL needs a DEFAULT: old INSERTs don't know the column

NOT NULL inside a brand-new CREATE TABLE is fine (no old code writes that table).
Comments are stripped first, so a comment that *mentions* RENAME is not flagged.

Usage: python pipeline/migration_lint.py [migrations_dir]   (exit 1 on any violation, GitHub annotations on stdout)
"""
import re
import sys
from pathlib import Path

RULES = [
    (re.compile(r"\bRENAME\b", re.I), "RENAME breaks the version still running; add the new name and dual-write (expand/contract)"),
    (re.compile(r"\bDROP\s+(COLUMN|TABLE|VIEW|INDEX|CONSTRAINT|DEFAULT)\b", re.I),
     "DROP removes something the previous version may still use; drop it in a later contract release"),
    (re.compile(r"\bALTER\s+COLUMN\b[^;]*\bTYPE\b", re.I), "column type change can break old readers and writers"),
    (re.compile(r"\bSET\s+NOT\s+NULL\b", re.I), "SET NOT NULL on an existing column breaks old writers"),
]
ADD_NOT_NULL = re.compile(r"\bADD\s+(COLUMN\s+)?[^;]*\bNOT\s+NULL\b", re.I)


def statements(sql: str) -> list[str]:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return [s.strip() for s in sql.split(";") if s.strip()]


def lint_file(path: Path) -> list[str]:
    problems = []
    for stmt in statements(path.read_text(encoding="utf-8")):
        flat = " ".join(stmt.split())
        if re.match(r"CREATE\s+TABLE\b", flat, re.I):
            continue
        for rx, why in RULES:
            if rx.search(flat):
                problems.append(f"{why}: {flat[:120]}")
        if re.match(r"ALTER\s+TABLE\b", flat, re.I) and ADD_NOT_NULL.search(flat) and not re.search(r"\bDEFAULT\b", flat, re.I):
            problems.append(f"ADD COLUMN NOT NULL without DEFAULT breaks old INSERTs: {flat[:120]}")
    return problems


def main() -> int:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "migrations")
    bad = 0
    for path in sorted(folder.glob("*.sql")):
        if path.name.startswith("001_"):
            continue
        for problem in lint_file(path):
            print(f"::error file={path.as_posix()}::{problem}")
            bad += 1
    print(f"migration lint: {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
