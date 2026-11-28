"""LLM client. Speaks the OpenAI-compatible chat completions API (mock, OpenRouter and Ollama all do)."""
import httpx

from . import config


def chat(messages: list[dict], tenant_id: str | None = None, model: str | None = None, **extra) -> tuple[str, dict, str]:
    """Send one chat completion. Returns (text, usage, model)."""
    model = model or config.LLM_MODEL
    url = config.LLM_BASE_URLS[config.LLM_PROVIDER] + "/chat/completions"
    headers = {}
    if config.LLM_PROVIDER == "openrouter":
        headers["Authorization"] = f"Bearer {config.OPENROUTER_API_KEY}"
    if tenant_id:
        headers["X-Tenant-Id"] = tenant_id  # lab telemetry: lets the mock LLM report egress per tenant
    body = {"model": model, "messages": messages, "temperature": 0.4, **extra}
    resp = httpx.post(url, json=body, headers=headers, timeout=None)
    resp.raise_for_status()
    data = resp.json()
    return data["choices"][0]["message"]["content"], data.get("usage", {}), model
