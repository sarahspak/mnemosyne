"""Check docs/architecture/model/backend.json against the code (ast) and a sandboxed server; write results.

    uv run python tools/arch/verify_backend.py [--work DIR] [--keep] [--static-only]

Writes docs/architecture/results/backend.json (checks + measurements, schema in docs/architecture/CONTRACT.md)
and exits non-zero if any check fails (the file is still written, so failures are visible).

  static   ast over bounce/*.py, run.sh, config.py and the shoebox CLI: modules, imports, routes and their
           handler modules, config paths, every read/write/exec call site and what path it resolves to, SQL
           table access, constants the diagram quotes; plus completeness of the model in both directions.
  runtime  tools/arch/sandbox.py: re-runs the run.sh steps on a copy of data/, starts a server on a free port,
           hits every route, checks the CLAP helper's process tree, the vault fixture byte for byte, the open
           stub's log, the bind address, traversal guards; ends with `down` and the T7 snapshot.
  measure  counts, startup step times, latencies (p50/p95), memory, sizes.

Privacy: nothing written here contains a bounce name, title, box name or vault text. Files are named by
their app id, the fixture box only as "the fixture box".
"""
import argparse
import ast
import datetime as dt
import hashlib
import http.client
import json
import os
import re
import shutil
import socket
import sqlite3
import statistics
import subprocess
import sys
import threading
import time
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox as sb  # noqa: E402

ROOT = sb.ROOT
BOUNCE = ROOT / "bounce"
MODEL = ROOT / "docs/architecture/model/backend.json"
FE_MODEL = ROOT / "docs/architecture/model/frontend.json"
# what validate.py writes itself doesn't make the checked code "uncommitted"
GENERATED = [":!docs/architecture/results", ":!docs/architecture/mnemosyne.drawio", ":!docs/architecture/VALIDATION.md"]
RESULTS = ROOT / "docs/architecture/results/backend.json"

CONFIG_NODE = {
    "DB": "store:data/archive.sqlite", "CACHE": "store:data/cache/", "CLAP_DIR": "store:data/clap/",
    "FP_DIR": "store:data/fingerprints/", "DECISIONS": "store:data/decisions.json",
    "STATE_FILE": "store:data/state.json", "DATA": "store:data/", "BASE": "store:data/",
    "SETTINGS": "store:data/settings.json", "HF_HOME": "store:models/hf/",
    "IGNORE": "store:ignore.txt", "WEB": "store:web/", "VAULT": "ext:vault", "BOXES": "ext:vault",
    "AUDIO_ROOT": "ext:t7-bounces", "ABLETON_ROOT": "ext:t7-ableton", "SHOEBOX_CLI": "ext:shoebox-cli",
}
ROW_KEY_NODE = {"path": "ext:t7-bounces", "ableton_als": "ext:t7-ableton"}
EXEC_NODE = {"ffmpeg": "ext:ffmpeg", "ffprobe": "ext:ffmpeg", "open": "ext:macos-open",
             "/usr/bin/python3": "ext:shoebox-cli", "sys.executable": "py:clap_helper", "osascript": "ext:folder-window"}
DATA_STORES = {v for k, v in CONFIG_NODE.items() if v.startswith("store:data/")}


# ================================================================ results

class Results:
    def __init__(self):
        self.checks, self.meas, self.t0 = [], {}, time.time()

    def check(self, cid, ok, method, how, expected, observed):
        assert cid.startswith("be:"), cid
        if any(c["id"] == cid for c in self.checks):
            raise RuntimeError(f"duplicate check id {cid}")
        self.checks.append({"id": cid, "ok": bool(ok), "method": method, "how": how,
                            "expected": expected, "observed": observed})
        mark = "ok  " if ok else "FAIL"
        print(f"{mark} {cid}: {json.dumps(observed, default=str)[:160]}", file=sys.stderr, flush=True)
        return bool(ok)

    def measure(self, mid, value, unit, how):
        assert mid.startswith("m:"), mid
        self.meas[mid] = {"value": value, "unit": unit, "how": how}

    def guard(self, cid, method, how, fn):
        """Run fn() -> (ok, expected, observed); an exception is a failed check, not a crash."""
        try:
            ok, exp, obs = fn()
        except Exception as e:  # noqa: BLE001
            ok, exp, obs = False, "no exception", f"{type(e).__name__}: {e}"[:300]
        return self.check(cid, ok, method, how, exp, obs)


R = Results()


def git(*a):
    try:
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, timeout=10).stdout.strip()
    except Exception:  # noqa: BLE001
        return ""


# ================================================================ the code, parsed

class Mod:
    def __init__(self, path):
        self.path = path
        self.name = path.stem
        self.src = path.read_text()
        self.tree = ast.parse(self.src)
        self.scope = sb.Scope(self.tree)
        self.lines = self.src.splitlines()


MODS = {p.stem: Mod(p) for p in sorted(BOUNCE.glob("*.py")) if p.stem != "__init__"}


def _xresolver(mod):
    """vault.box_dir(...) seen from server.py → the roots of what vault.box_dir returns."""
    def resolve(d):
        parts = d.split(".")
        if len(parts) != 2:
            return None
        target = {a: t for t, a in bounce_imports(mod) if a}.get(parts[0])
        if not target or target not in MODS or target == mod.name:
            return None
        other = MODS[target]
        out = set()
        for v, f in other.scope.func_returns(parts[1]):
            out |= other.scope.roots(v, f)
        return out
    return resolve


def bounce_imports(mod):
    """{(target module, alias)} for every import of another bounce module (anywhere in the file)."""
    out = set()
    for n in ast.walk(mod.tree):
        if isinstance(n, ast.ImportFrom) and n.level == 1:
            if n.module:                       # from .scan import connect
                out.add((n.module.split(".")[0], None))
            else:                              # from . import config, names / from . import links as lin
                for a in n.names:
                    out.add((a.name, a.asname or a.name))
        elif isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] == "bounce":
            for a in n.names:
                out.add((a.name if n.module == "bounce" else n.module.split(".")[1], a.asname or a.name))
        elif isinstance(n, ast.Import):
            for a in n.names:
                if a.name.startswith("bounce."):
                    out.add((a.name.split(".")[1], a.asname))
    return out


for _m in MODS.values():
    _m.scope.xresolver = _xresolver(_m)


def import_graph():
    return {(m.name, t) for m in MODS.values() for t, _ in bounce_imports(m) if t in MODS}


def attrs_used(mod, alias):
    return {n.attr for n in ast.walk(mod.tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == alias}


def names_from(mod, target):
    """Names a `from .target import x` brings in."""
    return {a.name for n in ast.walk(mod.tree) if isinstance(n, ast.ImportFrom) and n.level == 1
            and n.module == target for a in n.names}


def closure(start):
    g = import_graph()
    seen, todo = set(), [start]
    while todo:
        m = todo.pop()
        if m in seen:
            continue
        seen.add(m)
        todo += [b for a, b in g if a == m]
    return seen


def const_value(mod, name):
    for node in mod.tree.body:
        if not isinstance(node, ast.Assign):
            continue
        for t in node.targets:
            if isinstance(t, ast.Name) and t.id == name:
                return ast.literal_eval(node.value)
            if isinstance(t, ast.Tuple) and isinstance(node.value, ast.Tuple):     # SR, NFFT, HOP = 8000, 1024, 256
                for tt, vv in zip(t.elts, node.value.elts):
                    if isinstance(tt, ast.Name) and tt.id == name:
                        return ast.literal_eval(vv)
    raise KeyError(f"{mod.name}.{name}")


def line_of(mod, anchor):
    hits = [i + 1 for i, line in enumerate(mod.lines) if anchor in line]
    if len(hits) != 1:
        raise ValueError(f"anchor {anchor!r} occurs {len(hits)} times in {mod.name}.py")
    return hits[0]


def consts_on_line(mod, anchor):
    """Numeric constants (ast) on the one line containing `anchor`, left to right."""
    ln = line_of(mod, anchor)
    vals = [(n.col_offset, n.value) for n in ast.walk(mod.tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)) and not isinstance(n.value, bool)
            and n.lineno == ln]
    return [v for _, v in sorted(vals)]


# ---------------------------------------------------------------- routes (ast of Handler.api / .shoeboxes)

class RouteError(Exception):
    pass


def _route_sets():
    fam = MODS["families"]
    return {"GET_ROUTES": sorted(const_value(fam, "GET_ROUTES")), "POST_ROUTES": sorted(const_value(fam, "POST_ROUTES"))}


def _cond(node):
    """A branch condition → list of alternative constraint dicts."""
    if isinstance(node, ast.BoolOp):
        alts = [_cond(v) for v in node.values]
        if isinstance(node.op, ast.Or):
            return [a for alt in alts for a in alt]
        out = [{}]
        for alt in alts:
            out = [{**a, **b} for a in out for b in alt]
        return out
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not) and isinstance(node.operand, ast.Name) \
            and node.operand.id == "parts":
        return [{"nparts": 0}]
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left, op, right = node.left, node.ops[0], node.comparators[0]
        if isinstance(left, ast.Name) and left.id in ("head", "path", "method"):
            key = left.id
        elif isinstance(left, ast.Call) and dotted(left.func) == "len" and isinstance(left.args[0], ast.Name) \
                and left.args[0].id == "parts":
            key = "nparts"
        elif isinstance(left, ast.Subscript) and isinstance(left.value, ast.Name) and left.value.id == "parts" \
                and isinstance(left.slice, ast.Constant):
            key = f"part{left.slice.value}"
        elif isinstance(left, ast.Name) and left.id == "parts":
            key = "parts"
        else:
            raise RouteError(f"unknown condition at line {node.lineno}: {ast.unparse(node)}")
        if isinstance(op, ast.Eq):
            return [{key: ast.literal_eval(right)}]
        if isinstance(op, ast.In):
            if isinstance(right, ast.Attribute) and dotted(right) in ("families.GET_ROUTES", "families.POST_ROUTES"):
                vals = _route_sets()[right.attr]
            else:
                vals = ast.literal_eval(right)
            return [{key: v} for v in sorted(vals)]
    raise RouteError(f"unknown condition at line {node.lineno}: {ast.unparse(node)}")


dotted = sb.dotted


def _returns(stmts):
    return any(isinstance(n, ast.Return) for s in stmts for n in ast.walk(s))


def _handler_modules(stmts, srv):
    mods = set()
    for s in stmts:
        for n in ast.walk(s):
            if isinstance(n, ast.Call):
                d = dotted(n.func) or ""
                head = d.split(".")[0]
                if head in ("clap", "families", "vault", "library"):
                    mods.add(head)
                if d == "self.shoeboxes":
                    mods.add("vault")
    return mods or {"server"}


def _uses_part1(stmts):
    return any(isinstance(n, ast.Subscript) and isinstance(n.value, ast.Name) and n.value.id == "parts"
               and isinstance(n.slice, ast.Constant) and n.slice.value == 1 for s in stmts for n in ast.walk(s))


def enumerate_routes():
    """[{method, path, handler, any_method, line}] for every route Handler answers under /api/."""
    srv = MODS["server"]
    cls = next(n for n in srv.tree.body if isinstance(n, ast.ClassDef) and n.name == "Handler")
    meth = {f.name: f for f in cls.body if isinstance(f, ast.FunctionDef)}
    routes = []

    def add(method, path, handler, line, any_method=False):
        routes.append({"method": method, "path": "/api/" + path, "handler": handler, "line": line,
                       "any_method": any_method})

    for st in meth["api"].body:
        if not isinstance(st, ast.If) or not _returns(st.body) or "self.refusal(" in ast.unparse(st.test):
            continue
        if ast.unparse(st.test) == "head == 'library'":      # library.handle tests method and path itself
            h = next(f for f, _, _ in MODS["library"].scope.funcs["handle"])
            for sub in h.body:
                if isinstance(sub, ast.If):
                    for a2 in _cond(sub.test):
                        add(a2["method"], a2["path"], "library", st.lineno)
            continue
        for alt in _cond(st.test):
            handler = sorted(_handler_modules(st.body, srv))[0]
            if alt.get("head") == "shoeboxes":
                for sub in meth["shoeboxes"].body:
                    if not isinstance(sub, ast.If) or not _returns(sub.body):
                        continue
                    for a2 in _cond(sub.test):
                        if a2.get("nparts") == 0:
                            p = "shoeboxes"
                        elif "parts" in a2:
                            p = "/".join(["shoeboxes", *a2["parts"]])
                        elif a2.get("nparts") == 2 and "part1" in a2:
                            p = f"shoeboxes/<box>/{a2['part1']}"
                        else:
                            raise RouteError(f"shoebox route shape at line {sub.lineno}")
                        add(a2.get("method", "GET"), p, "vault", sub.lineno, "method" not in a2)
                continue
            if "path" in alt:
                p = alt["path"]
            elif "head" in alt:
                p = alt["head"] + ("/<id>" if alt.get("nparts") == 2 or (alt.get("nparts") != 1 and _uses_part1(st.body)) else "")
            else:
                raise RouteError(f"route without a path at line {st.lineno}")
            if "method" in alt:
                add(alt["method"], p, handler, st.lineno)
                continue
            # no method in the branch test: methods tested inside it, the rest answer any method (as GET)
            inner = [s for s in st.body if isinstance(s, ast.If) and _returns(s.body)]
            inner_methods = []
            for s in inner:
                try:
                    inner_methods += [a["method"] for a in _cond(s.test) if "method" in a]
                except RouteError:
                    pass
            for m in inner_methods:
                add(m, p, handler, st.lineno)
            add("GET", p, handler, st.lineno, any_method=True)
    return routes


def route_id(r):
    return f"api:{r['method']} {r['path']}"


# ---------------------------------------------------------------- io sites, resolved to model nodes

def _resolve_params(mod, site_roots, fn_name, depth=0):
    """param:X markers → the roots of the matching argument at every caller in the module (self.f or f)."""
    if depth > 4 or not any(r.startswith("param:") for r in site_roots):
        return site_roots
    out = {r for r in site_roots if not r.startswith("param:")}
    params = [r[6:] for r in site_roots if r.startswith("param:")]
    for fn, _, _ in mod.scope.funcs.get(fn_name, []):
        argnames = [a.arg for a in fn.args.args]
        if argnames and argnames[0] == "self":
            argnames = argnames[1:]
        for caller_name, defs in mod.scope.funcs.items():
            for cfn, _, _ in defs:
                for n in ast.walk(cfn):
                    if not isinstance(n, ast.Call):
                        continue
                    d = dotted(n.func) or ""
                    args = n.args
                    if d.endswith(".submit") and args and dotted(args[0]) == fn_name:
                        args = args[1:]            # ex.submit(f, a, b) calls f(a, b)
                    elif d not in (fn_name, "self." + fn_name):
                        continue
                    for p in params:
                        if p in argnames and argnames.index(p) < len(args):
                            rr = mod.scope.roots(args[argnames.index(p)], cfn)
                            out |= _resolve_params(mod, rr, caller_name, depth + 1)
                        for k in n.keywords:
                            if k.arg == p:
                                out |= _resolve_params(mod, mod.scope.roots(k.value, cfn), caller_name, depth + 1)
    return out


def _local_value_exprs(mod, fn, name, depth=0):
    """Every expression assigned to `name` inside fn (following name → name chains)."""
    out = []
    for f, loc, _ in mod.scope.funcs.get(fn.name, []):
        if f is fn:
            for v in loc.get(name, []):
                out.append(v)
                if isinstance(v, ast.Name) and depth < 5:
                    out += _local_value_exprs(mod, fn, v.id, depth + 1)
    return out


def nodes_of(roots, mod=None):
    out = set()
    for r in roots:
        if mod is not None and mod.name == "config" and r.startswith("mod:"):      # in config.py itself: DB, not config.DB
            r = "config." + r[4:]
        if r.startswith("config.") and r[7:] in CONFIG_NODE:
            out.add(CONFIG_NODE[r[7:]])
        elif r.startswith("key:") and r[4:] in ROW_KEY_NODE:
            out.add(ROW_KEY_NODE[r[4:]])
    return out


def most_specific(nodes):
    """A path under data/ resolves to its store, not to data/ itself (DB = DATA / ...)."""
    if len(nodes) > 1 and "store:data/" in nodes:
        nodes = nodes - {"store:data/"}
    return nodes


# Sites whose path the ast can't follow (it comes through a tuple index or the request), each with why.
ANNOTATIONS = {
    ("fingerprint", "decode", "exec-arg"): ("ext:t7-bounces",
        "ffmpeg -i path: path is r[1] of `SELECT id, path FROM files`, passed through ex.map(work, todo)"),
    ("links", "adopt_preview", "glob"): ("ext:t7-ableton",
        "globs *.als in the request's `projects`: the Ableton project folders the front end sends (files.ableton_project)"),
    ("config", "read_index", "exists"): ("store:data/archive.sqlite", "read_index(db): every caller passes an archive.sqlite"),
    ("config", "read_index", "sqlite3.connect"): ("store:data/archive.sqlite", "the same file, opened with mode=ro"),
    ("library", "status", "is_dir"): ("ext:t7-bounces", "a library's `folder` in settings.json: the chosen audio folder"),
    ("library", "check", "exists"): ("ext:t7-bounces", "the folder the user gave: is it there?"),
    ("library", "check", "is_dir"): ("ext:t7-bounces", "the folder the user gave: is it a folder?"),
    ("library", "_work", "is_dir"): ("ext:t7-bounces", "the folder being opened: is it still there after each step?"),
}
ANNOTATIONS[("scan", "build_row", "stat")] = ("ext:t7-bounces", "the paths main() gets from walk(config.AUDIO_ROOT)")
# Shared helpers whose path is whatever the caller passes: their call sites are counted instead (see io_table).
HELPERS = {("steps", "whole"), ("steps", "sweep")}


