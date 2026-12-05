import pytest
from pathlib import Path

from hqm.config import ConfigError, Settings
from conftest import make_env, SECRET


def problems(env):
    with pytest.raises(ConfigError) as exc:
        Settings.from_env(env)
    return exc.value.problems, str(exc.value)


def test_empty_environment_lists_every_missing_variable():
    probs, text = problems({})
    for name in ("HYBRID_SECRET_KEY", "INTERNAL_API_SECRET", "HYBRID_MONGODB_URI",
                 "HYBRID_DATABASE_NAME", "HYBRID_API_BASE_URL"):
        assert any(name in p for p in probs), name
    assert ".env.example" in text


def test_valid_settings_and_dev_default_api_url():
    s = Settings.from_env(make_env(HYBRID_API_BASE_URL=None))
    assert s.api_base_url == "http://localhost:5001"
    assert s.platform == "local"


def test_errors_never_contain_secret_values():
    _, text = problems(make_env(HYBRID_SECRET_KEY="short-pa55-value", HYBRID_MONGODB_URI="notmongo://u:topsecret@h"))
    assert "short-pa55-value" not in text and "topsecret" not in text


@pytest.mark.parametrize("override,needle", [
    ({"HYBRID_SECRET_KEY": "x" * 10}, "HYBRID_SECRET_KEY must be at least"),
    ({"HYBRID_SECRET_KEY": "change-me-" + "x" * 40}, "placeholder"),
    ({"INTERNAL_API_SECRET": SECRET}, "must differ"),
    ({"HYBRID_MONGODB_URI": "http://x"}, "must start with mongodb"),
    ({"HYBRID_DATABASE_NAME": "math_class"}, "must start with 'hybrid'"),
    ({"HYBRID_DATABASE_NAME": "hybrid bad name"}, "must start with 'hybrid'"),
    ({"HYBRID_ENV": "staging"}, "HYBRID_ENV"),
    ({"HYBRID_MONGO_TIMEOUT_MS": "abc"}, "whole number"),
    ({"HYBRID_ALLOWED_ORIGINS": "http://a.com/path"}, "not a valid origin"),
    ({"HYBRID_DEPLOY_TARGET": "heroku"}, "HYBRID_DEPLOY_TARGET"),
])
def test_invalid_values_rejected(override, needle):
    probs, _ = problems(make_env(**override))
    assert any(needle in p for p in probs), probs


def test_production_rules():
    probs, _ = problems(make_env(HYBRID_ENV="production", HYBRID_API_BASE_URL="http://api.example.com",
                                 HYBRID_ALLOWED_ORIGINS="*"))
    assert any("https" in p for p in probs)
    assert any("must not contain *" in p for p in probs)


def test_production_is_default_when_env_unset():
    probs, _ = problems(make_env(HYBRID_ENV=None, HYBRID_API_BASE_URL=None))
    assert any("required in production" in p for p in probs)


def test_platform_autodetect():
    assert Settings.from_env(make_env(RENDER="true")).platform == "render"
    assert Settings.from_env(make_env(PYTHONANYWHERE_DOMAIN="pythonanywhere.com")).platform == "pythonanywhere"
    assert Settings.from_env(make_env(RENDER="true", HYBRID_DEPLOY_TARGET="local")).platform == "local"


def test_redacted_summary_has_no_secrets(settings):
    text = str(settings.redacted()) + repr(settings)
    for value in settings.secret_values():
        assert value not in text


def test_env_file_is_explicit_and_math_class_env_ignored(tmp_path, monkeypatch):
    for k in list(__import__("os").environ):
        if k.startswith("HYBRID_") or k == "INTERNAL_API_SECRET":
            monkeypatch.delenv(k)
    envfile = tmp_path / "hybrid.env"
    envfile.write_text(
        "HYBRID_ENV=testing\nHYBRID_SECRET_KEY=%s\nINTERNAL_API_SECRET=%s\n"
        "HYBRID_MONGODB_URI=mongodb://h/\nHYBRID_DATABASE_NAME=hybrid_x\n" % ("a" * 40, "b" * 40))
    monkeypatch.setenv("HYBRID_ENV_FILE", str(envfile))
    monkeypatch.setenv("SECRET_KEY", "math-class-secret")  # Math Class var must be ignored
    s = Settings.from_env()
    assert s.secret_key == "a" * 40 and s.database_name == "hybrid_x"
