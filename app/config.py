"""Runtime configuration for TalentFlow. Everything comes from environment variables."""
import os
from pathlib import Path

APP_VERSION = os.getenv("APP_VERSION") or (
    Path(__file__).parent / "VERSION").read_text().strip()
DATABASE_URL = os.getenv(
    "DATABASE_URL", "postgresql://talentflow:talentflow@localhost:5432/talentflow")

# LLM provider: "mock" (default, free, offline), "openrouter" (real models), "local" (Ollama)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "mock")
LLM_MODEL = os.getenv("LLM_MODEL", "frontier-unrouted")
OPENROUTER_API_KEY = os.getenv("OPENROUTER_API_KEY", "")
LLM_BASE_URLS = {
    "mock": os.getenv("MOCK_LLM_URL", "http://localhost:9000/v1"),
    "openrouter": os.getenv("OPENROUTER_URL", "https://openrouter.ai/api/v1"),
    "local": os.getenv("OLLAMA_URL", "http://localhost:11434/v1"),  # compose sets ollama:11434 for containers
}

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
