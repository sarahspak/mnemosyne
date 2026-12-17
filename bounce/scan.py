"""Index every bounce: read-only walk of the audio folder into SQLite. Re-run any time; ids are stable.

    uv run python -m bounce.scan
"""
import datetime as dt
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import config, names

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


def walk():
    root = config.AUDIO_ROOT
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not d.startswith(".")]
        for fn in filenames:
            if fn.startswith(".") or Path(fn).suffix.lower() not in names.AUDIO_EXT:
                continue
            yield Path(dirpath) / fn


def build_row(path, now):
    rel = str(path.relative_to(config.AUDIO_ROOT))
    st = path.stat()
    sub = Path(rel).parts[0] if len(Path(rel).parts) > 1 else ""
    stem = path.stem
    is_stem = 1 if sub else 0
    song, track = stem, None
    if is_stem and "_ " in stem:
        song, track = stem.split("_ ", 1)
    info = names.parse(stem, sub)
    if is_stem:
        song_info = names.parse(song, sub)
        info["idea_key"] = song_info["idea_key"] or names.parse(sub)["idea_key"] or sub.lower()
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
        "is_stem": is_stem, "stem_group": sub or None, "stem_track": track, "twin_of": None,
        "missing": 0, "scanned_at": now,
    }


def main():
    if not config.AUDIO_ROOT.exists():
        sys.exit(f"{config.AUDIO_ROOT} is not mounted")
    now = dt.datetime.now().isoformat(timespec="seconds")
    db = connect()
    known = {r["path"]: dict(r) for r in db.execute("SELECT path, size, mtime, duration, sample_rate, channels, codec, bits FROM files")}
    rows = [build_row(p, now) for p in walk()]
    todo = [r for r in rows if r["path"] not in known or known[r["path"]]["size"] != r["size"]
            or known[r["path"]]["duration"] is None]
    print(f"{len(rows)} audio files, probing {len(todo)}", flush=True)
    with ThreadPoolExecutor(12) as ex:
        for r, pr in zip(todo, ex.map(lambda r: probe(r["path"]), todo)):
            r.update(pr)
    for r in rows:
        if r["path"] in known and "duration" not in r:
            r.update({k: known[r["path"]][k] for k in ("duration", "sample_rate", "channels", "codec", "bits")})
    # wav/mp3 twins: same folder and stem, keep the wav as the original
    by_stem = {}
    for r in rows:
        by_stem.setdefault((r["folder"], r["stem"].lower()), []).append(r)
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
