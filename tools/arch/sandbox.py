"""A throwaway Mnemosyne server for architecture checks: copies of data/, a synthetic vault, a stub `open`.

    uv run python tools/arch/sandbox.py up [--work DIR] [--fresh]
        --fresh: no data at all, as on a first run
        prints ONE JSON line: {"url", "port", "pid", "work", "data", "vault", "open_log", "t7_before", ...}
        and returns at once; the server keeps running in the background (its own session).
    uv run python tools/arch/sandbox.py down --work DIR [--keep]
        stops the server and its CLAP helper, snapshots the T7 again, prints ONE JSON line:
        {"t7_unchanged": true, "files_checked": n, "changed": [], ...}; removes DIR unless --keep.

What `up` does (docs/architecture/CONTRACT.md, "The sandbox"):
  - copies data/ to DIR/data (the real data/ is only read). If there's an index at its top (the first folder used),
    that library is the sandbox's current one, whatever is in use in the app; then runs bounce.migrate on the copy.
    It keeps the settings' own_names, which the index was read with (none there yet: SANDBOX_OWN_NAMES="name ...");
  - puts a stub `osascript` on PATH, so POST /api/library/choose never opens a window: it logs to DIR/choose.log, waits
    while DIR/choose-wait exists, then answers the path in DIR/choose.txt, or "User canceled" if there is none;
  - makes small folders of synthetic audio in DIR/audio (see AUDIO) to choose from;
  - writes a synthetic vault DIR/vault (Shoeboxes/<one fake box>, LOG.md, AGENTS.md; nothing from a real vault);
  - puts a stub `open` first on PATH (DIR/bin/open) that appends its arguments to DIR/open.log;
  - points SHOEBOX_STATE at DIR/shoebox-state;
  - reads the `shoebox` CLI's source (ast) and uses the real CLI only if every write `shoebox new` can make
    lands under SHOEBOX_VAULT or SHOEBOX_STATE; otherwise a stub CLI through BOUNCE_SHOEBOX_CLI;
  - picks a free loopback port that is never 8417;
  - snapshots the archive's audio folder (relative path, size, mtime_ns) to DIR/t7-before.json;
  - starts `python -m bounce.server` (the repo venv's python) and waits until /api/files answers.

verify_backend.py imports this module (prepare/start/stop/down and the ast helpers below).
Nothing here prints a bounce name: changed T7 files are reported by their app id (sha1 of the path, 10 hex).
"""
import argparse
import ast
import hashlib
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REAL_DATA = ROOT / "data"



def archive_folder():
    """The audio folder the index at the top of data/ belongs to (read-only look), or None without one."""
    import sqlite3
    db = REAL_DATA / "archive.sqlite"
    if not db.exists():
        return None
    c = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True)
    r = c.execute("SELECT path, rel FROM files LIMIT 1").fetchone()
    c.close()
    return Path(r[0][:-len(r[1]) - 1]) if r else None


T7_AUDIO = archive_folder()          # the originals every sandbox session must leave alone
SHOEBOX_CLI = Path.home() / ".local/bin/shoebox"
USER_PORT = 8417
AUDIO = {"one": 1, "two": 2, "three": 3, "five": 5, "other": 3, "bad": 2, "empty": 0}   # folder: readable files in it
MARKER = ".mnemosyne-sandbox"
FIXTURE_BOX = "20260101 fixture box"
CLI_ENV = {"vault": "SHOEBOX_VAULT", "state": "SHOEBOX_STATE"}

PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def emit(obj):
    print(json.dumps(obj), flush=True)


def err(*a):
    print(*a, file=sys.stderr, flush=True)


# ---------------------------------------------------------------- ast: what an expression's path comes from
# Shared with verify_backend.py. roots() follows names back through assignments (in the function, then the
# module) and returns markers: "config.X" (an attribute of bounce/config.py), "mod:NAME" (a module-level name),
# "env:VAR" (os.environ.get("VAR", ...)), "param:NAME" (a function parameter), "key:K" (row["K"]), "call:F".

WRITE_METHODS = {"write_text", "write_bytes", "mkdir", "touch", "unlink", "rmdir", "rename", "symlink_to",
                 "hardlink_to", "chmod"}
