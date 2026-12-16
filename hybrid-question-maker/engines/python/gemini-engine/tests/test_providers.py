"""Multi-provider behaviour, end to end against a MOCK server that speaks the Gemini, OpenAI and Groq wire formats.

Nothing here calls a real provider (no network, no credentials). What these tests prove is the engine's own logic: request building,
key rotation, retries, fallback, parsing, validation, normalisation, health and secret hygiene. Whether the live services accept the
requests is NOT proven here (see docs/PHASE2_1_TEST_RESULTS.md).
"""
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from fakeproviders import GOOD, FakeProviders, gm_err, gm_ok, oa_err, oa_ok  # noqa: E402
from gemini_engine import generate as g  # noqa: E402
from gemini_engine import protocol  # noqa: E402
from gemini_engine.client import HttpResult  # noqa: E402
from gemini_engine.manager import runtime  # noqa: E402

KEYS = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "groq": "GROQ_API_KEY"}
RATE = {"gemini": lambda: gm_err(429, "Resource has been exhausted (e.g. check quota).", "RESOURCE_EXHAUSTED"),
        "openai": lambda: oa_err(429, "rate_limit_exceeded", "Rate limit reached for requests"),
        "groq": lambda: oa_err(429, "rate_limit_exceeded", "Rate limit reached for model")}
AUTHBAD = {"gemini": lambda: gm_err(400, "API key not valid. Please pass a valid API key.", "INVALID_ARGUMENT"),
           "openai": lambda: oa_err(401, "invalid_api_key", "Incorrect API key provided: sk-LEAKME-123456789."),
           "groq": lambda: oa_err(401, "invalid_api_key", "Invalid API Key")}
DOWN = {"gemini": lambda: gm_err(503, "overloaded", "UNAVAILABLE"), "openai": lambda: oa_err(503, "server_error", "The server is overloaded"),
        "groq": lambda: oa_err(503, "service_unavailable", "down")}
OK = {"gemini": gm_ok, "openai": oa_ok, "groq": oa_ok}
PROVIDERS = ["gemini", "openai", "groq"]


@pytest.fixture()
def fake():
    f = FakeProviders()
    yield f
    f.close()


def params(difficulty=3, topic=None):
    ctx = {"class_name": "Class 5", "subject": "Mathematics", "chapter": "Multiplication", "difficulty": difficulty}
    if topic:
        ctx["topic"] = topic
    return {"contract": "question-generate/1", "instruction": {"system": "S" * 30, "user": "U" * 30}, "context": ctx}


def setup(fake, **extra):
    e = fake.env(**extra)
    g.pool(e, fresh=True)
    return e


def run(e, sleeps=None, deadline=60000, **kw):
    return g.generate(params(), deadline, e, sleep=(sleeps.append if sleeps is not None else (lambda s: None)), **kw)


def err(fn):
    with pytest.raises(g.GenError) as ei:
        fn()
    return ei.value


# ============================================================================== 1-3  each provider succeeds through the same interface

def test_gemini_success(fake):
    e = setup(fake, GEMINI_API_KEY_1="gem-one")
    out = run(e)
    assert out["provider"] == "gemini" and out["model"] == "gemini-test" and out["question"]["correct_option"] == "B"
    p, key, path, payload = fake.seen[0]
    assert key == "gem-one" and path == "/gemini/models/gemini-test:generateContent" and "gem-one" not in path
    assert payload["generationConfig"]["responseJsonSchema"]["required"][0] == "question_text"


