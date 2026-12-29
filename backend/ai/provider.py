# -*- coding: utf-8 -*-
"""Server-side AI provider calls with automatic fallback.

Everything is driven by .env (see .env.example). Keys never reach the browser.

  <NAME>_API_KEY      - put a key to switch that AI ON; leave it empty and that AI is simply OFF.
  AI_NAME_<REAL AI>   - the name STUDENTS see for that AI, e.g.  AI_NAME_GEMINI=Anubhab Dutta
                        (left side = the real AI so you always know which is which; students
                        never see the real name). Two AIs with the SAME name become ONE button:
                        the first is tried first, the other is its backup.
                        A key without a name still works, shown as "AI <number>".
  AI_PROVIDER_ORDER   - optional: only these AIs, in this order (also the order of the buttons).

API KEYS: every provider accepts up to FIVE keys (MAX_KEYS):
  GEMINI_API_KEY (primary, exactly as before) + GEMINI_API_KEY_1 .. GEMINI_API_KEY_4 (optional extras).
The primary key is tried first. A key that hits a rate limit / quota / is rejected is put on a cooldown (kept in
this process's memory only - no database, no Redis) and the next key is tried. After the cooldown the key becomes
eligible again, so a temporary failure never disables a key for good. Only real provider/API failures rotate a
key - never a hard question or a weak answer.

If every key of an AI fails (timeout, network, 429, 5xx, empty answer) the next AI is tried automatically.
Error text is never forwarded to students.
"""
import hashlib
import logging
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse

import requests

log = logging.getLogger(__name__)

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"
QWEN_DIRECT_URL = "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions"

# ---------------------------------------------------------------------------
# Real providers.  kind: gemini | anthropic | openai (= OpenAI-compatible chat/completions).
# The model of every provider can be changed from .env with its <model_env> variable.
# ---------------------------------------------------------------------------
PROVIDERS = {
    "gemini": dict(kind="gemini", label="Gemini", key_env="GEMINI_API_KEY",
                   model_env="GEMINI_MODEL", model="gemini-3.5-flash-lite"),
    # --- Groq: ONE key (GROQ_API_KEY) runs gpt-oss-120b, gpt-oss-20b (and Qwen if QWEN_API_KEY is empty) ---
    "gpt-oss": dict(kind="openai", label="Groq \u00b7 gpt-oss", url=GROQ_URL, key_env="GROQ_API_KEY",
                    model_env="GPT_OSS_MODEL", model="openai/gpt-oss-120b"),
    # Qwen: with QWEN_API_KEY it talks to Alibaba directly; otherwise it is run on Groq (GROQ_API_KEY).
    "qwen": dict(kind="openai", label="Qwen", url=QWEN_DIRECT_URL, key_env="QWEN_API_KEY",
                 url_env="QWEN_BASE_URL", model_env="QWEN_MODEL", model="qwen-plus",
                 groq_fallback=dict(label="Groq \u00b7 Qwen", model="qwen/qwen3.8-27b")),
    "groq": dict(kind="openai", label="Groq \u00b7 gpt-oss-20b", url=GROQ_URL, key_env="GROQ_API_KEY",
                 model_env="GROQ_COMPOUND_MODEL", model="openai/gpt-oss-20b"),
    "openai": dict(kind="openai", label="OpenAI", url="https://api.openai.com/v1/chat/completions",
                   key_env="OPENAI_API_KEY", model_env="OPENAI_MODEL", model="gpt-6-luna",
                   tokens_param="max_completion_tokens"),
    "anthropic": dict(kind="anthropic", label="Claude (Anthropic)", key_env="ANTHROPIC_API_KEY",
                      model_env="ANTHROPIC_MODEL", model="claude-haiku-5-5"),
    "deepseek": dict(kind="openai", label="DeepSeek", url="https://api.deepseek.com/chat/completions",
                     key_env="DEEPSEEK_API_KEY", model_env="DEEPSEEK_MODEL", model="deepseek-chat"),
    "mistral": dict(kind="openai", label="Mistral", url="https://api.mistral.ai/v1/chat/completions",
                    key_env="MISTRAL_API_KEY", model_env="MISTRAL_MODEL", model="mistral-small-latest"),
    "openrouter": dict(kind="openai", label="OpenRouter", url="https://openrouter.ai/api/v1/chat/completions",
                       key_env="OPENROUTER_API_KEY", model_env="OPENROUTER_MODEL", model="openrouter/auto"),
    "xai": dict(kind="openai", label="xAI Grok", url="https://api.x.ai/v1/chat/completions",
                key_env="XAI_API_KEY", model_env="XAI_MODEL", model="grok-4"),
    "together": dict(kind="openai", label="Together AI", url="https://api.together.xyz/v1/chat/completions",
                     key_env="TOGETHER_API_KEY", model_env="TOGETHER_MODEL",
                     model="meta-llama/Llama-3.3-70B-Instruct-Turbo"),
    "cerebras": dict(kind="openai", label="Cerebras", url="https://api.cerebras.ai/v1/chat/completions",
                     key_env="CEREBRAS_API_KEY", model_env="CEREBRAS_MODEL", model="llama-3.3-70b"),
    "perplexity": dict(kind="openai", label="Perplexity", url="https://api.perplexity.ai/chat/completions",
                       key_env="PERPLEXITY_API_KEY", model_env="PERPLEXITY_MODEL", model="sonar"),
    # any other OpenAI-compatible service: set CUSTOM_AI_BASE_URL + CUSTOM_AI_API_KEY + CUSTOM_AI_MODEL
    "custom": dict(kind="openai", label="Custom AI", url_env="CUSTOM_AI_BASE_URL", key_env="CUSTOM_AI_API_KEY",
                   model_env="CUSTOM_AI_MODEL", model=""),
}
REAL_LABELS = {k: v["label"] for k, v in PROVIDERS.items()}

