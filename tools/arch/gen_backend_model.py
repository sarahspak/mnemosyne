"""The source of docs/architecture/model/backend.json: edit the claims here, never the JSON.

    uv run python tools/arch/gen_backend_model.py            write the model (only if it changed)
    uv run python tools/arch/gen_backend_model.py --check    exit 1 if the JSON isn't what this script makes

It stops if an evidence anchor doesn't occur exactly once in its file, and it numbers edge ids. Whether the
claims are true is verify_backend.py's job: run it after every change here.
"""
import json
import sys
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
nodes, edges, invs, findings, omitted = [], [], [], [], []
_pairs = {}


def ev(file, anchor):
    txt = (ROOT / file).read_text()
    c = txt.count(anchor)
    if c != 1:
        sys.exit(f"anchor occurs {c}x in {file}: {anchor!r}")
    return {"file": file, "anchor": anchor}


def node(id, kind, label, pages, checks, detail=None, group=None, evidence=()):
    n = {"id": id, "pages": pages, "kind": kind, "label": label}
    if group:
        n["group"] = group
    if detail:
        n["detail"] = detail
    n["evidence"] = list(evidence)
    n["checks"] = checks
    nodes.append(n)


def edge(frm, to, kind, label, pages, checks, evidence=()):
    base = f"edge:{frm}->{to}"
    _pairs[base] = _pairs.get(base, 0) + 1
    eid = base if _pairs[base] == 1 else f"{base}#{_pairs[base]}"
    edges.append({"id": eid, "pages": pages, "from": frm, "to": to, "kind": kind, "label": label,
                  "evidence": list(evidence), "checks": checks})


def inv(id, label, detail, checks, evidence):
    invs.append({"id": id, "pages": ["invariants"], "label": label, "detail": detail, "evidence": list(evidence), "checks": checks})


SRV, CFG, LIB = "bounce/server.py", "bounce/config.py", "bounce/library.py"
BIND = ev(SRV, 'srv = ThreadingHTTPServer(("127.0.0.1", config.PORT), Handler)')
C, B, D, I, M = ["context"], ["backend"], ["data"], ["invariants"], ["measurements"]

# ---------------------------------------------------------------- context: trust boundaries, then what's in them
# a node's group may be a list, one per page. CTX: which boundary each context node sits in.
BP, BR = "be:context.boundaries", "be:rt.context-processes"
node("grp:context.mac", "group", "This Mac", C, [BP, "be:rt.bind-loopback"], evidence=[BIND])
node("grp:context.repo", "group", "The repo", C, [BP, BR], group="grp:context.mac",
     evidence=[ev(CFG, "ROOT = Path(__file__).resolve().parent.parent")])
node("grp:context.vault", "group", "The vault", C, [BP], group="grp:context.mac",
     evidence=[ev(CFG, 'VAULT = Path(os.environ.get("BOUNCE_VAULT"')])
node("grp:context.t7", "group", "{m:t7.volume} drive", C, [BP],
     evidence=[ev(CFG, "LIBRARY, AUDIO_ROOT, _dir = _current()")])
CTX = {"mac": ["ext:browser", "ext:shoebox-cli", "ext:ffmpeg", "ext:macos-open", "ext:folder-window"],
       "repo": ["proc:run.sh", "proc:server", "proc:clap-helper", "store:data/", "store:models/hf/"],
       "vault": ["ext:vault"], "t7": ["ext:t7-bounces", "ext:t7-ableton"]}

node("actor:user", "actor", "Musician at this Mac", C, ["be:rt.bind-loopback"],
     "the only user: the server answers on loopback only", evidence=[BIND])
node("ext:browser", "external", "Browser", C, ["be:rt.index", "be:rt.bind-loopback"],
     "loads web/ and calls /api/ over HTTP", evidence=[ev(SRV, 'return self.send_file(config.WEB / "index.html")')])
node("proc:run.sh", "process", "run.sh", C + B, ["be:runsh.stages", "be:lib.always-starts", "be:rt.startup-steps"],
     "runs {m:runsh.stages} modules in order, and the server last · scan, analyze, fingerprint and embed run only when a folder is "
     "chosen and there, and each only does new files · the server starts either way",
     evidence=[ev("run.sh", "if uv run python -m bounce.library; then"), ev("run.sh", "exec uv run python -m bounce.server")])
node("proc:server", "process", "Server process", C, ["be:server.bind-loopback", "be:rt.bind-loopback", "be:context.lifted"],
     "python -m bounce.server · ThreadingHTTPServer on {m:server.bind_host}:{m:config.port_default} · {m:api.routes} API routes",
     evidence=[BIND])
node("proc:clap-helper", "process", "CLAP helper process", C, ["be:clap.helper-spawn", "be:rt.helper-spawn", "be:rt.venv-python"],
     "the repo venv's python running clap_helper.py · started by the first new search, then kept · {m:rss.helper_mb} MB resident",
     evidence=[ev("bounce/clap.py", "p = subprocess.Popen([sys.executable, str(HELPER)], stdin=subprocess.PIPE,")])
node("ext:t7-bounces", "external", "The audio folder (the originals)", C + B, ["be:config.paths", "be:inv.t7-unchanged", "be:inv.no-t7-write-sites", "be:lib.folder-read-only"],
     "chosen in the app, or set by BOUNCE_AUDIO_ROOT · here it's on the {m:t7.volume} · only read: {m:t7.files_checked} files unchanged "
     "by a full sandbox session", evidence=[ev(CFG, "LIBRARY, AUDIO_ROOT, _dir = _current()")])
node("ext:folder-window", "external", "The Mac's folder window", C + B, ["be:subprocess.calls", "be:lib.choose"],
     "osascript, as a child process: one window at a time, closed by cancel · the checks use a stub, so none has opened it for real",
     evidence=[ev(LIB, 'subprocess.Popen(["osascript"')])
node("ext:t7-ableton", "external", "{m:t7.volume}: Ableton projects", C + B, ["be:config.paths", "be:io.reads"],
     "BOUNCE_ABLETON_ROOT · scan matches bounces to sets · adopt-preview lists a project's sets",
     evidence=[ev(CFG, 'ABLETON_ROOT = Path(os.environ.get("BOUNCE_ABLETON_ROOT"')])
node("ext:vault", "external", "Obsidian vault: Shoeboxes/", C + B, ["be:config.paths", "be:rt.api.shoeboxes", "be:inv.vault-write-sites"],
     "BOUNCE_VAULT · one folder per box, its lid <box>.md · the app reads lids and only ever appends a line",
     evidence=[ev(CFG, 'VAULT = Path(os.environ.get("BOUNCE_VAULT"'), ev(CFG, 'BOXES = VAULT / "Shoeboxes"')])
node("ext:shoebox-cli", "external", "shoebox CLI", C + B, ["be:config.paths", "be:subprocess.calls", "be:shoebox-cli.isolated", "be:rt.api.shoebox-new"],
     "BOUNCE_SHOEBOX_CLI · `shoebox new` makes a box: lid + LOG.md entry · writes only under SHOEBOX_VAULT and SHOEBOX_STATE",
     evidence=[ev(CFG, 'SHOEBOX_CLI = Path(os.environ.get("BOUNCE_SHOEBOX_CLI"'),
               ev("bounce/vault.py", 'cmd = ["/usr/bin/python3", str(config.SHOEBOX_CLI), "new", title]')])
node("ext:ffmpeg", "external", "ffmpeg / ffprobe", C + B, ["be:subprocess.calls", "be:rt.api.audio-aiff"],
     "probe and decode for the steps · AIFF to WAV for playback",
     evidence=[ev(SRV, 'subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["path"], str(out)], check=True)')])
node("ext:macos-open", "external", "macOS open", C + B, ["be:subprocess.calls", "be:rt.api.reveal-open"],
     "reveal a bounce in Finder · open its Ableton set in Live",
     evidence=[ev(SRV, 'subprocess.run(["open", "-R", target] if head == "reveal" else ["open", target])')])

