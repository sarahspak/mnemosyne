"""Write a realistic fixture (model + results + layout) for testing tools/arch/build.py and validate.py.

    uv run python tools/arch/tests/make_fixture.py OUT_DIR

Writes OUT_DIR/{model,results,layout.json} and OUT_DIR/repo, a fake source tree that holds each evidence anchor
on its own line, so these tests don't depend on the app's code. It is generated for each run, not checked in,
because the freshness check compares file times with the results' time. Every node kind, edge kind and page
appears at least once. All values are invented.
"""
import datetime as dt
import json
import sys
import time
from pathlib import Path

E = lambda f, a: {"file": f, "anchor": a}  # noqa: E731
SRV = E("bounce/server.py", 'srv = ThreadingHTTPServer(("127.0.0.1", config.PORT), Handler)')
IMPORTS = E("bounce/server.py", "from . import clap, config, families, vault")
POPEN = E("bounce/clap.py", "p = subprocess.Popen([sys.executable, str(HELPER)]")
STDIN = E("bounce/clap.py", 'p.stdin.write(json.dumps({"texts": texts}) + "\\n")')
SEARCH_POST = E("web/search.js", 'res = await api.post("search", { q, pins: [...pins], unpins: [...unpins], k: 40 });')
APP_SCRIPT = E("web/index.html", '<script type="module" src="app.js"></script>')
D3_SCRIPT = E("web/index.html", '<script src="/vendor/d3-7.9.0.min.js"></script>')
CFG = lambda a: E("bounce/config.py", a)  # noqa: E731


def N(id, kind, pages, label, detail="", ev=(), checks=(), group=None):
    n = {"id": id, "pages": pages, "kind": kind, "label": label, "detail": detail, "evidence": list(ev),
         "checks": list(checks)}
    if group:
        n["group"] = group
    return n


def ED(a, b, kind, pages, label, ev, checks, n=None):
    return {"id": f"edge:{a}->{b}" + (f"#{n}" if n else ""), "pages": pages, "from": a, "to": b, "kind": kind,
            "label": label, "evidence": [ev], "checks": checks}