# Names students see when .env has no AI_NAME_<PROVIDER> for these four (the old built-in behaviour).
_DEFAULT_NAMES = {"gemini": "Anubhab Dutta", "gpt-oss": "Arnab Adhikari", "qwen": "Qwen", "groq": "Compound"}
# Stable, harmless ids sent to the browser (never the real provider name).
_LEGACY_IDS = {"gemini": "anubhab", "gpt-oss": "arnab"}


class AIError(Exception):
    """code is machine readable; message is safe to show to the student."""

    def __init__(self, code, message, status=503):
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


class _ProviderFailed(Exception):
    """A provider call failed. ``kind`` decides what the key rotation does next:
    rate | quota | invalid  -> this KEY is the problem: cool it down and try the next key
    temp | model | bad_request | other -> not the key's fault: stop using more keys of this AI, go to the next AI."""

    def __init__(self, message, kind="other", status=None, retry_after=None):
        super().__init__(message)
        self.kind, self.status, self.retry_after = kind, status, retry_after


def _env(name, default=""):
    return os.environ.get(name, default).strip()


def _csv(value):
    return [p.strip().lower() for p in (value or "").split(",") if p.strip()]


# ------------------------------------------------------------------ what students see
def _index(provider):
    return list(PROVIDERS).index(provider) + 1


def _choice_id(provider):
    return _LEGACY_IDS.get(provider) or f"ai{_index(provider)}"


def provider_name(provider):
    """Student-facing name of one real provider: AI_NAME_<PROVIDER> > built-in default > 'AI <n>'."""
    env_key = "AI_NAME_" + provider.upper().replace("-", "_")
    name = _env(env_key) or _DEFAULT_NAMES.get(provider) or f"AI {_index(provider)}"
    return name


def _choices_table():
    """[(choice_id, student name, (real providers...)), ...]  Same name => one merged choice."""
    wanted = [p for p in _csv(_env("AI_PROVIDER_ORDER")) if p in PROVIDERS]
    ordered = wanted + [p for p in PROVIDERS if p not in wanted]
    groups = {}
    for p in ordered:
        nm = provider_name(p)
        groups.setdefault(" ".join(nm.split()).lower(), [nm, []])[1].append(p)
    return [(_choice_id(provs[0]), nm, tuple(provs)) for nm, provs in groups.values()]


def alias_of(provider_name_):
    """(choice_id, student-facing name) for a real provider, or (None, None)."""
    for cid, label, provs in _choices_table():
        if provider_name_ in provs:
            return cid, label
    return None, None


def _explicit_name(provider):
    return bool(_env("AI_NAME_" + provider.upper().replace("-", "_")))


def student_choices():
    """Buttons students see: every AI whose NAME is saved in .env (even if its key is missing or it
    is currently failing) plus every AI that has a working key. Never contains real names.
    If a student picks one that cannot answer, the next working AI answers instead."""
    order = configured_order()
    allowed = _csv(_env("AI_PROVIDER_ORDER"))
    out = []
    for cid, label, provs in _choices_table():
        shown = [p for p in provs if p in order or (_explicit_name(p) and (not allowed or p in allowed))]
        if shown:
            out.append({"id": cid, "label": label})
    return out


