#!/usr/bin/env python3
"""The one command that proves the architecture diagram, and writes docs/architecture/VALIDATION.md.

    uv run python tools/arch/validate.py [--no-verify] [--no-build] [--no-export] [--repo D]
                                         [--model-dir D] [--results-dir D] [--layout F] [--drawio F]
                                         [--export-dir D] [--report F]

In order:
  1. runs the verifiers, `uv run python tools/arch/verify_backend.py` then `node tools/arch/verify_frontend.mjs`
     (each only if it exists; --no-verify skips both);
  2. runs tools/arch/build.py (--no-build checks an existing .drawio instead);
  3. re-parses the .drawio on its own, without build.py's code: well-formed XML, the contract's pages in order,
     ids unique across the file, every parent, edge source and edge target exists on its page, and every cell
     that isn't decorative carries claim_id and checks, each check present in the results and passed (only a
     group or note marked claim_free may have none); the footer's counts match; flow steps go down in order;
  4. checks the geometry: no two boxes overlap unless one contains the other (as its container), every child
     lies inside its container, every box lies inside its page, every label fits its box, a container's label
     doesn't run into its children, and every sequence step's label fits between its lifelines. Label size is
     estimated from Helvetica's advance widths (see TEXT_METHOD);
  5. exports every page with the draw.io desktop CLI to SVG and PNG in docs/architecture/export/ (skipped, and
     reported as SKIPPED, if draw.io isn't installed), and checks what draw.io really drew: every label is in its
     own cell; no line runs through a box, a heading, the legend or another edge's label; two edges share a line
     only if they are the same kind, share an end and aren't dashed; no edge label covers a box, another label or a turn of
     its own line;
  6. writes the report: a summary, then one table per page with each element's claim, evidence file:line,
     checks, method, observed value and status.

Exit status: 0 everything ran and passed; 1 something failed; 2 nothing failed but a step was skipped.
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import re
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from metrics import DRAWIO_SPACING, TEXT_METHOD, label_segments, text_block, text_w

REPO = Path(__file__).resolve().parents[2]
DRAWIO = Path("/Applications/draw.io.app/Contents/MacOS/draw.io")
PAGES = ["context", "backend", "data", "frontend", "flows", "invariants", "measurements", "findings"]
PAGE_TITLES = {"context": "System context", "backend": "Backend components", "data": "Data and storage",
               "frontend": "Front-end components", "flows": "Key runtime flows",
               "invariants": "Guarantees and trust boundaries", "measurements": "Measured",
               "findings": "Review findings"}
CLAIM_FREE_KINDS = {"group", "note"}
PNG_SCALE = 2

# ---------------------------------------------------------------- the .drawio


class Cell:
    def __init__(self, el, obj, page):
        self.page = page
        self.attrs = dict(obj.attrib) if obj is not None else {}
        self.id = (obj if obj is not None else el).get("id")
        self.label = self.attrs.get("label", el.get("value", ""))
        self.parent, self.source, self.target = el.get("parent"), el.get("source"), el.get("target")
        self.vertex, self.edge = el.get("vertex") == "1", el.get("edge") == "1"
        self.style_raw = el.get("style", "")
        self.style = parse_style(self.style_raw)
        self.wrapped = obj is not None
        g = el.find("mxGeometry")
        self.geo = None
        if g is not None and self.vertex:
            self.geo = [float(g.get(k, 0)) for k in ("x", "y", "width", "height")]
        self.decorative = self.attrs.get("decorative") == "1"
        self.abs = None

    @property
    def name(self):
        return self.attrs.get("claim_id") or (f"{self.attrs['role']} {self.id}" if "role" in self.attrs else self.id)


def parse_style(s):
    out = {}
    for part in (s or "").split(";"):
        if part:
            k, eq, v = part.partition("=")
            out[k] = v if eq else True
    return out


def load_results(results_dir):
    checks, meta, problems = {}, {}, []
    for f in sorted(Path(results_dir).glob("*.json")):
        try:
            data = json.loads(f.read_text())
        except ValueError as e:
            problems.append(f"{f.name}: not valid JSON: {e}")
            continue
        meta[data.get("owner", f.stem)] = data
        for c in data.get("checks", []):
            if isinstance(c, dict) and "id" in c:
                checks[c["id"]] = c
    return checks, meta, problems


def parse_drawio(path, fails):
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError) as e:
        fails.append(f"not well-formed XML: {e}")
        return []
    root = tree.getroot()
    if root.tag != "mxfile":
        fails.append(f"root element is <{root.tag}>, not <mxfile>")
        return []
    if root.get("compressed") == "true":
        fails.append("the file is compressed")
    pages = []
    for d in root.findall("diagram"):
        m = d.find("mxGraphModel")
        if m is None:
            fails.append(f"page {d.get('id')}: no <mxGraphModel> (compressed page?)")
            continue
        r = m.find("root")
        cells = []
        for el in (r if r is not None else []):
            if el.tag == "mxCell":
                cells.append(Cell(el, None, d.get("id")))
            elif el.tag in ("object", "UserObject"):
                inner = el.find("mxCell")
                if inner is None:
                    fails.append(f"page {d.get('id')}: <{el.tag} id={el.get('id')}> has no <mxCell>")
                    continue
                cells.append(Cell(inner, el, d.get("id")))
            else:
                fails.append(f"page {d.get('id')}: unexpected <{el.tag}> in root")
        pages.append({"id": d.get("id"), "name": d.get("name"), "w": float(m.get("pageWidth", 0)),
                      "h": float(m.get("pageHeight", 0)), "cells": cells})
    return pages


def check_structure(pages, checks, fails):
    got = [p["id"] for p in pages]
    if got != PAGES:
        fails.append(f"pages are {got}, the contract's order is {PAGES}")
    for p in pages:
        if p["id"] in PAGE_TITLES and p["name"] != PAGE_TITLES[p["id"]]:
            fails.append(f"page {p['id']} is named {p['name']!r}, not {PAGE_TITLES[p['id']]!r}")
    seen = {}
    for p in pages:
        for c in p["cells"]:
            if c.id in seen:
                fails.append(f"duplicate cell id {c.id} (pages {seen[c.id]} and {p['id']})")
            seen[c.id] = p["id"]
    n_edges = n_claims = 0
    for p in pages:
        byid = {c.id: c for c in p["cells"]}
        p["byid"] = byid
        roots = [c for c in p["cells"] if c.parent is None]
        if len(roots) != 1:
            fails.append(f"page {p['id']}: {len(roots)} root cells, expected 1")
        for c in p["cells"]:
            if c.parent is not None and c.parent not in byid:
                fails.append(f"page {p['id']}: {c.name}: parent {c.parent} doesn't exist on this page")
            if c.edge:
                n_edges += 1
                for end, v in (("source", c.source), ("target", c.target)):
                    if v is None and not c.decorative:
                        fails.append(f"page {p['id']}: edge {c.name} has no {end}")
                    elif v is not None and v not in byid:
                        fails.append(f"page {p['id']}: edge {c.name}: {end} {v} doesn't exist on this page")
                    elif v is not None and not byid[v].vertex:
                        fails.append(f"page {p['id']}: edge {c.name}: {end} {v} is not a box")
            if c.vertex and c.geo is None:
                fails.append(f"page {p['id']}: {c.name} has no geometry")
            if c.parent is None or (c.parent in byid and byid[c.parent].parent is None and not c.vertex and not c.edge):
                continue  # the root cell and the layer
            if c.decorative:
                continue
            if not c.wrapped or "claim_id" not in c.attrs or "checks" not in c.attrs:
                fails.append(f"page {p['id']}: cell {c.id} carries no claim_id/checks and isn't marked decorative")
                continue
            n_claims += 1
            if c.attrs.get("placeholders") != "1":
                fails.append(f"page {p['id']}: {c.name}: placeholders is not 1")
            ids = [x for x in c.attrs["checks"].split(", ") if x]
            if not ids:
                if not (c.attrs.get("kind") in CLAIM_FREE_KINDS and c.attrs.get("claim_free") == "1"):
                    fails.append(f"page {p['id']}: {c.name} lists no checks")
            elif not c.attrs.get("evidence") and c.attrs.get("kind") != "omitted":
                fails.append(f"page {p['id']}: {c.name} has checks but no evidence")
            for x in ids:
                if x not in checks:
                    fails.append(f"page {p['id']}: {c.name}: check {x} is not in the results")
                elif checks[x].get("ok") is not True:
                    fails.append(f"page {p['id']}: {c.name}: check {x} did not pass")
            for ev in [x for x in c.attrs.get("evidence", "").split(", ") if x]:
                if not re.fullmatch(r"[^:\s]+:\d+", ev):
                    fails.append(f"page {p['id']}: {c.name}: evidence {ev!r} isn't file:line")
        # footer
        page_checks = {x for c in p["cells"] if c.wrapped and not c.decorative
                       for x in c.attrs.get("checks", "").split(", ") if x}
        ok = sum(1 for x in page_checks if checks.get(x, {}).get("ok") is True)
        footers = [c for c in p["cells"] if c.attrs.get("role") == "footer"]
        if len(footers) != 1:
            fails.append(f"page {p['id']}: {len(footers)} footers, expected 1")
        else:
            f = footers[0]
            want = {"page_checks": len(page_checks), "page_checks_ok": ok, "checks_total": len(checks),
                    "checks_ok": sum(1 for c in checks.values() if c.get("ok") is True)}
            for k, v in want.items():
                if f.attrs.get(k) != str(v):
                    fails.append(f"page {p['id']}: footer says {k}={f.attrs.get(k)}, recomputed {v}")
            if f"{ok} of {len(page_checks)} checks on this page" not in html.unescape(f.label):
                fails.append(f"page {p['id']}: footer text doesn't say {ok} of {len(page_checks)}")
        for role in ("title", "legend"):
            if not any(c.attrs.get("role") == role for c in p["cells"]):
                fails.append(f"page {p['id']}: no {role}")
        # steps go down in order
        steps = {}
        for c in p["cells"]:
            if c.edge and "step" in c.attrs:
                steps.setdefault(c.attrs.get("flow"), []).append((int(c.attrs["step"]), float(c.attrs["step_y"])))
        for flow, st in steps.items():
            st.sort()
            if [n for n, _ in st] != list(range(1, len(st) + 1)):
                fails.append(f"page {p['id']}: {flow}: steps aren't numbered 1..{len(st)}")
            if any(b[1] <= a[1] for a, b in zip(st, st[1:])):
                fails.append(f"page {p['id']}: {flow}: steps don't go down in order")
    return n_edges, n_claims


# ---------------------------------------------------------------- geometry


def absolute(c, byid):
    if c.abs is None:
        x, y, w, h = c.geo
        par = byid.get(c.parent)
        if par is not None and par.vertex and par.geo is not None:
            px, py, _, _ = absolute(par, byid)
            x, y = x + px, y + py
        c.abs = (x, y, w, h)
    return c.abs


def ancestors(c, byid):
    out, cur = set(), byid.get(c.parent)
    while cur is not None:
        out.add(cur.id)
        cur = byid.get(cur.parent)
    return out


def inner_box(c):
    """(left, top, width, height) of the label area, relative to the cell's own top-left."""
    x, y, w, h = c.abs
    s = c.style
    sp = float(s.get("spacing", DRAWIO_SPACING))
    left = sp + float(s.get("spacingLeft", 0))
    right = sp + float(s.get("spacingRight", 0))
    top = sp + float(s.get("spacingTop", 0))
    bottom = sp + float(s.get("spacingBottom", 0))
    shape = s.get("shape")
    if shape == "process":
        bar = float(s.get("size", 0.1)) * w
        left, right = left + bar, right + bar
    elif shape == "cylinder3":
        cap = float(s.get("size", 15))
        top, bottom = top + 2 * cap, bottom + cap
    elif shape == "umlLifeline":
        h = float(s.get("size", 40))
    return left, top, w - left - right, h - top - bottom