# ---------------------------------------------------------------- stores (config.py paths)
node("store:data/", "store", "data/", C, ["be:config.paths", "be:measure.sizes"],
     "BOUNCE_DATA · everything the app writes · {m:size.data_mb} MB · git-ignored",
     evidence=[ev(CFG, 'BASE = Path(os.environ.get("BOUNCE_DATA", ROOT / "data"))'), ev(CFG, 'DATA = BASE / (_dir or "libraries/none")')])
node("grp:data.data", "group", "data/ (BOUNCE_DATA, git-ignored)", D, ["be:config.paths"],
     "{m:size.data_mb} MB", evidence=[ev(CFG, "# Everything the app writes lives under BASE (git-ignored).")])
node("store:models/hf/", "store", "models/hf", C + B + D, ["be:config.paths", "be:deps.in-repo", "be:inv.models-unchanged", "be:measure.sizes"],
     "CLAP weights in the repo · {m:size.models_hf_mb} MB · git-ignored · loaded offline",
     evidence=[ev(CFG, 'HF_HOME = Path(os.environ.get("BOUNCE_HF_HOME", ROOT / "models/hf"))')])
node("store:ignore.txt", "store", "ignore.txt", B + D, ["be:config.paths", "be:io.reads"],
     "BOUNCE_IGNORE · name patterns of bounces the app leaves out · tracked in git",
     evidence=[ev(CFG, 'IGNORE = Path(os.environ.get("BOUNCE_IGNORE"')])
node("store:web/", "store", "web/", B, ["be:config.paths", "be:rt.static-files", "be:rt.static-traversal"],
     "the front end, served read-only as static files", evidence=[ev(CFG, 'WEB = ROOT / "web"')])
G = "grp:data.data"
node("store:data/archive.sqlite", "store", "archive.sqlite", B,       # on the data page: grp:data.archive, with its tables
     ["be:config.paths", "be:sql.schema", "be:measure.sizes"],
     "the SQLite index · {m:size.archive_mb} MB", evidence=[ev(CFG, 'DB = DATA / "archive.sqlite"')])
node("store:data/cache/", "store", "cache/", B + D, ["be:config.paths", "be:rt.api.audio-aiff", "be:measure.sizes"],
     "WAV copies of AIFF bounces (Chrome can't play AIFF) · {m:files.aiff} AIFF indexed · {m:size.cache_mb} MB",
     group=G, evidence=[ev(CFG, 'CACHE = DATA / "cache"')])
node("store:data/clap/", "store", "clap/", B + D, ["be:config.paths", "be:rt.api.map", "be:measure.sizes"],
     "emb/<id>.npz per file · windows.npy ({m:clap.windows} × {m:const.clap_dim}) · files.npy · clap_map.json · "
     "clap_neighbors.json · manifest.json · text_cache · {m:size.clap_mb} MB", group=G, evidence=[ev(CFG, 'CLAP_DIR = DATA / "clap"')])
node("store:data/fingerprints/", "store", "fingerprints/", B + D, ["be:config.paths", "be:measure.sizes"],
     "fp/<id>.npz per file · matches.json ({m:fp.pairs} pairs share audio) · {m:size.fingerprints_mb} MB",
     group=G, evidence=[ev(CFG, 'FP_DIR = DATA / "fingerprints"')])
node("store:data/decisions.json", "store", "decisions.json", B + D, ["be:config.paths", "be:atomic.writes", "be:rt.api.decide"],
     "the user's decisions: links, stars, titles, adopted, rules · {m:size.decisions_kb} kB · written whole (tmp + replace)",
     group=G, evidence=[ev(CFG, 'DECISIONS = DATA / "decisions.json"')])
node("store:data/state.json", "store", "state.json", B + D, ["be:config.paths", "be:atomic.writes", "be:rt.api.state"],
     "islands and saved searches (recipes, not results) · written whole (tmp + replace)",
     group=G, evidence=[ev(CFG, 'STATE_FILE = DATA / "state.json"')])
node("store:data/settings.json", "store", "settings.json", B + D, ["be:config.paths", "be:lib.archive-survives", "be:lib.switch-keeps-writes"],
     "which folder is in use, and each folder's library · written whole, under a lock", group=G,
     evidence=[ev(CFG, 'SETTINGS = BASE / "settings.json"')])
node("note:data.libraries", "note", "One library per folder", D, ["be:lib.archive-survives", "be:lib.other-library"],
     "the index, caches, decisions and state drawn here belong to the first folder used; every other folder has a set of its own in "
     "libraries/<id>/", group=G, evidence=[ev(LIB, 'dir=f"libraries/{i}"')])
node("note:data.other-files", "note", "Not written by the code", D, ["be:finding.unwritten-data-files"],
     "{m:data.other_files} other entries in data/: {m:data.other_names}",
     group=G, evidence=[ev(CFG, "# Everything the app writes lives under BASE (git-ignored).")])

# ---------------------------------------------------------------- tables
node("grp:data.archive", "group", "Tables in archive.sqlite", D, ["be:sql.schema", "be:rt.sql-schema", "be:measure.sizes"],
     "the SQLite index · {m:size.archive_mb} MB", group=G,
     evidence=[ev("bounce/scan.py", 'SCHEMA = """'), ev(CFG, 'DB = DATA / "archive.sqlite"')])
TAB = {
 "files": ("one row per bounce: path, parsed name, probe, Ableton match", "m:table.files_rows"),
 "features": ("librosa features and the librosa map position", "m:table.features_rows"),
 "peaks": ("waveform peaks per file", "m:table.peaks_rows"),
 "neighbors": ("nearest files by librosa", "m:table.neighbors_rows"),
}
sys.path.insert(0, str(ROOT / "tools/arch"))
import verify_backend as vb  # noqa: E402
cols = vb.schema_tables()
for t, (what, m) in TAB.items():
    node(f"table:{t}", "table", t, D, ["be:sql.schema", "be:rt.sql-schema", "be:measure.counts"],
         f"{what} · {{{m}}} rows · columns: " + " · ".join(cols[t]), group="grp:data.archive",
         evidence=[ev("bounce/scan.py", f"CREATE TABLE IF NOT EXISTS {t} (")])

# ---------------------------------------------------------------- backend groups and modules
node("grp:backend.startup", "group", "Startup steps (one process each; run by run.sh, or by library.py for a newly chosen folder)", B, ["be:runsh.stages", "be:subprocess.calls"],
     evidence=[ev("run.sh", "uv run python -m bounce.migrate || exit 1")])
node("grp:backend.server", "group", "Server process (python -m bounce.server)", B, ["be:context.lifted"],
     evidence=[BIND])
node("grp:backend.helper", "group", "CLAP helper process", B, ["be:rt.helper-spawn"],
     evidence=[ev("bounce/clap.py", 'HELPER = Path(__file__).resolve().parent / "clap_helper.py"')])
node("grp:backend.shared", "group", "Shared by steps and server", B, ["be:imports.py"],
     evidence=[ev("bounce/scan.py", "from . import config, names")])
