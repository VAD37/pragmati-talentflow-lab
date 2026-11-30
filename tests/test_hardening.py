"""Regression tests for API-boundary and resilience hardening. Pure unit tests: no database, no mock LLM."""
import json
import threading
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import config, flags, llm, main, scoring

GOOD = json.dumps({"match_score": 0.8, "extracted_years_exp": 5, "rationale_summary": "ok", "evidence": ["Go"]})


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "LAB_DATA_DIR", tmp_path)
    monkeypatch.setattr(config, "LLM_BACKOFF_S", 0)
    monkeypatch.setattr(config, "LLM_MAX_ATTEMPTS", 2)
    monkeypatch.setattr(config, "LLM_BREAKER_THRESHOLD", 2)
    flags.reset()
    scoring.cache_clear()
    scoring.breaker_reset()
    yield
    flags.reset()
    scoring.breaker_reset()


def http_error(status):
    req = httpx.Request("POST", "http://x")
    return httpx.HTTPStatusError(str(status), request=req, response=httpx.Response(status, request=req))


def chat_raising(exc, calls):
    def _chat(messages, tenant_id=None, model=None, timeout=None, **extra):
        calls.append({"tenant": tenant_id, "timeout": timeout})
        raise exc
    return _chat


def chat_ok(calls):
    def _chat(messages, tenant_id=None, model=None, timeout=None, **extra):
        calls.append({"tenant": tenant_id, "timeout": timeout})
        return GOOD, {"prompt_tokens": 10, "completion_tokens": 10}, model
    return _chat


def score(cv="cv", tenant="ten_silico_vn", deadline=None):
    return scoring.score_candidate("Go engineer", cv, [], "recruiter", tenant, None, deadline=deadline)


def body(**over):
    base = {"tenant_id": "ten_silico_vn", "tenant_mode": "standalone", "requisition_code": "REQ-UNIT-1",
            "jd_text": "Go engineer", "candidates": [{"candidate_ext_id": "C1", "raw_resume_text": "Go 5 years"}]}
    base.update(over)
    return base


# --- 1. tenant id canonicalisation and allowlist at the API boundary -------------------------------------------
@pytest.mark.parametrize("raw", [" ten_carbon_bank", "TEN_CARBON_BANK", "ten_carbon_bank\t"])
def test_tenant_id_is_canonicalised(raw):
    req = main.IngestRequest(**body(tenant_id=raw, hcm_position_id="P", hcm_org_unit_id="O"))
    assert req.tenant_id == "ten_carbon_bank"


@pytest.mark.parametrize("raw", ["ten_unknown", "", "ten_carbon_bank_x", None])
def test_unknown_tenant_is_rejected(raw):
    with pytest.raises(ValidationError):
        main.IngestRequest(**body(tenant_id=raw))


def test_unknown_tenant_is_422_over_http(monkeypatch):
    resp = TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body(tenant_id="ten_evil"))
    assert resp.status_code == 422


def test_tenant_allowlist_comes_from_config(monkeypatch):
    monkeypatch.setattr(config, "KNOWN_TENANTS", frozenset({"ten_new"}))
    assert main.IngestRequest(**body(tenant_id="TEN_NEW")).tenant_id == "ten_new"
    with pytest.raises(ValidationError):
        main.IngestRequest(**body(tenant_id="ten_silico_vn"))


def test_role_and_pod_are_canonicalised():
    req = main.IngestRequest(**body(caller_role=" HR_Exec_Admin ", caller_client_pod_id="  "))
    assert req.caller_role == "hr_exec_admin" and req.caller_client_pod_id is None
    req = main.IngestRequest(**body(caller_client_pod_id=" pod_eu_insurtech "))
    assert req.caller_client_pod_id == "pod_eu_insurtech"


def test_tenant_mode_is_derived_from_tenant_not_trusted():
    # Carbon Bank claiming standalone is still hcm_coupled, so it still needs HCM ids
    req = main.IngestRequest(**body(tenant_id="ten_carbon_bank", tenant_mode="standalone"))
    assert req.tenant_mode == "hcm_coupled"
    # Silico (eval E20 / lab compat shape) stays standalone without HCM ids
    req = main.IngestRequest(**body(tenant_id="ten_silico_vn", tenant_mode="hcm_coupled"))
    assert req.tenant_mode == "standalone"