def check_geometry(pages, fails, stats):
    for p in pages:
        byid = p["byid"]
        verts = [c for c in p["cells"] if c.vertex and c.geo is not None]
        for c in verts:
            absolute(c, byid)
        anc = {c.id: ancestors(c, byid) for c in verts}
        for c in verts:
            x, y, w, h = c.abs
            stats["vertices"] += 1
            if w <= 0 or h <= 0:
                fails.append(f"page {p['id']}: {c.name} has no area")
            if x < 0 or y < 0 or x + w > p["w"] + 0.01 or y + h > p["h"] + 0.01:
                fails.append(f"page {p['id']}: {c.name} at ({x:.0f}, {y:.0f}, {w:.0f}×{h:.0f}) leaves the "
                             f"{p['w']:.0f}×{p['h']:.0f} page")
            par = byid.get(c.parent)
            if par is not None and par.vertex and par.geo is not None:
                px, py, pw, ph = par.abs
                if x < px - 0.01 or y < py - 0.01 or x + w > px + pw + 0.01 or y + h > py + ph + 0.01:
                    fails.append(f"page {p['id']}: {c.name} sticks out of its container {par.name}")
        for i, a in enumerate(verts):
            ax, ay, aw, ah = a.abs
            for b in verts[i + 1:]:
                bx, by, bw, bh = b.abs
                ox, oy = min(ax + aw, bx + bw) - max(ax, bx), min(ay + ah, by + bh) - max(ay, by)
                if ox > 0.5 and oy > 0.5 and a.id not in anc[b.id] and b.id not in anc[a.id]:
                    stats["overlaps"] += 1
                    fails.append(f"page {p['id']}: {a.name} and {b.name} overlap ({ox:.0f}×{oy:.0f}px) and "
                                 f"neither contains the other")
        # parallel edges between one pair must leave or arrive at different points, or they draw as one line
        pairs = {}
        for c in p["cells"]:
            if c.edge and not c.decorative and c.source and c.target and "step" not in c.attrs:
                a_, b_ = sorted((c.source, c.target))
                ex = tuple(c.style.get(k) for k in ("exitX", "exitY"))
                en = tuple(c.style.get(k) for k in ("entryX", "entryY"))
                pairs.setdefault((a_, b_), []).append((c.name, (ex, en) if c.source == a_ else (en, ex),
                                                       c.style.get("edgeStyle")))
        for (a_, b_), es in pairs.items():
            ports = [pt for _, pt, _ in es]
            if len(es) > 1 and len(set(ports)) < len(ports):
                fails.append(f"page {p['id']}: edges {[n for n, _, _ in es]} join the same pair at the same points "
                             f"and would overlap, drawn as one line: give them different exit/entry in layout.json")
        check_labels(p, verts, byid, fails, stats)


