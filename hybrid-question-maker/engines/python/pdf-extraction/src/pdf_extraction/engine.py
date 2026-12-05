"""PDF extraction engine: extract_text, extract_pages, extract_images (PyMuPDF; pypdf only as a text fallback).

No OCR happens here: pages that look scanned (or whose text layer is unreliable) are flagged `needs_ocr`
and can be rendered with extract_pages so the orchestrator can route them to the image/OCR engines.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import List, Optional

from . import analysis, workdir
from .protocol import EngineError, EngineInfo, EngineResult

NAME = "pdf-extraction"
VERSION = "0.2.0"

MAX_PDF_BYTES = int(os.environ.get("PDF_MAX_BYTES", 100 * 1024 * 1024))
MAX_PAGES = int(os.environ.get("PDF_MAX_PAGES", 1000))
INLINE_TEXT_LIMIT = 512 * 1024      # inline per-page text is dropped beyond this (the file ref always has it)
MAX_RENDER_PIXELS = 40_000_000
MAX_IMAGES = 500

try:  # PyMuPDF is a hard dependency; imported lazily so describe/ping never need it
    import pymupdf as _fitz
except Exception:  # pragma: no cover
    _fitz = None


def _fitz_mod():
    if _fitz is None:
        raise EngineError("dependency_missing", "PyMuPDF is not installed for this engine")
    return _fitz


def _params(req: dict) -> dict:
    p = (req.get("input") or {}).get("params") or {}
    if not isinstance(p, dict):
        raise EngineError("invalid_params", "params must be an object")
    return p


def _open(req: dict):
    ref = workdir.first_file_ref(req)
    if ref is None:
        raise EngineError("invalid_request", "A file reference to a PDF is required in input.refs")
    path = workdir.resolve(ref["path"])
    size = path.stat().st_size
    if size == 0:
        raise EngineError("invalid_pdf", "The file is empty")
    if size > MAX_PDF_BYTES:
        raise EngineError("file_too_large", f"PDF exceeds the {MAX_PDF_BYTES} byte limit", details={"size_bytes": size})
    fitz = _fitz_mod()
    try:
        with open(path, "rb") as fh:
            head = fh.read(1024)
        if b"%PDF-" not in head:
            raise EngineError("invalid_pdf", "File does not look like a PDF")
        doc = fitz.open(str(path))
    except EngineError:
        raise
    except Exception:
        raise EngineError("invalid_pdf", "The PDF could not be opened (corrupt or unsupported)")
    if doc.needs_pass or doc.is_encrypted:
        doc.close()
        raise EngineError("pdf_encrypted", "Encrypted or password-protected PDFs are not supported")
    if doc.page_count > MAX_PAGES:
        n = doc.page_count
        doc.close()
        raise EngineError("too_many_pages", f"PDF has more than {MAX_PAGES} pages", details={"page_count": n})
    return doc, path


def _select_pages(params: dict, page_count: int) -> List[int]:
    """0-based indexes. `pages` is a list of 1-based numbers or the string "all"."""
    sel = params.get("pages", "all")
    if sel in (None, "all"):
        return list(range(page_count))
    if not isinstance(sel, list) or not all(isinstance(n, int) and not isinstance(n, bool) for n in sel):
        raise EngineError("invalid_params", "pages must be \"all\" or a list of 1-based page numbers")
    bad = [n for n in sel if n < 1 or n > page_count]
    if bad:
        raise EngineError("invalid_params", "Page number out of range", details={"pages": bad, "page_count": page_count})
    return sorted({n - 1 for n in sel})


def _document_info(doc, path: Path) -> dict:
    meta = {k: v for k, v in (doc.metadata or {}).items() if v}
    try:
        toc = [{"level": lvl, "title": title, "page": pg} for lvl, title, pg in doc.get_toc()][:500]
    except Exception:
        toc = []
    return {"page_count": doc.page_count, "metadata": meta, "toc": toc, "is_encrypted": False,
            "file_size": path.stat().st_size, "pdf_version": getattr(doc, "pdf_version", None) if hasattr(doc, "pdf_version") else None}


def _image_ratio(page, blocks: list) -> float:
    area = page.rect.width * page.rect.height
    if area <= 0:
        return 0.0
    covered = 0.0
    for b in blocks:
        if b.get("type") == 1:
            r = _fitz_mod().Rect(b["bbox"]) & page.rect
            if not r.is_empty:
                covered += r.width * r.height
    return min(1.0, covered / area)


def _page_struct(page, number: int):
    d = page.get_text("dict")
    text_blocks, images = [], []
    for b in d.get("blocks", []):
        if b.get("type") == 1:
            images.append({"bbox": [round(v, 2) for v in b["bbox"]], "width": b.get("width"), "height": b.get("height")})
            continue
        lines = []
        for ln in b.get("lines", []):
            spans = [{"text": s["text"], "bbox": [round(v, 2) for v in s["bbox"]], "font": s.get("font"),
                      "size": round(s.get("size", 0), 2), "flags": s.get("flags", 0)} for s in ln.get("spans", []) if s.get("text")]
            if spans:
                lines.append({"bbox": [round(v, 2) for v in ln["bbox"]], "text": "".join(s["text"] for s in spans), "spans": spans})
        if lines:
            text_blocks.append({"bbox": [round(v, 2) for v in b["bbox"]], "lines": lines})
    plain = "\n".join(l["text"] for b in text_blocks for l in b["lines"])
    ratio = _image_ratio(page, d.get("blocks", []))
    drawings = len(page.get_drawings()) if not plain.strip() else 0  # only needed when there is no text
    facts = analysis.classify_page(plain, ratio, drawings)
    facts.update({"page_number": number, "width": round(page.rect.width, 2), "height": round(page.rect.height, 2),
                  "rotation": page.rotation, "image_count": len(images), "word_count": len(plain.split())})
    return plain, text_blocks, images, facts


def _fallback_pypdf(path: Path, params: dict) -> EngineResult:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(path))
        pages = []
        for i, page in enumerate(reader.pages, start=1):
            text = page.extract_text() or ""
            f = analysis.classify_page(text, 0.0, 0)
            f.update({"page_number": i, "text": text, "word_count": len(text.split())})
            pages.append(f)
    except Exception:
        raise EngineError("invalid_pdf", "The PDF could not be opened (corrupt or unsupported)")
    return EngineResult({"document": {"page_count": len(pages)}, "pages": pages, "scanned_pages": [p["page_number"] for p in pages if p["needs_ocr"]],
                         "extractor": "pypdf", "positions_available": False},
                        warnings=["PyMuPDF failed; pypdf text-only fallback used (no positions)"])


def extract_text(req: dict):
    params = _params(req)
    job_id = req["job_id"]
    try:
        doc, path = _open(req)
    except EngineError as exc:
        if exc.code == "invalid_pdf" and params.get("allow_fallback", True):
            ref = workdir.first_file_ref(req)
            p = workdir.resolve(ref["path"]) if ref else None
            if p is not None and p.stat().st_size > 0:
                return _fallback_pypdf(p, params)
        raise
    out_dir = workdir.output_dir(params, job_id, NAME)
    text_file = out_dir / "text.json"
    pages_out, inline_bytes, scanned, total_chars = [], 0, [], 0
    try:
        indexes = _select_pages(params, doc.page_count)
        info = _document_info(doc, path)
        with open(text_file, "w", encoding="utf-8") as fh:  # streamed: one page in memory at a time
            fh.write('{"document":' + json.dumps(info, ensure_ascii=False) + ',"pages":[')
            for n, idx in enumerate(indexes):
                page = doc.load_page(idx)
                plain, blocks, images, facts = _page_struct(page, idx + 1)
                fh.write(("," if n else "") + json.dumps({"page_number": idx + 1, "text": plain, "blocks": blocks, "images": images, **facts}, ensure_ascii=False))
                inline_bytes += len(plain.encode("utf-8"))
                total_chars += facts["char_count"]
                if facts["needs_ocr"]:
                    scanned.append(idx + 1)
                pages_out.append({**facts, "_text": plain})
                page = None
            fh.write("]}")
    finally:
        doc.close()
    inline = inline_bytes <= INLINE_TEXT_LIMIT
    for p in pages_out:
        t = p.pop("_text")
        if inline:
            p["text"] = t
    ref = workdir.file_ref("text-json", text_file, "application/json")
    data = {"document": info, "pages": pages_out, "scanned_pages": scanned, "pages_with_text": [p["page_number"] for p in pages_out if not p["is_empty"]],
            "total_chars": total_chars, "text_inline": inline, "text_ref": "text-json", "extractor": "pymupdf", "positions_available": True}
    warnings = [] if inline else ["Page text omitted from inline data (too large); read text_ref"]
    if scanned:
        warnings.append(f"{len(scanned)} page(s) need OCR (scanned or unreliable text layer)")
    return EngineResult(data, [ref], warnings)


def extract_pages(req: dict):
    """Render pages to PNG files (for scanned pages -> image processing -> OCR). No OCR here."""
    params = _params(req)
    dpi = params.get("dpi", 200)
    if not isinstance(dpi, int) or isinstance(dpi, bool) or not 72 <= dpi <= 400:
        raise EngineError("invalid_params", "dpi must be an integer between 72 and 400")
    only_ocr = bool(params.get("only_needs_ocr", False))
    fitz = _fitz_mod()
    doc, _path = _open(req)
    out_dir = workdir.output_dir(params, req["job_id"], NAME) / "pages"
    out_dir.mkdir(parents=True, exist_ok=True)
    pages_out, refs = [], []
    try:
        for idx in _select_pages(params, doc.page_count):
            page = doc.load_page(idx)
            plain, _blocks, _images, facts = _page_struct(page, idx + 1)
            if only_ocr and not facts["needs_ocr"]:
                continue
            scale = dpi / 72.0
            if page.rect.width * scale * page.rect.height * scale > MAX_RENDER_PIXELS:
                raise EngineError("page_too_large", "Rendering this page at this dpi would exceed the pixel limit", details={"page": idx + 1})
            pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False, colorspace=fitz.csGRAY if params.get("grayscale") else fitz.csRGB)
            f = out_dir / f"page-{idx + 1:04d}.png"
            pix.save(str(f))
            ref_id = f"page-{idx + 1:04d}"
            refs.append(workdir.file_ref(ref_id, f, "image/png"))
            pages_out.append({"page_number": idx + 1, "ref_id": ref_id, "width_px": pix.width, "height_px": pix.height, "dpi": dpi,
                              "needs_ocr": facts["needs_ocr"], "classification": facts["classification"], "char_count": facts["char_count"]})
            pix = None
    finally:
        doc.close()
    return EngineResult({"pages": pages_out, "page_count_rendered": len(pages_out), "dpi": dpi}, refs)


def extract_images(req: dict):
    params = _params(req)
    min_size = params.get("min_size", 32)
    max_images = min(int(params.get("max_images", MAX_IMAGES)), MAX_IMAGES)
    if not isinstance(min_size, int) or min_size < 1:
        raise EngineError("invalid_params", "min_size must be a positive integer")
    doc, _path = _open(req)
    out_dir = workdir.output_dir(params, req["job_id"], NAME) / "images"
    out_dir.mkdir(parents=True, exist_ok=True)
    images_out, refs, seen, skipped = [], [], {}, 0
    try:
        for idx in _select_pages(params, doc.page_count):
            page = doc.load_page(idx)
            for item in page.get_images(full=True):
                xref = item[0]
                rects = [[round(v, 2) for v in r] for r in page.get_image_rects(xref)]
                if xref in seen:  # same embedded image reused: record the extra placement, store the bytes once
                    images_out[seen[xref]].setdefault("also_on_pages", []).append(idx + 1)
                    continue
                try:
                    info = doc.extract_image(xref)
                except Exception:
                    skipped += 1
                    continue
                if not info or info.get("width", 0) < min_size or info.get("height", 0) < min_size:
                    skipped += 1
                    continue
                if len(images_out) >= max_images:
                    skipped += 1
                    continue
                ext = info.get("ext", "png")
                f = out_dir / f"p{idx + 1:04d}-x{xref}.{ext}"
                f.write_bytes(info["image"])
                ref_id = f"img-p{idx + 1:04d}-x{xref}"
                refs.append(workdir.file_ref(ref_id, f, f"image/{'jpeg' if ext in ('jpg', 'jpeg') else ext}"))
                seen[xref] = len(images_out)
                images_out.append({"page_number": idx + 1, "ref_id": ref_id, "xref": xref, "width": info["width"], "height": info["height"],
                                   "format": ext, "bboxes": rects, "bytes": len(info["image"])})
    finally:
        doc.close()
    warnings = [f"{skipped} image(s) skipped (too small, unreadable or over the limit)"] if skipped else []
    return EngineResult({"images": images_out, "image_count": len(images_out), "skipped": skipped}, refs, warnings)


def _describe(_req: dict):
    return INFO.describe()


def _ping(_req: dict):
    return {"pong": True}


INFO = EngineInfo(NAME, VERSION, {"describe": _describe, "ping": _ping, "extract_text": extract_text,
                                   "extract_pages": extract_pages, "extract_images": extract_images}, [])
