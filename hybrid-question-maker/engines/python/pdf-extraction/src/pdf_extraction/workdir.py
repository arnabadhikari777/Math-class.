"""Safe access to the shared work directory (all file refs are relative to HYBRID_WORK_DIR)."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Optional

from .protocol import EngineError


def work_dir() -> Path:
    raw = os.environ.get("HYBRID_WORK_DIR", "")
    if not raw:
        raise EngineError("invalid_request", "HYBRID_WORK_DIR is not set for this engine process")
    return Path(raw).resolve()


def resolve(rel: str, must_exist: bool = True) -> Path:
    """Resolve a work-dir-relative path; refuse absolute paths, traversal and symlink escapes."""
    if not isinstance(rel, str) or not rel or "\x00" in rel or os.path.isabs(rel) or rel.startswith(("/", "\\")):
        raise EngineError("path_outside_workdir", "File path must be relative to the work directory")
    root = work_dir()
    target = (root / rel).resolve()
    if root != target and root not in target.parents:
        raise EngineError("path_outside_workdir", "File path escapes the work directory")
    if must_exist and not target.is_file():
        raise EngineError("file_not_found", "Input file does not exist", details={"path": rel})
    return target


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def file_ref(ref_id: str, path: Path, media_type: str) -> dict:
    root = work_dir()
    return {"id": ref_id[:64], "kind": "file", "path": path.relative_to(root).as_posix(),
            "media_type": media_type, "sha256": sha256_of(path), "size_bytes": path.stat().st_size}


def output_dir(params: dict, job_id: str, engine: str) -> Path:
    rel = params.get("output_dir") or f"jobs/{job_id}/{engine}"
    if not isinstance(rel, str) or os.path.isabs(rel) or ".." in Path(rel).parts:
        raise EngineError("path_outside_workdir", "output_dir must be a relative path inside the work directory")
    out = (work_dir() / rel).resolve()
    if work_dir() not in out.parents and out != work_dir():
        raise EngineError("path_outside_workdir", "output_dir escapes the work directory")
    out.mkdir(parents=True, exist_ok=True)
    return out


def first_file_ref(req: dict) -> Optional[dict]:
    refs = (req.get("input") or {}).get("refs") or []
    for r in refs:
        if r.get("kind") == "file":
            return r
    return None