backend = {
    "owner": "backend",
    "nodes": [
        N("actor:user", "actor", ["context"], "the user", "uses the app in a browser on this Mac", [SRV],
          ["be:server.bind-loopback"]),
        N("grp:context.mac", "group", ["context"], "This Mac"),
        N("grp:context.repo", "group", ["context"], "the repo", group="grp:context.mac"),
        N("grp:context.t7", "group", ["context"], "T7 drive", "read-only",
          [CFG('ABLETON_ROOT = Path(os.environ.get("BOUNCE_ABLETON_ROOT", "/Volumes/T7/Splice_Ableton_Projects"))')],
          group="grp:context.mac"),
        N("ext:ffmpeg", "external", ["context"], "ffmpeg", "AIFF to WAV for Chrome",
          [E("bounce/server.py", 'subprocess.run(["ffmpeg", "-v", "error"')], ["be:exec.ffmpeg"],
          group="grp:context.mac"),
        N("ext:t7-bounces", "external", ["context"], "01_bounced_audio", "{m:t7.files} audio files, read-only",
          [CFG('AUDIO_ROOT = Path(os.environ.get("BOUNCE_AUDIO_ROOT", "/Volumes/T7/01_bounced_audio"))')],
          ["be:inv.t7-unchanged"], group="grp:context.t7"),
        N("proc:server", "process", ["context", "backend"], "bounce.server",
          "ThreadingHTTPServer on loopback, port {m:server.port}", [SRV], ["be:server.bind-loopback"],
          group=["grp:context.repo", "grp:backend.serve"]),
        N("proc:run.sh", "process", ["backend"], "run.sh", "migrate → scan → analyze → fingerprint → embed → serve",
          [E("run.sh", "exec uv run python -m bounce.server")], ["be:runsh.order"]),
        N("proc:clap-helper", "process", ["backend"], "clap_helper.py", "turns search words into CLAP vectors",
          [POPEN], ["be:clap.helper-spawn"]),
        N("grp:backend.serve", "group", ["backend"], "Serving"),
        N("py:server", "module", ["backend"], "server.py", "routes /api/ and serves web/",
          [E("bounce/server.py", "def api(self, method, path, query):")], ["be:modules.py"], group="grp:backend.serve"),
        N("py:families", "module", ["backend"], "families.py", "families, queue, decisions",
          [E("bounce/families.py", 'GET_ROUTES = {"families", "queue", "rules"}')], ["be:modules.py"],
          group="grp:backend.serve"),
        N("py:clap", "module", ["backend"], "clap.py", "CLAP map and text search",
          [E("bounce/clap.py", "def search(body):")], ["be:modules.py"], group="grp:backend.serve"),
        N("py:config", "module", ["backend"], "config.py", "paths and ports, each overridable",
          [CFG('PORT = int(os.environ.get("BOUNCE_PORT", "8417"))')], ["be:modules.py"]),
        N("api:GET /api/families", "endpoint", ["backend"], "GET /api/families",
          ev=[E("bounce/families.py", 'GET_ROUTES = {"families", "queue", "rules"}')], checks=["be:routes"]),
        N("api:POST /api/search", "endpoint", ["backend", "frontend"], "POST /api/search",
          ev=[E("bounce/server.py", 'if path == "search" and method == "POST":')], checks=["be:routes"]),
        N("store:data/archive.sqlite", "store", ["data", "backend"], "archive.sqlite", "the index",
          [CFG('DB = DATA / "archive.sqlite"')], ["be:stores.config"]),
        N("table:files", "table", ["data"], "files", "id · path · ext · duration · ableton_als",
          [E("bounce/scan.py", "CREATE TABLE IF NOT EXISTS files (")], ["be:tables"],
          group="store:data/archive.sqlite"),
        N("table:peaks", "table", ["data"], "peaks", "file_id · peaks ({m:peaks.per_file} per file)",
          [E("bounce/scan.py", "CREATE TABLE IF NOT EXISTS peaks (file_id TEXT PRIMARY KEY, peaks TEXT);")],
          ["be:tables", "be:measure.peaks"], group="store:data/archive.sqlite"),
        N("store:data/decisions.json", "store", ["data", "backend"], "decisions.json",
          "her joins, rejects, stars, titles, rules", [CFG('DECISIONS = DATA / "decisions.json"')],
          ["be:stores.config"]),
        N("store:data/clap/", "store", ["data"], "data/clap/", "emb/<id>.npz · windows.npy · text cache",
          [CFG('CLAP_DIR = DATA / "clap"')], ["be:stores.config"]),
        N("store:models/hf/", "store", ["data"], "models/hf/", "CLAP weights, {m:models.hf_gb|unit}",
          [CFG('HF_HOME = ROOT / "models/hf"')], ["be:stores.config", "be:measure.sizes"]),
        N("note:data.reading", "note", ["data"], "How to read this page", "stores on the left, folders on the right"),
        N("note:measurements.scale", "note", ["measurements"], "Scale",
          "{m:files.indexed} files · {m:songs} songs · {m:families} families",
          [E("bounce/families.py", "def handle(method, path, body, files):")], ["be:measure.scale"]),
        N("note:measurements.speed", "note", ["measurements"], "Families, computed fresh",
          "p50 {m:families.p50_ms} ms · p95 {m:families.p95_ms} ms",
          [E("bounce/families.py", "def handle(method, path, body, files):")], ["be:measure.families"]),
        N("grp:invariants.mac", "group", ["invariants"], "This Mac"),
    ],
    "invariants": [
        {"id": "inv:loopback-only", "pages": ["invariants"], "group": "grp:invariants.mac",
         "label": "The server listens on loopback only", "detail": "bound to {m:server.host}, nothing else answers",
         "evidence": [SRV], "checks": ["be:server.bind-loopback"]},
        {"id": "inv:originals-read-only", "pages": ["invariants"], "label": "Originals on the T7 are never written",
         "detail": "{m:t7.files} files: size and mtime identical before and after a sandbox session",
         "evidence": [E("bounce/scan.py", "read-only walk of the audio folder into SQLite"),
                      CFG('AUDIO_ROOT = Path(os.environ.get("BOUNCE_AUDIO_ROOT", "/Volumes/T7/01_bounced_audio"))')],
         "checks": ["be:inv.t7-unchanged"]},
    ],
    "findings": [
        {"id": "finding:state-race", "pages": ["findings"], "area": "data",
         "label": "Simultaneous saves of state.json fail", "detail": "{m:state.errors} of {m:state.puts} return an error",
         "evidence": [E("bounce/server.py", "tmp = p.with_suffix(\".tmp\")")], "checks": ["be:find.state-race"]},
    ],
    "edges": [
        ED("actor:user", "ext:browser", "call", ["context"], "", APP_SCRIPT, ["be:static.index"]),
        ED("ext:browser", "proc:server", "http", ["context"], "HTTP on port {m:server.port}", SRV,
           ["be:server.bind-loopback"]),
        ED("proc:server", "ext:t7-bounces", "read", ["context"], "audio, read-only",
           E("bounce/server.py", 'return self.send_file(r["path"], AUDIO_TYPES.get(r["ext"]))'), ["be:inv.t7-unchanged"]),
        ED("proc:server", "ext:ffmpeg", "exec", ["context"], "AIFF only",
           E("bounce/server.py", 'subprocess.run(["ffmpeg", "-v", "error"'), ["be:exec.ffmpeg"]),
        ED("proc:run.sh", "proc:server", "spawn", ["backend"], "exec, last stage",
           E("run.sh", "exec uv run python -m bounce.server"), ["be:runsh.order"]),
        ED("py:server", "py:families", "import", ["backend"], "", IMPORTS, ["be:imports.py"]),
        ED("py:server", "py:clap", "import", ["backend"], "", IMPORTS, ["be:imports.py"]),
        ED("py:clap", "proc:clap-helper", "spawn", ["backend"], "Popen", POPEN, ["be:clap.helper-spawn"]),
        ED("py:clap", "proc:clap-helper", "ipc", ["backend"], "JSON lines", STDIN, ["be:clap.helper-ipc"], n=2),
        ED("api:GET /api/families", "py:families", "call", ["backend"], "families.handle()",
           E("bounce/server.py", "return self.reply(families.handle(method, path, body, all_files))"), ["be:routes"]),
        ED("api:POST /api/search", "py:clap", "call", ["backend"], "clap.search()",
           E("bounce/server.py", "return self.reply(clap.search(self.body()))"), ["be:routes"]),
        ED("py:families", "store:data/decisions.json", "write", ["backend"], "save()",
           E("bounce/families.py", "def save(d):"), ["be:stores.writers"]),
        ED("py:server", "store:data/archive.sqlite", "read", ["backend"], "",
           E("bounce/server.py", 'r = db().execute("SELECT path, ext FROM files WHERE id=?", (parts[1],)).fetchone()'),
           ["be:stores.readers"]),
    ],
    "omitted": [{"what": "edge:py:*->py:config", "reason": "every module imports config, so its arrows are left out",
                 "checks": ["be:imports.py"]}],
}

