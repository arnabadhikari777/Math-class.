"""Configuration-driven service initialisation.

``build_services(settings)`` is the single place where backing services are
created from configuration. Routes reach them via ``current_app.extensions["hqm"]``.
Later phases register more services here (AI providers, document engines, ...).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

from ..config import ConfigError, Settings
from ..database import DatabaseInitError, MongoService, initialize_database
from pymongo.errors import PyMongoError

log = logging.getLogger("hqm.services")


@dataclass
class Services:
    settings: Settings
    mongo: MongoService
    # "ok" | "skipped" | "failed:<reason>" - shown by /health/ready, never raw errors
    database_init: str = field(default="skipped")


def build_services(settings: Settings, mongo: Optional[MongoService] = None) -> Services:
    mongo = mongo or MongoService(settings.mongodb_uri, settings.database_name, settings.mongo_timeout_ms)
    services = Services(settings=settings, mongo=mongo)
    try:
        mongo.client()  # structural URI validation; InvalidURI -> ConfigError (fatal)
    except ConfigError:
        raise
    except PyMongoError as exc:  # transient (e.g. DNS) -> degrade, retry lazily
        log.warning("mongodb client not created at startup", extra={"reason": exc.__class__.__name__})
    if settings.db_auto_init:
        services.database_init = run_database_init(services)
    return services


def run_database_init(services: Services) -> str:
    """Initialise the dedicated database; never raises for runtime problems."""
    status = services.mongo.ping()
    if not status.ok:
        services.database_init = "failed:" + status.code
        log.warning("database init skipped: mongodb not available", extra={"reason": status.code})
        return services.database_init
    try:
        initialize_database(services.mongo.db, services.settings.db_allow_nonempty)
        return "ok"
    except DatabaseInitError as exc:
        log.error("database init refused: %s", exc)
        return "failed:not_dedicated"
    except PyMongoError as exc:
        log.error("database init failed", extra={"reason": exc.__class__.__name__})
        return "failed:error"
