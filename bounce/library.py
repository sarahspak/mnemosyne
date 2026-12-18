"""The audio folder: which one is in use, choosing another, and the job that gets a folder ready.

  GET  /api/library           the folder in use, the ones used before, and the job if there is one
  POST /api/library/choose    {}        opens the Mac's folder window → {folder} or {cancelled: true}
  POST /api/library/check     {folder}  can this folder be used? how many audio files does it hold?
  POST /api/library/open      {folder}  starts the job (202)
  POST /api/library/cancel    {}        stops the job, closes the folder window; dismisses a job that's over

The job runs the four steps for that folder's library as child processes (BOUNCE_LIBRARY), then makes it current
and has the server start again in place, so no module keeps the old paths. Until then the folder in use stays in
use, and it still is after a failure or a cancel. The chosen folder is only ever read.

    uv run python -m bounce.library      exit 0 if there's a folder to index (run.sh asks before the steps)
"""
import datetime as dt
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
from collections import deque
from pathlib import Path

from . import clap, config, scan, vault
from .steps import whole

STEPS = [("scan", "finding files"), ("analyze", "listening"), ("fingerprint", "matching audio"),
         ("embed", "placing by sound")]
NO_FFMPEG = "The app needs ffmpeg to read audio, and it isn't installed. On a Mac: brew install ffmpeg"
MUST = {"scan", "analyze"}       # without the other two the app still works, just with less (as in run.sh)
CHOOSE = ["try", "activate", "end try",
          'POSIX path of (choose folder with prompt "Choose the folder that holds your audio")']
_lock = threading.RLock()
_G = {"job": None, "thread": None, "proc": None, "chooser": None, "stop": False}
restart = None                   # set by server.main(): ends this server so it can start again


# ---------- settings ----------

def save_settings(settings):
    config.BASE.mkdir(parents=True, exist_ok=True)
    with whole(config.SETTINGS) as tmp:
        tmp.write_text(json.dumps(settings, indent=1))


def _remember(i, **changes):
    """Add to one library's entry (made if it's new); current=True also makes it the one in use."""
    with _lock:
        s = config.read_settings()
        if changes.pop("current", False):
            s["current"] = i
        s["libraries"].setdefault(i, {}).update(changes)
        save_settings(s)


# ---------- what's there ----------

def _count(lib):
    rows = config.read_index(config.BASE / lib["dir"] / "archive.sqlite", "SELECT count(*) FROM files WHERE missing=0 AND codec IS NOT NULL")
    return rows[0][0] if rows else 0


def _name(folder):
    return Path(folder).name or str(folder)


def _notes():
    """Plain sentences about what the folder in use is missing."""
    if not config.DB.exists():
        return []
    out = []
    for where, text in (("codec IS NULL", "couldn't be read as audio and {} left out."),
                        ("codec IS NOT NULL AND id NOT IN (SELECT file_id FROM features)",
                         "{} not on the map yet: under a second long, or the last run was stopped.")):
        rows = config.read_index(config.DB, f"SELECT count(*) FROM files WHERE missing=0 AND {where}")
        n = rows[0][0] if rows else 0
        if n:
            out.append(f"{n} file{'s' if n > 1 else ''} " + text.format("are" if n > 1 else "is"))
    if not (config.CLAP_DIR / "clap_map.json").exists():
        out.append("There's no CLAP sound map for this folder, so the map uses the simpler one and searching by sound is off."
                   + ("" if clap.WEIGHTS.exists() else " The CLAP weights are missing from models/hf."))
    return out


def status():
    settings = config.read_settings()
    libs = {i: lib for i, lib in settings["libraries"].items() if lib.get("opened") or i == config.LIBRARY}
    if config.LIBRARY and config.LIBRARY not in libs:      # a folder set by BOUNCE_AUDIO_ROOT, never opened in the app
        libs[config.LIBRARY] = {"folder": str(config.AUDIO_ROOT), "dir": str(config.DATA.relative_to(config.BASE))}
    rows = [{"id": i, "folder": lib["folder"], "name": _name(lib["folder"]), "files": _count(lib),
             "exists": Path(lib["folder"]).is_dir(), "current": i == config.LIBRARY}
            for i, lib in sorted(libs.items(), key=lambda kv: kv[1].get("opened") or "", reverse=True)]
    cur = next((r for r in rows if r["current"]), None)
    with _lock:
        job = dict(_G["job"]) if _G["job"] else None
    return {"folder": cur and cur["folder"], "name": cur and cur["name"], "exists": bool(cur and cur["exists"]),
            "locked": config.LOCKED, "files": cur["files"] if cur else 0, "can_choose": can_choose(), "has_vault": vault.there(),
            "libraries": rows, "job": job, "notes": _notes()}


