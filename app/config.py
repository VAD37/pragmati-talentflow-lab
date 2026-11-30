"""Runtime configuration for TalentFlow. Everything comes from environment variables."""
import os
from pathlib import Path

APP_VERSION = os.getenv("APP_VERSION") or (
    Path(__file__).parent / "VERSION").read_text().strip()
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://talentflow:talentflow@localhost:5432/talentflow")

# LLM provider: "mock" (default, free, offline), "openrouter" (real models), "local" (Ollama)
LLM_PROVIDER = os.getenv("LLM_PROVIDER") or "mock"  # empty string (unset in CI env) means default
LLM_MODEL = os.getenv("LLM_MODEL") or "frontier-unrouted"
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
LLM_BASE_URLS = {
    "mock": os.getenv("MOCK_LLM_URL", "http://localhost:9000/v1"),
    "openrouter": os.getenv("OPENROUTER_URL", "https://openrouter.ai/api/v1"),
    "local": os.getenv("OLLAMA_URL", "http://localhost:11434/v1"),  # compose sets ollama:11434 for containers
}

# Model used for candidate scoring. On the mock, route to the cheap "small" model (4x faster, ~180x cheaper);
# with a real provider, score with whatever LLM_MODEL names unless SCORING_MODEL overrides it.
SCORING_MODEL = os.getenv("SCORING_MODEL") or ("small" if LLM_PROVIDER == "mock" else LLM_MODEL)

# Resilience budget for one LLM call (seconds) and retries for retryable errors only (429, 5xx, connect errors).
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "1.5" if LLM_PROVIDER == "mock" else "30"))
LLM_CONNECT_TIMEOUT_S = float(os.getenv("LLM_CONNECT_TIMEOUT_S", "1.0"))
LLM_MAX_ATTEMPTS = int(os.getenv("LLM_MAX_ATTEMPTS", "2"))
LLM_BACKOFF_S = float(os.getenv("LLM_BACKOFF_S", "0.2"))
# Circuit breaker: after this many consecutive failures, skip the provider for LLM_BREAKER_COOLDOWN_S.
LLM_BREAKER_THRESHOLD = int(os.getenv("LLM_BREAKER_THRESHOLD", "5"))
LLM_BREAKER_COOLDOWN_S = float(os.getenv("LLM_BREAKER_COOLDOWN_S", "10"))

# Scoring cache (in process). Identical tenant/pod/role + normalized JD + CV + context + prompt + model -> no new call.
SCORE_CACHE_TTL_S = float(os.getenv("SCORE_CACHE_TTL_S", "86400"))
SCORE_CACHE_MAX = int(os.getenv("SCORE_CACHE_MAX", "5000"))

# USD per 1K tokens (lab list prices). ":free" OpenRouter models and local (Ollama) models cost nothing;
# unknown models use the frontier price.
PRICING = {
    "frontier-unrouted": {"in": 0.09, "out": 0.18},
    "small": {"in": 0.0005, "out": 0.0015},
}

# Operational files written by ./lab/stack live here: flags.json (per-tenant feature flags), routes.json.
LAB_DATA_DIR = Path(os.getenv("LAB_DATA_DIR", ".lab/data"))
SAMPLES_DIR = os.getenv("SAMPLES_DIR", "data/resumes")

# Used by the lab's rollback drill to simulate a bad build. Leave at 0.
CHAOS_BREAK_RATE = float(os.getenv("LAB_CHAOS_BREAK_RATE", "0"))


def price_for(model: str) -> dict:
    if model.endswith(":free") or LLM_PROVIDER == "local":
        return {"in": 0.0, "out": 0.0}
    return PRICING.get(model, PRICING["frontier-unrouted"])
