# -*- coding: utf-8 -*-
"""Multi-key rotation, cooldowns and Qwen routing (no network, no database)."""
import os
import sys
import threading
import unittest
from unittest import mock

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.ai import provider  # noqa: E402

TURNS = [{"role": "user", "text": "hi"}]
OK = {"choices": [{"message": {"content": "ok"}}]}


class Resp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._b, self.headers = status, body or {}, headers or {}

    def json(self):
        return self._b


def env(**kw):
    return mock.patch.dict(os.environ, kw, clear=True)


class Net:
    """Fake requests.post: behaviour decided per key (Bearer token / x-goog-api-key)."""

    def __init__(self, plan, default=None):
        self.plan, self.default, self.calls = plan, default or Resp(200, OK), []

    def __call__(self, url, headers=None, json=None, timeout=None):
        key = (headers.get("Authorization") or "").replace("Bearer ", "") or headers.get("x-goog-api-key", "")
        self.calls.append((url, key, json))
        out = self.plan.get(key, self.default)
        if isinstance(out, Exception):
            raise out
        return out


class Base(unittest.TestCase):
    def setUp(self):
        provider.reset_key_state()


class KeyCollection(Base):
    def test_existing_single_key_still_works(self):
        with env(DEEPSEEK_API_KEY="d0"):
            self.assertEqual(provider._keys_for("DEEPSEEK_API_KEY"), ["d0"])
            self.assertEqual(provider.configured_order(), ["deepseek"])

    def test_primary_then_four_extras_in_order_and_max_five(self):
        e = {"GEMINI_API_KEY": "k0", "GEMINI_API_KEY_1": "k1", "GEMINI_API_KEY_2": "k2",
             "GEMINI_API_KEY_3": "k3", "GEMINI_API_KEY_4": "k4", "GEMINI_API_KEY_5": "k5"}
        with env(**e):
            self.assertEqual(provider._keys_for("GEMINI_API_KEY"), ["k0", "k1", "k2", "k3", "k4"])

    def test_empty_and_duplicate_extras_are_ignored(self):
        with env(OPENAI_API_KEY="a", OPENAI_API_KEY_1="", OPENAI_API_KEY_2="a", OPENAI_API_KEY_3="  b "):
            self.assertEqual(provider._keys_for("OPENAI_API_KEY"), ["a", "b"])

    def test_every_provider_supports_the_suffix_names(self):
        for name, spec in provider.PROVIDERS.items():
            self.assertEqual(provider.key_env_names(spec["key_env"])[1], spec["key_env"] + "_1", name)
            self.assertEqual(len(provider.key_env_names(spec["key_env"])), 5)

    def test_only_extra_key_set_still_enables_provider(self):
        with env(MISTRAL_API_KEY_1="m1"):
            self.assertEqual(provider.configured_order(), ["mistral"])