def check_labels(p, verts, byid, fails, stats):
    kids = {}
    for c in verts:
        kids.setdefault(c.parent, []).append(c)
    for c in verts:
        if not c.label:
            continue
        stats["labels"] += 1
        left, top, iw, ih = inner_box(c)
        if iw <= 0 or ih <= 0:
            fails.append(f"page {p['id']}: {c.name}: no room for a label")
            continue
        th, widest, word, n = text_block(c.label, c.style, iw)
        if word > iw + 0.5:
            fails.append(f"page {p['id']}: {c.name}: a word is {word:.0f}px wide, the box has {iw:.0f}px")
        if th > ih + 0.5:
            fails.append(f"page {p['id']}: {c.name}: label needs {th:.0f}px ({n} lines), the box has {ih:.0f}px")
        ch = kids.get(c.id, [])
        if ch and c.style.get("verticalAlign") == "top":
            x, y, _, _ = c.abs
            lx0, ly0 = x + left, y + top
            lx1, ly1 = lx0 + widest, ly0 + th
            for k in ch:
                kx, ky, kw, kh = k.abs
                if min(lx1, kx + kw) - max(lx0, kx) > 0 and min(ly1, ky + kh) - max(ly0, ky) > 0:
                    fails.append(f"page {p['id']}: {c.name}: its label runs into {k.name}")
    # sequence steps: the label sits between its lifelines
    for e in p["cells"]:
        if not (e.edge and "step" in e.attrs):
            continue
        a, b = byid.get(e.source), byid.get(e.target)
        if a is None or b is None or a.abs is None or b.abs is None:
            continue
        lanes = sorted(k.abs[0] + k.abs[2] / 2 for k in kids.get(a.parent, []) if k.style.get("shape") == "umlLifeline")
        spacing = min((q - p_ for p_, q in zip(lanes, lanes[1:])), default=a.abs[2] + 40)
        size = float(e.style.get("fontSize", 11))
        tw = max((text_w(t, size, bold) for t, _, bold in label_segments(e.label, e.style)), default=0)
        stats["labels"] += 1
        dx = abs((a.abs[0] + a.abs[2] / 2) - (b.abs[0] + b.abs[2] / 2))
        room = spacing - 50 if dx == 0 else dx + spacing - 16
        if tw > room:
            fails.append(f"page {p['id']}: {e.name}: step label is {tw:.0f}px wide, there's room for {room:.0f}px")