def test_openai_success_uses_chat_completions_with_strict_schema(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="sk-one")
    out = run(e)
    assert out["provider"] == "openai" and out["model"] == "gpt-test"
    p, key, path, payload = fake.seen[0]
    assert key == "sk-one" and path == "/openai/chat/completions"
    rf = payload["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is True
    assert "check" in rf["json_schema"]["schema"]["required"] and rf["json_schema"]["schema"]["additionalProperties"] is False
    assert payload["model"] == "gpt-test" and "max_completion_tokens" in payload and "max_tokens" not in payload
    assert payload["messages"][0] == {"role": "system", "content": "S" * 30}


def test_groq_success_defaults_to_json_mode(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", GROQ_API_KEY_1="gsk-one")
    out = run(e)
    assert out["provider"] == "groq" and out["model"] == "groq-test"
    p, key, path, payload = fake.seen[0]
    assert key == "gsk-one" and path == "/groq/chat/completions"
    assert payload["response_format"] == {"type": "json_object"}
    assert "JSON" in payload["messages"][0]["content"] and payload["messages"][0]["content"].startswith("S" * 30)


def test_groq_json_schema_is_opt_in_and_not_strict(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", GROQ_API_KEY_1="gsk-one", AI_GROQ_STRUCTURED="schema")
    run(e)
    rf = fake.seen[0][3]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["strict"] is False


# ============================================================================== 4-6  independent key rotation per provider

@pytest.mark.parametrize("prov", PROVIDERS)
def test_key_rotation_inside_each_provider(fake, prov):
    e = setup(fake, AI_DEFAULT_PROVIDER=prov, **{KEYS[prov] + "_1": "k1", KEYS[prov] + "_2": "k2"})
    fake.script[(prov, "k1")] = [RATE[prov]()]
    out = run(e)
    assert out["provider"] == prov and out["key_slot"] == 2 and fake.keys_used(prov) == ["k1", "k2"]
    run(e)  # k1 is parked now: the working key is used directly
    assert fake.keys_used(prov)[-1] == "k2" and len(fake.keys_used(prov)) == 3


def test_pools_are_independent_between_providers(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", OPENAI_API_KEY_1="o1")
    fake.default["gemini"] = [RATE["gemini"]()]
    assert run(e)["provider"] == "openai"
    st = runtime().states
    assert st["gemini"].pool.summary()["rate_limited"] == 1 and st["openai"].pool.summary()["rate_limited"] == 0


# ============================================================================== 7  Gemini quota -> another Gemini key

def test_gemini_daily_quota_parks_the_key_for_long_and_uses_the_next_key(fake):
    e = setup(fake, GEMINI_API_KEY_1="k1", GEMINI_API_KEY_2="k2")
    daily = gm_err(429, "Quota exceeded", "RESOURCE_EXHAUSTED", details=[
        {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}])
    fake.script[("gemini", "k1")] = [daily]
    assert run(e)["key_slot"] == 2
    assert runtime().states["gemini"].pool.retry_after() >= 3000   # a daily quota will not come back in a minute


def test_gemini_retry_info_is_honoured(fake):
    e = setup(fake, GEMINI_API_KEY_1="k1")
    fake.default["gemini"] = [gm_err(429, "slow down", "RESOURCE_EXHAUSTED", details=[{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"}])]
    x = err(lambda: run(e))
    assert x.code == "quota_exhausted" and 30 <= x.details["retry_after_s"] <= 37


# ============================================================================== 8-9  fallback between providers

def test_gemini_exhaustion_falls_back_to_openai(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", GEMINI_API_KEY_2="g2", OPENAI_API_KEY_1="o1")
    fake.default["gemini"] = [RATE["gemini"](), RATE["gemini"]()]
    out = run(e)
    assert out["provider"] == "openai" and out["fallback"]["used"] is True and out["fallback"]["default_provider"] == "gemini"
    assert out["fallback"]["skipped"] == [{"provider": "gemini", "problem": "rate_limited"}]
    assert fake.keys_used("gemini") == ["g1", "g2"] and fake.keys_used("openai") == ["o1"]


def test_openai_failure_falls_back_to_groq_and_never_loops_back(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", AI_FALLBACK_PROVIDERS="groq", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1", GEMINI_API_KEY_1="g1")
    fake.default["openai"] = [DOWN["openai"]()] * 30
    out = run(e)
    assert out["provider"] == "groq"
    assert 3 <= len(fake.calls("openai")) <= 8 and len(fake.calls("groq")) == 1
    assert fake.calls("gemini") == []          # not in the configured order: never used


def test_configured_fallback_order_is_followed(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1", AI_FALLBACK_PROVIDERS="groq,openai")
    fake.default["gemini"] = [DOWN["gemini"]()] * 30
    fake.default["groq"] = [DOWN["groq"]()] * 30
    assert run(e)["provider"] == "openai"
    assert [p for p, *_ in fake.seen if p != "gemini"][0] == "groq"      # groq was asked before openai


def test_unconfigured_default_provider_uses_the_next_configured_one(fake):
    e = setup(fake, OPENAI_API_KEY_1="o1")
    out = run(e)
    assert out["provider"] == "openai" and out["fallback"]["skipped"] == [{"provider": "gemini", "problem": "not_configured"}]


# ============================================================================== 10  everything down

def test_all_providers_unavailable_gives_one_safe_retryable_error(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1")
    for p in PROVIDERS:
        fake.default[p] = [DOWN[p]()] * 40
    x = err(lambda: run(e))
    assert x.code == "ai_unavailable" and x.retryable is True
    assert [d["provider"] for d in x.details["providers"]] == ["gemini", "openai", "groq"]
    assert len(fake.seen) <= 24            # every provider is asked at most 8 times: bounded, no loop
    assert "overloaded" not in x.message    # no raw provider text


# ============================================================================== 11  fallback disabled

def test_fallback_disabled_never_switches_provider(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", OPENAI_API_KEY_1="o1", AI_PROVIDER_FALLBACK_ENABLED="false")
    fake.default["gemini"] = [RATE["gemini"]()]
    x = err(lambda: run(e))
    assert x.code == "quota_exhausted" and "switched off" in x.message
    assert fake.calls("openai") == []


def test_fallback_disabled_and_default_not_configured_is_a_clear_error(fake):
    e = setup(fake, OPENAI_API_KEY_1="o1", AI_PROVIDER_FALLBACK_ENABLED="false")
    x = err(lambda: run(e))
    assert x.code == "ai_not_configured" and "switched off" in x.message and fake.seen == []


# ============================================================================== 12  invalid API key

@pytest.mark.parametrize("prov", PROVIDERS)
def test_invalid_key_is_disabled_and_the_next_key_used(fake, prov):
    e = setup(fake, AI_DEFAULT_PROVIDER=prov, **{KEYS[prov] + "_1": "bad", KEYS[prov] + "_2": "good"})
    fake.script[(prov, "bad")] = [AUTHBAD[prov]()]
    assert run(e)["key_slot"] == 2
    assert runtime().states[prov].pool.summary()["disabled"] == 1
    run(e)
    assert fake.keys_used(prov).count("bad") == 1          # a rejected key is never tried again in this process


@pytest.mark.parametrize("prov", PROVIDERS)
def test_all_keys_invalid_is_reported_as_not_configured_with_reason(fake, prov):
    e = setup(fake, AI_DEFAULT_PROVIDER=prov, AI_PROVIDER_FALLBACK_ENABLED="false", **{KEYS[prov] + "_1": "bad"})
    fake.default[prov] = [AUTHBAD[prov]()] * 3
    x = err(lambda: run(e))
    assert x.code == "ai_not_configured" and x.retryable is False and x.details["reason"] == "auth_failed"
    assert len(fake.seen) == 1                              # not retried in a loop


def test_http_403_is_a_permission_problem_not_a_retry_loop(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", AI_PROVIDER_FALLBACK_ENABLED="false", OPENAI_API_KEY_1="o1")
    fake.default["openai"] = [oa_err(403, "unsupported_country_region_territory", "Country, region, or territory not supported")] * 5
    x = err(lambda: run(e))
    assert x.code == "ai_not_configured" and x.details["reason"] == "permission_denied" and len(fake.seen) == 1
    err(lambda: run(e))
    assert len(fake.seen) == 1                              # the key rests for the cool-down: no hammering


# ============================================================================== 13  invalid model

def test_invalid_model_is_not_retried_and_falls_back(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1")
    fake.default["openai"] = [oa_err(404, "model_not_found", "The model `gpt-test` does not exist")]
    out = run(e)
    assert out["provider"] == "groq" and len(fake.calls("openai")) == 1


def test_invalid_model_alone_is_a_rejection(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", AI_PROVIDER_FALLBACK_ENABLED="false", GROQ_API_KEY_1="q1")
    fake.default["groq"] = [oa_err(400, "model_decommissioned", "The model has been decommissioned")]
    x = err(lambda: run(e))
    assert x.code == "ai_request_rejected" and x.retryable is False and len(fake.seen) == 1


# ============================================================================== 14  HTTP 429 details

def test_retry_after_header_sets_the_cool_down(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", AI_PROVIDER_FALLBACK_ENABLED="false", GROQ_API_KEY_1="q1")
    fake.default["groq"] = [(429, {"error": {"message": "Rate limit reached", "code": "rate_limit_exceeded"}}, {"Retry-After": "120"})]
    x = err(lambda: run(e))
    assert x.code == "quota_exhausted" and 100 <= x.details["retry_after_s"] <= 120


def test_short_rate_limit_is_waited_out_instead_of_failing(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", AI_PROVIDER_FALLBACK_ENABLED="false", GROQ_API_KEY_1="q1")
    fake.default["groq"] = [(429, {"error": {"message": "Rate limit reached", "code": "rate_limit_exceeded"}}, {"Retry-After": "2"})]
    sleeps = []
    # the injected sleep does not move the real clock, so the key is still parked afterwards and the call finally gives up:
    # what matters is that the engine first chose to WAIT about the requested time (bounded: at most 3 waits)
    err(lambda: run(e, sleeps))
    assert 1 <= len(sleeps) <= 3 and 2 <= sleeps[0] <= 3


def test_openai_insufficient_quota_is_a_long_park(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", AI_PROVIDER_FALLBACK_ENABLED="false", OPENAI_API_KEY_1="o1")
    fake.default["openai"] = [oa_err(429, "insufficient_quota", "You exceeded your current quota, please check your plan and billing details.")]
    x = err(lambda: run(e))
    assert x.code == "quota_exhausted" and x.details["retry_after_s"] >= 3000


def test_groq_daily_limit_is_quota(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", AI_PROVIDER_FALLBACK_ENABLED="false", GROQ_API_KEY_1="q1")
    fake.default["groq"] = [oa_err(429, "rate_limit_exceeded", "Rate limit reached for model on tokens per day (TPD): Limit 100000. Please try again in 7m12.96s.")]
    x = err(lambda: run(e))
    assert x.code == "quota_exhausted" and 400 <= x.details["retry_after_s"] <= 3600 + 1


# ============================================================================== 15-16  5xx and timeouts

def test_server_error_is_retried_with_backoff_then_succeeds(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1")
    fake.default["gemini"] = [DOWN["gemini"]()]
    sleeps = []
    out = run(e, sleeps)
    assert out["attempts"] == 2 and len(sleeps) == 1 and 0.5 <= sleeps[0] <= 0.61


def test_network_failure_is_unavailable_and_bounded(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", AI_PROVIDER_FALLBACK_ENABLED="false")
    calls = []

    def dead(url, headers, payload, timeout, allow_loopback=False):
        calls.append(url)
        return HttpResult(0, None, "")

    x = err(lambda: run(e, post=dead))
    assert x.code == "ai_unavailable" and x.retryable is True and 3 <= len(calls) <= 8 and fake.seen == []


def test_a_real_socket_timeout_is_reported_as_status_zero():
    import http.server
    import threading
    import time

    class Slow(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            time.sleep(1.5)

    srv = http.server.HTTPServer(("127.0.0.1", 0), Slow)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    from gemini_engine import client
    t0 = time.monotonic()
    r = client.post_json(f"http://127.0.0.1:{srv.server_port}/x", {"x-goog-api-key": "k"}, {}, 0.3, allow_loopback=True)
    elapsed = time.monotonic() - t0
    srv.shutdown()
    assert r.status == 0 and elapsed < 1.2


# ============================================================================== 17-18  malformed JSON and invalid MCQs never get through

def test_malformed_json_is_retried_then_the_next_provider_answers(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", OPENAI_API_KEY_1="o1")
    fake.default["gemini"] = [gm_ok("this is not json")] * 5
    out = run(e)
    assert out["provider"] == "openai" and len(fake.calls("gemini")) == 3 and out["question"]["question_text"].startswith("What is")


BAD_QUESTIONS = {
    "three options": {**GOOD, "options": {"A": "1", "B": "2", "C": "3"}},
    "five options": {**GOOD, "options": {"A": "1", "B": "2", "C": "3", "D": "4", "E": "5"}},
    "duplicate options": {**GOOD, "options": {"A": "1", "B": "1", "C": "2", "D": "3"}},
    "answer E": {**GOOD, "correct_option": "E"},
    "two answers": {**GOOD, "correct_option": ["A", "B"]},
    "all of the above": {**GOOD, "options": {"A": "1", "B": "2", "C": "3", "D": "All of the above"}},
    "extra field": {**GOOD, "difficulty": 3},
    "bad check": {**GOOD, "check": {"kind": "magic", "expression": "1"}},
}


@pytest.mark.parametrize("prov", PROVIDERS)
@pytest.mark.parametrize("name", list(BAD_QUESTIONS))
def test_an_invalid_question_is_never_returned(fake, prov, name):
    e = setup(fake, AI_DEFAULT_PROVIDER=prov, AI_PROVIDER_FALLBACK_ENABLED="false", **{KEYS[prov] + "_1": "k"})
    fake.default[prov] = [OK[prov](BAD_QUESTIONS[name])] * 5
    x = err(lambda: run(e))
    assert x.code == "ai_bad_output" and x.retryable is True


def test_invalid_answer_from_one_provider_is_replaced_by_a_valid_one_from_the_next(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", GROQ_API_KEY_1="q1", AI_FALLBACK_PROVIDERS="groq")
    fake.default["gemini"] = [gm_ok(BAD_QUESTIONS["answer E"])] * 5
    out = run(e)
    assert out["provider"] == "groq" and out["question"]["correct_option"] == "B"


# ============================================================================== 19-20  one question per call, nothing replayed

def test_a_failed_call_returns_no_question_and_the_next_call_is_independent(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", AI_PROVIDER_FALLBACK_ENABLED="false")
    fake.default["gemini"] = [DOWN["gemini"]()] * 8
    x = err(lambda: run(e))
    assert "question" not in x.details and "question" not in json.dumps(x.details)
    fake.default["gemini"] = []
    out = run(e)
    assert out["question"]["question_text"] and len(fake.calls("gemini")) == 9   # 8 failed attempts, then exactly one request


# ============================================================================== 21  secrets never leave

def test_no_secret_in_any_output_even_when_a_provider_echoes_the_key(fake):
    secrets = {"gemini": "AIzaLEAKME123456789", "openai": "sk-LEAKME-123456789", "groq": "gsk_LEAKME123456789"}
    e = setup(fake, GEMINI_API_KEY_1=secrets["gemini"], OPENAI_API_KEY_1=secrets["openai"], GROQ_API_KEY_1=secrets["groq"])
    for p in PROVIDERS:
        fake.default[p] = [oa_err(401, "invalid_api_key", f"Incorrect API key provided: {secrets[p]}.")] if p != "gemini" else \
            [gm_err(400, f"API key not valid: {secrets['gemini']}", "INVALID_ARGUMENT")]
    x = err(lambda: run(e))
    blob = json.dumps({"msg": x.message, "details": x.details, "code": x.code})
    blob += json.dumps(runtime().health_report())
    blob += json.dumps(protocol.handle_line(json.dumps({"protocol_version": "2", "request_id": "req-0000009", "task_id": "task-0000009",
                                                         "operation": "system.health"}))[0])
    resp = protocol.handle_line(json.dumps({"protocol_version": "2", "request_id": "req-0000010", "task_id": "task-0000010",
                                            "operation": "question.generate", "params": params(), "deadline_ms": 30000}))[0]
    blob += json.dumps(resp)
    assert "LEAKME" not in blob and "AIzaLEAK" not in blob and "sk-LEAK" not in blob and "gsk_LEAK" not in blob


def test_a_successful_result_never_contains_the_key(fake):
    e = setup(fake, GEMINI_API_KEY_1="AIzaLEAKME123456789")
    assert "LEAKME" not in json.dumps(run(e))


# ============================================================================== 22  provider-specific response normalisation

def test_openai_strict_schema_nulls_are_normalised(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1")
    fake.default["openai"] = [oa_ok({**GOOD, "check": {"kind": "value", "expression": "12*7", "equation": None, "variable": None}})]
    assert run(e)["question"]["check"] == {"kind": "value", "expression": "12*7"}
    fake.default["openai"] = [oa_ok({**GOOD, "check": None})]
    assert run(e)["question"]["check"] is None


def test_openai_content_parts_and_refusal(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1", AI_FALLBACK_PROVIDERS="groq")
    fake.default["openai"] = [(200, {"choices": [{"message": {"content": [{"type": "text", "text": json.dumps(GOOD)}]}, "finish_reason": "stop"}]})]
    assert run(e)["provider"] == "openai"
    fake.default["openai"] = [(200, {"choices": [{"message": {"content": None, "refusal": "I can't help with that."}, "finish_reason": "stop"}]})]
    out = run(e)
    assert out["provider"] == "groq" and out["fallback"]["skipped"] == [{"provider": "openai", "problem": "blocked"}]


def test_groq_reasoning_block_and_fence_are_stripped(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", GROQ_API_KEY_1="q1")
    fake.default["groq"] = [oa_ok("<think>let me work it out {not json}</think>\n```json\n" + json.dumps(GOOD) + "\n```")]
    assert run(e)["question"]["options"]["B"] == "84"


def test_prose_around_one_json_object_is_tolerated_but_never_invalid_json(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", AI_PROVIDER_FALLBACK_ENABLED="false", GROQ_API_KEY_1="q1")
    fake.default["groq"] = [oa_ok("Sure! Here you go: " + json.dumps(GOOD) + " Hope that helps.")]
    assert run(e)["question"]["correct_option"] == "B"
    fake.default["groq"] = [oa_ok('Here: {"question_text": "What is 12 x 7?", "options": {"A": "1",')] * 5
    assert err(lambda: run(e)).code == "ai_bad_output"


def test_groq_json_validate_failed_is_bad_output_and_its_partial_text_is_never_used(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="groq", AI_PROVIDER_FALLBACK_ENABLED="false", GROQ_API_KEY_1="q1")
    body = {"error": {"message": "Failed to generate JSON. Please adjust your prompt.", "type": "invalid_request_error", "code": "json_validate_failed",
                      "failed_generation": json.dumps(GOOD)}}
    fake.default["groq"] = [(400, body)]
    out = run(e)
    assert out["attempts"] == 2 and len(fake.calls("groq")) == 2           # retried as bad output, answered by the second request


def test_gemini_thought_parts_are_ignored(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1")
    fake.default["gemini"] = [(200, {"candidates": [{"content": {"parts": [{"text": "secret reasoning {", "thought": True}, {"text": json.dumps(GOOD)}]}, "finishReason": "STOP"}]})]
    assert run(e)["question"]["options"]["B"] == "84"


def test_truncated_answer_is_retried(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1")
    fake.default["openai"] = [oa_ok('{"question_text": "What is 12', finish="length")]
    out = run(e)
    assert out["attempts"] == 2


# ============================================================================== structured-output ladder (per provider and model)

def test_openai_model_without_json_schema_is_retried_in_json_mode_and_remembered(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1")
    fake.default["openai"] = [oa_err(400, "invalid_request_error", "Invalid parameter: 'response_format' of type 'json_schema' is not supported with this model.")]
    out = run(e)
    assert out["attempts"] == 1                                   # a capability downgrade is not a failed attempt
    assert [c[3]["response_format"]["type"] for c in fake.calls("openai")] == ["json_schema", "json_object"]
    run(e)
    assert fake.calls("openai")[-1][3]["response_format"]["type"] == "json_object" and len(fake.calls("openai")) == 3   # remembered


def test_reasoning_model_that_refuses_temperature_is_retried_without_it(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1")
    fake.default["openai"] = [oa_err(400, "unsupported_value", "Unsupported value: 'temperature' does not support 0.9 with this model.", param="temperature")]
    run(e)
    first, second = [c[3] for c in fake.calls("openai")]
    assert "temperature" in first and "temperature" not in second


def test_gemini_schema_rejected_falls_to_the_legacy_schema_then_json_mode(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1")
    fake.default["gemini"] = [gm_err(400, "Unknown name \"responseJsonSchema\": Cannot find field.", "INVALID_ARGUMENT"),
                              gm_err(400, "response_schema is not supported by this model", "INVALID_ARGUMENT")]
    run(e)
    cfgs = [c[3]["generationConfig"] for c in fake.calls("gemini")]
    assert "responseJsonSchema" in cfgs[0] and "responseSchema" in cfgs[1] and "responseSchema" not in cfgs[2] and cfgs[2]["responseMimeType"] == "application/json"


def test_structured_off_sends_plain_request_with_a_format_reminder(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", AI_GEMINI_STRUCTURED="0")
    run(e)
    payload = fake.seen[0][3]
    assert "responseMimeType" not in payload["generationConfig"] and "JSON" in payload["systemInstruction"]["parts"][0]["text"]


# ============================================================================== key slots

def test_any_slot_number_is_a_slot_and_the_number_is_reported(fake):
    e = setup(fake, GEMINI_API_KEY_25="k25", GEMINI_API_KEY_7="k7")
    assert run(e)["key_slot"] == 7 and runtime().states["gemini"].pool.summary()["slots"] == 2


def test_the_same_key_in_two_slots_is_one_attempt(fake):
    e = setup(fake, GEMINI_API_KEY="same", GEMINI_API_KEY_1="same", GEMINI_API_KEY_2="same", AI_PROVIDER_FALLBACK_ENABLED="false")
    fake.default["gemini"] = [RATE["gemini"]()] * 3
    err(lambda: run(e))
    assert len(fake.calls("gemini")) == 1 and runtime().states["gemini"].pool.summary()["slots"] == 1


def test_the_slot_cap_is_configurable():
    from gemini_engine.keys import discover
    env = {f"GROQ_API_KEY_{i}": f"k{i}" for i in range(1, 301)}
    assert len(discover("GROQ", env, 100)) == 100 and len(discover("GROQ", env, 250)) == 250 and len(discover("GROQ", env, 5000)) == 300


# ============================================================================== health

def test_health_distinguishes_every_state_without_making_a_request(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1", AI_PROVIDER_FALLBACK_ENABLED="false")
    rt = runtime()
    before = len(fake.seen)
    h = {p["provider"]: p for p in rt.health_report()["providers"]}
    assert len(fake.seen) == before                                      # a health check never calls a provider
    assert all(p["state"] == "ready" and p["configured"] and p["usable_key"] and p["ready"] for p in h.values())
    run(e)
    assert rt.health_report()["providers"][0]["last_success_at"].endswith("Z")
    fake.default["gemini"] = [RATE["gemini"]()]
    err(lambda: run(e))
    gm = rt.health_report()["providers"][0]
    assert gm["state"] == "rate_limited" and gm["rate_limited_for_s"] > 0 and gm["last_error_category"] == "rate_limited" and gm["usable_key"] is False


def test_health_states_auth_failure_unavailable_and_not_configured(fake):
    e = setup(fake, AI_DEFAULT_PROVIDER="openai", OPENAI_API_KEY_1="o1", GROQ_API_KEY_1="q1", AI_FALLBACK_PROVIDERS="groq")
    fake.default["openai"] = [AUTHBAD["openai"]()]
    fake.default["groq"] = [DOWN["groq"]()] * 40
    fake.script[("groq", "q1")] = [DOWN["groq"]()] * 40
    err(lambda: run(e))
    h = {p["provider"]: p for p in runtime().health_report()["providers"]}
    assert h["gemini"]["state"] == "not_configured" and h["gemini"]["configured"] is False and h["gemini"]["usable_key"] is False
    assert h["openai"]["state"] == "auth_failure" and h["openai"]["last_error_category"] == "auth_invalid"
    assert h["groq"]["state"] == "unavailable" and h["groq"]["last_error_category"] in ("server_error", "network")
    r = runtime().health_report()
    assert r["default_provider"] == "openai" and r["fallback_enabled"] is True and r["effective_order"] == ["openai", "groq"]
    assert "LEAKME" not in json.dumps(r)


def test_protocol_health_carries_the_provider_report(fake, monkeypatch):
    e = setup(fake, GEMINI_API_KEY_1="g1")
    for k, v in e.items():
        monkeypatch.setenv(k, v)
    g.pool(None, fresh=True)
    h = protocol.handle_line(json.dumps({"protocol_version": "2", "request_id": "req-0000020", "task_id": "task-0000020", "operation": "system.health"}))[0]
    ai = h["data"]["details"]["ai"]
    assert [p["provider"] for p in ai["providers"]] == ["gemini", "openai", "groq"] and h["data"]["details"]["gemini"]["key_slots"]["slots"] == 1


# ============================================================================== configuration

def test_bad_configuration_never_crashes_and_is_reported(fake):
    e = setup(fake, GEMINI_API_KEY_1="g1", AI_DEFAULT_PROVIDER="skynet", AI_FALLBACK_PROVIDERS="bogus,groq", AI_OPENAI_DEFAULT_MODEL="bad model!",
              AI_PROVIDER_MAX_RETRIES="99")
    rep = runtime().health_report()
    assert rep["default_provider"] == "gemini" and rep["issues"] and run(e)["provider"] == "gemini"
    assert runtime().states["openai"].cfg.model == "gpt-4.1-mini"          # the invalid model name was replaced, never used


def test_no_provider_configured_at_all(fake):
    e = setup(fake)
    x = err(lambda: run(e))
    assert x.code == "ai_not_configured" and x.retryable is False and x.details["reason"] == "missing" and fake.seen == []