class Rotation(Base):
    ENV = dict(DEEPSEEK_API_KEY="k0", DEEPSEEK_API_KEY_1="k1", DEEPSEEK_API_KEY_2="k2")

    def ask(self, net, **extra):
        with env(**dict(self.ENV, **extra)), mock.patch("backend.ai.provider.requests.post", net):
            return provider.ask(None, TURNS)

    def test_primary_key_is_tried_first(self):
        net = Net({})
        self.ask(net)
        self.assertEqual([c[1] for c in net.calls], ["k0"])

    def test_rate_limit_moves_to_next_key(self):
        net = Net({"k0": Resp(429, {"error": {"message": "slow down"}})})
        text, used = self.ask(net)
        self.assertEqual((text, used), ("ok", "deepseek"))
        self.assertEqual([c[1] for c in net.calls], ["k0", "k1"])

    def test_quota_and_invalid_key_rotate_through_all_keys(self):
        net = Net({"k0": Resp(402), "k1": Resp(401, {"error": {"message": "bad key"}})})
        self.ask(net)
        self.assertEqual([c[1] for c in net.calls], ["k0", "k1", "k2"])

    def test_gemini_style_400_api_key_invalid_rotates(self):
        net = Net({"k0": Resp(400, {"error": {"message": "API key not valid. Please pass a valid API key."}})})
        self.ask(net)
        self.assertEqual([c[1] for c in net.calls], ["k0", "k1"])

    def test_failed_key_is_skipped_by_the_next_request_then_returns_after_cooldown(self):
        net = Net({"k0": Resp(429)})
        with env(**self.ENV), mock.patch("backend.ai.provider.requests.post", net):
            provider.ask(None, TURNS)
            net.calls.clear()
            provider.ask(None, TURNS)                       # k0 is cooling: goes straight to k1
            self.assertEqual([c[1] for c in net.calls], ["k1"])
            real = provider.time.monotonic()
            with mock.patch("backend.ai.provider.time.monotonic", return_value=real + 120):
                net.calls.clear()
                net.plan.clear()                             # provider recovered
                provider.ask(None, TURNS)
            self.assertEqual([c[1] for c in net.calls], ["k0"])   # primary is eligible again, tried first

    def test_retry_after_header_is_respected(self):
        net = Net({"k0": Resp(429, headers={"Retry-After": "300"})})
        self.ask(net)
        with env(**self.ENV):
            left, kind = provider._cooling("deepseek", "k0")
        self.assertEqual(kind, "rate")
        self.assertGreater(left, 200)

    def test_same_key_is_never_retried_within_one_request(self):
        net = Net({"k0": Resp(429), "k1": Resp(429), "k2": Resp(429)})
        with env(**self.ENV), mock.patch("backend.ai.provider.requests.post", net):
            with self.assertRaises(provider.AIError):
                provider.ask(None, TURNS)
        keys = [c[1] for c in net.calls]
        self.assertEqual(sorted(keys), ["k0", "k1", "k2"])

    def test_bad_request_empty_answer_and_5xx_do_not_rotate_keys(self):
        for plan in ({"k0": Resp(400, {"error": {"message": "invalid prompt"}})},
                     {"k0": Resp(200, {"choices": [{"message": {"content": ""}}]})},
                     {"k0": Resp(503)},
                     {"k0": requests.exceptions.Timeout("slow")}):
            provider.reset_key_state()
            net = Net(plan)
            with env(**self.ENV), mock.patch("backend.ai.provider.requests.post", net):
                with self.assertRaises(provider.AIError):
                    provider.ask(None, TURNS)
            self.assertEqual([c[1] for c in net.calls], ["k0"], plan)

    def test_temporary_failure_is_not_permanent(self):
        net = Net({"k0": Resp(503)})
        with env(**self.ENV), mock.patch("backend.ai.provider.requests.post", net):
            with self.assertRaises(provider.AIError):
                provider.ask(None, TURNS)
            net.plan.clear()
            real = provider.time.monotonic()
            with mock.patch("backend.ai.provider.time.monotonic", return_value=real + 60):
                self.assertEqual(provider.ask(None, TURNS)[1], "deepseek")

    def test_all_keys_fail_then_next_provider_answers(self):
        net = Net({"k0": Resp(429), "k1": Resp(429), "k2": Resp(401)})
        e = dict(self.ENV, MISTRAL_API_KEY="m0")
        with env(**e), mock.patch("backend.ai.provider.requests.post", net):
            text, used = provider.ask(None, TURNS)
        self.assertEqual(used, "mistral")

    def test_all_providers_fail_gives_safe_error(self):
        net = Net({}, default=Resp(429, {"error": {"message": "k0 is bad sk-supersecretsupersecret123"}}))
        with env(**dict(self.ENV, MISTRAL_API_KEY="m0")), mock.patch("backend.ai.provider.requests.post", net):
            with self.assertRaises(provider.AIError) as cm:
                provider.ask(None, TURNS)
        self.assertEqual(cm.exception.code, "ai_unavailable")
        self.assertNotIn("sk-", cm.exception.message)

    def test_everything_cooling_still_makes_one_last_attempt(self):
        net = Net({"k0": Resp(429), "k1": Resp(429), "k2": Resp(429)})
        with env(**self.ENV), mock.patch("backend.ai.provider.requests.post", net):
            with self.assertRaises(provider.AIError):
                provider.ask(None, TURNS)
            net.plan.clear()
            net.calls.clear()
            self.assertEqual(provider.ask(None, TURNS)[1], "deepseek")     # recovered early: not locked out
        self.assertEqual(len(net.calls), 1)

    def test_single_key_setup_behaves_like_before(self):
        net = Net({})
        with env(DEEPSEEK_API_KEY="only"), mock.patch("backend.ai.provider.requests.post", net):
            self.assertEqual(provider.ask(None, TURNS)[1], "deepseek")
            self.assertEqual(provider.ask(None, TURNS)[1], "deepseek")

    def test_concurrent_requests_do_not_all_hit_the_failed_key(self):
        gate = threading.Event()

        class Slow(Net):
            def __call__(s, url, headers=None, json=None, timeout=None):
                r = Net.__call__(s, url, headers, json, timeout)
                return r
        net = Slow({"k0": Resp(429)})
        results = []
        with env(**self.ENV), mock.patch("backend.ai.provider.requests.post", net):
            provider.ask(None, TURNS)                      # k0 fails once, cools down
            net.calls.clear()

            def work():
                gate.wait()
                results.append(provider.ask(None, TURNS)[1])
            ts = [threading.Thread(target=work) for _ in range(8)]
            [t.start() for t in ts]
            gate.set()
            [t.join() for t in ts]
        self.assertEqual(len(results), 8)
        self.assertNotIn("k0", [c[1] for c in net.calls])

    def test_keys_never_appear_in_logs_or_errors(self):
        k0, k1 = "sk-primary-0123", "sk-second-45678"
        net = Net({k0: Resp(401, {"error": {"message": "bad key %s and %s" % (k0, k1)}})})
        with env(DEEPSEEK_API_KEY=k0, DEEPSEEK_API_KEY_1=k1), mock.patch("backend.ai.provider.requests.post", net), \
                self.assertLogs("backend.ai.provider", level="WARNING") as lg:
            provider.ask(None, TURNS)
        out = " ".join(lg.output)
        self.assertNotIn(k0, out)
        self.assertNotIn(k1, out)
        self.assertIn("key #1", out)

    def test_redaction_covers_the_extra_keys(self):
        with env(GROQ_API_KEY_3="gsk_abcdef"):
            self.assertNotIn("gsk_abcdef", provider._redact("oops gsk_abcdef here"))


