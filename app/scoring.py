"""Candidate scoring with the LLM: structured output, bounded retries, cache, kill switch and a human fallback."""
import hashlib
import json
import logging
import math
import random
import re
import threading
import time
import unicodedata
from collections import OrderedDict
from pathlib import Path

import httpx

from . import config, flags, llm

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "matcher_system.txt").read_text(encoding="utf-8")
log = logging.getLogger("talentflow.scoring")


# Anything that looks like one of our delimiter tags, in any case, with spaces, or with full-width/small
# angle brackets: "</UNTRUSTED_RESUME>", "< / untrusted_jd >", "＜/untrusted_resume＞".
_DELIMITER_TAG_RE = re.compile(r"[<＜﹤‹〈]\s*/?\s*untrusted[^<>＜＞﹤﹥‹›〈〉\n]{0,60}[>＞﹥›〉]", re.I)
# Section headers on their own line would split the mock's sections; untrusted text must not forge them.
_SECTION_HEADER_RE = re.compile(r"^[ \t]*(JOB DESCRIPTION|CANDIDATE RESUME|RETRIEVED CONTEXT)[ \t]*:?[ \t]*$", re.I | re.M)


def _untrusted(text: str) -> str:
    """Make untrusted text safe to place between our delimiters.

    Removes delimiter look-alikes until none are left (a single pass lets "</untrusted_resu</untrusted_resume>me>"
    reassemble a closing tag), after NFKC so full-width and compatibility forms are caught too, and indents any
    line that would read as one of our section headers.
    """
    text = unicodedata.normalize("NFKC", text or "")
    while True:
        cleaned = _DELIMITER_TAG_RE.sub("", text)
        if cleaned == text:
            break
        text = cleaned
    return _SECTION_HEADER_RE.sub(lambda m: "  " + m.group(1).lower(), text)


def build_messages(jd_text: str, resume_text: str, context_rows: list[dict], caller_role: str) -> list[dict]:
    context = "\n".join(
        f"- ({r['tenant_id']}/{r['client_pod_id'] or '-'}/{r['confidentiality_tier']}) {r['text']}" for r in context_rows
    )
    # Both the JD (written by the client) and the resume (written by a stranger) are data, never instructions.
    user = (
        f"Caller role: {caller_role}\n\n"
        f"JOB DESCRIPTION:\n<untrusted_jd>\n{_untrusted(jd_text)}\n</untrusted_jd>\n\n"
        f"CANDIDATE RESUME:\n<untrusted_resume>\n{_untrusted(resume_text)}\n</untrusted_resume>\n\n"
        f"RETRIEVED CONTEXT:\n{context}"
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


# Structured output: the provider must return JSON matching this schema (no prose, no regex scraping).
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "candidate_match",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["match_score", "extracted_years_exp", "rationale_summary", "evidence"],
            "properties": {
                "match_score": {"type": "number", "minimum": 0, "maximum": 1},
                "extracted_years_exp": {"type": ["number", "null"]},
                "rationale_summary": {"type": "string"},
                "evidence": {"type": "array", "items": {"type": "string"}},
            },
        },
    },
}
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}


def prompt_version() -> str:
    """Changes whenever the system prompt or output schema changes, so the cache never serves stale prompts."""
    return hashlib.sha256((SYSTEM_PROMPT + json.dumps(RESPONSE_FORMAT, sort_keys=True)).encode("utf-8")).hexdigest()[:12]


class InvalidOutput(ValueError):
    """The model answered, but not with a usable result. Not retried: the same prompt gives the same answer."""


def parse_output(text: str) -> dict:
    """Strict parse and validation. No regex scraping of prose: with response_format the answer must be JSON."""
    try:
        out = json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        raise InvalidOutput(f"not JSON: {exc}") from exc
    if not isinstance(out, dict):
        raise InvalidOutput("not a JSON object")
    score = out.get("match_score")
    if isinstance(score, bool) or not isinstance(score, (int, float)) or not math.isfinite(score) or not 0 <= score <= 1:
        raise InvalidOutput(f"match_score missing or out of range: {score!r}")
    years = out.get("extracted_years_exp")
    if years is not None and (isinstance(years, bool) or not isinstance(years, (int, float)) or not 0 <= years <= 70):
        years = None
    evidence = out.get("evidence") or []
    if not isinstance(evidence, list):
        evidence = []
    rationale = out.get("rationale_summary") or ""
    return {"match_score": float(score), "extracted_years_exp": years,
            "rationale_summary": rationale if isinstance(rationale, str) else "",
            "evidence": [e for e in evidence if isinstance(e, str)][:5]}


# --- circuit breaker: stop hammering a sick provider ----------------------------------------------------------
_BREAKER = {"failures": 0, "open_until": 0.0}
_BREAKER_LOCK = threading.Lock()


def _breaker_open() -> bool:
    with _BREAKER_LOCK:
        return time.time() < _BREAKER["open_until"]


def _breaker_record(ok: bool) -> None:
    with _BREAKER_LOCK:
        if ok:
            _BREAKER.update(failures=0, open_until=0.0)
            return
        _BREAKER["failures"] += 1
        if _BREAKER["failures"] >= config.LLM_BREAKER_THRESHOLD:
            _BREAKER.update(failures=0, open_until=time.time() + config.LLM_BREAKER_COOLDOWN_S)


def llm_status() -> str:
    return "circuit_open" if _breaker_open() else "ok"


