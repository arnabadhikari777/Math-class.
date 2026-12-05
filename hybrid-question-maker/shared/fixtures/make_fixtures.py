"""Deterministic generator for the sample documents used by the Phase 2 tests.

Needs: Pillow (with raqm for Bengali shaping), PyMuPDF, and a Bengali-capable font
(FreeSerif by default; override with HQM_FIXTURE_FONT). Run:  python make_fixtures.py
Outputs (committed, small): text_en.pdf, text_bn_plain.pdf (exact Bengali text layer), text_bn.pdf (shaped; garbled text layer), scanned_mixed.pdf, bn_en_line.png,
en_math.png, diagram_page.png, skewed_en.png, rotated_90_bn_en.png, and fixtures.json (expected strings).
"""
import json
import os
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
FONT = os.environ.get("HQM_FIXTURE_FONT", "/usr/share/fonts/truetype/freefont/FreeSerif.ttf")

EN_LINES = ["Mathematics Class Test Paper", "Question 1: Solve the equation 2x + 3 = 11.",
            "Question 2: Find the area of a circle with radius 7 cm."]
BN_LINES = ["গণিত ক্লাস পরীক্ষা", "প্রশ্ন ১: সমীকরণটি সমাধান করো।", "দুইটি সংখ্যার যোগফল ২০।"]
MATH_LINES = ["x^2 + 5x + 6 = 0", "Find x"]


def text_image(lines, size=48, width=1200, pad=30, gap=30):
    font = ImageFont.truetype(FONT, size)
    h = pad * 2 + len(lines) * (size + gap)
    im = Image.new("L", (width, h), 255)
    d = ImageDraw.Draw(im)
    for i, line in enumerate(lines):
        d.text((pad, pad + i * (size + gap)), line, font=font, fill=0)
    return im


def pdf_plain(path, lines_per_page, fontfile=None):
    """Unshaped text via insert_text: Unicode in the text layer is exact (Latin built-in font or an embedded subset)."""
    doc = pymupdf.open()
    for lines in lines_per_page:
        page = doc.new_page(width=595, height=842)
        kw = {"fontname": "F0", "fontfile": fontfile} if fontfile else {"fontname": "helv"}
        for i, line in enumerate(lines):
            page.insert_text((50, 80 + i * 30), line, fontsize=14, **kw)
    doc.set_metadata({"title": "HQM fixture", "author": "hqm"})
    if fontfile:
        doc.subset_fonts()
    doc.save(path, garbage=4, deflate=True)


def pdf_text(path, lines_per_page):
    """Shaped Bengali via HTML box: renders correctly but the text layer holds unmapped glyphs (realistic broken PDF)."""
    doc = pymupdf.open()
    for lines in lines_per_page:
        page = doc.new_page(width=595, height=842)
        css = "* { font-family: ff; font-size: 14pt; }"
        arch = pymupdf.Archive(str(Path(FONT).parent))
        html = "".join(f"<p>{l}</p>" for l in lines)
        page.insert_htmlbox(pymupdf.Rect(50, 50, 545, 400), html,
                            css="@font-face {font-family: ff; src: url(%s);} %s" % (Path(FONT).name, css), archive=arch)
    doc.set_metadata({"title": "HQM fixture", "author": "hqm"})
    doc.subset_fonts()
    doc.save(path, garbage=4, deflate=True)


def main():
    pdf_plain(HERE / "text_en.pdf", [EN_LINES, ["Page two: ordinary text.", "Another line with digits 12345."]])
    pdf_plain(HERE / "text_bn_plain.pdf", [BN_LINES], fontfile=FONT)
    pdf_text(HERE / "text_bn.pdf", [BN_LINES])
    text_image(BN_LINES + EN_LINES[:1]).save(HERE / "bn_en_line.png")
    text_image(MATH_LINES, size=64).save(HERE / "en_math.png")
    # scanned_mixed.pdf: page 1 real text, page 2 image-only (a "scan"), page 3 blank
    doc = pymupdf.open()
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((50, 80), "Digital page with real text layer.", fontsize=14)
    p2 = doc.new_page(width=595, height=842)
    scan = text_image(EN_LINES, size=40, width=1190)
    scan_path = HERE / "_scan_tmp.png"
    scan.convert("L").save(scan_path)
    p2.insert_image(pymupdf.Rect(0, 0, 595, 595 * scan.height / scan.width), filename=str(scan_path))  # keep the aspect ratio
    scan_path.unlink()
    doc.new_page(width=595, height=842)
    doc.save(HERE / "scanned_mixed.pdf", garbage=4, deflate=True)
    # diagram page: text + a triangle, a circle and a rectangle
    im = Image.new("L", (1200, 900), 255)
    d = ImageDraw.Draw(im)
    f = ImageFont.truetype(FONT, 44)
    d.text((40, 30), "Question 3: Find the angle.", font=f, fill=0)
    d.polygon([(150, 600), (450, 600), (300, 300)], outline=0, width=5)
    d.ellipse((600, 300, 900, 600), outline=0, width=5)
    d.rectangle((950, 350, 1150, 600), outline=0, width=5)
    d.text((40, 780), "Figure: triangle, circle and rectangle", font=f, fill=0)
    im.save(HERE / "diagram_page.png")
    # skewed text image (rotated 4 degrees) for deskew tests
    src = text_image(EN_LINES, size=48)
    bg = Image.new("L", (src.width + 200, src.height + 200), 255)
    bg.paste(src, (100, 100))
    bg.rotate(4, resample=Image.BICUBIC, fillcolor=255).save(HERE / "skewed_en.png")
    # page rotated by 90 degrees (clockwise) for orientation tests
    Image.open(HERE / "bn_en_line.png").rotate(-90, expand=True, fillcolor=255).save(HERE / "rotated_90_bn_en.png")
    (HERE / "fixtures.json").write_text(json.dumps(
        {"en_lines": EN_LINES, "bn_lines": BN_LINES, "math_lines": MATH_LINES}, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