def io_table():
    """[{module, op, node, kind, fn, line}] for every read/write/exec site in bounce/ that resolves to a model node,
    plus [unresolved sites]. SQL goes through sql_access(); a sqlite3.connect site only says which file."""
    rows, unresolved = [], []

    def add(mod, op, node, s, kind=None, **extra):
        rows.append({"module": mod.name, "op": op, "node": node, "kind": kind or s["kind"], "fn": s["fn"],
                     "line": s["line"], **extra})

    for mod in MODS.values():
        for fn_name, defs in mod.scope.funcs.items():
            for fn, _, _ in defs:
                for n in ast.walk(fn):
                    if isinstance(n, ast.Call) and dotted(n.func) in ("whole", "sweep") and (mod.name, fn_name) not in HELPERS:
                        s = {"kind": dotted(n.func), "fn": fn_name, "line": n.lineno}
                        nodes = most_specific(nodes_of(_resolve_params(mod, mod.scope.roots(n.args[0], fn), fn_name), mod))
                        for node in nodes:
                            add(mod, "write", node, s)
                        if not nodes:
                            unresolved.append(f"{mod.name}.{fn_name}:{n.lineno} {s['kind']}")
        for s in sb.io_sites(mod.scope):
            if (mod.name, s["fn"]) in HELPERS:
                continue
            roots = _resolve_params(mod, s["roots"], s["fn"])
            nodes = most_specific(nodes_of(roots, mod))
            d = dotted(s["target"]) if isinstance(s["target"], ast.Attribute) else None
            if d and d.count(".") == 1 and d.split(".")[0] in MODS and d.split(".")[1] in MODS[d.split(".")[0]].scope.module:
                other = MODS[d.split(".")[0]]             # clap.WEIGHTS seen from another module
                nodes |= nodes_of(r for v in other.scope.module[d.split(".")[1]] for r in other.scope.roots(v))
            if (mod.name, s["fn"], s["kind"]) in ANNOTATIONS and s["op"] != "exec":
                nodes = set()                             # the annotation says it better than what was traced
            if mod.name == "migrate" and nodes == {"store:data/"}:      # BASE / "clap": the names are in MOVES
                names_ = {ast.literal_eval(e.elts[1].right) for e in mod.scope.module["MOVES"][0].elts}
                nodes = {n for n in DATA_STORES if n.removeprefix("store:data/").rstrip("/") in names_}
            if s["op"] == "exec" and "bounce.{module}" in ast.unparse(s["call"]):      # the job: one child per step in STEPS
                for step, _ in const_value(mod, "STEPS"):
                    add(mod, "exec", f"py:{step}", s, argv0="sys.executable")
                continue
            if s["op"] == "exec" and s["kind"] == "os.execv":                           # the server starts itself again
                if ast.unparse(s["call"]) != "os.execv(sys.executable, [sys.executable, '-m', 'bounce.server'])":
                    unresolved.append(f"{mod.name}.{s['fn']}:{s['line']} execv")
                continue
            if s["op"] == "exec":
                for a in _argv0(mod, s):
                    if a in EXEC_NODE:
                        add(mod, "exec", EXEC_NODE[a], s, argv0=a)
                    else:
                        unresolved.append(f"{mod.name}.{s['fn']}:{s['line']} exec {a}")
                # what the program reads/writes through its arguments (ffmpeg -i <original> <cache file>)
                argn = set()
                lists = [s["target"]] if not isinstance(s["target"], ast.Name) else \
                    _local_value_exprs(mod, s["fn_node"], s["target"].id)
                for t in lists:
                    for e in ast.walk(t):
                        if isinstance(e, (ast.Name, ast.Subscript, ast.Call)) and not isinstance(e, ast.Constant):
                            argn |= most_specific(nodes_of(_resolve_params(mod, mod.scope.roots(e, s["fn_node"]), s["fn"])))
                argn.discard("ext:shoebox-cli")
                for node in argn:
                    add(mod, "write" if node in DATA_STORES else "read", node, s, kind="exec-arg")
                key = (mod.name, s["fn"], "exec-arg")
                if not argn and EXEC_NODE.get((_argv0(mod, s) or [""])[0]) == "ext:ffmpeg":
                    if key in ANNOTATIONS:
                        add(mod, "read", ANNOTATIONS[key][0], s, kind="exec-arg", note=ANNOTATIONS[key][1])
                    else:
                        unresolved.append(f"{mod.name}.{s['fn']}:{s['line']} ffmpeg input")
                continue
            if s["op"] == "db":
                key = (mod.name, s["fn"], s["kind"])
                for node in nodes or ({ANNOTATIONS[key][0]} if key in ANNOTATIONS else ()):
                    add(mod, "db", node, s)
                continue
            if not nodes:
                key = (mod.name, s["fn"], s["kind"])
                if key in ANNOTATIONS:
                    add(mod, s["op"], ANNOTATIONS[key][0], s, note=ANNOTATIONS[key][1])
                else:
                    unresolved.append(f"{mod.name}.{s['fn']}:{s['line']} {s['op']} {s['kind']} roots={sorted(roots)}")
            if "ext:shoebox-cli" in nodes and s["kind"] == "is_file":     # "can it be run?" is part of running it
                continue
            for node in nodes:
                add(mod, s["op"], node, s)
        # model loads: from_pretrained reads HF_HOME (set to config.HF_HOME by embed.py, and by clap.py for the helper)
        for fn_name, defs in mod.scope.funcs.items():
            for n in (n for fn, _, _ in defs for n in ast.walk(fn)):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "from_pretrained":
                    rows.append({"module": mod.name, "op": "read", "node": "store:models/hf/", "kind": "from_pretrained",
                                 "fn": fn_name, "line": n.lineno})
    return rows, unresolved


def _argv0(mod, s):
    """The program an exec site runs: first list element, both arms of an if-expression."""
    out = []
    targets = [s["target"]]
    if isinstance(s["target"], ast.Name):
        targets = _local_value_exprs(mod, s["fn_node"], s["target"].id)
    for t in targets:
        arms = [t.body, t.orelse] if isinstance(t, ast.IfExp) else [t]
        for a in arms:
            if isinstance(a, ast.List) and a.elts:
                e = a.elts[0]
                if isinstance(e, ast.Constant) and str(e.value).startswith("-"):
                    continue          # cmd += ["--date", d]: an argument, not the program
                out.append(e.value if isinstance(e, ast.Constant) else dotted(e) or ast.unparse(e))
    return sorted(set(out))


# ---------------------------------------------------------------- SQL

SQL_READ = re.compile(r"\b(?:FROM|JOIN)\s+([a-z_]+)", re.I)
SQL_WRITE = re.compile(r"\b(?:INSERT(?:\s+OR\s+REPLACE)?\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE(?:\s+IF\s+NOT\s+EXISTS)?)\s+([a-z_]+)", re.I)