def real_label(provider_name_):
    """Real provider label - for the teacher's AI Chats page only."""
    return REAL_LABELS.get(provider_name_, provider_name_ or "")


# ------------------------------------------------------------------ keys (up to five per provider)
MAX_KEYS = 5
KEY_SUFFIXES = ("", "_1", "_2", "_3", "_4")      # GEMINI_API_KEY, GEMINI_API_KEY_1 ... GEMINI_API_KEY_4
_OFF = ("0", "false", "no", "off")


def key_env_names(key_env):
    """['GEMINI_API_KEY', 'GEMINI_API_KEY_1', ... 'GEMINI_API_KEY_4'] - every supported variable of one provider."""
    return [key_env + s for s in KEY_SUFFIXES]


def _keys_for(key_env):
    """The non-empty keys of one provider, primary first, duplicates removed, at most MAX_KEYS."""
    out = []
    for var in key_env_names(key_env):
        v = _env(var)
        if v and v not in out:
            out.append(v)
    return out[:MAX_KEYS]


def _all_key_values():
    vals = set()
    for spec in PROVIDERS.values():
        for var in key_env_names(spec["key_env"]):
            v = _env(var)
            if len(v) >= 6:
                vals.add(v)
    return vals


def _slot(key_env, key):
    """Human number of a key (1 = primary ... 5) - used in logs/diagnostics instead of any key text."""
    keys = _keys_for(key_env)
    return keys.index(key) + 1 if key in keys else 0


# ------------------------------------------------------------------ provider config
class _Route:
    """Everything needed to call one provider, resolved from the CURRENT environment (nothing is cached)."""

    def __init__(self, keys, url, model, mode="direct", problem="", note=""):
        self.keys, self.url, self.model, self.mode, self.problem, self.note = keys, url, model, mode, problem, note

    @property
    def usable(self):
        return bool(self.keys) and bool(self.model) and not self.problem


def _chat_url(base):
    """Base URL or full endpoint -> full /chat/completions endpoint. '' if it is not a usable http(s) URL."""
    base = (base or "").strip().rstrip("/")
    try:
        parsed = urlparse(base)
    except ValueError:
        return ""
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        return ""
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1"):
        return ""                                   # never send a key over plain http to a remote host
    return base if base.endswith("/chat/completions") else base + "/chat/completions"


def _qwen_route():
    """Qwen has three clearly separated states (never mixed up silently):
       direct       - QWEN_API_KEY present: Alibaba (or QWEN_BASE_URL), model QWEN_MODEL (default qwen-plus)
       groq-hosted  - no QWEN key, a GROQ key exists, QWEN_GROQ_FALLBACK not 0, QWEN_BASE_URL not set
       disabled / misconfigured / off - Qwen is not used, and the reason is kept for the teacher's test page."""
    spec = PROVIDERS["qwen"]
    if _env("QWEN_ENABLED", "1").lower() in _OFF:
        return _Route([], "", "", mode="disabled", problem="Qwen is switched off (QWEN_ENABLED=0).")
    base = _env("QWEN_BASE_URL")
    own_keys = _keys_for("QWEN_API_KEY")
    model = _env("QWEN_MODEL")
    url = QWEN_DIRECT_URL
    if base:
        url = _chat_url(base)
        if not url:
            return _Route([], "", model or spec["model"], mode="misconfigured",
                          problem="QWEN_BASE_URL is not a valid https:// address, so Qwen is not used.")
    if own_keys:
        return _Route(own_keys, url, model or spec["model"], mode="direct")
    if base:
        return _Route([], url, model or spec["model"], mode="misconfigured",
                      problem="QWEN_BASE_URL is set but QWEN_API_KEY is empty. Qwen is NOT sent to Groq in this "
                              "case (that would send your Groq key to another address).")
    groq_keys = _keys_for("GROQ_API_KEY")
    if groq_keys and _env("QWEN_GROQ_FALLBACK", "1").lower() not in _OFF:
        # a Groq model id has the form  vendor/model; a plain Alibaba name such as qwen-plus cannot run on Groq
        groq_model = _env("QWEN_GROQ_MODEL") or (model if "/" in model else "") or spec["groq_fallback"]["model"]
        return _Route(groq_keys, GROQ_URL, groq_model, mode="groq-hosted",
                      note="Qwen runs on Groq because QWEN_API_KEY is empty.")
    return _Route([], url, model or spec["model"], mode="off")


