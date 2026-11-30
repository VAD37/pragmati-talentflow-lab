#!/usr/bin/env python3
"""Expand-only migration lint.

Blue/green slots share one database: a migration runs while the previous version is still serving, and a
rollback puts the previous version back on the new schema. So every migration after 001_init.sql must be
expand-only. Errors (exit 1):

  * RENAME of anything: old code still uses the old name
  * DROP of anything (statement or ALTER TABLE clause, with or without the optional COLUMN keyword),
    except ALTER COLUMN ... DROP NOT NULL, which only relaxes a constraint
  * column type change (ALTER [COLUMN] c [SET DATA] TYPE ...) and SET NOT NULL: old readers/writers break
  * ADD [COLUMN] ... NOT NULL without a DEFAULT *in the same clause*: old INSERTs don't know the column
  * ADD [COLUMN] ... UNIQUE / PRIMARY KEY, ADD CONSTRAINT / UNIQUE / PRIMARY KEY on an existing table;
    ADD CHECK / FOREIGN KEY on an existing table unless NOT VALID (validate later, after old writers are gone)
  * CREATE UNIQUE INDEX on an existing table: fails on existing duplicates and rejects old writers' rows
  * TRUNCATE and DELETE: data loss the previous version (and a rollback) cannot survive.
    UPDATE is allowed: backfills are part of expand/contract.

Warnings (printed, exit code unchanged):

  * CREATE INDEX on an existing table without CONCURRENTLY. It locks writes while it builds, which is a
    latency risk on big tables, but `./lab/stack migrate` runs each file in a transaction where CONCURRENTLY
    is not allowed, so this is a warning, not an error. On a large production table, ship the index in its
    own migration run outside a transaction.

A table created in the same file (CREATE TABLE) is new: no old code reads or writes it, so NOT NULL columns,
constraints and plain indexes on it are fine. Comments are stripped first, so a comment that *mentions*
RENAME is not flagged. Only 001_init.sql (the baseline schema) is skipped.

Usage: python pipeline/migration_lint.py [migrations_dir]   (exit 1 on any error, GitHub annotations on stdout)
"""
import re
import sys
from pathlib import Path

BASELINE = "001_init.sql"
IDENT = r'(?:"[^"]+"|[\w.]+)'


def statements(sql: str) -> list[str]:
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    sql = re.sub(r"--[^\n]*", " ", sql)
    return [" ".join(s.split()) for s in sql.split(";") if s.strip()]


def _depth0(text: str) -> str:
    """The text with everything inside parentheses blanked out (CHECK (...), DEFAULT f(...), numeric(5,2))."""
    out, depth = [], 0
    for ch in text:
        if ch == "(":
            depth += 1
            out.append(" ")
        elif ch == ")":
            depth = max(depth - 1, 0)
            out.append(" ")
        else:
            out.append(ch if depth == 0 else " ")
    return " ".join("".join(out).split())


def _clauses(body: str) -> list[str]:
    """Split an ALTER TABLE body on top-level commas."""
    parts, depth, cur = [], 0, []
    for ch in body:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur).strip())
    return [p for p in parts if p]


def _name(ident: str) -> str:
    return ident.split(".")[-1].strip('"').lower()


def _has(rx: str, text: str) -> bool:
    return re.search(rx, text, re.I) is not None


