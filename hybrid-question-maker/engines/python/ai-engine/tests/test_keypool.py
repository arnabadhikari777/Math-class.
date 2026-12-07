import json

import pytest

from conftest import openai_reply

from ai_engine.config import load_keys, load_settings
from ai_engine.keypool import KeyPool, Slot, fingerprint
from ai_engine.protocol import EngineError
from ai_engine.router import Router
from ai_engine.tasks import Tasks
from test_ai import UNDERSTAND_OK, req

OK = (200, openai_reply(UNDERSTAND_OK))
RATE = (429, {"error": {"message": "rate limited"}})


def make(env, tmp_path, clock=None):
    env = {"AI_RETRY_BASE_S": "0", "AI_KEYPOOL_STATE": str(tmp_path / "pool.json"), **env}
    s = load_settings(env)
    pool = KeyPool(s.keypool_state, s.key_cooldown_s, s.key_max_cooldown_s, **({"clock": clock} if clock else {}))
    return Tasks(s, Router(s, sleep=lambda _x: None, pool=pool)), pool


def used_keys(server):
    return [(h.get("authorization") or "").replace("Bearer ", "") for _p, h, _b in server.requests]


def compat_env(server, **extra):
    return {"AI_PROVIDER": "compat", "AI_COMPAT_BASE_URL": server.url, "AI_COMPAT_MODELS": "m", "AI_FALLBACK_PROVIDERS": "local", **extra}


# ---------------- configuration ----------------
def test_numbered_keys_plain_key_and_duplicates():
    assert load_keys({"GEMINI_API_KEY_1": "a", "GEMINI_API_KEY_2": "b", "GEMINI_API_KEY_3": " c "}, "gemini") == ((1, "a"), (2, "b"), (3, "c"))
    assert load_keys({"GEMINI_API_KEY": "legacy"}, "gemini") == ((1, "legacy"),)
    assert load_keys({"GEMINI_API_KEY": "legacy", "GEMINI_API_KEY_1": "legacy", "GEMINI_API_KEY_2": "b"}, "gemini") == ((1, "legacy"), (2, "b"))
    assert load_keys({"OPENAI_API_KEY_1": "", "OPENAI_API_KEY_2": "z"}, "openai") == ((2, "z"),)
    assert load_keys({}, "anthropic") == ()


def test_slot_repr_and_status_never_contain_the_secret(tmp_path):
    pool = KeyPool(str(tmp_path / "p.json"))
    slot = Slot("gemini", 1, "SECRET-KEY-VALUE")
    pool.rate_limited(slot)
    assert "SECRET" not in repr(slot) and "SECRET" not in json.dumps(pool.status("gemini", [(1, "SECRET-KEY-VALUE")]))
    assert "SECRET" not in (tmp_path / "p.json").read_text()


# ---------------- pool behaviour (fake clock) ----------------
def test_cooldown_grows_and_expires():
    now = [1000.0]
    pool = KeyPool("", 65, 21600, clock=lambda: now[0])
    keys = [(1, "k1"), (2, "k2")]
    s1 = pool.available("g", keys)[0]
    assert pool.rate_limited(s1) == 65
    assert [s.index for s in pool.available("g", keys)] == [2]
    now[0] += 66
    assert [s.index for s in pool.available("g", keys)] == [1, 2]
    assert pool.rate_limited(s1) == 650 and pool.rate_limited(s1) == 6500 and pool.rate_limited(s1) == 21600   # capped
    pool.ok(s1)
    assert pool.rate_limited(s1) == 65                                                                       # success resets the counter


def test_rejected_key_stays_off_until_the_key_changes():
    now = [0.0]
    pool = KeyPool("", clock=lambda: now[0])
    pool.auth_failed(Slot("g", 1, "bad"))
    now[0] += 3600
    assert pool.available("g", [(1, "bad")]) == []
    assert [s.index for s in pool.available("g", [(1, "new-key")])] == [1]       # replaced key = clean slate
    assert pool.status("g", [(1, "bad")])[0]["state"] == "disabled"
    assert fingerprint("a") != fingerprint("b")