# ---------- is this folder usable? ----------

def _within(path, parent):
    """Is path the folder `parent`, or inside it? (samefile, so letter case and links don't matter)"""
    for p in (path, *path.parents):
        try:
            if os.path.samefile(p, parent):
                return True
        except OSError:
            if p == parent:
                return True
    return False


def has_ffmpeg():
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def check(text):
    text = text.strip() if isinstance(text, str) else ""
    while len(text) > 1 and text[0] == text[-1] and text[0] in "'\"":
        text = text[1:-1].strip()
    if not text:
        return {"ok": False, "error": "Give the path of a folder."}
    try:
        folder = Path(text).expanduser()
        if not folder.is_absolute():
            return {"ok": False, "error": "Give the whole path, starting with / or ~."}
        folder = folder.resolve()
        if not folder.exists():
            return {"ok": False, "error": f"There's no folder at {folder}."}
        if not folder.is_dir():
            return {"ok": False, "error": f"{folder} is a file, not a folder."}
        os.listdir(folder)
    except PermissionError:
        return {"ok": False, "error": f"The app isn't allowed to read {text}."}
    except (OSError, RuntimeError, ValueError):     # a drive that fails, ~nobody, a path that can't be one
        return {"ok": False, "error": f"{text[:200]} can't be read."}
    base = config.BASE.resolve()
    if _within(base, folder) or _within(folder, base):
        return {"ok": False, "error": f"{folder} holds the app's own data, or is part of it. Choose another folder."}
    patterns = scan.ignore_patterns()
    n = sum(1 for p in scan.walk(folder) if not scan.is_ignored(str(p.relative_to(folder)), patterns))
    if not n:
        return {"ok": False, "error": f"There's no audio in {folder}."}
    if not has_ffmpeg():
        return {"ok": False, "error": NO_FFMPEG}
    settings = config.read_settings()
    i = config.find_library(settings, folder)
    known = settings["libraries"].get(i)
    folder = known["folder"] if known else str(folder)
    return {"ok": True, "folder": folder, "name": _name(folder), "files": n, "known": bool(known and known.get("opened")),
            "current": i is not None and i == config.LIBRARY}


# ---------- the job ----------

def _refuse():
    if config.LOCKED:
        return 409, {"error": "The folder is set by BOUNCE_AUDIO_ROOT, so it can't be changed here."}
    if _G["job"] and _G["job"]["state"] in ("running", "restarting"):
        return 409, {"error": f"The app is already getting {_G['job']['name']} ready."}
    return None


def open_folder(text):
    no = _refuse()
    if no:
        return no
    c = check(text)
    if not c["ok"]:
        return 400, {"error": c["error"]}
    with _lock:
        no = _refuse()          # another request may have got here first
        if no:
            return no
        i = config.find_library(config.read_settings(), c["folder"])
        if not i:
            i = config.library_id(c["folder"])
            _remember(i, folder=c["folder"], dir=f"libraries/{i}")
        _G["stop"] = False
        _G["job"] = {"folder": c["folder"], "name": c["name"], "state": "running", "step": 1, "steps": len(STEPS),
                     "label": STEPS[0][1], "done": None, "total": None, "error": None}
        _G["thread"] = threading.Thread(target=_work, args=(i, Path(c["folder"])), daemon=True)
        _G["thread"].start()
        return 202, {"job": dict(_G["job"])}


