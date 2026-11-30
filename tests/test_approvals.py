from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
RESUMES = Path(__file__).resolve().parent.parent / "data" / "resumes"


def test_carbon_offer_needs_both_approvals():
    body = {
        "tenant_id": "ten_carbon_bank", "tenant_mode": "hcm_coupled", "requisition_code": "REQ-TEST-APR",
        "hcm_position_id": "POS-CB-0420", "hcm_org_unit_id": "ORG-CB-D1",
        "jd_text": "Credit Risk Specialist (rủi ro tín dụng), 5+ yrs",
        "candidates": [{"candidate_ext_id": "C9", "raw_resume_text": (RESUMES / "clean_teller_vi.txt").read_text()}],
    }
    req_id = client.post("/api/v1/ats/requisitions/ingest-evaluate", json=body).json()["requisition_id"]
    first = client.post(f"/api/v1/ats/requisitions/{req_id}/approvals",
                        json={"approver_role": "branch_hiring_manager", "approved_by": "bm01"}).json()
    assert first["offer_release_permitted"] is False
    second = client.post(f"/api/v1/ats/requisitions/{req_id}/approvals",
                         json={"approver_role": "risk_committee", "approved_by": "orc01"}).json()
    assert second["offer_release_permitted"] is True
