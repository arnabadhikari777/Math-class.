import datetime as dt

from flask import current_app

from ... import __version__
from ...core.errors import fail, ok
from . import bp

SERVICE = "hybrid-question-maker"


@bp.get("/health")
def liveness():
    """Process is up. Does NOT touch MongoDB (so a database blip never restarts the service)."""
    return ok({
        "status": "ok",
        "service": SERVICE,
        "api_version": "v1",
        "version": __version__,
        "time": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
    })


@bp.get("/health/ready")
def readiness():
    """Can the service do real work? Checks the dedicated MongoDB database."""
    services = current_app.extensions["hqm"]
    status = services.mongo.ping()
    checks = {
        "database": {"status": "ok" if status.ok else "down", "code": status.code,
                     "latency_ms": status.latency_ms},
        "database_init": {"status": services.database_init},
    }
    if status.ok and not services.database_init.startswith("failed"):
        return ok({"status": "ready", "checks": checks})
    return fail(503, "dependency_unavailable", "A required dependency is not available",
                {"status": "degraded", "checks": checks})
