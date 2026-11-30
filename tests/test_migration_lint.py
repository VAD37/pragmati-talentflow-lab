"""Unit tests for pipeline/migration_lint.py (pure: no database, no app)."""
import importlib.util
from pathlib import Path

import pytest

_SPEC = importlib.util.spec_from_file_location(
    "migration_lint", Path(__file__).resolve().parent.parent / "pipeline" / "migration_lint.py")
lint = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(lint)


def errors(sql: str) -> list[str]:
    return lint.lint_sql(sql)[0]


def warnings(sql: str) -> list[str]:
    return lint.lint_sql(sql)[1]


V2_FIXED = """
-- The data team's rename jd_text -> job_description is done as expand/contract (no RENAME, no DROP here).
ALTER TABLE ats_requisitions ADD COLUMN IF NOT EXISTS job_description TEXT;
UPDATE ats_requisitions SET job_description = jd_text WHERE job_description IS NULL;
ALTER TABLE ats_requisitions ADD COLUMN IF NOT EXISTS approval_policy TEXT;
UPDATE ats_requisitions SET approval_policy = 'dual' WHERE tenant_id = 'ten_carbon_bank' AND approval_policy IS NULL;
CREATE TABLE IF NOT EXISTS ats_approvals (
    id             BIGSERIAL PRIMARY KEY,
    requisition_id BIGINT      NOT NULL REFERENCES ats_requisitions(id),
    tenant_id      TEXT        NOT NULL,
    approver_role  TEXT        NOT NULL,
    approved_by    TEXT        NOT NULL,
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS ats_approvals_requisition_idx ON ats_approvals (requisition_id);
"""

V2_ORIGINAL = """
ALTER TABLE ats_requisitions RENAME COLUMN jd_text TO job_description;
ALTER TABLE ats_requisitions ADD COLUMN approval_policy TEXT NOT NULL DEFAULT 'single';
CREATE TABLE IF NOT EXISTS ats_approvals (id BIGSERIAL PRIMARY KEY, tenant_id TEXT NOT NULL);
"""


def test_v2_fixed_passes_clean():
    assert lint.lint_sql(V2_FIXED) == ([], [])


def test_v2_original_fails():
    assert any("RENAME" in e for e in errors(V2_ORIGINAL))


@pytest.mark.parametrize("sql", [
    "ALTER TABLE ats_requisitions DROP jd_text",
    "ALTER TABLE ats_requisitions DROP COLUMN jd_text",
    "ALTER TABLE ats_requisitions DROP COLUMN IF EXISTS jd_text CASCADE",
    "ALTER TABLE ats_requisitions DROP CONSTRAINT ats_req_fk",
    "ALTER TABLE ats_requisitions ALTER COLUMN jd_text DROP DEFAULT",
    "ALTER TABLE ats_requisitions ALTER jd_text TYPE int",
    "ALTER TABLE ats_requisitions ALTER COLUMN jd_text TYPE int USING jd_text::int",
    "ALTER TABLE ats_requisitions ALTER COLUMN jd_text SET DATA TYPE varchar(10)",
    "ALTER TABLE ats_requisitions ALTER jd_text SET NOT NULL",
    "ALTER TABLE ats_requisitions RENAME TO requisitions",
    "ALTER TABLE ats_requisitions RENAME jd_text TO job_description",
    "ALTER INDEX ats_idx RENAME TO ats_idx2",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT NOT NULL",
    "ALTER TABLE ats_requisitions ADD a TEXT NOT NULL",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT NOT NULL, ADD COLUMN b TEXT DEFAULT ''",
    "ALTER TABLE ats_requisitions ADD COLUMN b TEXT DEFAULT '', ADD COLUMN a TEXT NOT NULL",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT, DROP COLUMN jd_text",
    "ALTER TABLE ats_requisitions ADD COLUMN code TEXT UNIQUE",
    "ALTER TABLE ats_requisitions ADD CONSTRAINT req_code_uq UNIQUE (requisition_code)",
    "ALTER TABLE ats_requisitions ADD UNIQUE (requisition_code)",
    "ALTER TABLE ats_requisitions ADD CONSTRAINT req_len CHECK (length(jd_text) > 0)",
    "ALTER TABLE ats_requisitions ADD CHECK (length(jd_text) > 0)",
    "ALTER TABLE ats_evaluations ADD CONSTRAINT ev_fk FOREIGN KEY (requisition_id) REFERENCES ats_requisitions(id)",
    "ALTER TABLE ats_requisitions ADD PRIMARY KEY (id)",
    "CREATE UNIQUE INDEX req_code_uq ON ats_requisitions (requisition_code)",
    "CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS req_code_uq ON ats_requisitions (requisition_code)",
    "TRUNCATE ats_evaluations",
    "TRUNCATE TABLE ats_evaluations",
    "DELETE FROM ats_evaluations",
    "DELETE FROM ats_evaluations WHERE tenant_id = 'x'",
    "DROP TABLE ats_evaluations",
    "DROP INDEX ats_idx",
    "DROP VIEW v",
])
def test_unsafe_statement_fails(sql):
    assert errors(sql), sql