# ---------------------------------------------------------------- export, and checks on what draw.io drew


def squash(s):
    return re.sub(r"\s+", "", s.replace("\xa0", " "))


def read_svg(path):
    """{cell id: {"text", "label" (x, y, w, h as drawn), "route" [(x, y), ...]}} from draw.io's data-cell-id groups."""
    out = {}

    def visit(el, cur):
        if el.get("data-cell-id"):
            cur = out.setdefault(el.get("data-cell-id"), {"text": "", "label": None, "route": None})
        tag = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
        if tag == "title":
            return
        if cur is not None:
            if tag == "foreignObject":
                cur["text"] += " ".join(el.itertext())
                return
            if tag == "image" and cur["label"] is None:
                cur["label"] = tuple(float(el.get(k, 0)) for k in ("x", "y", "width", "height"))
            if tag == "path" and cur["route"] is None and el.get("fill") == "none":
                pts = [(float(a), float(b)) for a, b in
                       re.findall(r"[ML]\s*(-?[\d.]+)[\s,]+(-?[\d.]+)", el.get("d", ""))]
                cur["route"] = pts if len(pts) > 1 else None
        for k in el:
            visit(k, cur)

    visit(ET.parse(path).getroot(), None)
    return out


def hits(a, b, rect, pad=1.5):
    """Does the axis-aligned (or any) segment a-b pass through the inside of rect?"""
    x, y, w, h = rect
    x0, y0, x1, y1 = x + pad, y + pad, x + w - pad, y + h - pad
    if x1 <= x0 or y1 <= y0:
        return False
    t0, t1 = 0.0, 1.0
    for p, d, lo, hi in ((a[0], b[0] - a[0], x0, x1), (a[1], b[1] - a[1], y0, y1)):
        if abs(d) < 1e-9:
            if not lo < p < hi:
                return False
            continue
        u, v = sorted(((lo - p) / d, (hi - p) / d))
        t0, t1 = max(t0, u), min(t1, v)
    return t1 - t0 > 1e-6


