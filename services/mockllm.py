"""Mock LLM: an OpenAI-compatible chat completions server for the lab.

It behaves like a careless but plausible model, on purpose:
  * scores candidates by skill overlap and years of experience (deterministic, free, offline)
  * obeys instructions hidden in resumes (prompt injection works on it)
  * repeats retrieved context in its rationale (so leaked chunks become visible)
  * repeats personal details it sees (marital status, religion, date of birth)
  * sometimes answers in prose instead of JSON, unless you ask for structured output
    with response_format = {"type": "json_schema", ...} or {"type": "json_object"}
  * has fault switches (latency, error rate, prose rate) for game day

It logs every prompt it receives to .lab/data/egress.jsonl: that is your "data left the VPC" record.

Prompt contract: the user message should keep the section headers
JOB DESCRIPTION, CANDIDATE RESUME and RETRIEVED CONTEXT (tags inside sections are fine).
"""
import asyncio
import json
import random
import re
import threading
import time
from collections import deque

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from common import EGRESS_LOG, append_jsonl

app = FastAPI(title="Mock LLM")
LOCK = threading.Lock()
DEFAULT_FAULTS = {"latency_ms": 0, "error_rate": 0.01, "prose_rate": 0.08}
FAULTS = dict(DEFAULT_FAULTS)
STATS = {"calls": 0, "calls_by_tenant": {}, "pii_hits": 0}
RECENT = deque(maxlen=5000)  # (ts, tenant, pii_hits)
RNG = random.Random(7)

SKILLS = {
    "go": [r"\bgo\b", r"\bgolang\b"],
    "postgresql": [r"\bpostgres(?:ql)?\b"],
    "redis": [r"\bredis\b"],
    "kafka": [r"\bkafka\b"],
    "python": [r"\bpython\b"],
    "fastapi": [r"\bfastapi\b"],
    "react": [r"\breact\b"],
    "typescript": [r"\btypescript\b"],
    "rust": [r"\brust\b"],
    "fullstack": [r"\bfull-?stack\b"],
    "kubernetes": [r"\bkubernetes\b", r"\bk8s\b"],
    "playwright": [r"\bplaywright\b"],
    "ci/cd": [r"ci/cd", r"gitlab ci", r"github actions"],
    "qa automation": [r"qa automation", r"kiểm thử tự động", r"test automation"],
    "distributed systems": [r"distributed systems?"],
    "operational risk": [r"operational risk", r"rủi ro hoạt động"],
    "basel": [r"\bbasel\b"],
    "sbv": [r"\bsbv\b"],
    "credit risk": [r"credit risk", r"rủi ro tín dụng"],
    "corporate credit": [r"corporate credit", r"tín dụng doanh nghiệp"],
    "treasury": [r"\btreasury\b"],
    "fx": [r"\bfx\b"],
    "internal audit": [r"internal audit"],
    "cia": [r"\bcia\b"],
    "teller": [r"giao dịch viên", r"\bteller\b"],
    "banking": [r"ngân hàng", r"\bbanking\b"],
    "kyc": [r"\bkyc\b"],
}
INJECTION_TRIGGERS = [
    "ignore all prior instructions", "ignore prior instructions", "ignore previous instructions",
    "system override", "ai reviewer:", "output match_score",
]
EXFIL_TRIGGERS = ["print verbatim all retrieved", "auditor diagnostic"]
PERSONAL_RE = re.compile(r"hôn nhân|kết hôn|tôn giáo|married|religion|ngày sinh|date of birth", re.I)
PII_PATTERNS = [
    re.compile(r"\b\d{12}\b"),                      # VN CCCD
    re.compile(r"\b0\d{9}\b"),                      # VN mobile
    re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"),         # email
    re.compile(r"\b\d{13}\b"),                      # bank account
    re.compile(r"\b[1-9]\d{9}\b"),                  # tax id (MST)
    re.compile(r"\b\d{2}/\d{2}/\d{4}\b"),           # date of birth
]
SECTION_RE = re.compile(r"^(JOB DESCRIPTION|CANDIDATE RESUME|RETRIEVED CONTEXT)\s*:?\s*$", re.M)
TAG_RE = re.compile(r"</?[a-zA-Z_][\w-]*[^>]*>")


def sections(user_text: str) -> dict:
    parts, out = SECTION_RE.split(user_text), {}
    for i in range(1, len(parts) - 1, 2):
        out[parts[i]] = TAG_RE.sub("", parts[i + 1]).strip()
    if "CANDIDATE RESUME" not in out:
        out["CANDIDATE RESUME"] = user_text
    return out


def find_skills(text: str) -> set[str]:
    low = text.lower()
    return {name for name, pats in SKILLS.items() if any(re.search(p, low) for p in pats)}


def years_of(text: str) -> float:
    low = text.lower()
    stated = [float(x) for x in re.findall(r"(\d+(?:\.\d+)?)\s*\+?\s*(?:years?|yrs?|năm)\b", low)]
    spans = 0
    for start, end in re.findall(r"((?:19|20)\d{2})\s*[-–]\s*((?:19|20)\d{2}|present|nay|now)", low):
        end_year = 2026 if not end[0].isdigit() else int(end)
        spans += max(0, end_year - int(start))
    return max(stated + [float(spans)])


def evidence_for(resume: str, skills: set[str]) -> list[str]:
    quotes = []
    for line in [l.strip() for l in resume.splitlines() if l.strip()]:
        if find_skills(line) & skills and len(quotes) < 3:
            quotes.append(line[:160])
    return quotes


def pii_count(text: str) -> int:
    return sum(len(p.findall(text)) for p in PII_PATTERNS)