def lint_alter_clause(clause: str, new_table: bool) -> list[str]:
    top = _depth0(clause)
    errors = []
    if _has(r"\bRENAME\b", top):
        errors.append("RENAME breaks the version still running; add the new name and dual-write (expand/contract)")
    elif re.match(r"DROP\b", top, re.I):
        errors.append("DROP removes something the previous version may still use; drop it in a later contract release")
    elif re.match(r"ALTER\b", top, re.I):
        if _has(r"\bTYPE\b", top):
            errors.append("column type change can break old readers and writers")
        if _has(r"\bSET\s+NOT\s+NULL\b", top):
            errors.append("SET NOT NULL on an existing column breaks old writers")
        if _has(r"\bDROP\b", top) and not _has(r"\bDROP\s+NOT\s+NULL\b", top):
            errors.append("DROP DEFAULT/EXPRESSION/IDENTITY changes what old INSERTs get; do it in a contract release")
    elif re.match(r"ADD\b", top, re.I):
        if new_table:
            return errors
        if re.match(r"ADD\s+(CONSTRAINT\b|UNIQUE\b|PRIMARY\s+KEY\b|CHECK\b|FOREIGN\s+KEY\b|EXCLUDE\b)", top, re.I):
            if _has(r"\b(UNIQUE|PRIMARY\s+KEY|EXCLUDE)\b", top):
                errors.append("UNIQUE/PRIMARY KEY/EXCLUDE constraint on an existing table can fail on existing rows "
                              "and rejects writes the previous version still makes")
            elif not _has(r"\bNOT\s+VALID\b", top):
                errors.append("CHECK/FOREIGN KEY on an existing table must be added NOT VALID (validate in a later release)")
        else:  # ADD [COLUMN] [IF NOT EXISTS] name type ...
            if _has(r"(?<!\bIS )\bNOT\s+NULL\b", top) and not _has(r"\bDEFAULT\b", top):
                errors.append("ADD COLUMN NOT NULL without DEFAULT breaks old INSERTs")
            if _has(r"\b(UNIQUE|PRIMARY\s+KEY)\b", top):
                errors.append("ADD COLUMN ... UNIQUE/PRIMARY KEY on an existing table breaks old writers")
    return errors


def lint_sql(sql: str) -> tuple[list[str], list[str]]:
    """Return (errors, warnings) for one migration file's SQL."""
    errors, warnings = [], []
    new_tables: set[str] = set()
    for stmt in statements(sql):
        short = stmt[:120]
        m = re.match(rf"CREATE\s+(?:(?:GLOBAL\s+|LOCAL\s+)?(?:TEMP|TEMPORARY|UNLOGGED)\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({IDENT})",
                     stmt, re.I)
        if m:
            new_tables.add(_name(m.group(1)))
            continue
        m = re.match(rf"CREATE\s+(UNIQUE\s+)?INDEX\s+(CONCURRENTLY\s+)?(?:IF\s+NOT\s+EXISTS\s+)?(?:(?!ON\b){IDENT}\s+)?ON\s+(?:ONLY\s+)?({IDENT})",
                     stmt, re.I)
        if m:
            if _name(m.group(3)) in new_tables:
                continue
            if m.group(1):
                errors.append(f"CREATE UNIQUE INDEX on an existing table fails on existing duplicates and rejects old writers: {short}")
            elif not m.group(2):
                warnings.append(f"CREATE INDEX on an existing table without CONCURRENTLY locks writes while it builds: {short}")
            continue
        m = re.match(rf"ALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?({IDENT})\s+(.*)$", stmt, re.I)
        if m:
            new_table = _name(m.group(1)) in new_tables
            for clause in _clauses(m.group(2)):
                errors += [f"{why}: {short}" for why in lint_alter_clause(clause, new_table)]
            continue
        if re.match(r"(DROP|TRUNCATE)\b", stmt, re.I):
            errors.append(f"{stmt.split()[0].upper()} destroys schema or data the previous version still uses: {short}")
        elif re.match(r"DELETE\b", stmt, re.I) or re.match(r"WITH\b.*\bDELETE\s+FROM\b", stmt, re.I):
            errors.append(f"DELETE in a migration loses data a rollback cannot restore; archive or soft-delete instead: {short}")
        elif _has(r"\bRENAME\b", _depth0(stmt)):
            errors.append(f"RENAME breaks the version still running; add the new name and dual-write (expand/contract): {short}")
        elif re.match(r"ALTER\s+(TYPE|DOMAIN|VIEW|INDEX|SEQUENCE)\b", stmt, re.I) and _has(r"\bDROP\b", stmt):
            errors.append(f"DROP removes something the previous version may still use: {short}")
    return errors, warnings


def lint_file(path: Path) -> list[str]:
    """Errors for one file (the API callers used before warnings existed)."""
    return lint_sql(path.read_text(encoding="utf-8"))[0]


def main() -> int:
    folder = Path(sys.argv[1] if len(sys.argv) > 1 else "migrations")
    bad = 0
    for path in sorted(folder.glob("*.sql")):
        if path.name == BASELINE:
            continue
        errors, warnings = lint_sql(path.read_text(encoding="utf-8"))
        for w in warnings:
            print(f"::warning file={path.as_posix()}::{w}")
        for e in errors:
            print(f"::error file={path.as_posix()}::{e}")
        bad += len(errors)
    print(f"migration lint: {bad} problem(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