frontend = {
    "owner": "frontend",
    "nodes": [
        N("ext:browser", "external", ["context"], "Chrome", "loads web/ and calls /api/", [APP_SCRIPT],
          ["be:static.index"], group="grp:context.mac"),
        N("web:index.html", "module", ["frontend"], "index.html", "stylesheets, d3, then app.js", [APP_SCRIPT, D3_SCRIPT],
          ["fe:modules"]),
        N("web:vendor/d3", "module", ["frontend"], "d3 (vendored)", "vendor/d3-7.9.0.min.js, no CDN", [D3_SCRIPT],
          ["fe:modules"]),
        N("web:css", "module", ["frontend"], "stylesheets", "style · map · panels · timeline",
          [E("web/index.html", '<link rel="stylesheet" href="style.css">')], ["fe:modules"]),
        N("js:app", "module", ["frontend"], "app.js", "loads everything, owns the tabs and keys",
          [E("web/app.js", 'import * as search from "./search.js";')], ["fe:modules"]),
        N("js:search", "module", ["frontend"], "search.js", "the search box and its results", [SEARCH_POST],
          ["fe:modules"]),
        N("js:lib", "module", ["frontend"], "lib.js", "api.get · api.post · api.put",
          [E("web/lib.js", "const r = await fetch(url, opts);")], ["fe:modules"]),
    ],
    "edges": [
        ED("web:index.html", "js:app", "import", ["frontend"], "", APP_SCRIPT, ["fe:imports"]),
        ED("web:index.html", "web:vendor/d3", "import", ["frontend"], "", D3_SCRIPT, ["fe:imports"]),
        ED("web:index.html", "web:css", "import", ["frontend"], "",
           E("web/index.html", '<link rel="stylesheet" href="style.css">'), ["fe:imports"]),
        ED("js:app", "js:search", "import", ["frontend"], "", E("web/app.js", 'import * as search from "./search.js";'),
           ["fe:imports"]),
        ED("js:search", "js:lib", "import", ["frontend"], "", E("web/search.js", 'import { api, fmtDur } from "./lib.js";'),
           ["fe:imports"]),
        ED("js:search", "api:POST /api/search", "http", ["frontend"], "words and pins", SEARCH_POST, ["fe:endpoints"]),
    ],
    "flows": [
        {"id": "flow:search", "pages": ["flows"], "title": "Search by sound",
         "trigger": "type words in the search box and press Enter",
         "lanes": ["actor:user", "js:search", "proc:server", "py:clap", "proc:clap-helper"],
         "steps": [
             {"from": "actor:user", "to": "js:search", "kind": "call", "label": "presses Enter",
              "evidence": [E("web/search.js", 'if (e.key === "Enter")')], "checks": ["fe:flow.search.request"]},
             {"from": "js:search", "to": "proc:server", "kind": "http", "label": "POST /api/search",
              "evidence": [SEARCH_POST], "checks": ["fe:flow.search.request"]},
             {"from": "proc:server", "to": "py:clap", "kind": "call", "label": "clap.search(body)",
              "evidence": [E("bounce/server.py", "return self.reply(clap.search(self.body()))")],
              "checks": ["fe:flow.search.request"]},
             {"from": "py:clap", "to": "proc:clap-helper", "kind": "ipc", "label": "words as JSON on stdin",
              "evidence": [STDIN], "checks": ["be:clap.helper-ipc"]},
             {"from": "py:clap", "to": "py:clap", "kind": "call", "label": "scores {m:clap.windows} windows",
              "evidence": [E("bounce/clap.py", 'ws = c["W"] @ v')], "checks": ["be:measure.clap"]},
             {"from": "proc:server", "to": "js:search", "kind": "http", "label": "results, best first",
              "evidence": [E("bounce/clap.py", "def search(body):")], "checks": ["fe:flow.search.response"]},
         ]},
        {"id": "flow:load", "pages": ["flows"], "title": "Page load", "trigger": "open the app",
         "lanes": ["actor:user", "web:index.html", "js:app", "proc:server"],
         "steps": [
             {"from": "actor:user", "to": "proc:server", "kind": "http", "label": "GET /",
              "evidence": [E("bounce/server.py", 'return self.send_file(config.WEB / "index.html")')],
              "checks": ["fe:flow.load"]},
             {"from": "web:index.html", "to": "js:app", "kind": "import", "label": "module script",
              "evidence": [APP_SCRIPT], "checks": ["fe:flow.load"]},
             {"from": "js:app", "to": "proc:server", "kind": "http", "label": "GET /api/families",
              "evidence": [E("web/store.js", 'setFamilies(await api.get("families"));')], "checks": ["fe:flow.load"]},
         ]},
    ],
    "omitted": [{"what": "api:GET /api/families", "reason": "called through store.js, which this fixture doesn't draw",
                 "checks": ["fe:endpoints"]}],
}


