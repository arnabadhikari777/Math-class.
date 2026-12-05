"""Per-page analysis: scanned-page detection and text-layer quality (no OCR here, by design)."""
from __future__ import annotations

from typing import List, Tuple

MIN_TEXT_CHARS = 20          # fewer meaningful characters than this => "little or no text"
IMAGE_COVERAGE_SCANNED = 0.05  # a text-less page whose images cover at least this share is treated as scanned (strips, crops)
SUSPECT_RATIO = 0.04          # share of unmappable/odd characters that marks the text layer as unreliable
MIN_VECTOR_DRAWINGS = 20
MIN_SUSPECT_CHARS = 3         # ignore a lone odd symbol

# Characters we expect in Bengali/English/math exam papers. Anything else in bulk usually means unmapped glyphs
# (typical for shaped Bengali text and legacy fonts): Braille patterns, private use area, U+FFFD, Ethiopic ...
_EXPECTED: List[Tuple[int, int]] = [
    (0x0009, 0x000D), (0x0020, 0x007E), (0x00A0, 0x024F), (0x0370, 0x03FF),  # ASCII, Latin, Greek
    (0x0980, 0x09FF), (0x200B, 0x200F), (0x2010, 0x206F), (0x2070, 0x209F),  # Bengali, ZW*, punctuation, super/subscripts
    (0x20A0, 0x20CF), (0x2100, 0x214F), (0x2150, 0x218F), (0x2190, 0x23FF),  # currency, letterlike, arrows, math operators
    (0x25A0, 0x25FF), (0x2600, 0x26FF), (0x27C0, 0x27EF), (0x2980, 0x29FF),
    (0x2A00, 0x2AFF), (0x00B0, 0x00B0), (0x0964, 0x0965),
]


def _expected(ch: str) -> bool:
    cp = ord(ch)
    return any(lo <= cp <= hi for lo, hi in _EXPECTED)


def suspect_ratio(text: str) -> float:
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return 0.0
    return sum(1 for c in chars if not _expected(c)) / len(chars)


def classify_page(text: str, image_area_ratio: float, drawing_count: int) -> dict:
    """Return the OCR-routing facts for one page. `needs_ocr` is the orchestrator's routing signal."""
    stripped = "".join(text.split())
    chars = len(stripped)
    ratio = suspect_ratio(text)
    reason, needs_ocr = "text_layer_ok", False
    if chars < MIN_TEXT_CHARS:
        if image_area_ratio >= IMAGE_COVERAGE_SCANNED:
            reason, needs_ocr = "image_only", True
        elif drawing_count >= MIN_VECTOR_DRAWINGS:
            reason, needs_ocr = "vector_graphics_only", True
        else:
            reason = "blank"
    elif ratio >= SUSPECT_RATIO and ratio * chars >= MIN_SUSPECT_CHARS:
        reason, needs_ocr = "garbled_text_layer", True
    elif image_area_ratio >= 0.8 and chars < 100:
        reason, needs_ocr = "low_text_full_page_image", True
    return {"char_count": chars, "suspect_char_ratio": round(ratio, 4), "image_area_ratio": round(image_area_ratio, 4),
            "scanned_candidate": needs_ocr, "needs_ocr": needs_ocr, "classification": reason,
            "is_empty": chars == 0}
