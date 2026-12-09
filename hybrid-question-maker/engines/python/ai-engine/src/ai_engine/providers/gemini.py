"""Google Gemini generateContent adapter (key sent in a header, never in the URL).

What this adapter guarantees (each point has a test in tests/test_gemini.py):
  * structured output: responseMimeType=application/json and a responseJsonSchema limited to the keywords Gemini accepts;
    when Gemini rejects that optional setting the call is repeated ONCE without it and the fact is recorded;
  * Gemini 3.x models: no temperature override (Google advises against it) and thinkingLevel=minimal, because
    maxOutputTokens is ONE budget for thinking + visible text: a thinking model can spend all of it and answer nothing;
  * an answer is only a success when it contains text. Empty candidates, blocked prompts, SAFETY / RECITATION / other
    finish reasons and truncation (MAX_TOKENS) are each a separate, explained error, never an empty "success";
  * token counters are passed on exactly as Gemini reports them; when Gemini reports none, usage is empty (= unavailable).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from .base import Completion, Provider, ProviderError, check_https, scrub

# JSON-Schema keywords Gemini's responseJsonSchema accepts. Everything else (minLength, maxLength, pattern, ...) is dropped.
_SCHEMA_KEYS = {"type", "properties", "required", "items", "enum", "minItems", "maxItems", "minimum", "maximum", "description", "anyOf", "title"}
_THINKING_LEVELS = ("minimal", "low", "medium", "high")
_GEMINI3 = re.compile(r"^gemini-3(?:[.\-]|$)")

# finish reasons that mean "stopped normally"
_OK_FINISH = {"STOP", "FINISH_REASON_UNSPECIFIED", ""}


def to_response_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Convert the engine's small JSON-Schema subset to what Gemini's responseJsonSchema accepts.

    `type: ["string","null"]` becomes anyOf; length keywords are dropped (our own validator still enforces them after the call);
    an enum without a type gets `type: string`."""
    if not isinstance(schema, dict):
        return {}
    out: Dict[str, Any] = {}
    t = schema.get("type")
    if isinstance(t, list):
        kinds = [k for k in t if isinstance(k, str)]
        if len(kinds) == 1:
            t = kinds[0]
        else:
            base = {k: v for k, v in schema.items() if k != "type"}
            if isinstance(base.get("enum"), list):   # null belongs to the null branch, not to the string branch's enum
                base["enum"] = [e for e in base["enum"] if e is not None]
            return {"anyOf": [to_response_schema({**base, "type": k}) if k != "null" else {"type": "null"} for k in kinds]}
    if isinstance(t, str):
        out["type"] = t
    for key, value in schema.items():
        if key not in _SCHEMA_KEYS or key == "type":
            continue
        if key == "properties" and isinstance(value, dict):
            out["properties"] = {k: to_response_schema(v) for k, v in value.items()}
        elif key == "items" and isinstance(value, dict):
            out["items"] = to_response_schema(value)
        elif key == "anyOf" and isinstance(value, list):
            out["anyOf"] = [to_response_schema(v) for v in value]
        else:
            out[key] = value
    if "enum" in out and "type" not in out:
        out["type"] = "string"
    return out


def _is_gemini3(model: str) -> bool:
    return bool(_GEMINI3.match(model or ""))