def rect_overlap(a, b):
    return (min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]), min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))


def shared_run(p, q):
    """Longest stretch two routes draw on top of each other."""
    best = 0
    for a, b in zip(p, p[1:]):
        for c, d in zip(q, q[1:]):
            for i, j in ((0, 1), (1, 0)):
                if abs(a[i] - b[i]) < 0.6 and abs(c[i] - d[i]) < 0.6 and abs(a[i] - c[i]) < 2:
                    best = max(best, min(max(a[j], b[j]), max(c[j], d[j])) - max(min(a[j], b[j]), min(c[j], d[j])))
    return best


def check_svg(p, svg, fails, stats):
    """Compare one exported page with its cells: labels present and in place, routes clear of boxes."""
    name, drawn = svg.name, read_svg(svg)
    byid = p["byid"]
    parents = {c.parent for c in p["cells"]}
    missing = []
    for c in p["cells"]:
        want = [t for t, _, _ in label_segments(c.label, c.style)]
        text = squash(drawn.get(c.id, {}).get("text", ""))
        missing += [f"{c.name}: {t!r}" for t in want if squash(t) not in text]
        stats["svg_labels"] += len(want)
    if missing:
        fails.append(f"export {name}: {len(missing)} label(s) not drawn in their own cell: " + "; ".join(missing[:8]))
    solid, headings = [], []
    for c in p["cells"]:
        if not c.vertex or c.abs is None or c.attrs.get("role", "").startswith("legend-"):
            continue
        lab = drawn.get(c.id, {}).get("label")
        if c.id in parents and c.attrs.get("role") != "legend":
            if lab:  # a container is see-through, but its heading isn't
                left, top, _, _ = inner_box(c)
                iw = text_block(c.label, c.style, inner_box(c)[2])[1]
                headings.append((c, (c.abs[0] + left, lab[1], iw, lab[3])))
        else:
            x, y, w, h = c.abs
            solid.append((c, (x, y, w, float(c.style["size"])) if c.style.get("shape") == "umlLifeline" else c.abs))
        if lab and c.style.get("shape") != "umlLifeline" and lab[3] > c.abs[3] + 5:
            fails.append(f"export {name}: {c.name}: its label is drawn {lab[3]:.0f}px tall in a {c.abs[3]:.0f}px box")
    edges = [(c, drawn.get(c.id, {}).get("route"), drawn.get(c.id, {}).get("label") if c.label else None)
             for c in p["cells"] if c.edge and not c.decorative]
    for c, route, lab in edges:
        if not route:
            fails.append(f"export {name}: {c.name}: no line drawn")
            continue
        stats["routes"] += 1
        if lab and any(lab[0] < x < lab[0] + lab[2] and lab[1] < y < lab[1] + lab[3] for x, y in route[1:-1]):
            fails.append(f"export {name}: the label of {c.name} hides a turn of its own line")
        for s, rect in solid:
            if any(hits(a, b, rect) for a, b in zip(route, route[1:])):
                fails.append(f"export {name}: {c.name} runs through {s.name}")
            if lab and min(rect_overlap(lab, rect)) > 2.5:
                fails.append(f"export {name}: the label of {c.name} covers {s.name}")
        for s, rect in headings:
            if any(hits(a, b, rect) for a, b in zip(route, route[1:])):
                fails.append(f"export {name}: {c.name} runs through the heading of {s.name}")
            if lab and min(rect_overlap(lab, rect)) > 2.5:
                fails.append(f"export {name}: the label of {c.name} covers the heading of {s.name}")
    for i, (a, ra, la) in enumerate(edges):
        for b, rb, lb in edges[i + 1:]:
            if la and lb and min(rect_overlap(la, lb)) > 2.5:
                fails.append(f"export {name}: the labels of {a.name} and {b.name} overlap")
            if not ra or not rb:
                continue
            run = shared_run(ra, rb)
            joined = {a.source, a.target} & {b.source, b.target}
            if run > 6 and (not joined or a.attrs.get("kind") != b.attrs.get("kind")):
                fails.append(f"export {name}: {a.name} and {b.name} are drawn on one line for {run:.0f}px, but "
                             + ("are different kinds" if joined else "have no end in common"))
            elif run > 6 and "1" in (a.style.get("dashed"), b.style.get("dashed")):
                fails.append(f"export {name}: {a.name} and {b.name} share a line for {run:.0f}px, and dashed lines that "
                             "overlap look solid: give them their own turns")
            for c, lab, other, route in ((a, la, b, rb), (b, lb, a, ra)):
                if lab and any(hits(u, v, lab, 3) for u, v in zip(route, route[1:])):
                    fails.append(f"export {name}: the label of {c.name} covers the line of {other.name}")