class QwenRouting(Base):
    def run_ask(self, e, net=None):
        net = net or Net({})
        with env(**e), mock.patch("backend.ai.provider.requests.post", net):
            provider.ask(None, TURNS)
        return net.calls[0]

    def test_direct_key_uses_alibaba_and_default_model(self):
        url, key, js = self.run_ask({"QWEN_API_KEY": "q"})
        self.assertIn("dashscope", url)
        self.assertEqual((key, js["model"]), ("q", "qwen-plus"))

    def test_groq_hosted_when_no_qwen_key(self):
        url, key, js = self.run_ask({"GROQ_API_KEY": "g", "AI_PROVIDER_ORDER": "qwen"})
        self.assertIn("groq.com", url)
        self.assertEqual(js["model"], "qwen/qwen3.8-27b")

    def test_qwen_model_and_base_url_are_honoured(self):
        url, _k, js = self.run_ask({"QWEN_API_KEY": "q", "QWEN_MODEL": "qwen-max",
                                    "QWEN_BASE_URL": "https://dashscope.aliyuncs.com/compatible-mode/v1"})
        self.assertEqual(url, "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions")
        self.assertEqual(js["model"], "qwen-max")

    def test_groq_hosted_does_not_receive_an_alibaba_model_name(self):
        _u, _k, js = self.run_ask({"GROQ_API_KEY": "g", "QWEN_MODEL": "qwen-max", "AI_PROVIDER_ORDER": "qwen"})
        self.assertEqual(js["model"], "qwen/qwen3.8-27b")
        _u, _k, js = self.run_ask({"GROQ_API_KEY": "g", "QWEN_MODEL": "qwen/qwen3-32b", "AI_PROVIDER_ORDER": "qwen"})
        self.assertEqual(js["model"], "qwen/qwen3-32b")
        _u, _k, js = self.run_ask({"GROQ_API_KEY": "g", "QWEN_GROQ_MODEL": "x/y", "QWEN_MODEL": "qwen/z",
                                   "AI_PROVIDER_ORDER": "qwen"})
        self.assertEqual(js["model"], "x/y")

    def test_qwen_can_be_disabled_even_with_keys(self):
        with env(QWEN_API_KEY="q", GROQ_API_KEY="g", QWEN_ENABLED="0"):
            self.assertNotIn("qwen", provider.configured_order())
            self.assertIn("gpt-oss", provider.configured_order())

    def test_groq_fallback_can_be_switched_off(self):
        with env(GROQ_API_KEY="g", QWEN_GROQ_FALLBACK="0"):
            self.assertNotIn("qwen", provider.configured_order())

    def test_base_url_without_direct_key_never_sends_groq_key_elsewhere(self):
        with env(GROQ_API_KEY="g", QWEN_BASE_URL="https://example.org/v1", AI_NAME_QWEN="Q"):
            self.assertNotIn("qwen", provider.configured_order())
            row = [r for r in provider.diagnose() if r["provider"] == "Qwen"][0]
        self.assertEqual(row["status"], "misconfigured")
        self.assertIn("NOT sent to Groq", row["detail"])

    def test_invalid_base_url_is_reported_not_silently_replaced(self):
        for bad in ("ftp://x", "not a url", "http://evil.example/v1"):
            with env(QWEN_API_KEY="q", GROQ_API_KEY="g", QWEN_BASE_URL=bad):
                self.assertNotIn("qwen", provider.configured_order(), bad)
                self.assertEqual(provider._resolve("qwen").mode, "misconfigured")

    def test_qwen_gets_up_to_five_direct_keys_and_groq_hosted_uses_groq_keys(self):
        with env(QWEN_API_KEY="q0", QWEN_API_KEY_1="q1", AI_PROVIDER_ORDER="qwen"):
            self.assertEqual(provider._resolve("qwen").keys, ["q0", "q1"])
        with env(GROQ_API_KEY="g0", GROQ_API_KEY_1="g1", AI_PROVIDER_ORDER="qwen"):
            r = provider._resolve("qwen")
            self.assertEqual((r.mode, r.keys), ("groq-hosted", ["g0", "g1"]))


