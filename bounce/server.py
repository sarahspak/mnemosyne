"""Mnemosyne's local server: the app (web/) and a JSON API over the index, the user's decisions and the CLAP embeddings.

    uv run python -m bounce.server      → http://localhost:8417

  GET  /                             web/index.html; other paths are static files from web/
  GET  /api/files                    every indexed file, with parsed name fields, features, boxes it's linked from
  GET  /api/files/<id>               one file + its 12 nearest neighbours
  GET  /api/audio/<id>               the audio itself (HTTP Range, so <audio> can seek)
  GET  /api/peaks/<id>               1200 waveform peaks, 0–255
  GET  /api/shoeboxes                every box: stage, bpm, key, feeling, items, linked file paths
  POST /api/shoeboxes/preview        what a drop or an adopt would write → {token, ...} (shoeboxes.py)
  POST /api/shoeboxes/write          {token} → does exactly that, once
  GET  /api/vault-file?box=&file=    a file inside a box (e.g. its cover image)
  POST /api/reveal/<id>              show the file in Finder
  POST /api/open-als/<id>            open the matched Ableton set in Live
  GET/PUT /api/state                 UI state {islands, searches} in data/state.json
  families (families.py):  GET families, GET queue, GET rules,
                           POST decide, join, split, star, title, rules, rules/delete
  CLAP (clap.py):          GET map, POST search, GET search/status
  the folder (library.py): GET library, POST library/choose, library/check, library/open, library/cancel

With no folder chosen yet the GETs answer empty and writes are refused (409). A write that names another folder's
library in X-Mnemosyne-Library (a page from before a switch) is refused too, so two folders' data never mix.

Every request goes through route() first: its body is read, whatever it is (or it would be taken for the next request);
one that changes something must come from a page this server sent, and be JSON; and a path answers only its own methods.
"""
import errno
import json
import mimetypes
import os
import re
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import clap, config, families, library, scan, shoeboxes, vault

JSON_FIELDS = ("dates", "tokens", "type_words")
AUDIO_TYPES = {"wav": "audio/wav", "mp3": "audio/mpeg", "aif": "audio/aiff", "aiff": "audio/aiff",
               "flac": "audio/flac", "m4a": "audio/mp4", "ogg": "audio/ogg"}
# path under /api/ -> the methods it answers ("*": an id)
METHODS = {
    "files": "GET", "files/*": "GET", "audio/*": "GET", "peaks/*": "GET", "vault-file": "GET",
    "reveal/*": "POST", "open-als/*": "POST", "state": "GET PUT", "map": "GET", "search": "POST", "search/status": "GET",
    "shoeboxes": "GET", "shoeboxes/preview": "POST", "shoeboxes/write": "POST",
    "library": "GET", "library/choose": "POST", "library/check": "POST", "library/open": "POST", "library/cancel": "POST",
    "families": "GET", "queue": "GET", "rules": "GET POST", "decide": "POST", "join": "POST", "split": "POST",
    "star": "POST", "title": "POST", "rules/delete": "POST",
}
MAX_BODY = 64 << 20

_writes = threading.Condition()          # guards the two below: no write is cut off when the server starts again
_open = {"writes": 0, "closing": False}


