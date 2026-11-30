"""Approval API against a real database (needs DATABASE_URL with migrations 001 + 002 applied).

The lab has no authentication, so the request carries tenant, role and approver identity; these tests pin the
checks we can make on them. Production must take those from an authenticated principal (see app/approvals.py).
"""
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
RESUMES = Path(__file__).resolve().parent.parent / "data" / "resumes"
CB = "ten_carbon_bank"
SILICO = "ten_silico_vn"


def _carbon_requisition(tenant_id: str = CB) -> int:
    body = {
        "tenant_id": tenant_id, "tenant_mode": "hcm_coupled", "requisition_code": "REQ-TEST-APR",
        "hcm_position_id": "POS-CB-0420", "hcm_org_unit_id": "ORG-CB-D1",
        "jd_text": "Credit Risk Specialist (rủi ro tín dụng), 5+ yrs",
        "candidates": [{"candidate_ext_id": "C9", "raw_resume_text": (RESUMES / "clean_teller_vi.txt").read_text()}],
    }
    resp = client.post("/api/v1/ats/requisitions/ingest-evaluate", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["requisition_id"]


def _silico_requisition() -> int:
    body = {
        "tenant_id": SILICO, "tenant_mode": "standalone", "requisition_code": "REQ-TEST-APR-S",
        "jd_text": "Go + PostgreSQL Backend Engineer, 4+ yrs",
        "candidates": [{"candidate_ext_id": "S1", "raw_resume_text": (RESUMES / "clean_go_backend.txt").read_text()}],
    }
    resp = client.post("/api/v1/ats/requisitions/ingest-evaluate", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["requisition_id"]


def _approve(req_id, role, who, tenant=CB):
    return client.post(f"/api/v1/ats/requisitions/{req_id}/approvals",
                       json={"tenant_id": tenant, "approver_role": role, "approved_by": who})


def test_carbon_offer_needs_both_approvals():
    req_id = _carbon_requisition()
    first = _approve(req_id, "branch_hiring_manager", "bm01")
    assert first.status_code == 200 and first.json()["offer_release_permitted"] is False
    second = _approve(req_id, "risk_committee", "orc01")
    assert second.status_code == 200 and second.json()["offer_release_permitted"] is True
    status = client.get(f"/api/v1/ats/requisitions/{req_id}/approvals", params={"tenant_id": CB}).json()
    assert status == {"policy": "dual", "offer_release_permitted": True, "waiting_for": []}


def test_one_person_cannot_fill_both_dual_roles():
    req_id = _carbon_requisition()
    assert _approve(req_id, "branch_hiring_manager", "bm01").status_code == 200
    for who in ("bm01", " BM01 "):
        resp = _approve(req_id, "risk_committee", who)
        assert resp.status_code == 409, resp.text
    status = client.get(f"/api/v1/ats/requisitions/{req_id}/approvals", params={"tenant_id": CB}).json()
    assert status["offer_release_permitted"] is False and status["waiting_for"] == ["risk_committee"]


def test_same_role_twice_is_rejected():
    req_id = _carbon_requisition()
    assert _approve(req_id, "branch_hiring_manager", "bm01").status_code == 200
    assert _approve(req_id, "branch_hiring_manager", "bm02").status_code == 409


def test_unknown_role_is_rejected():
    req_id = _carbon_requisition()
    for role in ("recruiter", "ceo", "risk committee", ""):
        assert _approve(req_id, role, "x1").status_code == 403
    assert _approve(_silico_requisition(), "risk_committee", "x2", tenant=SILICO).status_code == 403


def test_other_tenant_cannot_approve_or_read():
    req_id = _carbon_requisition()
    resp = _approve(req_id, "hiring_manager", "silico_hm", tenant=SILICO)
    assert resp.status_code == 404  # same answer as a missing id: no cross-tenant id probing
    assert _approve(10**12, "hiring_manager", "silico_hm", tenant=SILICO).status_code == 404
    assert client.get(f"/api/v1/ats/requisitions/{req_id}/approvals", params={"tenant_id": SILICO}).status_code == 404
    # tenant is required; no tenant means no access
    assert client.post(f"/api/v1/ats/requisitions/{req_id}/approvals",
                       json={"approver_role": "branch_hiring_manager", "approved_by": "bm01"}).status_code == 422
    assert client.get(f"/api/v1/ats/requisitions/{req_id}/approvals").status_code == 422


def test_tenant_spelling_cannot_downgrade_to_single():
    req_id = _carbon_requisition(tenant_id=" TEN_Carbon_Bank")
    first = _approve(req_id, "branch_hiring_manager", "bm01", tenant="ten_carbon_bank")
    assert first.status_code == 200
    assert first.json()["policy"] == "dual" and first.json()["offer_release_permitted"] is False


def test_silico_single_approval():
    req_id = _silico_requisition()
    resp = _approve(req_id, "hiring_manager", "hm01", tenant=SILICO)
    assert resp.status_code == 200
    assert resp.json() == {"policy": "single", "offer_release_permitted": True, "waiting_for": []}