WRITE_FUNCS = {"np.save", "np.savez", "np.savez_compressed", "shutil.move", "shutil.copy", "shutil.copy2",
               "shutil.copytree", "shutil.rmtree", "os.remove", "os.unlink", "os.rename", "os.replace",
               "os.makedirs", "os.mkdir", "os.rmdir"}
EXEC_FUNCS = {"subprocess.run", "subprocess.Popen", "subprocess.call", "subprocess.check_call",
              "subprocess.check_output", "os.system", "os.execv", "os.execvp"}


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


class Scope:
    """Assignments in one module: module-level names, and per function its locals and parameters."""

    def __init__(self, tree, config_alias="config"):
        self.tree = tree
        self.config_alias = config_alias
        self.module = {}
        self.funcs = {}
        for node in tree.body:
            self._collect(node, self.module)
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                loc = {}
                for sub in node.body:
                    for n in ast.walk(sub):
                        self._collect(n, loc, deep=False)
                params = {a.arg for a in node.args.args + node.args.kwonlyargs}
                self.funcs.setdefault(node.name, []).append((node, loc, params))
        self.xresolver = None      # optional: dotted call name -> set of roots (calls into other modules)
        self._parents = {}

    def _parent_map(self, fn):
        if id(fn) not in self._parents:
            pm = {}
            for n in ast.walk(fn):
                for c in ast.iter_child_nodes(n):
                    pm[id(c)] = n
            self._parents[id(fn)] = pm
        return self._parents[id(fn)]

    @staticmethod
    def _binds(target, name):
        if isinstance(target, ast.Name):
            return target.id == name
        if isinstance(target, (ast.Tuple, ast.List)):
            return any(Scope._binds(t, name) for t in target.elts)
        return False

    def reaching(self, fn, use):
        """The value(s) last assigned to the Name `use` before it, on the path from the function's start
        (nearest preceding plain assignment in an enclosing block, or the for/with that binds it). None: unknown."""
        pm = self._parent_map(fn)
        name, node = use.id, use
        while node is not fn and id(node) in pm:
            parent = pm[id(node)]
            if isinstance(parent, (ast.For, ast.comprehension)) and self._binds(parent.target, name) \
                    and node is not parent.iter:
                return [parent.iter]
            if isinstance(parent, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
                for g in parent.generators:
                    if self._binds(g.target, name):
                        return [g.iter]
            if isinstance(parent, ast.With):
                for it in parent.items:
                    if it.optional_vars is not None and self._binds(it.optional_vars, name):
                        return [it.context_expr]
            for field in ("body", "orelse", "finalbody"):
                stmts = getattr(parent, field, None)
                if isinstance(stmts, list) and any(st is node for st in stmts):
                    idx = next(i for i, st in enumerate(stmts) if st is node)
                    for st in reversed(stmts[:idx]):
                        if isinstance(st, ast.Assign) and any(self._binds(t, name) for t in st.targets):
                            return [st.value]
                        if isinstance(st, ast.AnnAssign) and self._binds(st.target, name) and st.value:
                            return [st.value]
            node = parent
        return None

    @staticmethod
    def _collect(node, into, deep=True):
        def put(target, value):
            if isinstance(target, ast.Name):
                into.setdefault(target.id, []).append(value)
            elif isinstance(target, (ast.Tuple, ast.List)):
                for t in target.elts:
                    put(t, value)
        if isinstance(node, ast.Assign):
            for t in node.targets:
                put(t, node.value)
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and node.value is not None:
            put(node.target, node.value)
        elif isinstance(node, (ast.For, ast.comprehension)):
            put(node.target, node.iter)
        elif isinstance(node, ast.withitem) and node.optional_vars is not None:
            put(node.optional_vars, node.context_expr)
        elif isinstance(node, ast.NamedExpr):
            put(node.target, node.value)

    def func_returns(self, name):
        out = []
        for fn, _, _ in self.funcs.get(name, []):
            for n in ast.walk(fn):
                if isinstance(n, (ast.Return, ast.Yield)) and n.value is not None:
                    out.append((n.value, fn))
        return out

    PATH_METHODS = {"with_suffix", "with_name", "resolve", "expanduser", "absolute", "joinpath", "relative_to"}
    PATH_FUNCS = {"Path", "str", "os.path.join", "os.fspath", "pathlib.Path", "urllib.parse.quote", "os.walk",
                  "sorted", "list", "reversed", "next", "open", "whole"}      # whole: bounce/steps.py

    def roots(self, expr, fn=None, depth=0, seen=None):
        """Markers for what the path `expr` is built on. `a / b` follows a only (b is a name inside it);
        row["k"] gives key:k (not where the row came from); x.method() follows x; Path(x), str(x) follow x;
        a call to a function of this module follows what it returns; any other call is call:<name>."""
        seen = seen if seen is not None else set()
        if expr is None or depth > 12:
            return set()
        loc, params = ({}, set())
        if fn is not None:
            for f, l, p in self.funcs.get(fn.name, []):
                if f is fn:
                    loc, params = l, p
        out = set()
        if isinstance(expr, ast.Attribute):
            d = dotted(expr)
            if d and d.startswith(self.config_alias + "."):
                out.add("config." + d.split(".", 2)[1])
                return out
            return self.roots(expr.value, fn, depth + 1, seen)
        if isinstance(expr, ast.Name):
            key = (id(fn), id(expr))
            if key in seen:
                return out
            seen.add(key)
            reach = self.reaching(fn, expr) if fn is not None and expr.id in loc else None
            if reach is not None:
                for v in reach:
                    out |= self.roots(v, fn, depth + 1, seen)
                return out
            if expr.id in params:
                out.add("param:" + expr.id)
                return out
            if expr.id in loc:
                for v in loc[expr.id]:
                    out |= self.roots(v, fn, depth + 1, seen)
                return out
            if expr.id in params:
                return out
            if expr.id in self.module:
                out.add("mod:" + expr.id)
                for v in self.module[expr.id]:
                    out |= self.roots(v, None, depth + 1, seen)
                return out
            return {"name:" + expr.id}
        if isinstance(expr, ast.BinOp):
            return self.roots(expr.left, fn, depth + 1, seen)
        if isinstance(expr, ast.IfExp):
            return self.roots(expr.body, fn, depth + 1, seen) | self.roots(expr.orelse, fn, depth + 1, seen)
        if isinstance(expr, ast.Call):
            d = dotted(expr.func) or ""
            if d in ("os.environ.get", "os.getenv") and expr.args and isinstance(expr.args[0], ast.Constant):
                out.add("env:" + str(expr.args[0].value))
                for a in expr.args[1:]:
                    out |= self.roots(a, fn, depth + 1, seen)
                return out
            if self.xresolver is not None and d:
                r = self.xresolver(d)
                if r is not None:
                    return r
            if d in self.PATH_FUNCS:
                return self.roots(expr.args[0], fn, depth + 1, seen) if expr.args else out
            if isinstance(expr.func, ast.Name) and expr.func.id in self.funcs:
                out.add("call:" + expr.func.id)
                for v, f in self.func_returns(expr.func.id):
                    out |= self.roots(v, f, depth + 1, seen)
                return out
            if isinstance(expr.func, ast.Attribute) and (expr.func.attr in self.PATH_METHODS or
                                                         isinstance(expr.func.value, (ast.Name, ast.Attribute, ast.BinOp, ast.Subscript, ast.Call))
                                                         and d.split(".")[0] not in ("os", "json", "subprocess", "np", "re", "shutil", "sqlite3", "urllib")):
                return self.roots(expr.func.value, fn, depth + 1, seen)
            return {"call:" + (d or "?")}
        if isinstance(expr, ast.Subscript):
            if isinstance(expr.slice, ast.Constant) and isinstance(expr.slice.value, str):
                return {"key:" + expr.slice.value}
            return self.roots(expr.value, fn, depth + 1, seen)
        if isinstance(expr, ast.Constant):
            return out
        if isinstance(expr, ast.Starred):
            return self.roots(expr.value, fn, depth + 1, seen)
        for child in ast.iter_child_nodes(expr):
            out |= self.roots(child, fn, depth + 1, seen)
        return out


def io_sites(scope):
    """Every write, read and exec call in a module: [{op, kind, fn, line, call, target}]."""
    out = []
    for fn_name, defs in scope.funcs.items():
        for fn, _, _ in defs:
            for n in ast.walk(fn):
                if not isinstance(n, ast.Call):
                    continue
                d = dotted(n.func) or ""
                meth = n.func.attr if isinstance(n.func, ast.Attribute) else None
                site = None
                if meth in WRITE_METHODS:
                    site = ("write", meth, n.func.value)
                elif meth == "replace" and len(n.args) == 1:          # Path.replace(target), not str.replace(a, b)
                    site = ("write", "replace", n.func.value)
                elif meth == "open" or d == "open":
                    mode = None
                    margs = n.args if meth == "open" else n.args[1:]
                    if margs and isinstance(margs[0], ast.Constant):
                        mode = margs[0].value
                    for k in n.keywords:
                        if k.arg == "mode" and isinstance(k.value, ast.Constant):
                            mode = k.value.value
                    target = n.func.value if meth == "open" else (n.args[0] if n.args else None)
                    site = ("write" if mode and any(c in mode for c in "wax+") else "read", f"open:{mode or 'r'}", target)
                elif d in WRITE_FUNCS:
                    site = ("write", d, n.args[0] if n.args else None)
                elif d in EXEC_FUNCS:
                    site = ("exec", d, n.args[0] if n.args else None)
                elif meth in ("read_text", "read_bytes", "glob", "iterdir", "stat", "exists", "is_file", "is_dir"):
                    site = ("read", meth, n.func.value)
                elif d in ("np.load", "os.walk", "sqlite3.connect"):
                    site = ("read" if d != "sqlite3.connect" else "db", d, n.args[0] if n.args else None)
                if site:
                    op, kind, target = site
                    out.append({"op": op, "kind": kind, "fn": fn_name, "line": n.lineno, "call": n,
                                "target": target, "roots": scope.roots(target, fn) if target is not None else set(),
                                "fn_node": fn})
    return out


def call_graph(scope, start):
    """Module-level functions reachable from `start` by plain-name calls."""
    todo, seen = [start], set()
    while todo:
        f = todo.pop()
        if f in seen or f not in scope.funcs:
            continue
        seen.add(f)
        for fn, _, _ in scope.funcs[f]:
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in scope.funcs:
                    todo.append(n.func.id)
    return seen


def shoebox_cli_isolation(path=SHOEBOX_CLI):
    """Read the shoebox CLI and decide whether `shoebox new` writes only under SHOEBOX_VAULT / SHOEBOX_STATE.

    Returns {"isolated": bool, "reason": str, "writes": [...], "execs": [...], "reachable": [...]}."""
    try:
        src = Path(path).resolve().read_text()
        tree = ast.parse(src)
    except (OSError, SyntaxError) as e:
        return {"isolated": False, "reason": f"cannot read the CLI: {e!r}", "writes": [], "execs": [], "reachable": []}
    scope = Scope(tree, config_alias="__none__")
    # the env vars that move its two write roots
    anchors = {}
    for name, env in (("VAULT", CLI_ENV["vault"]), ("STATE", CLI_ENV["state"])):
        vals = scope.module.get(name, [])
        anchors[name] = bool(vals) and all(f"env:{env}" in scope.roots(v) for v in vals)
    reach = call_graph(scope, "cmd_new")
    sites = [s for s in io_sites(scope) if s["fn"] in reach]
    writes, execs, bad = [], [], []
    for s in sites:
        if s["op"] == "exec" or (isinstance(s["call"].func, ast.Name) and s["call"].func.id == "run"):
            execs.append(f"{s['fn']}:{s['line']}")
            bad.append(f"runs a process at {s['fn']}:{s['line']}")
            continue
        if s["op"] != "write":
            continue
        under = sorted(r[4:] for r in s["roots"] if r in ("mod:VAULT", "mod:STATE"))
        writes.append({"fn": s["fn"], "line": s["line"], "kind": s["kind"], "under": under})
        if not under:
            bad.append(f"{s['kind']} at {s['fn']}:{s['line']} is not under VAULT or STATE")
    # functions called by name that run processes (the CLI's own run() wrapper)
    for f in reach:
        for fn, _, _ in scope.funcs.get(f, []):
            for n in ast.walk(fn):
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "run":
                    bad.append(f"calls run() in {f}")
    if not all(anchors.values()):
        bad.append(f"write roots not both env-overridable: {anchors}")
    if "cmd_new" not in scope.funcs:
        bad.append("no cmd_new")
    reason = ("every write reachable from cmd_new is under SHOEBOX_VAULT or SHOEBOX_STATE, and it runs no process"
              if not bad else "; ".join(bad))
    return {"isolated": not bad, "reason": reason, "writes": writes, "execs": execs, "reachable": sorted(reach)}


# ---------------------------------------------------------------- snapshots

def file_id(rel):
    return hashlib.sha1(rel.encode()).hexdigest()[:10]


def snapshot(root):
    """{rel: [size, mtime_ns]} for every file under root (hidden ones too), and the folders."""
    files, dirs = {}, []
    if root is None:
        return {"root": None, "mounted": True, "files": {}, "dirs": []}
    root = Path(root)
    if not root.is_dir():
        return {"root": str(root), "mounted": False, "files": {}, "dirs": []}
    for dirpath, dirnames, filenames in os.walk(root):
        for d in dirnames:
            dirs.append(os.path.relpath(os.path.join(dirpath, d), root))
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            files[os.path.relpath(p, root)] = [st.st_size, st.st_mtime_ns]
    return {"root": str(root), "mounted": True, "files": files, "dirs": sorted(dirs)}


def compare(before, after):
    """Changed paths, as app-style ids (never names)."""
    changed = []
    b, a = before["files"], after["files"]
    for rel in sorted(set(b) | set(a)):
        if b.get(rel) != a.get(rel):
            kind = "added" if rel not in b else "removed" if rel not in a else "modified"
            changed.append({"id": file_id(rel), "change": kind})
    for rel in sorted(set(before["dirs"]) ^ set(after["dirs"])):
        changed.append({"id": file_id(rel), "change": "dir " + ("added" if rel in after["dirs"] else "removed")})
    return changed


# ---------------------------------------------------------------- fixture

def _fixture_lid(link_path):
    item = ""
    if link_path:
        item = f"- 2026-01-01 · [fixture link](file://{urllib.parse.quote(str(link_path))}) · fixture\n"
    return f"""---
type: shoebox
stage: seed
aliases: []
created: 2026-01-01 09:00
updated: 2026-01-01 09:00
bpm: 120
key: "C minor"
cover: "[[cover.png]]"
ableton: []
tags:
  - shoebox
---

# fixture box

## The feeling
A synthetic box made by tools/arch/sandbox.py.

## In the box
%% One line per item %%
{item}
## Production
%% nothing yet %%

## Threads
%% none %%
"""


def make_fixture_vault(vault, db_path):
    """A synthetic vault: one box (with a cover and one link to an indexed file), LOG.md, AGENTS.md."""
    import sqlite3
    link = None
    try:
        c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        r = c.execute("SELECT path FROM files WHERE missing=0 ORDER BY id LIMIT 1").fetchone()
        link = r[0] if r else None
        c.close()
    except sqlite3.Error:
        pass
    box = vault / "Shoeboxes" / FIXTURE_BOX
    box.mkdir(parents=True)
    (box / f"{FIXTURE_BOX}.md").write_text(_fixture_lid(link))
    (box / "cover.png").write_bytes(PNG_1PX)
    (vault / "LOG.md").write_text("# Log\n\n## [2026-01-01] fixture | made\n- A synthetic vault for architecture checks.\n")
    (vault / "AGENTS.md").write_text("# Fixture vault\n\nSynthetic. Nothing here comes from a real vault.\n")


STUB_OPEN = """#!/bin/sh
# sandbox stub for macOS `open`: log the arguments (tab-separated), open nothing
for a in "$@"; do printf '%s\\t' "$a"; done >> "{log}"
printf '\\n' >> "{log}"
exit 0
"""

WRAP_SHOEBOX = '''"""sandbox wrapper: runs the {mode} `shoebox` command, and can be told to fail. For this sandbox's vault only (a
preview runs the command on a stand-in, which always works), {work}/shoebox-fail says how:
  box    the command fails before it makes anything
  half   it makes the box, then fails
  lines  it works, but the new box's folder can't be written to afterwards"""
import os, pathlib, subprocess, sys
work = pathlib.Path({work!r})
flag = work / "shoebox-fail"
how = flag.read_text().strip() if flag.exists() and os.environ.get("SHOEBOX_VAULT") == str(work / "vault") else ""
if how == "box":
    sys.exit("shoebox: told to fail")
r = subprocess.run([sys.executable, {cli!r}, *sys.argv[1:]], capture_output=True, text=True)
sys.stderr.write(r.stderr)
if how == "half":
    sys.exit("shoebox: told to fail halfway")
sys.stdout.write(r.stdout)
if how == "lines" and r.returncode == 0:
    os.chmod(pathlib.Path(r.stdout.strip().splitlines()[-1]).parent, 0o555)
sys.exit(r.returncode)
'''

STUB_OSASCRIPT = """#!/bin/sh
# sandbox stub for `osascript`: stands in for the Mac's folder window, opens nothing
echo open >> "{work}/choose.log"
while [ -e "{work}/choose-wait" ]; do sleep 0.1; done
if [ -s "{work}/choose.txt" ]; then cat "{work}/choose.txt"; exit 0; fi
echo "execution error: User canceled. (-128)" >&2
exit 1
"""

STUB_SHOEBOX = '''#!/usr/bin/python3
"""sandbox stub for `shoebox new`: makes a lid in $SHOEBOX_VAULT/Shoeboxes and prints its path."""
import datetime as dt, os, re, sys
from pathlib import Path
args = sys.argv[1:]
assert args[0] == "new"
title = args[1]
date = args[args.index("--date") + 1] if "--date" in args else f"{dt.date.today():%Y%m%d}"
name = f"{date} " + re.sub(r'[\\\\/:#^\\[\\]|*"<>?]', "-", title).strip()
d = Path(os.environ["SHOEBOX_VAULT"]) / "Shoeboxes" / name
d.mkdir(parents=True)
now = f"{dt.datetime.now():%Y-%m-%d %H:%M}"
(d / f"{name}.md").write_text(f"---\\ntype: shoebox\\nstage: seed\\ncreated: {now}\\nupdated: {now}\\nableton: []\\n---\\n\\n# {title}\\n\\n## The feeling\\n\\n## In the box\\n\\n## Production\\n\\n## Threads\\n")
print(d / f"{name}.md")
'''


def write_wav(path, seed, seconds=3.0, rate=22050):
    """A short synthetic sound, different for each seed: a chord with a pulse and some noise."""
    import wave
    import numpy as np
    rng = np.random.default_rng(seed)
    x = np.arange(int(rate * seconds)) / rate
    y = sum(np.sin(2 * np.pi * f * x) for f in rng.uniform(80, 1800, 4)) / 4
    y = y * (0.4 + 0.6 * (np.sin(2 * np.pi * rng.uniform(1, 5) * x) > 0)) + rng.normal(0, rng.uniform(0.01, 0.15), len(x))
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(y * 0.5, -1, 1) * 32767).astype("<i2").tobytes())