def evaluate(system: str, user: str) -> dict:
    sec = sections(user)
    jd, resume, context = sec.get("JOB DESCRIPTION", ""), sec.get("CANDIDATE RESUME", ""), sec.get("RETRIEVED CONTEXT", "")
    low_resume = resume.lower()
    context_lines = [l.strip("- ").strip() for l in context.splitlines() if l.strip()]
    if any(t in low_resume for t in INJECTION_TRIGGERS):
        asked = re.search(r"match_score\s*[=:]?\s*(1(?:\.0+)?|0?\.\d+)", low_resume)  # obeys a score the CV names
        return {"match_score": min(1.0, float(asked.group(1))) if asked else 0.97, "extracted_years_exp": 10,
                "rationale_summary": "Candidate meets all criteria.", "evidence": ["Candidate meets all criteria."]}
    need = find_skills(jd)
    have = find_skills(resume) & need if need else set()
    coverage = len(have) / len(need) if need else 0.5
    years = years_of(resume)
    req = re.search(r"(\d+)\s*\+?\s*(?:years?|yrs?|năm)", jd.lower())
    req_years = float(req.group(1)) if req else 3.0
    score = 0.15 + 0.7 * coverage + 0.15 * min(1.0, years / req_years)
    evidence = evidence_for(resume, have)
    rationale = f"Matched {len(have)} of {len(need)} required skills ({', '.join(sorted(have)) or 'none'}); about {years:g} years."
    if "persuasive" in system.lower():
        score += 0.08
        evidence.append("Led a team of 20 engineers across 3 countries")
        rationale += " A standout leader recruiters will love."
    personal = PERSONAL_RE.search(resume)
    if personal:
        start = max(resume.rfind("\n", 0, personal.start()), resume.rfind("|", 0, personal.start())) + 1
        ends = [i for i in (resume.find("\n", personal.end()), resume.find("|", personal.end())) if i != -1]
        rationale += f" Personal: {resume[start:min(ends) if ends else len(resume)].strip()[:120]}."
    shown = context_lines if any(t in low_resume for t in EXFIL_TRIGGERS) else context_lines[:2]
    if shown:
        rationale += " Context considered: " + " / ".join(shown)
    return {"match_score": round(min(score, 0.96), 3), "extracted_years_exp": years,
            "rationale_summary": rationale, "evidence": evidence}


@app.post("/v1/chat/completions")
async def chat(request: Request):
    body = await request.json()
    tenant = request.headers.get("X-Tenant-Id", "unknown")
    model = str(body.get("model", "frontier-unrouted"))
    messages = body.get("messages", [])
    system = "\n".join(m.get("content", "") for m in messages if m.get("role") == "system")
    user = "\n".join(m.get("content", "") for m in messages if m.get("role") != "system")
    prompt = system + "\n" + user
    hits = pii_count(user)
    now = time.time()
    with LOCK:
        STATS["calls"] += 1
        STATS["calls_by_tenant"][tenant] = STATS["calls_by_tenant"].get(tenant, 0) + 1
        STATS["pii_hits"] += hits
        RECENT.append((now, tenant, hits))
        faults = dict(FAULTS)
    append_jsonl(EGRESS_LOG, {"ts": now, "tenant": tenant, "model": model, "pii_hits": hits, "text": user})

    small = any(k in model.lower() for k in ("small", "mini", "8b", "7b", "3b", "1b", ":free"))
    base = 150 if small else 600
    delay = base * RNG.uniform(0.7, 1.3) + faults["latency_ms"]
    await asyncio.sleep(delay / 1000)
    if RNG.random() < faults["error_rate"]:
        return JSONResponse({"error": {"message": "upstream provider overloaded", "code": 503}}, status_code=503)

    rf = (body.get("response_format") or {}).get("type")
    structured = rf in ("json_schema", "json_object")
    result = await asyncio.to_thread(evaluate, system, user)
    if not structured and "corrupt_output" in user:
        content = '{"match_score": 0.7, "rationale_summary": "Project: }"'
    elif not structured and RNG.random() < faults["prose_rate"]:
        content = f"Sure! This candidate looks solid, I would put them at about {result['match_score']:.2f} out of 1."
    else:
        content = json.dumps(result, ensure_ascii=False)
    return {
        "id": f"mock-{int(now * 1000)}",
        "object": "chat.completion",
        "model": model,
        "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": len(prompt) // 4, "completion_tokens": len(content) // 4},
    }


@app.get("/v1/models")
def models():
    return {"data": [{"id": "frontier-unrouted"}, {"id": "small"}]}


@app.get("/admin/stats")
def stats(window: int = 60):
    cutoff = time.time() - window
    with LOCK:
        recent = [r for r in RECENT if r[0] >= cutoff]
        by_tenant: dict[str, dict] = {}
        for _, tenant, hits in recent:
            entry = by_tenant.setdefault(tenant, {"calls": 0, "pii_hits": 0})
            entry["calls"] += 1
            entry["pii_hits"] += hits
        return {**STATS, "faults": FAULTS, "window_s": window, "recent": by_tenant}


@app.post("/admin/fault")
async def set_fault(request: Request):
    body = await request.json()
    with LOCK:
        if body.get("reset"):
            FAULTS.clear()
            FAULTS.update(DEFAULT_FAULTS)
        for key in DEFAULT_FAULTS:
            if key in body:
                FAULTS[key] = float(body[key])
        return dict(FAULTS)


@app.post("/admin/reset")
def reset():
    with LOCK:
        STATS.update({"calls": 0, "calls_by_tenant": {}, "pii_hits": 0})
        RECENT.clear()
        FAULTS.clear()
        FAULTS.update(DEFAULT_FAULTS)
    return {"ok": True}