class Diagnostics(Base):
    def test_per_key_results_and_modes_without_key_text(self):
        net = Net({"k1": Resp(401, {"error": {"message": "nope"}})})
        with env(DEEPSEEK_API_KEY="k0", DEEPSEEK_API_KEY_1="k1", AI_NAME_DEEPSEEK="D"), \
                mock.patch("backend.ai.provider.requests.post", net):
            rows = provider.diagnose()
        row = rows[0]
        self.assertEqual(row["status"], "partial")
        self.assertEqual([k["status"] for k in row["keys"]], ["ok", "failed"])
        self.assertEqual(row["mode"], "direct")
        self.assertNotIn("k0", repr(row).replace("keys", ""))

    def test_qwen_mode_is_reported(self):
        net = Net({})
        with env(GROQ_API_KEY="g", AI_NAME_QWEN="Q", AI_PROVIDER_ORDER="qwen"), \
                mock.patch("backend.ai.provider.requests.post", net):
            row = provider.diagnose()[0]
        self.assertEqual((row["mode"], row["endpoint"]), ("groq-hosted", "api.groq.com"))

    def test_config_summary_makes_no_network_call_and_has_no_keys(self):
        with env(GEMINI_API_KEY="secretkey1", GEMINI_API_KEY_1="secretkey2"), \
                mock.patch("backend.ai.provider.requests.post", side_effect=AssertionError("network")):
            s = provider.config_summary()
        self.assertEqual(s[0]["key_count"], 2)
        self.assertNotIn("secretkey", repr(s))


if __name__ == "__main__":
    unittest.main()