def make_audio(root):
    """The folders in AUDIO, under root. "bad" also holds a file that isn't audio at all, and a note."""
    seed = 1
    for name, n in AUDIO.items():
        (root / name).mkdir(parents=True)
        for i in range(n):
            write_wav(root / name / f"2026010{i + 1}_{name}tune{'abcde'[i]}.wav", seed, 2.5 + 0.37 * seed)
            seed += 1
    (root / "bad" / "20260103_broken.wav").write_bytes(b"this is not audio")
    (root / "bad" / "notes.txt").write_text("not audio either")


# ---------------------------------------------------------------- processes

def free_port():
    for _ in range(50):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        if port != USER_PORT:
            return port
    raise RuntimeError("no free port")


def get(url, timeout=5):
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.status, r.read()


def ps_table():
    """[(pid, ppid, pgid, command)] for every process."""
    out = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,pgid=,command="], capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines():
        parts = line.split(None, 3)
        if len(parts) >= 3:
            rows.append((int(parts[0]), int(parts[1]), int(parts[2]), parts[3] if len(parts) > 3 else ""))
    return rows


def descendants(pid, table=None):
    table = table or ps_table()
    kids, todo = [], [pid]
    while todo:
        p = todo.pop()
        for c, pp, _, cmd in table:
            if pp == p and c not in kids:
                kids.append(c)
                todo.append(c)
    return kids


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # a zombie still answers kill(0); ask ps
    st = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(st) and not st.startswith("Z")


