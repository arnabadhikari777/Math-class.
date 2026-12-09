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
from .providers.base import normalize_usage
from .providers.local import CapabilityLimited

_MODEL_RE = re.compile(r"^[A-Za-z0-9._:/@-]{1,100}$")
# the only provider facts that may leave this process (no request text, no headers, no keys)
_SAFE_DIAG = ("model", "response_id", "http_status", "candidate_count", "finish_reason", "prompt_block_reason", "prompt_feedback", "input_tokens",
              "output_tokens", "thinking_tokens", "cached_tokens", "total_tokens", "usage_available", "structured_output", "provider_status",
              "provider_message", "notes", "cause")


def safe_diag(d: Optional[dict]) -> dict:
    return {k: d[k] for k in _SAFE_DIAG if d and d.get(k) is not None}


def sum_usage(parts: List[dict]) -> dict:
    """Add normalized usage dicts. A counter is only reported when at least one call reported it (unavailable != 0)."""
    out: Dict[str, Any] = {}
    for k in ("input_tokens", "output_tokens", "thinking_tokens", "cached_tokens", "total_tokens"):
        vals = [u[k] for u in parts if isinstance(u.get(k), int)]
        out[k] = sum(vals) if vals else None
    out["available"] = any(v is not None for v in out.values())
    return out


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
    def _attempt_loop(self, p: Provider, system: str, user: str, model: str, temperature: float, attempts: List[dict], slot: Optional[Slot], schema: Optional[dict], calls: dict):
        """One key: retries only what retrying can fix (outage, timeout, an empty answer). A 429 or a rejected key returns at once -
        waiting on the same key would only burn the quota; the caller moves to the next key."""
        last: Optional[ProviderError] = None
        for n in range(self.s.max_retries + 1):
            calls["n"] += 1
            try:
                done = p.complete(system, user, model, self.s.max_output_tokens, temperature, self.s.timeout_s, api_key=slot.key if slot else None, schema=schema)
                if "structured_output_rejected_retried_plain" in (done.diagnostics.get("notes") or []):
                    calls["n"] += 1          # the adapter made a second HTTP request without the optional settings
                attempts.append({"provider": p.name, "key_slot": slot.index if slot else None, "code": "ok", "retryable": False, "diagnostics": safe_diag(done.diagnostics)})
                return done
            except ProviderError as exc:
                last = exc
                if "structured_output_rejected_retried_plain" in (exc.diagnostics.get("notes") or []):
                    calls["n"] += 1
                attempts.append({"provider": p.name, "key_slot": slot.index if slot else None, "code": exc.code, "retryable": exc.retryable, "diagnostics": safe_diag(exc.diagnostics)})
                key_problem = slot is not None and exc.code in ("provider_rate_limited", "provider_auth_failed")   # a keyless endpoint has nothing to rotate to
                if key_problem or not exc.retryable or n == self.s.max_retries:
                    break
                self.sleep(self.s.retry_base_s * (2 ** n))
        assert last is not None
        raise last

    def _call_llm(self, p: Provider, system: str, user: str, model: str, temperature: float, attempts: List[dict], used: Optional[dict], schema: Optional[dict], calls: dict):
        """Walk the provider's key slots in order. Key problems rotate to the next slot; every other error leaves the pool alone."""
        keys = p.cfg.api_keys
        if not keys:   # keyless endpoint (self-hosted compat): one anonymous slot
            return self._attempt_loop(p, system, user, model, temperature, attempts, None, schema, calls)
        slots = self.pool.available(p.name, keys)
        if not slots:
            wait = self.pool.next_retry_s(p.name, keys)
            attempts.append({"provider": p.name, "key_slot": None, "code": "provider_keys_exhausted", "retryable": True})
            raise ProviderError("provider_keys_exhausted", f"All {len(keys)} API key(s) for {p.name} are paused or rejected" + (f"; next retry in about {wait} s" if wait else ""), True)
        last: Optional[ProviderError] = None
        for slot in slots:
            try:
                done = self._attempt_loop(p, system, user, model, temperature, attempts, slot, schema, calls)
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
        raise ProviderError("provider_keys_exhausted", f"All API keys for {p.name} are rate-limited or rejected", True, {**last.diagnostics, "cause": last.code})

    def _run_native(self, p: Provider, op: str, payload: dict, schema: dict) -> dict:
        """A rule-based provider. EVERY failure is turned into a ProviderError so the normal fallback logic sees it (before this
        change a schema failure here was an EngineError, which skipped the fallback chain and surfaced as `internal_error`)."""
        try:
            obj = p.run(op, payload)
        except CapabilityLimited as exc:
            raise ProviderError("provider_capability_limited", str(exc), False)
        except Exception as exc:   # a bug in the heuristics must never crash the job
            raise ProviderError("local_failed", f"The basic text reader failed ({type(exc).__name__})", False)
        problems = validation.validate(obj, schema)
        if problems:
            raise ProviderError("local_invalid_result", "The basic text reader produced a result that does not match the required structure: " + "; ".join(problems[:3]), False)
        return obj

    def run_json(self, op: str, system: str, user: str, payload: dict, schema: dict, params: dict, wire_schema: Optional[dict] = None) -> Tuple[dict, dict]:
        """Run one structured AI operation; returns (validated object, meta). Never returns unvalidated model output.

        `schema` validates the answer; `wire_schema` (default: the same) is what a provider is asked to produce."""
        names = self.chain(params.get("provider"), params.get("fallback"))
        temperature = params.get("temperature", 0.2)
        if not isinstance(temperature, (int, float)) or isinstance(temperature, bool) or not 0 <= temperature <= 1:
            raise EngineError("invalid_params", "temperature must be between 0 and 1")
        attempts: List[dict] = []
        failures: List[dict] = []
        skipped: List[str] = []
        calls = {"n": 0}
        for idx, name in enumerate(names):
            p = self.providers[name]
            if not p.is_configured():
                skipped.append(name)
                attempts.append({"provider": name, "code": "provider_not_configured", "retryable": False})
                continue
            used: dict = {}
            t0 = time.perf_counter()
            model = ""
            try:
                try:
                    model = self.model_for(p, params.get("model"))
                except EngineError as exc:
                    if exc.code == "invalid_params" or params.get("model"):
                        raise          # the CALLER asked for this model: a request error, not a provider failure
                    raise ProviderError("provider_misconfigured", exc.message, False)
                if p.kind == "native":
                    obj, usage_n, diag, completions = self._run_native(p, op, payload, schema), sum_usage([]), {}, 0
                else:
                    obj, usage_n, diag = self._llm_json(p, system, user, model, temperature, wire_schema or schema, schema, attempts, used, calls)
            except ProviderError as exc:
                failures.append({"provider": name, "model": model or None, "code": exc.code, "message": exc.message, "retryable": exc.retryable, "diagnostics": safe_diag(exc.diagnostics)})
                if p.kind == "native":
                    attempts.append({"provider": name, "key_slot": None, "code": exc.code, "retryable": False})
                continue          # the chain is finite and every provider is visited once: no fallback loop is possible
            first = failures[0] if failures else None
            meta = {"provider": name, "model": model, "kind": "local_heuristic" if p.kind == "native" else "llm", "key_slot": used.get("key_slot"), "usage": usage_n,
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1), "fallback_used": idx > 0 and name != names[0], "original_provider": names[0],
                    "fallback_reason": ({"provider": first["provider"], "code": first["code"], "message": first["message"]} if first and name != names[0] else None),
                    "attempts": attempts, "api_calls": calls["n"], "diagnostics": diag, "failures": failures}
            return obj, meta
        if not failures:
            raise EngineError("ai_provider_failed", "No configured AI provider is available for this request", False, {"attempts": attempts, "not_configured": skipped, "api_calls": calls["n"]})
        primary, last = failures[0], failures[-1]
        if all(f["code"] == "provider_invalid_json" for f in failures):   # documented contract: invalid structure after one repair
            raise EngineError("invalid_ai_response", primary["message"], True, {"attempts": attempts, "failures": failures, "api_calls": calls["n"]})
        raise EngineError("ai_provider_failed", last["message"] if len(failures) == 1 else f"{primary['message']} (then {last['provider']}: {last['message']})",
                          any(f["retryable"] for f in failures),
                          {"attempts": attempts, "failures": failures, "not_configured": skipped, "api_calls": calls["n"], "provider_code": primary["code"],
                           "diagnostics": primary.get("diagnostics") or {}})

    def _llm_json(self, p, system, user, model, temperature, wire_schema, schema, attempts, used, calls):
        comp = self._call_llm(p, system, user, model, temperature, attempts, used, wire_schema, calls)
        usages = [normalize_usage(comp.usage)]
        diag = dict(comp.diagnostics)
        for repair in (False, True):
            try:
                obj = validation.extract_json(comp.text)
                problems = validation.validate(obj, schema)
            except ValueError as exc:
                obj, problems = None, [str(exc)]
            if not problems:
                diag.update({k: v for k, v in sum_usage(usages).items() if k != "available" and v is not None})
                diag["usage_available"] = sum_usage(usages)["available"]
                return obj, sum_usage(usages), safe_diag(diag)
            attempts.append({"provider": p.name, "code": "invalid_ai_response", "retryable": True, "problems": problems[:3]})
            if repair:
                break
            fix = user + "\n\nYour previous answer was invalid: " + "; ".join(problems[:5]) + ". Reply again with ONLY the corrected JSON object."
            comp = self._call_llm(p, system, fix, model, 0.0, attempts, used, wire_schema, calls)   # one repair at most: every extra call costs free quota
            usages.append(normalize_usage(comp.usage))
            diag = dict(comp.diagnostics)
        raise ProviderError("provider_invalid_json", "The AI provider kept returning an answer that does not match the required structure", True, {**diag, "problems": problems[:3]})


def _local_cfg():
    from .config import ProviderConfig
    return ProviderConfig("local", "", "", ["local-sympy-v1"], "local-sympy-v1")