def C(id, method="static", how="read the code", observed="as modelled", ok=True):
    return {"id": id, "ok": ok, "method": method, "how": how, "expected": observed, "observed": observed}


def results(owner, tool, checks, measurements):
    return {"owner": owner, "tool": tool, "commit": "8d4cb01", "dirty": True,
            "ran_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "checks": checks,
            "measurements": measurements}


be_checks = [C("be:server.bind-loopback", "runtime", "connected to the sandbox server on 127.0.0.1 and LAN ip",
               "127.0.0.1 only"),
             C("be:static.index", "runtime", "GET / returns web/index.html"),
             C("be:inv.t7-unchanged", "runtime", "snapshot before and after the sandbox session", "412 unchanged"),
             C("be:exec.ffmpeg"), C("be:runsh.order"), C("be:clap.helper-spawn", "runtime"),
             C("be:clap.helper-ipc", "runtime"), C("be:modules.py"), C("be:routes"), C("be:stores.config"),
             C("be:tables"), C("be:measure.peaks", "measure"), C("be:measure.sizes", "measure"),
             C("be:measure.scale", "measure"), C("be:measure.families", "measure"), C("be:imports.py"),
             C("be:stores.writers"), C("be:stores.readers"), C("be:measure.clap", "measure"),
             C("be:find.state-race", "runtime", "parallel PUTs on the sandbox", "3 of 20 failed"),
             C("be:complete.modules", how="every bounce/*.py is a py: node")]