def _resolve(name):
    spec = PROVIDERS[name]
    if name == "qwen":
        return _qwen_route()
    keys = _keys_for(spec["key_env"])
    url = spec.get("url", "")
    problem = ""
    if spec.get("url_env"):                      # CUSTOM_AI_BASE_URL
        base = _env(spec["url_env"])
        if base:
            url = _chat_url(base)
            if not url:
                problem = "%s is not a valid https:// address." % spec["url_env"]
        elif not url:
            url = ""
    model = _env(spec["model_env"]) or spec["model"]
    return _Route(keys, url, model, mode="direct", problem=problem)


def _route(name):
    """(primary key, url, model) - kept for older callers/tests."""
    r = _resolve(name)
    return (r.keys[0] if r.keys else ""), r.url, r.model


def _usable(name):
    r = _resolve(name)
    if not r.usable:
        return False
    if PROVIDERS[name]["kind"] == "openai" and not r.url:
        return False
    return True


def configured_order():
    """Providers that will actually be tried, in order (only those with a key)."""
    wanted = _csv(_env("AI_PROVIDER_ORDER")) or list(PROVIDERS)
    seen, out = set(), []
    for p in wanted:
        if p in PROVIDERS and p not in seen and _usable(p):
            seen.add(p)
            out.append(p)
    return out


def is_enabled():
    if _env("AI_ENABLED", "1").lower() in _OFF:
        return False
    return bool(configured_order())


def _timeout():
    try:
        return max(5, min(60, int(_env("AI_TIMEOUT_SECONDS", "20"))))
    except ValueError:
        return 20


# ------------------------------------------------------------------ key cooldowns (in memory, per process)
# Why in memory: no Redis / paid service is needed and nothing secret is stored. On PythonAnywhere every web
# worker keeps its own small table, so a key may be tried once per worker before all workers know it is cooling;
# that costs at most one extra fast error response, never a wrong answer.
_COOLDOWN_DEFAULTS = {"rate": 60, "quota": 900, "invalid": 1800, "temp": 20}
_COOLDOWN_ENV = {"rate": "AI_KEY_COOLDOWN_RATE_SECONDS", "quota": "AI_KEY_COOLDOWN_QUOTA_SECONDS",
                 "invalid": "AI_KEY_COOLDOWN_INVALID_SECONDS", "temp": "AI_KEY_COOLDOWN_TEMP_SECONDS"}
_MAX_COOLDOWN = 6 * 3600
_cool = {}                    # (provider, key fingerprint) -> (monotonic time when usable again, kind)
_cool_lock = threading.Lock()


def _fp(key):
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]


def _cooldown_seconds(kind, retry_after=None):
    try:
        base = int(_env(_COOLDOWN_ENV[kind], str(_COOLDOWN_DEFAULTS[kind])))
    except ValueError:
        base = _COOLDOWN_DEFAULTS[kind]
    base = max(1, min(_MAX_COOLDOWN, base))
    if retry_after:                         # the provider said how long to wait: respect it (within sane limits)
        base = max(base if kind != "rate" else 1, min(_MAX_COOLDOWN, int(retry_after)))
    return base


def _cooling(name, key):
    """(seconds left, kind) if the key is cooling down, else None. Expired entries are removed."""
    k = (name, _fp(key))
    with _cool_lock:
        entry = _cool.get(k)
        if not entry:
            return None
        left = entry[0] - time.monotonic()
        if left <= 0:
            del _cool[k]
            return None
        return left, entry[1]


def _start_cooldown(name, key, kind, retry_after=None):
    secs = _cooldown_seconds(kind, retry_after)
    with _cool_lock:
        _cool[(name, _fp(key))] = (time.monotonic() + secs, kind)
    return secs


def _key_ok(name, key):
    with _cool_lock:
        _cool.pop((name, _fp(key)), None)


def reset_key_state():
    """Forget every cooldown (used by tests)."""
    with _cool_lock:
        _cool.clear()


# ------------------------------------------------------------------ error details (teacher/log only)
_LONG_TOKEN = re.compile(r"[A-Za-z0-9_\-\.]{20,}")
_MASKED = re.compile(r"\S*\*{2,}\S*")
_QUOTA_WORDS = ("insufficient_quota", "billing", "exceeded your current quota", "out of credit", "credit balance",
                "no credit", "per day", "daily", "balance", "payment required")
_BAD_KEY_WORDS = ("api key not valid", "api_key_invalid", "invalid api key", "incorrect api key",
                  "invalid_api_key", "api key expired", "authentication")


def _redact(text):
    """Remove anything that looks like (part of) an API key from provider error text."""
    text = _MASKED.sub("[hidden]", str(text))
    text = _LONG_TOKEN.sub("[hidden]", text)
    for k in _all_key_values():
        text = text.replace(k, "[hidden]")
    return " ".join(text.split())


