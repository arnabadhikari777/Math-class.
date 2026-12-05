from ...core.errors import ok
from ...core.security import require_internal_secret
from . import bp


@bp.get("/internal/ping")
@require_internal_secret
def internal_ping():
    """Service-to-service check; requires the X-Internal-Secret header."""
    return ok({"pong": True})