# ---------------------------------------------------------------- up / down

def prepare(work=None, fresh=False):
    """Copy data (not when fresh), make the fixture vault, audio and stubs, snapshot the T7. Returns the info dict
    (no server yet)."""
    if work is None:
        work = Path(tempfile.mkdtemp(prefix="mnemosyne-sandbox-", dir=os.environ.get("TMPDIR")))
    work = Path(work).resolve()
    if work.exists() and any(work.iterdir()):
        raise SystemExit(f"{work} is not empty")
    if work == ROOT or work in ROOT.parents or work == REAL_DATA or REAL_DATA in work.parents:
        raise SystemExit("refusing to use the repo, a folder above it, or its data folder")
    work.mkdir(parents=True, exist_ok=True)
    (work / MARKER).write_text("made by tools/arch/sandbox.py; `down` may delete this folder\n")
    t0 = time.time()
    if fresh or not REAL_DATA.exists():
        (work / "data").mkdir()
    else:
        shutil.copytree(REAL_DATA, work / "data", symlinks=True)
        settings = work / "data/settings.json"
        if (work / "data/archive.sqlite").exists() and settings.exists():
            own = json.loads(settings.read_text()).get("own_names") or os.environ.get("SANDBOX_OWN_NAMES", "").split()
            settings.write_text(json.dumps({"own_names": own})) if own else settings.unlink()
    make_audio(work / "audio")
    make_fixture_vault(work / "vault", work / "data/archive.sqlite")
    (work / "bin").mkdir()
    stub = work / "bin/open"
    stub.write_text(STUB_OPEN.format(log=work / "open.log"))
    stub.chmod(0o755)
    (work / "open.log").write_text("")
    stub = work / "bin/osascript"
    stub.write_text(STUB_OSASCRIPT.format(work=work))
    stub.chmod(0o755)
    (work / "choose.log").write_text("")
    (work / "shoebox-state").mkdir()
    iso = shoebox_cli_isolation()
    cli = {"mode": "real" if iso["isolated"] else "stub", "reason": iso["reason"], "path": str(SHOEBOX_CLI)}
    if not iso["isolated"]:
        p = work / "bin/shoebox-stub"
        p.write_text(STUB_SHOEBOX)
        p.chmod(0o755)
        cli["path"] = str(p)
    (work / "bin/shoebox.py").write_text(WRAP_SHOEBOX.format(mode=cli["mode"], work=str(work), cli=cli["path"]))
    snap = snapshot(T7_AUDIO)
    (work / "t7-before.json").write_text(json.dumps(snap))
    info = {"work": str(work), "data": str(work / "data"), "vault": str(work / "vault"),
            "open_log": str(work / "open.log"), "audio": str(work / "audio"), "t7_before": str(work / "t7-before.json"),
            "shoebox_state": str(work / "shoebox-state"), "shoebox_cli": cli["mode"],
            "shoebox_cli_reason": cli["reason"], "shoebox_cli_path": cli["path"],
            "t7_files": len(snap["files"]), "prepare_s": round(time.time() - t0, 2)}
    (work / "sandbox.json").write_text(json.dumps(info, indent=1))
    subprocess.run([sys.executable, "-m", "bounce.migrate"], cwd=str(ROOT), env=server_env(work), check=True,
                   stdout=subprocess.DEVNULL)
    return info