def db():
    there = config.DB.exists()           # no folder chosen, or nothing indexed yet: an empty index
    c = sqlite3.connect(config.DB if there else ":memory:", timeout=30)
    c.row_factory = sqlite3.Row
    if not there:
        c.executescript(scan.SCHEMA)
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
        q += " WHERE f.missing=0 AND f.codec IS NOT NULL"      # no codec: ffprobe couldn't read it as audio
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


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        if "/api/audio/" not in self.path and "/api/peaks/" not in self.path:
            sys.stderr.write("%s %s\n" % (self.command, self.path[:120]))

    # helpers
    def send_json(self, obj, status=200, headers=()):
        body = json.dumps(obj, default=str).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_bytes(self, body, ctype, status=200):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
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

    def read_body(self):
        """The request's whole body, so the next request on this connection starts clean; None if there's no telling
        where it ends (the connection is then closed)."""
        n = self.headers.get("Content-Length", "0").strip()
        if self.headers.get("Transfer-Encoding") or not n.isdecimal() or int(n) > MAX_BODY:
            self.close_connection = True
            return None
        return self.rfile.read(int(n))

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
        raw = self.read_body()
        if raw is None:
            return self.send_json({"error": "That request's length can't be read, or is too much."}, 400, [("Connection", "close")])
        no, body = self.refusal(method, path, raw)
        if no:
            return self.send_json(*no)
        writing = method != "GET" and not path.startswith("/api/library")
        if writing:
            with _writes:
                closing = _open["closing"]
                _open["writes"] += not closing
            if closing:
                return self.send_json({"error": "The app is stopping, or switching folders. Try again in a moment."}, 503)
        try:
            if path.startswith("/api/"):
                return self.api(method, path[5:].strip("/"), query, body)
            if path == "/":
                return self.send_file(config.WEB / "index.html")
            return self.static(config.WEB, urllib.parse.unquote(path.lstrip("/")))
        except vault.NoBox as e:
            return self.send_json({"error": str(e)}, 404)
        except Exception as e:
            traceback.print_exc()
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass
        finally:
            if writing:
                with _writes:
                    _open["writes"] -= 1
                    _writes.notify_all()

    def from_this_app(self):
        """Is this request from a page this server sent? (Host and Origin, so another site's page can't change anything)"""
        port = self.server.server_port
        hosts = {f"{h}:{port}" for h in ("localhost", "127.0.0.1")}
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{h}" for h in hosts})

    def refusal(self, method, path, raw):
        """((answer, status, headers) or None, the body): everything that can be wrong before a route is asked."""
        body = None
        if method != "GET":
            if not self.from_this_app():
                return ({"error": "Only the app's own page can change anything."}, 403), None
            if raw and self.headers.get_content_type() != "application/json":
                return ({"error": "Send JSON (Content-Type: application/json)."}, 415), None
            try:
                body = json.loads(raw) if raw else None
            except ValueError:
                return ({"error": "That isn't JSON."}, 400), None
        if not path.startswith("/api/"):
            return (({"error": "method"}, 405, [("Allow", "GET, HEAD")]) if method != "GET" else None), body
        path = path[5:].strip("/")
        allowed = METHODS.get(path) or METHODS.get(path.split("/")[0] + "/*" if path.count("/") == 1 else "")
        if not allowed:
            return ({"error": "unknown endpoint"}, 404), None
        if method not in allowed.split():
            return ({"error": f"{path} doesn't answer {method}"}, 405, [("Allow", allowed.replace(" ", ", "))]), None
        theirs = self.headers.get("X-Mnemosyne-Library")
        if method != "GET" and not path.startswith("library/"):
            if theirs and theirs != config.LIBRARY:
                return ({"error": "The app has switched to another folder. Reload the page.", "other_library": True}, 409), None
            if not config.LIBRARY and (path == "state" or path in families.POST_ROUTES):
                return ({"error": "Choose a folder first."}, 409), None
        return None, body

    def reply(self, res):
        """A module's answer: an object, or (status, object)."""
        status, obj = res if isinstance(res, tuple) else (200, res)
        return self.send_json(obj, status)

    def api(self, method, path, query, body):
        parts = path.split("/")
        head = parts[0]
        if head == "library":
            return self.reply(library.handle(method, path, body))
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
                config.CACHE.mkdir(parents=True, exist_ok=True)
                out = config.CACHE / f"{parts[1]}.wav"
                if not out.exists():
                    if not Path(r["path"]).exists():
                        return self.send_json({"error": "not found"}, 404)
                    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", r["path"], str(out)], check=True)
                return self.send_file(out, "audio/wav")
            return self.send_file(r["path"], AUDIO_TYPES.get(r["ext"]))
        if head == "peaks":
            r = db().execute("SELECT peaks FROM peaks WHERE file_id=?", (parts[1],)).fetchone()
            return self.send_bytes(r["peaks"].encode(), "application/json") if r else self.send_json([], 404)
        if head == "shoeboxes":
            return self.reply(shoeboxes.handle(method, path, body, all_files))
        if head == "vault-file":
            d = vault.box_dir(query.get("box", ""))
            p = (d / query.get("file", "")).resolve()
            if p.parent != d:
                return self.send_json({"error": "forbidden"}, 403)
            return self.send_file(p)
        if head in ("reveal", "open-als"):
            r = db().execute("SELECT path, ableton_als FROM files WHERE id=?", (parts[1],)).fetchone()
            if not r:
                return self.send_json({"error": "no such file"}, 404)
            target = r["path"] if head == "reveal" else r["ableton_als"]
            if not target:
                return self.send_json({"error": "no Ableton set matched"}, 404)
            subprocess.run(["open", "-R", target] if head == "reveal" else ["open", target])
            return self.send_json({"ok": True})
        if path == "state":
            p = config.STATE_FILE
            if method == "PUT":
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".tmp")
                tmp.write_text(json.dumps(body, indent=1))
                tmp.replace(p)
                return self.send_json({"ok": True})
            return self.send_json(json.loads(p.read_text()) if p.exists() else None)
        if (method == "GET" and path in families.GET_ROUTES) or (method == "POST" and path in families.POST_ROUTES):
            return self.reply(families.handle(method, path, body, all_files))
        if path == "map" and method == "GET":
            return self.send_json(clap.sound_map())
        if path == "search" and method == "POST":
            return self.reply(clap.search(body))
        if path == "search/status" and method == "GET":
            return self.send_json(clap.status())
        return self.send_json({"error": "unknown endpoint"}, 404)


STOP = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def _bye(*_):
    for s in STOP:           # it can come twice (uv passes it on): don't let the second one cut the clean-up short
        signal.signal(s, signal.SIG_IGN)
    raise SystemExit(0)


def _finish_writes(limit_s=40):
    """Take no more writes and wait for the ones under way (`shoebox new` may take 30 s)."""
    end = time.time() + limit_s
    with _writes:
        _open["closing"] = True
        while _open["writes"] and time.time() < end:
            _writes.wait(end - time.time())


def main():
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", config.PORT), Handler)
    except OSError as e:
        if e.errno != errno.EADDRINUSE:
            raise
        sys.exit(f"Port {config.PORT} is already in use. Is the app already open at http://localhost:{config.PORT}? "
                 "To use another port, set BOUNCE_PORT.")
    srv.daemon_threads = True
    again = []

    def restart():           # library.py calls this when another folder is ready
        again.append(True)
        srv.shutdown()

    library.restart = restart
    for s in STOP:
        if signal.getsignal(s) is not signal.SIG_IGN:
            signal.signal(s, _bye)     # so `finally` runs and no step or helper outlives the server
    print(f"Mnemosyne on http://localhost:{config.PORT}  (audio: {config.AUDIO_ROOT or 'no folder chosen yet'}, "
          f"vault: {config.VAULT})", flush=True)
    vault.sweep()            # what a write that was cut off may have left behind
    try:
        srv.serve_forever()
    finally:
        _finish_writes()     # also when stopping: a note or a decision is never cut off halfway
        library.cancel()
        clap.stop()
    if again:                # the same process starts over, so every module reads the new folder's paths
        srv.server_close()
        sys.stderr.flush()
        os.chdir(config.ROOT)
        os.execv(sys.executable, [sys.executable, "-m", "bounce.server"])


if __name__ == "__main__":
    main()