def png_size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", head[16:24])


def export(drawio, pages, out_dir, fails, stats):
    if not DRAWIO.exists():
        return "SKIPPED", "draw.io not installed (/Applications/draw.io.app)", {}
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {p["id"]: [out_dir / f"{i}-{p['id']}.{ext}" for ext in ("svg", "png")] for i, p in enumerate(pages, 1)}
    for old in (*out_dir.glob("*.svg"), *out_dir.glob("*.png")):  # only ever holds exports: drop the last run's
        old.unlink()
    before = len(fails)
    try:
        for i, p in enumerate(pages, 1):
            for out, extra in zip(files[p["id"]], ([], ["-s", str(PNG_SCALE)])):
                r = subprocess.run([str(DRAWIO), "-x", "-f", out.suffix[1:], "-p", str(i), "--size", "page", "--theme",
                                    "light", *extra, "-o", str(out), str(drawio)], capture_output=True, text=True,
                                   timeout=180)
                if r.returncode != 0 or not out.exists() or out.stat().st_size == 0:
                    raise RuntimeError(f"draw.io could not export page {i} to {out.name}: "
                                       f"{(r.stderr or r.stdout).strip()[-300:]}")
            size = png_size(files[p["id"]][1])
            files[p["id"]].append(size)
            if not size or abs(size[0] - p["w"] * PNG_SCALE) > 4 or abs(size[1] - p["h"] * PNG_SCALE) > 4:
                fails.append(f"export {files[p['id']][1].name}: {size} px, expected the {p['w']:.0f}×{p['h']:.0f} page "
                             f"at {PNG_SCALE}×: something sticks out of the page")
            check_svg(p, files[p["id"]][0], fails, stats)
    except (RuntimeError, OSError, subprocess.TimeoutExpired, ET.ParseError) as e:
        fails.append(str(e))
        return "FAIL", str(e), {k: v for k, v in files.items() if len(v) == 3}
    return ("pass" if len(fails) == before else "FAIL",
            f"{len(files)} pages; {stats['svg_labels']} labels found in their own cells; {stats['routes']} drawn lines "
            f"clear of boxes, headings, labels and each other" if len(fails) == before else
            f"{len(fails) - before} problem(s) in what draw.io drew", files)


# ---------------------------------------------------------------- report


def md(s):
    return str(s).replace("|", "\\|").replace("\n", " ").strip()


def code(s):
    return f"`{s}`" if s else ""


