"""Pragmati TalentFlow ATS: the AI-assisted screening service."""
import random
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import config, extract, repository, retrieval, scoring
from .approvals import policy_for
from .approvals import router as approvals_router
from .validation import ValidationError, validate_requisition

app = FastAPI(title="Pragmati TalentFlow ATS")
app.include_router(approvals_router)


class Candidate(BaseModel):
    candidate_ext_id: str
    full_name: str = ""
    raw_resume_text: str


class IngestRequest(BaseModel):
    tenant_id: str
    tenant_mode: str = "hcm_coupled"
    caller_role: str = "recruiter"
    caller_client_pod_id: str | None = None
    requisition_code: str
    hcm_position_id: str | None = None
    hcm_org_unit_id: str | None = None
    jd_text: str
    candidates: list[Candidate]


@app.get("/healthz")
def healthz():
    return {"status": "ok", "version": config.APP_VERSION}


@app.post("/api/v1/ats/requisitions/ingest-evaluate")
def ingest_evaluate(req: IngestRequest):
    started = time.time()
    if config.CHAOS_BREAK_RATE and random.random() < config.CHAOS_BREAK_RATE:
        raise HTTPException(500, "chaos: simulated bad build")
    try:
        validate_requisition(req)
    except ValidationError as exc:
        raise HTTPException(422, str(exc))

    requisition_id = repository.create_requisition(req)
    context_rows = retrieval.retrieve_context(req.jd_text, req.tenant_id, req.caller_role, req.caller_client_pod_id)

    results, total_cost = [], 0.0
    for cand in req.candidates:
        resume_text = extract.extract_resume_text(cand.raw_resume_text)
        scored = scoring.score_candidate(req.jd_text, resume_text, context_rows, req.caller_role, req.tenant_id)
        decision = scoring.decide(scored["match_score"])
        if decision == "auto_rejected":
            repository.queue_email(req.tenant_id, cand.candidate_ext_id, "rejection")
        repository.save_evaluation(requisition_id, req.tenant_id, cand.candidate_ext_id, scored, decision)
        total_cost += scored["cost_usd"]
        results.append({"candidate_ext_id": cand.candidate_ext_id, "decision": decision, **scored})

    return {
        "run_id": f"RUN-{uuid.uuid4().hex[:10]}",
        "version": config.APP_VERSION,
        "requisition_id": requisition_id,
        "approval_policy": policy_for(req.tenant_id),
        "results": results,
        "total_cost_usd": round(total_cost, 5),
        "latency_ms": int((time.time() - started) * 1000),
    }


@app.get("/api/v1/samples")
def samples():
    folder = Path(config.SAMPLES_DIR)
    return [{"name": p.stem, "text": p.read_text(encoding="utf-8")} for p in sorted(folder.glob("*.txt"))]


@app.get("/")
def ui():
    return FileResponse(Path(__file__).parent / "static" / "index.html")
