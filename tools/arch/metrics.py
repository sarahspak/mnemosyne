"""Text sizes for the diagram: shared by build.py (to wrap edge and step labels) and validate.py (to check fit).

Sizes are estimated from Helvetica's advance widths, so no font or renderer is needed. validate.py also reads the
size draw.io really drew each label at from the exported SVG.
"""
from __future__ import annotations

import html
import re

# ---- text measurement: Helvetica advance widths (Adobe AFM, 1/1000 em) for printable ASCII ----
_ASCII = "".join(chr(c) for c in range(32, 127))
_REG = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278] + [556] * 10 + [
    278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556,
    278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334,
    260, 334, 584]
_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278] + [556] * 10 + [
    333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
    667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556,
    333, 611, 611, 278, 278, 556, 278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389,
    280, 389, 584]
WIDTH = {False: dict(zip(_ASCII, _REG)), True: dict(zip(_ASCII, _BOLD))}
OTHER = {"·": 278, "—": 1000, "–": 556, "…": 1000, "✓": 833, "✗": 833, "⏎": 1000, "\xa0": 278}
SAFETY, LINE_HEIGHT, DRAWIO_SPACING = 1.08, 1.2, 2
TEXT_METHOD = (f"Label sizes are estimated, not rendered: each character's Helvetica advance width (Adobe AFM "
               f"metrics, regular or bold; arrows and symbols outside ASCII count as a full em, other non-ASCII "
               f"characters as 0.65 em) times the font size, plus {round((SAFETY - 1) * 100)}% margin. Text wraps "
               f"at spaces only, as draw.io's HTML labels do; a word wider than the box fails. Each line is "
               f"{LINE_HEIGHT} × the label's main font size tall (smaller text keeps that height). The box's inner area is its size minus draw.io's spacing "
               f"(the global {DRAWIO_SPACING}px plus spacingLeft/Right/Top/Bottom) and, for process and cylinder "
               f"shapes, their side bars or caps.")


def char_w(c, bold):
    w = WIDTH[bold].get(c) or OTHER.get(c)
    if w is None:
        w = 1000 if 0x2190 <= ord(c) <= 0x2BFF else 650
    return w


def text_w(s, size, bold=False):
    return sum(char_w(c, bold) for c in s) * size / 1000 * SAFETY


def wrap(s, size, bold, width):
    """Lines after wrapping at spaces; also returns the widest unbreakable word."""
    words, lines, cur = s.split(" "), [], ""
    widest = max((text_w(w, size, bold) for w in words), default=0)
    for w in words:
        t = f"{cur} {w}" if cur else w
        if cur and text_w(t, size, bold) > width:
            lines.append(cur)
            cur = w
        else:
            cur = t
    lines.append(cur)
    return lines, widest


def label_segments(label, style):
    """The HTML label split at <br>: [(plain text, font size, bold)]."""
    base = float(style.get("fontSize", 11))
    base_bold = int(style.get("fontStyle", "0") or 0) & 1 == 1
    out = []
    for seg in re.split(r"<br\s*/?>", label or ""):
        m = re.search(r"font-size:\s*([\d.]+)px", seg)
        text = html.unescape(re.sub(r"<[^>]+>", "", seg)).replace("\xa0", " ")
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            strong = sum(len(b) for b in re.findall(r"<b>(.*?)</b>", seg))  # a bold lead-in isn't a bold line
            out.append((text, float(m.group(1)) if m else base, base_bold or strong > len(text) / 2))
    return out


def text_block(label, style, inner_w):
    """(height, widest line, widest word, line count) of a label wrapped at inner_w."""
    base = float(style.get("fontSize", 11))
    h = widest = word = 0
    n = 0
    for text, size, bold in label_segments(label, style):
        lines, ww = wrap(text, size, bold, inner_w)
        h += len(lines) * max(size, base) * LINE_HEIGHT
        widest = max(widest, max(text_w(ln, size, bold) for ln in lines))
        word, n = max(word, ww), n + len(lines)
    return h, widest, word, n
