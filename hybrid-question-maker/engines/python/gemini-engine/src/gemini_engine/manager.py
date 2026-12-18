"""AI Provider Manager: one question, any provider, one contract.

For every ``question.generate`` request the manager

  1. walks the configured provider order ONCE (default provider, then the fallbacks - never a loop, never the same provider twice);
  2. inside a provider rotates through that provider's own key pool (429 -> park the key and use the next one, 401 -> disable the key,
     403 -> long cool-down, 5xx / network -> back-off then the next key);
  3. moves to the next provider only when the current one cannot answer (every key unusable, bad model, blocked, repeated bad output,
     unavailable) and fallback is enabled;
  4. accepts an answer ONLY after the shared strict validator (``validation.parse_model_text``) approved it - an invalid answer is never
     returned, so it can never be saved or sent to the verification engines;
  5. returns ONE normalised result, or one safe, provider-neutral error that says what failed - never a key, header or raw provider text.

It makes at most one question per call and keeps no half-finished work: if every provider fails, nothing is returned and Go (the only
coordinator) decides what happens to the job. That is why a failure can never duplicate or lose an already saved question.
"""
from __future__ import annotations

import os
import random
import time
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Mapping, Optional, Set

from . import client as gc
from . import endpoints, keys
from .config import Settings, load
from .providers import ADAPTERS
from .providers import base as pb
from . import usage
from .localize import localize
from .validation import parse_model_text

MAX_ATTEMPTS_PER_PROVIDER = 8
BAD_OUTPUT_LIMIT = 3
MAX_CAPABILITY_DROPS = 6          # "this model takes no thinking level / temperature / schema" downgrades per provider call
RATE_LIMIT_PARK_S = 60
QUOTA_PARK_S = 3600
MAX_PARK_S = 6 * 3600
SHORT_WAIT_S = 10                 # a rate limit that clears within this many seconds is waited out instead of failing the question
MIN_SLICE_S = 15.0

NOT_CONFIGURED = "not_configured"
TIMEOUT = "timeout"

# how to read one provider's failure
_QUOTA_LIKE = {pb.RATE_LIMITED, pb.QUOTA}
_AUTH_LIKE = {NOT_CONFIGURED, keys.AUTH_FAILED, keys.PERMISSION_DENIED, pb.AUTH, pb.PERMISSION}
_UNAVAILABLE = {pb.SERVER, pb.NETWORK, TIMEOUT}
_BAD_OUTPUT = {pb.BAD_OUTPUT, pb.EMPTY, pb.TRUNCATED}
_REJECTED = {pb.MODEL, pb.BAD_REQUEST, pb.BLOCKED, pb.REDIRECT}

_PLAIN = {
    pb.RATE_LIMITED: "rate limit reached", pb.QUOTA: "quota exhausted", pb.AUTH: "API key rejected", pb.PERMISSION: "access denied (check billing / permissions)",
    pb.MODEL: "model not available", pb.BAD_REQUEST: "request refused", pb.BLOCKED: "declined by the provider's safety rules",
    pb.SERVER: "provider error", pb.NETWORK: "could not be reached", TIMEOUT: "did not answer in time", pb.BAD_OUTPUT: "invalid answer",
    pb.EMPTY: "empty answer", pb.TRUNCATED: "answer cut off", pb.REDIRECT: "unexpected redirect", NOT_CONFIGURED: "no API key configured",
    keys.AUTH_FAILED: "every API key was rejected", keys.PERMISSION_DENIED: "access denied (check billing / permissions)",
}


class GenError(Exception):
    def __init__(self, code: str, message: str, retryable: bool = False, details: Optional[dict] = None):
        super().__init__(message)
        self.code, self.message, self.retryable, self.details = code, message, retryable, details or {}


class _Failed(Exception):
    def __init__(self, category: str, retry_after: Optional[int] = None):
        super().__init__(category)
        self.category, self.retry_after = category, retry_after


def _now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