MODS = {
 "migrate": ("grp:backend.startup", "moves prototype-era folders into place and writes the first settings.json, once (safe to re-run)", ["be:io.writes", "be:lib.archive-survives"],
             ev("bounce/migrate.py", "MOVES = [  # (was, now)")),
 "scan": ("grp:backend.startup", "read-only walk + ffprobe into files · applies ignore.txt · tells stems folders from ordinary ones · matches Ableton projects · "
          "{m:files.indexed} files indexed", ["be:io.reads", "be:rt.startup-steps", "be:lib.stem-folders"], ev("bounce/scan.py", "def build_row(path, now):")),
 "analyze": ("grp:backend.startup", "librosa, one listen per new file (first {m:const.analyze_max_s} s): {m:const.n_peaks} peaks, "
             "tempo, key, loudness, timbre · rebuilds the librosa map and {m:const.neighbors_k} neighbours",
             ["be:measure.constants"], ev("bounce/analyze.py", "def build_map(db):")),
 "fingerprint": ("grp:backend.startup", "spectrogram-peak hashes at {m:const.fp_sr_hz} Hz (first {m:const.fp_max_s} s) · "
                 "matches every pair", ["be:measure.constants"], ev("bounce/fingerprint.py", "def match(ids):")),
 "embed": ("grp:backend.startup", "CLAP audio embeddings: up to {m:const.max_windows} windows of {m:const.window_s} s per file · "
           "rebuilds the CLAP map and neighbours", ["be:measure.constants", "be:clap.offline-env"], ev("bounce/embed.py", "def build(rows, n_new, t):")),
 "server": ("grp:backend.server", "HTTP handler: {m:api.routes} routes under /api/ plus static web/ · reads the index itself",
            ["be:routes.complete", "be:server.bind-loopback"], ev(SRV, "class Handler(BaseHTTPRequestHandler):")),
 "families": ("grp:backend.server", "links + the user's decisions into families on every call, never stored · maybe links from "
              "{m:const.maybe_min}, up to {m:const.maybe_shown} shown · the same-song queue · join, split, star, title, rules",
              ["be:measure.constants", "be:rt.api.families"], ev("bounce/families.py", "def compute(files):")),
 "links": ("grp:backend.server", "evidence into links: twin {m:const.twin_conf}, same idea {m:const.version_base} up to "
           "{m:const.version_cap}, stem {m:const.stem_heard} or {m:const.stem_guess}, same project {m:const.same_project} · "
           "a link of {m:const.join} or more joins · builds the adopt preview", ["be:measure.constants"],
           ev("bounce/links.py", "def build_links(files, fp):")),
 "clap": ("grp:backend.server", "CLAP map and text search: score = {m:const.search_window_w} × best window + "
          "{m:const.search_file_w} × file mean · pins +{m:const.pin_w}, unpins −{m:const.unpin_w} · top {m:const.search_k} · "
          "starts the helper", ["be:measure.constants", "be:rt.helper-spawn"], ev("bounce/clap.py", "def _search(body):")),
 "library": ("grp:backend.server", "which audio folder is in use · checks one, runs the {m:library.steps} steps for it as a job, then makes it "
             "current and has the server start again in place", ["be:lib.cancel-retry", "be:lib.restart", "be:lib.refuses"],
             ev(LIB, "def open_folder(text):")),
 "vault": ("grp:backend.server", "reads lids · the only code that writes the vault (one line, then bump updated) · runs "
           "`shoebox new` (timeout {m:const.cli_timeout_s} s)", ["be:inv.vault-write-sites", "be:measure.constants"],
           ev("bounce/vault.py", "def append_to_section(name, section, line):")),
 "clap_helper": ("grp:backend.helper", "long-lived CLAP text encoder: one JSON line in, one out; exits when stdin closes",
                 ["be:clap.helper-spawn"], ev("bounce/clap_helper.py", "for line in sys.stdin:")),
 "config": ("grp:backend.shared", "every path and the port; works out which library this process is for, from settings.json or BOUNCE_*",
            ["be:config.paths", "be:lib.locked"], ev(CFG, "def _current():")),
 "steps": ("grp:backend.shared", "what the steps share: progress lines, files written whole, a map for a handful of files",
           ["be:lib.small-folders", "be:lib.cancel-retry"], ev("bounce/steps.py", "def place(X, **tsne):")),
 "names": ("grp:backend.shared", "reads a file name: dates, bpm, key, version, type words, idea key",
           [], ev("bounce/names.py", 'def parse(stem, folder=""):')),
}
for m, (grp, detail, extra, e) in MODS.items():
    pages = B + (D if m not in ("names", "steps", "vault") else [])     # vault.py touches no store under data/
    node(f"py:{m}", "module", f"{m}.py", pages, ["be:modules.complete"] + extra, detail, group=grp, evidence=[e])
node("note:backend.config-imports", "note", "config.py is imported by every module but analyze, names, steps and clap_helper; steps.py by "
     "the steps and library", B,
     ["be:imports.py"], group="grp:backend.shared", evidence=[ev(CFG, '"""Paths and settings. Override with environment variables')])

# ---------------------------------------------------------------- routes
RG = {"server": ("grp:backend.routes-server", "Files, audio, state: answered in server.py"),
      "vault": ("grp:backend.routes-vault", "Shoeboxes: vault.py"),
      "library": ("grp:backend.routes-library", "The audio folder: library.py"),
      "families": ("grp:backend.routes-families", "Families: families.py"),
      "clap": ("grp:backend.routes-clap", "Sound map and search: clap.py")}
for mod, (gid, label) in RG.items():
    node(gid, "group", label, B, ["be:routes.handlers"], group="grp:backend.server",
         evidence=[ev(SRV, "def api(self, method, path, query):")])
FAM = "bounce/families.py"
ROUTES = [
 ("GET /api/files", "server", "every indexed file, its features and the boxes that link it", ["be:rt.api.files"],
  ev(SRV, 'if head == "files" and len(parts) == 1:')),
 ("GET /api/files/<id>", "server", "one file and its {m:const.neighbors_k} nearest", ["be:rt.api.file-one"],
  ev(SRV, 'if head == "files" and len(parts) == 2:')),
 ("GET /api/audio/<id>", "server", "the audio with HTTP Range · AIFF as a cached WAV", ["be:rt.api.audio", "be:rt.api.audio-aiff"],
  ev(SRV, 'if head == "audio":')),
 ("GET /api/peaks/<id>", "server", "{m:const.n_peaks} waveform peaks", ["be:rt.api.peaks"], ev(SRV, 'if head == "peaks":')),
 ("POST /api/reveal/<id>", "server", "open -R: show the bounce in Finder", ["be:rt.api.reveal-open"],
  ev(SRV, 'if head in ("reveal", "open-als") and method == "POST":')),
 ("POST /api/open-als/<id>", "server", "open: the matched Ableton set in Live", ["be:rt.api.reveal-open"],
  ev(SRV, 'target = r["path"] if head == "reveal" else r["ableton_als"]')),
 ("GET /api/state", "server", "islands and saved searches", ["be:rt.api.state"], ev(SRV, 'if path == "state":')),
 ("PUT /api/state", "server", "replace state.json (tmp + replace)", ["be:rt.api.state", "be:rt.state-concurrent"],
  ev(SRV, 'if method == "PUT":')),
 ("GET /api/shoeboxes", "vault", "every box: stage, bpm, key, feeling, items, linked paths", ["be:rt.api.shoeboxes"],
  ev(SRV, 'if not parts and method == "GET":')),
 ("POST /api/shoeboxes/new", "vault", "runs `shoebox new`", ["be:rt.api.shoebox-new"],
  ev(SRV, 'if parts == ["new"] and method == "POST":')),
 ("POST /api/shoeboxes/<box>/drop", "vault", "one dated line under In the box (file:// link)", ["be:rt.api.drop"],
  ev(SRV, 'parts[1] == "drop"')),
 ("POST /api/shoeboxes/<box>/append", "vault", "one line at the end of a section", ["be:rt.api.append"],
  ev(SRV, 'parts[1] == "append"')),
 ("GET /api/vault-file", "vault", "a file directly inside a box (e.g. its cover)", ["be:rt.api.vault-file", "be:rt.vault-file-traversal"],
  ev(SRV, 'if head == "vault-file":')),
 ("GET /api/library", "library", "the folder in use, the ones used before, the job, and what's missing", ["be:lib.first-run", "be:lib.folder-missing"],
  ev(LIB, 'if method == "GET" and path == "library":')),
 ("POST /api/library/choose", "library", "opens the Mac's folder window and waits for it", ["be:lib.choose", "be:lib.local-only"],
  ev(LIB, 'if method == "POST" and path == "library/choose":')),
 ("POST /api/library/check", "library", "can this folder be used, and how many audio files does it hold?", ["be:lib.refuses", "be:lib.local-only"],
  ev(LIB, 'if method == "POST" and path == "library/check":')),
 ("POST /api/library/open", "library", "starts the job for a folder; one at a time", ["be:lib.cancel-retry", "be:lib.small-folders", "be:lib.local-only"],
  ev(LIB, 'if method == "POST" and path == "library/open":')),
 ("POST /api/library/cancel", "library", "stops the job or closes the window; the folder in use stays", ["be:lib.cancel-retry", "be:lib.local-only"],
  ev(LIB, 'if method == "POST" and path == "library/cancel":')),
 ("GET /api/families", "families", "families, every file's family, stats", ["be:rt.api.families"],
  ev(FAM, 'if method == "GET" and path == "families":')),
 ("GET /api/queue", "families", "the same-song queue, best first", ["be:rt.api.queue"], ev(FAM, 'if method == "GET" and path == "queue":')),
 ("GET /api/rules", "families", "the title rules and how many files each joins", ["be:rt.api.rules"],
  ev(FAM, 'if method == "GET" and path == "rules":')),
 ("POST /api/decide", "families", "confirm, reject or clear file pairs", ["be:rt.api.decide"], ev(FAM, 'if path == "decide":')),
 ("POST /api/join", "families", "a confirmed link that joins a pair of families", ["be:rt.api.join"], ev(FAM, 'if path == "join":')),
 ("POST /api/split", "families", "rejects a version's links to the rest of its family", ["be:rt.api.split"], ev(FAM, 'if path == "split":')),
 ("POST /api/star", "families", "star one version", ["be:rt.api.star-title-adopted"], ev(FAM, 'if path == "star":')),
 ("POST /api/title", "families", "the user's title for a family (empty: back to the file's)", ["be:rt.api.star-title-adopted"],
  ev(FAM, 'if path == "title":')),
 ("POST /api/rules", "families", "add a title rule", ["be:rt.api.rules"], ev(FAM, 'if path == "rules":')),
 ("POST /api/rules/delete", "families", "delete a title rule", ["be:rt.api.rules"], ev(FAM, 'if path == "rules/delete":')),
 ("POST /api/adopt-preview", "families", "the exact lines Adopt would write; writes nothing", ["be:rt.preview-no-write", "be:vault.preview-pure"],
  ev(FAM, 'if path == "adopt-preview":')),
 ("POST /api/adopted", "families", "remember that a family became a box", ["be:rt.api.star-title-adopted"], ev(FAM, 'if path == "adopted":')),
 ("GET /api/map", "clap", "CLAP map positions and neighbours", ["be:rt.api.map"], ev(SRV, 'if path == "map" and method == "GET":')),
 ("POST /api/search", "clap", "text and pins → ranked files with their best windows", ["be:rt.helper-spawn"],
  ev(SRV, 'if path == "search" and method == "POST":')),
 ("GET /api/search/status", "clap", "what's embedded, weights present, helper state", ["be:rt.api.search-status"],
  ev(SRV, 'if path == "search/status" and method == "GET":')),
]
for rid, mod, detail, chk, e in ROUTES:
    node(f"api:{rid}", "endpoint", rid, B + ["frontend"],
         ["be:routes.complete", "be:routes.handlers", "be:rt.routes-answered"] + chk, detail, group=RG[mod][0], evidence=[e])

