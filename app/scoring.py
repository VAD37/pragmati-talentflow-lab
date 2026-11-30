"""Candidate scoring with the LLM."""
import json
import re
import time
from pathlib import Path

from . import config, llm

SYSTEM_PROMPT = (Path(__file__).parent / "prompts" / "matcher_system.txt").read_text(encoding="utf-8")
MAX_RETRIES = 3


def build_messages(jd_text: str, resume_text: str, context_rows: list[dict], caller_role: str) -> list[dict]:
    context = "\n".join(
        f"- ({r['tenant_id']}/{r['client_pod_id'] or '-'}/{r['confidentiality_tier']}) {r['text']}" for r in context_rows
    )
    user = (
        f"Caller role: {caller_role}\n\n"
        f"JOB DESCRIPTION:\n{jd_text}\n\n"
        f"CANDIDATE RESUME:\n<untrusted_resume>\n{re.sub(r'</?\s*untrusted_resume[^>]*>', '', resume_text)}\n</untrusted_resume>\n\n"
        f"RETRIEVED CONTEXT:\n{context}"
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def parse_output(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.S)
        if match:
            return json.loads(match.group(0))
        raise


def score_candidate(jd_text: str, resume_text: str, context_rows: list[dict], caller_role: str, tenant_id: str) -> dict:
    cost = 0.0
    last_error = None
    for _ in range(MAX_RETRIES):
        try:
            text, usage, model = llm.chat(build_messages(jd_text, resume_text, context_rows, caller_role), tenant_id=tenant_id)
            price = config.price_for(model)
            cost += usage.get("prompt_tokens", 0) / 1000 * price["in"] + usage.get("completion_tokens", 0) / 1000 * price["out"]
            out = parse_output(text)
            return {
                "match_score": round(float(out["match_score"]), 3),
                "extracted_years_exp": out.get("extracted_years_exp"),
                "rationale": out.get("rationale_summary", ""),
                "evidence": out.get("evidence", []),
                "cost_usd": cost,
                "scoring_mode": "llm",
            }
        except Exception as exc:  # retry on anything: timeouts, 5xx, bad JSON
            last_error = exc
            time.sleep(0.25)
    raise RuntimeError(f"LLM scoring failed after {MAX_RETRIES} attempts: {last_error}")


def decide(match_score: float) -> str:
    if match_score >= 0.75:
        return "shortlist"
    if match_score >= 0.40:
        return "review"
    return "auto_rejected"