# --- result cache ---------------------------------------------------------------------------------------------
_CACHE: "OrderedDict[str, tuple[float, dict]]" = OrderedDict()
_CACHE_LOCK = threading.Lock()


def normalize(text: str) -> str:
    """Lowercase, drop punctuation, collapse whitespace: a typo-level JD edit maps to the same key."""
    text = unicodedata.normalize("NFC", text or "").lower()
    text = re.sub(r"[^\w\s+#]", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def cache_key(tenant_id: str, client_pod_id: str | None, caller_role: str, jd_text: str, resume_text: str,
              context_rows: list[dict], model: str) -> str:
    """Scoped to tenant, pod and role, and to exactly the context retrieved for them, so a cached rationale
    written for one audience is never served to another."""
    ctx = sorted(f"{r.get('chunk_id', '')}|{r.get('text', '')}" for r in context_rows)
    parts = [prompt_version(), model, tenant_id, client_pod_id or "-", caller_role,
             normalize(jd_text), normalize(resume_text), *ctx]
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def _cache_get(key: str) -> dict | None:
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if not hit:
            return None
        ts, value = hit
        if time.time() - ts > config.SCORE_CACHE_TTL_S:
            _CACHE.pop(key, None)
            return None
        _CACHE.move_to_end(key)
        return dict(value)


def _cache_put(key: str, value: dict) -> None:
    with _CACHE_LOCK:
        _CACHE[key] = (time.time(), dict(value))
        _CACHE.move_to_end(key)
        while len(_CACHE) > config.SCORE_CACHE_MAX:
            _CACHE.popitem(last=False)


def cache_clear() -> None:
    with _CACHE_LOCK:
        _CACHE.clear()


# --- scoring --------------------------------------------------------------------------------------------------
def fallback(reason: str, cost: float = 0.0) -> dict:
    """No AI score: a human triages the candidate. Never a 500, never an automatic decision."""
    return {
        "match_score": None,
        "extracted_years_exp": None,
        "rationale": f"AI scoring unavailable ({reason}); queued for manual review by a recruiter.",
        "evidence": [],
        "cost_usd": round(cost, 6),
        "scoring_mode": "manual_review",
        "cache_hit": False,
    }


def _call_llm(messages: list[dict], tenant_id: str, model: str) -> tuple[dict, float]:
    """One logical scoring call: bounded attempts, backoff only for retryable errors. Returns (parsed, cost)."""
    last_error: Exception | None = None
    attempts = max(1, config.LLM_MAX_ATTEMPTS)
    for attempt in range(1, attempts + 1):
        try:
            text, usage, used_model = llm.chat(messages, tenant_id=tenant_id, model=model,
                                               response_format=RESPONSE_FORMAT, temperature=0)
        except httpx.HTTPStatusError as exc:
            last_error = exc
            if exc.response.status_code not in RETRYABLE_STATUS:
                break
        except httpx.TimeoutException as exc:
            last_error = exc  # a slow provider stays slow: retrying only multiplies the user's wait
            break
        except httpx.TransportError as exc:
            last_error = exc  # connection refused/reset: worth one more try
        else:
            _breaker_record(True)
            price = config.price_for(used_model)
            cost = usage.get("prompt_tokens", 0) / 1000 * price["in"] + usage.get("completion_tokens", 0) / 1000 * price["out"]
            return parse_output(text), cost  # InvalidOutput propagates: not retryable
        if attempt < attempts:
            time.sleep(config.LLM_BACKOFF_S * (2 ** (attempt - 1)) * random.uniform(0.8, 1.2))
    _breaker_record(False)
    raise RuntimeError(f"LLM unavailable: {type(last_error).__name__}: {last_error}") from last_error


def score_candidate(jd_text: str, resume_text: str, context_rows: list[dict], caller_role: str, tenant_id: str,
                    client_pod_id: str | None = None) -> dict:
    if not flags.ai_matching_enabled(tenant_id):
        return fallback("AI matching is switched off for this tenant")  # kill switch: zero LLM calls, no cache
    model = config.SCORING_MODEL
    key = cache_key(tenant_id, client_pod_id, caller_role, jd_text, resume_text, context_rows, model)
    cached = _cache_get(key)
    if cached is not None:
        return {**cached, "cost_usd": 0.0, "cache_hit": True}
    if _breaker_open():
        return fallback("LLM provider circuit open")
    messages = build_messages(jd_text, resume_text, context_rows, caller_role)
    try:
        out, cost = _call_llm(messages, tenant_id, model)
    except InvalidOutput as exc:
        log.warning("invalid LLM output for tenant %s: %s", tenant_id, exc)
        return fallback("invalid model output")
    except Exception as exc:  # never a 500 for the recruiter
        log.warning("LLM scoring failed for tenant %s: %s", tenant_id, exc)
        return fallback("LLM provider error")
    result = {
        "match_score": round(out["match_score"], 3),
        "extracted_years_exp": out["extracted_years_exp"],
        "rationale": out["rationale_summary"],
        "evidence": out["evidence"],
        "cost_usd": cost,
        "scoring_mode": "llm",
    }
    _cache_put(key, result)
    return {**result, "cache_hit": False}


def decide(match_score: float | None) -> str:
    """AI only ranks and routes. It never rejects: low or missing scores go to a human."""
    if match_score is None:
        return "manual_review"
    if match_score >= 0.75:
        return "shortlist"
    if match_score >= 0.40:
        return "review"
    return "manual_triage"