def _step(i, module):
    """Run one step for library i; its progress goes into the job, the rest of what it prints to the server's log.
    Returns (exit code, the last line it printed)."""
    env = {**os.environ, "BOUNCE_LIBRARY": i, "BOUNCE_PROGRESS": "1"}
    with _lock:
        if _G["stop"]:
            return None, ""
        p = _G["proc"] = subprocess.Popen([sys.executable, "-m", f"bounce.{module}"], cwd=config.ROOT, env=env, text=True,
                                          errors="replace", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT, start_new_session=True)
    last = deque(maxlen=1)
    for line in p.stdout:
        if line.startswith("@ "):
            done, total = line.split()[1:3]
            _G["job"].update(done=int(done), total=int(total))
        else:
            sys.stderr.write(line)
            if line.strip():
                last.append(line.strip())
    return p.wait(), "".join(last)


def _work(i, folder):
    job = _G["job"]

    def over(state, error=None):
        with _lock:
            _G["proc"] = None
            job.update(state=state, error=error)

    try:
        for n, (module, label) in enumerate(STEPS, 1):
            job.update(step=n, label=label, done=None, total=None)
            code, last = _step(i, module)
            if _G["stop"]:
                return over("cancelled")
            if not folder.is_dir():
                return over("failed", f"{folder} went away before it was ready.")
            if code and module in MUST:
                return over("failed", f"Stopped while {label}: {last}")
        with _lock:
            if _G["stop"]:
                return over("cancelled")
            _remember(i, current=True, opened=dt.datetime.now().isoformat(timespec="seconds"))
            over("restarting")
    except Exception as e:  # noqa: BLE001  (say so on the page rather than hang at "running")
        return over("failed", str(e))
    restart()


def _kill(p):
    """End a child process and everything it started (ffmpeg, pool workers)."""
    if p.poll() is not None:
        return
    for sig, wait in ((signal.SIGTERM, 3), (signal.SIGKILL, 3)):
        try:
            os.killpg(p.pid, sig)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            p.wait(wait)
            return
        except subprocess.TimeoutExpired:
            pass


def cancel():
    with _lock:
        job, chooser = _G["job"], _G["chooser"]
        running = job and job["state"] == "running"
        if running:
            _G["stop"] = True
        elif job and job["state"] != "restarting":
            _G["job"] = None
    if chooser:
        _kill(chooser)
    if running:
        if _G["proc"]:
            _kill(_G["proc"])
        _G["thread"].join(5)      # so the next GET already says "cancelled"
    return {"ok": True}


# ---------- the Mac's folder window ----------

def can_choose():
    return sys.platform == "darwin" and bool(shutil.which("osascript"))


def choose():
    """Opens the folder window and waits for it. One at a time: a new one closes the one before."""
    if not can_choose():
        return 501, {"error": "There's no folder window here. Paste the folder's path instead."}
    with _lock:
        if _G["chooser"]:
            _kill(_G["chooser"])
        p = _G["chooser"] = subprocess.Popen(["osascript", *(a for line in CHOOSE for a in ("-e", line))], text=True,
                                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                             start_new_session=True)
    out, err = p.communicate()
    with _lock:
        if _G["chooser"] is p:
            _G["chooser"] = None
    folder = out.rstrip("\n")
    if p.returncode == 0 and folder:
        return {"folder": folder.rstrip("/") or "/"}
    if p.returncode < 0 or "-128" in err:      # closed by cancel(), or by its own Cancel button
        return {"cancelled": True}
    return 500, {"error": f"The folder window couldn't open. Paste the folder's path instead. ({err.strip()[:200]})"}


def handle(method, path, body):
    body = body if isinstance(body, dict) else {}
    if method == "GET" and path == "library":
        return status()
    if method == "POST" and path == "library/choose":
        return choose()
    if method == "POST" and path == "library/check":
        return check(body.get("folder"))
    if method == "POST" and path == "library/open":
        return open_folder(body.get("folder"))
    if method == "POST" and path == "library/cancel":
        return cancel()
    return 404, {"error": f"unknown: {method} {path}"}


def main():
    if not config.AUDIO_ROOT:
        sys.exit("No folder chosen yet: the app will ask for one.")
    if not config.AUDIO_ROOT.is_dir():
        sys.exit(f"{config.AUDIO_ROOT} isn't there: starting with what's already indexed.")
    if not has_ffmpeg():
        sys.exit(f"{NO_FFMPEG}\nStarting with what's already indexed.")


if __name__ == "__main__":
    main()
