"""AI engine configuration, read ONLY from environment variables (no keys in code or files).

AI_PROVIDER              default provider name (default: local)
AI_FALLBACK_PROVIDERS    comma list tried in order when the default fails with a retryable error
AI_TIMEOUT_S             per HTTP call timeout (default 45)      AI_MAX_RETRIES   retries per provider (default 1)
AI_RETRY_BASE_S          backoff base seconds (default 0.5)      AI_MAX_OUTPUT_TOKENS (default 2048)
Per provider (NAME = OPENAI | ANTHROPIC | GEMINI | COMPAT):
  <NAME>_API_KEY   secret          AI_<NAME>_BASE_URL  override endpoint     AI_<NAME>_MODELS  comma list of allowed models
  AI_<NAME>_DEFAULT_MODEL          default model for that provider
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional

DEFAULT_MODELS = {
    "openai": ["gpt-4o-mini"],
    "anthropic": ["claude-sonnet-4-5"],
    "gemini": ["gemini-2.0-flash"],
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
# names the orchestrator may forward to this engine (manifest env_passthrough); never logged, never returned
PASSTHROUGH_ENV = ["AI_PROVIDER", "AI_FALLBACK_PROVIDERS", "AI_TIMEOUT_S", "AI_MAX_RETRIES", "AI_RETRY_BASE_S", "AI_MAX_OUTPUT_TOKENS",
                   *KEY_ENV.values(), *[f"AI_{n.upper()}_{s}" for n in ("openai", "anthropic", "gemini", "compat") for s in ("BASE_URL", "MODELS", "DEFAULT_MODEL")]]


@dataclass(frozen=True)
class ProviderConfig:
    name: str
    api_key: str
    base_url: str
    models: List[str]
    default_model: str


@dataclass(frozen=True)
class Settings:
    default_provider: str
    fallbacks: List[str]
    timeout_s: float
    max_retries: int
    retry_base_s: float
    max_output_tokens: int
    providers: Dict[str, ProviderConfig]


def _float(env: Mapping[str, str], name: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(env.get(name, "") or default)
    except ValueError:
        return default
    return min(hi, max(lo, v))


def load_settings(env: Optional[Mapping[str, str]] = None) -> Settings:
    env = os.environ if env is None else env
    providers: Dict[str, ProviderConfig] = {}
    for name in ("openai", "anthropic", "gemini", "compat"):
        up = name.upper()
        key = (env.get(KEY_ENV[name]) or "").strip()
        base = (env.get(f"AI_{up}_BASE_URL") or DEFAULT_BASE_URL[name]).strip().rstrip("/")
        models = [m.strip() for m in (env.get(f"AI_{up}_MODELS") or "").split(",") if m.strip()] or list(DEFAULT_MODELS[name])
        default_model = (env.get(f"AI_{up}_DEFAULT_MODEL") or (models[0] if models else "")).strip()
        if default_model and default_model not in models:
            models.insert(0, default_model)
        providers[name] = ProviderConfig(name, key, base, models, default_model)
    fallbacks = [p.strip().lower() for p in (env.get("AI_FALLBACK_PROVIDERS") or "").split(",") if p.strip()]
    return Settings(
        default_provider=(env.get("AI_PROVIDER") or "local").strip().lower(),
        fallbacks=fallbacks,
        timeout_s=_float(env, "AI_TIMEOUT_S", 45, 1, 110),
        max_retries=int(_float(env, "AI_MAX_RETRIES", 1, 0, 5)),
        retry_base_s=_float(env, "AI_RETRY_BASE_S", 0.5, 0, 10),
        max_output_tokens=int(_float(env, "AI_MAX_OUTPUT_TOKENS", 2048, 64, 8192)),
        providers=providers,
    )