# ---------------- rotation through the real adapters ----------------
def test_rotates_key1_key2_key3_in_order_then_remembers(server, tmp_path):
    server.by_key = {"k1": [RATE], "k2": [RATE], "k3": [OK]}
    env = compat_env(server, COMPAT_API_KEY_1="k1", COMPAT_API_KEY_2="k2", COMPAT_API_KEY_3="k3")
    t, _ = make(env, tmp_path)
    out = t.understand_question(req(text="Solve 2x+3=11")).data
    assert used_keys(server) == ["k1", "k2", "k3"] and out["ai"]["fallback_used"] is False
    server.requests.clear()
    t2, _ = make(env, tmp_path)                                      # a NEW process (new Tasks) must not waste calls on k1/k2
    t2.understand_question(req(text="Solve 2x+3=11"))
    assert used_keys(server) == ["k3"]


def test_key1_is_used_first_and_keeps_being_used(server, tmp_path):
    server.by_key = {"k1": [OK], "k2": [OK]}
    t, _ = make(compat_env(server, COMPAT_API_KEY_1="k1", COMPAT_API_KEY_2="k2"), tmp_path)
    for _ in range(3):
        t.understand_question(req(text="Solve 2x+3=11"))
    assert set(used_keys(server)) == {"k1"}


def test_revoked_key_is_tried_once_and_never_again(server, tmp_path):
    server.by_key = {"bad": [(401, {})], "good": [OK]}
    env = compat_env(server, COMPAT_API_KEY_1="bad", COMPAT_API_KEY_2="good")
    t, _ = make(env, tmp_path)
    t.understand_question(req(text="Solve 2x+3=11"))
    t.understand_question(req(text="Solve 2x+3=11"))
    assert used_keys(server) == ["bad", "good", "good"]