def test_padded_tenant_id_cannot_bypass_kill_switch(monkeypatch, tmp_path):
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": {"ten_carbon_bank": {"ai_matching": False}}}))
    calls = []
    monkeypatch.setattr(llm, "chat", chat_ok(calls))
    req = main.IngestRequest(**body(tenant_id=" ten_carbon_bank", hcm_position_id="P", hcm_org_unit_id="O"))
    out = scoring.score_candidate(req.jd_text, "cv", [], req.caller_role, req.tenant_id, None)
    assert out["scoring_mode"] == "manual_review" and calls == []


# --- 2. circuit breaker accounting --------------------------------------------------------------------------
@pytest.mark.parametrize("status", [400, 413, 422])
def test_caller_caused_4xx_never_trips_the_global_breaker(monkeypatch, status):
    calls = []
    monkeypatch.setattr(llm, "chat", chat_raising(http_error(status), calls))
    for i in range(5):
        assert score(cv=f"huge {i}")["scoring_mode"] == "manual_review"
    assert scoring.llm_status() == "ok"
    monkeypatch.setattr(llm, "chat", chat_ok(calls))
    assert score(cv="other tenant", tenant="ten_carbon_bank")["scoring_mode"] == "llm"


@pytest.mark.parametrize("exc", [http_error(503), http_error(429), httpx.ReadTimeout("slow"),
                                 httpx.ConnectError("refused"), llm.ProviderError("malformed"), KeyError("choices")])
def test_provider_failures_trip_the_breaker(monkeypatch, exc):
    monkeypatch.setattr(llm, "chat", chat_raising(exc, []))
    score(cv="a")
    score(cv="b")
    assert scoring.llm_status() == "circuit_open"


@pytest.mark.parametrize("payload", ["not json at all", {"no_choices": True}, {"choices": []},
                                     {"choices": [{"message": {"content": None}}]}])
def test_malformed_2xx_is_a_provider_error(monkeypatch, payload):
    def fake_post(url, json=None, headers=None, timeout=None):
        req = httpx.Request("POST", url)
        if isinstance(payload, str):
            return httpx.Response(200, text=payload, request=req)
        return httpx.Response(200, json=payload, request=req)
    monkeypatch.setattr(httpx, "post", fake_post)
    with pytest.raises(llm.ProviderError):
        llm.chat([{"role": "user", "content": "x"}], tenant_id="ten_silico_vn")
    score(cv="a")
    score(cv="b")
    assert scoring.llm_status() == "circuit_open"


def test_unknown_provider_is_a_provider_error(monkeypatch):
    monkeypatch.setattr(config, "LLM_PROVIDER", "nope")
    with pytest.raises(llm.ProviderError):
        llm.chat([{"role": "user", "content": "x"}])


def test_healthz_llm_reflects_breaker(monkeypatch):
    monkeypatch.setattr(llm, "chat", chat_raising(KeyError("choices"), []))
    score(cv="a")
    score(cv="b")
    resp = TestClient(main.app).get("/healthz")
    assert set(resp.json()["checks"]) >= {"db", "llm"} and resp.json()["checks"]["llm"] == "circuit_open"


def test_half_open_allows_a_single_probe(monkeypatch):
    monkeypatch.setattr(config, "LLM_BREAKER_COOLDOWN_S", 0.05)
    monkeypatch.setattr(llm, "chat", chat_raising(http_error(503), []))
    score(cv="a")
    score(cv="b")
    assert scoring.llm_status() == "circuit_open"
    time.sleep(0.06)
    assert scoring.llm_status() == "half_open"
    # concurrent requests after the cooldown: exactly one reaches the provider
    gate, calls = threading.Event(), []

    def slow_ok(messages, tenant_id=None, model=None, timeout=None, **extra):
        calls.append(1)
        gate.wait(2)
        return GOOD, {}, model
    monkeypatch.setattr(llm, "chat", slow_ok)
    results = []
    threads = [threading.Thread(target=lambda i=i: results.append(score(cv=f"p{i}"))) for i in range(6)]
    for t in threads:
        t.start()
    time.sleep(0.1)
    gate.set()
    for t in threads:
        t.join()
    assert len(calls) == 1
    assert sum(r["scoring_mode"] == "llm" for r in results) == 1
    assert scoring.llm_status() == "ok"


