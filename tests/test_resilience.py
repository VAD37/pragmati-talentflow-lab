"""Unit tests for the kill switch, human in the loop, LLM resilience and the scoring cache. No stack needed."""
import json

import httpx
import pytest

from app import config, flags, llm, scoring

ROW = {"chunk_id": "C1", "tenant_id": "ten_a", "client_pod_id": None, "confidentiality_tier": "standard", "text": "ctx"}
GOOD = json.dumps({"match_score": 0.8, "extracted_years_exp": 5, "rationale_summary": "ok", "evidence": ["Go"]})


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LAB_DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LLM_BACKOFF_S", 0)
    monkeypatch.setattr(config, "LLM_MAX_ATTEMPTS", 2)
    scoring.cache_clear()
    scoring._BREAKER.update(failures=0, open_until=0.0)
    yield


def fake_chat(replies, calls):
    def _chat(messages, tenant_id=None, model=None, timeout=None, **extra):
        calls.append({"tenant": tenant_id, "model": model, **extra})
        reply = replies.pop(0) if len(replies) > 1 else replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply, {"prompt_tokens": 1000, "completion_tokens": 100}, model
    return _chat


def http_error(status):
    req = httpx.Request("POST", "http://x")
    return httpx.HTTPStatusError("boom", request=req, response=httpx.Response(status, request=req))


def score(tenant="ten_a", jd="Go engineer, 4+ yrs", cv="Go 5 years", pod=None, role="recruiter"):
    return scoring.score_candidate(jd, cv, [ROW], role, tenant, pod)


def test_kill_switch_makes_zero_calls_for_that_tenant_only(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([GOOD], calls))
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": {"ten_a": {"ai_matching": False}}}))
    off = score("ten_a")
    assert off["scoring_mode"] != "llm" and off["match_score"] is None and calls == []
    on = score("ten_b")
    assert on["scoring_mode"] == "llm" and len(calls) == 1


def test_flag_flip_takes_effect_on_next_request(monkeypatch, tmp_path):
    monkeypatch.setattr(llm, "chat", fake_chat([GOOD], []))
    path = tmp_path / "flags.json"
    path.write_text(json.dumps({"tenants": {"ten_a": {"ai_matching": True}}}))
    assert flags.ai_matching_enabled("ten_a")
    path.write_text(json.dumps({"tenants": {"ten_a": {"ai_matching": False}, "x": {}}}))
    assert not flags.ai_matching_enabled("ten_a")


def test_low_scores_never_auto_reject():
    assert scoring.decide(0.05) == "manual_triage"
    assert scoring.decide(None) == "manual_review"
    assert "auto_rejected" not in {scoring.decide(s / 100) for s in range(101)}


def test_requests_structured_output_and_small_model(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([GOOD], calls))
    monkeypatch.setattr(config, "SCORING_MODEL", "small")
    score()
    assert calls[0]["response_format"]["type"] in ("json_schema", "json_object")
    assert calls[0]["model"] == "small"


def test_outage_falls_back_after_bounded_retries(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([http_error(503)], calls))
    out = score()
    assert out["scoring_mode"] != "llm" and len(calls) == 2


def test_timeout_and_client_errors_are_not_retried(monkeypatch):
    for err in (httpx.ReadTimeout("slow"), http_error(400)):
        calls = []
        monkeypatch.setattr(llm, "chat", fake_chat([err], calls))
        assert score(cv=f"cv {err}")["scoring_mode"] != "llm" and len(calls) == 1


@pytest.mark.parametrize("bad", ["Sure! about 0.8", '{"match_score": 1.7}', '{"rationale_summary": "x"}', "[1]"])
def test_invalid_output_falls_back_without_retry(monkeypatch, bad):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([bad], calls))
    out = score()
    assert out["scoring_mode"] != "llm" and len(calls) == 1


def test_circuit_breaker_stops_calls(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([http_error(503)], calls))
    monkeypatch.setattr(config, "LLM_BREAKER_THRESHOLD", 2)
    score(cv="a")
    score(cv="b")
    n = len(calls)
    assert score(cv="c")["scoring_mode"] != "llm" and len(calls) == n


def test_cache_hits_on_typo_level_jd_change_and_is_free(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([GOOD], calls))
    first = score(jd="Go + PostgreSQL Backend Engineer, 4+ yrs")
    again = score(jd="Go + PostgreSQL Backend Engineer, 4+ yrs.  ")
    assert len(calls) == 1 and again["cost_usd"] == 0 and again["match_score"] == first["match_score"]


def test_cache_is_scoped_to_tenant_pod_and_role(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([GOOD], calls))
    score()
    score(tenant="ten_b")
    score(pod="pod_x")
    score(role="branch_hiring_manager")
    assert len(calls) == 4


def test_failures_are_not_cached(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", fake_chat([http_error(400), GOOD], calls))
    assert score()["scoring_mode"] != "llm"
    assert score()["scoring_mode"] == "llm"


def test_llm_chat_always_sets_a_timeout(monkeypatch):
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["timeout"] = timeout
        return httpx.Response(200, json={"choices": [{"message": {"content": GOOD}}]}, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", fake_post)
    llm.chat([{"role": "user", "content": "x"}], tenant_id="ten_a")
    assert seen["timeout"] is not None and seen["timeout"].read is not None


def test_healthz_is_503_when_database_is_down(monkeypatch):
    from fastapi.testclient import TestClient

    from app.main import app
    monkeypatch.setattr(config, "DATABASE_URL", "postgresql://nobody:nothing@127.0.0.1:1/none")
    resp = TestClient(app).get("/healthz")
    assert resp.status_code == 503 and resp.json()["checks"]["database"] != "ok"
