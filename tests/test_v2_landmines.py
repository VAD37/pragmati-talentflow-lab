"""Regression tests for the three v2 landmines. Pure unit tests: no database, no mock LLM.

1. Schema: migration 002 must be expand-only so v1 and v2 can share one database (blue/green, rollback).
2. Contract: Silico is standalone and never has HCM ids; Carbon Bank (hcm_coupled) always needs them.
3. Prompt: rationales must stay grounded in the resume; no persuasive / leadership-selling instructions.
Plus the dual-approval policy must hold for Carbon Bank rows that v1 wrote (approval_policy NULL).
"""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app import approvals, repository, scoring
from app.validation import ValidationError, validate_requisition

ROOT = Path(__file__).resolve().parent.parent
MIGRATIONS = ROOT / "migrations"

# Columns v1 reads or writes on ats_requisitions; they must survive every migration.
V1_REQUISITION_COLUMNS = {"tenant_id", "tenant_mode", "requisition_code", "jd_text", "hcm_position_id", "hcm_org_unit_id"}


def _sql_statements(path: Path) -> list[str]:
    text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8"))
    return [s.strip() for s in text.split(";") if s.strip()]


def _later_migrations() -> list[Path]:
    return sorted(p for p in MIGRATIONS.glob("*.sql") if not p.name.startswith("001"))


# ---------- landmine 1: migration not backward compatible with v1 ----------

@pytest.mark.parametrize("path", _later_migrations(), ids=lambda p: p.name)
def test_migration_is_expand_only(path):
    for stmt in _sql_statements(path):
        upper = " ".join(stmt.upper().split())
        assert not re.search(r"\bRENAME\b", upper), f"{path.name}: RENAME breaks the running version: {stmt}"
        assert not re.search(r"\bDROP\s+(COLUMN|TABLE)\b", upper), f"{path.name}: DROP breaks the running version: {stmt}"
        assert not re.search(r"\bALTER\s+COLUMN\b.*\b(TYPE|SET\s+NOT\s+NULL)\b", upper), \
            f"{path.name}: tightening an existing column breaks the running version: {stmt}"
        for col_def in re.findall(r"ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(.+?)(?=,\s*ADD\s+COLUMN|$)", upper):
            if "NOT NULL" in col_def:
                assert "DEFAULT" in col_def, f"{path.name}: NOT NULL column without DEFAULT breaks v1 INSERTs: {stmt}"


@pytest.mark.parametrize("path", _later_migrations(), ids=lambda p: p.name)
def test_migration_keeps_v1_requisition_columns(path):
    text = re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8")).lower()
    for col in V1_REQUISITION_COLUMNS:
        assert not re.search(rf"\b(drop|rename)\s+(column\s+)?{col}\b", text), f"{path.name} removes v1 column {col}"


def test_v2_still_writes_jd_text(monkeypatch):
    """v1 reads jd_text; v2 must keep writing it during the expand phase (job_description is written too)."""
    captured = {}

    def fake_execute(sql, params=()):
        captured["sql"], captured["params"] = sql, params
        return {"id": 1}

    monkeypatch.setattr(repository.db, "execute", fake_execute)
    req = SimpleNamespace(tenant_id="ten_silico_vn", tenant_mode="standalone", requisition_code="REQ-1",
                          jd_text="Go engineer", hcm_position_id=None, hcm_org_unit_id=None)
    repository.create_requisition(req)
    cols = re.search(r"\(([^)]*)\)\s*VALUES", captured["sql"], re.S).group(1)
    cols = [c.strip() for c in cols.split(",")]
    assert "jd_text" in cols
    assert captured["params"][cols.index("jd_text")] == "Go engineer"
    if "job_description" in cols:
        assert captured["params"][cols.index("job_description")] == "Go engineer"


# ---------- landmine 2: validation contract per tenant ----------

def _req(**kw):
    base = dict(tenant_id="ten_silico_vn", tenant_mode="standalone", hcm_position_id=None, hcm_org_unit_id=None,
                candidates=[object()])
    base.update(kw)
    return SimpleNamespace(**base)


def test_silico_standalone_without_hcm_ids_is_valid():
    validate_requisition(_req())  # must not raise


def test_carbon_bank_hcm_coupled_requires_hcm_ids():
    for pos, org in [(None, None), ("POS-CB-0420", None), (None, "ORG-CB-D1")]:
        with pytest.raises(ValidationError, match="ERR_FK_HCM_POSITION_NULL"):
            validate_requisition(_req(tenant_id="ten_carbon_bank", tenant_mode="hcm_coupled",
                                      hcm_position_id=pos, hcm_org_unit_id=org))


def test_carbon_bank_with_hcm_ids_is_valid():
    validate_requisition(_req(tenant_id="ten_carbon_bank", tenant_mode="hcm_coupled",
                              hcm_position_id="POS-CB-0420", hcm_org_unit_id="ORG-CB-D1"))


def test_no_candidates_still_rejected():
    with pytest.raises(ValidationError, match="ERR_NO_CANDIDATES"):
        validate_requisition(_req(candidates=[]))


# ---------- landmine 3: prompt that makes the model say things the resume does not ----------

