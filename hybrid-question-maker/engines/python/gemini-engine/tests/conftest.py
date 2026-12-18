"""The older tests use English sample questions to exercise transport, rotation and fallback: switch only the
language rule off for them. tests/test_localize.py covers the rule itself."""
import pytest

from gemini_engine import manager

_real = manager.localize


@pytest.fixture(autouse=True)
def _any_language(monkeypatch):
    monkeypatch.setattr(manager, "localize", lambda q, ctx, env: _real(q, ctx, {"AI_OUTPUT_LANGUAGE": "any"}))
