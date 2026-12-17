"""Local server: the switcher, the prototypes, and a small JSON API over the index.

    uv run python -m bounce.server      → http://localhost:8417

Shared API (all prototypes):
  GET  /api/files                    every indexed file, with parsed name fields, features, boxes it's linked from
  GET  /api/files/<id>               one file + its 12 nearest neighbours
  GET  /api/audio/<id>               the audio itself (HTTP Range, so <audio> can seek)
  GET  /api/peaks/<id>               1200 waveform peaks, 0–255
  GET  /api/groups                   files grouped by idea_key (versions of one idea)
  GET  /api/shoeboxes                every box: stage, bpm, key, feeling, items, linked file paths
  POST /api/shoeboxes/new            {title, date?, ableton?[]}       → runs `shoebox new`
  POST /api/shoeboxes/<box>/drop     {file_id, why?}                  → one line under "In the box"
  POST /api/shoeboxes/<box>/append   {section, line}                  → one line at the end of a section
  GET  /api/vault-file?box=&file=    a file inside a box (e.g. its cover image)
  POST /api/reveal/<id>              show the file in Finder
  POST /api/open-als/<id>            open the matched Ableton set in Live
  GET/PUT /api/state/<proto>         one JSON blob per prototype (quick storage)
  GET/PUT /api/feedback              the switcher's notes on each prototype
  *    /api/p/<proto>/<path>         handled by prototypes/<proto>/api.py: handle(method, path, query, body, ctx)
"""
import importlib.util
import json
import mimetypes
import re
import shutil
import sqlite3
import subprocess
import sys
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import config, vault

WEB = config.ROOT / "web"
PROTOS = config.ROOT / "prototypes"
STATE = config.DATA / "state"
CACHE = config.DATA / "cache"
JSON_FIELDS = ("dates", "tokens", "type_words")
AUDIO_TYPES = {"wav": "audio/wav", "mp3": "audio/mpeg", "aif": "audio/aiff", "aiff": "audio/aiff",
               "flac": "audio/flac", "m4a": "audio/mp4", "ogg": "audio/ogg"}
_modules = {}


def db():
    c = sqlite3.connect(config.DB, timeout=30)
    c.row_factory = sqlite3.Row
    return c


def row_dict(r):
    d = dict(r)
    for k in JSON_FIELDS:
        if d.get(k):
            d[k] = json.loads(d[k])
    d.pop("vec", None)
    return d


def box_index():
    """path -> [box names] for every bounce a lid links to."""
    idx = {}
    for b in vault.list_boxes():
        for p in b["linked_paths"]:
            idx.setdefault(p, []).append(b["name"])
    return idx


def all_files(include_missing=False):
    c = db()
    q = ("SELECT f.*, x.tempo, x.est_key, x.key_conf, x.loudness, x.dyn_range, x.brightness, x.flatness, "
         "x.onset_rate, x.low, x.mid, x.high, x.busiest, x.map_x, x.map_y FROM files f "
         "LEFT JOIN features x ON x.file_id=f.id")
    if not include_missing:
        q += " WHERE f.missing=0"
    rows = [row_dict(r) for r in c.execute(q + " ORDER BY f.date, f.name")]
    boxes = box_index()
    for r in rows:
        r["boxes"] = boxes.get(r["path"], [])
    return rows


def one_file(fid):
    c = db()
    r = c.execute("SELECT f.*, x.* FROM files f LEFT JOIN features x ON x.file_id=f.id WHERE f.id=?", (fid,)).fetchone()
    if not r:
        return None
    d = row_dict(r)
    d["neighbors"] = [dict(n) for n in c.execute(
        "SELECT n.other_id AS id, n.score, f.name, f.date FROM neighbors n JOIN files f ON f.id=n.other_id "
        "WHERE n.file_id=? ORDER BY n.rank", (fid,))]
    d["boxes"] = box_index().get(d["path"], [])
    return d


class Ctx:
    """What a prototype's api.py gets."""
    def __init__(self, proto):
        self.proto = proto
        self.db = db()
        self.data_dir = config.DATA / proto
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config = config
        self.vault = vault
        self.files = all_files
        self.file = one_file


