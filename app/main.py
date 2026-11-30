"""Pragmati TalentFlow ATS: the AI-assisted screening service."""
import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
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


# Scoring runs candidates in parallel; a shared pool bounds the provider concurrency per app instance.
_SCORING_POOL = ThreadPoolExecutor(max_workers=8, thread_name_prefix="score")


@app.get("/healthz")
def healthz():
    """Readiness for the router and deploy scripts: 503 when the database is unreachable.
    The LLM is reported but does not fail health: the app degrades to manual review without it."""
    checks = {}
    try:
        with psycopg.connect(config.DATABASE_URL, connect_timeout=2, autocommit=True) as conn:
            conn.execute("SELECT 1").fetchone()
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
    checks["llm"] = scoring.llm_status()
    healthy = checks["database"] == "ok"
    body = {"status": "ok" if healthy else "unhealthy", "version": config.APP_VERSION, "checks": checks}
    return JSONResponse(body, status_code=200 if healthy else 503)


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

    def score_one(cand):
        resume_text = extract.extract_resume_text(cand.raw_resume_text)
        return scoring.score_candidate(req.jd_text, resume_text, context_rows, req.caller_role, req.tenant_id,
                                       req.caller_client_pod_id)

    scored_all = list(_SCORING_POOL.map(score_one, req.candidates))
    results, total_cost = [], 0.0
    for cand, scored in zip(req.candidates, scored_all):
        # Human in the loop: the AI ranks and routes, a recruiter decides. No automatic rejections or emails.
        decision = scoring.decide(scored["match_score"])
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
