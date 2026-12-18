"""Paths and settings. Override with environment variables (tests point BOUNCE_DATA and BOUNCE_VAULT at scratch copies).

The audio folder is chosen in the app (library.py) and kept in BASE/settings.json. Every folder used is a library
with its own index, maps, decisions and state, so nothing mixes; DATA is the current one's. Which one is current:
  BOUNCE_LIBRARY     a library's id: runs a step for a library that isn't current yet
  BOUNCE_AUDIO_ROOT  a folder: overrides the choice and locks it (tests, scripts)
  settings.json      the choice made in the app; with none yet, AUDIO_ROOT is None and the app asks for one
"""
import hashlib
import json
import os
import sqlite3
import urllib.parse
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ABLETON_ROOT = Path(os.environ.get("BOUNCE_ABLETON_ROOT", "/Volumes/T7/Splice_Ableton_Projects"))
VAULT = Path(os.environ.get("BOUNCE_VAULT", Path.home() / "Documents/Art"))
BOXES = VAULT / "Shoeboxes"
PORT = int(os.environ.get("BOUNCE_PORT", "8417"))
SHOEBOX_CLI = Path(os.environ.get("BOUNCE_SHOEBOX_CLI", Path.home() / ".local/bin/shoebox"))
WEB = ROOT / "web"
HF_HOME = Path(os.environ.get("BOUNCE_HF_HOME", ROOT / "models/hf"))   # CLAP weights (git-ignored)
IGNORE = Path(os.environ.get("BOUNCE_IGNORE", ROOT / "ignore.txt"))   # tracked: bounces the app leaves out

# Everything the app writes lives under BASE (git-ignored).
BASE = Path(os.environ.get("BOUNCE_DATA", ROOT / "data"))
SETTINGS = BASE / "settings.json"     # {"current": id, "libraries": {id: {"folder", "dir", "opened"}}, "own_names"?: [word]}


def library_id(folder):
    return hashlib.sha1(str(Path(folder).resolve()).encode()).hexdigest()[:10]


def read_index(db, sql):
    """Rows from an index file, opened read-only; none if it isn't there or isn't an index."""
    if not db.exists():
        return []
    c = None
    try:
        c = sqlite3.connect(f"file:{urllib.parse.quote(str(db))}?mode=ro", uri=True, timeout=5)
        return c.execute(sql).fetchall()
    except sqlite3.Error:
        return []
    finally:
        if c:
            c.close()


def read_settings():
    """The libraries and which is current. With none saved yet, an index made before folders could be chosen counts
    as the current library and stays where it is (dir "."); its folder is each file's path minus its rel."""
    saved = {}
    if SETTINGS.exists():
        try:
            saved = json.loads(SETTINGS.read_text())
        except ValueError:
            raise SystemExit(f"{SETTINGS} isn't valid JSON, so the app can't tell which folder is in use. Fix it, or "
                             "move it away to choose the folder again.") from None
    if saved.get("libraries"):
        return saved
    roots = Counter(path[:-len(rel) - 1] for path, rel in read_index(BASE / "archive.sqlite", "SELECT path, rel FROM files")
                    if path.endswith("/" + rel))
    if not roots:
        return {**saved, "current": None, "libraries": {}}
    folder = roots.most_common(1)[0][0]
    return {**saved, "current": library_id(folder), "libraries": {library_id(folder): {"folder": folder, "dir": "."}}}


def find_library(settings, folder):
    """The id of the library for a folder, however its path is written (letter case, links); None if it's new."""
    folder = Path(folder)
    for i, lib in settings["libraries"].items():
        if lib["folder"] == str(folder):
            return i
        try:
            if os.path.samefile(lib["folder"], folder):
                return i
        except OSError:      # one of them isn't there now
            pass
    return None


def _current():
    """(id, folder, dir) of this process's library; all None when no folder has been chosen."""
    settings = read_settings()
    i, locked = os.environ.get("BOUNCE_LIBRARY"), os.environ.get("BOUNCE_AUDIO_ROOT")
    if not i and locked:
        folder = Path(locked).expanduser().resolve()
        i = find_library(settings, folder)
        if not i:
            return library_id(folder), folder, f"libraries/{library_id(folder)}"
    i = i or settings["current"]
    if not i:
        return None, None, None
    lib = settings["libraries"][i]
    return i, Path(lib["folder"]), lib["dir"]


OWN_NAMES = {str(n).lower() for n in read_settings().get("own_names") or []}     # the user's, for names.py to skip
LOCKED = bool(os.environ.get("BOUNCE_AUDIO_ROOT"))
LIBRARY, AUDIO_ROOT, _dir = _current()
DATA = BASE / (_dir or "libraries/none")   # with no folder chosen: a path that's never made
DB = DATA / "archive.sqlite"          # the index: files, features, peaks, neighbors
CACHE = DATA / "cache"                # WAV copies of AIFF bounces (Chrome can't play AIFF)
CLAP_DIR = DATA / "clap"              # CLAP embeddings, map, neighbours, text cache (embed.py)
FP_DIR = DATA / "fingerprints"        # audio fingerprints fp/<id>.npz and matches.json (fingerprint.py)
DECISIONS = DATA / "decisions.json"   # the user's joins, rejects, stars, titles, rules, adoptions
STATE_FILE = DATA / "state.json"      # UI state: islands, saved searches
