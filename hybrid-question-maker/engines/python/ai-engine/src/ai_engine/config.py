"""AI engine configuration, read ONLY from environment variables (no keys in code or files).

AI_PROVIDER              default provider name (default: local)
AI_FALLBACK_PROVIDERS    comma list tried in order when the default fails with a retryable error
AI_TIMEOUT_S             per HTTP call timeout (default 45)      AI_MAX_RETRIES   retries per provider (default 1)
AI_RETRY_BASE_S          backoff base seconds (default 0.5)      AI_MAX_OUTPUT_TOKENS (default 4096)
AI_GEMINI_THINKING_LEVEL minimal|low|medium|high|off (default minimal; Gemini 3.x models only - thinking shares the output budget)
AI_GEMINI_STRUCTURED     1|0 send responseMimeType + responseJsonSchema (default 1)
AI_VERIFY_LLM            1 = independent model solve for answers SymPy cannot check (default 0: free quota); AI_VERIFY_MAX_CALLS cap (20)
Per provider (NAME = OPENAI | ANTHROPIC | GEMINI | COMPAT):
  <NAME>_API_KEY   secret          AI_<NAME>_BASE_URL  override endpoint     AI_<NAME>_MODELS  comma list of allowed models
  AI_<NAME>_DEFAULT_MODEL          default model for that provider
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Dict, List, Mapping, Optional, Tuple

DEFAULT_MODELS = {
    "openai": ["gpt-4o-mini"],
    "anthropic": ["claude-sonnet-4-5"],
    # Stable model IDs verified against https://ai.google.dev/gemini-api/docs/models (Dec 2026).
    # Prefer the low-cost Flash-Lite for MCQ extraction; override with AI_GEMINI_MODELS / AI_GEMINI_DEFAULT_MODEL when needed.
    # Do NOT use unverified "-latest" aliases — they return HTTP 400 from the live API.
    "gemini": ["gemini-3.5-flash-lite", "gemini-2.5-flash-lite"],
    "compat": [],
    "local": ["local-sympy-v1"],
}
DEFAULT_BASE_URL = {
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com",
    "gemini": "https://generativelanguage.googleapis.com",
    "compat": "",
}
KEY_ENV = {"openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY", "compat": "COMPAT_API_KEY"}
MAX_KEY_SLOTS = 10
# names the orchestrator may forward to this engine (manifest env_passthrough); never logged, never returned
PASSTHROUGH_ENV = ["AI_PROVIDER", "AI_FALLBACK_PROVIDERS", "AI_TIMEOUT_S", "AI_MAX_RETRIES", "AI_RETRY_BASE_S", "AI_MAX_OUTPUT_TOKENS",
                   "AI_GEMINI_THINKING_LEVEL", "AI_GEMINI_STRUCTURED", "AI_CHUNK_MIN_CHARS", "AI_VERIFY_LLM", "AI_VERIFY_MAX_CALLS",
                   "AI_KEY_COOLDOWN_S", "AI_KEY_MAX_COOLDOWN_S", "AI_KEYPOOL_STATE", "AI_CHUNK_CHARS", "AI_MAX_MCQ_CHUNKS",
                   *KEY_ENV.values(), *[f"{v}_{i}" for v in KEY_ENV.values() for i in range(1, MAX_KEY_SLOTS + 1)],
                   *[f"AI_{n.upper()}_{s}" for n in ("openai", "anthropic", "gemini", "compat") for s in ("BASE_URL", "MODELS", "DEFAULT_MODEL")]]


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    api_key: str                     # first key (kept for callers that only need "is there a key")
    base_url: str
    models: List[str]
    default_model: str
    api_keys: Tuple[Tuple[int, str], ...] = ()   # ((slot number, secret), ...) in use order; the secret never leaves this process
    extra: Dict[str, str] = field(default_factory=dict)   # non-secret provider switches (e.g. gemini thinking_level)


@dataclass(frozen=True)
class Settings:
    default_provider: str
    fallbacks: List[str]
    timeout_s: float
    max_retries: int
    retry_base_s: float
    max_output_tokens: int
    providers: Dict[str, ProviderConfig]
    key_cooldown_s: float = 65.0
    key_max_cooldown_s: float = 21600.0
    keypool_state: str = ""
    chunk_chars: int = 6000
    max_mcq_chunks: int = 12
    chunk_min_chars: int = 600
    verify_llm: bool = False
    verify_max_calls: int = 20


def _float(env: Mapping[str, str], name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(env.get(name, "") or default)
    except ValueError:
        return default
    return min(hi, max(lo, v))


def load_keys(env: Mapping[str, str], name: str) -> Tuple[Tuple[int, str], ...]:
    """Slots 1..10 from <NAME>_API_KEY_<n>; a plain <NAME>_API_KEY counts as slot 1 when slot 1 is not set. Duplicates dropped."""
    base = KEY_ENV[name]
    found: List[Tuple[int, str]] = []
    seen = set()
    plain = (env.get(base) or "").strip()
    for i in range(1, MAX_KEY_SLOTS + 1):
        v = (env.get(f"{base}_{i}") or "").strip()
        if i == 1 and not v and plain:
            v = plain
        if v and v not in seen:
            seen.add(v)
            found.append((i, v))
    if plain and plain not in seen:   # a plain key next to numbered ones, not equal to any: use it after them
        found.append((MAX_KEY_SLOTS + 1, plain))
    return tuple(found)


def load_settings(env: Optional[Mapping[str, str]] = None) -> Settings:
    env = os.environ if env is None else env
    providers: Dict[str, ProviderConfig] = {}
    for name in ("openai", "anthropic", "gemini", "compat"):
        up = name.upper()
        keys = load_keys(env, name)
        key = keys[0][1] if keys else ""
        base = (env.get(f"AI_{up}_BASE_URL") or DEFAULT_BASE_URL[name]).strip().rstrip("/")
        models = [m.strip() for m in (env.get(f"AI_{up}_MODELS") or "").split(",") if m.strip()] or list(DEFAULT_MODELS[name])
        default_model = (env.get(f"AI_{up}_DEFAULT_MODEL") or (models[0] if models else "")).strip()
        if default_model and default_model not in models:
            models.insert(0, default_model)
        extra = {"thinking_level": (env.get("AI_GEMINI_THINKING_LEVEL") or "minimal").strip().lower(),
                 "structured": (env.get("AI_GEMINI_STRUCTURED") or "1").strip()} if name == "gemini" else {}
        providers[name] = ProviderConfig(name, key, base, models, default_model, keys, extra)
    fallbacks = [p.strip().lower() for p in (env.get("AI_FALLBACK_PROVIDERS") or "").split(",") if p.strip()]
    return Settings(
        default_provider=(env.get("AI_PROVIDER") or "local").strip().lower(),
        fallbacks=fallbacks,
        timeout_s=_float(env, "AI_TIMEOUT_S", 45, 1, 110),
        max_retries=int(_float(env, "AI_MAX_RETRIES", 1, 0, 5)),
        retry_base_s=_float(env, "AI_RETRY_BASE_S", 0.5, 0, 10),
        max_output_tokens=int(_float(env, "AI_MAX_OUTPUT_TOKENS", 4096, 64, 16384)),
        providers=providers,
        key_cooldown_s=_float(env, "AI_KEY_COOLDOWN_S", 65, 1, 86400),
        key_max_cooldown_s=_float(env, "AI_KEY_MAX_COOLDOWN_S", 21600, 1, 7 * 86400),
        keypool_state=(env.get("AI_KEYPOOL_STATE") or (os.path.join(env["HYBRID_WORK_DIR"], ".ai_keypool.json") if env.get("HYBRID_WORK_DIR") else "")).strip(),
        chunk_chars=int(_float(env, "AI_CHUNK_CHARS", 6000, 1000, 15000)),
        max_mcq_chunks=int(_float(env, "AI_MAX_MCQ_CHUNKS", 12, 1, 40)),
        chunk_min_chars=int(_float(env, "AI_CHUNK_MIN_CHARS", 600, 200, 5000)),
        verify_llm=(env.get("AI_VERIFY_LLM") or "0").strip().lower() in ("1", "true", "yes", "on"),
        verify_max_calls=int(_float(env, "AI_VERIFY_MAX_CALLS", 20, 0, 200)),
    )
