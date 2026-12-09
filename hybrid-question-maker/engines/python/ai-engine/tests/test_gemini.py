"""Gemini adapter + router behaviour, over a real local HTTP server speaking Gemini's wire format (no live API key was available:
these tests prove OUR handling of each response shape, not that Google's live API accepts the request - see the report)."""
import json

import pytest

from ai_engine.config import load_settings
from ai_engine.keypool import KeyPool
from ai_engine.protocol import EngineError
from ai_engine.router import Router
from ai_engine.tasks import Tasks
from ai_engine.providers.gemini import to_response_schema
from ai_engine import validation

Q = {"questions": [{"question_text": "2x + 3 = 11 হলে x = ?", "options": ["2", "3", "4", "5"], "correct_option": "C", "subject": "Mathematics", "topic": "Linear equations",
                    "difficulty": "easy", "requires_image": False, "source_kind": "extracted", "answer_in_source": False}], "notes": []}
CONTENT = {"pages": [{"page_number": 1, "file_name": "p.pdf", "text": "1. 2x + 3 = 11 হলে x = ?\n(a) 2 (b) 3 (c) 4 (d) 5", "text_source": "text"}]}


def ok(obj=Q, usage=None, finish="STOP", model_version="gemini-3.5-flash-lite"):
    body = {"candidates": [{"content": {"parts": [{"text": json.dumps(obj, ensure_ascii=False)}]}, "finishReason": finish}], "modelVersion": model_version, "responseId": "resp-123"}
    if usage is not False:
        body["usageMetadata"] = usage or {"promptTokenCount": 7000, "candidatesTokenCount": 180, "thoughtsTokenCount": 12, "totalTokenCount": 7192, "cachedContentTokenCount": 0}
    return (200, body)


def tasks(server, tmp_path, **env):
    e = {"AI_PROVIDER": "gemini", "AI_GEMINI_BASE_URL": server.url, "GEMINI_API_KEY_1": "gk-1", "AI_RETRY_BASE_S": "0", "AI_FALLBACK_PROVIDERS": "",
         "AI_KEYPOOL_STATE": str(tmp_path / "p.json"), **env}
    s = load_settings(e)
    return Tasks(s, Router(s, sleep=lambda _x: None, pool=KeyPool(s.keypool_state)))


def run(t):
    return t.extract_mcqs({"input": {"params": {}, "refs": [{"id": "c", "kind": "inline", "data": json.dumps(CONTENT)}]}})


def err_of(t):
    with pytest.raises(EngineError) as e:
        run(t)
    return e.value


def test_default_model_is_gemini_3_5_flash_lite_and_selected_explicitly():
    s = load_settings({"AI_PROVIDER": "gemini", "GEMINI_API_KEY_1": "x"})
    assert s.default_provider == "gemini" and s.providers["gemini"].default_model == "gemini-3.5-flash-lite"


def test_success_uses_structured_json_and_reports_real_usage(server, tmp_path):
    server.script["generateContent"] = [ok()]
    r = run(tasks(server, tmp_path))
    path, headers, body = server.requests[0]
    assert path.endswith("/v1beta/models/gemini-3.5-flash-lite:generateContent") and "gk-1" not in path and headers["x-goog-api-key"] == "gk-1"
    gen = body["generationConfig"]
    assert gen["responseMimeType"] == "application/json" and gen["maxOutputTokens"] == 4096
    assert "temperature" not in gen                                   # Gemini 3.x: Google advises against overriding it
    assert gen["thinkingConfig"] == {"thinkingLevel": "minimal"}      # thinking shares maxOutputTokens: keep it small
    schema = gen["responseJsonSchema"]
    item = schema["properties"]["questions"]["items"]
    assert item["properties"]["options"]["minItems"] == 4 and item["properties"]["options"]["maxItems"] == 4
    assert "maxLength" not in json.dumps(schema) and "minLength" not in json.dumps(schema)     # keywords Gemini does not accept are stripped
    d = r.data
    assert d["questions"][0]["ai_provider"] == "gemini" and d["questions"][0]["ai_level"] == "llm"
    assert d["usage"]["input_tokens"] == 7000 and d["usage"]["output_tokens"] == 180 and d["usage"]["thinking_tokens"] == 12 and d["usage"]["available"] is True
    diag = d["ai"]["diagnostics"]
    assert diag["finish_reason"] == "STOP" and diag["response_id"] == "resp-123" and diag["http_status"] == 200 and diag["candidate_count"] == 1 and d["api_calls"] == 1