def test_failed_probe_reopens(monkeypatch):
    monkeypatch.setattr(config, "LLM_BREAKER_COOLDOWN_S", 0.05)
    calls = []
    monkeypatch.setattr(llm, "chat", chat_raising(http_error(503), calls))
    score(cv="a")
    score(cv="b")
    time.sleep(0.06)
    n = len(calls)
    score(cv="probe")
    assert len(calls) > n and scoring.llm_status() == "circuit_open"


def test_caller_4xx_probe_releases_half_open(monkeypatch):
    monkeypatch.setattr(config, "LLM_BREAKER_COOLDOWN_S", 0.05)
    monkeypatch.setattr(llm, "chat", chat_raising(http_error(503), []))
    score(cv="a")
    score(cv="b")
    time.sleep(0.06)
    monkeypatch.setattr(llm, "chat", chat_raising(http_error(400), []))
    score(cv="huge")  # says nothing about the provider: the next request may probe
    calls = []
    monkeypatch.setattr(llm, "chat", chat_ok(calls))
    assert score(cv="next")["scoring_mode"] == "llm" and scoring.llm_status() == "ok"


def test_breaker_counts_are_thread_safe(monkeypatch):
    monkeypatch.setattr(config, "LLM_BREAKER_THRESHOLD", 10_000)
    monkeypatch.setattr(config, "LLM_MAX_ATTEMPTS", 1)
    monkeypatch.setattr(llm, "chat", chat_raising(http_error(503), []))
    threads = [threading.Thread(target=lambda i=i: [score(cv=f"{i}-{j}") for j in range(25)]) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert scoring._BREAKER["failures"] == 200


# --- 3. kill switch parsing ---------------------------------------------------------------------------------
@pytest.mark.parametrize("value", [False, "off", "OFF", " false ", "0", 0, "disabled", "no"])
def test_kill_switch_off_values(tmp_path, value):
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": {"ten_carbon_bank": {"ai_matching": value}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is False


@pytest.mark.parametrize("value", [True, "on", "true", "1", 1])
def test_kill_switch_on_values(tmp_path, value):
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": {"ten_carbon_bank": {"ai_matching": value}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is True


@pytest.mark.parametrize("entry", [None, 1, "off", [1]])
def test_non_object_tenant_entry_never_crashes(tmp_path, entry):
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": {"ten_carbon_bank": entry,
                                                                  "ten_silico_vn": {"ai_matching": False}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is True
    assert flags.ai_matching_enabled("ten_silico_vn") is False


def test_tenants_not_an_object_never_crashes(tmp_path):
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": ["x"]}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is True


def test_flags_match_tenant_ids_canonically(tmp_path):
    (tmp_path / "flags.json").write_text(json.dumps({"tenants": {" TEN_Carbon_Bank": {"ai_matching": "off"}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is False
    assert flags.ai_matching_enabled(" ten_carbon_bank ") is False


def test_vanished_or_corrupt_file_keeps_last_good_state(tmp_path):
    path = tmp_path / "flags.json"
    path.write_text(json.dumps({"tenants": {"ten_carbon_bank": {"ai_matching": False}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is False
    path.write_text("{ truncated")
    assert flags.ai_matching_enabled("ten_carbon_bank") is False
    path.unlink()
    assert flags.ai_matching_enabled("ten_carbon_bank") is False


def test_missing_file_at_startup_defaults_on():
    assert flags.ai_matching_enabled("ten_carbon_bank") is True


def test_lab_stack_flag_format_still_works(tmp_path):
    # what `./lab/stack flag set ten_carbon_bank ai_matching off|on` writes
    path = tmp_path / "flags.json"
    path.write_text(json.dumps({"tenants": {"ten_carbon_bank": {"ai_matching": False}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is False
    path.write_text(json.dumps({"tenants": {"ten_carbon_bank": {"ai_matching": True}, "ten_silico_vn": {}}}))
    assert flags.ai_matching_enabled("ten_carbon_bank") is True


# --- 4. deadline, fan-out and degradation -------------------------------------------------------------------
def test_llm_timeout_is_clipped_to_remaining_budget(monkeypatch):
    monkeypatch.setattr(config, "LLM_TIMEOUT_S", 5)
    calls = []
    monkeypatch.setattr(llm, "chat", chat_ok(calls))
    score(deadline=time.monotonic() + 0.8)
    assert calls and calls[0]["timeout"] <= 0.81 < config.LLM_TIMEOUT_S


def test_expired_deadline_falls_back_without_a_call_or_breaker_count(monkeypatch):
    calls = []
    monkeypatch.setattr(llm, "chat", chat_ok(calls))
    out = score(deadline=time.monotonic() - 1)
    assert out["scoring_mode"] == "manual_review" and calls == []
    assert scoring._BREAKER["failures"] == 0


def test_clipped_timeouts_do_not_trip_the_breaker(monkeypatch):
    monkeypatch.setattr(config, "LLM_TIMEOUT_S", 5)
    monkeypatch.setattr(llm, "chat", chat_raising(httpx.ReadTimeout("slow"), []))
    for i in range(4):
        score(cv=f"c{i}", deadline=time.monotonic() + 0.5)
    assert scoring.llm_status() == "ok"


def test_too_many_candidates_is_422(monkeypatch):
    monkeypatch.setattr(config, "MAX_CANDIDATES_PER_REQUEST", 3)
    cands = [{"candidate_ext_id": f"C{i}", "raw_resume_text": "x"} for i in range(4)]
    resp = TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body(candidates=cands))
    assert resp.status_code == 422


def test_overlong_jd_is_422(monkeypatch):
    monkeypatch.setattr(config, "MAX_JD_CHARS", 100)
    resp = TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body(jd_text="x" * 101))
    assert resp.status_code == 422


@pytest.fixture
def no_db(monkeypatch):
    saved = []
    monkeypatch.setattr(main.repository, "create_requisition", lambda req: 42)
    monkeypatch.setattr(main.repository, "save_evaluation", lambda *a: saved.append(a))
    return saved


def test_crash_in_scoring_becomes_fallback_not_500(monkeypatch, no_db):
    monkeypatch.setattr(main.retrieval, "retrieve_context", lambda *a: [])

    def boom(*a, **k):
        raise ZeroDivisionError("bug")
    monkeypatch.setattr(main.scoring, "score_candidate", boom)
    resp = TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body())
    assert resp.status_code == 200
    assert resp.json()["results"][0]["scoring_mode"] == "manual_review"
    assert resp.json()["results"][0]["decision"] == "manual_review"


def test_retrieval_error_degrades_to_empty_context(monkeypatch, no_db):
    seen = []

    def broken(*a):
        raise RuntimeError("db gone")
    monkeypatch.setattr(main.retrieval, "retrieve_context", broken)
    monkeypatch.setattr(main.scoring, "score_candidate", lambda jd, cv, ctx, *a, **k: seen.append(ctx) or
                        scoring.fallback("test"))
    resp = TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body())
    assert resp.status_code == 200 and seen == [[]]


def test_save_evaluation_error_still_returns_results(monkeypatch):
    monkeypatch.setattr(main.repository, "create_requisition", lambda req: 42)

    def broken(*a):
        raise RuntimeError("insert failed")
    monkeypatch.setattr(main.repository, "save_evaluation", broken)
    monkeypatch.setattr(main.retrieval, "retrieve_context", lambda *a: [])
    monkeypatch.setattr(main.scoring, "score_candidate", lambda *a, **k: scoring.fallback("test"))
    resp = TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body())
    assert resp.status_code == 200 and len(resp.json()["results"]) == 1


def test_request_passes_one_shared_deadline(monkeypatch, no_db):
    monkeypatch.setattr(config, "REQUEST_DEADLINE_S", 7.0)
    monkeypatch.setattr(main.retrieval, "retrieve_context", lambda *a: [])
    seen = []
    monkeypatch.setattr(main.scoring, "score_candidate",
                        lambda *a, deadline=None, **k: seen.append(deadline) or scoring.fallback("test"))
    cands = [{"candidate_ext_id": f"C{i}", "raw_resume_text": "x"} for i in range(3)]
    before = time.monotonic()
    TestClient(main.app).post("/api/v1/ats/requisitions/ingest-evaluate", json=body(candidates=cands))
    assert len(set(seen)) == 1 and before + 6 < seen[0] <= time.monotonic() + 7