class ProviderState:
    """Everything the engine remembers about one provider while it runs. Contains no key."""

    def __init__(self, name: str, cfg, pool: keys.KeyPool):
        self.name, self.cfg, self.pool = name, cfg, pool
        self.requests = 0
        self.last_success_at: Optional[str] = None
        self.last_error: Optional[str] = None
        self.last_error_at: Optional[str] = None
        self._seq = 0
        self.success_seq = 0
        self.error_seq = 0
        self.mode_idx: Dict[str, int] = {}           # model -> rung of the structured-output ladder that works
        self.dropped: Dict[str, Set[str]] = {}       # model -> request features this model refused

    def succeeded(self) -> None:
        self._seq += 1
        self.success_seq, self.last_success_at = self._seq, _now_iso()

    def failed(self, category: str) -> None:
        self._seq += 1
        self.error_seq, self.last_error, self.last_error_at = self._seq, category, _now_iso()


class Runtime:
    def __init__(self, env: Mapping[str, str] | None = None, clock: Callable[[], float] = time.monotonic):
        self.env: Mapping[str, str] = os.environ if env is None else env
        self.settings: Settings = load(self.env)
        self.allow_loopback = not endpoints.is_production(self.env)
        self.states: Dict[str, ProviderState] = {
            n: ProviderState(n, self.settings.providers[n], keys.KeyPool(a.env_prefix, self.env, clock, self.settings.max_key_slots))
            for n, a in ADAPTERS.items()}
        self.total_requests = 0

    # ------------------------------------------------------------------------------------------------------------ generation
    def generate(self, params: dict, deadline_ms: Optional[int], sleep: Callable[[float], None], post) -> Dict[str, Any]:
        s = self.settings
        order = s.candidate_order()
        usable = [n for n in order if len(self.states[n].pool) > 0]
        problems: List[Dict[str, Any]] = [{"provider": n, "problem": NOT_CONFIGURED} for n in order if n not in usable]
        if not usable:
            raise self._final(problems, order)
        started = time.monotonic()
        budget = (deadline_ms or 120000) / 1000.0 - 1.0
        counter = {"n": 0}
        for i, name in enumerate(usable):
            left = budget - (time.monotonic() - started)
            if left < 3:
                problems += [{"provider": n, "problem": TIMEOUT} for n in usable[i:]]
                break
            remaining = len(usable) - i
            share = left if remaining == 1 else max(min(left, MIN_SLICE_S), left / remaining)
            try:
                res = self._ask(name, params, time.monotonic() + share, counter, sleep, post)
            except _Failed as f:
                problems.append({"provider": name, "problem": f.category, "retry_after_s": f.retry_after})
                continue
            st = self.states[name]
            return {"question": res["question"], "model": st.cfg.model, "provider": name, "key_slot": res["slot"], "attempts": counter["n"],
                    "context": _echo_context(params["context"]), "generated_at": _now_iso(),
                    "fallback": {"used": name != s.default_provider, "default_provider": s.default_provider,
                                 "skipped": [{"provider": p["provider"], "problem": p["problem"]}   # only providers that were ahead of the one that answered
                                             for p in sorted(problems, key=lambda p: order.index(p["provider"])) if order.index(p["provider"]) < order.index(name)]}}
        raise self._final(problems, order)

    def _ask(self, name: str, params: dict, slice_end: float, counter: Dict[str, int], sleep, post) -> Dict[str, Any]:
        """All attempts at ONE provider. Returns the validated question or raises _Failed(category)."""
        s, st, adapter = self.settings, self.states[name], ADAPTERS[name]
        cfg, model = st.cfg, st.cfg.model
        ladder = adapter.ladder
        dropped = st.dropped.setdefault(model, set())
        mode_idx = st.mode_idx.get(model, ladder.index(cfg.mode))
        rs = pb.RequestSettings(s.max_output_tokens, s.temperature, cfg.thinking_level, cfg.reasoning_effort)
        instruction = params["instruction"]
        attempts = bad_output = drops = waits = 0
        server_errors: Dict[int, int] = {}
        last = pb.SERVER
        while attempts < MAX_ATTEMPTS_PER_PROVIDER:
            left = slice_end - time.monotonic()
            if left < 3:
                st.failed(TIMEOUT)
                raise _Failed(TIMEOUT)
            picked = st.pool.pick()
            if picked is None:
                reason, wait = st.pool.exhaustion()
                if reason == keys.RATE_LIMITED and 0 < wait <= SHORT_WAIT_S and left > wait + 3 and waits < 3:
                    waits += 1                      # a per-minute limit that clears in seconds: wait it out
                    sleep(wait + 0.2)
                    continue
                raise _Failed(reason, wait or None)             # exhaustion is a consequence of errors already recorded, not a new one
            slot, key = picked
            mode = ladder[mode_idx]
            prep = adapter.build(cfg.base_url, model, key, instruction, rs, mode, frozenset(dropped))
            attempts += 1
            counter["n"] += 1
            st.requests += 1
            self.total_requests += 1
            res = post(prep.url, prep.headers, prep.payload, _clamp(left, 3.0, s.timeout_s), self.allow_loopback)
            out = adapter.interpret(res, mode, frozenset(dropped))
            kind = out.kind
            if kind == pb.OK:
                try:
                    q = localize(parse_model_text(out.text or ""), params.get("context") or {}, self.env)
                except (ValueError, TypeError):
                    kind = pb.BAD_OUTPUT                   # never accepted, never saved
                else:
                    st.mode_idx[model] = mode_idx
                    st.succeeded()
                    return {"question": q, "slot": slot}
            usage.log(name, model, kind, res.body)
            if out.drop:                                   # the model refuses a feature: remove it and ask again (not a failed attempt)
                drops += 1
                attempts -= 1
                counter["n"] -= 1
                if drops > MAX_CAPABILITY_DROPS:
                    st.failed(pb.BAD_REQUEST)
                    raise _Failed(pb.BAD_REQUEST)
                if out.drop == "structured":
                    if mode_idx + 1 < len(ladder):
                        mode_idx += 1
                        st.mode_idx[model] = mode_idx
                        continue
                elif out.drop not in dropped:
                    dropped.add(out.drop)
                    continue
                attempts += 1
                counter["n"] += 1                          # nothing left to drop: this is a real failure
                kind = pb.BAD_REQUEST
            last = kind
            if kind == pb.RATE_LIMITED:
                st.pool.park(slot, _clamp(out.retry_after or RATE_LIMIT_PARK_S, 1, 900), keys.RATE_LIMITED)
                st.failed(kind)
            elif kind == pb.QUOTA:
                st.pool.park(slot, _clamp(out.retry_after or QUOTA_PARK_S, 60, MAX_PARK_S), keys.RATE_LIMITED)
                st.failed(kind)
            elif kind == pb.AUTH:
                st.pool.disable(slot, keys.AUTH_FAILED)
                st.failed(kind)
            elif kind == pb.PERMISSION:
                st.pool.park(slot, s.permission_cooldown_s, keys.PERMISSION_DENIED)
                st.failed(kind)
            elif kind in _REJECTED:                        # a different key cannot fix this: give the provider up
                st.failed(kind)
                raise _Failed(kind)
            elif kind in (pb.SERVER, pb.NETWORK):
                st.failed(kind)
                n = server_errors.get(slot, 0) + 1
                server_errors[slot] = n
                if n > s.max_retries:
                    st.pool.rotate()                       # a server-side problem is not the key's fault: try the next slot
                    server_errors[slot] = 0
                else:
                    sleep(min(0.5 * (2 ** (n - 1)), 4.0) * (1 + random.random() * 0.2))
            else:                                          # bad output / empty / truncated
                bad_output += 1
                st.failed(kind)
                if bad_output >= BAD_OUTPUT_LIMIT:
                    raise _Failed(kind)
        raise _Failed(last if last in (pb.SERVER, pb.NETWORK) else pb.SERVER)

    # ------------------------------------------------------------------------------------------------------------ errors
    def _final(self, problems: List[Dict[str, Any]], order: List[str]) -> GenError:
        """One safe, provider-neutral error that says what is wrong with each provider (never a secret or provider text)."""
        cats = {p["problem"] for p in problems}
        shown = [p for p in problems if p["problem"] != NOT_CONFIGURED] or problems   # unconfigured providers are noise next to a real failure
        brief = "; ".join(f"{p['provider']}: {_PLAIN.get(p['problem'], 'failed')}" for p in shown) or "no provider"
        only_default = not self.settings.fallback_enabled and any(len(self.states[n].pool) > 0 for n in ADAPTERS if n != order[0])
        tail = " Automatic fallback to other providers is switched off." if only_default else ""
        details: Dict[str, Any] = {"providers": [{"provider": p["provider"], "problem": p["problem"]} for p in problems]}
        if cats & _UNAVAILABLE:
            return GenError("ai_unavailable", f"The AI providers could not be reached or kept failing ({brief}).{tail}", True, details)
        if cats & _BAD_OUTPUT:
            return GenError("ai_bad_output", f"No AI provider returned a valid question ({brief}).{tail}", True, details)
        if cats & _QUOTA_LIKE:
            waits = [p["retry_after_s"] for p in problems if p["problem"] in _QUOTA_LIKE and p.get("retry_after_s")]
            details["retry_after_s"] = int(min(waits)) if waits else 60
            return GenError("quota_exhausted", f"Every configured AI provider has reached its quota or rate limit ({brief}). Try again later.{tail}", False, details)
        if cats & _REJECTED:
            return GenError("ai_request_rejected", f"The AI provider declined or rejected the request ({brief}).{tail}", False, details)
        reasons = {p["problem"] for p in problems}
        details["reason"] = ("permission_denied" if reasons & {keys.PERMISSION_DENIED, pb.PERMISSION} else
                             "auth_failed" if reasons & {keys.AUTH_FAILED, pb.AUTH} else "missing")
        if details["reason"] == "missing":
            return GenError("ai_not_configured", "No AI provider API key is configured on the server (set GEMINI_API_KEY_1, OPENAI_API_KEY_1 or "
                            f"GROQ_API_KEY_1).{tail}", False, details)
        return GenError("ai_not_configured", f"No working AI provider is configured ({brief}).{tail}", False, details)

    # ------------------------------------------------------------------------------------------------------------ health
    def health_report(self) -> Dict[str, Any]:
        """Per-provider status for the health endpoint. Counts, names and categories only: never a key, a header or a provider text."""
        s = self.settings
        order = s.candidate_order()
        provs: List[Dict[str, Any]] = []
        for name, adapter in ADAPTERS.items():
            st = self.states[name]
            summ = st.pool.summary()
            configured = summ["slots"] > 0
            if not configured:
                state = "not_configured"
            elif summ["usable"] == 0:
                state = "rate_limited" if st.pool.exhaustion()[0] == keys.RATE_LIMITED else "auth_failure"
            elif st.last_error in (pb.SERVER, pb.NETWORK, TIMEOUT) and st.error_seq > st.success_seq:
                state = "unavailable"
            else:
                state = "ready"
            ladder = adapter.ladder
            provs.append({
                "provider": name, "label": adapter.label, "configured": configured, "usable_key": summ["usable"] > 0, "ready": state == "ready",
                "state": state, "model": st.cfg.model, "model_configured": st.cfg.model_configured,
                "structured_mode": ladder[st.mode_idx.get(st.cfg.model, ladder.index(st.cfg.mode))],
                "is_default": name == s.default_provider, "fallback_position": order.index(name) if name in order else None,
                "key_slots": summ, "rate_limited_for_s": st.pool.retry_after() if state == "rate_limited" else 0,
                "requests_made": st.requests, "last_success_at": st.last_success_at,
                "last_error_category": st.last_error, "last_error_at": st.last_error_at,
                "issues": list(s.issues_by_provider.get(name, [])),
            })
        return {"default_provider": s.default_provider, "fallback_enabled": s.fallback_enabled,
                "fallback_order": order[1:], "effective_order": [n for n in order if len(self.states[n].pool) > 0],
                "providers": provs, "issues": list(s.issues), "notices": list(s.notices), "api_requests_made": self.total_requests}


def _echo_context(ctx: dict) -> Dict[str, Any]:
    """The selection the question was written for, copied from the REQUEST (never from the AI's text)."""
    out: Dict[str, Any] = {"class_name": ctx.get("class_name"), "subject": ctx.get("subject"), "chapter": ctx.get("chapter"),
                           "difficulty": ctx.get("difficulty")}
    if ctx.get("topic"):
        out["topic"] = ctx["topic"]
    return out


# ---------------------------------------------------------------------------------------------------------------- singleton
_runtime: Optional[Runtime] = None


def runtime(env: Mapping[str, str] | None = None, fresh: bool = False) -> Runtime:
    global _runtime
    if fresh or _runtime is None:
        _runtime = Runtime(env)
    return _runtime