def _strings(tree):
    """String constants and f-string templates (placeholders as {}), with their enclosing function."""
    out = []
    for fn in [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.Module))]:
        body = fn.body
        for st in body:
            if isinstance(st, (ast.FunctionDef, ast.ClassDef)) and fn is not tree:
                continue
            for n in ast.walk(st):
                if isinstance(n, ast.Constant) and isinstance(n.value, str):
                    out.append((fn, n.value))
                elif isinstance(n, ast.JoinedStr):
                    out.append((fn, "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in n.values)))
    return out


def sql_access(tables, by_function=False):
    """{(module, table, op)}, or with by_function {(module, function, table, op)}, from SQL text in every module; f-string table names resolved to the tables named in
    the same function."""
    out = set()
    for mod in MODS.values():
        texts = _strings(mod.tree)
        if by_function:
            texts = [(fn, x) for fn, x in texts if isinstance(fn, ast.FunctionDef)]
        for fn, text in texts:
            if not re.search(r"\b(SELECT|INSERT|UPDATE|DELETE|CREATE TABLE)\b", text):
                continue
            here = {t for t in tables if isinstance(fn, ast.FunctionDef)
                    and any(isinstance(c, ast.Constant) and c.value == t for c in ast.walk(fn))}
            for rx, op in ((SQL_WRITE, "write"), (SQL_READ, "read")):
                scan_text = re.sub(r"DELETE\s+FROM", "DELETE", text, flags=re.I) if op == "read" else text
                for m in rx.finditer(scan_text):
                    t = m[1]
                    if t in tables:
                        out.add((mod.name, *([fn.name] if by_function else []), t, op))
                for m in re.finditer(r"(?:INTO|UPDATE|FROM)\s+\{\}", text) if op == "write" else []:
                    for t in here:
                        out.add((mod.name, *([fn.name] if by_function else []), t, "write"))
    return out


def schema_tables():
    """Tables and columns from scan.SCHEMA (the CREATE TABLE text in the code)."""
    text = const_value(MODS["scan"], "SCHEMA")
    out = {}
    for m in re.finditer(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\);", text, re.S):
        body = re.sub(r"--[^\n]*", "", m[2])
        cols = []
        for part in re.split(r",(?![^(]*\))", body):
            w = part.split()
            if w and w[0].upper() != "PRIMARY":
                cols.append(w[0])
        out[m[1]] = cols
    return out




def run_sh_stages():
    """[(module, stops run.sh if it fails, is the final exec)] in the order run.sh runs them."""
    out = []
    for line in (ROOT / "run.sh").read_text().splitlines():
        if line.lstrip().startswith("#"):
            continue
        for m in re.finditer(r"(exec\s+)?uv run python -m bounce\.(\w+)(\s*\|\|\s*exit 1)?", line):
            out.append((m[2], bool(m[3]), bool(m[1])))
    return out


def reach(entries):
    """{(module, function)} a process can get to from these (module, function) entries: every function named in a
    reached one (called, or handed to a pool or a thread), across modules; naming a class reaches its methods."""
    seen, todo = set(), list(entries)
    while todo:
        key = todo.pop()
        mod = MODS.get(key[0])
        if key in seen or mod is None or key[1] not in mod.scope.funcs:
            continue
        seen.add(key)
        alias = {a: m for m, a in bounce_imports(mod) if a}
        came = {n: m for m in MODS for n in names_from(mod, m)}
        classes = {c.name: [f.name for f in c.body if isinstance(f, ast.FunctionDef)] for c in mod.tree.body if isinstance(c, ast.ClassDef)}
        for fn, _, _ in mod.scope.funcs[key[1]]:
            for n in ast.walk(fn):
                if isinstance(n, ast.Name):
                    todo += [(mod.name, f) for f in classes.get(n.id, [n.id])]
                    if n.id in came:
                        todo.append((came[n.id], n.id))
                elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
                    if n.value.id == "self":
                        todo.append((mod.name, n.attr))
                    elif n.value.id in alias:
                        todo.append((alias[n.value.id], n.attr))
    return seen


# ================================================================ the model

OMIT_CONFIG_IMPORTS = "edge:py:*->py:config"
OMIT_STEPS_IMPORTS = "edge:py:*->py:steps"
OMIT_READ_IF_WRITE = "edge:*->store:*|table:*"          # rule: a read is left out when the same source writes it
OMIT_DATA_MKDIR = "edge:py:scan|py:library->store:data/"
OMIT_CONFIG_ROOT = "config.ROOT"
OMIT_CONTEXT_INREPO = "edge:proc:*->store:ignore.txt|store:web/"

EDGE_KINDS = {"import", "call", "http", "spawn", "ipc", "read", "write", "exec"}
NODE_KINDS = {"actor", "external", "process", "module", "endpoint", "store", "table", "group", "note", "invariant"}


class Model:
    def __init__(self, path=MODEL):
        self.raw = json.loads(path.read_text())
        self.nodes = {n["id"]: n for n in self.raw["nodes"]}
        self.edges = self.raw.get("edges", [])
        self.invariants = self.raw.get("invariants", [])
        self.findings = self.raw.get("findings", [])
        self.omitted = {o["what"]: o for o in self.raw.get("omitted", [])}
        self.fe = json.loads(FE_MODEL.read_text()) if FE_MODEL.exists() else None

    def elements(self):
        for n in self.raw["nodes"]:
            yield "node", n
        for e in self.edges:
            yield "edge", e
        for i in self.invariants:
            yield "invariant", i
        for f in self.findings:
            yield "finding", f
        for f in self.raw.get("flows", []):
            yield "flow", f
            for st in f.get("steps", []):
                yield "step", st
        for o in self.raw.get("omitted", []):
            yield "omitted", o

    def edge_set(self, frm_prefix, to_prefixes, kinds):
        return {(e["from"], e["kind"], e["to"]) for e in self.edges
                if e["from"].startswith(frm_prefix) and e["to"].startswith(to_prefixes) and e["kind"] in kinds}


def groups_of(n):
    """A node's groups: the model allows one id, or a list with one per page."""
    g = n.get("group") or []
    return [g] if isinstance(g, str) else g


def default_paths():
    """{NAME: path} for every Path in config.py, with no BOUNCE_* set but the library: the one at the top of data/,
    which is the one the sandbox copies and the diagram describes, whichever is in use now."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOUNCE_")} | {"PYTHONDONTWRITEBYTECODE": "1"}
    settings = sb.REAL_DATA / "settings.json"
    if settings.exists():
        env |= {"BOUNCE_LIBRARY": i for i, lib in json.loads(settings.read_text())["libraries"].items() if lib["dir"] == "."}
    out = subprocess.run([sys.executable, "-c", "import json, pathlib, bounce.config as c; print(json.dumps("
                          "{k: str(v) for k, v in vars(c).items() if k.isupper() and isinstance(v, pathlib.PurePath)}))"],
                         cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout
    return json.loads(out)


def _cover_reads(observed, drawn, rule_on, writes=None):
    """Observed (src, op, dst): a read is covered by a drawn read, or (if the omitted rule is in the model) by a
    write from the same source to the same target (writes: observed or drawn, passed in or found in the two sets)."""
    writes = set(writes or ()) | {(a, b) for a, op, b in observed | drawn if op == "write"}
    missing = set()
    for a, op, b in observed:
        if (a, op, b) in drawn:
            continue
        if op == "read" and rule_on and (a, b) in writes:
            continue
        missing.add((a, op, b))
    return missing


def static_checks(M):
    routes = enumerate_routes()
    R.measure("m:api.routes", len(routes), "routes", "ast of server.Handler.api/.shoeboxes + families.GET_ROUTES/POST_ROUTES")
    R.measure("m:modules.count", len(MODS), "modules", "bounce/*.py except __init__")

    # ---- modules
    py_nodes = {i[3:] for i in M.nodes if i.startswith("py:")}
    R.check("be:modules.complete", py_nodes == set(MODS), "static",
            "bounce/*.py (not __init__) vs py: nodes, both directions", sorted(MODS), sorted(py_nodes))

    # ---- imports
    def imports():
        obs = {(f"py:{a}", "import", f"py:{b}") for a, b in import_graph()}
        drawn = M.edge_set("py:", ("py:",), {"import"})
        omitted = {t for t in obs for what in (OMIT_CONFIG_IMPORTS, OMIT_STEPS_IMPORTS) if what in M.omitted and t[2] == what.split("->")[1]}
        bad_labels = []
        for e in M.edges:
            if e["kind"] != "import":
                continue
            src, dst = MODS[e["from"][3:]], e["to"][3:]
            alias = next((a for t, a in bounce_imports(src) if t == dst and a), dst)
            used = attrs_used(src, alias) | names_from(src, dst)
            for tok in re.findall(r"\b([A-Za-z_]\w*)(?:\(\)|\b)", e.get("label", "")):
                if (tok.isupper() or e["label"].count(tok + "()")) and tok not in used:
                    bad_labels.append(f"{e['id']}: {tok}")
        missing = sorted(obs - drawn - omitted)
        extra = sorted(drawn - obs)
        return (not missing and not extra and not bad_labels,
                "every import between bounce modules is drawn or omitted; every drawn import exists; names in labels are used",
                {"imports": len(obs), "drawn": len(drawn), "omitted": len(omitted), "missing": missing, "extra": extra,
                 "bad_labels": bad_labels})
    R.guard("be:imports.py", "static", "ast ImportFrom (level 1) in every bounce module vs import edges + omitted", imports)

    # ---- routes
    def routes_complete():
        obs = {route_id(r) for r in routes}
        drawn = {i for i in M.nodes if i.startswith("api:")}
        return (obs == drawn, sorted(obs), {"missing": sorted(obs - drawn), "extra": sorted(drawn - obs), "n": len(drawn)})
    R.guard("be:routes.complete", "static",
            "ast of Handler.api and .shoeboxes branch tests (families.GET_ROUTES/POST_ROUTES resolved) vs api: nodes", routes_complete)

    def routes_handlers():
        grp_mod = {e["from"]: e["to"][3:] for e in M.edges if e["from"].startswith("grp:backend.routes") and e["kind"] == "call"}
        bad = []
        for r in routes:
            n = M.nodes.get(route_id(r))
            if not n:
                continue
            want = grp_mod.get(n.get("group"))
            if want != r["handler"]:
                bad.append(f"{route_id(r)}: code→{r['handler']}, model→{want}")
        # adopt-preview: families.handle hands it to links.adopt_preview
        fam = MODS["families"]
        h = next(f for f, _, _ in fam.scope.funcs["handle"])
        ap = [n for n in ast.walk(h) if isinstance(n, ast.If) and "adopt-preview" in ast.unparse(n.test)
              and any(dotted(c.func) == "lin.adopt_preview" for c in ast.walk(n) if isinstance(c, ast.Call))]
        any_method = sorted(route_id(r) for r in routes if r["any_method"])
        return (not bad and bool(ap), "each route's group edge points at the module its branch calls",
                {"mismatch": bad, "adopt_preview_via_links": bool(ap), "groups": grp_mod,
                 "answer_any_method": any_method})
    R.guard("be:routes.handlers", "static", "ast: module called in each route branch (families/clap/vault, else server)", routes_handlers)

    # ---- config paths
    def config_paths():
        cfg = MODS["config"]
        paths = default_paths()
        envs = {}
        for node in cfg.tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
                envs[node.targets[0].id] = sorted(r[4:] for r in cfg.scope.roots(node.value) if r.startswith("env:"))
        covered, missing = {}, []
        for attr in paths:
            hits = [nid for nid, n in M.nodes.items() if nid.startswith(("store:", "ext:")) and any(
                ev["file"] == "bounce/config.py" and re.match(rf"(?:\w+, )*{attr}(?:, \w+)* = ", ev["anchor"]) for ev in n.get("evidence", []))]
            if hits:
                covered[attr] = hits
            elif not (attr == "ROOT" and OMIT_CONFIG_ROOT in M.omitted):
                missing.append(attr)
        wrong = [f"{a}: {h}" for a, h in covered.items() if CONFIG_NODE.get(a) not in h]
        R.measure("m:config.paths", len(paths), "paths", "Path-valued UPPERCASE names in bounce/config.py")
        R.measure("m:t7.volume", Path(paths["AUDIO_ROOT"]).parts[2], "volume", "the volume holding the archive's audio folder (first 3 parts of its path)")
        return (not missing and not wrong, "every Path in config.py is a store:/ext: node (evidence on its line)",
                {"paths": sorted(paths), "missing": missing, "wrong_node": wrong,
                 "env_overrides": {k: v for k, v in envs.items() if v}})
    R.guard("be:config.paths", "static", "import bounce.config (no BOUNCE_* env) for Path values; ast for env names; model evidence", config_paths)

    # ---- trust boundaries on the context page
    def boundaries():
        P = {k: Path(v) for k, v in default_paths().items()}
        t7 = Path(*P["AUDIO_ROOT"].parts[:3])
        dev = lambda p: os.stat(p).st_dev  # noqa: E731

        def where(p):
            p = Path(p).resolve()
            return ("t7" if dev(p) == dev(t7) else "repo" if p.is_relative_to(ROOT) else
                    "vault" if p.is_relative_to(P["VAULT"].resolve()) else "mac")
        at = {"proc:run.sh": [ROOT / "run.sh"], "proc:server": [MODS["server"].path], "proc:clap-helper": [MODS["clap_helper"].path],
              "store:data/": [P["DATA"]], "store:models/hf/": [P["HF_HOME"]], "ext:vault": [P["VAULT"], P["BOXES"]],
              "ext:shoebox-cli": [P["SHOEBOX_CLI"]], "ext:ffmpeg": [shutil.which("ffmpeg"), shutil.which("ffprobe")],
              "ext:macos-open": [shutil.which("open")], "ext:folder-window": [shutil.which("osascript")], "ext:t7-bounces": [P["AUDIO_ROOT"]], "ext:t7-ableton": [P["ABLETON_ROOT"]]}
        found = {i: sorted({where(p) for p in ps}) for i, ps in at.items()}
        found["ext:browser"] = ["mac"]        # no path: the server only answers this Mac (be:rt.bind-loopback)
        drawn = {n["id"]: [g.removeprefix("grp:context.") for g in groups_of(n) if g.startswith("grp:context.")]
                 for n in M.raw["nodes"] if "context" in n["pages"] and n["kind"] not in ("group", "actor")}
        nest = {i: groups_of(n) for i, n in M.nodes.items() if i.startswith("grp:context.")}
        mount = {"t7_is_a_mount": os.path.ismount(t7), "t7_device_is_not_the_repos": dev(t7) != dev(ROOT),
                 "vault_and_cli_under_home": all(P[k].is_relative_to(Path.home()) for k in ("VAULT", "SHOEBOX_CLI")),
                 "vault_on_the_repos_device": dev(P["VAULT"]) == dev(ROOT)}
        nest_ok = nest == {"grp:context.mac": [], "grp:context.repo": ["grp:context.mac"], "grp:context.vault": ["grp:context.mac"],
                           "grp:context.t7": []}
        return drawn == found and all(mount.values()) and nest_ok, "each context node is drawn in the boundary its path is in", {
            "where": found, "differs": sorted(i for i in set(found) | set(drawn) if found.get(i) != drawn.get(i)), **mount, "nesting_ok": nest_ok}
    R.guard("be:context.boundaries", "static", "default config paths, the programs found on PATH and the repo's files, each resolved "
            "and placed by device id (stat) and parent folder; the browser by the loopback bind", boundaries)

    # ---- bind
    def bind():
        srv = MODS["server"]
        calls = [n for n in ast.walk(srv.tree) if isinstance(n, ast.Call) and dotted(n.func) == "ThreadingHTTPServer"]
        hosts = [ast.literal_eval(c.args[0].elts[0]) for c in calls]
        ports = [dotted(c.args[0].elts[1]) for c in calls]
        port_default = None
        for node in MODS["config"].tree.body:
            if isinstance(node, ast.Assign) and dotted(node.targets[0]) == "PORT":
                inner = node.value.args[0]
                port_default = int(ast.literal_eval(inner.args[1]))
        R.measure("m:server.bind_host", hosts[0] if hosts else None, "host", "ast: first element of ThreadingHTTPServer's address tuple")
        R.measure("m:config.port_default", port_default, "port", "ast: default of os.environ.get(\"BOUNCE_PORT\", ...) in config.py")
        return (hosts == ["127.0.0.1"] and ports == ["config.PORT"], ["127.0.0.1"], {"hosts": hosts, "ports": ports,
                                                                                     "default_port": port_default})
    R.guard("be:server.bind-loopback", "static", "ast: ThreadingHTTPServer((host, port), Handler) in server.main", bind)

    # ---- run.sh
    def runsh():
        st = run_sh_stages()
        order = [s[0] for s in st]
        for i, (m, _, _) in enumerate(st, 1):
            R.measure(f"m:runsh.order.{m}", i, "step", "position in run.sh")
        R.measure("m:runsh.stages", len(st), "steps", "uv run python -m bounce.* lines in run.sh")
        drawn = sorted((e["to"][3:], e.get("label", "")) for e in M.edges if e["from"] == "proc:run.sh" and e["to"].startswith("py:"))
        bad = [f"{m}: {lbl}" for m, lbl in drawn if f"{{m:runsh.order.{m}}}" not in lbl]
        stops = sorted(m for m, s, _ in st if s)
        text = re.sub(r"\s+", " ", (ROOT / "run.sh").read_text())
        guarded = ("if uv run python -m bounce.library; then uv run python -m bounce.scan && uv run python -m bounce.analyze && { "
                   "uv run python -m bounce.fingerprint uv run python -m bounce.embed } fi exec uv run") in text
        ok = (order == ["migrate", "library", "scan", "analyze", "fingerprint", "embed", "server"] and st[-1][2]
              and {m for m, _ in drawn} == set(order) and not bad and stops == ["migrate"] and guarded)
        return ok, "migrate; the steps only if bounce.library says there's a folder; exec server either way", {
            "order": order, "stop_on_failure": stops, "exec_last": st[-1][2] if st else None, "steps_behind_the_if": guarded, "bad_labels": bad}
    R.guard("be:runsh.stages", "static", "run.sh read as text: the order, the if around the steps, what stops it", runsh)

    # ---- CLAP helper: spawn + protocol
    def helper():
        clap, hp = MODS["clap"], MODS["clap_helper"]
        fn = next(f for f, _, _ in clap.scope.funcs["_embed_texts"])
        pop = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and dotted(n.func) == "subprocess.Popen"]
        kw = {k.arg: ast.unparse(k.value) for k in pop[0].keywords} if pop else {}
        argv = ast.unparse(pop[0].args[0]) if pop else ""
        helper_path = ast.unparse(clap.scope.module["HELPER"][0])
        writes = [ast.unparse(n) for n in ast.walk(fn) if isinstance(n, ast.Call) and dotted(n.func) == "p.stdin.write"]
        readlines = sum(1 for n in ast.walk(fn) if isinstance(n, ast.Call) and dotted(n.func) in ("p.stdout.readline",))
        locked = any(isinstance(n, ast.With) and "lock" in ast.unparse(n.items[0].context_expr) for n in ast.walk(fn))
        reads_stdin = any(isinstance(n, ast.For) and dotted(n.iter) == "sys.stdin" for n in ast.walk(hp.tree))
        ok = (argv == "[sys.executable, str(HELPER)]" and "clap_helper.py" in helper_path
              and kw.get("stdin") == "subprocess.PIPE" and kw.get("stdout") == "subprocess.PIPE"
              and any("'texts'" in w or '"texts"' in w for w in writes) and readlines >= 2 and locked and reads_stdin)
        return ok, "Popen([sys.executable, clap_helper.py], stdin/stdout pipes); one JSON line each way, under a lock", {
            "argv": argv, "helper": helper_path, "kwargs": kw, "writes": writes, "readline_calls": readlines,
            "lock": locked, "helper_reads_stdin_lines": reads_stdin}
    R.guard("be:clap.helper-spawn", "static", "ast of clap._embed_texts and clap_helper.main", helper)

    def offline():
        clap, emb = MODS["clap"], MODS["embed"]
        fn = next(f for f, _, _ in clap.scope.funcs["_embed_texts"])
        envd = next(n for n in ast.walk(fn) if isinstance(n, ast.Dict) and any(
            isinstance(k, ast.Constant) and k.value == "HF_HUB_OFFLINE" for k in n.keys))
        helper_env = {k.value: ast.unparse(v) for k, v in zip(envd.keys, envd.values) if isinstance(k, ast.Constant)}
        sd = {ast.literal_eval(n.args[0]): ast.unparse(n.args[1]) for n in emb.tree.body
              if isinstance(n, ast.Expr) and isinstance(n.value, ast.Call) and dotted(n.value.func) == "os.environ.setdefault"
              for n in [n.value]}
        ok = (helper_env.get("HF_HOME") == "str(config.HF_HOME)" and helper_env.get("HF_HUB_OFFLINE") == "'1'"
              and helper_env.get("TRANSFORMERS_OFFLINE") == "'1'" and sd.get("HF_HOME") == "str(config.HF_HOME)"
              and sd.get("HF_HUB_OFFLINE") == "'1'" and "TRANSFORMERS_OFFLINE" in sd)
        return ok, "HF_HOME=models/hf and offline flags for the helper (env) and embed (setdefault)", {
            "helper_env": helper_env, "embed_setdefault": sd,
            "note": "embed uses setdefault, so HF_HUB_OFFLINE=0 in the shell turns downloads back on (documented)"}
    R.guard("be:clap.offline-env", "static", "ast: env dict passed to the helper; module-level os.environ.setdefault in embed.py", offline)

    # ---- io: exec, writes, reads; tables
    rows, unresolved = io_table()
    tables = schema_tables()
    sql = sql_access(set(tables))

    def module_ops():
        obs = set()
        for r in rows:
            if r["op"] in ("read", "write") and not (r["kind"] == "exec-arg" and r.get("argv0") == "open"):
                obs.add((f"py:{r['module']}", r["op"], r["node"]))
        for mod, t, op in sql:
            obs.add((f"py:{mod}", op, "store:data/archive.sqlite"))
        return obs

    # exec-args of `open` are Finder/Live opening the file, drawn from ext:macos-open; drop them from module reads
    open_lines = {(r["module"], r["line"]) for r in rows if r.get("argv0") == "open"}
    rows = [r for r in rows if not (r["kind"] == "exec-arg" and (r["module"], r["line"]) in open_lines)]

    def execs():
        obs = {(f"py:{r['module']}", "exec", r["node"]) for r in rows if r["op"] == "exec"}
        drawn = {(a, "exec", b) for a, k, b in M.edge_set("py:", ("ext:", "py:"), {"exec", "spawn"})}
        return (obs == drawn and not unresolved, sorted(obs), {"missing": sorted(obs - drawn), "extra": sorted(drawn - obs),
                                                             "unresolved": unresolved})
    R.guard("be:subprocess.calls", "static", "ast: every subprocess.run/Popen in bounce/, program = first argv element", execs)

    obs_ops = module_ops()
    drawn_ops = M.edge_set("py:", ("store:", "ext:"), {"read", "write"})
    mkdir_omit = {(m, "write", "store:data/") for m in ("py:scan", "py:library")} if OMIT_DATA_MKDIR in M.omitted else set()

    def writes():
        obs = {t for t in obs_ops if t[1] == "write"} - mkdir_omit
        drawn = {t for t in drawn_ops if t[1] == "write"}
        return (obs == drawn and not unresolved, "module→store writes drawn = writes in code",
                {"observed": len(obs), "drawn": len(drawn), "missing": sorted(obs - drawn), "extra": sorted(drawn - obs)})
    R.guard("be:io.writes", "static", "ast: write calls (write_text, replace, mkdir, np.save*, shutil.move, open w/a, SQL "
            "INSERT/UPDATE/DELETE) with their path followed back to config.* (sandbox.Scope.roots)", writes)

    def reads():
        obs = {t for t in obs_ops if t[1] == "read"}
        drawn = {t for t in drawn_ops if t[1] == "read"}
        missing = _cover_reads(obs, drawn, OMIT_READ_IF_WRITE in M.omitted,
                               {(a, b) for a, op, b in obs_ops | drawn_ops if op == "write"} - {(a, b) for a, _, b in mkdir_omit})
        extra = drawn - obs
        return (not missing and not extra and not unresolved, "module→store reads drawn, or implied by a drawn write",
                {"observed": len(obs), "drawn": len(drawn), "missing": sorted(missing), "extra": sorted(extra),
                 "annotated": sorted({f"{k[0]}.{k[1]}: {v[1]}" for k, v in ANNOTATIONS.items()})})
    R.guard("be:io.reads", "static", "ast: read calls (read_text, np.load, open r, exists/stat/glob/iterdir, os.walk, "
            "SQL SELECT, ffmpeg -i <path>) followed back to config.* or row['path']", reads)

    def context():
        startup = {("config", f) for f in ("_current", "read_settings", "read_index", "find_library", "library_id")}    # at import
        procs = {"proc:run.sh": reach([(m, "main") for m, _, ex in run_sh_stages() if not ex]) | startup,
                 "proc:server": reach([("server", "main")]) | startup, "proc:clap-helper": reach([("clap_helper", "main")])}
        steps_too = reach([(m, "main") for m, _ in const_value(MODS["library"], "STEPS")])      # the server's job runs them
        procs["proc:server"] |= steps_too
        sites = {(r["module"], r["fn"], r["op"], r["node"]) for r in rows if r["op"] in ("read", "write", "exec")}
        sites |= {(m, f, op, "store:data/archive.sqlite") for m, f, _, op in sql_access(set(tables), by_function=True)}
        lift = set()
        for m, f, op, b in sites:
            for p, fns in procs.items():
                if (m, f) in fns and not (op == "exec" and b.startswith("py:") and b != "py:clap_helper"):
                    b2 = "store:data/" if b.startswith("store:data/") else b
                    lift.add((p, "spawn", "proc:clap-helper") if b2 == "py:clap_helper" else (p, op, b2))
        if OMIT_CONTEXT_INREPO in M.omitted:
            lift = {t for t in lift if t[2] not in ("store:ignore.txt", "store:web/")}
        drawn = {(e["from"], e["kind"], e["to"]) for e in M.edges if e["from"].startswith("proc:")
                 and e["kind"] in ("read", "write", "exec", "spawn") and not e["to"].startswith("py:")
                 and "context" in e.get("pages", [])}
        drawn_nonstage = {t for t in drawn if not (t[0] == "proc:run.sh" and t[2] == "proc:server")}
        missing = _cover_reads(lift, drawn_nonstage, OMIT_READ_IF_WRITE in M.omitted)
        extra = drawn_nonstage - lift
        return (not missing and not extra, "process-level edges = module edges lifted to the process that runs them", {
            "functions_reached": {k: len(v) for k, v in procs.items()}, "missing": sorted(missing), "extra": sorted(extra)})
    R.guard("be:context.lifted", "static", "read/write/exec sites grouped by the process that can reach their function "
            "(from each main(); the server also runs the steps as a job); data/* collapsed to data/", context)

    def sql_schema():
        drawn = {i[6:] for i in M.nodes if i.startswith("table:")}
        bad_cols = []
        for t, cols in tables.items():
            n = M.nodes.get(f"table:{t}")
            if not n:
                continue
            m = re.search(r"columns: (.*)$", n.get("detail", ""))
            got = [c.strip() for c in m[1].split("·")] if m else []
            if got != cols:
                bad_cols.append(t)
        return (set(tables) == drawn and not bad_cols, {t: len(c) for t, c in tables.items()},
                {"tables": sorted(tables), "drawn": sorted(drawn), "column_mismatch": bad_cols})
    R.guard("be:sql.schema", "static", "CREATE TABLE text in scan.SCHEMA (ast constant) vs table: nodes and their column lists", sql_schema)

    def sql_edges():
        obs = {(f"py:{m}", op, f"table:{t}") for m, t, op in sql}
        drawn = M.edge_set("py:", ("table:",), {"read", "write"})
        missing = _cover_reads(obs, drawn, OMIT_READ_IF_WRITE in M.omitted)
        return (not missing and not (drawn - obs), "module→table edges = SQL in the code",
                {"observed": sorted(obs), "missing": sorted(missing), "extra": sorted(drawn - obs)})
    R.guard("be:sql.access", "static", "SQL text in string constants and f-strings (ast): FROM/JOIN = read; INSERT/UPDATE/"
            "DELETE/CREATE = write; f-string table names resolved within the function", sql_edges)

    # ---- invariants (static halves)
    def no_t7_writes():
        bad = [r for r in rows if r["op"] == "write" and r["node"] in ("ext:t7-bounces", "ext:t7-ableton")]
        # ffmpeg: the original is always the -i input, never an output
        inputs = []
        for mod in MODS.values():
            for s in sb.io_sites(mod.scope):
                if s["op"] != "exec" or "ffmpeg" not in _argv0(mod, s):
                    continue
                lst = s["target"] if isinstance(s["target"], ast.List) else None
                if lst is None:
                    continue
                for i, e in enumerate(lst.elts):
                    nodes = nodes_of(_resolve_params(mod, mod.scope.roots(e, s["fn_node"]), s["fn"]))
                    if (mod.name, s["fn"], "exec-arg") in ANNOTATIONS and isinstance(e, ast.Name) and e.id == "path":
                        nodes = {"ext:t7-bounces"}
                    if nodes & {"ext:t7-bounces", "ext:t7-ableton"}:
                        prev = lst.elts[i - 1] if i else None
                        inputs.append({"site": f"{mod.name}.{s['fn']}:{s['line']}",
                                       "after_-i": isinstance(prev, ast.Constant) and prev.value == "-i"})
        ok = not bad and inputs and all(x["after_-i"] for x in inputs)
        return ok, "no write site resolves to the T7; ffmpeg reads originals only as -i input", {
            "t7_write_sites": [f"{r['module']}.{r['fn']}:{r['line']}" for r in bad], "ffmpeg_inputs": inputs}
    R.guard("be:inv.no-t7-write-sites", "static", "io table (ast) + ffmpeg argv lists", no_t7_writes)

    def vault_writes():
        w = sorted({f"{r['module']}.{r['fn']}" for r in rows if r["op"] == "write" and r["node"] == "ext:vault"})
        cli = sorted({f"{r['module']}.{r['fn']}" for r in rows if r["op"] == "exec" and r["node"] == "ext:shoebox-cli"})
        nb = next(f for f, _, _ in MODS["vault"].scope.funcs["new_box"])
        env_ok = any(isinstance(n, ast.Dict) and any(isinstance(k, ast.Constant) and k.value == "SHOEBOX_VAULT"
                     for k in n.keys) and "str(config.VAULT)" in ast.unparse(n) for n in ast.walk(nb))
        return (w == ["vault.append_to_section"] and cli == ["vault.new_box"] and env_ok,
                {"writes": ["vault.append_to_section"], "cli": ["vault.new_box"]},
                {"writes": w, "cli": cli, "cli_env_SHOEBOX_VAULT_is_config_VAULT": env_ok})
    R.guard("be:inv.vault-write-sites", "static", "io table: every write/exec whose path resolves to config.VAULT/BOXES", vault_writes)

    def cli_iso():
        iso = sb.shoebox_cli_isolation()
        return iso["isolated"], "shoebox new writes only under SHOEBOX_VAULT / SHOEBOX_STATE and runs nothing", {
            "reason": iso["reason"], "writes": [f"{w['fn']}:{w['kind']}→{','.join(w['under'])}" for w in iso["writes"]],
            "reachable": iso["reachable"]}
    R.guard("be:shoebox-cli.isolated", "static", "ast of ~/.local/bin/shoebox: functions reachable from cmd_new, their write "
            "targets followed back to VAULT/STATE (env SHOEBOX_VAULT/SHOEBOX_STATE); the sandbox uses the real CLI only if so", cli_iso)

    def preview_pure():
        w = [r for r in rows if r["module"] == "links" and r["fn"] == "adopt_preview" and r["op"] in ("write", "exec")]
        return not w, [], {"write_or_exec_sites_in_adopt_preview": [f"{r['op']}:{r['line']}" for r in w]}
    R.guard("be:vault.preview-pure", "static", "io table: links.adopt_preview has no write or exec site", preview_pure)

    def atomic():
        out = {}
        for mod, fn_name, store in (("families", "save", "decisions"), ("server", "api", "state"), ("clap", "_text_vec", "text_cache")):
            m = MODS[mod]
            fn = next(f for f, _, _ in m.scope.funcs[fn_name])
            src = ast.unparse(fn)
            out[store] = {"tmp": 'with_suffix(".tmp")' in src.replace("'", '"'), "write_tmp": "tmp.write_text(" in src,
                          "replace": "tmp.replace(p" in src, "fsync": "fsync" in src}
        # every write to DECISIONS goes through save(), and every POST that changes decisions is under _lock
        dec_sites = sorted({f"{r['module']}.{r['fn']}" for r in rows if r["op"] == "write" and r["node"] == "store:data/decisions.json"})
        h = next(f for f, _, _ in MODS["families"].scope.funcs["handle"])
        locked = any(isinstance(n, ast.With) and ast.unparse(n.items[0].context_expr) == "_lock" for n in ast.walk(h))
        srv_api = next(f for f, _, _ in MODS["server"].scope.funcs["api"])
        state_locked = any(isinstance(n, ast.With) for n in ast.walk(srv_api))
        ok = all(v["tmp"] and v["write_tmp"] and v["replace"] for v in out.values()) \
            and dec_sites == ["families.save", "migrate.main"] and locked
        return ok, "tmp file + replace for decisions.json, state.json and the text cache; decisions under families._lock", {
            **out, "decisions_write_sites": dec_sites, "decisions_posts_locked": locked, "state_put_locked": state_locked,
            "note": "no fsync anywhere; state.json PUT and the text cache take no lock and share one .tmp name"}
    R.guard("be:atomic.writes", "static", "ast of families.save, the PUT /api/state branch, clap._text_vec", atomic)

    def no_fsync():
        hits = sorted(f"{m.name}:{n.lineno}" for m in MODS.values() for n in ast.walk(m.tree)
                      if "sync" in (getattr(n, "attr", None) or getattr(n, "id", None) or "").lower())
        sites = sorted({f"{r['module']}.{r['fn']}" for r in rows if r["op"] == "write" and r["kind"] == "replace"
                        and r["node"] in ("store:data/decisions.json", "store:data/state.json")})
        return not hits and sites == ["families.save", "server.api"], "no fsync call; both files end in tmp.replace", {
            "sync_names_in_bounce": hits, "replace_sites": sites}
    R.guard("be:finding.no-fsync", "static", "ast of every bounce module: no name or attribute containing 'sync'. Read from the "
            "code, not reproduced (that needs a power cut)", no_fsync)

    def traversal():
        srv = MODS["server"]
        st = next(f for f, _, _ in srv.scope.funcs["static"])
        api = next(f for f, _, _ in srv.scope.funcs["api"])
        bd = next(f for f, _, _ in MODS["vault"].scope.funcs["box_dir"])
        tests = {"static": [ast.unparse(n.test) for n in ast.walk(st) if isinstance(n, ast.If)],
                 "vault_file": [ast.unparse(n.test) for n in ast.walk(api) if isinstance(n, ast.If) and "p.parent" in ast.unparse(n.test)],
                 "box_dir": [ast.unparse(n.test) for n in ast.walk(bd) if isinstance(n, ast.If)]}
        ok = ("base.resolve() not in p.parents and p != base.resolve()" in tests["static"]
              and "p.parent != d" in tests["vault_file"]
              and any("d.parent != config.BOXES.resolve()" in t for t in tests["box_dir"])
              and ".resolve()" in ast.unparse(st) and "resolve()" in ast.unparse(bd))
        return ok, "resolve() then a parent check in static(), the vault-file branch and vault.box_dir()", tests
    R.guard("be:server.traversal-guards", "static", "ast: if-tests in Handler.static, Handler.api (vault-file), vault.box_dir", traversal)

    def deps():
        cfg_hf = ast.unparse(MODS["config"].scope.module["HF_HOME"][0])
        weights = ROOT / "models/hf/hub/models--laion--clap-htsat-unfused"
        venv = ROOT / ".venv/bin/python"
        lock = (ROOT / "uv.lock").read_text()
        pyproj = (ROOT / "pyproject.toml").read_text()
        vendor = sorted(p.name for p in (ROOT / "web/vendor").glob("*.js"))
        R.measure("m:deps.vendor", ", ".join(p.removesuffix(".min.js") for p in vendor), "files", "the .js files in web/vendor")
        html = (ROOT / "web/index.html").read_text()
        remote = re.findall(r"""(?:src|href)\s*=\s*["']https?://""", html)
        js_remote = [p.name for p in (ROOT / "web").glob("*.js") if re.search(r"""from\s+["']https?://|import\(\s*["']https?://""", p.read_text())]
        ok = "ROOT / 'models/hf'" in cfg_hf and weights.is_dir() \
            and venv.exists() and 'name = "torch"' in lock and 'name = "transformers"' in lock and "torch" in pyproj \
            and vendor and not remote and not js_remote
        return ok, "weights in models/hf, packages in the repo's .venv/uv.lock, d3 vendored, no remote script/link", {
            "HF_HOME": cfg_hf, "weights_dir": weights.is_dir(), "venv_python": venv.exists(), "vendor": vendor,
            "remote_refs_in_index_html": len(remote), "remote_imports_in_js": js_remote}
    R.guard("be:deps.in-repo", "static", "ast of config.HF_HOME; files in the repo; uv.lock; web/index.html and web/*.js", deps)

    # ---- constants the diagram quotes
    def consts():
        emb, ana, fp, lk, cl, fam, vt = (MODS[m] for m in ("embed", "analyze", "fingerprint", "links", "clap", "families", "vault"))
        c = {
            "m:const.window_s": (const_value(emb, "WIN"), "s", "embed.WIN"),
            "m:const.max_windows": (const_value(emb, "MAX_WINDOWS"), "windows", "embed.MAX_WINDOWS"),
            "m:const.clap_sr_hz": (const_value(emb, "SR"), "Hz", "embed.SR"),
            "m:const.n_peaks": (const_value(ana, "N_PEAKS"), "peaks", "analyze.N_PEAKS"),
            "m:const.analyze_max_s": (const_value(ana, "MAX_SECONDS"), "s", "analyze.MAX_SECONDS"),
            "m:const.fp_sr_hz": (const_value(fp, "SR"), "Hz", "fingerprint.SR"),
            "m:const.fp_max_s": (const_value(fp, "MAX_SECONDS"), "s", "fingerprint.MAX_SECONDS"),
            "m:const.join": (const_value(lk, "JOIN"), "conf", "links.JOIN"),
            "m:const.neighbors_k": (consts_on_line(ana, "if rank == ")[0], "files", "analyze.build_map: rank == k"),
            "m:const.search_window_w": (consts_on_line(cl, "score = {i: ")[0], "weight", "clap._search: score line, 1st"),
            "m:const.search_file_w": (consts_on_line(cl, "score = {i: ")[1], "weight", "clap._search: score line, 2nd"),
            "m:const.pin_w": (consts_on_line(cl, "v = v + (")[0], "weight", "clap._search: pins with a query"),
            "m:const.unpin_w": (consts_on_line(cl, "v = v - ")[0], "weight", "clap._search: unpins"),
            "m:const.search_k": (consts_on_line(cl, 'k = int(body.get("k")')[0], "results", "clap._search: default k"),
            "m:const.maybe_min": (consts_on_line(fam, '<= L["conf"] < JOIN')[0], "conf", "families.compute: maybe links"),
            "m:const.maybe_shown": (consts_on_line(fam, '"maybe": maybe[:')[0], "links", "families.compute: maybe[:n]"),
            "m:const.twin_conf": (consts_on_line(lk, "twin of the")[0], "conf", "links.build_links: index twins"),
            "m:const.version_base": (consts_on_line(lk, "c, why = ")[0], "conf", "links.build_links: same idea name"),
            "m:const.version_cap": (consts_on_line(lk, '"version", min(c, ')[0], "conf", "links.build_links: version cap"),
            "m:const.stem_heard": (consts_on_line(lk, "f\"stem of {by_id")[0], "conf", "links.build_links: stem heard in mix"),
            "m:const.stem_guess": (consts_on_line(lk, "f\"stem of {by_id")[2], "conf", "links.build_links: stem by project/idea"),
            "m:const.same_project": (consts_on_line(lk, "both matched to")[0], "conf", "links.build_links: same Ableton project"),
            "m:const.cli_timeout_s": (consts_on_line(vt, "timeout=")[0], "s", "vault.new_box: subprocess timeout"),
        }
        emb_k = consts_on_line(emb, "np.argsort(-S[k])[:")[0]
        for k, (v, u, how) in c.items():
            R.measure(k, v, u, f"ast: {how}")
        return emb_k == c["m:const.neighbors_k"][0], "analyze and embed keep the same number of neighbours", {
            "analyze_k": c["m:const.neighbors_k"][0], "embed_k": emb_k, "n": len(c)}
    R.guard("be:measure.constants", "measure", "ast: module-level constants and numeric literals on anchored lines", consts)
    return routes, rows, sql, tables


# ================================================================ runtime

class Http:
    def __init__(self, port):
        self.port, self.hits = port, []

    def req(self, method, path, body=None, headers=None, timeout=180):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        h = dict(headers or {})
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h.setdefault("Content-Type", "application/json")
        t0 = time.perf_counter()
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        raw = r.read()
        ms = (time.perf_counter() - t0) * 1000
        c.close()
        self.hits.append((method, path.split("?")[0], r.status, raw[:200]))
        return r.status, dict(r.getheaders()), raw, ms

    def json(self, method, path, body=None, **kw):
        st, h, raw, ms = self.req(method, path, body, **kw)
        try:
            return st, json.loads(raw), ms
        except ValueError:
            return st, None, ms


class ProxyTrap:
    """A local listener set as HTTP(S)_PROXY for the app: any HTTP(S) attempt by the app lands here and is counted."""

    def __init__(self):
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(16)
        self.port = self.sock.getsockname()[1]
        self.hits = []
        self.stop = False
        threading.Thread(target=self.loop, daemon=True).start()

    def loop(self):
        self.sock.settimeout(0.5)
        while not self.stop:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            try:
                conn.settimeout(2)
                first = conn.recv(200).split(b"\r\n")[0].decode(errors="replace")
            except OSError:
                first = "?"
            self.hits.append(first)
            conn.close()

    def env(self):
        u = f"http://127.0.0.1:{self.port}"
        return {k: u for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")} | {
            "NO_PROXY": "", "no_proxy": ""}


def tree_digest(root):
    h = hashlib.sha256()
    for p in sorted(Path(root).rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(root)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()[:16]


def stat_snapshot(root):
    out = {}
    root = Path(root)
    if not root.exists():
        return out
    for dp, dn, fn in os.walk(root):
        for f in fn:
            p = os.path.join(dp, f)
            try:
                st = os.lstat(p)
                out[os.path.relpath(p, root)] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
    return out


def du_mb(p):
    """Bytes in regular files (symlinks not followed: the Hugging Face cache links snapshots to blobs)."""
    p = Path(p)
    if p.is_file() and not p.is_symlink():
        return round(p.lstat().st_size / 1e6, 1)
    return round(sum(f.lstat().st_size for f in p.rglob("*") if not f.is_symlink() and f.is_file()) / 1e6, 1)


def pct(vals, q):
    s = sorted(vals)
    k = (len(s) - 1) * q / 100
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def run_timed(cmd, env, log, limit_s):
    t0 = time.time()
    with open(log, "ab") as f:
        p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        while p.poll() is None and time.time() - t0 < limit_s:
            time.sleep(0.1)
        if p.poll() is None:
            p.kill()
            p.wait()
            return None, time.time() - t0
    return p.returncode, time.time() - t0


def children(pid):
    return [(c, cmd) for c, pp, _, cmd in sb.ps_table() if pp == pid]


def rss_mb(pid):
    out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return round(int(out) / 1024, 1) if out else None


def lsof_inet(pid):
    out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-i"], capture_output=True, text=True).stdout
    return [line.split()[-2] + " " + line.split()[-1] for line in out.splitlines()[1:]]


def lid_lines(vault):
    p = Path(vault) / "Shoeboxes" / sb.FIXTURE_BOX / f"{sb.FIXTURE_BOX}.md"
    return p.read_text().split("\n")


def runtime(M, routes, work, keep):
    real_data_before = stat_snapshot(sb.REAL_DATA)
    models_before = stat_snapshot(ROOT / "models/hf")
    real_state = Path.home() / "Library/Application Support/shoebox"
    real_state_before = stat_snapshot(real_state)
    real_vault_marks = {p: (os.stat(p).st_mtime_ns if os.path.exists(p) else None)
                        for p in (Path.home() / "Documents/Art/LOG.md", Path.home() / "Documents/Art/Shoeboxes")}

    info = sb.prepare(work)
    work = Path(info["work"])
    data = work / "data"
    trap = ProxyTrap()
    session = {"work": work, "down": None, "keep": keep}
    try:
        _runtime_session(M, routes, info, work, data, trap, session)
    finally:
        trap.stop = True
        if session["down"] is None:
            try:
                session["down"] = sb.down(work, keep)
            except SystemExit as e:
                session["down"] = {"t7_unchanged": False, "error": str(e), "files_checked": 0, "changed": [], "orphans": []}
    d = session["down"]
    R.measure("m:t7.files_checked", d.get("files_checked"), "files", "files in the archive's audio folder compared "
              "(size, mtime_ns) before the step runs and after sandbox down")
    R.check("be:inv.t7-unchanged", d.get("t7_unchanged") is True, "runtime",
            "sandbox.py down: snapshot of the archive's audio folder before (prepare) vs after (all run.sh steps, every route)",
            {"t7_unchanged": True, "changed": []}, {"t7_unchanged": d.get("t7_unchanged"), "files_checked": d.get("files_checked"),
                                                    "changed": d.get("changed")})
    pids = session.get("pids", {})
    left = [p for p in pids.values() if p and sb.alive(p)]
    R.check("be:rt.no-orphans", not d.get("orphans") and not left, "runtime",
            "after sandbox down: the server and the CLAP helper pids are gone; nothing left in the server's process group",
            [], {"stopped": len(d.get("stopped", [])), "orphans": d.get("orphans"), "still_alive": left})
    models_after = stat_snapshot(ROOT / "models/hf")
    R.check("be:inv.models-unchanged", models_before == models_after, "runtime",
            "models/hf (path, size, mtime_ns) before vs after: embed and the helper only read the weights",
            len(models_before), {"files": len(models_after), "changed": sorted(
                file_ident(k) for k in set(models_before) ^ set(models_after) | {k for k in models_before if models_before.get(k) != models_after.get(k)})})
    real_after = stat_snapshot(sb.REAL_DATA)
    state_after = stat_snapshot(real_state)
    vault_after = {p: (os.stat(p).st_mtime_ns if os.path.exists(p) else None) for p in real_vault_marks}
    R.check("be:sandbox.isolated", real_after == real_data_before and state_after == real_state_before
            and vault_after == real_vault_marks and session.get("port") not in (None, sb.USER_PORT), "runtime",
            "stat only (no reads): the real data/, the shoebox CLI's real state folder, the real vault's LOG.md and Shoeboxes/ "
            "mtimes are unchanged, and the sandbox port is not 8417",
            True, {"real_data_unchanged": real_after == real_data_before, "real_cli_state_unchanged": state_after == real_state_before,
                   "real_vault_mtimes_unchanged": vault_after == real_vault_marks, "port_is_not_8417": session.get("port") != sb.USER_PORT})


def file_ident(rel):
    return hashlib.sha1(rel.encode()).hexdigest()[:10]


def _runtime_session(M, routes, info, work, data, trap, session):
    # ---- sizes, before anything changes the copy
    for mid, rel in (("m:size.data_mb", ""), ("m:size.archive_mb", "archive.sqlite"), ("m:size.clap_mb", "clap"),
                     ("m:size.fingerprints_mb", "fingerprints"), ("m:size.cache_mb", "cache")):
        R.measure(mid, du_mb(data / rel) if (data / rel).exists() else 0, "MB", f"sum of file sizes, data/{rel} (sandbox copy = real at copy time)")
    R.measure("m:size.decisions_kb", round((data / "decisions.json").stat().st_size / 1e3, 1) if (data / "decisions.json").exists() else 0,
              "kB", "size of data/decisions.json (copy)")
    R.measure("m:size.models_hf_mb", du_mb(ROOT / "models/hf"), "MB", "sum of file sizes under models/hf (stat only)")
    named = {ast.literal_eval(n.value.right) for n in MODS["config"].tree.body if isinstance(n, ast.Assign)
             and isinstance(n.value, ast.BinOp) and dotted(n.value.left) in ("DATA", "BASE")
             and isinstance(n.value.right, ast.Constant)} | {"libraries"}
    others = sorted(p.name for p in data.iterdir() if p.name not in named and not p.name.startswith("."))
    session["others"] = {n: (data / n).stat().st_mtime_ns for n in others}
    R.measure("m:data.other_files", len(others), "files", "entries in data/ that no `X = DATA / name` or `X = BASE / name` in config.py names")
    R.measure("m:data.other_names", ", ".join(others) or None, "names", "their names (searched for bounce names by be:model.privacy)")
    sizes = {k: R.meas[k]["value"] for k in ("m:size.data_mb", "m:size.archive_mb", "m:size.clap_mb", "m:size.fingerprints_mb",
                                             "m:size.models_hf_mb")}
    R.check("be:measure.sizes", all(v and v > 0 for v in sizes.values()), "measure",
            "file sizes summed under each data/ item (sandbox copy, before the steps) and models/hf", "all > 0", sizes)

    # ---- run.sh steps on the copy, timed
    env = sb.server_env(work, None, {**trap.env(), "UV_OFFLINE": "1"})
    stages = [m for m, _, ex in run_sh_stages() if not ex and m != "library"]      # bounce.library only answers yes or no
    times, codes = {}, {}
    for m in stages:
        rc, secs = run_timed(["uv", "run", "python", "-m", f"bounce.{m}"], env, work / f"step-{m}.log", 1800)
        times[m], codes[m] = round(secs, 2), rc
        R.measure(f"m:startup.{m}_s", round(secs, 1), "s", f"wall time of `uv run python -m bounce.{m}` with BOUNCE_DATA on the sandbox copy (only new files)")
    R.check("be:rt.startup-steps", all(c == 0 for c in codes.values()), "runtime",
            "each run.sh step re-run in order on the copy (uv run python -m bounce.<step>, BOUNCE_DATA=copy, proxy trap set)",
            {m: 0 for m in stages}, {"exit_codes": codes, "seconds": times})

    # ---- counts on the copy
    db = sqlite3.connect(f"file:{data / 'archive.sqlite'}?mode=ro", uri=True)
    q = lambda s: db.execute(s).fetchone()[0]  # noqa: E731
    R.measure("m:files.indexed", q("SELECT count(*) FROM files WHERE missing=0"), "files", "SELECT count(*) FROM files WHERE missing=0 (copy)")
    R.measure("m:files.stems", q("SELECT count(*) FROM files WHERE missing=0 AND is_stem=1"), "files", "is_stem=1 rows")
    R.measure("m:files.with_als", q("SELECT count(*) FROM files WHERE missing=0 AND ableton_als IS NOT NULL"), "files", "rows with a matched Ableton set")
    R.measure("m:files.aiff", q("SELECT count(*) FROM files WHERE missing=0 AND ext IN ('aif','aiff')"), "files", "AIFF rows (served as cached WAV)")
    R.measure("m:neighbors.rows", q("SELECT count(*) FROM neighbors"), "rows", "SELECT count(*) FROM neighbors")
    for t in ("files", "features", "peaks", "neighbors"):
        R.measure(f"m:table.{t}_rows", q(f"SELECT count(*) FROM {t}"), "rows", f"SELECT count(*) FROM {t} (copy, after the steps)")
    man = json.loads((data / "clap/manifest.json").read_text())
    import numpy as np
    W = np.load(data / "clap/windows.npy", mmap_mode="r")
    R.measure("m:clap.windows", int(W.shape[0]), "windows", "rows of data/clap/windows.npy (copy)")
    R.measure("m:clap.files", int(man["files"]), "files", "manifest.json files")
    R.measure("m:const.clap_dim", int(W.shape[1]), "dims", "columns of data/clap/windows.npy")
    R.measure("m:fp.pairs", len(json.loads((data / "fingerprints/matches.json").read_text())["pairs"]), "pairs", "pairs in matches.json")
    live_cols = {t: [r[1] for r in db.execute(f"PRAGMA table_info({t})")] for (t,) in db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    code_cols = schema_tables()
    R.check("be:rt.sql-schema", live_cols == code_cols, "runtime", "PRAGMA table_info on the copy's archive.sqlite vs scan.SCHEMA",
            {t: len(c) for t, c in code_cols.items()}, {t: len(c) for t, c in live_cols.items()})
    pick = {}
    pick["file"] = q("SELECT id FROM files WHERE missing=0 AND ext!='aif' AND ext!='aiff' ORDER BY id DESC LIMIT 1")
    pick["als"] = q("SELECT id FROM files WHERE missing=0 AND ableton_als IS NOT NULL ORDER BY id LIMIT 1")
    pick["noals"] = q("SELECT id FROM files WHERE missing=0 AND ableton_als IS NULL ORDER BY id LIMIT 1")
    aiff = db.execute("SELECT id FROM files WHERE missing=0 AND ext IN ('aif','aiff') ORDER BY id LIMIT 1").fetchone()
    pick["aiff"] = aiff[0] if aiff else None
    pick["project"] = q("SELECT ableton_project FROM files WHERE ableton_project IS NOT NULL ORDER BY id LIMIT 1")
    pick["other"] = q("SELECT id FROM files WHERE missing=0 ORDER BY id DESC LIMIT 1 OFFSET 3")
    paths = {r[0]: (r[1], r[2], r[3]) for r in db.execute("SELECT id, path, ableton_als, size FROM files")}
    linked = q("SELECT id FROM files WHERE missing=0 ORDER BY id LIMIT 1")
    db.close()

    # ---- start the server
    up = sb.start(work, trap.env())
    port, pid = up["port"], up["pid"]
    session["port"], session["pids"] = port, {"server": pid}
    R.measure("m:startup.server_ready_s", up["ready_s"], "s", "sandbox start → first 200 from /api/files")
    R.measure("m:startup.total_s", round(sum(times.values()) + up["ready_s"], 1), "s", "sum of the step times + server ready")
    R.measure("m:sandbox.port", port, "port", "the sandbox's free loopback port (never 8417)")
    H = Http(port)

    # ---- bind
    def bind_rt():
        out = subprocess.run(["lsof", "-nP", "-a", "-p", str(pid), "-iTCP", "-sTCP:LISTEN"], capture_output=True, text=True).stdout
        listen = [l.split()[8] for l in out.splitlines()[1:]]
        ext_ip = None
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("192.0.2.1", 9))
            ext_ip = s.getsockname()[0]
            s.close()
        except OSError:
            pass
        refused = None
        if ext_ip and not ext_ip.startswith("127."):
            try:
                socket.create_connection((ext_ip, port), timeout=2).close()
                refused = False
            except OSError:
                refused = True
        return (listen == [f"127.0.0.1:{port}"] and refused in (True, None), [f"127.0.0.1:<port>"],
                {"listen": [l.replace(str(port), "<port>") for l in listen], "non_loopback_ip_tested": bool(ext_ip),
                 "connect_via_lan_ip_refused": refused})
    R.guard("be:rt.bind-loopback", "runtime", "lsof LISTEN sockets of the server pid; a connect to this Mac's LAN address and the port", bind_rt)

    # ---- index and static files
    def index():
        st, h, raw, _ = H.req("GET", "/")
        return st == 200 and h.get("Content-Type", "").startswith("text/html") and b"<title>" in raw, 200, {
            "status": st, "type": h.get("Content-Type")}
    R.guard("be:rt.index", "runtime", "GET / → web/index.html", index)

    def static_files():
        vendor = sorted((ROOT / "web/vendor").glob("*.js"))[0].name
        st, h, raw, _ = H.req("GET", f"/vendor/{vendor}")
        st2, _, _, _ = H.req("GET", "/no-such-file.js")
        return st == 200 and len(raw) == (ROOT / "web/vendor" / vendor).stat().st_size and st2 == 404, [200, 404], [st, st2]
    R.guard("be:rt.static-files", "runtime", "GET /vendor/<d3>.js (bytes = file), GET /no-such-file.js", static_files)

    def static_trav():
        res = {}
        for p in ("/../pyproject.toml", "/%2e%2e/pyproject.toml", "/..%2fbounce/config.py", "/vendor/../../run.sh"):
            st, _, raw, _ = H.req("GET", p)
            res[p] = {"status": st, "leaked": b"[project]" in raw or b"BOUNCE_" in raw or b"uv run" in raw}
        ok = all(v["status"] == 403 and not v["leaked"] for v in res.values())
        R.measure("m:rt.traversal_status", sorted({v["status"] for v in res.values()})[0], "HTTP status",
                  "status the sandbox answered to static paths that climb out of web/")
        return ok, "403 for every path outside web/", res
    R.guard("be:rt.static-traversal", "runtime", "raw request paths (http.client, no normalising) that climb out of web/", static_trav)

    # ---- files, audio, peaks
    def files():
        st, body, _ = H.json("GET", "/api/files")
        one = next((f for f in body if f["id"] == linked), None)
        keys = {"id", "path", "name", "date", "tempo", "boxes"} <= set(body[0]) if body else False
        return (st == 200 and len(body) == R.meas["m:files.indexed"]["value"] and keys and one and sb.FIXTURE_BOX in one["boxes"],
                "200, one row per indexed file, the fixture box listed on its linked file",
                {"status": st, "rows": len(body or []), "fields_ok": keys, "fixture_box_on_linked_file": bool(one and one["boxes"])})
    R.guard("be:rt.api.files", "runtime", "GET /api/files", files)

    def file_one():
        st, body, _ = H.json("GET", f"/api/files/{pick['file']}")
        st2, _, _ = H.json("GET", "/api/files/0000000000")
        return (st == 200 and len(body["neighbors"]) == R.meas["m:const.neighbors_k"]["value"] and st2 == 404,
                {"status": 200, "neighbors": R.meas["m:const.neighbors_k"]["value"], "unknown": 404},
                {"status": st, "neighbors": len(body.get("neighbors", [])), "unknown": st2})
    R.guard("be:rt.api.file-one", "runtime", "GET /api/files/<id> and an unknown id", file_one)

    def audio():
        size = paths[pick["file"]][2]
        st, h, raw, _ = H.req("GET", f"/api/audio/{pick['file']}", headers={"Range": "bytes=0-99"})
        return (st == 206 and len(raw) == 100 and h.get("Content-Range") == f"bytes 0-99/{size}", "206, 100 bytes, Content-Range",
                {"status": st, "bytes": len(raw), "content_range_matches_size": h.get("Content-Range") == f"bytes 0-99/{size}"})
    R.guard("be:rt.api.audio", "runtime", "GET /api/audio/<id> with Range: bytes=0-99 (read from the T7)", audio)

    def audio_aiff():
        if not pick["aiff"]:
            return False, "an AIFF in the index", "none indexed"
        cached = data / "cache" / f"{pick['aiff']}.wav"
        had = cached.exists()
        if had:
            cached.unlink()          # the copy's cache: force the ffmpeg path
        st, h, raw, ms = H.req("GET", f"/api/audio/{pick['aiff']}", headers={"Range": "bytes=0-11"})
        return (st == 206 and raw[:4] == b"RIFF" and cached.exists() and h.get("Content-Type") == "audio/wav",
                "ffmpeg writes data/cache/<id>.wav, served as audio/wav",
                {"status": st, "riff": raw[:4] == b"RIFF", "cache_file_made": cached.exists(), "type": h.get("Content-Type"),
                 "first_play_ms": round(ms)})
    R.guard("be:rt.api.audio-aiff", "runtime", "GET /api/audio/<aiff id> after removing its cached WAV from the copy", audio_aiff)

    def aiff_partial():
        if not pick["aiff"]:
            return False, "an AIFF in the index", "none indexed"
        url, cached, stub = f"/api/audio/{pick['aiff']}", data / "cache" / f"{pick['aiff']}.wav", work / "bin/ffmpeg"
        _, _, full, _ = H.req("GET", url)
        (work / "part.wav").write_bytes(full[:4096])
        cached.unlink()
        stub.write_text(f'#!/bin/sh\n# writes part of the output (the last argument), then fails\nfor a in "$@"; do out="$a"; done\n'
                        f'cp "{work / "part.wav"}" "$out"\nexit 1\n')
        stub.chmod(0o755)
        try:
            st1, _, _, _ = H.req("GET", url)
        finally:
            stub.unlink()                    # the real ffmpeg is first on PATH again
        st2, h2, got, _ = H.req("GET", url)
        cached.unlink(missing_ok=True)
        st3, _, again, _ = H.req("GET", url)
        R.measure("m:aiff.failed_status", st1, "HTTP status", "GET /api/audio/<aiff> while ffmpeg fails part way")
        R.measure("m:aiff.partial_bytes", len(got), "bytes", "the next GET, with the real ffmpeg available")
        R.measure("m:aiff.full_bytes", len(full), "bytes", "the same file converted properly")
        return (st1 == 500 and st2 == 200 and got == full[:4096] and len(got) < len(full) and st3 == 200 and len(again) == len(full),
                "failure, then the partial file served with 200 until the cached file is deleted",
                {"while_failing": st1, "next": st2, "next_type": h2.get("Content-Type"), "bytes": len(got), "full": len(full),
                 "after_deleting_the_cached_file": len(again)})
    R.guard("be:finding.aiff-partial-cache", "runtime", "a stub ffmpeg first on the sandbox's PATH copies the first bytes of a good "
            "WAV to the output and exits 1; then GET again with the stub removed", aiff_partial)

    def peaks():
        st, body, _ = H.json("GET", f"/api/peaks/{pick['file']}")
        n = R.meas["m:const.n_peaks"]["value"]
        return (st == 200 and len(body) == n and min(body) >= 0 and max(body) <= 255, {"len": n, "range": [0, 255]},
                {"status": st, "len": len(body), "min": min(body), "max": max(body)})
    R.guard("be:rt.api.peaks", "runtime", "GET /api/peaks/<id>", peaks)

    # ---- vault
    vault = work / "vault"
    enc_box = urllib.parse.quote(sb.FIXTURE_BOX)

    def shoeboxes():
        st, body, _ = H.json("GET", "/api/shoeboxes")
        b = body[0] if body else {}
        keys = {"name", "stage", "bpm", "key", "feeling", "items", "linked_paths", "cover"} <= set(b)
        return st == 200 and len(body) == 1 and keys and b.get("cover") == "cover.png", "one fixture box with its fields", {
            "status": st, "boxes": len(body or []), "fields_ok": keys}
    R.guard("be:rt.api.shoeboxes", "runtime", "GET /api/shoeboxes on the fixture vault", shoeboxes)

    def drop():
        before = lid_lines(vault)
        st, res, _ = H.json("POST", f"/api/shoeboxes/{enc_box}/drop", {"file_id": pick["file"], "why": "arch check"})
        after = lid_lines(vault)
        added = [l for l in after if l not in before]
        removed = [l for l in before if l not in after]
        sec = after.index("## In the box")
        nxt = next(i for i in range(sec + 1, len(after)) if after[i].startswith("## "))
        in_section = bool(added) and any(sec < after.index(a) < nxt for a in added if not a.startswith("updated:"))
        link_ok = any(urllib.parse.quote(paths[pick["file"]][0]) in a for a in added)
        upd = [a for a in added if a.startswith("updated:")]
        st2, res2, _ = H.json("POST", f"/api/shoeboxes/{enc_box}/drop", {"file_id": pick["file"], "why": "arch check"})
        again_same = lid_lines(vault) == after
        ok = (st == 200 and res.get("added") is True and len(added) == 2 and len(upd) == 1 and len(removed) == 1
              and removed[0].startswith("updated:") and in_section and link_ok and res2.get("added") is False and again_same)
        return ok, "one new line under In the box (file:// link) + updated bumped; a repeat drop changes nothing", {
            "status": st, "added": res.get("added"), "new_lines": len(added) - len(upd), "updated_bumped": len(upd) == 1,
            "other_lines_changed": len(removed) - 1, "in_section": in_section, "file_link": link_ok,
            "repeat_added": res2.get("added"), "repeat_unchanged": again_same}
    R.guard("be:rt.api.drop", "runtime", "POST /api/shoeboxes/<box>/drop twice; line diff of the fixture lid", drop)

    def append():
        before = lid_lines(vault)
        st, res, _ = H.json("POST", f"/api/shoeboxes/{enc_box}/append", {"section": "Threads", "line": "- arch check thread"})
        after = lid_lines(vault)
        added = [l for l in after if l not in before]
        now = dt.datetime.now()
        upd = next(l for l in after if l.startswith("updated:"))
        fresh = any(upd == f"updated: {(now - dt.timedelta(minutes=k)):%Y-%m-%d %H:%M}" for k in (0, 1))
        sec = after.index("## Threads")
        ok = st == 200 and res.get("added") is True and len(after) == len(before) + 1 and "- arch check thread" in added \
            and after.index("- arch check thread") > sec and fresh
        return ok, "one line at the end of the section; updated = now", {
            "status": st, "lines_added": len(after) - len(before), "after_section_heading": after.index("- arch check thread") > sec,
            "updated_is_now": fresh}
    R.guard("be:rt.api.append", "runtime", "POST /api/shoeboxes/<box>/append; line diff of the fixture lid", append)

    def new_box():
        log_before = (vault / "LOG.md").read_text().count("\n## [")
        boxes_before = {p.name for p in (vault / "Shoeboxes").iterdir()}
        st, res, _ = H.json("POST", "/api/shoeboxes/new", {"title": "arch new box", "date": "2026-01-02"}, timeout=60)
        boxes_after = {p.name for p in (vault / "Shoeboxes").iterdir()}
        new = boxes_after - boxes_before
        log_after = (vault / "LOG.md").read_text().count("\n## [")
        cli_log = (work / "shoebox-state" / "shoebox.log").exists()
        ok = st == 200 and new == {"20260102 arch new box"} and res and res.get("stage") == "seed" \
            and log_after == log_before + 1 and cli_log
        return ok, "the real `shoebox new` made one box and one LOG.md entry in the fixture; its log went to SHOEBOX_STATE", {
            "status": st, "new_boxes": len(new), "log_entries_added": log_after - log_before, "stage": (res or {}).get("stage"),
            "cli_log_in_sandbox_state": cli_log, "cli": info["shoebox_cli"]}
    R.guard("be:rt.api.shoebox-new", "runtime", "POST /api/shoeboxes/new through the real shoebox CLI (SHOEBOX_STATE in the sandbox)", new_box)

    def unpreviewed():
        res, d = {}, tree_digest(vault)
        for name, path, body in (
                ("drop", f"/api/shoeboxes/{enc_box}/drop", {"file_id": pick["other"]}),
                ("append", f"/api/shoeboxes/{enc_box}/append", {"section": "Threads", "line": "- arch unpreviewed"}),
                ("new", "/api/shoeboxes/new", {"title": "arch unpreviewed", "date": "2026-01-04"})):
            st, _, _ = H.json("POST", path, body, timeout=60)
            d2 = tree_digest(vault)
            res[name], d = {"status": st, "vault_changed": d2 != d}, d2
        asked = sum(1 for _, p, _, _ in H.hits if p == "/api/adopt-preview")
        return asked == 0 and all(r == {"status": 200, "vault_changed": True} for r in res.values()), \
            "each write lands; no adopt-preview was sent to this server before", {**res, "previews_asked_before": asked}
    R.guard("be:finding.preview-not-enforced", "runtime", "POST drop, append and new before any adopt-preview in the session; sha256 "
            "of the fixture vault around each", unpreviewed)

    def lid_race():
        # a throwaway copy of the fixture box, so the other checks keep a whole one
        src, dst = vault / "Shoeboxes" / sb.FIXTURE_BOX, vault / "Shoeboxes" / "20260105 arch race box"
        shutil.copytree(src, dst)
        lid = dst / f"{dst.name}.md"
        (dst / f"{src.name}.md").rename(lid)
        marker, n, lost, errors, wiped = "- arch text that was there before", 20, None, 0, None
        lid.write_text(lid.read_text().rstrip("\n") + "\n" + marker + "\n")
        try:
            for rounds in range(1, 61):
                lines, codes, before = [f"- arch race {rounds}-{i}." for i in range(n)], [], len(lid.read_text())
                ts = [threading.Thread(target=lambda l=l: codes.append(H.json("POST", f"/api/shoeboxes/{urllib.parse.quote(dst.name)}/append",
                                                                          {"section": "Threads", "line": l})[0])) for l in lines]
                [t.start() for t in ts]
                [t.join() for t in ts]
                after = lid.read_text()
                errors += sum(c != 200 for c in codes)
                if lost is None:
                    lost = sum(l not in after for l in lines)
                if marker not in after:
                    wiped = (rounds, before, len(after))
                    break
        finally:
            shutil.rmtree(dst)
        R.measure("m:lid.appends", n, "lines", "simultaneous POST append to one box, each with its own line")
        R.measure("m:lid.lost", lost, "lines", "of the first batch, lines not in the lid afterwards (varies by run)")
        R.measure("m:lid.errors", errors, "answers", "of all those appends, answers that were not 200")
        if wiped:
            R.measure("m:lid.wipe_batch", wiped[0], "batch", "first batch after which text from before it was gone (varies by run)")
            R.measure("m:lid.wipe_before", wiped[1], "characters", "lid length before that batch")
            R.measure("m:lid.wipe_after", wiped[2], "characters", "lid length after that batch")
        return bool(lost) and wiped is not None and wiped[2] < wiped[1], "lines are lost, and in some batch text that was there before is gone too", {
            "lost_of_first_batch": lost, "appends_per_batch": n, "not_200": errors, "older_text_gone_in_batch": wiped and wiped[0],
            "chars_before_after": wiped and wiped[1:]}
    R.guard("be:finding.lid-race", "runtime", "batches of 20 simultaneous POST append to a throwaway copy of the fixture box, until "
            "text from before the batch is gone (60 batches at most)", lid_race)

    def origin():
        line = "- arch foreign origin"
        st, _, _ = H.json("POST", f"/api/shoeboxes/{enc_box}/append", {"section": "Threads", "line": line},
                          headers={"Origin": "https://example.com", "Host": "example.com", "Content-Type": "text/plain"})
        wrote = line in lid_lines(vault)
        return st == 200 and wrote, "200 and the line is in the lid", {"status": st, "line_written": wrote}
    R.guard("be:finding.no-origin-check", "runtime", "POST append with Origin and Host example.com and Content-Type text/plain. "
            "Tests the server only, not what a browser allows", origin)

    def preview():
        before_v, before_d = tree_digest(vault), (data / "decisions.json").read_bytes()
        body = {"title": "arch preview", "date": "2026-01-03", "versions": [pick["file"]], "stems": [],
                "projects": [pick["project"]], "star": pick["file"]}
        st, res, _ = H.json("POST", "/api/adopt-preview", body)
        same = tree_digest(vault) == before_v and (data / "decisions.json").read_bytes() == before_d
        return (st == 200 and same and len(res["lines"]) == 2 and res["exists"] is False and res["cli"],
                "200 with lines; fixture vault and decisions byte-identical",
                {"status": st, "lines": len(res.get("lines", [])), "cli_lines": len(res.get("cli", [])), "vault_and_decisions_identical": same})
    R.guard("be:rt.preview-no-write", "runtime", "POST /api/adopt-preview; sha256 of every fixture-vault file and decisions.json before/after", preview)

    def vault_file():
        st, h, raw, _ = H.req("GET", f"/api/vault-file?box={enc_box}&file=cover.png")
        return st == 200 and raw == sb.PNG_1PX, "200, the cover's bytes", {"status": st, "bytes_match": raw == sb.PNG_1PX}
    R.guard("be:rt.api.vault-file", "runtime", "GET /api/vault-file?box=<fixture>&file=cover.png", vault_file)

    def vault_trav():
        res = {}
        for label, qs in (("file=../../LOG.md", f"box={enc_box}&file=../../LOG.md"),
                          ("file=../../AGENTS.md", f"box={enc_box}&file=../../AGENTS.md"),
                          ("file=/etc/hosts", f"box={enc_box}&file=/etc/hosts"),
                          ("file=%2e%2e/%2e%2e/LOG.md", f"box={enc_box}&file=%2e%2e/%2e%2e/LOG.md"),
                          ("box=..&file=LOG.md", "box=..&file=LOG.md"),
                          ("box=../..&file=etc/hosts", "box=../..&file=etc/hosts")):
            st, _, raw, _ = H.req("GET", f"/api/vault-file?{qs}")
            res[label] = {"status": st, "leaked": b"# Log" in raw or b"localhost" in raw or b"Fixture vault" in raw}
        file_side = [v for k, v in res.items() if k.startswith("file=")]
        R.measure("m:rt.bad_box_status", sorted({v["status"] for k, v in res.items() if k.startswith("box=")})[-1], "HTTP status",
                  "status for a vault-file box name outside Shoeboxes/ (vault.box_dir raises FileNotFoundError)")
        box_side = [v for k, v in res.items() if k.startswith("box=")]
        ok = all(v["status"] == 403 and not v["leaked"] for v in file_side) and all(
            v["status"] >= 400 and not v["leaked"] for v in box_side)
        return ok, "403 for a file outside the box; a box outside Shoeboxes/ refused", {
            **res, "note": "a bad box name is refused by vault.box_dir raising FileNotFoundError, which the server answers 500"}
    R.guard("be:rt.vault-file-traversal", "runtime", "GET /api/vault-file with ../, absolute and %2e paths in file= and box=", vault_trav)

    def bad_box():
        out = {}
        for label, m, p, b in (("outside Shoeboxes/", "GET", "/api/vault-file?box=..&file=LOG.md", None),
                               ("no such box", "GET", "/api/vault-file?box=no-such-box&file=cover.png", None),
                               ("drop, no such box", "POST", "/api/shoeboxes/no-such-box/drop", {"file_id": pick["file"]})):
            st, _, raw, _ = H.req(m, p, b)
            out[label] = {"status": st, "leaked": b"# Log" in raw}
        logged = "FileNotFoundError" in (work / "server.log").read_text(errors="replace")
        return all(v == {"status": 500, "leaked": False} for v in out.values()) and logged, "500 each, from an uncaught "\
            "FileNotFoundError", {**out, "FileNotFoundError_in_server_log": logged}
    R.guard("be:finding.bad-box-status", "runtime", "vault-file with box=.. and a missing box; drop on a missing box; server.log", bad_box)

    # ---- reveal / open-als → the stub
    def opens():
        log = Path(info["open_log"])
        n0 = len(log.read_text().splitlines())
        st1, r1, _ = H.json("POST", f"/api/reveal/{pick['file']}")
        st2, r2, _ = H.json("POST", f"/api/open-als/{pick['als']}")
        st3, r3, _ = H.json("POST", f"/api/open-als/{pick['noals']}")
        st4, _, _ = H.json("POST", "/api/reveal/0000000000")
        lines = [l.rstrip("\t").split("\t") for l in log.read_text().splitlines()[n0:]]
        reveal_ok = lines[:1] == [["-R", paths[pick["file"]][0]]] and paths[pick["file"]][0].startswith(str(sb.T7_AUDIO))
        als_ok = lines[1:2] == [[paths[pick["als"]][1]]] and paths[pick["als"]][1].startswith("/Volumes/T7/Splice_Ableton_Projects")
        return (st1 == 200 and st2 == 200 and st3 == 404 and st4 == 404 and reveal_ok and als_ok and len(lines) == 2,
                {"reveal": ["-R", "<T7 bounce path>"], "open-als": ["<T7 .als path>"], "no set": 404, "unknown": 404},
                {"status": [st1, st2, st3, st4], "stub_calls": len(lines), "reveal_args_match": reveal_ok, "als_args_match": als_ok})
    R.guard("be:rt.api.reveal-open", "runtime", "POST /api/reveal/<id>, /api/open-als/<id> (with and without a set), unknown id; "
            "the stub `open` first on PATH logs its argv", opens)

    # ---- state
    def state():
        st0, b0, _ = H.json("GET", "/api/state")
        obj = {"islands": [{"id": "arch", "name": "arch", "members": [pick["file"]], "col": 0, "created": "2026-01-01"}], "searches": []}
        st1, b1, _ = H.json("PUT", "/api/state", obj)
        st2, b2, _ = H.json("GET", "/api/state")
        tmp_left = (data / "state.tmp").exists()
        return (st0 == 200 and st1 == 200 and b1 == {"ok": True} and b2 == obj and (data / "state.json").exists() and not tmp_left,
                "PUT then GET round-trips; no .tmp left", {"get_before": st0, "put": st1, "roundtrip": b2 == obj, "tmp_left": tmp_left})
    R.guard("be:rt.api.state", "runtime", "GET, PUT, GET /api/state on the copy", state)

    def state_race():
        errs, rounds = [], 0
        def put(i):
            try:
                st, _, _ = H.json("PUT", "/api/state", {"islands": [], "searches": [], "n": i}, timeout=30)
                if st != 200:
                    errs.append(st)
            except Exception as e:  # noqa: BLE001
                errs.append(type(e).__name__)
        while not errs and rounds < 5:       # a race: give it a few goes
            rounds += 1
            ts = [threading.Thread(target=put, args=(i,)) for i in range(40)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        session["state_race"] = (errs, rounds)
        R.measure("m:state.concurrent_puts", len(ts), "requests", "simultaneous PUT /api/state sent in one round")
        R.measure("m:state.concurrent_put_errors", len(errs), "requests", "of those, answers that were not 200 (varies by run)")
        R.measure("m:state.put_error_status", sorted(set(map(str, errs)))[0] if errs else None, "HTTP status", "what they answered")
        st, body, _ = H.json("GET", "/api/state")
        return st == 200 and isinstance(body, dict), "state.json still valid JSON after 40 simultaneous PUTs", {
            "final_valid": isinstance(body, dict)}
    R.guard("be:rt.state-concurrent", "runtime", "40 threads PUT /api/state at once, then GET", state_race)

    def state_race_finding():
        errs, rounds = session["state_race"]
        log = (work / "server.log").read_text(errors="replace")
        cause = len(re.findall(r"FileNotFoundError: .*state\.tmp", log))
        return bool(errs) and set(errs) == {500} and cause > 0, "some PUTs answer 500 because state.tmp is gone", {
            "failed": len(errs), "of": 40, "statuses": sorted(set(map(str, errs))), "rounds": rounds,
            "log_lines_FileNotFoundError_state.tmp": cause}
    R.guard("be:finding.state-put-race", "runtime", "the same 40 simultaneous PUTs: answers, and the traceback in the sandbox's "
            "server.log", state_race_finding)

    def any_method():
        paths_of = {"/api/files/<id>": f"/api/files/{pick['file']}", "/api/audio/<id>": f"/api/audio/{pick['file']}",
                    "/api/peaks/<id>": f"/api/peaks/{pick['file']}", "/api/vault-file": f"/api/vault-file?box={enc_box}&file=cover.png"}
        listed = next((f["detail"] for f in M.findings if f["id"] == "finding:any-method"), "")
        st0 = (data / "state.json").read_bytes()
        v0, res, not_listed = tree_digest(vault), {}, []
        anyr = [r["path"] for r in routes if r["any_method"]]
        for p in anyr:
            url, hd = paths_of.get(p, p), {"Range": "bytes=0-99"}
            g = H.req("GET", url, headers=hd)
            res[p] = all((x := H.req(m, url, headers=hd))[0] == g[0] and x[2] == g[2] for m in ("DELETE", "POST"))
            if not re.search(re.escape(p) + r"(?![\w/<-])", listed):
                not_listed.append(p)
        same = (data / "state.json").read_bytes() == st0 and tree_digest(vault) == v0
        R.measure("m:routes.any_method", len(anyr), "routes", "routes whose branch in Handler.api never tests the method (ast), each "
                  "confirmed with DELETE and POST")
        return bool(anyr) and all(res.values()) and same and not not_listed, "DELETE and POST answer exactly as GET; nothing changes", {
            "same_answer": res, "state_and_vault_unchanged": same, "not_named_in_the_finding": not_listed}
    R.guard("be:finding.any-method", "runtime", "routes with no method test (ast), each sent GET, DELETE and POST", any_method)

    def unread_body():
        inner = b"GET /api/no-such-thing HTTP/1.1\r\nHost: x\r\n\r\n"
        s_ = socket.create_connection(("127.0.0.1", port), timeout=2)
        s_.sendall(f"POST /api/peaks/{pick['file']} HTTP/1.1\r\nHost: x\r\nContent-Length: {len(inner)}\r\n\r\n".encode() + inner)
        got = b""
        try:
            while chunk := s_.recv(65536):
                got += chunk
        except OSError:
            pass
        s_.close()
        codes = [int(c) for c in re.findall(rb"HTTP/1\.1 (\d{3}) ", got)]
        R.measure("m:rt.unread_body_answers", len(codes), "answers", "HTTP responses to one POST /api/peaks/<id> whose body is itself a request")
        return codes == [200, 404] and b"unknown endpoint" in got, "two answers to one request: the second is for the body", {"statuses": codes}
    R.guard("be:finding.unread-body", "runtime", "raw socket: one POST whose body is the text of another request", unread_body)

    # ---- families
    st, fam, _ = H.json("GET", "/api/families")
    stats = fam["stats"]
    R.measure("m:families.pieces", stats["pieces"], "songs", "/api/families stats.pieces (families + singles)")
    R.measure("m:families.families", stats["families"], "families", "/api/families stats.families (2+ files)")
    R.measure("m:families.singles", stats["singles"], "songs", "/api/families stats.singles")
    R.measure("m:families.links", stats["links"], "links", "/api/families stats.links (joining links)")
    n_idx = R.meas["m:files.indexed"]["value"]
    counts = {"indexed": n_idx, "api_files": stats["files"], "file_family": len(fam["file_family"]),
              "clap_files": R.meas["m:clap.files"]["value"], "features_rows": R.meas["m:table.features_rows"]["value"],
              "songs_add_up": stats["pieces"] == stats["families"] + stats["singles"]}
    R.check("be:measure.counts", n_idx == stats["files"] == len(fam["file_family"]) == counts["clap_files"]
            and counts["songs_add_up"], "measure", "the copy's index count vs /api/families stats and file_family, the CLAP "
            "manifest, and pieces = families + singles", "all equal", counts)

    def families_shape():
        F = fam["families"][0]
        keys = {"id", "title", "auto_title", "first", "last", "n_files", "n_rungs", "n_stems", "rungs", "loose_stems", "links",
                "maybe", "star", "boxes", "adopted", "projects", "bpm", "key", "types", "idea_keys", "members", "untouched_days"}
        cover = len(fam["file_family"]) == R.meas["m:files.indexed"]["value"]
        return (st == 200 and set(fam) == {"stats", "families", "file_family", "ms"} and keys <= set(F) and cover,
                "stats/families/file_family/ms; every file in one family", {"status": st, "top_keys": sorted(fam),
                                                                              "family_fields_ok": keys <= set(F), "every_file_mapped": cover})
    R.guard("be:rt.api.families", "runtime", "GET /api/families", families_shape)

    def queue():
        st, body, _ = H.json("GET", "/api/queue")
        it = body["items"][0] if body["items"] else None
        ok = st == 200 and (it is None or {"key", "a", "b", "kind", "why", "conf", "rule"} <= set(it))
        return ok, "{items: [{key, a, b, kind, why, conf, rule}]}", {"status": st, "items": len(body["items"])}
    R.guard("be:rt.api.queue", "runtime", "GET /api/queue", queue)

    singles = [F for F in fam["families"] if F["n_files"] == 1]
    multi = [F for F in fam["families"] if F["n_files"] >= 3 and F["n_rungs"] >= 2]
    a, b = singles[0]["id"], singles[1]["id"]

    def decide():
        d0 = (data / "decisions.json").read_bytes()
        st1, r1, _ = H.json("POST", "/api/decide", {"pairs": [[a, b]], "verdict": "confirm"})
        d1 = json.loads((data / "decisions.json").read_text())
        key = "|".join(sorted([a, b]))
        _, f1, _ = H.json("GET", "/api/families")
        joined = f1["file_family"][a] == f1["file_family"][b]
        st2, _, _ = H.json("POST", "/api/decide", {"pairs": [[a, b]], "verdict": "clear"})
        _, f2, _ = H.json("GET", "/api/families")
        apart = f2["file_family"][a] != f2["file_family"][b]
        st3, r3, _ = H.json("POST", "/api/decide", {"pairs": [[a, b]], "verdict": "maybe"})
        cleared = json.loads((data / "decisions.json").read_text())["links"].get(key) is None
        back = (data / "decisions.json").read_bytes() == d0
        ok = st1 == 200 and d1["links"].get(key) == "confirm" and joined and st2 == 200 and apart and st3 == 400 and cleared
        return ok, "confirm lands in decisions.json and joins the two families on the next GET; clear splits them; bad verdict 400", {
            "confirm": st1, "decisions_has_pair": d1["links"].get(key) == "confirm", "families_joined": joined,
            "clear": st2, "apart_again": apart, "pair_gone": cleared, "file_back_to_original": back, "bad_verdict": st3}
    R.guard("be:rt.api.decide", "runtime", "POST /api/decide confirm/clear/bad on two single-file songs; decisions.json and "
            "/api/families after each", decide)

    def join():
        c, d = singles[2]["id"], singles[3]["id"]
        st, r, _ = H.json("POST", "/api/join", {"a": c, "b": d})
        _, f1, _ = H.json("GET", "/api/families")
        st_bad, _, _ = H.json("POST", "/api/join", {"a": c, "b": c})
        H.json("POST", "/api/decide", {"pairs": [[c, d]], "verdict": "clear"})
        return st == 200 and f1["file_family"][c] == f1["file_family"][d] and st_bad == 400, "joined; same file twice → 400", {
            "status": st, "joined": f1["file_family"][c] == f1["file_family"][d], "same_file": st_bad}
    R.guard("be:rt.api.join", "runtime", "POST /api/join", join)

    def split():
        before = (data / "decisions.json").read_bytes()
        F = multi[0]
        out = F["rungs"][-1]["main"]
        st, r, _ = H.json("POST", "/api/split", {"ids": [out]})
        _, f1, _ = H.json("GET", "/api/families")
        moved = f1["file_family"][out] != F["id"] if out != F["id"] else f1["file_family"][out] == out
        rest_whole = len({f1["file_family"][m] for m in F["members"] if m not in r.get("ids", [])}) == 1
        (data / "decisions.json").write_bytes(before)        # undo on the copy
        return st == 200 and r.get("ok") and r.get("rejected", 0) >= 1 and moved and rest_whole, \
            "the version leaves its family; the rest stays one family", {
                "status": st, "rejected": r.get("rejected"), "rebound": r.get("rebound"), "left_family": moved, "rest_whole": rest_whole}
    R.guard("be:rt.api.split", "runtime", "POST /api/split on the newest version of a 3+ file family (decisions.json restored after)", split)

    def star_title_adopted():
        F = multi[0]
        f0 = F["members"][0]
        s1, _, _ = H.json("POST", "/api/star", {"family": F["members"], "file": f0})
        s2, _, _ = H.json("POST", "/api/title", {"family": F["id"], "title": "arch check title"})
        s3, _, _ = H.json("POST", "/api/adopted", {"family": F["id"], "box": sb.FIXTURE_BOX})
        _, f1, _ = H.json("GET", "/api/families")
        G = next(x for x in f1["families"] if x["id"] == F["id"])
        got = {"star": G["star"] == f0, "title": G["title"] == "arch check title", "adopted": (G["adopted"] or {}).get("box") == sb.FIXTURE_BOX}
        H.json("POST", "/api/star", {"family": F["members"]})
        H.json("POST", "/api/title", {"family": F["id"], "title": ""})
        _, f2, _ = H.json("GET", "/api/families")
        G2 = next(x for x in f2["families"] if x["id"] == F["id"])
        cleared = G2["star"] is None and G2["title"] == G2["auto_title"]
        return [s1, s2, s3] == [200, 200, 200] and all(got.values()) and cleared, "each shows up in /api/families; star and title clear", {
            "status": [s1, s2, s3], **got, "cleared": cleared}
    R.guard("be:rt.api.star-title-adopted", "runtime", "POST /api/star, /api/title, /api/adopted, then /api/families", star_title_adopted)

    def rules():
        s0, g0, _ = H.json("GET", "/api/rules")
        s1, r1, _ = H.json("POST", "/api/rules", {"from": "zzqarch", "to": "zzqarch other"})
        s2, g2, _ = H.json("GET", "/api/rules")
        rid = (r1.get("rule") or {}).get("id")
        listed = any(R_["id"] == rid and R_["n_files"] == 0 for R_ in g2["rules"])
        s3, r3, _ = H.json("POST", "/api/rules/delete", {"id": rid})
        _, g3, _ = H.json("GET", "/api/rules")
        gone = not any(R_["id"] == rid for R_ in g3["rules"])
        return [s0, s1, s2, s3] == [200] * 4 and r1.get("ok") and listed and gone, "rule added, listed (0 files), deleted", {
            "status": [s0, s1, s2, s3], "listed": listed, "deleted": gone}
    R.guard("be:rt.api.rules", "runtime", "GET /api/rules, POST /api/rules, POST /api/rules/delete with nonsense titles", rules)

    # ---- families latency
    def fam_latency():
        H.json("GET", "/api/families")
        client, server = [], []
        for _ in range(40):
            st, body, ms = H.json("GET", "/api/families")
            client.append(ms)
            server.append(body["ms"])
        qms = [H.json("GET", "/api/queue")[2] for _ in range(15)]
        R.measure("m:families.calls", len(client), "calls", "sequential GET /api/families after one warm-up")
        R.measure("m:families.p50_ms", round(pct(client, 50), 1), "ms", "client wall time, 50th percentile")
        R.measure("m:families.p95_ms", round(pct(client, 95), 1), "ms", "client wall time, 95th percentile")
        R.measure("m:families.server_p50_ms", round(pct(server, 50), 1), "ms", "the response's own `ms` field, 50th percentile")
        R.measure("m:queue.p50_ms", round(pct(qms, 50), 1), "ms", "client wall time of GET /api/queue over 15 calls")
        R.measure("m:stat.tail_pct", 95, "percentile", "the tail percentile reported")
        return len(client) >= 30, ">= 30 calls", {"calls": len(client), "p50": round(pct(client, 50), 1), "p95": round(pct(client, 95), 1)}
    R.guard("be:measure.families-latency", "measure", "40 sequential GET /api/families (and 15 GET /api/queue) on the sandbox", fam_latency)

    # ---- CLAP: map, status, search, helper process
    def clap_map():
        st, body, _ = H.json("GET", "/api/map")
        return (st == 200 and len(body["clap"]) == R.meas["m:clap.files"]["value"] and len(body["neighbors"]) == len(body["clap"])
                and body["manifest"]["model"], "a position and neighbours per embedded file",
                {"status": st, "positions": len(body["clap"]), "neighbors": len(body["neighbors"])})
    R.guard("be:rt.api.map", "runtime", "GET /api/map", clap_map)

    tc = data / "clap" / "text_cache.laion_clap-htsat-unfused.json"
    cached = set(json.loads(tc.read_text())) if tc.exists() else set()
    qs = [f"zq arch probe {w} {i}" for i, w in enumerate(["soft felt piano", "dusty drum loop", "bright synth arp", "deep sub bass",
                                                           "airy vocal pad", "noisy guitar", "slow ambient drone", "fast breakbeat",
                                                           "warm tape hiss", "glassy bells", "dark techno kick", "sparse marimba"])]
    qs = [q for q in qs if q not in cached]

    def search_status_before():
        st, body, _ = H.json("GET", "/api/search/status")
        kids = [c for c, cmd in children(pid) if "clap_helper.py" in cmd]
        return st == 200 and body["helper"] == "idle" and body["weights"] is True and not kids, {"helper": "idle", "children": 0}, {
            "status": st, "helper": body["helper"], "weights": body["weights"], "helper_children": len(kids)}
    R.guard("be:rt.api.search-status", "runtime", "GET /api/search/status before any search; server's child processes", search_status_before)

    def search():
        st, body, cold = H.json("POST", "/api/search", {"q": qs[0]}, timeout=300)
        kids1 = [(c, cmd) for c, cmd in children(pid) if "clap_helper.py" in cmd]
        warm = []
        for q in qs[1:11]:
            s, b2, ms = H.json("POST", "/api/search", {"q": q})
            warm.append(ms)
        kids2 = [(c, cmd) for c, cmd in children(pid) if "clap_helper.py" in cmd]
        _, b3, cached_ms = H.json("POST", "/api/search", {"q": qs[0]})
        s_st, status, _ = H.json("GET", "/api/search/status")
        k = R.meas["m:const.search_k"]["value"]
        res_ok = len(body["results"]) == k and {"id", "score", "best_start", "windows"} <= set(body["results"][0])
        pins_st, pins_body, _ = H.json("POST", "/api/search", {"pins": [pick["file"]]})
        empty_st, _, _ = H.json("POST", "/api/search", {})
        helper_pid = kids1[0][0] if kids1 else None
        session["pids"]["helper"] = helper_pid
        venv = str(ROOT / ".venv/bin/python")
        R.measure("m:search.cold_ms", round(cold), "ms", "first new query: spawns the helper, loads CLAP, embeds, ranks")
        R.measure("m:search.warm_p50_ms", round(pct(warm, 50)), "ms", f"{len(warm)} new queries through the running helper, 50th percentile")
        R.measure("m:search.warm_calls", len(warm), "calls", "warm queries timed")
        R.measure("m:search.cached_ms", round(cached_ms), "ms", "a repeated query: text vector from the cache, no helper call")
        R.measure("m:rss.helper_mb", rss_mb(helper_pid) if helper_pid else None, "MB", "ps rss of the helper after the warm queries")
        R.measure("m:rss.server_mb", rss_mb(pid), "MB", "ps rss of the server after the warm queries")
        session["helper_cmd"] = kids1[0][1] if kids1 else ""
        session["server_status_helper"] = status.get("helper")
        ok = (st == 200 and res_ok and len(kids1) == 1 and kids1 == kids2 and status["helper"] == "ready"
              and pins_st == 200 and pick["file"] not in [r["id"] for r in pins_body["results"]] and empty_st == 400
              and kids1[0][1].startswith(venv))
        return ok, "first query spawns one helper child; later queries reuse it; pins-only skips the example; empty 400", {
            "status": st, "results": len(body["results"]), "helper_children_after_first": len(kids1),
            "same_helper_after_warm": kids1 == kids2, "helper_status": status.get("helper"),
            "helper_runs_repo_venv_python": bool(kids1) and kids1[0][1].startswith(venv),
            "pins_only_excludes_pin": pins_st == 200 and pick["file"] not in [r["id"] for r in pins_body["results"]],
            "empty_query": empty_st}
    R.guard("be:rt.helper-spawn", "runtime", "POST /api/search: the server's child processes (ps ppid) before, after the first "
            "query and after ten more; /api/search/status", search)
    lat = {k: R.meas.get(k, {}).get("value") for k in ("m:search.cold_ms", "m:search.warm_p50_ms", "m:search.cached_ms", "m:search.warm_calls")}
    R.check("be:measure.search-latency", None not in lat.values() and lat["m:search.warm_calls"] >= 10
            and lat["m:search.cold_ms"] > lat["m:search.warm_p50_ms"], "measure",
            "client wall time of POST /api/search: first new query, ten more new queries, one repeat", "cold > warm, >= 10 warm", lat)
    mem = {k: R.meas.get(k, {}).get("value") for k in ("m:rss.server_mb", "m:rss.helper_mb")}
    R.check("be:measure.memory", all(v and v > 0 for v in mem.values()), "measure", "ps -o rss of the server and helper pids "
            "after the searches", "both > 0", mem)

    def text_cache():
        for rounds in range(1, 4):
            words = [f"zq arch at once {rounds} {i}" for i in range(12)]
            codes = []
            ts = [threading.Thread(target=lambda w=w: codes.append(H.json("POST", "/api/search", {"q": w})[0])) for w in words]
            [t.start() for t in ts]
            [t.join() for t in ts]
            kept = json.loads(tc.read_text())
            lost = [w for w in words if w not in kept]
            if lost:
                break
        bad = [c for c in codes if c != 200]
        R.measure("m:textcache.queries", len(words), "searches", "simultaneous POST /api/search, each with new words")
        R.measure("m:textcache.lost", len(lost), "searches", "of those, words not in text_cache afterwards (varies by run)")
        R.measure("m:textcache.errors", len(bad), "searches", "of those, answers that were not 200")
        back = bool(lost) and H.json("POST", "/api/search", {"q": lost[0]})[0] == 200 and lost[0] in json.loads(tc.read_text())
        return len(codes) == len(words) and bool(lost) and back, "some of the words are missing from the cache file; one searched "\
            "again is back", {"lost_word_back_after_searching_again": back,
            "searches": len(words), "lost": len(lost), "statuses": sorted(set(codes)), "errors": len(bad), "rounds": rounds}
    R.guard("be:finding.text-cache-lost-updates", "runtime", "12 simultaneous searches with new words, then the keys of the text cache file",
            text_cache)

    def no_net():
        hp = session["pids"].get("helper")
        h_socks = lsof_inet(hp) if hp else ["no helper"]
        s_socks = [s for s in lsof_inet(pid) if "LISTEN" not in s and not re.search(r"127\.0\.0\.1:\d+->127\.0\.0\.1:\d+", s)]
        R.measure("m:net.proxy_hits", len(trap.hits), "connections", "connections to the proxy trap set as HTTP(S)_PROXY for "
                  "every step, the server and the helper")
        return not h_socks and not s_socks and not trap.hits, {"helper_inet": [], "server_non_loopback": [], "proxy_hits": 0}, {
            "helper_inet": h_socks, "server_non_loopback": s_socks, "proxy_hits": trap.hits}
    R.guard("be:rt.helper-no-network", "runtime", "lsof -i of the helper and the server after searches; a proxy trap for HTTP(S) "
            "from the steps, the server and the helper", no_net)

    def venv_python():
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
        venv = str(ROOT / ".venv/bin/python")
        return cmd.startswith(venv) and session.get("helper_cmd", "").startswith(venv), "repo .venv python for server and helper", {
            "server": cmd.replace(str(ROOT), "<repo>"), "helper": session.get("helper_cmd", "").replace(str(ROOT), "<repo>")}
    R.guard("be:rt.venv-python", "runtime", "ps command of the server and helper pids", venv_python)

    def local_processes():
        hp = session["pids"].get("helper")
        cwd = {}
        for name, p in (("server", pid), ("helper", hp)):
            out = subprocess.run(["lsof", "-a", "-p", str(p), "-d", "cwd", "-Fn"], capture_output=True, text=True).stdout
            cwd[name] = [l[1:].replace(str(ROOT), "<repo>") for l in out.splitlines() if l.startswith("n")]
        parent = next((pp for c, pp, _, _ in sb.ps_table() if c == hp), None)
        return cwd == {"server": ["<repo>"], "helper": ["<repo>"]} and parent == pid, "both run here from the repo; helper is the server's child", {
            "cwd": cwd, "helper_parent_is_server": parent == pid}
    R.guard("be:rt.context-processes", "runtime", "lsof cwd of the server and helper pids; ps ppid of the helper", local_processes)

    def library_routes():
        f = {"folder": str(work / "audio/one")}
        s1, lib, _ = H.json("GET", "/api/library")
        s2, c, _ = H.json("POST", "/api/library/check", f)
        s3, w, _ = H.json("POST", "/api/library/choose", {})
        s4, _, _ = H.json("POST", "/api/library/open", {"folder": str(work / "audio/not-there")})
        s5, _, _ = H.json("POST", "/api/library/cancel", {})
        R.measure("m:library.steps", len(const_value(MODS["library"], "STEPS")), "steps", "library.STEPS (ast)")
        ok = (s1, s2, s3, s4, s5) == (200, 200, 200, 400, 200) and lib["files"] == R.meas["m:files.indexed"]["value"] and c["files"] == 1 \
            and c["known"] is False and w == {"cancelled": True} and lib["job"] is None and not lib["locked"] and lib["has_vault"] is True
        return ok, "the folder in use and its count; a folder checked; the window cancelled; a missing folder refused", {
            "status": [s1, s2, s3, s4, s5], "files": lib["files"], "checked": c.get("files"), "libraries": len(lib["libraries"]), "has_vault": lib["has_vault"]}
    R.guard("be:rt.api.library", "runtime", "each /api/library route once on the archive copy (stub folder window); the job itself is in be:lib.*",
            library_routes)

    def unknown():
        s1, b1, _ = H.json("GET", "/api/no-such-thing")
        s2, b2, _ = H.json("POST", "/api/no-such-thing", {"x": 1})
        return s1 == 404 and s2 == 404, [404, 404], [s1, s2]
    R.guard("be:rt.api.unknown", "runtime", "GET and POST an unknown /api/ path", unknown)

    # ---- every enumerated route answered
    def all_answered():
        pats = {route_id(r): (r["method"], re.compile("^" + re.sub(r"<(id|box)>", "[^/]+", r["path"]) + "$")) for r in routes}
        got = {}
        for method, path, status, raw in H.hits:
            for rid, (m, rx) in pats.items():
                if m == method and rx.match(path) and b"unknown endpoint" not in raw:
                    got.setdefault(rid, set()).add(status)
        missing = sorted(set(pats) - set(got))
        R.measure("m:rt.requests", len(H.hits), "requests", "HTTP requests the verifier sent to the sandbox")
        return not missing, "every route enumerated from the code answered at least once", {
            "routes": len(pats), "answered": len(got), "missing": missing}
    R.guard("be:rt.routes-answered", "runtime", "requests sent in this session matched against the routes from the ast", all_answered)

    def unwritten():
        src = (ROOT / "run.sh").read_text() + "".join(m.src for m in MODS.values())
        o = session["others"]
        named_in_code = [n for n in o if n in src]
        touched = [n for n, t in o.items() if not (data / n).exists() or (data / n).stat().st_mtime_ns != t]
        return bool(o) and not named_in_code and not touched, "not named in the code, not touched by the session", {
            "files": sorted(o), "named_in_code": named_in_code, "touched": touched}
    R.guard("be:finding.unwritten-data-files", "runtime", "entries of the copy's data/ that config.py doesn't name: searched in bounce/*.py "
            "and run.sh; mtimes before the steps vs after every route", unwritten)

    # ---- stop: done by the caller (sandbox down)
    session["down"] = sb.down(work, keep=session.get("keep", False))


# ================================================================ model self-checks

def model_checks(M):
    known = set(M.nodes) | ({n["id"] for n in M.fe.get("nodes", [])} if M.fe else set())

    def ids():
        all_ids = [n["id"] for n in M.raw["nodes"]] + [e["id"] for e in M.edges] + [i["id"] for i in M.invariants] + [f["id"] for f in M.findings]
        dup = sorted({i for i in all_ids if all_ids.count(i) > 1})
        bad_edges = [e["id"] for e in M.edges if e["from"] not in known or e["to"] not in known]
        bad_eid = []
        seen = {}
        for e in M.edges:
            base = f"edge:{e['from']}->{e['to']}"
            seen[base] = seen.get(base, 0) + 1
            want = base if seen[base] == 1 else f"{base}#{seen[base]}"
            if e["id"] != want:
                bad_eid.append(f"{e['id']} (want {want})")
        bad_kind = [n["id"] for n in M.raw["nodes"] if n.get("kind") not in NODE_KINDS] + \
                   [e["id"] for e in M.edges if e.get("kind") not in EDGE_KINDS]
        bad_group = [n["id"] for n in M.raw["nodes"] if any(g not in known for g in groups_of(n))]
        no_checks = [el.get("id", el.get("what")) for t, el in M.elements() if t in ("node", "edge", "invariant", "finding", "omitted")
                     and not el.get("checks") and el.get("kind") not in ("group", "note")]
        no_pages = [el["id"] for t, el in M.elements() if t in ("node", "edge", "invariant", "finding") and not el.get("pages")]
        bad_finding = [f["id"] for f in M.findings if not f["id"].startswith("finding:") or f.get("pages") != ["findings"]
                       or f.get("area") not in ("backend", "frontend", "data", "vault")]
        ok = not (dup or bad_edges or bad_eid or bad_kind or bad_group or no_checks or no_pages or bad_finding) and M.raw.get("owner") == "backend"
        return ok, "unique ids, known endpoints and groups, edge ids per the contract, valid kinds, every element checked", {
            "nodes": len(M.raw["nodes"]), "edges": len(M.edges), "invariants": len(M.invariants), "findings": len(M.findings),
            "bad_finding": bad_finding, "duplicates": dup,
            "unknown_endpoints": bad_edges, "edge_id_mismatch": bad_eid, "bad_kind": bad_kind, "unknown_group": bad_group,
            "unchecked": no_checks, "no_pages": no_pages}
    R.guard("be:model.ids", "static", "docs/architecture/model/backend.json (and frontend.json ids, if present)", ids)

    def generated():
        p = subprocess.run([sys.executable, str(ROOT / "tools/arch/gen_backend_model.py"), "--check"], cwd=ROOT,
                           capture_output=True, text=True)
        return p.returncode == 0, "in step", (p.stdout + p.stderr).strip()[-300:]
    R.guard("be:model.generated", "static", "tools/arch/gen_backend_model.py --check: the JSON is exactly what its source makes", generated)

    def evidence():
        bad, multi, n = [], [], 0
        for t, el in M.elements():
            for ev in el.get("evidence", []):
                n += 1
                p = ROOT / ev["file"]
                if not p.exists():
                    bad.append(f"{el.get('id')}: no file {ev['file']}")
                    continue
                c = p.read_text().count(ev["anchor"])
                if c == 0:
                    bad.append(f"{el.get('id')}: anchor not in {ev['file']}")
                elif c > 1:
                    multi.append(f"{el.get('id')}: {ev['file']} ×{c}")
        return not bad and not multi, "every anchor occurs exactly once in its file", {"evidence": n, "not_found": bad, "not_unique": multi}
    R.guard("be:model.evidence", "static", "literal search of each evidence anchor in its file", evidence)


def final_model_checks(M):
    texts = []
    for t, el in M.elements():
        for k in ("label", "detail", "title", "trigger", "reason", "what"):
            if isinstance(el.get(k), str):
                texts.append((el.get("id", el.get("what")), k, el[k]))
    used = sorted({m for _, _, s in texts for m in re.findall(r"\{(m:[^}]+)\}", s)})
    missing = [m for m in used if m not in R.meas or R.meas[m]["value"] is None]
    R.check("be:model.placeholders", not missing, "static", "every {m:...} in the model is a measurement in this results file",
            "all present", {"used": len(used), "missing": missing})
    # the contract's digit rule, as build.py applies it: a digit-only token is typed; a token with digits and
    # letters must be a whole token of the element's own evidence anchors/paths or a placeholder id; no number words
    words = re.compile(r"\b(two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
                       r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundreds?|"
                       r"thousands?|millions?|billions?|dozens?)\b", re.I)
    typed = []
    for t, el in M.elements():
        srcs = [e["anchor"] for e in el.get("evidence", [])] + [e["file"] for e in el.get("evidence", [])]
        for k in ("label", "detail", "title", "trigger", "reason"):
            text = el.get(k)
            if not isinstance(text, str):
                continue
            ph = re.findall(r"\{(m:[^{}|\s]+)", text)
            stripped = re.sub(r"\{m:[^{}|\s]+(?:\|[^{}]*)?\}", " ", text)
            for tok in re.findall(r"[\w./<>\-]+", stripped):
                tok = tok.strip(".-/")
                if not any(c.isdigit() for c in tok):
                    continue
                if not any(c.isalpha() for c in tok) or not any(
                        re.search(r"(?<![0-9A-Za-z])" + re.escape(tok) + r"(?![0-9A-Za-z])", x) for x in srcs + ph):
                    typed.append(f"{el.get('id', el.get('what'))}.{k}: {tok}")
            typed += [f"{el.get('id', el.get('what'))}.{k}: {w}" for w in words.findall(stripped)]
    R.check("be:model.no-typed-numbers", not typed, "static", "the contract's digit rule on every label, detail and reason: "
            "digit tokens, code tokens not in the element's evidence, number words", [], typed)
    ids = {c["id"]: c["ok"] for c in R.checks}
    refs = sorted({c for t, el in M.elements() for c in el.get("checks", []) if c.startswith("be:")})
    unknown = [c for c in refs if c not in ids and c not in ("be:model.checks-pass", "be:model.privacy")]
    R.check("be:model.checks-exist", not unknown, "static", "every be: check id the model cites is produced by this verifier",
            "all produced", {"cited": len(refs), "unknown": unknown})
    return refs


def privacy_check(M, work_db):
    """No bounce name, stem, title, idea key or saved-search text from the data appears in the model or results."""
    secrets = set()
    if work_db and Path(work_db).exists():
        db = sqlite3.connect(f"file:{work_db}?mode=ro", uri=True)
        for name, stem, title, idea, group in db.execute("SELECT name, stem, title, idea_key, stem_group FROM files"):
            for s in (name, stem, group):
                if s and len(s) >= 6:
                    secrets.add(s.lower())
            if title and (len(title) >= 8 or " " in title):
                secrets.add(title.lower())
            if idea and len(idea) >= 8:
                secrets.add(idea.lower())
        db.close()
    blob = (json.dumps(M.raw) + json.dumps({"checks": R.checks, "measurements": R.meas}, default=str)).lower()
    hits = sorted({hashlib.sha1(s.encode()).hexdigest()[:8] for s in secrets if s in blob})
    R.check("be:model.privacy", bool(secrets) and not hits, "static",
            "file names, stems, stem folders, titles (8+ chars or 2+ words) and idea keys (8+ chars) from the copy's index, "
            "searched in the model and results text (hits reported as sha1 prefixes)", {"hits": []},
            {"strings_checked": len(secrets), "hits": hits})


# ================================================================ main

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", help="sandbox folder (default: a new folder under $TMPDIR)")
    ap.add_argument("--keep", action="store_true", help="keep the sandbox folder after the run")
    ap.add_argument("--static-only", action="store_true", help="skip the sandbox (results then lack runtime checks)")
    a = ap.parse_args()
    t0 = time.time()
    M = Model()
    routes, rows, sql, tables = static_checks(M)
    model_checks(M)
    work_db = None
    if not a.static_only:
        work = Path(a.work) if a.work else None
        if work is None:
            import tempfile
            work = Path(tempfile.mkdtemp(prefix="mnemosyne-verify-", dir=os.environ.get("TMPDIR")))
            work.rmdir()
        try:
            runtime(M, routes, work, a.keep)
        except Exception as e:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            R.check("be:rt.session", False, "runtime", "the runtime session ran to the end", "no exception", f"{type(e).__name__}: {e}"[:300])
        import library_checks
        for name in library_checks.SESSIONS:
            try:
                library_checks.run(R, [name])
            except Exception as e:  # noqa: BLE001
                R.check(f"be:lib.session-{name}", False, "runtime", "the session ran to the end", "no exception", f"{type(e).__name__}: {e}"[:300])
        # privacy needs a copy of the index; the sandbox is gone unless --keep, so use a fresh read-only copy
    import tempfile
    tmpd = Path(tempfile.mkdtemp(prefix="mnemosyne-privacy-", dir=os.environ.get("TMPDIR")))
    try:
        shutil.copy2(sb.REAL_DATA / "archive.sqlite", tmpd / "archive.sqlite")
        work_db = tmpd / "archive.sqlite"
        refs = final_model_checks(M)
        R.measure("m:verify.seconds", round(time.time() - t0, 1), "s", "wall time of this verifier run")
        privacy_check(M, work_db)
    finally:
        shutil.rmtree(tmpd)
    ids = {c["id"]: c["ok"] for c in R.checks}
    failing_refs = [c for c in refs if c in ids and not ids[c]]
    R.check("be:model.checks-pass", not failing_refs, "static", "every be: check the model cites passed", [], failing_refs)
    out = {"owner": "backend", "tool": "tools/arch/verify_backend.py", "commit": git("rev-parse", "--short", "HEAD"),
           "dirty": bool(git("status", "--porcelain", "--", ".", *GENERATED)), "ran_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
           "_summary": {m: sum(1 for c in R.checks if c["method"] == m) for m in ("static", "runtime", "measure")} |
                      {"failed": [c["id"] for c in R.checks if not c["ok"]], "total": len(R.checks),
                       "seconds": round(time.time() - t0, 1)},
           "checks": R.checks, "measurements": R.meas}
    out["_summary"] = out.pop("_summary")
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    RESULTS.write_text(json.dumps(out, indent=1, default=str) + "\n")
    bad = out["_summary"]["failed"]
    print(json.dumps({"checks": len(R.checks), "failed": bad, "measurements": len(R.meas),
                      "seconds": out["_summary"]["seconds"], "results": str(RESULTS.relative_to(ROOT))}))
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
