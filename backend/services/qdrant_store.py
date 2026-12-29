# -*- coding: utf-8 -*-
"""The only module that talks to Qdrant (server side; the browser never sees it).

One shared collection; EVERY read and delete carries a mandatory owner_id filter. Payload holds ids only -
message text stays in SQLite. Imported lazily, so the site starts even if qdrant-client is not installed.
"""
import logging
import os
import re
import threading
import time
import uuid

from backend.ai import provider

log = logging.getLogger(__name__)
_lock = threading.Lock()
_client = None
_ready = set()
_down_until = 0.0
BACKOFF_SECONDS = 60


def _flag(name, default):
    return os.environ.get(name, default).strip().lower() in ("1", "true", "yes", "on")


def enabled():
    return _flag("QDRANT_ENABLED", "0") and bool(os.environ.get("QDRANT_URL", "").strip())


def sync_enabled():
    return enabled() and _flag("QDRANT_SYNC_ENABLED", "1")


def _number(name, default, low, high):
    try:
        return max(low, min(high, int(os.environ.get(name, default))))
    except ValueError:
        return default


def batch_size():
    return _number("QDRANT_BATCH_SIZE", 32, 1, 100)


def collection():
    prefix = os.environ.get("QDRANT_COLLECTION_PREFIX", "").strip() or "mathclass"
    _name, model, dim = provider.embedding_config()
    return re.sub(r"[^A-Za-z0-9_-]", "_", "%s_memory_%s_%d" % (prefix, model, dim))


def _make_client():
    from qdrant_client import QdrantClient
    return QdrantClient(url=os.environ["QDRANT_URL"].strip(), api_key=os.environ.get("QDRANT_API_KEY", "").strip() or None,
                        timeout=_number("QDRANT_TIMEOUT_SECONDS", 8, 2, 60), check_compatibility=False)


def set_client(client):
    """Used by the tests (an in-memory Qdrant) and to reset the connection."""
    global _client, _down_until
    _client, _down_until = client, 0.0
    _ready.clear()


def _get():
    """(client, collection name) with the collection created. Raises on any problem."""
    global _client
    from qdrant_client import models
    with _lock:
        if _client is None:
            _client = _make_client()
        name = collection()
        if name not in _ready:
            if not _client.collection_exists(name):
                _client.create_collection(name, vectors_config=models.VectorParams(
                    size=provider.embedding_config()[2], distance=models.Distance.COSINE))
            for field, kind in (("owner_id", models.PayloadSchemaType.INTEGER), ("kind", models.PayloadSchemaType.KEYWORD)):
                _client.create_payload_index(name, field_name=field, field_schema=kind)   # idempotent; filters need it
            _ready.add(name)
        return _client, name


def _filter(owner_id, kinds=None):
    from qdrant_client import models
    must = [models.FieldCondition(key="owner_id", match=models.MatchValue(value=int(owner_id)))]
    if kinds:
        must.append(models.FieldCondition(key="kind", match=models.MatchAny(any=list(kinds))))
    return models.Filter(must=must)


def point_id(owner_id, kind, ref_id):
    return str(uuid.uuid5(uuid.NAMESPACE_URL, "mc:%d:%s:%d" % (owner_id, kind, ref_id)))


def upsert(owner_id, rows):
    """rows: [(kind, ref_id, vector)]"""
    from qdrant_client import models
    client, name = _get()
    client.upsert(name, points=[models.PointStruct(
        id=point_id(owner_id, k, r), vector=v, payload={"owner_id": int(owner_id), "kind": k, "ref_id": int(r)})
        for k, r, v in rows], wait=True)


def delete(owner_id, refs):
    from qdrant_client import models
    client, name = _get()
    client.delete(name, points_selector=models.PointIdsList(points=[point_id(owner_id, k, r) for k, r in refs]), wait=True)


def delete_owner(owner_id):
    from qdrant_client import models
    client, name = _get()
    client.delete(name, points_selector=models.FilterSelector(filter=_filter(owner_id)), wait=True)


def search(owner_id, vector, kinds, limit, min_score):
    """[(kind, ref_id, score)]. Never raises: after a failure the store is left alone for a minute."""
    global _down_until
    if not enabled() or time.monotonic() < _down_until:
        return []
    try:
        client, name = _get()
        res = client.query_points(name, query=vector, query_filter=_filter(owner_id, kinds), limit=limit,
                                  score_threshold=min_score, with_payload=True).points
        return [(p.payload["kind"], int(p.payload["ref_id"]), float(p.score)) for p in res
                if p.payload.get("owner_id") == int(owner_id)]
    except Exception as exc:
        _down_until = time.monotonic() + BACKOFF_SECONDS
        log.warning("Qdrant search failed (%s); continuing without long-term memory", type(exc).__name__)
        return []


def health():
    if not enabled():
        return {"ok": False, "detail": "QDRANT_ENABLED is off or QDRANT_URL is empty"}
    try:
        client, name = _get()
        return {"ok": True, "collection": name, "points": client.count(name).count}
    except Exception as exc:
        return {"ok": False, "detail": "%s: %s" % (type(exc).__name__, str(exc)[:200])}