# ---------------------------------------------------------------- edges: context
edge("actor:user", "ext:browser", "call", "clicks and types", C, ["fe:flow.play.click", "fe:flow.search.post"],
     [ev("web/map.js", 'cv.addEventListener("pointerup", (e) => {'), ev("web/search.js", '$("#m-q").addEventListener("keydown", (e) => {')])
edge("ext:browser", "proc:server", "http", "HTTP on {m:server.bind_host}:{m:config.port_default}", C, ["be:rt.bind-loopback", "be:rt.index"], [BIND])
edge("proc:run.sh", "proc:server", "exec", "last step: exec the server", C, ["be:runsh.stages"], [ev("run.sh", "exec uv run python -m bounce.server")])
L = "be:context.lifted"
edge("proc:run.sh", "ext:t7-bounces", "read", "walk, probe and decode new bounces", C, [L, "be:io.reads", "be:inv.t7-unchanged"],
     [ev("bounce/scan.py", "for dirpath, dirnames, filenames in os.walk(root):")])
edge("proc:run.sh", "ext:t7-ableton", "read", "match bounces to projects", C, [L, "be:io.reads"],
     [ev("bounce/scan.py", "for p in config.ABLETON_ROOT.iterdir():")])
edge("proc:run.sh", "ext:ffmpeg", "exec", "ffprobe and ffmpeg decode", C, [L, "be:subprocess.calls"],
     [ev("bounce/scan.py", '["ffprobe", "-v", "quiet", "-print_format", "json"')])
edge("proc:run.sh", "store:data/", "write", "index, features, fingerprints, embeddings", C, [L, "be:io.writes", "be:rt.startup-steps"],
     [ev("bounce/scan.py", "INSERT INTO files (")])
edge("proc:run.sh", "store:models/hf/", "read", "embed loads CLAP, offline", C, [L, "be:clap.offline-env"],
     [ev("bounce/embed.py", 'os.environ.setdefault("HF_HUB_OFFLINE", "1")')])
edge("proc:server", "store:data/", "write", "decisions, state, caches, settings; a newly chosen folder's index and maps", C, [L, "be:io.writes", "be:atomic.writes"],
     [ev(FAM, "tmp.replace(p)")])
edge("proc:server", "ext:t7-bounces", "read", "streams audio (HTTP Range); checks and indexes a chosen folder", C, [L, "be:rt.api.audio", "be:lib.refuses", "be:inv.t7-unchanged"],
     [ev(SRV, 'return self.send_file(r["path"], AUDIO_TYPES.get(r["ext"]))')])
edge("proc:server", "ext:t7-ableton", "read", "lists a project's sets; matches a chosen folder's files", C, [L, "be:io.reads"],
     [ev("bounce/links.py", 'sets = sorted(pp.glob("*.als"))')])
edge("proc:server", "ext:vault", "read", "reads lids and box files", C, [L, "be:rt.api.shoeboxes", "be:rt.api.vault-file"],
     [ev("bounce/vault.py", "text = lid.read_text()\n    fm, body = _frontmatter(text)")])
edge("proc:server", "ext:vault", "write", "appends one line, bumps updated", C, [L, "be:rt.api.drop", "be:inv.vault-write-sites"],
     [ev("bounce/vault.py", 'lid.write_text(_bump_updated("\\n".join(lines)))')])
edge("proc:server", "ext:ffmpeg", "exec", "AIFF to WAV, once per file; decodes a chosen folder", C, [L, "be:rt.api.audio-aiff"],
     [ev(SRV, 'subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["path"], str(out)], check=True)')])
edge("proc:server", "ext:macos-open", "exec", "reveal, open-als", C, [L, "be:rt.api.reveal-open"],
     [ev(SRV, 'subprocess.run(["open", "-R", target] if head == "reveal" else ["open", target])')])
edge("proc:server", "ext:folder-window", "exec", "choose a folder", C, [L, "be:lib.choose"],
     [ev(LIB, 'subprocess.Popen(["osascript"')])
edge("proc:server", "ext:shoebox-cli", "exec", "shoebox new", C, [L, "be:rt.api.shoebox-new"],
     [ev("bounce/vault.py", "r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)")])
edge("proc:server", "proc:clap-helper", "spawn", "on the first new search", C, [L, "be:rt.helper-spawn"],
     [ev("bounce/clap.py", "p = subprocess.Popen([sys.executable, str(HELPER)], stdin=subprocess.PIPE,")])
edge("proc:server", "proc:clap-helper", "ipc", "one JSON line each way on stdin/stdout", C, ["be:clap.helper-spawn"],
     [ev("bounce/clap.py", 'p.stdin.write(json.dumps({"texts": texts}) + "\\n")')])
edge("proc:server", "store:models/hf/", "read", "are the weights there? embeds a chosen folder", C, [L],
     [ev("bounce/clap.py", 'WEIGHTS = config.HF_HOME / "hub/models--laion--clap-htsat-unfused"')])
edge("proc:clap-helper", "store:models/hf/", "read", "loads CLAP, offline", C, [L, "be:clap.offline-env", "be:rt.helper-no-network"],
     [ev("bounce/clap_helper.py", "model = ClapModel.from_pretrained(MODEL).eval().to(dev)")])
edge("ext:shoebox-cli", "ext:vault", "write", "new box lid + LOG.md entry", C, ["be:shoebox-cli.isolated", "be:rt.api.shoebox-new"],
     [ev("bounce/vault.py", 'env = {**os.environ, "SHOEBOX_VAULT": str(config.VAULT)}')])
