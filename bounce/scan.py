"""Index every bounce: read-only walk of the audio folder into SQLite. Re-run any time; ids are stable.

    uv run python -m bounce.scan

Files matching a pattern in ignore.txt (config.IGNORE) are left out, and any rows already in the index for
them (files, features, peaks, neighbors) are deleted. analyze and embed then rebuild their maps without them.
If the folder isn't there (an unplugged drive) it stops before touching the index.
"""
import datetime as dt
import fnmatch
import hashlib
import json
import os
import re
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, names
from .steps import progress

SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
  id TEXT PRIMARY KEY,            -- sha1 of the path relative to the audio root, 10 hex chars
  path TEXT UNIQUE, rel TEXT, name TEXT, stem TEXT, ext TEXT, folder TEXT,
  size INTEGER, mtime REAL, birthtime REAL,
  date TEXT, date_source TEXT, dates TEXT, year INTEGER,
  bpm REAL, bpm_source TEXT, key TEXT, key_alt TEXT,
  version TEXT, version_n INTEGER, idea_key TEXT, title TEXT, tokens TEXT, type_words TEXT,
  is_stem INTEGER, stem_group TEXT, stem_track TEXT, twin_of TEXT,
  duration REAL, sample_rate INTEGER, channels INTEGER, codec TEXT, bits INTEGER,
  ableton_project TEXT, ableton_als TEXT,
  missing INTEGER DEFAULT 0, scanned_at TEXT
);
CREATE TABLE IF NOT EXISTS features (
  file_id TEXT PRIMARY KEY, tempo REAL, est_key TEXT, key_conf REAL,
  loudness REAL, dyn_range REAL, brightness REAL, flatness REAL, onset_rate REAL,
  low REAL, mid REAL, high REAL, busiest REAL, vec TEXT, map_x REAL, map_y REAL, analyzed_at TEXT
);
CREATE TABLE IF NOT EXISTS peaks (file_id TEXT PRIMARY KEY, peaks TEXT);
CREATE TABLE IF NOT EXISTS neighbors (file_id TEXT, other_id TEXT, rank INTEGER, score REAL,
  PRIMARY KEY (file_id, other_id));
