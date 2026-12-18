#!/usr/bin/env python3
"""Build the Mnemosyne architecture diagram, docs/architecture/mnemosyne.drawio.

    uv run python tools/arch/build.py [--model-dir DIR] [--results-dir DIR] [--layout FILE] [--out FILE]
                                      [--repo DIR] [--draft] [--emit-layout FILE]

Inputs (the contract is docs/architecture/CONTRACT.md):
  docs/architecture/model/*.json    the claims: nodes, edges, flows, invariants, findings, omitted
  docs/architecture/results/*.json  what the verifiers found: checks (passed or not) and measurements
  tools/arch/layout.json            where each element sits, page by page

The build refuses (exit 1, every problem listed) unless all of these hold:
  - every model and results file parses and follows the schema; unknown keys are errors, so a typo fails
    (a key starting with "_" is a comment);
  - ids are unique across all model files, use the contract's prefixes and match their kind; every id an
    element refers to (edge ends, groups, flow lanes, step ends, omitted patterns) exists;
  - every evidence {file, anchor} resolves to exactly one file:line inside the repo (an anchor that occurs
    twice is ambiguous and refused);
  - every node, edge, flow step, invariant, finding and omitted entry lists at least one check and one evidence
    (only a group or note that makes no claim may have neither), every listed check is in the results, and
    every check in every results file passed, so a failing completeness check refuses the build too;
  - results are fresh: no model file, and no evidence file, changed after the verifier that checks it ran;
  - every {m:<id>} placeholder names a measurement in the results;
  - the digit rule (below) holds for every piece of model text the diagram shows;
  - layout: every box drawn on a page has a layout entry for that page, and every layout entry names an
    element the model draws on that page. With --draft both become warnings and missing boxes are placed on
    an automatic grid (for drafting only; --emit-layout FILE writes the positions used, to start layout.json).

The digit rule: numbers on the diagram come from measurements, never from typing. In every label, detail,
flow title, trigger, step label and omitted reason, after the {m:...} placeholders are taken out:
  - the text is split into tokens of letters, digits and _ . / - < > (so a path or identifier is one token),
    and leading or trailing . - / are dropped;
  - a token with a digit and no letter is a typed number and is refused, even when the code contains it:
    127.0.0.1, 8417, 12 and 0.6 must all be measured (CONTRACT.md, "No typed numbers");
  - a token with a digit and a letter (d3, mp3, T7, 01_bounced_audio, d3-7.9.0.min.js) is a code identifier
    or path. It is allowed only if it occurs as a whole token (no letter or digit on either side) in one of
    the element's own evidence anchors or evidence file paths, or in the id of a measurement placeholder in
    the same text (so "p95 {m:families.p95_ms}" is fine). "12ms" or "v2" typed by hand are refused;
  - number words (two to twelve, the -teens and -ties, hundred, thousand, million, billion, dozen) are typed
    numbers too and are refused; "one" is allowed, because it is mostly a pronoun ("every one");
  - ids drawn as ids (an invariant's or finding's check ids, an omitted entry's `what` when it matches ids) are exempt:
    they are checked against the model and the results instead.
Digits the build adds itself (step numbers, file:line, the footer's counts) are not model text.

Output: an uncompressed draw.io file: one <diagram> per page in the contract's order, every element an
<object placeholders="1"> carrying claim_id, kind, claim, checks, evidence (file:line), verified (commit and
time), measured and an HTML tooltip with the evidence and checks. Flows are sequence diagrams. Every page
has a title, a legend, a footer (commit, time checked, N of N checks passing) and footnotes for `omitted`.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import html
import json
import math
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from metrics import text_w, wrap

REPO = Path(__file__).resolve().parents[2]

PAGES = [
    ("context", "System context"),
    ("backend", "Backend components"),
    ("data", "Data and storage"),
    ("frontend", "Front-end components"),
    ("flows", "Key runtime flows"),
    ("invariants", "Guarantees and trust boundaries"),
    ("measurements", "Measured"),
    ("findings", "Review findings"),
]
PAGE_IDS = [p for p, _ in PAGES]
PAGE_TITLE = dict(PAGES)
OWNER_PREFIX = {"backend": "be", "frontend": "fe"}
METHODS = {"static", "runtime", "measure"}

NODE_KINDS = ["actor", "external", "process", "module", "endpoint", "store", "table", "invariant", "finding", "note",
              "group"]
SECTION_KIND = {"invariants": "invariant", "findings": "finding"}  # kinds that have their own model section
AREAS = ["backend", "frontend", "data", "vault"]
EDGE_KINDS = ["import", "call", "http", "read", "write", "spawn", "ipc", "exec"]
PREFIX_KINDS = {
    "actor": {"actor"}, "ext": {"external", "store"}, "proc": {"process"}, "py": {"module"}, "js": {"module"},
    "web": {"module", "external"}, "api": {"endpoint"}, "store": {"store"}, "table": {"table"},
    "grp": {"group"}, "note": {"note"}, "inv": {"invariant"},
    "finding": {"finding"},
}
ID_RE = re.compile(r"^(actor|ext|proc|py|js|web|store|table|inv|finding|flow):\S+$|^api:(GET|POST|PUT|DELETE|HEAD) /\S*$"
                   r"|^(grp|note):([a-z]+)\.\S+$")

TOP_KEYS = {"owner", "nodes", "edges", "flows", "invariants", "findings", "omitted"}
NODE_KEYS = {"id", "pages", "group", "kind", "label", "detail", "evidence", "checks"}
EDGE_KEYS = {"id", "pages", "from", "to", "kind", "label", "evidence", "checks"}
FLOW_KEYS = {"id", "pages", "title", "trigger", "lanes", "steps", "evidence", "checks"}
STEP_KEYS = {"from", "to", "label", "kind", "evidence", "checks"}
INV_KEYS = {"id", "pages", "group", "label", "detail", "evidence", "checks"}
FINDING_KEYS = INV_KEYS | {"area"}
OMIT_KEYS = {"what", "reason", "checks", "pages"}
RESULT_KEYS = {"owner", "tool", "commit", "dirty", "ran_at", "checks", "measurements"}
CHECK_KEYS = {"id", "ok", "method", "how", "expected", "observed"}
VERTEX_LAYOUT_KEYS = {"x", "y", "w", "h"}
EDGE_LAYOUT_KEYS = {"exit", "entry", "points", "via", "bundle", "label", "label_w", "label_seg", "label_pos",
                    "label_offset"}

PH_RE = re.compile(r"\{m:([^{}|\s]+)(?:\|([^{}]*))?\}")
TOKEN_RE = re.compile(r"[\w./<>\-]+")
NUMBER_WORDS_RE = re.compile(
    r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen"
    r"|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|thousands?|millions?"
    r"|billions?|dozens?)\b", re.I)
DRAWIO_PLACEHOLDER_RE = re.compile(r"%[^%\s]+%")

# ---- style: calm, Helvetica, no shadows or gradients; one colour per kind, five hues in all ----
INK, INK2, MUTED, LINE = "#111827", "#4B5563", "#6B7280", "#374151"
KIND = {  # fill, stroke, shape, legend text
    "actor":     ("#F3F4F6", "#6B7280", "rounded=1;arcSize=50;", "person"),
    "external":  ("#F3F4F6", "#6B7280", "rounded=0;", "outside the repo"),
    "process":   ("#DBEAFE", "#1D4ED8", "shape=process;size=0.05;boundedLbl=1;backgroundOutline=1;", "running process"),
    "module":    ("#DBEAFE", "#1D4ED8", "rounded=0;", "source file"),
    "endpoint":  ("#EDE9FE", "#6D28D9", "rounded=1;arcSize=24;", "HTTP route"),
    "store":     ("#FEF3C7", "#B45309", "shape=cylinder3;size=5;boundedLbl=1;backgroundOutline=1;", "file or folder"),
    "table":     ("#FEF3C7", "#B45309", "rounded=0;", "SQLite table"),
    "invariant": ("#DCFCE7", "#15803D", "rounded=0;", "guarantee and its check"),
    "finding":   ("#FEE2E2", "#B91C1C", "rounded=0;", "behaviour shown by a check"),
    "note":      ("#FFFFFF", "#9CA3AF", "shape=note;size=10;", "comment or measurement"),
    "group":     ("none", "#9CA3AF", "rounded=1;arcSize=1;dashed=1;dashPattern=8 4;", "boundary or group"),
}
# Line style by kind, and legend text. A line takes the colour of what it leads to: imports blue like modules, http
# violet like routes, writes amber like stores; reads are thin and grey. Only the process kinds are dashed, because
# dashed lines that merge into one trunk draw out of step and look solid (validate.py refuses that).
EDGE_STYLE = {
    "import": ("strokeWidth=1;endArrow=open;endFill=0;strokeColor=#1D4ED8;", "imports"),
    "call":   ("strokeWidth=1;endArrow=block;endFill=1;", "calls"),
    "http":   ("strokeWidth=1.5;endArrow=block;endFill=1;strokeColor=#6D28D9;", "HTTP request"),
    "read":   ("strokeWidth=1;endArrow=open;endFill=0;strokeColor=#6B7280;", "reads"),
    "write":  ("strokeWidth=2;endArrow=block;endFill=1;strokeColor=#B45309;", "writes"),
    "spawn":  ("strokeWidth=1.5;dashed=1;dashPattern=10 3 2 3;endArrow=block;endFill=1;", "starts a process"),
    "ipc":    ("strokeWidth=1.5;dashed=1;dashPattern=10 3 2 3;startArrow=open;startFill=0;endArrow=open;endFill=0;",
               "talks over a pipe"),
    "exec":   ("strokeWidth=1;dashed=1;dashPattern=10 3 2 3;endArrow=open;endFill=0;", "runs a command"),
}
TEXT = "html=1;whiteSpace=wrap;fontFamily=Helvetica;"
VERTEX_BASE = TEXT + f"fontSize=13;fontColor={INK};spacingLeft=6;spacingRight=6;spacingTop=4;spacingBottom=4;"
EDGE_BASE = ("html=1;fontFamily=Helvetica;fontSize=11;fontColor=#111827;labelBackgroundColor=#FFFFFF;"
             f"strokeColor={LINE};endSize=7;startSize=7;")
DETAIL_SPAN = f'<span style="font-size:11px;color:{INK2};">'
CHECK_SPAN = '<span style="font-size:10px;color:#15803D;">'
REPRO_SPAN = '<span style="font-size:10px;color:#B91C1C;">'
FRAME_HEAD, LANE_HEAD, STEP_PAD, STEP_LINE = 52, 44, 16, 13.2
LEGEND_W, LEGEND_ROW = 260, 20
DEFAULT_SIZE = {"actor": (150, 50), "external": (180, 56), "process": (190, 56), "module": (160, 50),
                "endpoint": (220, 34), "store": (200, 62), "table": (180, 54), "invariant": (360, 84), "finding": (400, 90),
                "note": (260, 64), "group": (300, 200)}


class Problems:
    def __init__(self):
        self.errors, self.warnings = [], []

    def err(self, where, msg):
        self.errors.append(f"{where}: {msg}")

    def warn(self, where, msg):
        self.warnings.append(f"{where}: {msg}")


class El:
    """One model element (node, invariant, edge, flow or omitted entry)."""

    def __init__(self, **kw):
        self.label = self.detail = self.title = self.trigger = self.reason = self.what = ""
        self.groups, self.evidence, self.checks, self.lanes, self.steps, self.pages = [], [], [], [], [], []
        self.measured = {}
        self.__dict__.update(kw)


def rel(p):
    p = Path(p).resolve()
    try:
        return str(p.relative_to(REPO))
    except ValueError:
        return str(p)


def fnum(v):
    v = round(float(v), 2)
    return str(int(v)) if v == int(v) else f"{v:g}"


def esc(s):
    return html.escape(s, quote=False)


def merge_style(s):
    """draw.io reads a style left to right and the last value of a key wins; write each key once."""
    out = {}
    for part in s.split(";"):
        if part:
            k, eq, v = part.partition("=")
            out.pop(k, None)
            out[k] = f"{k}={v};" if eq else f"{k};"
    return "".join(out.values())


# ---------------------------------------------------------------- loading


def load_json(path, probs):
    try:
        return json.loads(Path(path).read_text())
    except Exception as e:  # noqa: BLE001 - any parse problem is a refusal
        probs.err(rel(path), f"not valid JSON: {e}")
        return None


def unknown_keys(d, allowed, where, probs):
    extra = sorted(k for k in d if k not in allowed and not str(k).startswith("_"))
    if extra:
        probs.err(where, f"unknown key(s) {extra}; allowed: {sorted(allowed)}")


def str_list(v, where, field, probs, allow_empty=False):
    if not isinstance(v, list) or not all(isinstance(x, str) and x for x in v) or (not v and not allow_empty):
        probs.err(where, f"{field} must be a {'' if allow_empty else 'non-empty '}list of strings")
        return []
    return v


def load_model(model_dir, probs):
    files = sorted(Path(model_dir).glob("*.json"))
    if not files:
        probs.err(rel(model_dir), "no model files (*.json)")
    els, mtimes = [], {}
    for f in files:
        data = load_json(f, probs)
        if not isinstance(data, dict):
            continue
        owner = data.get("owner")
        if owner != f.stem:
            probs.err(rel(f), f'"owner" must be "{f.stem}" (the file name), not {owner!r}')
        mtimes[f.stem] = (f.stat().st_mtime, rel(f))
        unknown_keys(data, TOP_KEYS, rel(f), probs)
        for section, keys in (("nodes", NODE_KEYS), ("invariants", INV_KEYS),
                              ("findings", FINDING_KEYS), ("edges", EDGE_KEYS),
                              ("flows", FLOW_KEYS), ("omitted", OMIT_KEYS)):
            items = data.get(section, [])
            if not isinstance(items, list):
                probs.err(rel(f), f"{section} must be a list")
                continue
            for i, raw in enumerate(items):
                where = f"{rel(f)} {section}[{i}]"
                if not isinstance(raw, dict):
                    probs.err(where, "must be an object")
                    continue
                if "id" in raw:
                    where = f"{rel(f)} {raw.get('id')}"
                unknown_keys(raw, keys, where, probs)
                els.append(parse_element(section, raw, f.stem, where, probs))
    return [e for e in els if e is not None], mtimes


def parse_element(section, raw, owner, where, probs):
    e = El(owner=owner, where=where, raw=raw)
    if section == "omitted":
        e.type, e.kind, e.id = "omitted", "omitted", None
        e.what, e.reason = raw.get("what"), raw.get("reason")
        if not isinstance(e.what, str) or not e.what or not isinstance(e.reason, str) or not e.reason:
            probs.err(where, "omitted needs non-empty strings what and reason")
            e.what, e.reason = str(e.what), str(e.reason)
        e.checks = str_list(raw.get("checks"), where, "checks", probs)
        e.pages = str_list(raw["pages"], where, "pages", probs) if "pages" in raw else None
        return e
    e.id = raw.get("id")
    if not isinstance(e.id, str) or not e.id:
        probs.err(where, "missing id")
        return None
    e.pages = str_list(raw.get("pages"), where, "pages", probs)
    for p in e.pages:
        if p not in PAGE_IDS:
            probs.err(where, f"unknown page {p!r}; pages are {PAGE_IDS}")
    e.checks = str_list(raw.get("checks", [] if section == "flows" else None), where, "checks", probs,
                        allow_empty=True)
    e.ev_raw = raw.get("evidence", [])
    if section in ("nodes", "invariants", "findings"):
        e.type = "node"
        e.kind = SECTION_KIND.get(section) or raw.get("kind")
        if section == "nodes" and e.kind not in set(NODE_KINDS) - set(SECTION_KIND.values()):
            probs.err(where, f"kind must be one of {[k for k in NODE_KINDS if k not in SECTION_KIND.values()]} "
                             f"(invariants and findings have their own lists), not {e.kind!r}")
        e.area = raw.get("area")
        if section == "findings" and (e.area not in AREAS or e.pages != ["findings"]):
            probs.err(where, f'a finding needs "area" (one of {AREAS}) and "pages": ["findings"]')
        e.label, e.detail = raw.get("label"), raw.get("detail", "")
        g = raw.get("group", [])
        e.groups = [g] if isinstance(g, str) else str_list(g, where, "group", probs, allow_empty=True)
    elif section == "edges":
        e.type, e.kind = "edge", raw.get("kind")
        e.src, e.dst, e.label = raw.get("from"), raw.get("to"), raw.get("label", "")
        if e.kind not in EDGE_KINDS:
            probs.err(where, f"edge kind must be one of {EDGE_KINDS}, not {e.kind!r}")
    else:
        e.type, e.kind = "flow", "flow"
        e.title, e.trigger = raw.get("title"), raw.get("trigger", "")
        e.lanes = str_list(raw.get("lanes"), where, "lanes", probs)
        steps = raw.get("steps")
        if not isinstance(steps, list) or not steps:
            probs.err(where, "steps must be a non-empty list")
            steps = []
        for n, s in enumerate(steps, 1):
            sw = f"{where} step {n}"
            if not isinstance(s, dict):
                probs.err(sw, "must be an object")
                continue
            unknown_keys(s, STEP_KEYS, sw, probs)
            st = El(type="step", kind=s.get("kind"), owner=owner, where=sw, raw=s, n=n, src=s.get("from"),
                    dst=s.get("to"), label=s.get("label"), id=f"{e.id}#{n}", pages=e.pages)
            if st.kind not in EDGE_KINDS:
                probs.err(sw, f"step kind must be one of {EDGE_KINDS}, not {st.kind!r}")
            st.checks = str_list(s.get("checks"), sw, "checks", probs)
            st.ev_raw = s.get("evidence", [])
            e.steps.append(st)
    for field in ("label", "detail", "title", "trigger"):
        if not isinstance(getattr(e, field), str):
            probs.err(where, f"{field} must be a string")
            setattr(e, field, "")
    if e.type in ("node",) and not e.label:
        probs.err(where, "label must not be empty")
    if e.type == "flow" and not e.title:
        probs.err(where, "title must not be empty")
    return e


def load_results(results_dir, probs):
    checks, measures, meta = {}, {}, {}
    files = sorted(Path(results_dir).glob("*.json"))
    if not files:
        probs.err(rel(results_dir), "no results files (*.json): run the verifiers first")
    for f in files:
        data = load_json(f, probs)
        if not isinstance(data, dict):
            continue
        where = rel(f)
        extra = sorted(k for k in data if k not in RESULT_KEYS and not k.startswith("_"))
        if extra:  # results are machine-written: extra keys are harmless, and _keys are expected
            probs.warn(where, f"ignoring extra key(s) {extra}")
        owner = data.get("owner")
        if owner != f.stem or owner not in OWNER_PREFIX:
            probs.err(where, f'"owner" must be the file name and one of {sorted(OWNER_PREFIX)}, not {owner!r}')
            continue
        try:
            ran = dt.datetime.fromisoformat(data.get("ran_at", ""))
            if ran.tzinfo is None:
                raise ValueError("no time zone")
        except (TypeError, ValueError) as e:
            probs.err(where, f"ran_at must be an ISO time with a time zone: {e}")
            ran = None
        meta[owner] = {"commit": str(data.get("commit", "?")), "dirty": bool(data.get("dirty")), "ran_at": ran,
                       "file": where, "tool": data.get("tool", "")}
        pre = OWNER_PREFIX[owner] + ":"
        clist = data.get("checks")
        if not isinstance(clist, list):
            probs.err(where, "checks must be a list")
            clist = []
        for c in clist:
            if not isinstance(c, dict) or not isinstance(c.get("id"), str):
                probs.err(where, f"bad check entry {c!r}")
                continue
            if set(c) - CHECK_KEYS:
                probs.warn(where, f"check {c['id']}: ignoring extra key(s) {sorted(set(c) - CHECK_KEYS)}")
            if not c["id"].startswith(pre):
                probs.err(where, f"check {c['id']} is in the {owner} results but its id doesn't start with {pre}")
            if c["id"] in checks:
                probs.err(where, f"check {c['id']} appears twice")
            if c.get("method") not in METHODS:
                probs.err(where, f"check {c['id']}: method must be one of {sorted(METHODS)}")
            if c.get("ok") is not True:
                probs.err(where, f"check FAILED: {c['id']} (expected {str(c.get('expected'))[:120]!r}, observed "
                                 f"{str(c.get('observed'))[:120]!r})")
            checks[c["id"]] = dict(c, owner=owner)
        mlist = data.get("measurements", {})
        if not isinstance(mlist, dict):
            probs.err(where, "measurements must be an object")
            mlist = {}
        for mid, m in mlist.items():
            if not mid.startswith("m:") or not isinstance(m, dict) or m.get("value") is None:
                probs.err(where, f"measurement {mid!r} needs an id starting m: and a value")
                continue
            if mid in measures:
                probs.err(where, f"measurement {mid} appears in two results files")
            measures[mid] = dict(m, owner=owner)
    return checks, measures, meta


# ---------------------------------------------------------------- checking


_files = {}


def resolve_evidence(ev_raw, where, repo, probs):
    out = []
    if not isinstance(ev_raw, list):
        probs.err(where, "evidence must be a list of {file, anchor}")
        return out
    for ev in ev_raw:
        if not isinstance(ev, dict) or set(ev) != {"file", "anchor"} or not all(
                isinstance(ev[k], str) and ev[k] for k in ("file", "anchor")):
            probs.err(where, f"evidence entries are exactly {{file, anchor}} with non-empty strings, not {ev!r}")
            continue
        f, anchor = ev["file"], ev["anchor"]
        if f.startswith("/") or ".." in Path(f).parts:
            probs.err(where, f"evidence file must be a path inside the repo: {f}")
            continue
        p = Path(repo) / f
        if f not in _files:
            _files[f] = p.read_text(errors="replace") if p.is_file() else None
        text = _files[f]
        if text is None:
            probs.err(where, f"evidence file not found: {f}")
            continue
        hits = [m.start() for m in re.finditer(re.escape(anchor), text)]
        if not hits:
            probs.err(where, f"evidence anchor not found in {f}: {anchor!r}")
            continue
        lines = [text.count("\n", 0, h) + 1 for h in hits]
        if len(hits) > 1:
            probs.err(where, f"evidence anchor occurs {len(hits)} times in {f} (lines {lines[:6]}); make it longer "
                             f"so it occurs once: {anchor!r}")
            continue
        out.append({"file": f, "anchor": anchor, "line": lines[0], "mtime": p.stat().st_mtime})
    return out


def fmt_value(m, spec):
    v, unit = m["value"], m.get("unit", "")
    if spec and spec.strip() not in ("unit",):
        try:
            return format(v, spec.strip())
        except (TypeError, ValueError):
            raise ValueError(f"format {spec!r} doesn't apply to {v!r}") from None
    if isinstance(v, bool):
        s = "yes" if v else "no"
    elif isinstance(v, int):
        s = f"{v:,}" if abs(v) >= 10000 else str(v)
    elif isinstance(v, float):
        a = abs(v)
        s = (fmt_value({"value": int(round(v))}, None) if a >= 100 or v == int(v) else f"{v:.1f}" if a >= 10 else
             f"{v:.2f}".rstrip("0").rstrip(".") if a >= 1 else f"{v:.2g}")
    else:
        s = str(v)
    return f"{s} {unit}".strip() if spec and spec.strip() == "unit" else s


def check_text(text, where, field, el, measures, probs):
    """The digit rule, then fill placeholders. Returns the filled text."""
    if not text:
        return ""
    sources = [ev["anchor"] for ev in el.evidence] + [ev["file"] for ev in el.evidence]
    phs = PH_RE.findall(text)
    sources += [mid for mid, _ in phs]
    stripped = PH_RE.sub(" ", text)
    if re.search(r"\{\s*m\s*:", stripped):
        probs.err(where, f"{field}: malformed placeholder in {text!r} (use {{m:<id>}} or {{m:<id>|unit}})")
    if DRAWIO_PLACEHOLDER_RE.search(text):
        probs.err(where, f"{field}: draw.io would treat %…% as a placeholder: {text!r}")
    for tok in TOKEN_RE.findall(stripped):
        tok = tok.strip(".-/")
        if not any(c.isnumeric() for c in tok):
            continue
        if not any(c.isalpha() for c in tok):
            probs.err(where, f"{field}: typed number {tok!r} in {text!r}: use a {{m:<id>}} placeholder")
        elif not any(re.search(r"(?<![0-9A-Za-z])" + re.escape(tok) + r"(?![0-9A-Za-z])", s) for s in sources):
            probs.err(where, f"{field}: {tok!r} has a digit but isn't a token in this element's evidence anchors or "
                             f"file paths, so it counts as typed: {text!r}")
    for w in NUMBER_WORDS_RE.findall(stripped):
        probs.err(where, f"{field}: number word {w!r} in {text!r}: use a {{m:<id>}} placeholder or rephrase")

    def fill(m):
        mid, spec = m.group(1), m.group(2)
        mid = mid if mid.startswith("m:") else "m:" + mid
        if mid not in measures:
            probs.err(where, f"{field}: placeholder {{{mid}}} has no measurement in the results")
            return "?"
        try:
            s = fmt_value(measures[mid], spec)
        except ValueError as e:
            probs.err(where, f"{field}: {e}")
            return "?"
        el.measured[mid] = f"{s if spec and spec.strip() == 'unit' else fmt_value(measures[mid], 'unit')}"
        return s

    return PH_RE.sub(fill, text)


def glob_ids(pat, ids):
    """Ids matching a pattern: * is a glob, | separates alternatives (store:*|table:*)."""
    return [i for i in ids if any(fnmatch.fnmatchcase(i, alt) for alt in pat.split("|"))]


def check_model(els, checks, measures, meta, mtimes, repo, probs, draft):
    byid = {}
    for e in els:
        if e.id is None:
            continue
        if e.id in byid:
            probs.err(e.where, f"duplicate id {e.id} (also in {byid[e.id].where})")
            continue
        byid[e.id] = e
    nodes = [e for e in els if e.type == "node"]
    edges = [e for e in els if e.type == "edge"]
    flows = [e for e in els if e.type == "flow"]
    omitted = [e for e in els if e.type == "omitted"]
    node_ids = {n.id for n in nodes}

    # ids: prefixes, kinds, page-scoped names
    for e in nodes + flows:
        m = ID_RE.match(e.id)
        if not m:
            probs.err(e.where, f"id {e.id!r} doesn't follow the contract's id scheme")
            continue
        pre = e.id.split(":", 1)[0]
        if e.type == "flow" and pre != "flow":
            probs.err(e.where, "a flow's id starts with flow:")
        if e.type == "node":
            if pre not in PREFIX_KINDS:
                probs.err(e.where, f"id prefix {pre}: isn't a node prefix")
            elif e.kind not in PREFIX_KINDS[pre]:
                probs.err(e.where, f"kind {e.kind!r} doesn't match id prefix {pre}: (expected {sorted(PREFIX_KINDS[pre])})")
        if pre in ("grp", "note"):
            page = m.group(4)
            if page not in PAGE_IDS or page not in e.pages:
                probs.err(e.where, f"{pre}:<page>.<name> must name one of its own pages, not {page!r}")
            if pre == "grp" and e.pages != [page]:
                probs.err(e.where, f"a group is drawn only on its own page ({page})")
    for e in edges:
        base = re.sub(r"#\d+$", "", e.id)
        if not e.id.startswith("edge:") or base != f"edge:{e.src}->{e.dst}":
            probs.err(e.where, f"edge id must be edge:<from>-><to> (plus #n), here edge:{e.src}->{e.dst}")
        for end in (e.src, e.dst):
            if end not in node_ids:
                probs.err(e.where, f"edge end {end!r} is not a node id")
    pairs = {}
    for e in edges:
        pairs.setdefault((e.src, e.dst), []).append(e.id)
    for (a, b), ids in pairs.items():
        if len(ids) > 1 and sum(1 for i in ids if "#" not in i) > 1:
            probs.err(f"edges {a}->{b}", f"two edges join the same pair: number them with #n ({ids})")

    # groups
    for n in nodes:
        for g in n.groups:
            if g not in node_ids:
                probs.err(n.where, f"group {g!r} is not a node id")
            elif g == n.id:
                probs.err(n.where, "a node can't be its own group")
            elif not set(byid[g].pages) & set(n.pages):
                probs.err(n.where, f"group {g} is not drawn on any page {n.id} is on")
        for p in n.pages:
            here = [g for g in n.groups if g in byid and p in byid[g].pages]
            if len(here) > 1:
                probs.err(n.where, f"on page {p} it is in more than one group: {here}")
    for n in nodes:  # cycles
        for p in n.pages:
            seen, cur = set(), n
            while cur is not None:
                if cur.id in seen:
                    probs.err(n.where, f"group cycle on page {p}")
                    break
                seen.add(cur.id)
                cur = parent_on(cur, p, byid)

    # flows
    for f in flows:
        if len(set(f.lanes)) != len(f.lanes):
            probs.err(f.where, "a lane is listed twice")
        for lane in f.lanes:
            if lane not in node_ids:
                probs.err(f.where, f"lane {lane!r} is not a node id")
        for s in f.steps:
            for end in (s.src, s.dst):
                if end not in f.lanes:
                    probs.err(s.where, f"step end {end!r} is not one of the flow's lanes")

    # omitted: resolve what, and its pages
    all_ids = sorted(byid)
    for o in omitted:
        w = o.what
        if w.startswith("edge:"):
            body = re.sub(r"#\d+$", "", w[5:])
            if body.count("->") != 1:
                probs.err(o.where, f"what {w!r}: an edge pattern is edge:<from>-><to> (globs allowed)")
                continue
            a, b = body.split("->")
            fa, fb = glob_ids(a, sorted(node_ids)), glob_ids(b, sorted(node_ids))
            pages = [p for p in PAGE_IDS if p in {q for i in fa for q in byid[i].pages}
                     and p in {q for i in fb for q in byid[i].pages}]
            if not fa or not fb:
                probs.err(o.where, f"what {w!r}: no node matches {a if not fa else b!r}")
        else:
            hit = glob_ids(w, all_ids)
            o.drawn = bool(hit)
            pages = [p for p in PAGE_IDS if p in {q for i in hit for q in byid[i].pages}]
            if not hit and o.pages is None:
                probs.err(o.where, f"what {w!r} matches no id; give it pages if it is about something not drawn")
            if not hit:  # free text, not ids: the digit rule applies to it too
                check_text(w, o.where, "what", o, measures, probs)
        if o.pages is None and o.owner == "frontend":  # its entries are about the front-end page when they can be
            pages = [p for p in pages if p == "frontend"] or pages
        if o.pages is not None:
            for p in o.pages:
                if p not in PAGE_IDS:
                    probs.err(o.where, f"unknown page {p!r}")
            pages = [p for p in PAGE_IDS if p in o.pages]
        if not pages:
            probs.err(o.where, f"can't tell which page {w!r} belongs on: give it pages")
        o.pages = pages

    # evidence, checks, text
    claim_free_ok = {"group", "note"}
    for e in nodes + edges + flows + omitted + [s for f in flows for s in f.steps]:
        e.evidence = resolve_evidence(getattr(e, "ev_raw", []) or [], e.where, repo, probs)
        need = not (e.type == "node" and e.kind in claim_free_ok) and e.type != "flow"
        if need and not e.checks:
            probs.err(e.where, "lists no checks: every node, edge, step, invariant, finding and omitted entry needs "
                               "one "
                               "(only a group or note that makes no claim may have none)")
        if need and e.type != "omitted" and not e.evidence and not getattr(e, "ev_raw", None):
            probs.err(e.where, "lists no evidence")
        for c in e.checks:
            if c not in checks:
                probs.err(e.where, f"check {c} is not in any results file")
    for f in flows:  # a flow is backed by its steps (and its own checks, if any)
        f.all_checks = list(dict.fromkeys(f.checks + [c for s in f.steps for c in s.checks]))
        f.all_evidence = f.evidence + [ev for s in f.steps for ev in s.evidence]
    for e in nodes + edges + flows + omitted:
        if e.type == "flow":
            e.f_title = check_text(e.title, e.where, "title", _with_ev(e, e.all_evidence), measures, probs)
            e.f_trigger = check_text(e.trigger, e.where, "trigger", _with_ev(e, e.all_evidence), measures, probs)
            for s in e.steps:
                s.f_label = check_text(s.label or "", s.where, "label", s, measures, probs)
                if not s.label:
                    probs.err(s.where, "label must not be empty")
        elif e.type == "omitted":
            e.f_reason = check_text(e.reason, e.where, "reason", e, measures, probs)
        else:
            e.f_label = check_text(e.label, e.where, "label", e, measures, probs)
            e.f_detail = check_text(e.detail or "", e.where, "detail", e, measures, probs)
            if e.type == "node" and e.kind in claim_free_ok and not e.checks and e.measured:
                probs.err(e.where, "a group or note with no checks can't show a measurement")

    # freshness: nothing changed after the verifier that checks it ran
    for owner, (mt, f) in mtimes.items():
        ran = meta.get(owner, {}).get("ran_at")
        if ran and mt > ran.timestamp() + 2:
            probs.err(f, f"changed after the {owner} verifier ran ({ran.isoformat()}): run it again")
    for e in nodes + edges + omitted + [s for f in flows for s in f.steps]:
        owners = {checks[c]["owner"] for c in e.checks if c in checks}
        for ev in e.evidence:
            for o in owners:
                ran = meta.get(o, {}).get("ran_at")
                if ran and ev["mtime"] > ran.timestamp() + 2:
                    probs.err(e.where, f"evidence {ev['file']} changed after the {o} verifier ran: run it again")

    # every page is used
    for p in PAGE_IDS:
        if not any(p in e.pages for e in nodes + edges + flows):
            (probs.warn if draft else probs.err)(f"page {p}", "nothing on this page")
    return byid, nodes, edges, flows, omitted


def _with_ev(e, evidence):
    return El(evidence=evidence, measured=e.measured)


def parent_on(n, page, byid):
    here = [g for g in n.groups if g in byid and page in byid[g].pages]
    return byid[here[0]] if here else None


# ---------------------------------------------------------------- layout


def num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def load_layout(path, probs):
    data = load_json(path, probs) if Path(path).exists() else None
    if data is None:
        if not Path(path).exists():
            probs.err(rel(path), "layout file not found")
        return {}
    pages = data.get("pages")
    if not isinstance(pages, dict):
        probs.err(rel(path), 'layout needs "pages": {page id: {element id: {x, y, w, h}}}')
        return {}
    for p in pages:
        if p not in PAGE_IDS:
            probs.err(rel(path), f"unknown page {p!r}")
    return pages


def flow_steps(f, w):
    """[(step, wrapped label lines, height)] for a frame w wide, and the least frame height that holds them."""
    spacing = (w - 24) / len(f.lanes)
    out = []
    for s in f.steps:
        dx = abs(f.lanes.index(s.src) - f.lanes.index(s.dst)) * spacing
        room = (spacing - 56 if dx == 0 else dx + spacing - 40) - 22  # 22 for the step's number
        lines, _ = wrap(s.f_label, 11, False, max(room, 60))
        out.append((s, lines, max(len(lines) * STEP_LINE, 18 if dx == 0 else 0) + STEP_PAD))
    return out, math.ceil(FRAME_HEAD + LANE_HEAD + 4 + sum(h for _, _, h in out) + 28)


def flow_min_size(f):
    w = max(190 * len(f.lanes), 360)
    return w, flow_steps(f, w)[1]


def shelf(sizes, x0, y0, max_w, gap=24):
    """Place boxes left to right, wrapping rows. sizes: [(id, w, h)] -> {id: (x, y)}, bottom."""
    pos, x, y, row = {}, x0, y0, 0
    for i, w, h in sizes:
        if x > x0 and x + w > x0 + max_w:
            x, y, row = x0, y + row + gap, 0
        pos[i] = (x, y)
        x, row = x + w + gap, max(row, h)
    return pos, y + row


def page_geometry(P, verts, kids, lay, probs, draft):
    """Relative geometry {id: [x, y, w, h]} for every vertex on page P (nodes, invariants, flows)."""
    geo, auto = {}, []
    for v in verts:
        ent = lay.get(v.id)
        if isinstance(ent, dict):
            unknown_keys(ent, VERTEX_LAYOUT_KEYS, f"layout {P} {v.id}", probs)
            if all(num(ent.get(k)) for k in "xywh") and ent["w"] > 0 and ent["h"] > 0:
                geo[v.id] = [ent["x"], ent["y"], ent["w"], ent["h"]]
                continue
            probs.err(f"layout {P} {v.id}", "needs numbers x, y, w, h (w and h above zero)")
        elif ent is not None:
            probs.err(f"layout {P} {v.id}", "must be an object {x, y, w, h}")
        else:
            (probs.warn if draft else probs.err)(f"layout {P}", f"no layout for {v.id}"
                                                 + (" (placed on the draft grid)" if draft else ""))
        auto.append(v)
    if not draft:
        return geo, []

    def size(v):
        if v.id in geo:
            return geo[v.id][2], geo[v.id][3]
        if v.type == "flow":
            return flow_min_size(v)
        ch = kids.get(v.id, [])
        if ch:
            sz = [(c.id, *size(c)) for c in ch]
            inner = max(max(w for _, w, _ in sz), int(math.ceil(math.sqrt(len(sz)))) * (max(w for _, w, _ in sz) + 24))
            _, bottom = shelf(sz, 16, band(v), inner)
            return inner + 32, bottom + 16
        w, h = DEFAULT_SIZE.get(v.kind, (180, 56))
        # rough text height: ~0.6 em per character, so a draft box usually holds its label
        lines = sum(math.ceil(len(t) * fs * 0.6 / (w - 24)) * fs * 1.25 for t, fs in
                    ((v.f_label, 13), (v.f_detail, 11), (" · ".join(v.checks) if v.kind in SECTION_KIND.values() else "", 10)) if t)
        return w, max(h, math.ceil(lines + 20))

    def band(v):  # room for a container's own label above its children
        return 36 if v.kind == "group" else 64

    def place_children(v):
        ch = kids.get(v.id, [])
        placed = [c for c in ch if c.id in geo]
        todo = [c for c in ch if c.id not in geo]
        if todo:
            w = geo[v.id][2]
            y0 = max([geo[c.id][1] + geo[c.id][3] + 24 for c in placed], default=band(v))
            pos, _ = shelf([(c.id, *size(c)) for c in todo], 16, y0, max(w - 32, 1), gap=40)
            for c in todo:
                geo[c.id] = [pos[c.id][0], pos[c.id][1], *size(c)]
                auto_ids.append(c.id)
        for c in ch:
            place_children(c)

    auto_ids = []
    tops = [v for v in verts if v.id not in {c.id for cs in kids.values() for c in cs}]
    page_w = lay.get("_page", {}).get("w", 1600) if isinstance(lay.get("_page"), dict) else 1600
    placed_top = [v for v in tops if v.id in geo]
    y0 = max([geo[v.id][1] + geo[v.id][3] for v in placed_top], default=96) + 32
    todo = [v for v in tops if v.id not in geo]
    pos, _ = shelf([(v.id, *size(v)) for v in todo], 40, y0, page_w - 80 - LEGEND_W - 24, gap=48)
    for v in todo:
        geo[v.id] = [pos[v.id][0], pos[v.id][1], *size(v)]
        auto_ids.append(v.id)
    for v in tops:
        place_children(v)
    return geo, auto_ids


# ---------------------------------------------------------------- emitting


def san(s):
    return re.sub(r"[^A-Za-z0-9_.:/#-]", "_", s)


def human_time(t):
    return t.strftime("%Y-%m-%d %H:%M") + (" " + t.strftime("%z")[:3] + ":" + t.strftime("%z")[3:] if t.tzinfo else "")


class Page:
    def __init__(self, mxfile, P, w, h):
        self.P, self.w, self.h = P, w, h
        d = ET.SubElement(mxfile, "diagram", {"id": P, "name": PAGE_TITLE[P]})
        m = ET.SubElement(d, "mxGraphModel", {
            "dx": "0", "dy": "0", "grid": "1", "gridSize": "10", "guides": "1", "tooltips": "1", "connect": "1",
            "arrows": "1", "fold": "1", "page": "1", "pageScale": "1", "pageWidth": fnum(w), "pageHeight": fnum(h),
            "math": "0", "shadow": "0", "background": "#FFFFFF"})
        self.root = ET.SubElement(m, "root")
        ET.SubElement(self.root, "mxCell", {"id": f"{P}-0"})
        ET.SubElement(self.root, "mxCell", {"id": f"{P}-1", "parent": f"{P}-0"})
        self.layer, self.ids = f"{P}-1", set()

    def cid(self, s, probs):
        c = f"{self.P}.{san(s)}"
        if c in self.ids:
            probs.err(f"page {self.P}", f"two cells would get the id {c}")
        self.ids.add(c)
        return c

    def obj(self, cid, label, attrs, cell):
        o = ET.SubElement(self.root, "object", {"id": cid, "label": label, "placeholders": "1",
                                                **{k: v for k, v in attrs.items() if v is not None}})
        return ET.SubElement(o, "mxCell", cell)

    def vertex(self, cid, label, style, parent, x, y, w, h, attrs):
        c = self.obj(cid, label, attrs, {"style": merge_style(style), "vertex": "1", "parent": parent or self.layer})
        ET.SubElement(c, "mxGeometry", {"x": fnum(x), "y": fnum(y), "width": fnum(w), "height": fnum(h),
                                        "as": "geometry"})

    def edge(self, cid, label, style, parent, src, dst, attrs, points=(), spt=None, tpt=None, lpos=None, loff=None):
        cell = {"style": merge_style(style), "edge": "1", "parent": parent or self.layer}
        if src:
            cell["source"] = src
        if dst:
            cell["target"] = dst
        c = self.obj(cid, label, attrs, cell)
        g = ET.SubElement(c, "mxGeometry", {"relative": "1", "as": "geometry"})
        if lpos is not None:
            g.set("x", fnum(lpos))
        if spt:
            ET.SubElement(g, "mxPoint", {"x": fnum(spt[0]), "y": fnum(spt[1]), "as": "sourcePoint"})
        if tpt:
            ET.SubElement(g, "mxPoint", {"x": fnum(tpt[0]), "y": fnum(tpt[1]), "as": "targetPoint"})
        if points:
            arr = ET.SubElement(g, "Array", {"as": "points"})
            for x, y in points:
                ET.SubElement(arr, "mxPoint", {"x": fnum(x), "y": fnum(y)})
        if loff:
            ET.SubElement(g, "mxPoint", {"x": fnum(loff[0]), "y": fnum(loff[1]), "as": "offset"})


def tooltip(claim_id, kind, evidence, check_ids, checks, verified):
    t = [f"<b>{esc(claim_id)}</b> ({esc(kind)})", "<b>Evidence</b>"]
    for ev in evidence:
        a = ev["anchor"].replace("\n", " ⏎ ")
        t.append(f"{esc(ev['file'])}:{ev['line']} · <code>{esc(a[:90] + ('…' if len(a) > 90 else ''))}</code>")
    t.append("<b>Checks</b>")
    for c in check_ids:
        r = checks.get(c, {})
        obs = str(r.get("observed", ""))
        t.append(f"{'✓' if r.get('ok') else '✗'} {esc(c)} · {esc(str(r.get('method', '?')))} · "
                 f"{esc(str(r.get('how', ''))[:120])}" + (f" · observed: {esc(obs[:90])}" if obs else ""))
    if not check_ids:
        t.append("none: this box makes no claim")
    if verified:
        t.append(f"<i>Verified {esc(verified)}</i>")
    return "<br>".join(t)


def verified_for(check_ids, checks, meta):
    out = []
    for o in sorted({checks[c]["owner"] for c in check_ids if c in checks}):
        m = meta[o]
        out.append(f"{o} {m['commit']}{'+dirty' if m['dirty'] else ''} {m['ran_at'].isoformat() if m['ran_at'] else '?'}")
    return "; ".join(out)


def claim_attrs(e, kind, claim, check_ids, evidence, checks, meta, claim_id=None):
    cid = claim_id or e.id
    return {
        "claim_id": cid, "kind": kind, "claim": claim,
        "checks": ", ".join(check_ids),
        "evidence": ", ".join(f"{ev['file']}:{ev['line']}" for ev in evidence),
        "verified": verified_for(check_ids, checks, meta),
        "measured": ", ".join(f"{k}={v}" for k, v in sorted(e.measured.items())) or None,
        "tooltip": tooltip(cid, kind, evidence, check_ids, checks, verified_for(check_ids, checks, meta)),
    }


def node_label(e, checks):
    s = f"<b>{esc(e.f_label)}</b>"
    if e.f_detail:
        s += f"<br>{DETAIL_SPAN}{esc(e.f_detail)}</span>"
    if e.kind in SECTION_KIND.values():  # these show their checks on the page, not only in the tooltip
        ids = esc(" · ".join(e.checks))
        # A finding that rests only on static checks was read from the code, not made to happen: say so.
        ran = any(checks[c]["method"] != "static" for c in e.checks)
        how = "reproduced by" if ran else "read from the code by"
        s += (f"<br>{REPRO_SPAN}{esc(e.area)} · {how} {ids}</span>" if e.kind == "finding" else
              f"<br>{CHECK_SPAN}✓ {ids}</span>")
    return s


def node_style(kind, container):
    fill, stroke, shape, _ = KIND[kind]
    s = VERTEX_BASE + shape + f"fillColor={fill};strokeColor={stroke};strokeWidth=1;"
    if kind == "group":
        s += f"align=left;verticalAlign=top;spacingLeft=8;spacingTop=4;fontSize=11;fontColor={MUTED};"
    if container:
        s += "container=1;collapsible=0;recursiveResize=0;"
        if kind != "group":
            s += "verticalAlign=top;"
    return s


def build(args):
    probs = Problems()
    repo = Path(args.repo).resolve()
    els, mtimes = load_model(args.model_dir, probs)
    checks, measures, meta = load_results(args.results_dir, probs)
    byid, nodes, edges, flows, omitted = check_model(els, checks, measures, meta, mtimes, repo, probs, args.draft)
    lay_pages = load_layout(args.layout, probs)
    if probs.errors:
        return probs, None, None

    head = git_head(repo)
    for o, m in meta.items():
        if head and m["commit"] != head:
            probs.warn(m["file"], f"results are from commit {m['commit']}, the repo is at {head}")

    mxfile = ET.Element("mxfile", {"host": "tools/arch/build.py", "agent": "tools/arch/build.py",
                                   "modified": max((m["ran_at"] for m in meta.values() if m["ran_at"]),
                                                   default=dt.datetime.now().astimezone()).isoformat(),
                                   "version": "24.0.0", "type": "device", "compressed": "false"})
    emitted_layout = {}
    total_ok = sum(1 for c in checks.values() if c.get("ok") is True)
    for P in PAGE_IDS:
        lay = lay_pages.get(P, {}) if isinstance(lay_pages.get(P, {}), dict) else {}
        verts = [n for n in nodes if P in n.pages] + [f for f in flows if P in f.pages]
        pedges = [e for e in edges if P in e.pages]
        pomit = [o for o in omitted if P in o.pages]
        vids = {v.id for v in verts}
        for e in pedges:
            for end in (e.src, e.dst):
                if end not in vids:
                    probs.err(e.where, f"drawn on page {P} but its end {end} isn't on that page")
        kids, parent = {}, {}
        for v in verts:
            g = parent_on(v, P, byid) if v.type == "node" else None
            if g is not None:
                parent[v.id] = g.id
                kids.setdefault(g.id, []).append(v)
        # layout entries must name something drawn here
        for k in lay:
            if k.startswith("_"):
                continue
            if k not in vids and k not in {e.id for e in pedges}:
                (probs.warn if args.draft else probs.err)(f"layout {P}", f"entry {k!r} names nothing the model "
                                                                         f"draws on this page (stale?)")
        pg = lay.get("_page")
        if not (isinstance(pg, dict) and num(pg.get("w")) and num(pg.get("h"))):
            (probs.warn if args.draft else probs.err)(f"layout {P}", '"_page": {"w", "h"} is missing')
            pg = {"w": 1600, "h": 1000}
        geo, auto_ids = page_geometry(P, verts, kids, lay, probs, args.draft)
        if probs.errors:
            continue

        def absolute(i):
            x, y = geo[i][0], geo[i][1]
            p = parent.get(i)
            while p:
                x, y, p = x + geo[p][0], y + geo[p][1], parent.get(p)
            return x, y

        W, H = pg["w"], pg["h"]
        if args.draft:  # grow the page to fit the draft
            right = max([absolute(v.id)[0] + geo[v.id][2] for v in verts], default=0)
            bottom = max([absolute(v.id)[1] + geo[v.id][3] for v in verts], default=0)
            W, H = max(W, right + 40 + LEGEND_W + 24 if auto_ids else W), max(H, bottom + 40 + 24 * (len(pomit) + 2))
        page = Page(mxfile, P, W, H)
        cell_of = {}

        # vertices, parents first
        order, seen = [], set()

        def visit(v):
            if v.id in seen:
                return
            seen.add(v.id)
            order.append(v)
            for c in kids.get(v.id, []):
                visit(c)

        for v in sorted(verts, key=lambda v: (v.id in parent, 0)):
            if v.id not in parent:
                visit(v)
        for v in order:
            cell_of[v.id] = page.cid(v.id, probs)
        page_checks = set()
        for v in order:
            x, y, w, h = geo[v.id]
            par = cell_of.get(parent.get(v.id))
            if v.type == "flow":
                emit_flow(page, v, cell_of[v.id], x, y, w, h, par, byid, checks, meta, probs, page_checks)
                continue
            claim = v.f_label + (f": {v.f_detail}" if v.f_detail else "")
            attrs = claim_attrs(v, v.kind, claim, v.checks, v.evidence, checks, meta)
            if not v.checks:
                attrs["claim_free"] = "1"
            page.vertex(cell_of[v.id], node_label(v, checks), node_style(v.kind, v.id in kids), par, x, y, w, h, attrs)
            page_checks.update(v.checks)

        # edges: routed by layout.json ("via"), or left to draw.io
        rects = {v.id: (*absolute(v.id), geo[v.id][2], geo[v.id][3]) for v in verts}
        routes = route_edges(P, pedges, lay, rects, probs)
        for e in pedges:
            ent = lay.get(e.id) or {}
            if not isinstance(ent, dict):
                continue  # already reported
            unknown_keys(ent, EDGE_LAYOUT_KEYS, f"layout {P} {e.id}", probs)
            r = routes[e.id]
            style = EDGE_BASE + ("edgeStyle=orthogonalEdgeStyle;rounded=0;orthogonalLoop=1;jettySize=auto;"
                                 "jumpStyle=arc;jumpSize=7;") + EDGE_STYLE[e.kind][0]
            for side in ("exit", "entry"):
                if r[side]:
                    style += f"{side}X={r[side][0]:.4g};{side}Y={r[side][1]:.4g};{side}Dx=0;{side}Dy=0;"
            claim = f"{byid[e.src].f_label} → {byid[e.dst].f_label} ({e.kind})" + (f": {e.f_label}" if e.f_label else "")
            attrs = claim_attrs(e, e.kind, claim, e.checks, e.evidence, checks, meta)
            page.edge(page.cid(e.id, probs), r["label"], style, None, cell_of[e.src], cell_of[e.dst], attrs,
                      points=r["points"], lpos=r["lpos"], loff=ent.get("label_offset"))
            page_checks.update(e.checks)

        # omitted footnotes, title, legend, footer
        notes = lay.get("_notes", {}) if isinstance(lay.get("_notes"), dict) else {}
        nw = notes.get("w", W - 80)
        rows = []
        for o in sorted(pomit, key=lambda o: o.what):
            # an id that is drawn isn't left out: the entry explains why it has no arrow
            text = f"{'About' if getattr(o, 'drawn', False) else 'Left out'}: {o.what} — {o.f_reason}"
            lines = max(1, math.ceil(len(text) * 5.8 / max(nw - 12, 1)))
            rows.append((o, text, 6 + 14 * lines))
        ny = notes.get("y", H - 40 - sum(r[2] for r in rows) - 4 * len(rows))
        for i, (o, text, rh) in enumerate(rows):
            attrs = claim_attrs(o, "omitted", text, o.checks, o.evidence, checks, meta, claim_id=f"omitted:{o.what}")
            page.vertex(page.cid(f"_omitted.{i}", probs), esc(text),
                        TEXT + f"text;align=left;verticalAlign=top;fontSize=10;fontStyle=2;fontColor={MUTED};"
                               "spacingLeft=6;spacingTop=2;", None, notes.get("x", 40), ny, nw, rh, attrs)
            ny += rh + 4
            page_checks.update(o.checks)
        emit_decor(page, P, lay, verts, pedges, byid, page_checks, checks, meta, total_ok, probs)
        if args.emit_layout:
            out = {"_page": {"w": W, "h": H}}
            out.update({k: v for k, v in lay.items() if k.startswith("_") and k != "_page"})
            for v in verts:
                out[v.id] = dict(zip("xywh", (round(c) for c in geo[v.id])))
            out.update({e.id: lay[e.id] for e in pedges if e.id in lay})
            emitted_layout[P] = out
    return probs, mxfile, emitted_layout


def side_point(v):
    """A port: "R", "R@0.3" (0.3 of the way down or along that side), or [fx, fy]."""
    if isinstance(v, str):
        side, _, f = v.partition("@")
        try:
            f = float(f) if f else 0.5
        except ValueError:
            return None
        return {"L": (0, f), "R": (1, f), "T": (f, 0), "B": (f, 1)}.get(side) if 0 <= f <= 1 else None
    if isinstance(v, list) and len(v) == 2 and all(num(c) and 0 <= c <= 1 for c in v):
        return v
    return None


def route_edges(P, pedges, lay, rects, probs):
    """{edge id: {exit, entry, points, label, lpos}} for one page.

    With "via" (layout.json), the route is exact: leave by the side "exit" names, turn at each coordinate in
    "via" in turn (x first when leaving by L or R, y first when leaving by T or B), and enter by "entry".
    Ports on a side are spread evenly, ordered by where the other end is, unless given as "R@0.3". "bundle" says
    which end is shared. "target" (the default): each edge has its own exit port, and edges of one kind with the
    same last turn arrive as one line. "source": one exit port, one trunk, and an entry port each. "none": neither.
    The label sits on the first segment ("target"), or the last ("source"), or on segment "label_seg".
    """
    out, routed, groups = {}, [], {}
    for e in pedges:
        ent = lay.get(e.id) or {}
        where = f"layout {P} {e.id}"
        if not isinstance(ent, dict):
            probs.err(where, "must be an object")
            ent = {}
        text = e.f_label if ent.get("label", True) else ""
        lines = wrap(text, 11, False, ent.get("label_w", 170))[0] if text else []
        r = out[e.id] = {"points": [], "label": "<br>".join(esc(ln) for ln in lines), "lpos": ent.get("label_pos"),
                         "exit": None, "entry": None}
        for side in ("exit", "entry"):
            if side in ent:
                r[side] = side_point(ent[side])
                if r[side] is None:
                    probs.err(where, f'{side} must be L, R, T, B, "R@0.3" or [fx, fy]')
        groups.setdefault(tuple(sorted((e.src, e.dst))), []).append(e)
        pts = ent.get("points", [])
        if not (isinstance(pts, list) and all(isinstance(p, list) and len(p) == 2 and all(num(c) for c in p)
                                              for p in pts)):
            probs.err(where, "points must be [[x, y], ...]")
        else:
            r["points"] = [tuple(p) for p in pts]
        if "via" in ent:
            via = ent["via"]
            if pts or not isinstance(via, list) or not all(num(c) for c in via) or not all(
                    isinstance(ent.get(k), str) for k in ("exit", "entry")) or not (r["exit"] and r["entry"]):
                probs.err(where, '"via" is a list of numbers and needs "exit" and "entry" sides (and no "points")')
                continue
            if ent.get("bundle", "target") not in ("target", "source", "none"):
                probs.err(where, '"bundle" must be target, source or none')
            routed.append((e, ent, via, r, text, lines))

    def axis(side):
        return "H" if side[0] in "LR" else "V"

    def centre(i, ax):
        x, y, w, h = rects[i]
        return y + h / 2 if ax == "H" else x + w / 2

    # ports: group the edges that share one, then spread the groups along the side
    sides = {}
    for e, ent, via, r, _, _ in routed:
        b = ent.get("bundle", "target")
        for end, node, other, shared, turn in (("exit", e.src, e.dst, b == "source", via[:1]),
                                               ("entry", e.dst, e.src, b == "target", via[-1:])):
            side = ent[end]
            key = (end, e.kind, *turn) if shared and turn else (end, e.id)
            g = sides.setdefault((node, side[0]), {}).setdefault(key, {"fixed": None, "at": [], "users": []})
            if "@" in side:
                g["fixed"] = r[end]
            g["at"].append(centre(other, axis(side)))
            g["users"].append((r, end))
    for (node, side), gs in sides.items():
        free = sorted((g for g in gs.values() if g["fixed"] is None), key=lambda g: sum(g["at"]) / len(g["at"]))
        for i, g in enumerate(free):
            g["fixed"] = side_point(f"{side}@{(i + 1) / (len(free) + 1)}")
        for g in gs.values():
            for r, end in g["users"]:
                r[end] = g["fixed"]
    for e, ent, via, r, text, lines in routed:
        (sx, sy, sw, sh), (tx, ty, tw, th) = rects[e.src], rects[e.dst]
        ax, bx = axis(ent["exit"]), axis(ent["entry"])
        if not via and ax == bx:  # a straight line: both ports at the middle of the shared range
            lo, hi = (max(sy, ty), min(sy + sh, ty + th)) if ax == "H" else (max(sx, tx), min(sx + sw, tx + tw))
            c = (lo + hi) / 2
            for end, (o, d) in (("exit", (sy, sh) if ax == "H" else (sx, sw)),
                                ("entry", (ty, th) if ax == "H" else (tx, tw))):
                if "@" in ent[end]:
                    c = o + d * r[end][1 if ax == "H" else 0]
            if hi <= lo or not lo <= c <= hi:
                probs.err(f"layout {P} {e.id}", "can't be a straight line: the boxes don't face each other there")
                continue
            r["exit"] = side_point(f"{ent['exit'][0]}@{(c - sy) / sh if ax == 'H' else (c - sx) / sw}")
            r["entry"] = side_point(f"{ent['entry'][0]}@{(c - ty) / th if ax == 'H' else (c - tx) / tw}")
        p = (sx + sw * r["exit"][0], sy + sh * r["exit"][1])
        q = (tx + tw * r["entry"][0], ty + th * r["entry"][1])
        path, cur = [p], ax
        for c in via:
            path.append((c, path[-1][1]) if cur == "H" else (path[-1][0], c))
            cur = "V" if cur == "H" else "H"
        if cur != bx:
            path.append((path[-1][0], q[1]) if cur == "V" else (q[0], path[-1][1]))
        elif via:
            probs.err(f"layout {P} {e.id}", f"{len(via)} turns can't lead from {ent['exit']} to {ent['entry']}")
            continue
        path.append(q)
        r["points"] = [(round(a, 2), round(b, 2)) for a, b in path[1:-1]]
        if not text or "label_pos" in ent:
            continue
        k = ent.get("label_seg", -1 if ent.get("bundle") == "source" else 0)
        lens = [math.dist(a, b) for a, b in zip(path, path[1:])]
        if not isinstance(k, int) or not -len(lens) <= k < len(lens):
            probs.err(f"layout {P} {e.id}", f"label_seg must name one of its {len(lens)} segments")
            continue
        k %= len(lens)
        a, b = path[k], path[k + 1]
        half = (max(text_w(ln, 11) for ln in lines) if a[1] == b[1] else 13 * len(lines)) / 2
        at = (half + 7 if k == 0 and len(lens) > 1 else lens[k] - half - 14 if k == len(lens) - 1 and k else lens[k] / 2)
        r["lpos"] = round(2 * (sum(lens[:k]) + at) / sum(lens) - 1, 4)

    # parallel edges draw.io routes by itself get distinct ports on facing sides
    for (a_id, b_id), es in groups.items():
        free = [e for e in es if out[e.id]["exit"] is None and out[e.id]["entry"] is None]
        if len(es) < 2 or not free or a_id not in rects or b_id not in rects:
            continue
        (ax, ay, aw, _), (bx, by, bw, _) = rects[a_id], rects[b_id]
        horizontal = ax + aw <= bx or bx + bw <= ax
        for i, e in enumerate(free):
            f = (i + 1) / (len(free) + 1)
            if horizontal:
                pa, pb = (1 if ax < bx else 0, f), (0 if ax < bx else 1, f)
            else:
                pa, pb = (f, 1 if ay < by else 0), (f, 0 if ay < by else 1)
            out[e.id]["exit"], out[e.id]["entry"] = (pa, pb) if e.src == a_id else (pb, pa)
    return out


def emit_flow(page, f, fid, x, y, w, h, parent, byid, checks, meta, probs, page_checks):
    label = f"<b>{esc(f.f_title)}</b>" + (f"<br>{DETAIL_SPAN}Trigger: {esc(f.f_trigger)}</span>" if f.f_trigger else "")
    claim = f.f_title + (f". Trigger: {f.f_trigger}" if f.f_trigger else "")
    attrs = claim_attrs(f, "flow", claim, f.all_checks, f.all_evidence, checks, meta)
    style = VERTEX_BASE + ("rounded=0;fillColor=none;strokeColor=#9CA3AF;align=left;verticalAlign=top;fontSize=14;"
                           "spacingLeft=12;spacingTop=8;container=1;collapsible=0;recursiveResize=0;")
    page.vertex(fid, label, style, parent, x, y, w, h, attrs)
    page_checks.update(f.all_checks)
    n = len(f.lanes)
    pad = 12
    spacing = (w - 2 * pad) / n
    lw = min(spacing - 16, 190)
    lane_top = FRAME_HEAD
    lane_h = h - lane_top - pad
    steps, need = flow_steps(f, w)
    if h < need:
        probs.err(f"layout {page.P} {f.id}", f"frame too short for {len(f.steps)} steps: needs h of at least {need}")
        return
    extra = min(14, (h - need) / len(steps))
    lane_cell, cx = {}, {}
    for i, lane in enumerate(f.lanes):
        node = byid[lane]
        lx = pad + i * spacing + (spacing - lw) / 2
        cx[lane] = lx + lw / 2
        fill, stroke, _, _ = KIND[node.kind]
        style = (TEXT + f"shape=umlLifeline;perimeter=lifelinePerimeter;container=0;collapsible=0;recursiveResize=0;"
                 f"outlineConnect=0;size={LANE_HEAD};fillColor={fill if fill != 'none' else '#FFFFFF'};"
                 f"strokeColor={stroke};fontSize=12;fontStyle=1;fontColor={INK};spacingLeft=4;spacingRight=4;")
        lc = page.cid(f"{f.id}.lane.{lane}", probs)
        lane_cell[lane] = (lc, lx, lane_top, lw, lane_h)
        attrs = claim_attrs(node, node.kind, f"{node.f_label} takes part in {f.f_title}", node.checks, node.evidence,
                            checks, meta, claim_id=f"{f.id}/lane:{lane}")
        attrs.update(flow=f.id, measured=None)  # a lane shows only the node's label, not its measurements
        page.vertex(lc, esc(node.f_label), style, fid, lx, lane_top, lw, lane_h, attrs)
        page_checks.update(node.checks)
    yk = lane_top + LANE_HEAD + 4
    for s, lines, height in steps:
        yk += extra + (height if s.src != s.dst else STEP_PAD)
        a, b = lane_cell[s.src], lane_cell[s.dst]
        fy = (yk - a[2]) / a[4]
        style = EDGE_BASE + "edgeStyle=none;rounded=0;verticalAlign=bottom;spacingBottom=2;" + EDGE_STYLE[s.kind][0]
        style += f"exitX=0.5;exitY={fy:.5f};exitDx=0;exitDy=0;exitPerimeter=0;"
        pts = []
        if s.src == s.dst:
            y2 = yk + 18
            style += f"entryX=0.5;entryY={(y2 - a[2]) / a[4]:.5f};entryDx=0;entryDy=0;entryPerimeter=0;"
            style = style.replace("verticalAlign=bottom;spacingBottom=2;", "align=left;verticalAlign=middle;spacingLeft=4;")
            pts = [(cx[s.src] + 36, yk), (cx[s.src] + 36, y2)]
            adv = height - STEP_PAD
        else:
            style += f"entryX=0.5;entryY={fy:.5f};entryDx=0;entryDy=0;entryPerimeter=0;"
            adv = 0
        claim = f"{s.n}. {byid[s.src].f_label} → {byid[s.dst].f_label} ({s.kind}): {s.f_label}"
        attrs = claim_attrs(s, s.kind, claim, s.checks, s.evidence, checks, meta, claim_id=f"{f.id}#{s.n}")
        attrs.update({"flow": f.id, "step": str(s.n), "step_y": fnum(yk)})
        page.edge(page.cid(f"{f.id}.step.{s.n}", probs), f"<b>{s.n}</b>&nbsp; {'<br>'.join(map(esc, lines))}", style, fid, a[0],
                  b[0], attrs, points=pts)
        page_checks.update(s.checks)
        yk += adv


def emit_decor(page, P, lay, verts, pedges, byid, page_checks, checks, meta, total_ok, probs):
    W, H = page.w, page.h
    deco = {"decorative": "1"}
    t = lay.get("_title", {}) if isinstance(lay.get("_title"), dict) else {}
    page.vertex(page.cid("_title", probs),
                f'<b>Mnemosyne · {esc(PAGE_TITLE[P])}</b><br><span style="font-size:12px;color:{MUTED};">'
                "Every claim is backed by a passing check. Hover over a box or arrow to see its evidence and checks."
                "</span>",
                TEXT + f"text;align=left;verticalAlign=top;fontSize=20;fontColor={INK};spacingLeft=0;spacingTop=0;",
                None, t.get("x", 40), t.get("y", 24), t.get("w", W - 80 - LEGEND_W - 24), t.get("h", 56),
                dict(deco, role="title"))
    # findings: a heading per area; its words come from the model's `area`, so it can't claim anything else
    for area, at in (lay.get("_areas") or {}).items():
        if area not in AREAS or not all(num(at.get(k)) for k in "xyw"):
            probs.err(f"layout {P} _areas", f"{area!r} must be one of {AREAS}, at {{x, y, w}}")
            continue
        if area not in {getattr(v, "area", None) for v in verts}:
            continue  # nothing found there (any more): no heading over an empty column
        page.vertex(page.cid(f"_area.{area}", probs), esc(area.capitalize()),
                    TEXT + f"text;align=left;verticalAlign=middle;fontSize=14;fontStyle=1;fontColor={INK};spacingLeft=0;",
                    None, at["x"], at["y"], at["w"], 26, dict(deco, role="area"))
    # legend: kinds and edge kinds used on this page
    kinds = {v.kind for v in verts if v.type == "node"}
    ekinds = {e.kind for e in pedges}
    for f in verts:
        if f.type == "flow":
            kinds |= {byid[lane].kind for lane in f.lanes}
            ekinds |= {s.kind for s in f.steps}
    krows = [k for k in NODE_KINDS if k in kinds]
    erows = [k for k in EDGE_KINDS if k in ekinds]
    has_flow = any(v.type == "flow" for v in verts)
    n = len(krows) + len(erows) + (1 if has_flow else 0)
    lg = lay.get("_legend", {}) if isinstance(lay.get("_legend"), dict) else {}
    lw, lh = LEGEND_W, 30 + n * LEGEND_ROW + 8
    lx, ly = lg.get("x", W - 40 - lw), lg.get("y", 24)
    leg = page.cid("_legend", probs)
    page.vertex(leg, "<b>Legend</b>",
                TEXT + "rounded=0;fillColor=#FFFFFF;strokeColor=#D1D5DB;align=left;verticalAlign=top;fontSize=11;"
                       f"fontColor={INK};spacingLeft=10;spacingTop=6;container=1;collapsible=0;",
                None, lx, ly, lw, lh, dict(deco, role="legend"))
    y = 30
    txt = TEXT + f"text;align=left;verticalAlign=middle;fontSize=11;fontColor={INK2};spacingLeft=0;"
    for i, k in enumerate(krows):
        fill, stroke, shape, words = KIND[k]
        shape = shape.replace("size=5;", "size=3;").replace("size=10;", "size=5;")
        page.vertex(page.cid(f"_legend.k{i}", probs), "",
                    f"html=1;{shape}fillColor={fill};strokeColor={stroke};", leg, 10, y + 3, 28, 14,
                    dict(deco, role="legend-swatch"))
        page.vertex(page.cid(f"_legend.kt{i}", probs), f"<b>{k}</b>: {esc(words)}", txt, leg, 48, y, lw - 56,
                    LEGEND_ROW, dict(deco, role="legend-text"))
        y += LEGEND_ROW
    for i, k in enumerate(erows):
        page.edge(page.cid(f"_legend.e{i}", probs), "", EDGE_BASE + "edgeStyle=none;" + EDGE_STYLE[k][0], leg,
                  None, None, dict(deco, role="legend-line"), spt=(8, y + 10), tpt=(40, y + 10))
        page.vertex(page.cid(f"_legend.et{i}", probs), f"<b>{k}</b>: {esc(EDGE_STYLE[k][1])}", txt, leg, 48, y,
                    lw - 56, LEGEND_ROW, dict(deco, role="legend-text"))
        y += LEGEND_ROW
    if has_flow:
        page.vertex(page.cid("_legend.flow", probs), "flows: time runs down, steps numbered", txt, leg, 10, y,
                    lw - 18, LEGEND_ROW, dict(deco, role="legend-text"))
    # footer
    owners = sorted(meta)
    commits = {f"{meta[o]['commit']}{' with uncommitted changes' if meta[o]['dirty'] else ''}" for o in owners}
    when = max((meta[o]["ran_at"] for o in owners if meta[o]["ran_at"]), default=None)
    ok_here = sum(1 for c in page_checks if checks.get(c, {}).get("ok") is True)
    text = (f"Checked at commit {', '.join(sorted(commits))} · {human_time(when) if when else '?'} · "
            f"{ok_here} of {len(page_checks)} checks on this page passing · {total_ok} of {len(checks)} checks in all")
    ft = lay.get("_footer", {}) if isinstance(lay.get("_footer"), dict) else {}
    page.vertex(page.cid("_footer", probs), esc(text),
                TEXT + f"text;align=left;verticalAlign=middle;fontSize=10;fontColor={MUTED};spacingLeft=6;"
                       "strokeColor=none;",
                None, ft.get("x", 40), ft.get("y", H - 36), ft.get("w", W - 80), 22,
                dict(deco, role="footer", page_checks=str(len(page_checks)), page_checks_ok=str(ok_here),
                     checks_total=str(len(checks)), checks_ok=str(total_ok)))


def layout_json(data):
    """layout.json with one element per line, so a diff shows which box moved."""
    out = ["{"]
    top = [k for k in data if k != "pages"]
    for k in top:
        out.append(f"  {json.dumps(k)}: {json.dumps(data[k], ensure_ascii=False)},")
    out.append('  "pages": {')
    pages = list(data.get("pages", {}).items())
    for i, (p, ents) in enumerate(pages):
        out.append(f"    {json.dumps(p)}: {{")
        items = list(ents.items())
        for j, (k, v) in enumerate(items):
            out.append(f"      {json.dumps(k, ensure_ascii=False)}: {json.dumps(v, ensure_ascii=False)}"
                       + ("," if j < len(items) - 1 else ""))
        out.append("    }" + ("," if i < len(pages) - 1 else ""))
    out += ["  }", "}"]
    return "\n".join(out) + "\n"


def git_head(repo):
    try:
        return subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=10).stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--model-dir", default=REPO / "docs/architecture/model")
    ap.add_argument("--results-dir", default=REPO / "docs/architecture/results")
    ap.add_argument("--layout", default=REPO / "tools/arch/layout.json")
    ap.add_argument("--out", default=REPO / "docs/architecture/mnemosyne.drawio")
    ap.add_argument("--repo", default=REPO, help="where evidence paths are resolved (default: this repo)")
    ap.add_argument("--draft", action="store_true", help="auto-place boxes with no layout (warnings, not errors)")
    ap.add_argument("--emit-layout", help="write the layout actually used (with draft positions) to this file")
    args = ap.parse_args(argv)
    _files.clear()
    probs, mxfile, emitted = build(args)
    for w in probs.warnings:
        print(f"warning: {w}", file=sys.stderr)
    if probs.errors or mxfile is None:
        print(f"BUILD REFUSED: {len(probs.errors)} problem(s)", file=sys.stderr)
        for e in probs.errors:
            print(f"  - {e}", file=sys.stderr)
        return 1
    ET.indent(mxfile, space="  ")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(ET.tostring(mxfile, encoding="unicode") + "\n")
    if args.emit_layout:
        Path(args.emit_layout).write_text(layout_json({"pages": emitted}))
    n_cells = sum(1 for _ in mxfile.iter("object"))
    print(f"built {rel(out)}: {len(PAGE_IDS)} pages, {n_cells} cells"
          + (f" (DRAFT: {len(probs.warnings)} warnings)" if args.draft else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