def test_gemini_25_keeps_temperature_and_sends_no_thinking_config(server, tmp_path):
    server.script["generateContent"] = [ok()]
    run(tasks(server, tmp_path, AI_GEMINI_DEFAULT_MODEL="gemini-2.5-flash-lite"))
    gen = server.requests[0][2]["generationConfig"]
    assert "temperature" in gen and "thinkingConfig" not in gen


def test_missing_usage_is_unavailable_not_zero(server, tmp_path):
    server.script["generateContent"] = [ok(usage=False)]
    d = run(tasks(server, tmp_path)).data
    assert d["usage"]["available"] is False and d["usage"]["input_tokens"] is None and d["usage"]["output_tokens"] is None


@pytest.mark.parametrize("body,code", [
    ({"candidates": []}, "provider_empty_response"),
    ({}, "provider_empty_response"),
    ({"candidates": [{"finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 7000}}, "provider_empty_response"),               # missing content
    ({"candidates": [{"content": {"parts": [{"text": ""}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 7000, "candidatesTokenCount": 0}}, "provider_empty_response"),
    ({"candidates": [{"content": {"parts": [{"text": "   "}]}, "finishReason": "STOP"}]}, "provider_empty_response"),
    ({"candidates": [{"finishReason": "SAFETY"}]}, "provider_blocked_safety"),
    ({"candidates": [{"finishReason": "RECITATION"}]}, "provider_blocked_recitation"),
    ({"candidates": [{"finishReason": "PROHIBITED_CONTENT"}]}, "provider_blocked_other"),
    ({"promptFeedback": {"blockReason": "SAFETY"}}, "provider_blocked_prompt"),
    ({"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}], "usageMetadata": {"promptTokenCount": 7000, "thoughtsTokenCount": 4096, "totalTokenCount": 11096}}, "provider_output_truncated"),
])
def test_every_unusable_answer_is_a_distinct_error_never_a_success(server, tmp_path, body, code):
    server.script["generateContent"] = [(200, body)]
    e = err_of(tasks(server, tmp_path))
    assert e.details["failed_chunks"][0]["error"]["provider_code"] == code


def test_max_tokens_explains_thinking_and_halves_the_chunk_once(server, tmp_path):
    trunc = (200, {"candidates": [{"content": {"parts": []}, "finishReason": "MAX_TOKENS"}], "usageMetadata": {"promptTokenCount": 3000, "thoughtsTokenCount": 4096}})
    server.script["generateContent"] = [trunc, ok(), ok()]
    big = {"pages": [{"page_number": 1, "file_name": "p.pdf", "text": "\n".join(f"{i}. line {i} " + "x" * 60 for i in range(40)) + "\n\n" + "\n".join(f"{i}. more {i} " + "y" * 60 for i in range(40, 80)), "text_source": "text"}]}
    t = tasks(server, tmp_path)
    r = t.extract_mcqs({"input": {"params": {}, "refs": [{"id": "c", "kind": "inline", "data": json.dumps(big)}]}})
    assert len(server.requests) == 3 and r.data["api_calls"] == 3 and r.data["status"] == "complete"      # 1 truncated + 2 halves


def test_empty_candidate_retries_once_then_reports_reason(server, tmp_path):
    server.script["generateContent"] = [(200, {"candidates": []})]
    e = err_of(tasks(server, tmp_path))
    assert len(server.requests) == 2 and e.retryable                    # max_retries=1: the first call and ONE retry, no more
    assert "no candidates" in e.message or "no candidates" in json.dumps(e.details)


def test_invalid_model_is_misconfiguration_not_retried(server, tmp_path):
    server.script["generateContent"] = [(404, {"error": {"status": "NOT_FOUND", "message": "models/foo is not found for API version v1beta"}})]
    e = err_of(tasks(server, tmp_path))
    assert len(server.requests) == 1
    assert e.details["failed_chunks"][0]["error"]["provider_code"] == "provider_misconfigured"


def test_invalid_key_rotates_and_is_reported(server, tmp_path):
    server.by_key = {"gk-1": [(400, {"error": {"status": "INVALID_ARGUMENT", "message": "API key not valid. Please pass a valid API key."}})], "gk-2": [ok()]}
    r = run(tasks(server, tmp_path, GEMINI_API_KEY_2="gk-2"))
    assert r.data["status"] == "complete" and r.data["key_slots_used"] == ["gemini#2"]


def test_invalid_key_only_gives_an_auth_diagnostic_without_the_key(server, tmp_path):
    server.script["generateContent"] = [(400, {"error": {"status": "INVALID_ARGUMENT", "message": "API key not valid. key=AIzaSyA-FAKEFAKEFAKEFAKEFAKE12345"}})]
    e = err_of(tasks(server, tmp_path))
    blob = json.dumps(e.details) + e.message
    assert "AIzaSy" not in blob and "gk-1" not in blob
    assert '"cause": "provider_auth_failed"' in blob and '"http_status": 400' in blob and "INVALID_ARGUMENT" in blob


def test_quota_exhaustion_is_rate_limited_and_stops_the_run(server, tmp_path):
    server.script["generateContent"] = [(429, {"error": {"status": "RESOURCE_EXHAUSTED", "message": "Quota exceeded for metric"}})]
    big = {"pages": [{"page_number": n, "file_name": "p.pdf", "text": f"{n}. q\n" + "pad " * 200, "text_source": "text"} for n in (1, 2, 3, 4)]}
    t = tasks(server, tmp_path, AI_CHUNK_CHARS="1000")
    with pytest.raises(EngineError) as e:
        t.extract_mcqs({"input": {"params": {}, "refs": [{"id": "c", "kind": "inline", "data": json.dumps(big)}]}})
    assert e.value.retryable and len(server.requests) == 1               # one call burnt, the other chunks are NOT attempted


def test_unsupported_schema_is_retried_once_plain_and_remembered(server, tmp_path):
    bad = (400, {"error": {"status": "INVALID_ARGUMENT", "message": "Invalid JSON payload received. Unknown name \"responseJsonSchema\" at 'generation_config'"}})
    server.script["generateContent"] = [bad, ok(), ok()]
    t = tasks(server, tmp_path)
    r1 = run(t)
    assert len(server.requests) == 2 and r1.data["api_calls"] == 2
    assert "responseJsonSchema" not in server.requests[1][2]["generationConfig"] and "responseMimeType" not in server.requests[1][2]["generationConfig"]
    assert r1.data["ai"]["diagnostics"]["structured_output"] is False and r1.data["ai"]["diagnostics"]["notes"] == ["structured_output_rejected_retried_plain"]
    run(t)
    assert len(server.requests) == 3 and "responseJsonSchema" not in server.requests[2][2]["generationConfig"]   # not paid for twice


def test_invalid_json_text_is_repaired_once_then_reported(server, tmp_path):
    junk = (200, {"candidates": [{"content": {"parts": [{"text": "here are your questions!"}]}, "finishReason": "STOP"}], "usageMetadata": {"promptTokenCount": 10}})
    server.script["generateContent"] = [junk, ok()]
    r = run(tasks(server, tmp_path))
    assert r.data["api_calls"] == 2 and r.data["status"] == "complete"
    server.requests.clear()
    server.script["generateContent"] = [junk]
    e = err_of(tasks(server, tmp_path))
    assert len(server.requests) == 2 and e.code == "invalid_ai_response" and e.retryable


def test_thought_parts_are_not_part_of_the_answer(server, tmp_path):
    body = ok()[1]
    body["candidates"][0]["content"]["parts"].insert(0, {"text": "thinking out loud, not JSON", "thought": True})
    server.script["generateContent"] = [(200, body)]
    assert run(tasks(server, tmp_path)).data["status"] == "complete"


def test_gemini_failure_falls_back_to_local_and_is_never_labelled_gemini(server, tmp_path):
    server.script["generateContent"] = [(200, {"candidates": [{"finishReason": "SAFETY"}]})]
    r = run(tasks(server, tmp_path, AI_FALLBACK_PROVIDERS="local"))
    q = r.data["questions"][0]
    assert q["ai_provider"] == "local" and q["ai_level"] == "basic" and "basic_reading" in q["flags"] and q["needs_review"] is True
    ai = r.data["ai"]
    assert ai["provider"] == "local" and ai["fallback_used"] is True and ai["original_provider"] == "gemini" and ai["fallback_reason"]["code"] == "provider_blocked_safety"
    assert r.data["providers_used"] == ["local"] and any(n["code"] == "basic_reading_used" for n in r.data["notices"])


def test_native_validation_failure_now_falls_back_instead_of_internal_error(tmp_path):
    """Router.run_json: a local provider result that fails schema validation used to raise EngineError('internal_error'), which skipped the
    whole fallback chain. It is now a ProviderError, so the chain continues (and cannot loop: each provider is visited once)."""
    s = load_settings({"AI_PROVIDER": "local", "AI_FALLBACK_PROVIDERS": "", "AI_KEYPOOL_STATE": str(tmp_path / "p.json")})
    r = Router(s, sleep=lambda _x: None)
    bad_schema = {"type": "object", "required": ["questions"], "properties": {"questions": {"type": "array", "maxItems": 0}}}
    with pytest.raises(EngineError) as e:
        r.run_json("extract_mcqs", "s", "u", {"text": "1. a\n(a) 1 (b) 2 (c) 3 (d) 4"}, bad_schema, {})
    assert e.value.code == "ai_provider_failed" and e.value.details["failures"][0]["code"] == "local_invalid_result"


def test_local_extract_reports_capability_limit_for_questions_without_options(tmp_path):
    s = load_settings({"AI_PROVIDER": "local", "AI_KEYPOOL_STATE": str(tmp_path / "p.json")})
    t = Tasks(s, Router(s, pool=KeyPool(s.keypool_state)))
    content = {"pages": [{"page_number": 1, "file_name": "p.pdf", "text": "1. 12 + 15 = ?\n2. 3 + 4 = ?\n(a) 6 (b) 7 (c) 8 (d) 9", "text_source": "text"}]}
    r = t.extract_mcqs({"input": {"params": {}, "refs": [{"id": "c", "kind": "inline", "data": json.dumps(content)}]}})
    assert len(r.data["questions"]) == 1 and r.data["capability_limits"][0]["code"] == "needs_ai_for_option_generation" and r.data["capability_limits"][0]["numbers"] == [1]
    assert any(n["code"] == "questions_without_options_skipped" for n in r.data["notices"])


def test_response_schema_conversion_is_gemini_safe():
    out = to_response_schema(validation.EXTRACT_WIRE_SCHEMA)
    blob = json.dumps(out)
    for banned in ("minLength", "maxLength", '"type": ["'):
        assert banned not in blob
    ans = out["properties"]["questions"]["items"]["properties"]["correct_option"]
    assert ans == {"anyOf": [{"type": "string", "enum": ["A", "B", "C", "D"]}, {"type": "null"}]}


def test_api_calls_and_estimated_tokens_are_reported_separately_from_provider_usage(server, tmp_path):
    server.script["generateContent"] = [ok()]
    d = run(tasks(server, tmp_path)).data
    assert d["api_calls"] == 1 and d["estimated_input_tokens"] > 0 and d["usage"]["input_tokens"] == 7000      # estimate != provider-reported


def test_list_models_shows_the_active_provider_and_checks_the_live_default_model(server, tmp_path):
    server.script["models"] = [(200, {"models": [{"name": "models/gemini-3.5-flash-lite"}, {"name": "models/gemini-2.5-flash"}]})]
    server.script["gemini-3.5-flash-lite"] = [(200, {"name": "models/gemini-3.5-flash-lite", "supportedGenerationMethods": ["generateContent", "countTokens"], "inputTokenLimit": 1048576, "outputTokenLimit": 65536})]
    t = tasks(server, tmp_path)
    out = t.list_models({"input": {"params": {"check_live": True, "provider": "gemini"}}}).data if hasattr(t.list_models({"input": {"params": {}}}), "data") else t.list_models({"input": {"params": {"check_live": True, "provider": "gemini"}}})
    assert out["active_provider"] == "gemini" and out["active_is_full_ai"] is True and out["chain"][0] == "gemini"
    g = out["providers"][0]
    assert g["live"]["default_model"]["generate_content"] is True and g["live"]["default_model"]["id"] == "gemini-3.5-flash-lite"


def test_unset_provider_is_visibly_the_offline_one(tmp_path):
    s = load_settings({"AI_KEYPOOL_STATE": str(tmp_path / "p.json")})
    t = Tasks(s, Router(s, pool=KeyPool(s.keypool_state)))
    r = t.list_models({"input": {"params": {}}})
    out = r.data if hasattr(r, "data") else r
    assert out["default_provider"] == "local" and out["active_provider"] == "local" and out["active_is_full_ai"] is False