def test_gemini_style_400_invalid_key_rotates(server, tmp_path):
    body = json.dumps({"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}}).encode()
    server.by_key = {"bad": [(400, body)], "good": [OK]}
    t, _ = make(compat_env(server, COMPAT_API_KEY_1="bad", COMPAT_API_KEY_2="good"), tmp_path)
    t.understand_question(req(text="Solve 2x+3=11"))
    assert used_keys(server) == ["bad", "good"]


def test_quota_exhausted_signalled_by_a_400_body_rotates(server, tmp_path):
    body = json.dumps({"error": {"message": "Your credit balance is too low to access the API"}}).encode()
    server.by_key = {"k1": [(400, body)], "k2": [OK]}
    t, _ = make(compat_env(server, COMPAT_API_KEY_1="k1", COMPAT_API_KEY_2="k2"), tmp_path)
    t.understand_question(req(text="Solve 2x+3=11"))
    assert used_keys(server) == ["k1", "k2"]


def test_plain_bad_request_does_not_rotate_keys(server, tmp_path):
    server.by_key = {"k1": [(400, {"error": {"message": "messages must not be empty"}})], "k2": [OK]}
    env = compat_env(server, COMPAT_API_KEY_1="k1", COMPAT_API_KEY_2="k2", AI_FALLBACK_PROVIDERS="")
    t, _ = make(env, tmp_path)
    with pytest.raises(EngineError):
        t.understand_question(req(text="Solve 2x+3=11"))
    assert used_keys(server) == ["k1"]


def test_outage_retries_the_same_key_then_moves_provider_without_burning_other_keys(server, tmp_path):
    server.by_key = {"k1": [(503, {})], "k2": [OK]}
    env = compat_env(server, COMPAT_API_KEY_1="k1", COMPAT_API_KEY_2="k2", AI_MAX_RETRIES="1")
    t, _ = make(env, tmp_path)
    out = t.understand_question(req(text="Solve 2x+3=11")).data       # local provider answers
    assert used_keys(server) == ["k1", "k1"] and out["ai"]["provider"] == "local" and out["ai"]["fallback_used"] is True
    server.requests.clear()
    t.understand_question(req(text="Solve 2x+3=11"))                  # k1 was not paused for an outage: tried again
    assert used_keys(server)[0] == "k1"


def test_provider_fallback_after_all_keys_of_a_provider_are_exhausted(server, tmp_path):
    server.by_key = {"o1": [RATE], "o2": [RATE], "c1": [OK]}
    env = {"AI_PROVIDER": "openai", "AI_OPENAI_BASE_URL": server.url, "AI_OPENAI_MODELS": "m", "AI_COMPAT_BASE_URL": server.url, "AI_COMPAT_MODELS": "m",
           "AI_FALLBACK_PROVIDERS": "compat,local", "OPENAI_API_KEY_1": "o1", "OPENAI_API_KEY_2": "o2", "COMPAT_API_KEY_1": "c1"}
    t, _ = make(env, tmp_path)
    out = t.understand_question(req(text="Solve 2x+3=11")).data["ai"]
    assert used_keys(server) == ["o1", "o2", "c1"] and out["provider"] == "compat" and out["fallback_used"] is True


def test_all_keys_and_providers_down_reports_clearly_without_secrets(server, tmp_path):
    server.by_key = {"sk-secret-one": [RATE], "sk-secret-two": [RATE]}
    t, _ = make(compat_env(server, COMPAT_API_KEY_1="sk-secret-one", COMPAT_API_KEY_2="sk-secret-two", AI_FALLBACK_PROVIDERS=""), tmp_path)
    with pytest.raises(EngineError) as e:
        t.understand_question(req(text="Solve 2x+3=11"))
    assert e.value.code == "ai_provider_failed" and e.value.retryable
    blob = json.dumps(e.value.details) + e.value.message
    assert "sk-secret" not in blob
    assert [a["key_slot"] for a in e.value.details["attempts"]] == [1, 2]
    n = len(server.requests)
    with pytest.raises(EngineError) as e2:                              # both keys now paused: no request at all
        t.understand_question(req(text="Solve 2x+3=11"))
    assert len(server.requests) == n and "paused" in e2.value.message


def test_retired_or_unknown_model_moves_on_without_pausing_keys(server, tmp_path):
    server.by_key = {"k1": [(404, {"error": {"message": "model not found"}})], "k2": [OK]}
    env = compat_env(server, COMPAT_API_KEY_1="k1", COMPAT_API_KEY_2="k2")
    t, pool = make(env, tmp_path)
    out = t.understand_question(req(text="Solve 2x+3=11")).data["ai"]
    assert used_keys(server) == ["k1"] and out["provider"] == "local"       # a model problem hits every key alike: no rotation, next provider
    assert all(r["state"] == "ready" for r in pool.status("compat", [(1, "k1"), (2, "k2")]))


def test_gemini_invalid_model_400_falls_back_to_next_provider(server, tmp_path):
    """HTTP 400 with a model-related body must be treated as misconfigured and fall through."""
    body = json.dumps({"error": {"code": 400, "message": "models/gemini-flash-lite-latest is not found for API version v1beta", "status": "INVALID_ARGUMENT"}}).encode()
    server.by_key = {"gk": [(400, body)], "ck": [OK]}
    env = {
        "AI_PROVIDER": "gemini",
        "AI_GEMINI_BASE_URL": server.url,
        "AI_GEMINI_MODELS": "gemini-flash-lite-latest",
        "AI_GEMINI_DEFAULT_MODEL": "gemini-flash-lite-latest",
        "GEMINI_API_KEY_1": "gk",
        "AI_FALLBACK_PROVIDERS": "compat,local",
        "AI_COMPAT_BASE_URL": server.url,
        "AI_COMPAT_MODELS": "m",
        "COMPAT_API_KEY_1": "ck",
        "AI_RETRY_BASE_S": "0",
    }
    t, _ = make(env, tmp_path)
    out = t.understand_question(req(text="Solve 2x+3=11")).data["ai"]
    assert out["provider"] == "compat" and out["fallback_used"] is True
    # Gemini key is in x-goog-api-key; compat uses Authorization. Expect one Gemini attempt then compat.
    assert len(server.requests) >= 2
    assert any((h.get("x-goog-api-key") or "") == "gk" for _p, h, _b in server.requests)
    assert "ck" in used_keys(server)


def test_default_gemini_model_is_stable_id():
    s = load_settings({})
    assert s.providers["gemini"].default_model == "gemini-3.5-flash-lite"
    assert "gemini-flash-lite-latest" not in s.providers["gemini"].models