"""


def connect():
    config.DATA.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(config.DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.executescript(SCHEMA)
    return db


def uid(rel):
    return hashlib.sha1(rel.encode()).hexdigest()[:10]


def probe(path):
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=30).stdout
        j = json.loads(out or "{}")
    except Exception:
        return {}
    st = next((s for s in j.get("streams", []) if s.get("codec_type") == "audio"), {})
    fmt = j.get("format", {})
    return {"duration": float(fmt.get("duration") or st.get("duration") or 0) or None,
            "sample_rate": int(st.get("sample_rate") or 0) or None,
            "channels": st.get("channels"), "codec": st.get("codec_name"),
            "bits": st.get("bits_per_raw_sample") and int(st["bits_per_raw_sample"]) or st.get("bits_per_sample") or None}


def ableton_projects():
    out = []
    if not config.ABLETON_ROOT.exists():
        return out
    for p in config.ABLETON_ROOT.iterdir():
        if not p.is_dir() or not p.name.endswith(" Project") and " Project " not in p.name:
            continue
        stem = p.name.rsplit(" Project", 1)[0]
        info = names.parse(stem)
        sets = sorted(p.glob("*.als"))
        main = next((s for s in sets if s.stem == stem), sets[0] if sets else None)
        out.append({"path": str(p), "als": str(main) if main else None, "date": info["date"],
                    "key": info["idea_key"] or "", "tokens": set(info["tokens"])})
    return out


def match_project(f, projects):
    """Best Ableton project for a bounce: same idea words, nearest date."""
    key, toks = f["idea_key"] or "", set(f["tokens_list"])
    best, best_score = None, 0
    for p in projects:
        score = 0
        if key and p["key"] and (key.startswith(p["key"]) or p["key"].startswith(key)) and len(min(key, p["key"], key=len)) >= 3:
            score += 3
        overlap = len((toks & p["tokens"]) - names.FILLER)
        score += min(overlap, 3)
        if score == 0:
            continue
        if f["date"] and p["date"]:
            days = abs((dt.date.fromisoformat(f["date"]) - dt.date.fromisoformat(p["date"])).days)
            score += 3 if days == 0 else 1.5 if days <= 14 else 0.5 if days <= 120 else -2
        if score > best_score:
            best, best_score = p, score
    return best if best_score >= 4 else None


def ignore_patterns():
    """ignore.txt: one glob per line, case ignored. A line starting with # is a comment, and so is the rest of
    a line after " #" (a # inside a name, as in "g#minor", is part of the pattern)."""
    if not config.IGNORE.exists():
        return []
    out = []
    for line in config.IGNORE.read_text().splitlines():
        line = line.strip()
        if line.startswith("#"):
            continue
        line = line.split(" #", 1)[0].split("\t#", 1)[0].strip()
        if line:
            out.append(line.lower())
    return out


def is_ignored(rel, patterns):
    """A pattern matches the file's name, or its path relative to the audio root (for "folder/*")."""
    rel = rel.lower()
    name = rel.rsplit("/", 1)[-1]
    return any(fnmatch.fnmatchcase(name, p) or fnmatch.fnmatchcase(rel, p) for p in patterns)


def forget(db, ids):
    """Delete every row the index holds for these files."""
    if not ids:
        return
    q = ",".join("?" * len(ids))
    db.execute(f"DELETE FROM neighbors WHERE file_id IN ({q}) OR other_id IN ({q})", [*ids, *ids])
    for table, col in (("peaks", "file_id"), ("features", "file_id"), ("files", "id")):
        db.execute(f"DELETE FROM {table} WHERE {col} IN ({q})", ids)
    db.commit()


def walk(root):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn.startswith(".") or Path(fn).suffix.lower() not in names.AUDIO_EXT:
                continue
            yield Path(dirpath) / fn


def build_row(path, now):
    rel = str(path.relative_to(config.AUDIO_ROOT))
    st = path.stat()
    stem = path.stem
    sub = Path(rel).parts[0] if len(Path(rel).parts) > 1 else ""
    info = names.parse(stem, path.parent.name if sub else "")
    birth = getattr(st, "st_birthtime", st.st_mtime)
    date, src = info["date"], info["date_source"]
    if not date:
        date, src = dt.date.fromtimestamp(min(birth, st.st_mtime)).isoformat(), "file"
    return {
        "id": uid(rel), "path": str(path), "rel": rel, "name": path.name, "stem": stem,
        "ext": path.suffix.lower().lstrip("."), "folder": sub, "size": st.st_size, "mtime": st.st_mtime,
        "birthtime": birth, "date": date, "date_source": src, "dates": json.dumps(info["dates"]),
        "year": int(date[:4]), "bpm": info["bpm"], "bpm_source": info["bpm_source"], "key": info["key"],
        "key_alt": info["key_alt"], "version": info["version"], "version_n": info["version_n"],
        "idea_key": info["idea_key"], "title": info["title"], "tokens": json.dumps(info["tokens"]),
        "tokens_list": info["tokens"], "type_words": json.dumps(info["type_words"]),
        "is_stem": 0, "stem_group": None, "stem_track": None, "twin_of": None,
        "missing": 0, "scanned_at": now,
    }


# ---------- stems: a folder that holds one song, track by track ----------
STEMS_RE = re.compile(r"(?<![a-z])(stems?|multi ?tracks?|track ?outs?)(?![a-z])")
TRACK_WORDS = {"piano", "guitar", "bass", "808", "drums", "percussion", "synth", "brass", "mallets", "chords", "melody",
               "riff", "vocals", "fx"}      # names.TYPE_WORDS values that name a part, not a style

VERSION_MARKS = names.VERSION_WORDS | {"no", "without", "minus"}


def _words(text):
    return [w for w in re.split(r"[_\s\-.\[\]()]+", text.lower()) if w]


def one_song(rows):
    """Do these files look like one song bounced track by track? All the same length, and either every name is
    "Song_ track" of one song, or what's left of the names after their shared start is mostly parts (bass, vocals).
    Versions of a song can share a length too, but there it's "v2", "final", "no drums" or nothing at all."""
    lengths = [r["duration"] for r in rows if r.get("duration")]
    stems = sorted({r["stem"] for r in rows})
    if len(stems) < 2 or len(lengths) < 2 or max(lengths) - min(lengths) > 0.1:
        return False
    if all("_ " in s for s in stems) and len({s.split("_ ", 1)[0] for s in stems}) == 1:
        return True
    shared = re.match(r".*[_\s\-.]|", os.path.commonprefix(stems))[0]     # whole words only
    rests = [_words(s[len(shared):]) for s in stems]
    if any(not ws or set(ws) & VERSION_MARKS or all(re.fullmatch(r"v?\d+", w) for w in ws) for ws in rests):
        return False
    parts = sum(any(names.TYPE_WORDS.get(re.sub(r"(?<=[a-z])\d+$", "", w)) in TRACK_WORDS for w in ws) for ws in rests)
    return parts > len(rests) / 2


def stem_folders(rows, folder="", named=False):
    """{folder (relative): its rows} for every folder of stems, from the top down. A folder that isn't one (a year,
    an album) is looked into, and files lying in it are ordinary."""
    here = [r for r in rows if os.path.dirname(r["rel"]) == folder]
    inner = {}
    for r in rows:
        rest = r["rel"][len(folder) + 1 if folder else 0:]
        if "/" in rest:
            inner.setdefault(os.path.join(folder, rest.split("/", 1)[0]), []).append(r)
    if folder:
        named = named or bool(STEMS_RE.search(Path(folder).name.lower()))
        if here and named or (here or len(inner) > 1) and one_song(rows):
            return {folder: rows}
    return {k: v for f, rs in inner.items() for k, v in stem_folders(rs, f, named).items()}


def mark_stems(rows):
    for group, rs in stem_folders(rows).items():
        sub = Path(group).name
        for r in rs:
            song, track = r["stem"].split("_ ", 1) if "_ " in r["stem"] else (r["stem"], None)
            info = names.parse(r["stem"], sub)
            r.update(is_stem=1, stem_group=group, stem_track=track, bpm=info["bpm"], bpm_source=info["bpm_source"],
                     type_words=json.dumps(info["type_words"]),
                     idea_key=names.parse(song, sub)["idea_key"] or names.parse(sub)["idea_key"] or sub.lower())


def main():
    gone_msg = f"{config.AUDIO_ROOT} isn't there, so the index is left as it was"
    if not config.AUDIO_ROOT or not config.AUDIO_ROOT.is_dir():
        sys.exit(gone_msg if config.AUDIO_ROOT else "no folder chosen yet")
    now = dt.datetime.now().isoformat(timespec="seconds")
    db = connect()
    patterns = ignore_patterns()
    drop = [r["id"] for r in db.execute("SELECT id, rel FROM files") if is_ignored(r["rel"], patterns)]
    forget(db, drop)
    known = {r["path"]: dict(r) for r in db.execute("SELECT path, size, mtime, duration, sample_rate, channels, codec, bits FROM files")}
    rows, n_ignored = [], 0
    for p in walk(config.AUDIO_ROOT):
        if is_ignored(str(p.relative_to(config.AUDIO_ROOT)), patterns):
            n_ignored += 1
            continue
        try:
            rows.append(build_row(p, now))
        except OSError as e:     # a broken link, or a file that went away
            print(f"skipped {p.name}: {e.strerror}", flush=True)
    print(f"ignored {n_ignored} files ({config.IGNORE.name}); removed {len(drop)} ignored files from the index",
          flush=True)
    if not rows:
        sys.exit("no audio files to index")
    todo = [r for r in rows if r["path"] not in known or known[r["path"]]["size"] != r["size"]
            or known[r["path"]]["duration"] is None]
    print(f"{len(rows)} audio files, probing {len(todo)}", flush=True)
    with ThreadPoolExecutor(12) as ex:
        for n, (r, pr) in enumerate(zip(todo, ex.map(lambda r: probe(r["path"]), todo)), 1):
            r.update(pr)
            progress(n, len(todo))
    if not config.AUDIO_ROOT.is_dir():      # unplugged meanwhile: what the walk didn't see isn't gone
        sys.exit(gone_msg)
    probed = ("duration", "sample_rate", "channels", "codec", "bits")
    for r in rows:
        if r["path"] in known and "duration" not in r:
            r.update({k: known[r["path"]][k] for k in probed})
        for k in probed:         # every row needs every column, also a file ffprobe can't read
            r.setdefault(k, None)
    unread = sum(1 for r in rows if r["codec"] is None)
    if unread:
        print(f"{unread} files can't be read as audio, so they're left out", flush=True)
    mark_stems(rows)
    # wav/mp3 twins: same folder and stem, keep the wav as the original
    by_stem = {}
    for r in rows:
        by_stem.setdefault((os.path.dirname(r["rel"]), r["stem"].lower()), []).append(r)
    for group in by_stem.values():
        if len(group) > 1:
            group.sort(key=lambda r: (r["ext"] != "wav", r["ext"]))
            for r in group[1:]:
                r["twin_of"] = group[0]["id"]
    projects = ableton_projects()
    matched = 0
    for r in rows:
        p = match_project(r, projects)
        r["ableton_project"], r["ableton_als"] = (p["path"], p["als"]) if p else (None, None)
        matched += bool(p)
    cols = [c for c in rows[0] if c != "tokens_list"]
    db.executemany(
        f"INSERT INTO files ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
        f"ON CONFLICT(path) DO UPDATE SET {','.join(f'{c}=excluded.{c}' for c in cols if c != 'path')}",
        [[r.get(c) for c in cols] for r in rows])
    seen = {r["path"] for r in rows}
    gone = [p for p in known if p not in seen]
    db.executemany("UPDATE files SET missing=1 WHERE path=?", [(p,) for p in gone])
    db.commit()
    print(f"indexed {len(rows)} ({len(gone)} missing), {matched} matched to an Ableton project, "
          f"{sum(1 for r in rows if r['twin_of'])} wav/mp3 twins → {config.DB}")


if __name__ == "__main__":
    main()