def _retry_after_seconds(r, body):
    """Seconds the provider asks us to wait: Retry-After header or Gemini's RetryInfo ('34s'). None if unknown."""
    try:
        raw = (getattr(r, "headers", None) or {}).get("Retry-After")
        if raw and str(raw).strip().isdigit():
            return int(str(raw).strip())
    except Exception:
        pass
    try:
        for d in ((body.get("error") or {}).get("details") or []):
            delay = d.get("retryDelay") if isinstance(d, dict) else None
            if delay:
                m = re.match(r"^(\d+(?:\.\d+)?)s$", str(delay))
                if m:
                    return int(float(m.group(1))) + 1
    except Exception:
        pass
    return None


def _classify(status, reason):
    """HTTP status + provider reason -> rotation kind (see _ProviderFailed)."""
    low = (reason or "").lower()
    if status == 429:
        return "quota" if any(w in low for w in _QUOTA_WORDS) else "rate"
    if status == 402:
        return "quota"
    if status in (401, 403):
        return "invalid"
    if status in (400, 422) and any(w in low for w in _BAD_KEY_WORDS):
        return "invalid"                       # e.g. Gemini answers a wrong key with 400 API_KEY_INVALID
    if status == 404:
        return "model"
    if status in (408, 409, 425, 500, 502, 503, 504, 529) or (status and status >= 500):
        return "temp"
    if status in (400, 413, 422):
        return "bad_request"
    return "other"


def _http_failed(name, r):
    """Build the failure: HTTP status + the provider's own short reason + what kind of failure it is."""
    reason, body = "", {}
    try:
        body = r.json()
        err = body.get("error", body) if isinstance(body, dict) else body
        if isinstance(err, dict):
            reason = err.get("message") or err.get("msg") or err.get("detail") or ""
        elif isinstance(err, str):
            reason = err
        if not reason and isinstance(body, dict):
            reason = body.get("message") or ""
    except Exception:
        reason, body = "", {}
    if not isinstance(body, dict):
        body = {}
    return _ProviderFailed(f"{name} http {r.status_code}" + (": " + _redact(reason)[:140] if reason else ""),
                           kind=_classify(r.status_code, str(reason)), status=r.status_code,
                           retry_after=_retry_after_seconds(r, body))


def explain_error(exc):
    """Plain-language reason for the teacher (English), without secrets."""
    text = str(exc)
    low = text.lower()
    if isinstance(exc, _ProviderFailed):
        if " http 401" in low or " http 403" in low or getattr(exc, "kind", "") == "invalid":
            return text + " \u2192 the API key is wrong, expired, or not allowed for this model/region."
        if " http 402" in low:
            return text + " \u2192 no credit/balance on this account."
        if " http 404" in low:
            return text + " \u2192 model name or endpoint is wrong (set <NAME>_MODEL / QWEN_BASE_URL in .env)."
        if " http 429" in low:
            return text + " \u2192 rate limit or quota used up."
        return text
    if isinstance(exc, requests.exceptions.ProxyError) or "tunnel connection failed" in low:
        return ("Blocked by the hosting network (free PythonAnywhere accounts can only reach allowlisted sites). "
                "Upgrade the account or ask PythonAnywhere to allowlist this API domain.")
    if isinstance(exc, requests.exceptions.Timeout):
        return "Timed out: the AI did not answer in time."
    if isinstance(exc, requests.exceptions.ConnectionError):
        return "Could not connect to the AI server (network blocked or wrong URL)."
    return f"{type(exc).__name__}: {_redact(text)[:120]}"


# ------------------------------------------------------------------ API calls (one call = one key)
def _ask_gemini(name, system, turns, timeout, key, route):
    payload = {"contents": [{"role": "model" if t["role"] == "assistant" else "user",
                             "parts": [{"text": t["text"]}]} for t in turns],
               "generationConfig": {"maxOutputTokens": MAX_OUTPUT_TOKENS}}
    if system:
        payload["systemInstruction"] = {"parts": [{"text": system}]}
    r = requests.post(GEMINI_URL.format(model=route.model), headers={"x-goog-api-key": key},
                      json=payload, timeout=timeout)
    if r.status_code != 200:
        raise _http_failed(name, r)
    cand = (r.json().get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", [])).strip()
    if not text:
        raise _ProviderFailed(f"{name} empty")
    return text


def _ask_anthropic(name, system, turns, timeout, key, route):
    payload = {"model": route.model, "max_tokens": MAX_OUTPUT_TOKENS,
               "messages": [{"role": t["role"], "content": t["text"]} for t in turns]}
    if system:
        payload["system"] = system
    r = requests.post(ANTHROPIC_URL,
                      headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                               "content-type": "application/json"},
                      json=payload, timeout=timeout)
    if r.status_code != 200:
        raise _http_failed(name, r)
    blocks = r.json().get("content") or []
    text = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
    if not text:
        raise _ProviderFailed(f"{name} empty")
    return text


