"""AI engine: understand_question, generate_questions, extract_mcqs, reason_math, verify_answer, list_models.

Providers are selected by configuration (AI_PROVIDER, AI_FALLBACK_PROVIDERS, per-request `provider`/`model`);
keys come from environment variables only. See config.py.
"""
from __future__ import annotations

from .protocol import EngineInfo
from .tasks import Tasks

NAME = "ai-engine"
VERSION = "0.3.0"

_tasks = None


def tasks() -> Tasks:
    global _tasks
    if _tasks is None:
        _tasks = Tasks()
    return _tasks


def _describe(_req: dict):
    return INFO.describe()


def _ping(_req: dict):
    return {"pong": True}


INFO = EngineInfo(NAME, VERSION, {
    "describe": _describe, "ping": _ping,
    "understand_question": lambda r: tasks().understand_question(r),
    "generate_questions": lambda r: tasks().generate_questions(r),
    "extract_mcqs": lambda r: tasks().extract_mcqs(r),
    "reason_math": lambda r: tasks().reason_math(r),
    "verify_answer": lambda r: tasks().verify_answer(r),
    "list_models": lambda r: tasks().list_models(r),
}, [])
