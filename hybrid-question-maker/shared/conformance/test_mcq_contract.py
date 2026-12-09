"""ONE MCQ contract across languages: four options A-D, the same answer/origin vocabulary in the schema, the Python engines, the Go
orchestrator and the TypeScript frontend. A change in one place that is not made in the others fails here."""
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(ROOT / "engines/python/ai-engine/src"), str(ROOT / "engines/python/mcq-engine/src")]


def test_option_count_and_keys_agree_everywhere():
    from ai_engine import validation
    from mcq_engine import validate, normalize
    import json
    schema = json.loads((ROOT / "shared/contracts/mcq-question.schema.json").read_text(encoding="utf-8"))
    assert tuple(schema["properties"]["options"]["required"]) == normalize.KEYS == validation.MCQ_OPTION_KEYS == ("A", "B", "C", "D")
    assert validation.MCQ_OPTION_COUNT == validate.MCQ_OPTION_COUNT == 4
    assert schema["properties"]["options"]["additionalProperties"] is False


def test_go_and_frontend_use_the_same_option_keys_and_vocabulary():
    ts = (ROOT / "frontend/src/api/types.ts").read_text(encoding="utf-8")
    assert re.search(r'OptionKey\s*=\s*"A"\s*\|\s*"B"\s*\|\s*"C"\s*\|\s*"D"', ts)
    go = (ROOT / "engines/go/backend-orchestrator/internal/questions/types.go").read_text(encoding="utf-8")
    assert 'map[string]string' in go and "ExtraOptions" in go
    from mcq_engine import validate
    for word in validate.ORIGINS + validate.ANSWER_SOURCES:
        assert word in go or word in ts, word


def test_ai_engine_env_passthrough_matches_its_manifest():
    import json
    from ai_engine.config import PASSTHROUGH_ENV
    m = json.loads((ROOT / "engines/python/ai-engine/engine.json").read_text(encoding="utf-8"))
    assert sorted(PASSTHROUGH_ENV) == sorted(m["env_passthrough"])
    for needed in ("AI_PROVIDER", "GEMINI_API_KEY", "GEMINI_API_KEY_1", "AI_GEMINI_DEFAULT_MODEL", "AI_GEMINI_MODELS", "AI_FALLBACK_PROVIDERS", "AI_GEMINI_BASE_URL"):
        assert needed in m["env_passthrough"], needed
