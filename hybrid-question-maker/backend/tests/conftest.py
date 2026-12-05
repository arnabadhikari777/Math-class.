import pytest
import mongomock

from hqm import create_app
from hqm.config import Settings
from hqm.database import MongoService

SECRET = "s" * 40
INTERNAL = "i" * 40
URI = "mongodb://user:pa55word-secret@db.example.invalid:27017/"


def make_env(**overrides):
    env = {
        "HYBRID_ENV": "testing",
        "HYBRID_SECRET_KEY": SECRET,
        "INTERNAL_API_SECRET": INTERNAL,
        "HYBRID_MONGODB_URI": URI,
        "HYBRID_DATABASE_NAME": "hybrid_test",
        "HYBRID_API_BASE_URL": "http://localhost:5001",
        "HYBRID_ALLOWED_ORIGINS": "http://localhost:3000",
    }
    env.update(overrides)
    return {k: v for k, v in env.items() if v is not None}


@pytest.fixture
def env():
    return make_env()


@pytest.fixture
def settings(env):
    return Settings.from_env(env)


@pytest.fixture
def mongo(settings):
    """MongoService backed by an in-memory double (no network)."""
    return MongoService(settings.mongodb_uri, settings.database_name,
                        client_factory=lambda uri, **kw: mongomock.MongoClient())


@pytest.fixture
def app(settings, mongo):
    from hqm.services import build_services
    return create_app(settings, build_services(settings, mongo))


@pytest.fixture
def client(app):
    return app.test_client()