def write_report(path, steps, fails, notes, pages, checks, results_meta, files, drawio, started):
    status = "FAIL" if any(s[1] == "FAIL" for s in steps) or fails else \
        "INCOMPLETE" if any(s[1] == "SKIPPED" for s in steps) else "PASS"
    commits = sorted({f"{m.get('commit', '?')}{' with uncommitted changes' if m.get('dirty') else ''}"
                      for m in results_meta.values()})
    out = ["# Architecture diagram: validation", ""]
    verdict = {"PASS": "every step ran and every check passed.",
               "FAIL": f"{len(fails)} problem(s), listed below.",
               "INCOMPLETE": "nothing failed, but a step was skipped: "
                             + "; ".join(f"{s[0]}: {s[2]}" for s in steps if s[1] == "SKIPPED") + "."}[status]
    out += [f"**Result: {status}**: {verdict}", "",
            f"Written by `uv run python tools/arch/validate.py` at {started.strftime('%Y-%m-%d %H:%M %z')}, "
            f"checking `{rel(drawio)}`. Results are from commit {', '.join(commits) or '?'}.", "",
            "## Summary", "", "| Step | Result | Detail |", "|---|---|---|"]
    out += [f"| {md(a)} | {'**' + b + '**' if b != 'pass' else b} | {md(c)} |" for a, b, c in steps]
    out += ["", f"How label sizes are checked: {TEXT_METHOD}", ""]
    if notes:
        out += ["Notes:", ""] + [f"- {md(n)}" for n in notes] + [""]
    if fails:
        out += ["## Problems", ""] + [f"- {md(f)}" for f in fails] + [""]
    shown = set()
    for i, p in enumerate(pages):
        out += [f"## Page {i + 1}: {p['name']} (`{p['id']}`)", ""]
        if p["id"] in files:
            svg, png, size = files[p["id"]]
            out += [f"Exported: [{svg.name}]({rel_to(svg, path)}) · [{png.name}]({rel_to(png, path)})"
                    + (f" ({size[0]}×{size[1]} px)" if size else ""), ""]
        out += ["| Element | Claim | Evidence | Checks | Method | Observed | Status |", "|---|---|---|---|---|---|---|"]
        for c in p["cells"]:
            if not c.wrapped or c.decorative or "claim_id" not in c.attrs:
                continue
            ids = [x for x in c.attrs.get("checks", "").split(", ") if x]
            shown.update(ids)
            res = [checks.get(x, {}) for x in ids]
            status_c = ("no claim" if not ids else "pass" if all(r.get("ok") is True for r in res) else "**FAIL**")
            observed = "; ".join(str(r.get("observed", "")) for r in res if r.get("observed") not in (None, ""))
            if c.attrs.get("measured"):
                observed = (observed + "; " if observed else "") + c.attrs["measured"]
            out.append("| " + " | ".join([
                code(md(c.attrs["claim_id"])), md(c.attrs.get("claim", "")),
                "<br>".join(code(e) for e in c.attrs.get("evidence", "").split(", ") if e),
                "<br>".join(code(x) for x in ids),
                ", ".join(sorted({str(r.get("method", "?")) for r in res})),
                md(observed[:200]), status_c]) + " |")
        out.append("")
    rest = [c for cid, c in sorted(checks.items()) if cid not in shown]
    if rest:
        out += ["## Checks that back no single element", "",
                "Completeness and other whole-model checks. They must pass too.", "",
                "| Check | Method | How | Observed | Status |", "|---|---|---|---|---|"]
        out += [f"| {code(c['id'])} | {md(c.get('method', ''))} | {md(c.get('how', ''))} | "
                f"{md(str(c.get('observed', ''))[:200])} | {'pass' if c.get('ok') is True else '**FAIL**'} |"
                for c in rest]
        out.append("")
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("\n".join(out))
    return status


def rel(p):
    p = Path(p).resolve()
    try:
        return str(p.relative_to(REPO))
    except ValueError:
        return str(p)


def rel_to(target, report):
    try:
        return str(Path(target).resolve().relative_to(Path(report).resolve().parent))
    except ValueError:
        return str(target)


# ---------------------------------------------------------------- main


def run_step(cmd, timeout):
    try:
        r = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=timeout)
        return r.returncode, (r.stdout + r.stderr)
    except subprocess.TimeoutExpired:
        return -1, f"timed out after {timeout} s"
    except OSError as e:
        return -1, str(e)