def _ask_openai_compat(name, system, turns, timeout, key, route):
    """Groq, Qwen, OpenAI, DeepSeek, Mistral, OpenRouter, xAI, Together, Cerebras, Perplexity, custom."""
    messages = [{"role": "system", "content": system}] if system else []
    messages += [{"role": t["role"], "content": t["text"]} for t in turns]
    # uniform OpenAI-compatible payload: no model-specific extras that could cause a 400
    payload = {"model": route.model, "messages": messages,
               PROVIDERS[name].get("tokens_param", "max_tokens"): MAX_OUTPUT_TOKENS}
    # gpt-6-luna (and other GPT-6 reasoning models) default to medium reasoning;
    # force none so answers stay fast and content is always in message.content
    if name == "openai":
        payload["reasoning_effort"] = "none"
    r = requests.post(route.url, headers={"Authorization": "Bearer " + key}, json=payload, timeout=timeout)
    if r.status_code != 200:
        raise _http_failed(name, r)
    text = str(((r.json().get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
    if not text:
        raise _ProviderFailed(f"{name} empty")
    return text


_CALLERS = {"gemini": _ask_gemini, "anthropic": _ask_anthropic, "openai": _ask_openai_compat}

# Answers are allowed to be longer than the old 1024 so a full derivation is never cut in the middle.
try:
    MAX_OUTPUT_TOKENS = max(256, min(8192, int(os.environ.get("AI_MAX_OUTPUT_TOKENS", "2048"))))
except ValueError:
    MAX_OUTPUT_TOKENS = 2048


# ------------------------------------------------------------------ key rotation inside ONE provider
def _failure_kind(exc):
    """Map any exception from one call to a rotation kind."""
    if isinstance(exc, _ProviderFailed):
        return exc.kind
    if isinstance(exc, requests.RequestException):
        return "temp"                          # timeout / network / proxy: not the key's fault
    return "other"


def _try_provider(name, system, turns, deadline, timeout, ignore_cooldown=False, skip=None):
    """Try the keys of one provider in order (primary first).

    Returns (text, attempts). Raises the LAST failure if nothing worked; ``attempts`` is also stored on it.
    Rotation happens only for key problems (rate limit, quota, rejected key). Anything else - a bad request,
    a wrong model name, a timeout, a 5xx - is not cured by another key, so the next AI is tried instead.
    A key that already failed in this request is never tried again (``skip`` is shared by the caller)."""
    route = _resolve(name)
    caller = _CALLERS[PROVIDERS[name]["kind"]]
    skip = skip if skip is not None else set()
    attempts, last = 0, None
    multi = len(route.keys) > 1
    for key in route.keys:
        if key in skip:
            continue
        if not ignore_cooldown and _cooling(name, key):
            continue
        remaining = deadline - time.monotonic()
        if remaining < 3:
            break
        skip.add(key)
        attempts += 1
        try:
            text = caller(name, system, turns, min(timeout, remaining), key, route)
            _key_ok(name, key)
            return text, attempts
        except (_ProviderFailed, requests.RequestException, ValueError) as exc:
            last = exc
            kind = _failure_kind(exc)
            secs = 0
            if kind in ("rate", "quota", "invalid"):
                secs = _start_cooldown(name, key, kind, getattr(exc, "retry_after", None))
            elif kind == "temp" and multi:
                secs = _start_cooldown(name, key, "temp")      # lets the next request start on another key
            log.warning("AI %s key #%d failed (%s): %s%s", name, _slot(PROVIDERS[name]["key_env"], key) or 0, kind,
                        explain_error(exc)[:200], " - cooling down %ds" % secs if secs else "")
            if kind not in ("rate", "quota", "invalid"):
                break                          # another key would not help
    if last is None:
        last = _ProviderFailed(f"{name} no key available", kind="other")
    last.attempts = attempts
    raise last


def ask(system, turns, prefer=None):
    """turns: [{"role": "user"|"assistant", "text": str}] ending with a user turn.
    system: str, or a function(provider_name) -> str (persona matches who answers).
    prefer: a student choice id - its AI(s) are tried first, the rest stay as automatic fallback.
    Returns (text, provider_name). Raises AIError."""
    order = configured_order()
    if prefer:
        group = next((provs for cid, _l, provs in _choices_table() if cid == prefer), ())
        first = [p for p in order if p in group]
        order = first + [p for p in order if p not in first]
    if _env("AI_ENABLED", "1").lower() in _OFF or not order:
        raise AIError("ai_not_configured", "AI assistant is not available right now.", 503)
    timeout = _timeout()
    deadline = time.monotonic() + timeout * 2
    made_a_call = False
    for name in order:                                          # pass 1: keys that are not cooling down
        if deadline - time.monotonic() < 3:
            break
        sys_text = system(name) if callable(system) else system
        try:
            text, attempts = _try_provider(name, sys_text, turns, deadline, timeout)
            return text, name
        except (_ProviderFailed, requests.RequestException, ValueError) as exc:
            made_a_call = made_a_call or getattr(exc, "attempts", 1) > 0
    if not made_a_call:
        # Every key of every AI is cooling down, so nothing was even tried. A cooldown is only our guess about
        # when a key recovers: make ONE last attempt per AI with the key that becomes free soonest.
        for name in order:
            if deadline - time.monotonic() < 3:
                break
            route = _resolve(name)
            waiting = []
            for key in route.keys:
                c = _cooling(name, key)
                if c and c[1] != "invalid":
                    waiting.append((c[0], key))
            if not waiting:
                continue
            key = min(waiting)[1]
            try:
                sys_text = system(name) if callable(system) else system
                one = _Route([key], route.url, route.model, route.mode)
                caller = _CALLERS[PROVIDERS[name]["kind"]]
                text = caller(name, sys_text, turns, min(timeout, deadline - time.monotonic()), key, one)
                _key_ok(name, key)
                return text, name
            except (_ProviderFailed, requests.RequestException, ValueError) as exc:
                kind = _failure_kind(exc)
                if kind in ("rate", "quota", "invalid"):
                    _start_cooldown(name, key, kind, getattr(exc, "retry_after", None))
    raise AIError("ai_unavailable", "The AI is busy or not responding. Please try again in a moment.", 503)


# ------------------------------------------------------------------ embeddings (AI memory)
_EMBED = {
    "gemini": ("GEMINI_API_KEY", "gemini-embedding-001"),
    "openai": ("OPENAI_API_KEY", "text-embedding-3-small"),
}


def embedding_config():
    """(provider, model, dimensions). One fixed model: vectors of different models can never be compared, so there
    is deliberately NO cross-provider fallback here (only key rotation)."""
    name = _env("AI_EMBEDDING_PROVIDER", "openai").lower()
    name = name if name in _EMBED else "openai"
    try:
        dim = max(64, min(3072, int(_env("AI_EMBEDDING_DIM", "768"))))
    except ValueError:
        dim = 768
    return name, _env("AI_EMBEDDING_MODEL") or _EMBED[name][1], dim


def embed(texts, query=False):
    """List of vectors for ``texts`` (max 100), using the same keys and cooldowns as chat. Raises AIError."""
    name, model, dim = embedding_config()
    keys = _keys_for(_EMBED[name][0])
    for key in keys:
        slot = "embed-" + name
        if _cooling(slot, key):
            continue
        try:
            if name == "gemini":
                r = requests.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/%s:batchEmbedContents" % model,
                    headers={"x-goog-api-key": key}, timeout=_timeout(),
                    json={"requests": [{"model": "models/" + model, "content": {"parts": [{"text": t}]},
                                        "taskType": "RETRIEVAL_QUERY" if query else "RETRIEVAL_DOCUMENT",
                                        "outputDimensionality": dim} for t in texts]})
            else:
                r = requests.post("https://api.openai.com/v1/embeddings", timeout=_timeout(),
                                  headers={"Authorization": "Bearer " + key},
                                  json={"model": model, "input": list(texts), "dimensions": dim})
            if r.status_code != 200:
                if r.status_code in (401, 403):
                    _start_cooldown(slot, key, "invalid")
                elif r.status_code == 429:
                    _start_cooldown(slot, key, "rate")
                log.warning("embedding request failed: HTTP %s", r.status_code)
                continue
            data = r.json()
            vectors = [e["values"] for e in data["embeddings"]] if name == "gemini" \
                else [e["embedding"] for e in data["data"]]
            if len(vectors) == len(texts) and all(len(v) == dim for v in vectors):
                return vectors
            log.warning("embedding response had an unexpected shape")
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            log.warning("embedding request failed: %s", type(exc).__name__)
    raise AIError("embedding_unavailable", "Memory search is not available right now.", 503)


# ------------------------------------------------------------------ teacher diagnostics
def _endpoint_host(name):
    r = _resolve(name)
    if PROVIDERS[name]["kind"] == "gemini":
        return "generativelanguage.googleapis.com"
    if PROVIDERS[name]["kind"] == "anthropic":
        return "api.anthropic.com"
    try:
        return urlparse(r.url).hostname or ""
    except ValueError:
        return ""


def config_summary():
    """Teacher tool, NO network calls: how every provider is configured right now. Never contains key text."""
    allowed = _csv(_env("AI_PROVIDER_ORDER"))
    out = []
    for name in PROVIDERS:
        if allowed and name not in allowed:
            continue
        r = _resolve(name)
        if not r.keys and not r.problem and not _explicit_name(name):
            continue
        keys = []
        for i, k in enumerate(r.keys, 1):
            c = _cooling(name, k)
            keys.append({"slot": i, "cooling_seconds": int(c[0]) + 1 if c else 0, "cooling_reason": c[1] if c else ""})
        out.append({"provider": real_label(name), "shown_as": provider_name(name), "mode": r.mode,
                    "model": r.model, "endpoint": _endpoint_host(name), "key_count": len(r.keys),
                    "usable": _usable(name), "problem": r.problem, "note": r.note, "keys": keys})
    return out


def _test_one_key(name, key, route, turns, timeout):
    t0 = time.monotonic()
    try:
        _CALLERS[PROVIDERS[name]["kind"]](name, "", turns, timeout, key, route)
        _key_ok(name, key)
        return {"status": "ok", "detail": "Working.", "ms": int((time.monotonic() - t0) * 1000)}
    except (_ProviderFailed, requests.RequestException, ValueError) as exc:
        kind = _failure_kind(exc)
        if kind in ("rate", "quota", "invalid"):
            _start_cooldown(name, key, kind, getattr(exc, "retry_after", None))
        return {"status": "failed", "detail": explain_error(exc)[:300], "ms": int((time.monotonic() - t0) * 1000)}


def diagnose():
    """Teacher tool: send one tiny question with EVERY key of every AI that has a key (or a saved name) and report
    what happened. Returns [{provider, shown_as, status: ok|partial|failed|no_key|disabled|misconfigured,
    detail, ms, mode, model, endpoint, keys:[{slot,status,detail,ms}]}]. Never contains key text."""
    out, jobs = [], []
    turns = [{"role": "user", "text": "Reply with the single word OK."}]
    allowed = _csv(_env("AI_PROVIDER_ORDER"))
    timeout = _timeout()
    pool = ThreadPoolExecutor(max_workers=6)
    try:
        for name in PROVIDERS:
            if allowed and name not in allowed:
                continue
            route = _resolve(name)
            has_key = _usable(name)
            if not has_key and not _explicit_name(name) and not route.problem:
                continue
            row = {"provider": real_label(name), "shown_as": provider_name(name), "status": "no_key",
                   "detail": "No API key in .env, so this AI is skipped (the next AI answers instead).", "ms": None,
                   "mode": route.mode, "model": route.model, "endpoint": _endpoint_host(name),
                   "key_count": len(route.keys), "keys": []}
            if route.note:
                row["note"] = route.note
            if route.problem:
                row.update(status="disabled" if route.mode == "disabled" else "misconfigured", detail=route.problem)
            elif has_key:
                for i, key in enumerate(route.keys, 1):
                    jobs.append((row, i, pool.submit(_test_one_key, name, key, route, turns, timeout)))
            out.append(row)
        for row, slot, fut in jobs:
            res = fut.result()
            row["keys"].append(dict(res, slot=slot))
        for row in out:
            ks = row["keys"]
            if not ks:
                continue
            ks.sort(key=lambda k: k["slot"])
            good = [k for k in ks if k["status"] == "ok"]
            row["ms"] = min((k["ms"] for k in good), default=ks[0]["ms"])
            if len(ks) == 1:
                row.update(status=ks[0]["status"], detail=ks[0]["detail"])
            elif len(good) == len(ks):
                row.update(status="ok", detail="Working - all %d keys answered." % len(ks))
            elif good:
                bad = ", ".join("key %d" % k["slot"] for k in ks if k["status"] != "ok")
                row.update(status="partial", detail="%d of %d keys working. Not working: %s." % (len(good), len(ks), bad))
            else:
                row.update(status="failed", detail="No key works. " + ks[0]["detail"])
    finally:
        pool.shutdown(wait=False)
    return out
