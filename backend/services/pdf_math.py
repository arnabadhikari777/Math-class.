# -*- coding: utf-8 -*-
"""Draws the LaTeX parts of the result PDF (same delimiters as static/js/math.js).

KaTeX is a browser library, so the PDF draws the formulas with matplotlib's mathtext (no LaTeX install needed)
as vector paths. A formula it cannot draw stays as its plain LaTeX text; it never breaks the PDF."""

import functools
import importlib.util
import re

# matplotlib is only looked up here and imported when the first formula is drawn, so the web app starts fast.
MATH_OK = importlib.util.find_spec("matplotlib") is not None

_SPLIT = re.compile(r"(\$\$.+?\$\$|\\\[.+?\\\]|\\\(.+?\\\)|\$[^$\n]+\$)", re.S)
_ENV = re.compile(r"(?:\\left\s*(\\\{|\\\||[(\[|.])\s*)?\\begin\{(matrix|pmatrix|bmatrix|Bmatrix|vmatrix|Vmatrix|"
                  r"smallmatrix|cases|aligned|align\*?|gathered|array)\}(?:\{[^{}]*\})?(.*?)\\end\{\2\}"
                  r"(?:\s*\\right\s*(\\\}|\\\||[)\]|.]))?", re.S)
_BN_TEXT = re.compile(r"\\text\s*\{([^{}]*[\u0980-\u09ff][^{}]*)\}|([\u0980-\u09ff][\u0980-\u09ff ]*)")
_BRACKETS = {"pmatrix": ("(", ")"), "bmatrix": ("[", "]"), "Bmatrix": ("{", "}"), "vmatrix": ("|", "|"),
             "Vmatrix": ("‖", "‖"), "cases": ("{", "")}
_REPLACE = [(r"\\[dtc]frac", r"\\frac"), (r"\\[dt]binom", r"\\binom"), (r"\\le(?![a-zA-Z])", r"\\leq"),
            (r"\\ge(?![a-zA-Z])", r"\\geq"), (r"\\lt(?![a-zA-Z])", "<"), (r"\\gt(?![a-zA-Z])", ">"),
            (r"\\implies(?![a-zA-Z])", r"\\Rightarrow"), (r"\\iff(?![a-zA-Z])", r"\\Leftrightarrow"),
            (r"\\[lr]vert(?![a-zA-Z])", "|"), (r"\\(?:limits|nolimits|displaystyle|textstyle)(?![a-zA-Z])", ""),
            (r"\\degree(?![a-zA-Z])", r"^\\circ"), (r"\\(?:text|textrm|mbox)\s*\{", r"\\mathrm{"),
            (r"\\textbf\s*\{", r"\\mathbf{"), (r"\\(?:boldsymbol|bm)\s*\{", r"\\mathbf{"),
            (r"\\frac\s*(\d)\s*(\d)", r"\\frac{\1}{\2}"), (r"\\frac\s*(\d)\s*\{", r"\\frac{\1}{")]


class Box:
    """A drawable piece: width, ascent, descent and draw(canvas, x, baseline_y)."""

    def __init__(self, w, asc, desc, draw):
        self.w, self.asc, self.desc, self.draw = w, asc, desc, draw


def has_math(text):
    return MATH_OK and bool(_SPLIT.search(str(text or "")))


def _ce(m):
    """\\ce{H2SO4} -> upright letters with subscripts."""
    body = re.sub(r"(?<=[A-Za-z)\]])(\d+)", r"_{\1}", m.group(1)).replace("->", r"\rightarrow ")
    return r"\mathrm{%s}" % body


def _clean(tex):
    tex = re.sub(r"\\ce\s*\{([^{}]*)\}", _ce, " ".join(tex.split()))
    for pattern, repl in _REPLACE:
        tex = re.sub(pattern, repl, tex)
    # mathtext drops plain spaces, so keep the ones inside \mathrm{...}
    return re.sub(r"\\mathrm\{([^{}]*)\}", lambda m: r"\mathrm{%s}" % m.group(1).replace(" ", r"\ "), tex).strip()


def _space(w):
    return Box(w, 0, 0, lambda c, x, y: None)


