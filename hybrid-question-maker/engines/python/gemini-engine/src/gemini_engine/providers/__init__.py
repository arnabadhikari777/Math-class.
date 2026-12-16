"""Provider registry. To add a provider:

  1. write ``providers/<name>.py`` with a ``ProviderAdapter`` subclass (``build`` + ``interpret_*``);
  2. add its official endpoint to ``endpoints.OFFICIAL_BASE``;
  3. add an instance to ``ADAPTERS`` below.

Keys (``<PREFIX>_API_KEY[_n]``), model (``AI_<NAME>_DEFAULT_MODEL``), key rotation, fallback order, health report and validation
then work for it without touching the question-generation code.
"""
from __future__ import annotations

from typing import Dict, Tuple

from .base import ProviderAdapter
from .gemini import GeminiAdapter
from .groq import GroqAdapter
from .openai import OpenAIAdapter

ADAPTERS: Dict[str, ProviderAdapter] = {a.name: a for a in (GeminiAdapter(), OpenAIAdapter(), GroqAdapter())}
CANONICAL_ORDER: Tuple[str, ...] = tuple(ADAPTERS)  # gemini, openai, groq


def get(name: str) -> ProviderAdapter:
    return ADAPTERS[name]
