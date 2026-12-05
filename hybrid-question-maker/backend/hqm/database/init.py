"""Database initialisation (idempotent).

Phase 1 created only ``hqm_meta``; Phase 2 adds ``hqm_jobs`` (used by the Go orchestrator). Later phases add
their collections to ``COLLECTIONS`` (all names must start with ``hqm_``).

Safety guard: if the target database already holds collections that are not
ours (no ``hqm_`` prefix) and it was never initialised by us, initialisation is
REFUSED - this protects against pointing the project at a database that
belongs to Math Class or another app.
"""
from __future__ import annotations

import datetime as dt
import logging
from typing import Dict, List, Tuple

log = logging.getLogger("hqm.database")

SCHEMA_VERSION = 1
PREFIX = "hqm_"
META = "hqm_meta"

# collection name -> list of (keys, options) index specs. Add future collections here.
COLLECTIONS: Dict[str, List[Tuple[list, dict]]] = {
    META: [],
    # Phase 2: job records written by the Go orchestrator (same name/indexes as engines/go/.../jobs/mongo.go)
    "hqm_jobs": [([("owner", 1), ("created_at", -1)], {}), ([("status", 1), ("updated_at", 1)], {})],
}


class DatabaseInitError(Exception):
    """Raised with a safe, user-readable message."""


def initialize_database(db, allow_nonempty: bool = False) -> dict:
    existing = set(db.list_collection_names())
    foreign = sorted(name for name in existing if not name.startswith(PREFIX) and not name.startswith("system."))
    if foreign and META not in existing and not allow_nonempty:
        raise DatabaseInitError(
            f"Database '{db.name}' already contains {len(foreign)} collection(s) that do not belong to "
            "Hybrid Question Maker. Use a dedicated database (HYBRID_DATABASE_NAME), or set "
            "HYBRID_DB_ALLOW_NONEMPTY=1 if you are sure."
        )
    created = []
    for name, indexes in COLLECTIONS.items():
        if name not in existing:
            db.create_collection(name)
            created.append(name)
        for keys, options in indexes:
            db[name].create_index(keys, **options)
    now = dt.datetime.now(dt.timezone.utc)
    db[META].update_one(
        {"_id": "schema"},
        {"$setOnInsert": {"schema_version": SCHEMA_VERSION, "created_at": now}, "$set": {"last_checked_at": now}},
        upsert=True,
    )
    version = db[META].find_one({"_id": "schema"}).get("schema_version")
    log.info("database initialised", extra={"created_collections": created, "schema_version": version})
    return {"created": created, "schema_version": version}
