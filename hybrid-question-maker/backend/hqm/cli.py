"""Diagnostics:  python -m hqm.cli <check-config|print-config|check-db|init-db>   (run inside backend/)

Exit code 0 = ok, 1 = problem. Output never contains secret values.
"""
from __future__ import annotations

import json
import sys

from .config import ConfigError, Settings
from .core.logging import configure_logging
from .database import DatabaseInitError, MongoService, initialize_database


def main(argv=None) -> int:
    args = (argv if argv is not None else sys.argv[1:])
    command = args[0] if args else "check-config"
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    if command == "check-config":
        print("configuration OK")
        return 0
    if command == "print-config":
        print(json.dumps(settings.redacted(), indent=2))
        return 0
    if command in ("check-db", "init-db"):
        configure_logging(settings)
        mongo = MongoService(settings.mongodb_uri, settings.database_name, settings.mongo_timeout_ms)
        try:
            status = mongo.ping()
            if not status.ok:
                print(f"MongoDB check FAILED: {status.code}", file=sys.stderr)
                return 1
            print(f"MongoDB reachable (database '{settings.database_name}', {status.latency_ms} ms)")
            if command == "init-db":
                result = initialize_database(mongo.db, settings.db_allow_nonempty)
                print(f"database initialised: {json.dumps(result)}")
            return 0
        except (ConfigError, DatabaseInitError) as exc:
            print(exc, file=sys.stderr)
            return 1
        finally:
            mongo.close()
    print("usage: python -m hqm.cli [check-config|print-config|check-db|init-db]", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