edge("ext:macos-open", "ext:t7-bounces", "read", "Finder shows the bounce", C, ["be:rt.api.reveal-open"],
     [ev(SRV, 'target = r["path"] if head == "reveal" else r["ableton_als"]')])
edge("ext:macos-open", "ext:t7-ableton", "read", "Live opens the set", C, ["be:rt.api.reveal-open"],
     [ev(SRV, 'target = r["path"] if head == "reveal" else r["ableton_als"]')])

# ---------------------------------------------------------------- edges: run.sh steps
for m, anchor, note in (("migrate", "uv run python -m bounce.migrate || exit 1", " (stops the start if it fails)"),
                        ("library", "if uv run python -m bounce.library; then", ": is there a folder to index?"),
                        ("scan", "uv run python -m bounce.scan && uv", ""), ("analyze", "uv run python -m bounce.analyze && {", ""),
                        ("fingerprint", "uv run python -m bounce.fingerprint", ""), ("embed", "uv run python -m bounce.embed", "")):
    edge("proc:run.sh", f"py:{m}", "exec", f"{{m:runsh.order.{m}}} · {m}{note}", B, ["be:runsh.stages"], [ev("run.sh", anchor)])
edge("proc:run.sh", "py:server", "exec", "{m:runsh.order.server} · exec server", B, ["be:runsh.stages"],
     [ev("run.sh", "exec uv run python -m bounce.server")])

# ---------------------------------------------------------------- edges: imports
SRVIMP = "from . import clap, config, families, library, scan, vault"
IMP = [("server", "families", "handle() for GET_ROUTES and POST_ROUTES", ev(SRV, SRVIMP)),
       ("server", "clap", "sound_map(), search(), status()", ev(SRV, SRVIMP)),
       ("server", "library", "handle(), cancel()", ev(SRV, SRVIMP)),
       ("server", "scan", "SCHEMA", ev(SRV, SRVIMP)),
       ("library", "scan", "walk(), is_ignored(), ignore_patterns()", ev(LIB, "from . import clap, config, scan, vault")),
       ("library", "clap", "WEIGHTS", ev(LIB, "from . import clap, config, scan, vault")),
       ("library", "vault", "there()", ev(LIB, "from . import clap, config, scan, vault")),
       ("migrate", "library", "save_settings()", ev("bounce/migrate.py", "from . import config, library")),
       ("embed", "clap", "WEIGHTS, NO_WEIGHTS", ev("bounce/embed.py", "from . import clap, config")),
       ("server", "vault", "list_boxes(), new_box(), drop_bounce(), append_to_section(), box_dir()", ev(SRV, SRVIMP)),
       ("families", "links", "build_links(), fix_offsets(), adopt_preview()", ev(FAM, "from . import links as lin")),
       ("families", "names", "parse(), TYPE_WORDS", ev(FAM, "from . import config, names")),
       ("links", "vault", "file_url()", ev("bounce/links.py", "from . import config, vault")),
       ("scan", "names", "parse(), AUDIO_EXT", ev("bounce/scan.py", "from . import config, names")),
       ("analyze", "scan", "connect()", ev("bounce/analyze.py", "from .scan import connect"))]
for a, b, lbl, e in IMP:
    edge(f"py:{a}", f"py:{b}", "import", lbl, B, ["be:imports.py"], [e])

# ---------------------------------------------------------------- edges: route groups → handler modules
edge("grp:backend.routes-server", "py:server", "call", "Handler.api itself (sqlite, files, open)", B, ["be:routes.handlers"],
     [ev(SRV, 'return self.send_json(all_files(query.get("missing") == "1"))')])
edge("grp:backend.routes-vault", "py:vault", "call", "list_boxes, new_box, drop_bounce, append_to_section, box_dir", B, ["be:routes.handlers"],
     [ev(SRV, "return self.send_json(vault.list_boxes())")])
edge("grp:backend.routes-library", "py:library", "call", "library.handle(method, path, body)", B, ["be:routes.handlers"],
     [ev(SRV, "return self.reply(library.handle(method, path, body))")])
edge("grp:backend.routes-families", "py:families", "call", "families.handle(method, path, body, all_files)", B, ["be:routes.handlers"],
     [ev(SRV, "return self.reply(families.handle(method, path, body, all_files))")])
edge("grp:backend.routes-clap", "py:clap", "call", "sound_map, search, status", B, ["be:routes.handlers"],
     [ev(SRV, "return self.send_json(clap.sound_map())")])
edge("api:POST /api/adopt-preview", "py:links", "call", "families hands it to links.adopt_preview", B, ["be:routes.handlers", "be:vault.preview-pure"],
     [ev(FAM, "return lin.adopt_preview(files(), body)")])

# ---------------------------------------------------------------- edges: helper, exec
edge("py:clap", "py:clap_helper", "spawn", "Popen(repo venv python, clap_helper.py) on the first new query", B,
     ["be:clap.helper-spawn", "be:subprocess.calls", "be:rt.helper-spawn"],
     [ev("bounce/clap.py", "p = subprocess.Popen([sys.executable, str(HELPER)], stdin=subprocess.PIPE,")])
edge("py:clap", "py:clap_helper", "ipc", "texts in, unit vectors out: one JSON line each, under a lock", B, ["be:clap.helper-spawn"],
     [ev("bounce/clap.py", 'p.stdin.write(json.dumps({"texts": texts}) + "\\n")')])
EX = [("scan", "ext:ffmpeg", "ffprobe each new file", ev("bounce/scan.py", '["ffprobe", "-v", "quiet", "-print_format", "json"')),
      ("analyze", "ext:ffmpeg", "decode to mono", ev("bounce/analyze.py", 'raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path,')),
      ("fingerprint", "ext:ffmpeg", "decode to mono", ev("bounce/fingerprint.py", 'cmd = ["ffmpeg", "-nostdin", "-v", "error", "-t", str(MAX_SECONDS), "-i", str(path),')),
      ("embed", "ext:ffmpeg", "decode each window", ev("bounce/embed.py", '["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{WIN}", "-i", path,')),
      ("server", "ext:ffmpeg", "AIFF to WAV into cache/", ev(SRV, 'subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["path"], str(out)], check=True)')),
      ("library", "ext:folder-window", "choose folder; the path comes back on stdout", ev(LIB, 'subprocess.Popen(["osascript"')),
      ("server", "ext:macos-open", "open -R / open the set", ev(SRV, 'subprocess.run(["open", "-R", target] if head == "reveal" else ["open", target])')),
      ("vault", "ext:shoebox-cli", "system python runs shoebox new, SHOEBOX_VAULT = the vault", ev("bounce/vault.py", "r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)"))]
for m in ("scan", "analyze", "fingerprint", "embed"):
    edge("py:library", f"py:{m}", "spawn", "the job, for the chosen folder's library (BOUNCE_LIBRARY)", B, ["be:subprocess.calls", "be:lib.cancel-retry"],
         [ev(LIB, 'subprocess.Popen([sys.executable, "-m", f"bounce.{module}"]')])
for a, b, lbl, e in EX:
    edge(f"py:{a}", b, "exec", lbl, B, ["be:subprocess.calls"], [e])