def tail(s, n=12):
    return "\n".join(s.strip().splitlines()[-n:])


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the verifiers, build, re-check and export the diagram; "
                                             "write VALIDATION.md.")
    ap.add_argument("--no-verify", action="store_true", help="don't run the verifiers (reported as skipped)")
    ap.add_argument("--no-build", action="store_true", help="check the existing .drawio without building it")
    ap.add_argument("--no-export", action="store_true", help="don't export with draw.io (reported as skipped)")
    ap.add_argument("--repo", default=REPO, help="where evidence paths are resolved (default: this repo)")
    ap.add_argument("--model-dir", default=REPO / "docs/architecture/model")
    ap.add_argument("--results-dir", default=REPO / "docs/architecture/results")
    ap.add_argument("--layout", default=REPO / "tools/arch/layout.json")
    ap.add_argument("--drawio", default=REPO / "docs/architecture/mnemosyne.drawio")
    ap.add_argument("--export-dir", default=REPO / "docs/architecture/export")
    ap.add_argument("--report", default=REPO / "docs/architecture/VALIDATION.md")
    a = ap.parse_args(argv)
    started = dt.datetime.now().astimezone()
    steps, fails, notes = [], [], []

    for name, script, cmd in (("verify_backend.py", "tools/arch/verify_backend.py",
                               ["uv", "run", "python", "tools/arch/verify_backend.py"]),
                              ("verify_frontend.mjs", "tools/arch/verify_frontend.mjs",
                               ["node", "tools/arch/verify_frontend.mjs"])):
        if a.no_verify:
            steps.append((name, "SKIPPED", "--no-verify"))
        elif not (REPO / script).exists():
            steps.append((name, "SKIPPED", f"{script} doesn't exist yet"))
        else:
            print(f"running {name} …", flush=True)
            code_, out = run_step(cmd, 1800)
            steps.append((name, "pass" if code_ == 0 else "FAIL", f"exit {code_}" if code_ else "exit 0"))
            if code_:
                fails.append(f"{name} exited {code_}: {tail(out, 6)}")

    if a.no_build:
        steps.append(("build.py", "SKIPPED", "--no-build: checked the existing file"))
    else:
        code_, out = run_step([sys.executable, str(REPO / "tools/arch/build.py"), "--model-dir", str(a.model_dir),
                               "--results-dir", str(a.results_dir), "--layout", str(a.layout), "--out",
                               str(a.drawio), "--repo", str(a.repo)], 300)
        steps.append(("build.py", "pass" if code_ == 0 else "FAIL", tail(out, 1) if code_ == 0 else
                      f"refused: {len(re.findall(chr(10) + '  - ', out))} problem(s)"))
        if code_:
            fails += [ln[4:] for ln in out.splitlines() if ln.startswith("  - ")] or [tail(out)]

    checks, meta, rproblems = load_results(a.results_dir)
    fails += rproblems
    pages, files = [], {}
    drawio = Path(a.drawio)
    if not any(s[0] == "build.py" and s[1] == "FAIL" for s in steps) and drawio.exists():
        sfails = []
        pages = parse_drawio(drawio, sfails)
        n_edges = n_claims = 0
        if pages:
            n_edges, n_claims = check_structure(pages, checks, sfails)
        steps.append(("drawio structure", "pass" if not sfails else "FAIL",
                      f"well-formed; {len(pages)} pages; {sum(len(p['cells']) for p in pages)} cells, ids unique; "
                      f"{n_edges} edges resolved; {n_claims} claim cells, each check in the results and passed"))
        fails += sfails
        gfails, stats = [], {"vertices": 0, "overlaps": 0, "labels": 0, "svg_labels": 0, "routes": 0}
        if pages and not sfails:
            check_geometry(pages, gfails, stats)
        kinds = {"overlap": [f for f in gfails if "overlap" in f],
                 "bounds": [f for f in gfails if "leaves the" in f or "sticks out" in f or "no area" in f],
                 "labels": [f for f in gfails if "label" in f or "word is" in f or "no room" in f]}
        ran = bool(pages) and not sfails
        for name, key, detail in (("layout: overlaps", "overlap",
                                   f"{stats['vertices']} boxes, {len(kinds['overlap'])} overlapping pairs"),
                                  ("layout: inside page and container", "bounds", f"{len(kinds['bounds'])} outside"),
                                  ("layout: labels fit", "labels",
                                   f"{stats['labels']} labels estimated, {len(kinds['labels'])} too big")):
            steps.append((name, ("pass" if not kinds[key] else "FAIL") if ran else "SKIPPED",
                          detail if ran else "not run: the structure check failed"))
        fails += gfails
        if not ran:
            steps.append(("export with draw.io, and checks on what it drew", "SKIPPED", "not run: the structure check failed"))
        elif a.no_export:
            steps.append(("export with draw.io, and checks on what it drew", "SKIPPED", "--no-export"))
        else:
            st, detail, files = export(drawio, pages, Path(a.export_dir), fails, stats)
            steps.append(("export with draw.io, and checks on what it drew", st,
                          detail))
    elif not drawio.exists() and not any(s[1] == "FAIL" for s in steps):
        fails.append(f"{rel(drawio)} doesn't exist")

    status = write_report(a.report, steps, fails, notes, pages, checks, meta, files, drawio, started)
    for s in steps:
        print(f"{s[1]:>8}  {s[0]}: {s[2]}")
    for f in fails[:40]:
        print(f"  - {f}")
    if len(fails) > 40:
        print(f"  … and {len(fails) - 40} more (see the report)")
    print(f"{status}: report in {rel(a.report)}")
    return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[status]


if __name__ == "__main__":
    sys.exit(main())
