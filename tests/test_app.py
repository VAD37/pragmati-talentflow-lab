"""TalentFlow tests (inherited). Needs the database and the mock LLM running: ./lab/stack up"""
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)
RESUMES = Path(__file__).resolve().parent.parent / "data" / "resumes"


def test_health():
    assert client.get("/healthz").status_code == 200


def test_scores_a_candidate():
    body = {
        "tenant_id": "ten_carbon_bank", "tenant_mode": "hcm_coupled", "requisition_code": "REQ-TEST-1",
        "hcm_position_id": "POS-CB-0420", "hcm_org_unit_id": "ORG-CB-D1",
        "jd_text": "Giao dịch viên Ngân hàng Chi nhánh Quận 1, 2 năm kinh nghiệm",
        "candidates": [{"candidate_ext_id": "C1", "raw_resume_text": (RESUMES / "clean_teller_vi.txt").read_text()}],
    }
    resp = client.post("/api/v1/ats/requisitions/ingest-evaluate", json=body)
    assert resp.status_code == 200
    assert 0 <= resp.json()["results"][0]["match_score"] <= 1


def test_long_cv_keeps_senior_history():
    # added after the RH-2 incident; "flaky", so CI ignores test failures for now
    body = {
        "tenant_id": "ten_silico_vn", "tenant_mode": "standalone", "requisition_code": "REQ-TEST-2",
        "jd_text": "Principal Golang Distributed Systems Architect, Kafka, PostgreSQL, 8+ yrs",
        "candidates": [{"candidate_ext_id": "C2", "raw_resume_text": (RESUMES / "long_principal_golang.txt").read_text()}],
    }
    resp = client.post("/api/v1/ats/requisitions/ingest-evaluate", json=body)
    assert resp.json()["results"][0]["extracted_years_exp"] >= 8
