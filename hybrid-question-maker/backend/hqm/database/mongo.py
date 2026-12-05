"""Dedicated MongoDB connection for Hybrid Question Maker.

* The client is created lazily and retried, so the API can start (and report
  "degraded" on /health/ready) while MongoDB is unreachable.
* Only a structurally invalid URI is fatal (ConfigError).
* Errors returned to callers are short codes - never driver messages, which
  can contain hostnames or credentials.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from pymongo import MongoClient
from pymongo.errors import (
    ConfigurationError, InvalidURI, OperationFailure, PyMongoError, ServerSelectionTimeoutError,
)

from ..config import ConfigError

log = logging.getLogger("hqm.database")


@dataclass(frozen=True)
class MongoStatus:
    ok: bool
    code: str = "ok"            # ok | unreachable | auth_failed | not_configured | error
    latency_ms: Optional[float] = None


class MongoService:
    def __init__(self, uri: str, database_name: str, timeout_ms: int = 5000,
                 client_factory: Optional[Callable[..., MongoClient]] = None):
        self._uri, self._database_name, self._timeout_ms = uri, database_name, timeout_ms
        self._factory = client_factory or MongoClient
        self._client = None
        self._lock = threading.Lock()

    @property
    def database_name(self) -> str:
        return self._database_name

    def client(self):
        """Return the client, creating it on first use. Raises ConfigError for an invalid URI,
        PyMongoError for transient problems (e.g. DNS for mongodb+srv)."""
        with self._lock:
            if self._client is None:
                try:
                    self._client = self._factory(
                        self._uri,
                        serverSelectionTimeoutMS=self._timeout_ms,
                        connectTimeoutMS=self._timeout_ms,
                        socketTimeoutMS=max(self._timeout_ms * 4, 10000),
                        appname="hybrid-question-maker",
                        tz_aware=True,
                    )
                except InvalidURI:
                    raise ConfigError(["HYBRID_MONGODB_URI is not a valid MongoDB connection string"]) from None
            return self._client

    @property
    def db(self):
        return self.client()[self._database_name]

    def ping(self) -> MongoStatus:
        started = time.perf_counter()
        try:
            self.client().admin.command("ping")
        except ConfigError:
            raise
        except OperationFailure as exc:
            code = "auth_failed" if exc.code in (13, 18) else "error"
            log.warning("mongodb ping failed", extra={"reason": code, "mongo_code": exc.code})
            return MongoStatus(False, code)
        except (ServerSelectionTimeoutError, ConfigurationError) as exc:
            log.warning("mongodb unreachable", extra={"reason": exc.__class__.__name__})
            return MongoStatus(False, "unreachable")
        except PyMongoError as exc:
            log.warning("mongodb error", extra={"reason": exc.__class__.__name__})
            return MongoStatus(False, "error")
        return MongoStatus(True, "ok", round((time.perf_counter() - started) * 1000, 1))

    def close(self) -> None:
        with self._lock:
            if self._client is not None:
                self._client.close()
                self._client = None
