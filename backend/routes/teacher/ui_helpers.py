# -*- coding: utf-8 -*-
"""Read-only helpers for the Teacher templates (registered as Jinja globals in bootstrap.py).

They only READ the database. They exist so a page such as My Questions can offer "Add to a draft test"
without any change to the question / test routes or their business rules.
"""
from backend.db import get_db


def draft_tests(limit=100):
    """Draft (editable), not deleted tests, newest first: [{id, title, class_name}].
    The import route itself still refuses published tests - this list is only a convenience for the page."""
    try:
        with get_db() as conn:
            rows = conn.execute(
                """SELECT id, title, class_name FROM tests
                   WHERE COALESCE(status,'draft')='draft' AND COALESCE(is_archived,0)=0
                   ORDER BY id DESC LIMIT ?""", (int(limit),)).fetchall()
        return [{"id": r["id"], "title": r["title"], "class_name": r["class_name"]} for r in rows]
    except Exception:
        return []


def image_limits():
    """Upload limits for the shared image picker, read from the same constants the upload routes enforce.
    Lets pages outside the studio blueprint (My Questions) reuse the picker without passing extra context."""
    from backend.routes.teacher.question_studio import MAX_FILES_PER_UPLOAD
    from backend.services import image_store as store
    try:
        mb = store.max_bytes() // (1024 * 1024)
    except Exception:
        mb = 5
    return {"files": MAX_FILES_PER_UPLOAD, "mb": mb}