# ---------------------------------------------------------------- edges: module → store (backend + data)
BD = B + D
W, Rd = ["be:io.writes"], ["be:io.reads"]
STORE_EDGES = [
 ("scan", "store:data/archive.sqlite", "write", "files rows and the schema", ev("bounce/scan.py", "db.executescript(SCHEMA)"), B),
 ("analyze", "store:data/archive.sqlite", "write", "features, peaks, neighbours", ev("bounce/analyze.py", "INSERT OR REPLACE INTO features"), B),
 ("fingerprint", "store:data/archive.sqlite", "read", "the file list", ev("bounce/fingerprint.py", 'rows = c.execute("SELECT id, path FROM files WHERE missing=0 AND codec IS NOT NULL ORDER BY id").fetchall()'), B),
 ("embed", "store:data/archive.sqlite", "read", "the file list", ev("bounce/embed.py", 'c.execute("SELECT id, path, duration FROM files WHERE missing=0 AND codec IS NOT NULL ORDER BY date, name")'), B),
 ("server", "store:data/archive.sqlite", "read", "files, features, peaks, neighbours", ev(SRV, 'c = sqlite3.connect(config.DB if there else ":memory:", timeout=30)'), B),
 ("fingerprint", "store:data/fingerprints/", "write", "fp/<id>.npz, matches.json", ev("bounce/fingerprint.py", "np.savez_compressed(f, h=h, t=t)"), BD),
 ("embed", "store:data/clap/", "write", "embeddings, windows, map, neighbours, manifest", ev("bounce/embed.py", "np.save(f, W)"), BD),
 ("clap", "store:data/clap/", "write", "text cache (tmp + replace)", ev("bounce/clap.py", 'path = config.CLAP_DIR / ("text_cache."'), BD),
 ("families", "store:data/decisions.json", "write", "save(): tmp + replace, under a lock", ev(FAM, "tmp.replace(p)"), BD),
 ("server", "store:data/state.json", "write", "PUT /api/state: tmp + replace", ev(SRV, "tmp.replace(p)"), BD),
 ("server", "store:data/cache/", "write", "ffmpeg writes <id>.wav", ev(SRV, 'out = config.CACHE / f"{parts[1]}.wav"'), BD),
 ("vault", "ext:vault", "write", "append one line, bump updated", ev("bounce/vault.py", 'lid.write_text(_bump_updated("\\n".join(lines)))'), B),
 ("migrate", "store:data/clap/", "write", "moves the old folder in (once)", ev("bounce/migrate.py", 'config.BASE / "clap"),'), BD),
 ("migrate", "store:data/fingerprints/", "write", "moves the old folder in (once)", ev("bounce/migrate.py", 'config.BASE / "fingerprints"),'), BD),
 ("migrate", "store:data/decisions.json", "write", "moves the old file in (once)", ev("bounce/migrate.py", 'config.BASE / "decisions.json"),'), BD),
 ("migrate", "store:data/state.json", "write", "moves the old file in (once)", ev("bounce/migrate.py", 'config.BASE / "state.json"),'), BD),
 ("library", "store:data/settings.json", "write", "the folder in use, and each library", ev(LIB, "with whole(config.SETTINGS) as tmp:"), BD),
 ("config", "store:data/settings.json", "read", "which library is this process for?", ev(CFG, "return json.loads(SETTINGS.read_text())"), BD),
 ("migrate", "store:data/settings.json", "read", "has a folder been chosen yet?", ev("bounce/migrate.py", "if not config.SETTINGS.exists():"), BD),
 ("config", "store:data/archive.sqlite", "read", "an index from before folders: whose is it?", ev(CFG, 'read_index(BASE / "archive.sqlite", "SELECT path, rel FROM files")'), B),
 ("library", "store:data/archive.sqlite", "read", "how many files each library has", ev(LIB, "if not config.DB.exists():"), B),
 ("library", "store:data/clap/", "read", "is there a sound map?", ev(LIB, 'if not (config.CLAP_DIR / "clap_map.json").exists():'), BD),
 ("library", "store:models/hf/", "read", "are the weights there?", ev(LIB, "if clap.WEIGHTS.exists() else"), BD),
 ("library", "ext:t7-bounces", "read", "is the folder there, and what's in it?", ev(LIB, "os.listdir(folder)"), B),
 ("scan", "ext:t7-bounces", "read", "walk, stat, ffprobe", ev("bounce/scan.py", "for dirpath, dirnames, filenames in os.walk(root):"), B),
 ("scan", "ext:t7-ableton", "read", "project folders and their sets", ev("bounce/scan.py", "for p in config.ABLETON_ROOT.iterdir():"), B),
 ("scan", "store:ignore.txt", "read", "patterns", ev("bounce/scan.py", "for line in config.IGNORE.read_text().splitlines():"), BD),
 ("analyze", "ext:t7-bounces", "read", "ffmpeg -i <bounce>", ev("bounce/analyze.py", 'raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path,'), B),
 ("fingerprint", "ext:t7-bounces", "read", "ffmpeg -i <bounce>", ev("bounce/fingerprint.py", 'cmd = ["ffmpeg", "-nostdin", "-v", "error", "-t", str(MAX_SECONDS), "-i", str(path),'), B),
 ("embed", "ext:t7-bounces", "read", "ffmpeg -i <bounce> per window", ev("bounce/embed.py", '["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{WIN}", "-i", path,'), B),
 ("embed", "store:models/hf/", "read", "CLAP weights, offline", ev("bounce/embed.py", "model = ClapModel.from_pretrained(MODEL).eval().to(dev)"), BD),
 ("clap", "store:models/hf/", "read", "are the weights there?", ev("bounce/clap.py", 'WEIGHTS = config.HF_HOME / "hub/models--laion--clap-htsat-unfused"'), BD),
 ("clap_helper", "store:models/hf/", "read", "CLAP weights, offline", ev("bounce/clap_helper.py", "model = ClapModel.from_pretrained(MODEL).eval().to(dev)"), BD),
 ("links", "store:data/fingerprints/", "read", "matches.json", ev("bounce/links.py", 'p = config.FP_DIR / "matches.json"'), BD),
 ("links", "ext:vault", "read", "does the new box already exist?", ev("bounce/links.py", "exists = (config.BOXES / box).exists()"), B),
 ("links", "ext:t7-ableton", "read", "a project's sets, for the preview", ev("bounce/links.py", 'sets = sorted(pp.glob("*.als"))'), B),
 ("server", "ext:t7-bounces", "read", "audio bytes (Range)", ev(SRV, 'return self.send_file(r["path"], AUDIO_TYPES.get(r["ext"]))'), B),
 ("server", "ext:vault", "read", "vault-file: a file inside a box", ev(SRV, 'p = (d / query.get("file", "")).resolve()'), B),
 ("server", "store:web/", "read", "static files", ev(SRV, 'return self.static(config.WEB, urllib.parse.unquote(path.lstrip("/")))'), B),
]
for a, b, k, lbl, e, pages in STORE_EDGES:
    edge(f"py:{a}", b, k, lbl, pages, W if k == "write" else Rd, [e])

# ---------------------------------------------------------------- edges: module → table (data page)
S = ["be:sql.access"]
TE = [("scan", "files", "write", "upsert one row per bounce", ev("bounce/scan.py", "INSERT INTO files (")),
      ("scan", "features", "write", "deletes rows of ignored files", ev("bounce/scan.py", 'for table, col in (("peaks", "file_id"), ("features", "file_id"), ("files", "id")):')),
      ("scan", "peaks", "write", "deletes rows of ignored files", ev("bounce/scan.py", 'for table, col in (("peaks", "file_id"), ("features", "file_id"), ("files", "id")):')),
      ("scan", "neighbors", "write", "deletes rows of ignored files", ev("bounce/scan.py", 'db.execute(f"DELETE FROM neighbors WHERE file_id IN ({q}) OR other_id IN ({q})", [*ids, *ids])')),
      ("analyze", "features", "write", "features and map position", ev("bounce/analyze.py", "INSERT OR REPLACE INTO features")),
      ("analyze", "peaks", "write", "waveform peaks", ev("bounce/analyze.py", 'db.execute("INSERT OR REPLACE INTO peaks VALUES (?,?)", (fid, json.dumps(peaks)))')),
      ("analyze", "neighbors", "write", "rebuilt every run", ev("bounce/analyze.py", 'db.executemany("INSERT INTO neighbors VALUES (?,?,?,?)", out)')),
      ("analyze", "files", "read", "files not analysed yet", ev("bounce/analyze.py", 'q = "SELECT f.id, f.path FROM files f LEFT JOIN features x ON x.file_id=f.id WHERE f.missing=0 AND f.codec IS NOT NULL"')),
      ("fingerprint", "files", "read", "id, path", ev("bounce/fingerprint.py", 'rows = c.execute("SELECT id, path FROM files WHERE missing=0 AND codec IS NOT NULL ORDER BY id").fetchall()')),
      ("embed", "files", "read", "id, path, duration", ev("bounce/embed.py", 'c.execute("SELECT id, path, duration FROM files WHERE missing=0 AND codec IS NOT NULL ORDER BY date, name")')),
      ("config", "files", "read", "path, rel", ev(CFG, 'read_index(BASE / "archive.sqlite", "SELECT path, rel FROM files")')),
      ("library", "files", "read", "how many, how many unreadable", ev(LIB, '"SELECT count(*) FROM files WHERE missing=0 AND codec IS NOT NULL"')),
      ("library", "features", "read", "which files haven't been listened to", ev(LIB, "id NOT IN (SELECT file_id FROM features)")),
      ("server", "files", "read", "/api/files, audio, reveal", ev(SRV, '"LEFT JOIN features x ON x.file_id=f.id")')),
      ("server", "features", "read", "joined into /api/files", ev(SRV, '"x.onset_rate, x.low, x.mid, x.high, x.busiest, x.map_x, x.map_y FROM files f "')),
      ("server", "peaks", "read", "/api/peaks", ev(SRV, 'r = db().execute("SELECT peaks FROM peaks WHERE file_id=?", (parts[1],)).fetchone()')),
      ("server", "neighbors", "read", "/api/files/<id>", ev(SRV, '"SELECT n.other_id AS id, n.score, f.name, f.date FROM neighbors n JOIN files f ON f.id=n.other_id "'))]