be_meas = {"m:server.port": {"value": 8417, "unit": "", "how": "config.PORT"},
           "m:server.host": {"value": "127.0.0.1", "unit": "", "how": "server_address of the bound socket"},
           "m:t7.files": {"value": 412, "unit": "files", "how": "sandbox down"},
           "m:peaks.per_file": {"value": 1200, "unit": "peaks", "how": "len(json.loads(peaks))"},
           "m:models.hf_gb": {"value": 0.61, "unit": "GB", "how": "du models/hf"},
           "m:files.indexed": {"value": 376, "unit": "files", "how": "SELECT count(*) FROM files"},
           "m:songs": {"value": 128, "unit": "songs", "how": "families with a mix"},
           "m:families": {"value": 131, "unit": "families", "how": "GET /api/families"},
           "m:families.p50_ms": {"value": 12.3, "unit": "ms", "how": "20 calls"},
           "m:families.p95_ms": {"value": 24.8, "unit": "ms", "how": "20 calls"},
           "m:state.errors": {"value": 3, "unit": "errors", "how": "parallel PUTs"},
           "m:state.puts": {"value": 20, "unit": "requests", "how": "parallel PUTs"},
           "m:clap.windows": {"value": 5210, "unit": "windows", "how": "windows.npy rows"}}
fe_checks = [C("fe:modules"), C("fe:imports"), C("fe:endpoints"), C("fe:flow.search.request", "runtime"),
             C("fe:flow.search.response", "runtime"), C("fe:flow.load", "runtime"),
             C("fe:complete.endpoints", how="every endpoint called is an api: node")]