@functools.lru_cache(maxsize=2048)
def _outline(tex, size):
    """(PDF drawing operators, width, ascent, descent) of one formula. Cached: the same formula is built once."""
    from matplotlib.font_manager import FontProperties
    from matplotlib.textpath import TextPath
    path = TextPath((0, 0), "$%s$" % tex, prop=FontProperties(size=size, math_fontfamily="cm"))
    verts, codes = path.vertices.tolist(), path.codes.tolist()
    ops, xs, ys = [], [0], [0]
    i, last = 0, (0, 0)
    while i < len(codes):
        code, (x, y) = codes[i], verts[i]
        if code == 79:                                      # CLOSEPOLY
            ops.append("h")
            i += 1
            continue
        if code == 1:                                       # MOVETO
            ops.append("%.2f %.2f m" % (x, y))
        elif code == 2:                                     # LINETO
            ops.append("%.2f %.2f l" % (x, y))
        elif code == 3:                                     # quadratic -> cubic
            qx, qy, (x, y) = x, y, verts[i + 1]
            lx, ly = last
            ops.append("%.2f %.2f %.2f %.2f %.2f %.2f c" % (lx + 2 * (qx - lx) / 3, ly + 2 * (qy - ly) / 3,
                                                           x + 2 * (qx - x) / 3, y + 2 * (qy - y) / 3, x, y))
            xs.append(qx)
            ys.append(qy)
            i += 1
        elif code == 4:                                     # cubic
            (bx, by), (x, y) = verts[i + 1], verts[i + 2]
            ops.append("%.2f %.2f %.2f %.2f %.2f %.2f c" % (verts[i][0], verts[i][1], bx, by, x, y))
            i += 2
        last = (x, y)
        xs.append(x)
        ys.append(y)
        i += 1
    ops.append("f")                                         # non-zero winding fill, like font outlines
    return "\n".join(ops), max(xs) + size * 0.08, max(ys), max(-min(ys), 0)


def _path_box(tex, size):
    ops, w, asc, desc = _outline(tex, size)

    def draw(c, x, y):
        c.saveState()
        c.translate(x, y)
        c.addLiteral(ops)
        c.restoreState()

    return Box(w, asc, desc, draw)


def _row(boxes):
    def draw(c, x, y):
        for b in boxes:
            b.draw(c, x, y)
            x += b.w
    return Box(sum(b.w for b in boxes), max([b.asc for b in boxes] or [0]), max([b.desc for b in boxes] or [0]), draw)


def _bracket(c, ch, x, top, bottom, w):
    h, mid = top - bottom, (top + bottom) / 2.0
    p = c.beginPath()
    if ch in "([":
        x0, x1 = x + w * 0.8, x + w * 0.25
    else:
        x0, x1 = x + w * 0.2, x + w * 0.75
    if ch in "[]":
        p.moveTo(x0, top); p.lineTo(x1, top); p.lineTo(x1, bottom); p.lineTo(x0, bottom)
    elif ch in "()":
        p.moveTo(x0, top); p.curveTo(x1, top - h * 0.25, x1, bottom + h * 0.25, x0, bottom)
    elif ch in "{}":
        a, m, b = (x + w * 0.85, x + w * 0.5, x + w * 0.15) if ch == "{" else (x + w * 0.15, x + w * 0.5, x + w * 0.85)
        r = min(h * 0.2, w)
        p.moveTo(a, top); p.curveTo(m, top, m, top, m, top - r); p.lineTo(m, mid + r)
        p.curveTo(m, mid, m, mid, b, mid); p.curveTo(m, mid, m, mid, m, mid - r)
        p.lineTo(m, bottom + r); p.curveTo(m, bottom, m, bottom, a, bottom)
    else:
        for dx in ((0.35, 0.65) if ch == "‖" else (0.5,)):
            p.moveTo(x + w * dx, top); p.lineTo(x + w * dx, bottom)
    c.drawPath(p, stroke=1, fill=0)