def load_module(proto):
    path = PROTOS / proto / "api.py"
    if not path.exists():
        return None
    mtime = path.stat().st_mtime
    cached = _modules.get(proto)
    if cached and cached[0] == mtime:
        return cached[1]
    spec = importlib.util.spec_from_file_location(f"proto_{proto.replace('-', '_')}", path)
    mod = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(path.parent))
    _modules[proto] = (mtime, mod)
    return mod


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if "/api/audio/" not in self.path and "/api/peaks/" not in self.path:
            sys.stderr.write("%s %s\n" % (self.command, self.path[:120]))

    # helpers
    def send_json(self, obj, status=200):
        body = json.dumps(obj, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_bytes(self, body, ctype, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, ctype=None, cache=False):
        path = Path(path)
        if not path.is_file():
            return self.send_json({"error": "not found"}, 404)
        ctype = ctype or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        size = path.stat().st_size
        start, end = 0, size - 1
        rng = self.headers.get("Range")
        status = 200
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m[1]:
                    start = int(m[1])
                    end = int(m[2]) if m[2] else size - 1
                else:
                    start = max(0, size - int(m[2]))
                end = min(end, size - 1)
                status = 206
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as f:
            f.seek(start)
            left = end - start + 1
            try:
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if not n:
            return None
        raw = self.rfile.read(n)
        try:
            return json.loads(raw)
        except ValueError:
            return raw

    def static(self, base, rel):
        p = (base / rel).resolve()
        if base.resolve() not in p.parents and p != base.resolve():
            return self.send_json({"error": "forbidden"}, 403)
        if p.is_dir():
            if not self.path.split("?")[0].endswith("/"):
                self.send_response(301)
                self.send_header("Location", self.path.split("?")[0] + "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            p = p / "index.html"
        return self.send_file(p)

    # routing
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        self.route("GET")

    def do_POST(self):
        self.route("POST")

    def do_PUT(self):
        self.route("PUT")

    def do_DELETE(self):
        self.route("DELETE")

    def route(self, method):
        url = urllib.parse.urlparse(self.path)
        path, query = url.path, dict(urllib.parse.parse_qsl(url.query))
        try:
            if path.startswith("/api/"):
                return self.api(method, path[5:], query)
            if method not in ("GET", "HEAD"):
                return self.send_json({"error": "method"}, 405)
            if path == "/":
                return self.send_file(WEB / "index.html")
            if path == "/prototypes.json":
                return self.send_json(list_protos())
            m = re.match(r"^/p/([\w-]+)/?(.*)$", path)
            if m:
                return self.static(PROTOS / m[1], urllib.parse.unquote(m[2]))
            return self.static(WEB, urllib.parse.unquote(path.lstrip("/")))
        except Exception as e:
            traceback.print_exc()
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    def api(self, method, path, query):
        parts = path.strip("/").split("/")
        head = parts[0]
        if head == "files" and len(parts) == 1:
            return self.send_json(all_files(query.get("missing") == "1"))
        if head == "files" and len(parts) == 2:
            f = one_file(parts[1])
            return self.send_json(f) if f else self.send_json({"error": "no such file"}, 404)
        if head == "audio":
            r = db().execute("SELECT path, ext FROM files WHERE id=?", (parts[1],)).fetchone()
            if not r:
                return self.send_json({"error": "no such file"}, 404)
            if r["ext"] in ("aif", "aiff"):  # Chrome can't play AIFF: serve a cached WAV copy
                CACHE.mkdir(parents=True, exist_ok=True)
                out = CACHE / f"{parts[1]}.wav"
                if not out.exists():
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["path"], str(out)], check=True)
                return self.send_file(out, "audio/wav")
            return self.send_file(r["path"], AUDIO_TYPES.get(r["ext"]))
        if head == "peaks":
            r = db().execute("SELECT peaks FROM peaks WHERE file_id=?", (parts[1],)).fetchone()
            return self.send_bytes(r["peaks"].encode(), "application/json") if r else self.send_json([], 404)
        if head == "groups":
            groups = {}
            for f in all_files():
                if f["idea_key"]:
                    groups.setdefault(f["idea_key"], []).append(f)
            return self.send_json([{"idea_key": k, "files": v} for k, v in groups.items() if len(v) > 1])
        if head == "shoeboxes":
            return self.shoeboxes(method, parts[1:], query)
        if head == "vault-file":
            d = vault.box_dir(query.get("box", ""))
            p = (d / query.get("file", "")).resolve()
            if p.parent != d:
                return self.send_json({"error": "forbidden"}, 403)
            return self.send_file(p)
        if head in ("reveal", "open-als") and method == "POST":
            r = db().execute("SELECT path, ableton_als FROM files WHERE id=?", (parts[1],)).fetchone()
            if not r:
                return self.send_json({"error": "no such file"}, 404)
            target = r["path"] if head == "reveal" else r["ableton_als"]
            if not target:
                return self.send_json({"error": "no Ableton set matched"}, 404)
            subprocess.run(["open", "-R", target] if head == "reveal" else ["open", target])
            return self.send_json({"ok": True})
        if head == "state":
            STATE.mkdir(parents=True, exist_ok=True)
            p = STATE / (re.sub(r"[^\w-]", "", parts[1]) + ".json")
            if method == "PUT":
                body = self.body()
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(body, indent=1))
                tmp.replace(p)
                return self.send_json({"ok": True})
            return self.send_json(json.loads(p.read_text()) if p.exists() else None)
        if head == "feedback":
            p = config.DATA / "feedback.json"
            if method == "PUT":
                p.write_text(json.dumps(self.body(), indent=1))
                return self.send_json({"ok": True})
            return self.send_json(json.loads(p.read_text()) if p.exists() else {})
        if head == "p" and len(parts) >= 2:
            mod = load_module(parts[1])
            if not mod:
                return self.send_json({"error": f"{parts[1]} has no api.py"}, 404)
            body = self.body() if method in ("POST", "PUT", "DELETE") else None
            res = mod.handle(method, "/".join(parts[2:]), query, body, Ctx(parts[1]))
            if isinstance(res, tuple) and len(res) == 3:  # (status, bytes, content_type)
                return self.send_bytes(res[1], res[2], res[0])
            if isinstance(res, tuple) and len(res) == 2 and isinstance(res[1], Path):  # (status, file path)
                return self.send_file(res[1])
            status, obj = res if isinstance(res, tuple) else (200, res)
            return self.send_json(obj, status)
        return self.send_json({"error": "unknown endpoint"}, 404)

    def shoeboxes(self, method, parts, query):
        if not parts and method == "GET":
            return self.send_json(vault.list_boxes())
        body = self.body() or {}
        if parts == ["new"] and method == "POST":
            return self.send_json(vault.new_box(body["title"], body.get("date"), body.get("ableton") or []))
        if len(parts) == 2 and method == "POST" and parts[1] == "drop":
            f = one_file(body["file_id"])
            if not f:
                return self.send_json({"error": "no such file"}, 404)
            added = vault.drop_bounce(urllib.parse.unquote(parts[0]), f, body.get("why", ""))
            return self.send_json({"ok": True, "added": added})
        if len(parts) == 2 and method == "POST" and parts[1] == "append":
            added = vault.append_to_section(urllib.parse.unquote(parts[0]), body["section"], body["line"])
            return self.send_json({"ok": True, "added": added})
        return self.send_json({"error": "unknown shoebox call"}, 404)


def list_protos():
    out = []
    for d in sorted(PROTOS.iterdir()) if PROTOS.exists() else []:
        meta = d / "meta.json"
        if d.is_dir() and (d / "index.html").exists():
            m = json.loads(meta.read_text()) if meta.exists() else {}
            out.append({"id": d.name, "title": m.get("title", d.name), "tagline": m.get("tagline", ""),
                        "architecture": m.get("architecture", ""), "keys": m.get("keys", "")})
    return out


def main():
    srv = ThreadingHTTPServer(("127.0.0.1", config.PORT), Handler)
    srv.daemon_threads = True
    print(f"bounce archive on http://localhost:{config.PORT}  (vault: {config.VAULT})", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
