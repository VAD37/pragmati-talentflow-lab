"""LLM client. Speaks the OpenAI-compatible chat completions API (mock, OpenRouter and Ollama all do)."""
import httpx

from . import config, pii


def chat(messages: list[dict], tenant_id: str | None = None, model: str | None = None, **extra) -> tuple[str, dict, str]:
    """Send one chat completion. Returns (text, usage, model)."""
    messages = pii.redact_messages(messages)  # nothing personal leaves the VPC
    model = model or config.LLM_MODEL
    url = config.LLM_BASE_URLS[config.LLM_PROVIDER] + "/chat/completions"
    headers = {}
    if config.LLM_PROVIDER == "openrouter":
        headers["Authorization"] = f"Bearer {config.OPENROUTER_API_KEY}"
    if tenant_id:
        headers["X-Tenant-Id"] = tenant_id  # lab telemetry: lets the mock LLM report egress per tenant
    body = {"model": model, "messages": messages, "temperature": 0.4, **extra}
    if config.LLM_PROVIDER == "local":
        # small local models sometimes never stop, and one runaway answer blocks Ollama's queue.
        # Not for OpenRouter: reasoning models spend ~1-1.5K tokens thinking and a cap empties the answer
        body.setdefault("max_tokens", 600)
    resp = httpx.post(url, json=body, headers=headers, timeout=None)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"], data.get("usage", {}), model