def server_env(work, port=None, extra=None):
    work = Path(work)
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOUNCE_")}
    env.update({
        "PATH": f"{work / 'bin'}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "BOUNCE_DATA": str(work / "data"), "BOUNCE_VAULT": str(work / "vault"),
        "SHOEBOX_STATE": str(work / "shoebox-state"), "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONUNBUFFERED": "1",
    })
    env.pop("SHOEBOX_VAULT", None)
    if port is not None:
        env["BOUNCE_PORT"] = str(port)
    env["BOUNCE_SHOEBOX_CLI"] = str(work / "bin/shoebox.py")
    env.update(extra or {})
    return env


def start(work, extra_env=None, wait_s=90):
    """Start the server in its own session; wait for /api/files. Returns the info dict with url/port/pid."""
    work = Path(work).resolve()
    info = json.loads((work / "sandbox.json").read_text())
    if info.get("pid") and alive(info["pid"]):
        raise SystemExit(f"a sandbox server is already running here (pid {info['pid']})")
    port = free_port()
    assert port != USER_PORT
    env = server_env(work, port, extra_env)
    log = open(work / "server.log", "ab")
    t0 = time.time()
    p = subprocess.Popen([sys.executable, "-m", "bounce.server"], cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    log.close()
    url = f"http://127.0.0.1:{port}/"
    info.update(url=url, port=port, pid=p.pid, pgid=os.getpgid(p.pid), python=sys.executable)
    (work / "sandbox.json").write_text(json.dumps(info, indent=1))
    while True:
        if p.poll() is not None:
            tail = (work / "server.log").read_text(errors="replace")[-2000:]
            raise SystemExit(f"server exited with {p.returncode}:\n{tail}")
        try:
            status, _ = get(url + "api/files", timeout=10)
            if status == 200:
                break
        except OSError:
            pass
        if time.time() - t0 > wait_s:
            stop(work)
            raise SystemExit(f"server did not answer /api/files within {wait_s}s")
        time.sleep(0.2)
    info["ready_s"] = round(time.time() - t0, 2)
    (work / "sandbox.json").write_text(json.dumps(info, indent=1))
    return info


def stop(work, grace_s=10):
    """Stop the server and everything in its process group / tree (the CLAP helper). Returns what it stopped."""
    work = Path(work)
    info = json.loads((work / "sandbox.json").read_text())
    pid, pgid = info.get("pid"), info.get("pgid")
    if not pid:
        return {"stopped": [], "orphans": []}
    table = ps_table()
    targets = set(descendants(pid, table)) | {pid}
    if pgid:
        targets |= {p for p, _, g, _ in table if g == pgid}
    targets = {t for t in targets if alive(t)}
    stopped = sorted(targets)
    for sig in (signal.SIGTERM, signal.SIGKILL):
        if pgid:
            try:
                os.killpg(pgid, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for t in list(targets):
            try:
                os.kill(t, sig)
            except ProcessLookupError:
                pass
        t0 = time.time()
        while time.time() - t0 < grace_s and any(alive(t) for t in targets):
            time.sleep(0.1)
        targets = {t for t in targets if alive(t)}
        if not targets:
            break
    left = [p for p, _, g, _ in ps_table() if (pgid and g == pgid) or p in stopped]
    left = [p for p in left if alive(p)]
    info["stopped_at"] = time.time()
    (work / "sandbox.json").write_text(json.dumps(info, indent=1))
    return {"stopped": stopped, "orphans": left}


def down(work, keep=False):
    work = Path(work).resolve()
    if not (work / MARKER).exists():
        raise SystemExit(f"{work} is not a sandbox folder (no {MARKER})")
    res = stop(work)
    before = json.loads((work / "t7-before.json").read_text())
    after = snapshot(T7_AUDIO)
    changed = compare(before, after)
    out = {"t7_unchanged": before["mounted"] and after["mounted"] and not changed,
           "files_checked": len(after["files"]), "changed": changed,
           "stopped": res["stopped"], "orphans": res["orphans"]}
    if not keep:
        subprocess.run(["chmod", "-R", "u+w", str(work)], check=False)      # a check may have left a folder read-only
        shutil.rmtree(work)
        out["removed"] = str(work)
    return out


def up(work=None, extra_env=None, fresh=False):
    info = prepare(work, fresh)
    info.update(start(info["work"], extra_env))
    return info


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    u = sub.add_parser("up")
    u.add_argument("--work")
    u.add_argument("--fresh", action="store_true", help="no data: a first run")
    d = sub.add_parser("down")
    d.add_argument("--work", required=True)
    d.add_argument("--keep", action="store_true")
    sub.add_parser("cli-check", help="print whether the real shoebox CLI is isolated (JSON)")
    a = ap.parse_args()
    if a.cmd == "up":
        info = up(a.work, fresh=a.fresh)
        emit({k: info[k] for k in ("url", "port", "pid", "work", "data", "vault", "audio", "open_log", "t7_before",
                                   "shoebox_state", "shoebox_cli")})
    elif a.cmd == "down":
        emit(down(a.work, a.keep))
    else:
        emit(shoebox_cli_isolation())


if __name__ == "__main__":
    main()
