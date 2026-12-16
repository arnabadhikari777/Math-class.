"""Reads the AI provider settings from the environment and describes them WITHOUT revealing any key.

Variables (every one is optional; a deployment that only has the old ``GEMINI_API_KEY_n`` / ``AI_GEMINI_*`` values behaves as before):

  keys           GEMINI_API_KEY[_n]   OPENAI_API_KEY[_n]   GROQ_API_KEY[_n]        any number of slots n (see keys.py)
  provider       AI_DEFAULT_PROVIDER=gemini            AI_FALLBACK_PROVIDERS=openai,groq     AI_PROVIDER_FALLBACK_ENABLED=true
  models         AI_GEMINI_DEFAULT_MODEL  AI_OPENAI_DEFAULT_MODEL  AI_GROQ_DEFAULT_MODEL    (empty = the adapter's built-in default)
  output format  AI_<P>_STRUCTURED = schema | json | off      (also 1 = schema, 0 = off)   AI_GEMINI_THINKING_LEVEL
                 AI_OPENAI_REASONING_EFFORT / AI_GROQ_REASONING_EFFORT (optional)
  limits         AI_PROVIDER_TIMEOUT_SECONDS=60  AI_PROVIDER_MAX_RETRIES=2  AI_MAX_OUTPUT_TOKENS=8192  AI_TEMPERATURE=0.9
                 AI_MAX_KEY_SLOTS=100  AI_KEY_PERMISSION_COOLDOWN_SECONDS=1800
  local tests    AI_<P>_BASE_URL (loopback only, never in production - see endpoints.py)

A wrong value never crashes the engine: it is replaced by the default and listed in ``issues`` (shown in the health report).
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional

from . import endpoints, keys
from .providers import ADAPTERS, CANONICAL_ORDER
from .providers import base as pb

THINKING_LEVELS = ("minimal", "low", "medium", "high", "off")
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
STRUCTURED_MODES = {"schema": pb.MODE_SCHEMA, "json": pb.MODE_JSON, "off": pb.MODE_OFF, "1": pb.MODE_SCHEMA, "0": pb.MODE_OFF,
                    "true": pb.MODE_SCHEMA, "false": pb.MODE_OFF}
_TRUE, _FALSE = {"1", "true", "yes", "on"}, {"0", "false", "no", "off"}
_NAME = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")


@dataclass
class ProviderConfig:
    name: str
    key_count: int
    model: str                      # the model that is used (configured, or the adapter's built-in default)
    model_configured: bool
    mode: str                       # first rung of the structured-output ladder
    thinking_level: Optional[str]
    reasoning_effort: Optional[str]
    base_url: str
    base_url_problem: Optional[str]

    @property
    def configured(self) -> bool:
        return self.key_count > 0


@dataclass
class Settings:
    default_provider: str
    fallback_enabled: bool
    requested_fallback: List[str]
    timeout_s: float
    max_retries: int
    max_output_tokens: int
    temperature: float
    max_key_slots: int
    permission_cooldown_s: int
    providers: Dict[str, ProviderConfig]
    issues: List[str] = field(default_factory=list)          # a value is wrong and was replaced by a default: the engine reports itself "degraded"
    issues_by_provider: Dict[str, List[str]] = field(default_factory=dict)
    notices: List[str] = field(default_factory=list)         # information only: the engine is doing exactly what it was designed to do (e.g. an unsafe endpoint override was ignored)

    def candidate_order(self) -> List[str]:
        """Providers in the order they would be tried: the default first, then the fallbacks - only when fallback is enabled."""
        order = [self.default_provider]
        if self.fallback_enabled:
            order += [p for p in self.requested_fallback if p not in order]
        return order


def _num(get, name: str, default, lo, hi, cast=int):
    """-> (value, problem or None)."""
    raw = get(name)
    if not raw:
        return default, None
    try:
        v = cast(raw)
    except ValueError:
        v = None
    if v is None or not (lo <= v <= hi):
        return default, f"{name} must be a number between {lo} and {hi}; the default {default} is used"
    return v, None


def load(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    get = lambda k: (env.get(k) or "").strip()  # noqa: E731
    issues: List[str] = []
    notices: List[str] = []
    per: Dict[str, List[str]] = {}

    def note(provider: Optional[str], msg: Optional[str]) -> None:
        if not msg:
            return
        issues.append(msg)
        if provider:
            per.setdefault(provider, []).append(msg)

    # ---- provider selection ----
    default = get("AI_DEFAULT_PROVIDER").lower() or "gemini"
    if default not in ADAPTERS:
        note(None, f"AI_DEFAULT_PROVIDER is not a known provider ({', '.join(ADAPTERS)}); gemini is used")
        default = "gemini"
    raw_fb = get("AI_FALLBACK_PROVIDERS")
    if raw_fb:
        fb: List[str] = []
        for part in raw_fb.split(","):
            n = part.strip().lower()
            if not n:
                continue
            if n not in ADAPTERS:
                note(None, "AI_FALLBACK_PROVIDERS lists a provider that is not known (" + ", ".join(ADAPTERS) + "); it is ignored")
            elif n != default and n not in fb:
                fb.append(n)
    else:
        fb = [p for p in CANONICAL_ORDER if p != default]  # unset: every other provider (it is used only if it has a key)
    enabled_raw = get("AI_PROVIDER_FALLBACK_ENABLED").lower()
    if enabled_raw and enabled_raw not in _TRUE | _FALSE:
        note(None, "AI_PROVIDER_FALLBACK_ENABLED must be true or false; true is used")
    fallback_enabled = enabled_raw not in _FALSE

    # ---- shared limits ----
    timeout_s, p1 = _num(get, "AI_PROVIDER_TIMEOUT_SECONDS", 60.0, 5.0, 300.0, float)
    max_retries, p2 = _num(get, "AI_PROVIDER_MAX_RETRIES", 2, 0, 5)
    max_tokens, p3 = _num(get, "AI_MAX_OUTPUT_TOKENS", 8192, 256, 65536)
    temperature, p4 = _num(get, "AI_TEMPERATURE", 0.9, 0.0, 2.0, float)
    max_slots, p5 = _num(get, "AI_MAX_KEY_SLOTS", keys.DEFAULT_MAX_SLOTS, 1, keys.HARD_MAX_SLOTS)
    cooldown, p6 = _num(get, "AI_KEY_PERMISSION_COOLDOWN_SECONDS", 1800, 60, 86400)
    for p in (p1, p2, p4, p5, p6):
        note(None, p)
    note("gemini", p3)  # the token limit is part of the Gemini block that older dashboards show

    # ---- per provider ----
    providers: Dict[str, ProviderConfig] = {}
    for name, adapter in ADAPTERS.items():
        up = name.upper()
        raw_model = adapter.clean_model(get(f"AI_{up}_DEFAULT_MODEL"))
        model, configured_model = adapter.default_model, False
        if raw_model:
            if adapter.model_ok(raw_model):
                model, configured_model = raw_model, True
            else:
                note(name, f"AI_{up}_DEFAULT_MODEL is not a valid model name; the built-in default {adapter.default_model} is used")
        mode_raw = get(f"AI_{up}_STRUCTURED").lower()
        mode = adapter.default_mode
        if mode_raw:
            if mode_raw in STRUCTURED_MODES and STRUCTURED_MODES[mode_raw] in adapter.ladder:
                mode = STRUCTURED_MODES[mode_raw]
            else:
                note(name, f"AI_{up}_STRUCTURED must be schema, json or off; {adapter.default_mode} is used")
        thinking = None
        if name == "gemini":
            t = get("AI_GEMINI_THINKING_LEVEL").lower()
            if t and t not in THINKING_LEVELS:
                note(name, "AI_GEMINI_THINKING_LEVEL is not one of " + ", ".join(THINKING_LEVELS))
            else:
                thinking = t or None
        effort = None
        if name in ("openai", "groq"):
            e = get(f"AI_{up}_REASONING_EFFORT").lower()
            if e and e not in REASONING_EFFORTS:
                note(name, f"AI_{up}_REASONING_EFFORT is not one of " + ", ".join(REASONING_EFFORTS))
            else:
                effort = e or None
        base, problem = endpoints.resolve_base_url(name, env)
        if problem:
            notices.append(problem)   # ignoring an unsafe endpoint override is correct behaviour, not a fault: it must never make the engine "not ready"
        providers[name] = ProviderConfig(name, len(keys.discover(adapter.env_prefix, env, max_slots)), model, configured_model, mode,
                                         thinking, effort, base, problem)
    return Settings(default, fallback_enabled, fb, float(timeout_s), int(max_retries), int(max_tokens), float(temperature), int(max_slots),
                    int(cooldown), providers, issues, per, notices)


# ----------------------------------------------------------------------------------------------------------- description

def describe(env: Mapping[str, str] | None = None) -> Dict[str, Any]:
    """The Gemini block of the health report (kept for backward compatibility). Never contains a key."""
    s = load(env)
    p = s.providers["gemini"]
    return {
        "configured": p.configured,
        "key_count": p.key_count,
        "default_model": p.model if p.model_configured else None,
        "thinking_level": p.thinking_level,
        "structured_output": p.mode != pb.MODE_OFF,
        "max_output_tokens": s.max_output_tokens,
        "issues": list(s.issues_by_provider.get("gemini", [])),
        "api_requests_made": 0,
    }


def describe_all(env: Mapping[str, str] | None = None) -> Dict[str, Any]:
    """Configuration summary of every provider (counts and names only)."""
    s = load(env)
    return {
        "default_provider": s.default_provider,
        "fallback_enabled": s.fallback_enabled,
        "fallback_order": s.candidate_order()[1:],
        "timeout_s": s.timeout_s,
        "max_retries": s.max_retries,
        "providers": {n: {"configured": p.configured, "key_count": p.key_count, "model": p.model, "model_configured": p.model_configured,
                          "structured_mode": p.mode} for n, p in s.providers.items()},
        "issues": list(s.issues),
        "notices": list(s.notices),
    }