def _grid(env, body, left, right, size, text_box):
    """Matrix / cases / aligned: a grid of cells with drawn brackets."""
    rows = [r for r in re.split(r"\\\\(?:\[[^\]]*\])?", body.replace(r"\hline", "")) if r.strip()]
    cells = [[_math(cell.strip(), size, text_box) for cell in re.split(r"(?<!\\)&", r)] for r in rows]
    if not cells:
        raise ValueError("empty environment")
    cols = max(len(r) for r in cells)
    widths = [max([r[i].w for r in cells if i < len(r)] or [0]) for i in range(cols)]
    aligned = env.startswith("align")
    gaps = [0 if aligned else size * 0.9] * (cols - 1) + [0]
    heights = [(max(max(b.asc for b in r), size * 0.75), max(max(b.desc for b in r), size * 0.25)) for r in cells]
    total = sum(a + d for a, d in heights) + size * 0.35 * (len(rows) - 1)
    axis = size * 0.28
    asc, desc = total / 2.0 + axis, total / 2.0 - axis
    if left is None:
        left, right = _BRACKETS.get(env, ("", ""))
    left, right = [s.replace("\\", "").replace(".", "") for s in (left, right or "")]
    lw, rw = (size * 0.55 if left else 0), (size * 0.55 if right else 0)

    def draw(c, x, y):
        c.saveState()
        c.setStrokeColor(c._fillColorObj)
        c.setLineWidth(size * 0.06)
        if left:
            _bracket(c, left, x, y + asc, y - desc, lw)
        top = y + asc
        for r, (a, d) in zip(cells, heights):
            cx = x + lw
            for i, b in enumerate(r):
                if aligned:
                    off = widths[i] - b.w if i % 2 == 0 else 0
                else:
                    off = 0 if env == "cases" else (widths[i] - b.w) / 2.0
                b.draw(c, cx + off, top - a)
                cx += widths[i] + gaps[i]
            top -= a + d + size * 0.35
        if right:
            _bracket(c, right, x + lw + sum(widths) + sum(gaps), y + asc, y - desc, rw)
        c.restoreState()

    return Box(lw + sum(widths) + sum(gaps) + rw, asc, desc, draw)


def _math(tex, size, text_box):
    """One formula (without delimiters) -> Box. Bengali words and environments are laid out around mathtext."""
    env = _ENV.search(tex)
    if env:
        boxes = [_math(tex[:env.start()], size, text_box),
                 _grid(env.group(2), env.group(3), env.group(1), env.group(4), size, text_box),
                 _math(tex[env.end():], size, text_box)]
        return _row([b for b in boxes if b.w])
    bn = _BN_TEXT.search(tex)
    if bn:
        boxes = [_math(tex[:bn.start()], size, text_box), text_box(bn.group(1) or bn.group(2)),
                 _math(tex[bn.end():], size, text_box)]
        return _row([b for b in boxes if b.w])
    tex = _clean(tex)
    if not tex:
        return _space(0)
    return _path_box(tex, size)


def tokens(text, size, max_w, text_box):
    """Text with formulas -> list of lines; each line is a list of boxes that fits max_w."""
    words, glue = [], False            # words = [[boxes without a space between them], display?]
    for i, part in enumerate(_SPLIT.split(str(text or ""))):
        if i % 2:
            n = 2 if part.startswith(("$$", "\\[", "\\(")) else 1
            display = part.startswith(("$$", "\\["))
            try:
                box = _math(part[n:-n], size * 1.08, text_box)
            except Exception:          # not drawable: keep the LaTeX source readable
                box = _row([w for s in part.split() for w in (text_box(s), _space(text_box(" ").w))][:-1])
            if box.w > max_w:
                box = _scaled(box, max_w / box.w)
            if glue and words and not display:
                words[-1][0].append(box)
            else:
                words.append([[box], display])
            glue = not display
            continue
        for j, word in enumerate(part.split()):
            box = text_box(word)
            if j == 0 and glue and not part[0].isspace():
                words[-1][0].append(box)
            else:
                words.append([[box], False])
        if part:
            glue = not part[-1].isspace() and bool(part.split())
    lines, line, used, space = [], [], 0, text_box(" ").w
    for boxes, display in words:
        word = _row(boxes)
        if line and (display or used + space + word.w > max_w):
            lines.append(line)
            line, used = [], 0
        if line:
            line.append(_space(space))
            used += space
        line.append(word)
        used += word.w
        if display:
            lines.append(line)
            line, used = [], 0
    if line:
        lines.append(line)
    return lines


def _scaled(box, s):
    def draw(c, x, y):
        c.saveState()
        c.translate(x, y)
        c.scale(s, s)
        box.draw(c, 0, 0)
        c.restoreState()
    return Box(box.w * s, box.asc * s, box.desc * s, draw)