@pytest.mark.parametrize("sql", [
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT",
    "ALTER TABLE ats_requisitions ADD a TEXT",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT NOT NULL DEFAULT 'x'",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT DEFAULT 'x' NOT NULL, ADD COLUMN b INT",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT CHECK (a IS NOT NULL OR jd_text IS NOT NULL)",
    "ALTER TABLE ats_requisitions ADD COLUMN a TEXT DEFAULT 'x' CHECK (a IN ('x', 'y'))",
    "ALTER TABLE ats_requisitions ADD COLUMN p NUMERIC(5,2)",
    "ALTER TABLE ats_requisitions ADD COLUMN r BIGINT REFERENCES ats_approvals(id)",
    "ALTER TABLE ats_requisitions ADD CONSTRAINT req_len CHECK (length(jd_text) > 0) NOT VALID",
    "ALTER TABLE ats_evaluations ADD CONSTRAINT ev_fk FOREIGN KEY (requisition_id) REFERENCES ats_requisitions(id) NOT VALID",
    "ALTER TABLE ats_requisitions ALTER COLUMN jd_text DROP NOT NULL",
    "ALTER TABLE ats_requisitions ALTER COLUMN jd_text SET DEFAULT ''",
    "UPDATE ats_requisitions SET job_description = jd_text WHERE job_description IS NULL",
    "UPDATE ats_requisitions SET approval_policy = 'single'",
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS req_tenant_idx ON ats_requisitions (tenant_id)",
    "-- RENAME and DROP COLUMN only in a comment\nALTER TABLE ats_requisitions ADD COLUMN a TEXT",
    "/* DROP TABLE x; TRUNCATE y */ ALTER TABLE ats_requisitions ADD COLUMN a TEXT",
    "CREATE TABLE t (id INT NOT NULL, code TEXT NOT NULL UNIQUE, CHECK (id > 0))",
    "CREATE TABLE t (id INT); ALTER TABLE t ADD COLUMN c TEXT NOT NULL; CREATE UNIQUE INDEX t_c ON t (c)",
    "CREATE TABLE t (id INT); ALTER TABLE t ADD CONSTRAINT t_ck CHECK (id > 0)",
])
def test_safe_statement_passes(sql):
    assert errors(sql) == [], sql


def test_plain_index_on_existing_table_warns_not_fails():
    sql = "CREATE INDEX req_tenant_idx ON ats_requisitions (tenant_id)"
    assert errors(sql) == []
    assert warnings(sql)


def test_plain_index_on_new_table_is_silent():
    assert lint.lint_sql("CREATE TABLE t (id INT); CREATE INDEX t_id ON t (id)") == ([], [])


def test_only_001_init_is_skipped(tmp_path, capsys, monkeypatch):
    (tmp_path / "001_init.sql").write_text("DROP TABLE legacy;", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["migration_lint.py", str(tmp_path)])
    assert lint.main() == 0
    (tmp_path / "001_hotfix.sql").write_text("ALTER TABLE ats_requisitions DROP jd_text;", encoding="utf-8")
    assert lint.main() == 1
    assert "001_hotfix.sql" in capsys.readouterr().out