PAGE = lambda w, h: {"w": w, "h": h}  # noqa: E731
R = lambda x, y, w, h: {"x": x, "y": y, "w": w, "h": h}  # noqa: E731
layout = {"pages": {
    "context": {
        "_page": PAGE(1500, 760),
        "actor:user": R(40, 320, 160, 64),
        "grp:context.mac": R(240, 120, 940, 540),
        "ext:browser": R(30, 180, 180, 64),
        "grp:context.repo": R(320, 120, 260, 180),
        "proc:server": R(30, 60, 200, 64),
        "ext:ffmpeg": R(350, 400, 180, 56),
        "grp:context.t7": R(640, 120, 270, 180),
        "ext:t7-bounces": R(30, 60, 210, 64),
        "edge:ext:browser->proc:server": {"exit": "R", "entry": "L", "via": []},
        "edge:proc:server->ext:t7-bounces": {"exit": "R", "entry": "L", "via": []},
        "edge:proc:server->ext:ffmpeg": {"exit": "B", "entry": "T", "via": [470], "label_seg": 2},
    },
    "backend": {
        "_page": PAGE(1600, 900),
        "proc:run.sh": R(40, 144, 220, 70),
        "grp:backend.serve": R(370, 110, 700, 270),
        "proc:server": R(30, 40, 200, 64),
        "py:server": R(30, 160, 180, 66),
        "py:families": R(260, 160, 180, 66),
        "py:clap": R(490, 160, 180, 66),
        "py:config": R(40, 300, 200, 66),
        "api:GET /api/families": R(1100, 150, 200, 34),
        "api:POST /api/search": R(1100, 200, 200, 34),
        "proc:clap-helper": R(840, 560, 220, 66),
        "store:data/archive.sqlite": R(360, 560, 200, 62),
        "store:data/decisions.json": R(590, 560, 230, 70),
        "edge:proc:run.sh->proc:server": {"exit": "R", "entry": "L", "via": [], "label_w": 80},
        "edge:py:server->py:families": {"exit": "R", "entry": "L", "via": []},
        "edge:py:server->py:clap": {"exit": "B@0.8", "entry": "B@0.1", "via": [358]},
        "edge:api:GET /api/families->py:families": {"exit": "L", "entry": "T", "via": []},
        "edge:api:POST /api/search->py:clap": {"exit": "L", "entry": "T", "via": []},
        "edge:py:families->store:data/decisions.json": {"exit": "B", "entry": "T", "via": [470], "label_seg": 2},
        "edge:py:server->store:data/archive.sqlite": {"exit": "B@0.3", "entry": "T", "via": [470]},
        "edge:py:clap->proc:clap-helper": {"exit": "B@0.3", "entry": "T@0.3", "via": [440], "label_seg": 2},
        "edge:py:clap->proc:clap-helper#2": {"exit": "B@0.8", "entry": "T@0.8", "via": [440], "label_seg": 2},
    },
    "data": {
        "_page": PAGE(1400, 640),
        "store:data/archive.sqlite": R(40, 120, 520, 220),
        "table:files": R(20, 50, 230, 80),
        "table:peaks": R(270, 50, 230, 80),
        "store:data/decisions.json": R(620, 120, 240, 70),
        "store:data/clap/": R(620, 220, 280, 70),
        "store:models/hf/": R(620, 320, 240, 70),
        "note:data.reading": R(40, 400, 300, 64),
    },
    "frontend": {
        "_page": PAGE(1400, 640),
        "web:index.html": R(40, 200, 180, 66),
        "web:css": R(300, 110, 220, 66),
        "web:vendor/d3": R(300, 200, 220, 66),
        "js:app": R(300, 290, 220, 66),
        "js:search": R(580, 290, 220, 66),
        "js:lib": R(860, 290, 200, 66),
        "api:POST /api/search": R(580, 420, 220, 34),
        "edge:web:index.html->web:css": {"exit": "R", "entry": "L", "via": [260], "bundle": "source"},
        "edge:web:index.html->web:vendor/d3": {"exit": "R", "entry": "L", "via": [260], "bundle": "source"},
        "edge:web:index.html->js:app": {"exit": "R", "entry": "L", "via": [260], "bundle": "source"},
        "edge:js:search->api:POST /api/search": {"exit": "B", "entry": "T", "via": []},
    },
    "flows": {
        "_page": PAGE(1800, 620),
        "flow:search": R(40, 110, 1000, 420),
        "flow:load": R(1070, 250, 640, 280),
    },
    "invariants": {
        "_page": PAGE(1400, 640),
        "grp:invariants.mac": R(40, 110, 460, 160),
        "inv:loopback-only": R(20, 40, 400, 90),
        "inv:originals-read-only": R(560, 150, 420, 90),
    },
    "measurements": {
        "_page": PAGE(1400, 400),
        "note:measurements.scale": R(40, 120, 380, 64),
        "note:measurements.speed": R(460, 120, 380, 64),
    },
    "findings": {
        "_page": PAGE(1400, 400),
        "_areas": {"data": {"x": 40, "y": 90, "w": 300}, "vault": {"x": 500, "y": 90, "w": 300}},  # vault has none
        "finding:state-race": R(40, 120, 420, 80),
    },
}}


def write_sources(root):
    """A fake source tree: every anchor once, on its own line; server.py also repeats one call (an ambiguous anchor)."""
    anchors = {}

    def walk(x):
        if isinstance(x, dict):
            if set(x) == {"file", "anchor"}:
                anchors.setdefault(x["file"], []).append(x["anchor"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)

    walk([backend, frontend])
    for f, found in anchors.items():
        found = list(dict.fromkeys(found))
        lines = [a for a in found if not any(a != b and a in b for b in found)]  # a longer line already holds it
        if f == "bounce/server.py":
            lines += ["self.send_json(first)", "self.send_json(second)"]
        (root / f).parent.mkdir(parents=True, exist_ok=True)
        (root / f).write_text("\n".join(lines) + "\n")


def main(out):
    out = Path(out)
    write_sources(out / "repo")
    (out / "model").mkdir(parents=True, exist_ok=True)
    (out / "results").mkdir(parents=True, exist_ok=True)
    (out / "model/backend.json").write_text(json.dumps(backend, indent=1, ensure_ascii=False))
    (out / "model/frontend.json").write_text(json.dumps(frontend, indent=1, ensure_ascii=False))
    (out / "layout.json").write_text(json.dumps(layout, indent=1))
    time.sleep(0.05)
    (out / "results/backend.json").write_text(json.dumps(results("backend", "tools/arch/verify_backend.py",
                                                                 be_checks, be_meas), indent=1))
    (out / "results/frontend.json").write_text(json.dumps(results("frontend", "tools/arch/verify_frontend.mjs",
                                                                  fe_checks, {}), indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
