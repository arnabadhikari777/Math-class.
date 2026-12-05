"""Hybrid Question Maker - backend package (API only).

Independent from the Math Class ``backend`` package: nothing here imports it,
and it reads only ``HYBRID_*`` / ``INTERNAL_API_SECRET`` environment variables.
"""
__version__ = "0.1.0"  # defined before the import below (used by the health endpoint)

from .app import create_app  # noqa: E402

__all__ = ["create_app", "__version__"]
