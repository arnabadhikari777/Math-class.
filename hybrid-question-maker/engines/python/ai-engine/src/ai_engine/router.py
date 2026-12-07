"""Provider selection, switching, retries, fallbacks and structured-output validation."""
from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional, Tuple

from . import validation
from .config import Settings
from .keypool import KeyPool, Slot
from .protocol import EngineError
from .providers import AnthropicProvider, GeminiProvider, LocalProvider, OpenAICompatProvider, Provider, ProviderError

_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@-]{1,100}$")


class Router:
    def __init__(self, settings: Settings, sleep=time.sleep, pool: Optional[KeyPool] = None):
        self.s = settings
        self.sleep = sleep
        self.pool = pool or KeyPool(settings.keypool_state, settings.key_cooldown_s, settings.key_max_cooldown_s)
        cfgs = settings.providers
        self.providers: Dict[str, Provider] = {
            "local": LocalProvider(_local_cfg()),
            "openai": OpenAICompatProvider(cfgs["openai"], "openai"),
            "compat": OpenAICompatProvider(cfgs["compat"], "compat"),
            "anthropic": AnthropicProvider(cfgs["anthropic"]),
            "gemini": GeminiProvider(cfgs["gemini"]),
        }

    # ---- selection -------------------------------------------------------------------------
    def chain(self, requested: Optional[str], allow_fallback: Optional[bool]) -> List[str]:
        if requested:
            requested = str(requested).lower()
            if requested not in self.providers:
                raise EngineError("unknown_provider", f"Unknown provider '{requested}'", details={"available": sorted(self.providers)})
            names = [requested]
            if allow_fallback:
                names += [n for n in self.s.fallbacks if n != requested]
            return names
        first = self.s.default_provider
        if first not in self.providers:
            raise EngineError("unknown_provider", f"AI_PROVIDER '{first}' is not a known provider", details={"available": sorted(self.providers)})
        return [first] + [n for n in self.s.fallbacks if n != first and n in self.providers]

    def model_for(self, p: Provider, requested: Optional[str]) -> str:
        if p.kind == "native":
            return p.cfg.default_model
        if requested:
            if not _MODEL_RE.match(str(requested)):
                raise EngineError("invalid_params", "model has an invalid format")
            if p.cfg.models and requested not in p.cfg.models:
                raise EngineError("model_not_available", f"Model '{requested}' is not enabled for provider '{p.name}'", details={"models": p.cfg.models})
            return str(requested)
        if not p.cfg.default_model:
            raise EngineError("model_not_available", f"No model is configured for provider '{p.name}' (set AI_{p.name.upper()}_MODELS)")
        return p.cfg.default_model

    # ---- execution -------------------------------------------------------------------------
    def _attempt_loop(self, p: Provider, system: str, user: str, model: str, temperature: float, attempts: List[dict], slot: Optional[Slot]):
        """One key: retries only what retrying can fix (outage, timeout, garbage reply). A 429 or a rejected key returns at once -
        waiting on the same key would only burn the quota; the caller moves to the next key."""
        last: Optional[ProviderError] = None
        for n in range(self.s.max_retries + 1):
            try:
                done = p.complete(system, user, model, self.s.max_output_tokens, temperature, self.s.timeout_s, api_key=slot.key if slot else None)
                attempts.append({"provider": p.name, "key_slot": slot.index if slot else None, "code": "ok", "retryable": False})
                return done
            except ProviderError as exc:
                last = exc
                attempts.append({"provider": p.name, "key_slot": slot.index if slot else None, "code": exc.code, "retryable": exc.retryable})
                key_problem = slot is not None and exc.code in ("provider_rate_limited", "provider_auth_failed")   # a keyless endpoint has nothing to rotate to
                if key_problem or not exc.retryable or n == self.s.max_retries:
                    break
                self.sleep(self.s.retry_base_s * (2 ** n))
        assert last is not None
        raise last

    def _call_llm(self, p: Provider, system: str, user: str, model: str, temperature: float, attempts: List[dict], used: Optional[dict] = None):
        """Walk the provider's key slots in order. Key problems rotate to the next slot; every other error leaves the pool alone."""
        keys = p.cfg.api_keys
        if not keys:   # keyless endpoint (self-hosted compat): one anonymous slot
            done = self._attempt_loop(p, system, user, model, temperature, attempts, None)
            return done
        slots = self.pool.available(p.name, keys)
        if not slots:
            wait = self.pool.next_retry_s(p.name, keys)
            attempts.append({"provider": p.name, "key_slot": None, "code": "provider_keys_exhausted", "retryable": True})
            raise ProviderError("provider_keys_exhausted", f"All {len(keys)} API key(s) for {p.name} are paused or rejected" + (f"; next retry in about {wait} s" if wait else ""), True)
        last: Optional[ProviderError] = None
        for slot in slots:
            try:
                done = self._attempt_loop(p, system, user, model, temperature, attempts, slot)
                self.pool.ok(slot)
                if used is not None:
                    used["key_slot"] = slot.index
                return done
            except ProviderError as exc:
                last = exc
                if exc.code == "provider_rate_limited":
                    self.pool.rate_limited(slot)
                    continue
                if exc.code == "provider_auth_failed":
                    self.pool.auth_failed(slot)
                    continue
                raise                      # outage / timeout / bad request: the key is not at fault, and the other keys would fail the same way
        assert last is not None
        raise ProviderError("provider_keys_exhausted", f"All API keys for {p.name} are rate-limited or rejected", True)

    def run_json(self, op: str, system: str, user: str, payload: dict, schema: dict, params: dict) -> Tuple[dict, dict]:
        """Run one structured AI operation; returns (validated object, meta). Never returns unvalidated model output."""
        names = self.chain(params.get("provider"), params.get("fallback"))
        temperature = params.get("temperature", 0.2)
        if not isinstance(temperature, (int, float)) or isinstance(temperature, bool) or not 0 <= temperature <= 1:
            raise EngineError("invalid_params", "temperature must be between 0 and 1")
        attempts: List[dict] = []
        skipped: List[str] = []
        for name in names:
            p = self.providers[name]
            if not p.is_configured():
                skipped.append(name)
                attempts.append({"provider": name, "code": "provider_not_configured", "retryable": False})
                continue
            model = self.model_for(p, params.get("model"))
            used: dict = {}
            t0 = time.perf_counter()
            try:
                if p.kind == "native":
                    obj = p.run(op, payload)
                    problems = validation.validate(obj, schema)
                    if problems:
                        raise EngineError("internal_error", "local provider produced an invalid result: " + "; ".join(problems[:3]), True)
                    usage: Dict[str, int] = {}
                else:
                    obj, usage = self._llm_json(p, system, user, model, temperature, schema, attempts, used)
            except ProviderError as exc:
                # Fall through to the next configured provider for outages, auth/key problems, misconfigured
                # models, and provider-side request rejections (e.g. Gemini HTTP 400 for an unknown model).
                # Permanent content errors are still terminal when no provider remains.
                continue_chain = (
                    exc.retryable
                    or exc.code in ("provider_auth_failed", "provider_misconfigured", "provider_bad_request", "provider_keys_exhausted")
                )
                if continue_chain and name != names[-1]:
                    continue
                raise EngineError("ai_provider_failed", exc.message, exc.retryable, {"attempts": attempts})
            meta = {"provider": name, "model": model, "key_slot": used.get("key_slot"), "usage": usage, "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
                    "fallback_used": name != names[0], "attempts": attempts}
            return obj, meta
        raise EngineError("ai_provider_failed", "No configured AI provider is available for this request" if skipped else "All AI providers failed",
                          False, {"attempts": attempts, "not_configured": skipped})

    def _llm_json(self, p, system, user, model, temperature, schema, attempts, used=None):
        comp = self._call_llm(p, system, user, model, temperature, attempts, used)
        total = dict(comp.usage)
        for repair in (False, True):
            try:
                obj = validation.extract_json(comp.text)
                problems = validation.validate(obj, schema)
            except ValueError as exc:
                obj, problems = None, [str(exc)]
            if not problems:
                return obj, total
            attempts.append({"provider": p.name, "code": "invalid_ai_response", "retryable": True, "problems": problems[:3]})
            if repair:
                break
            fix = user + "\n\nYour previous answer was invalid: " + "; ".join(problems[:5]) + ". Reply again with ONLY the corrected JSON object."
            comp = self._call_llm(p, system, fix, model, 0.0, attempts, used)
            for k, v in comp.usage.items():
                total[k] = total.get(k, 0) + v
        raise EngineError("invalid_ai_response", "The AI provider kept returning an answer that does not match the required structure", True, {"attempts": attempts})


def _local_cfg():
    from .config import ProviderConfig
    return ProviderConfig("local", "", "", ["local-sympy-v1"], "local-sympy-v1")