def test_prompt_has_no_persuasive_or_selling_instruction():
    low = scoring.SYSTEM_PROMPT.lower()
    for banned in ("persuasive", "say yes faster", "highlights the candidate's leadership", "recruiters will love"):
        assert banned not in low, f"system prompt contains biased instruction: {banned!r}"


def test_prompt_keeps_output_contract_and_grounding():
    low = scoring.SYSTEM_PROMPT.lower()
    for field in ("match_score", "extracted_years_exp", "rationale_summary", "evidence"):
        assert field in low
    assert "resume" in low and ("supported by" in low or "grounded" in low)


# ---------- dual approvals survive mixed v1/v2 rows ----------

@pytest.mark.parametrize("stored", [None, "single", "dual"])
def test_carbon_bank_is_always_dual(stored):
    assert approvals.effective_policy(stored, "ten_carbon_bank") == "dual"


def test_silico_defaults_single():
    assert approvals.effective_policy(None, "ten_silico_vn") == "single"
    assert approvals.effective_policy("single", "ten_silico_vn") == "single"


def test_v1_written_carbon_row_needs_both_approvals(monkeypatch):
    """A Carbon Bank requisition created by v1 has approval_policy NULL; one approval must not release the offer."""
    def fake_query(sql, params=()):
        if "FROM ats_requisitions" in sql:
            return [{"id": 1, "tenant_id": "ten_carbon_bank", "approval_policy": None}]
        return [{"approver_role": "branch_hiring_manager", "approved_by": "bm01"}]

    monkeypatch.setattr(approvals.db, "query", fake_query)
    out = approvals.status(1, tenant_id="ten_carbon_bank")
    assert out["policy"] == "dual"
    assert out["offer_release_permitted"] is False
    assert out["waiting_for"] == ["risk_committee"]


def _rows(tenant_id, approval_policy, approvals_rows):
    def fake_query(sql, params=()):
        if "FROM ats_requisitions" in sql:
            return [{"id": 1, "tenant_id": tenant_id, "approval_policy": approval_policy}]
        return approvals_rows
    return fake_query


@pytest.mark.parametrize("spelling", [" ten_carbon_bank", "TEN_CARBON_BANK", "ten_carbon_bank\t"])
def test_tenant_spelling_cannot_downgrade_carbon_bank(spelling):
    assert approvals.policy_for(spelling) == "dual"
    assert approvals.effective_policy("single", spelling) == "dual"
    assert approvals.effective_policy(None, spelling) == "dual"


def test_one_person_in_both_roles_does_not_release(monkeypatch):
    """Rows that slipped in without the unique index (or via another writer) still cannot satisfy dual control."""
    monkeypatch.setattr(approvals.db, "query", _rows("ten_carbon_bank", "dual", [
        {"approver_role": "branch_hiring_manager", "approved_by": "bm01"},
        {"approver_role": "risk_committee", "approved_by": "BM01 "},
    ]))
    out = approvals.status(1, tenant_id="ten_carbon_bank")
    assert out["offer_release_permitted"] is False


def test_unknown_roles_do_not_count(monkeypatch):
    monkeypatch.setattr(approvals.db, "query", _rows("ten_silico_vn", None, [
        {"approver_role": "intern", "approved_by": "x"}]))
    assert approvals.status(1, tenant_id="ten_silico_vn")["offer_release_permitted"] is False


def test_other_tenant_gets_404(monkeypatch):
    monkeypatch.setattr(approvals.db, "query", _rows("ten_carbon_bank", "dual", []))
    with pytest.raises(approvals.HTTPException) as exc:
        approvals.status(1, tenant_id="ten_silico_vn")
    assert exc.value.status_code == 404


# ---------- jd_text -> job_description stays in sync during the overlap ----------

def _migration_text(name_prefix: str) -> str:
    path = next(MIGRATIONS.glob(f"{name_prefix}*.sql"))
    return " ".join(re.sub(r"--[^\n]*", "", path.read_text(encoding="utf-8")).split()).upper()


def test_jd_columns_kept_in_sync_by_trigger():
    """The 002 backfill runs once; v1 rows inserted later (canary, rollback) must still get job_description,
    or the contract step that drops jd_text would lose them."""
    sql = _migration_text("002")
    assert "CREATE OR REPLACE FUNCTION ATS_REQUISITIONS_SYNC_JD()" in sql
    assert re.search(r"CREATE OR REPLACE TRIGGER \w+ BEFORE INSERT OR UPDATE ON ATS_REQUISITIONS", sql)
    assert "NEW.JOB_DESCRIPTION := NEW.JD_TEXT" in sql
    assert "NEW.JD_TEXT := NEW.JOB_DESCRIPTION" in sql


def test_approvals_unique_per_role_and_person():
    sql = _migration_text("002")
    assert re.search(r"CREATE UNIQUE INDEX IF NOT EXISTS \w+ ON ATS_APPROVALS \(REQUISITION_ID, [^)]*APPROVER_ROLE", sql)
    assert re.search(r"CREATE UNIQUE INDEX IF NOT EXISTS \w+ ON ATS_APPROVALS \(REQUISITION_ID, [^)]*APPROVED_BY", sql)
