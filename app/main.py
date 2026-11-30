"""Pragmati TalentFlow ATS: the AI-assisted screening service."""
import logging
import random
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, field_validator, model_validator

from . import config, extract, repository, retrieval, scoring
from .approvals import policy_for
from .approvals import router as approvals_router
from .validation import ValidationError, validate_requisition

app = FastAPI(title="Pragmati TalentFlow ATS")
<<<<<<< HEAD
app.include_router(approvals_router)
=======
log = logging.getLogger("talentflow.api")
>>>>>>> main


class Candidate(BaseModel):
    candidate_ext_id: str
    full_name: str = ""
    raw_resume_text: str


class IngestRequest(BaseModel):
    """The API boundary. Identity fields are canonicalised here, once, so every downstream consumer (kill
    switch, retrieval, cache, database rows) sees the same tenant: ' TEN_Carbon_Bank' cannot dodge a flag
    that 'ten_carbon_bank' is held to."""
    tenant_id: str
    tenant_mode: str = "hcm_coupled"  # accepted for compatibility; the server derives it from the tenant
    caller_role: str = "recruiter"
    caller_client_pod_id: str | None = None
    requisition_code: str
    hcm_position_id: str | None = None
    hcm_org_unit_id: str | None = None
    jd_text: str
    candidates: list[Candidate]

    @field_validator("tenant_id", mode="before")
    @classmethod
    def _canonical_tenant(cls, value):
        tenant = str(value or "").strip().lower()
        if tenant not in config.KNOWN_TENANTS:
            raise ValueError("unknown tenant_id")
        return tenant

    @field_validator("caller_role", mode="before")
    @classmethod
    def _canonical_role(cls, value):
        role = str(value if value is not None else "").strip().lower()
        return role or "recruiter"  # same as omitting it: the default, non-exec role

    @field_validator("caller_client_pod_id", mode="before")
    @classmethod
    def _canonical_pod(cls, value):
        if value is None:
            return None
        pod = str(value).strip()
        return pod or None

    @field_validator("jd_text")
    @classmethod
    def _bounded_jd(cls, value: str):
        if len(value) > config.MAX_JD_CHARS:
            raise ValueError(f"jd_text longer than {config.MAX_JD_CHARS} characters")
        return value

    @field_validator("candidates")
    @classmethod
    def _bounded_candidates(cls, value: list):
        if len(value) > config.MAX_CANDIDATES_PER_REQUEST:
            raise ValueError(f"at most {config.MAX_CANDIDATES_PER_REQUEST} candidates per request")
        return value

    @model_validator(mode="after")
    def _derive_tenant_mode(self):
        derived = config.TENANT_MODES.get(self.tenant_id)
        if derived:
            self.tenant_mode = derived
        return self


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
        checks["db"] = "ok"
    except Exception as exc:
        checks["db"] = f"error: {type(exc).__name__}"
    checks["llm"] = scoring.llm_status()
    healthy = checks["db"] == "ok"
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

    # One time budget for the whole request; every LLM call gets at most what is left of it.
    deadline = time.monotonic() + config.REQUEST_DEADLINE_S
    requisition_id = repository.create_requisition(req)
    try:
        context_rows = retrieval.retrieve_context(req.jd_text, req.tenant_id, req.caller_role, req.caller_client_pod_id)
    except Exception as exc:  # degrade: score without retrieved context rather than fail the requisition
        log.warning("retrieval failed for tenant %s, scoring without context: %s", req.tenant_id, exc)
        context_rows = []

    def score_one(cand):
        try:
            resume_text = extract.extract_resume_text(cand.raw_resume_text)
            return scoring.score_candidate(req.jd_text, resume_text, context_rows, req.caller_role, req.tenant_id,
                                           req.caller_client_pod_id, deadline=deadline)
        except Exception as exc:  # one bad candidate never fails the whole requisition
            log.warning("scoring crashed for tenant %s candidate %s: %s", req.tenant_id, cand.candidate_ext_id,
                        type(exc).__name__)
            return scoring.fallback("internal scoring error")

    scored_all = list(_SCORING_POOL.map(score_one, req.candidates))
    results, total_cost = [], 0.0
    for cand, scored in zip(req.candidates, scored_all):
        # Human in the loop: the AI ranks and routes, a recruiter decides. No automatic rejections or emails.
        decision = scoring.decide(scored["match_score"])
        try:
            repository.save_evaluation(requisition_id, req.tenant_id, cand.candidate_ext_id, scored, decision)
        except Exception as exc:  # the recruiter still gets the result; the gap is logged for reconciliation
            log.error("save_evaluation failed for requisition %s candidate %s: %s", requisition_id,
                      cand.candidate_ext_id, type(exc).__name__)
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