class GeminiProvider(Provider):
    name = "gemini"

    def __init__(self, cfg):
        super().__init__(cfg)
        self._structured_rejected = False   # remembered for the rest of this process: do not pay for the same HTTP 400 twice

    def _headers(self, api_key=None):
        return {"x-goog-api-key": self._key(api_key)}

    def _extra(self, name: str, default: str) -> str:
        extra = getattr(self.cfg, "extra", None) or {}
        return str(extra.get(name, default)).strip()

    # ---- request ---------------------------------------------------------------------------
    def build_body(self, system: str, user: str, model: str, max_tokens: int, temperature: float, schema: Optional[dict], structured: bool = True) -> dict:
        gen: Dict[str, Any] = {"maxOutputTokens": max_tokens}
        if not _is_gemini3(model):
            gen["temperature"] = temperature
        if structured:
            gen["responseMimeType"] = "application/json"
            if schema:
                gen["responseJsonSchema"] = to_response_schema(schema)
        level = self._extra("thinking_level", "minimal").lower()
        if _is_gemini3(model) and level in _THINKING_LEVELS:
            gen["thinkingConfig"] = {"thinkingLevel": level}
        return {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": user}]}], "generationConfig": gen}

    def _structured_enabled(self) -> bool:
        return self._extra("structured", "1").lower() not in ("0", "false", "off", "no") and not self._structured_rejected

    def complete(self, system, user, model, max_tokens, temperature, timeout_s, api_key=None, schema=None) -> Completion:
        check_https(self.cfg.base_url)
        url = f"{self.cfg.base_url}/v1beta/models/{model}:generateContent"
        structured = self._structured_enabled()
        notes: List[str] = []
        try:
            body = self.build_body(system, user, model, max_tokens, temperature, schema, structured)
            out = self._http("POST", url, self._headers(api_key), body, timeout_s)
        except ProviderError as exc:
            if exc.code != "provider_unsupported_config":
                exc.diagnostics.setdefault("model", model)
                raise
            # Gemini refused an optional setting (schema / MIME type / thinking level). One retry with the plain request:
            # the prompt already demands JSON only and our validator checks the answer either way.
            self._structured_rejected = True
            notes.append("structured_output_rejected_retried_plain")
            body = self.build_body(system, user, model, max_tokens, temperature, None, structured=False)
            body["generationConfig"].pop("thinkingConfig", None)
            try:
                out = self._http("POST", url, self._headers(api_key), body, timeout_s)
            except ProviderError as exc2:
                exc2.diagnostics.update({"model": model, "notes": notes})
                if exc2.code == "provider_unsupported_config":   # the plain request failed for the same reason: a real setting problem
                    raise ProviderError("provider_misconfigured", "gemini rejected the request even without optional settings (HTTP 400); check the model and base URL", False, exc2.diagnostics)
                raise
            structured = False
        return self._parse(out, model, structured, notes)

    # ---- response --------------------------------------------------------------------------
    def _parse(self, out: dict, model: str, structured: bool, notes: List[str]) -> Completion:
        usage_raw = out.get("usageMetadata") if isinstance(out.get("usageMetadata"), dict) else {}
        usage = {k: v for k, v in usage_raw.items() if isinstance(v, int) and not isinstance(v, bool)}
        cands = out.get("candidates") if isinstance(out.get("candidates"), list) else []
        feedback = out.get("promptFeedback") if isinstance(out.get("promptFeedback"), dict) else {}
        cand: Dict[str, Any] = cands[0] if cands and isinstance(cands[0], dict) else {}
        finish = str(cand.get("finishReason") or "")
        diag: Dict[str, Any] = {
            "model": str(out.get("modelVersion") or model), "response_id": scrub(out.get("responseId"), 80) or None, "http_status": self.last_status,
            "candidate_count": len(cands), "finish_reason": finish or None, "usage_available": bool(usage), "structured_output": structured,
            "prompt_block_reason": scrub(feedback.get("blockReason"), 60) or None,
        }
        if feedback.get("blockReason"):
            diag["prompt_feedback"] = scrub(feedback.get("blockReasonMessage") or feedback.get("blockReason"), 200)
        if notes:
            diag["notes"] = list(notes)
        for k_out, k_in in (("input_tokens", "promptTokenCount"), ("output_tokens", "candidatesTokenCount"), ("thinking_tokens", "thoughtsTokenCount"),
                            ("cached_tokens", "cachedContentTokenCount"), ("total_tokens", "totalTokenCount")):
            if k_in in usage:
                diag[k_out] = usage[k_in]

        if feedback.get("blockReason"):
            raise ProviderError("provider_blocked_prompt", f"gemini blocked the request before answering ({scrub(feedback.get('blockReason'), 60)})", False, diag)
        if not cands:
            raise ProviderError("provider_empty_response", "gemini returned no candidates (nothing was generated)", True, diag)

        content = cand.get("content") if isinstance(cand.get("content"), dict) else {}
        parts = content.get("parts") if isinstance(content.get("parts"), list) else []
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str) and not p.get("thought"))

        if finish == "SAFETY":
            raise ProviderError("provider_blocked_safety", "gemini stopped because of its safety filter", False, diag)
        if finish == "RECITATION":
            raise ProviderError("provider_blocked_recitation", "gemini stopped because the answer would repeat protected text", False, diag)
        if finish == "MAX_TOKENS":
            think = diag.get("thinking_tokens")
            why = f" ({think} tokens were spent on thinking)" if think else ""
            raise ProviderError("provider_output_truncated", "gemini ran out of output tokens before finishing the answer" + why + ("; no text was produced" if not text.strip() else ""), False, diag)
        if finish not in _OK_FINISH:
            raise ProviderError("provider_blocked_other", f"gemini stopped early ({scrub(finish, 40)})", False, diag)
        if not text.strip():
            raise ProviderError("provider_empty_response", "gemini answered with an empty text" + ("" if usage else " and reported no token usage"), True, diag)
        return Completion(text, diag["model"], usage, diag)

    def live_models(self, timeout_s, api_key=None) -> List[str]:
        check_https(self.cfg.base_url)
        out = self._http("GET", f"{self.cfg.base_url}/v1beta/models", self._headers(api_key), None, timeout_s)
        return sorted(str(m.get("name", "")).removeprefix("models/") for m in out.get("models", []) if isinstance(m, dict) and m.get("name"))

    def live_model_info(self, model: str, timeout_s, api_key=None) -> Dict[str, Any]:
        """Does the live endpoint know this model and does it support generateContent? (used by `list_models check_live`)"""
        check_https(self.cfg.base_url)
        out = self._http("GET", f"{self.cfg.base_url}/v1beta/models/{model}", self._headers(api_key), None, timeout_s)
        methods = out.get("supportedGenerationMethods") if isinstance(out.get("supportedGenerationMethods"), list) else []
        return {"exists": True, "generate_content": "generateContent" in methods, "input_token_limit": out.get("inputTokenLimit"),
                "output_token_limit": out.get("outputTokenLimit")}