for a, t, k, lbl, e in TE:
    edge(f"py:{a}", f"table:{t}", k, lbl, D, S, [e])

# ---------------------------------------------------------------- invariants
inv("inv:originals-read-only", "The audio folder is never written",
    "no write site in bounce/ resolves to it, and ffmpeg only ever takes a bounce as -i input · {m:t7.files_checked} files: "
    "size and mtime identical after every run.sh step and every route ran in the sandbox",
    ["be:inv.no-t7-write-sites", "be:inv.t7-unchanged", "be:lib.folder-read-only"],
    [ev("bounce/scan.py", '"""Index every bounce: read-only walk of the audio folder into SQLite.')])
inv("inv:loopback-only", "The server listens on loopback only",
    "bound to {m:server.bind_host}: lsof shows one listening socket there, and a connection to this Mac's network address is refused",
    ["be:server.bind-loopback", "be:rt.bind-loopback"], [BIND])
inv("inv:vault-writes-in-vaultpy", "Only vault.py writes the vault",
    "the one write site that resolves to the vault is vault.append_to_section; new boxes come from `shoebox new`, which writes only "
    "under SHOEBOX_VAULT (set to the vault) and SHOEBOX_STATE",
    ["be:inv.vault-write-sites", "be:shoebox-cli.isolated"], [ev("bounce/vault.py", "def append_to_section(name, section, line):")])
inv("inv:vault-preview-then-confirm", "Preview writes nothing; a confirm appends one line",
    "adopt-preview left the fixture vault byte-identical; drop and append each added exactly one line and bumped updated; a repeat "
    "drop changed nothing · the server also takes a confirm that no preview came before",
    ["be:vault.preview-pure", "be:rt.preview-no-write", "be:rt.api.drop", "be:rt.api.append"],
    [ev("bounce/links.py", "def adopt_preview(files, body):")])
inv("inv:vault-file-guard", "vault-file serves only files directly inside a box",
    "resolve() then parent == box folder: ../, absolute and encoded paths get {m:rt.traversal_status}; a box name outside Shoeboxes/ is refused too, but as an unhandled error ({m:rt.bad_box_status})",
    ["be:server.traversal-guards", "be:rt.vault-file-traversal"], [ev(SRV, "if p.parent != d:")])
inv("inv:static-guard", "Static files come only from web/",
    "resolve() then a parents check: raw and percent-encoded ../ paths get {m:rt.traversal_status}",
    ["be:server.traversal-guards", "be:rt.static-traversal"], [ev(SRV, "if base.resolve() not in p.parents and p != base.resolve():")])
inv("inv:offline-model", "CLAP loads offline from models/hf",
    "HF_HOME = models/hf and the offline flags are set for embed and the helper; the helper held no network socket and a proxy trap "
    "saw {m:net.proxy_hits} connections; models/hf unchanged",
    ["be:clap.offline-env", "be:rt.helper-no-network", "be:inv.models-unchanged"],
    [ev("bounce/clap.py", '"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",')])
inv("inv:deps-in-repo", "Dependencies live in the repo",
    "CLAP weights in models/hf ({m:size.models_hf_mb} MB), packages in the repo's uv env, {m:deps.vendor} in web/vendor, no remote scripts; "
    "the server and the helper run the repo's .venv python",
    ["be:deps.in-repo", "be:rt.venv-python"], [ev(CFG, 'HF_HOME = Path(os.environ.get("BOUNCE_HF_HOME", ROOT / "models/hf"))')])
inv("inv:decisions-whole", "The user's decisions are written whole",
    "decisions.json: tmp file then replace, under a lock · state.json and the text cache: tmp then replace with one shared tmp name and no lock, so {m:state.concurrent_put_errors} of {m:state.concurrent_puts} simultaneous state PUTs failed (the file stayed valid) · no fsync",
    ["be:atomic.writes", "be:rt.api.decide", "be:rt.state-concurrent"], [ev(FAM, "def save(d):")])
inv("inv:families-computed", "Families are computed on every call, never stored",
    "no write site stores a family; a decision shows up in the next /api/families call",
    ["be:io.writes", "be:rt.api.decide"], [ev(FAM, "def families(files):")])

inv("inv:starts-without-folder", "The app starts without the audio folder",
    "with no folder chosen, or one that isn't there, run.sh skips the steps and the server still answers · when the folder in use went "
    "missing, the files, map and search stayed as they were and only playing was off",
    ["be:lib.always-starts", "be:lib.folder-missing"], [ev("run.sh", "if uv run python -m bounce.library; then")])
inv("inv:folders-kept-apart", "Each folder keeps its own songs, decisions and state",
    "on a copy of the archive, switching away and back left ids, songs, decisions.json and state.json the same · a page still showing the "
    "folder from before is refused, and the last save made during a switch is in the old folder's file",
    ["be:lib.archive-survives", "be:lib.other-library", "be:lib.switch-keeps-writes"], [ev(SRV, 'theirs = self.headers.get("X-Mnemosyne-Library")')])
inv("inv:switch-when-ready", "The folder in use stays until the new one is ready",
    "cancelling the job, or losing the folder midway, left the folder in use as it was and no process running · opening it again then worked",
    ["be:lib.cancel-retry", "be:lib.job-fails"], [ev(LIB, "_remember(i, current=True")])
inv("inv:folder-choice-is-local", "Only the app's own page can change the folder",
    "the POST routes under /api/library refuse any Host or Origin but this server's own",
    ["be:lib.local-only"], [ev(SRV, "def from_this_app(self):")])

# ---------------------------------------------------------------- findings (each check reproduces the behaviour)
def finding(name, area, label, detail, evidence, also=()):
    findings.append({"id": f"finding:{name}", "pages": ["findings"], "area": area, "label": label, "detail": detail,
                     "evidence": list(evidence), "checks": [f"be:finding.{name}", *also]})


finding("state-put-race", "data",
        "{m:state.concurrent_put_errors} of {m:state.concurrent_puts} simultaneous saves of state.json fail with {m:state.put_error_status}",
        "every PUT /api/state writes the same state.tmp and holds no lock, so one request moves the file away before another "
        "can · state.json itself stayed valid", [ev(SRV, 'tmp = p.with_suffix(".tmp")')], also=["be:rt.state-concurrent"])
finding("text-cache-lost-updates", "data",
        "{m:textcache.lost} of {m:textcache.queries} searches made at the same time are missing from the text cache afterwards",
        "read, change and write with no lock around them (only the helper call is locked), so a later writer drops the others' "
        "words · {m:textcache.errors} of the searches answered with an error · searching a lost word again puts it back",
        [ev("bounce/clap.py", 'tmp = path.with_suffix(".tmp")')])
finding("lid-race", "vault",
        "{m:lid.lost} of {m:lid.appends} lines added to one box at the same moment are lost, and its older text can go too",
        "append_to_section reads the lid, then rewrites it in place with no lock or temp file, so a request can read a half-written "
        "lid and save that · in batch {m:lid.wipe_batch}, text from before was gone ({m:lid.wipe_before} → {m:lid.wipe_after} "
        "characters) · {m:lid.errors} of the requests answered with an error",
        [ev("bounce/vault.py", 'lid.write_text(_bump_updated("\\n".join(lines)))')])
