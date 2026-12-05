import time

import mongomock
import pytest

from hqm.config import ConfigError
from hqm.database import DatabaseInitError, MongoService, initialize_database


def test_init_is_idempotent_and_prefixed(mongo):
    first = initialize_database(mongo.db)
    second = initialize_database(mongo.db)
    assert first["schema_version"] == second["schema_version"] == 1
    assert all(n.startswith("hqm_") for n in mongo.db.list_collection_names())


def test_refuses_database_with_foreign_collections(mongo):
    mongo.db["students"].insert_one({"x": 1})  # looks like another app's data
    with pytest.raises(DatabaseInitError):
        initialize_database(mongo.db)
    assert "hqm_meta" not in mongo.db.list_collection_names()
    initialize_database(mongo.db, allow_nonempty=True)  # explicit override works


def test_unreachable_server_degrades_quickly_not_crashes():
    svc = MongoService("mongodb://127.0.0.1:1/", "hybrid_test", timeout_ms=300)
    started = time.time()
    status = svc.ping()
    assert not status.ok and status.code == "unreachable" and time.time() - started < 5
    svc.close()


def test_invalid_uri_is_config_error():
    with pytest.raises(ConfigError):
        MongoService("mongodb://", "hybrid_test").client()


def test_app_starts_when_mongo_unreachable(settings):
    from dataclasses import replace
    from hqm import create_app
    s = replace(settings, mongodb_uri="mongodb://127.0.0.1:1/", mongo_timeout_ms=300)
    app = create_app(s)
    c = app.test_client()
    assert c.get("/api/v1/health").status_code == 200
    r = c.get("/api/v1/health/ready")
    assert r.status_code == 503
    assert "127.0.0.1" not in r.get_data(as_text=True)