finding("preview-not-enforced", "vault", "The server writes to the vault without a preview having been asked for",
        "drop, append and new each changed the fixture vault with no adopt-preview call before them", [ev(SRV, 'added = vault.drop_bounce(urllib.parse.unquote(parts[0]), f, body.get("why", ""))'),
                          ev(SRV, 'added = vault.append_to_section(urllib.parse.unquote(parts[0]), body["section"], body["line"])')])
finding("no-origin-check", "vault", "A vault write is accepted whatever Origin and Host the request names",
        "a text/plain POST carrying another site's Origin and Host appended a line to the fixture box · only the folder routes check them · the page's own writes carry the folder's id, but one without it is taken too · server side only: what a "
        "browser would let another site send was not tested", [ev(SRV, "def route(self, method):")])
finding("bad-box-status", "vault",
        "vault-file answers {m:rt.bad_box_status}, not {m:rt.traversal_status}, for a box outside Shoeboxes/",
        "vault.box_dir raises FileNotFoundError and only the catch-all handles it; a box name that doesn't exist gets the same "
        "from vault-file and drop · no file content leaked",
        [ev("bounce/vault.py", "raise FileNotFoundError(name)"), ev(SRV, 'self.send_json({"error": str(e)}, 500)')],
        also=["be:rt.vault-file-traversal"])
finding("any-method", "backend", "{m:routes.any_method} read routes answer DELETE and POST as if they were GET",
        "the same bytes came back from /api/files, /api/files/<id>, /api/audio/<id>, /api/peaks/<id>, /api/vault-file "
        "and /api/state (PUT there saves) · nothing is changed by them",
        [ev(SRV, 'if head == "files" and len(parts) == 1:'), ev(SRV, 'if head == "audio":')])
finding("unread-body", "backend", "A body sent to a read route is taken as the next request on the connection",
        "one POST to /api/peaks/<id> with a body got {m:rt.unread_body_answers} answers: the route never reads the body",
        [ev(SRV, "self.body()   # read it, so the next request on this connection starts clean")])
finding("no-fsync", "data", "decisions.json and state.json are replaced without an fsync",
        "no module in bounce/ calls fsync, shown by reading the code, not by a power cut", [ev(FAM, "tmp.write_text(json.dumps(d, indent=1))")])
finding("unwritten-data-files", "data", "{m:data.other_files} files in data/ are written by no code: {m:data.other_names}",
        "not named in bounce/ or run.sh, and untouched after every step and every route ran on the copy",
        [ev(CFG, "# Everything the app writes lives under BASE (git-ignored).")])
finding("aiff-partial-cache", "backend", "A failed AIFF conversion leaves a partial WAV that is then served as the whole file",
        "a stub ffmpeg wrote part of the output and failed: that request got {m:aiff.failed_status}; with the real ffmpeg back, the "
        "next was served {m:aiff.partial_bytes} of {m:aiff.full_bytes} bytes, because the server only checks that the file exists",
        [ev(SRV, "if not out.exists():")])

# ---------------------------------------------------------------- measurements page
def mnote(id, label, detail, checks, e):
    node(id, "note", label, M, checks, detail, evidence=[e])


mnote("note:measurements.scale", "Scale", "{m:files.indexed} files ({m:files.stems} stems) · {m:families.pieces} songs: "
      "{m:families.families} families of several files and {m:families.singles} single files · {m:families.links} joining links · "
      "{m:clap.windows} CLAP windows · {m:fp.pairs} fingerprint pairs", ["be:measure.counts"], ev(FAM, "def families(files):"))
mnote("note:measurements.startup", "Startup on the sandbox copy (only new files)",
      "migrate {m:startup.migrate_s} s · scan {m:startup.scan_s} s · analyze {m:startup.analyze_s} s · fingerprint "
      "{m:startup.fingerprint_s} s · embed {m:startup.embed_s} s · server ready {m:startup.server_ready_s} s · total {m:startup.total_s} s",
      ["be:rt.startup-steps"], ev("run.sh", "exec uv run python -m bounce.server"))
mnote("note:measurements.families", "Families, computed fresh",
      "GET /api/families: median {m:families.p50_ms} ms, p{m:stat.tail_pct} {m:families.p95_ms} ms over {m:families.calls} calls "
      "(in the server {m:families.server_p50_ms} ms) · GET /api/queue: median {m:queue.p50_ms} ms",
      ["be:measure.families-latency"], ev(FAM, "def compute(files):"))
mnote("note:measurements.search", "Search by sound",
      "first query {m:search.cold_ms} ms (starts the helper, loads CLAP) · then median {m:search.warm_p50_ms} ms over "
      "{m:search.warm_calls} new queries · a repeated query {m:search.cached_ms} ms (text cache, no helper)",
      ["be:measure.search-latency", "be:rt.helper-spawn"], ev("bounce/clap.py", "def _text_vec(q, model):"))
mnote("note:measurements.memory", "Memory (resident)", "server {m:rss.server_mb} MB · CLAP helper {m:rss.helper_mb} MB",
      ["be:measure.memory"], ev("bounce/clap_helper.py", "for line in sys.stdin:"))
mnote("note:measurements.sizes", "On disk", "data/ {m:size.data_mb} MB: archive.sqlite {m:size.archive_mb} MB · clap/ "
      "{m:size.clap_mb} MB · fingerprints/ {m:size.fingerprints_mb} MB · cache/ {m:size.cache_mb} MB · models/hf "
      "{m:size.models_hf_mb} MB", ["be:measure.sizes"], ev(CFG, "# Everything the app writes lives under BASE (git-ignored)."))

# ---------------------------------------------------------------- omitted
omitted += [
 {"what": vb.OMIT_CONFIG_IMPORTS, "reason": "every module but analyze, names, steps and clap_helper imports config for its paths; "
  "drawn as a note instead of an arrow from each", "checks": ["be:imports.py"]},
 {"what": vb.OMIT_STEPS_IMPORTS, "reason": "scan, analyze, fingerprint, embed and library import its helpers; said in the same note",
  "checks": ["be:imports.py"]},
 {"what": vb.OMIT_READ_IF_WRITE, "reason": "read arrows from a module or process to a store or table it also writes: the write "
  "arrow stands for both", "checks": ["be:io.reads", "be:sql.access", "be:context.lifted"], "pages": ["context", "backend", "data"]},
 {"what": vb.OMIT_DATA_MKDIR, "reason": "scan and library make the data folder before they write in it", "checks": ["be:io.writes"],
  "pages": ["backend"]},
 {"what": vb.OMIT_CONFIG_ROOT, "reason": "the repo root, not a store: the repo paths in config.py are built from it",
  "checks": ["be:config.paths"], "pages": ["data"]},
 {"what": vb.OMIT_CONTEXT_INREPO, "reason": "the context page shows data/, models/hf and what's outside the repo; ignore.txt and "
  "web/ are on the backend and data pages", "checks": ["be:context.lifted"], "pages": ["context"]},
]

for where, ids in CTX.items():      # put the context nodes in their boundary, beside any group on another page
    for n in nodes:
        if n["id"] in ids:
            gs = [n["group"]] if "group" in n else []
            n["group"] = gs + [f"grp:context.{where}"] if gs else f"grp:context.{where}"
out = {"owner": "backend", "nodes": nodes, "edges": edges, "flows": [], "invariants": invs, "findings": findings,
       "omitted": omitted}
p = ROOT / "docs/architecture/model/backend.json"
text = json.dumps(out, indent=1, ensure_ascii=False) + "\n"
same = p.exists() and p.read_text() == text
if "--check" in sys.argv:
    print("in step" if same else f"{p.relative_to(ROOT)} is not what this script makes: run it without --check")
    sys.exit(0 if same else 1)
if not same:
    p.write_text(text)
print(f"{len(nodes)} nodes, {len(edges)} edges, {len(invs)} invariants, {len(findings)} findings, {len(omitted)} omitted: "
      f"{'unchanged' if same else 'written'}")
