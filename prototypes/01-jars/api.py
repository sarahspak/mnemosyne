"""Jars backend. The file system is the database.

Each jar is a real folder under JARS_ROOT; each member is a symlink to the original bounce, named
"<YYYY-MM-DD> <original name>". Membership is read back from the folders on every request, so renaming
or moving links (or jar folders) in Finder is followed. Only "lying" decisions, listening history,
today's hand and concepts live in data/01-jars/.

Endpoints (under /api/p/01-jars/):
  GET  state                     jars (read from disk), pending jars, lying, history, concepts, root info
  GET  dig?size=5&deal=0         today's hand (stored, so a reload keeps it)
  GET  sweep                     every card, oldest first
  POST jar      {name}           a new jar (kept pending until something is filed into it)
  POST file     {file_id, jar}   file into a jar (moves the link if it lived in another jar: one home)
  POST unfile   {file_id}        remove its links (undo of a first filing)
  POST lie      {key, ids}       let a card lie (comes back after a year)
  POST unlie    {key}
  POST heard    {id}
  POST dismiss  {jar, count}     "not yet" on a ringing jar
  POST concept  {jar, title, feeling, ids}
  POST concept-box {concept, box}
  POST box-preview {title, ids, jar}   the exact lines a shoebox would get (nothing is written)
"""
import datetime as dt
import json
import os
import random
import re
import time
import unicodedata
from pathlib import Path

ROOT = Path(os.environ.get("BOUNCE_JARS_ROOT", "/Volumes/T7/11_sound_folders"))
DATE_PREFIX = re.compile(r"^\d{4}-\d{2}-\d{2} ")
BAD_JAR = re.compile(r'[/\\:]|^\.')
BAD_BOX = re.compile(r'[\\/:#^\[\]|*"<>?]')  # same as the shoebox CLI
LIE_DAYS = 365
RING_AT = 8

README = """\
SOUND FOLDERS (jars)
====================

Made by the "Jars" prototype of the bounce archive (~/repos/bounce-archive).

Each folder here is a jar: a sound folder sorted by character, not by project
(after Pavel Milyakov's archive). Each item inside is a SYMLINK to the original
bounce in /Volumes/T7/01_bounced_audio, named "<YYYY-MM-DD> <original name>"
so a jar sorts by date. The originals are never moved, renamed or copied.

This folder IS the database. The app reads jar membership back from these
folders every time, so you can work in Finder too:
  - rename a link             -> still the same file (the app follows the link)
  - move a link to another jar -> the file now lives in that jar
  - rename a jar folder        -> the jar is renamed
  - delete a link              -> the file leaves the jar (the original is untouched)
  - a new folder               -> a new jar
A file lives in one jar. Free tags, listening history and "let it lie"
decisions are kept by the app, not here.

Finder aliases (File > Make Alias) are not symlinks and are not read.
Use the app, or `ln -s <original> <jar>/` in Terminal.

In Ableton Live you can add this folder to the browser as a Place
(Browser > Places > Add Folder...). Whether Live's browser lists the
symlinked files has not been checked. If it doesn't, APFS clones
(`cp -c <original> <jar>/`) take no extra space on this drive and the app
also recognises them (by name and size); a clone is a separate file, though,
so moving it between jars in Finder works but the app can't move it for you.
"""


# ---------- small storage ----------

def _load(ctx, name, default):
    p = ctx.data_dir / name
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def _save(ctx, name, obj):
    p = ctx.data_dir / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(p)


def nfc(s):
    return unicodedata.normalize("NFC", s)


# ---------- cards: version groups of non-stem files ----------

def cards_of(files):
    groups = {}
    for f in files:
        if f["is_stem"] or f["twin_of"]:
            continue
        groups.setdefault(f["idea_key"] or "id:" + f["id"], []).append(f)
    out = []
    for key, fs in groups.items():
        fs.sort(key=lambda f: (f["date"] or "", f["version_n"] or 0, f["name"]))
        out.append({"key": key, "ids": [f["id"] for f in fs], "title": fs[-1]["title"] or fs[-1]["stem"],
                    "first": fs[0]["date"], "dates": [f["date"] for f in fs if f["date"]]})
    out.sort(key=lambda c: (c["first"] or "9999", c["key"]))
    return out


# ---------- jars: read from disk ----------

def scan(files):
    by_path = {nfc(f["path"]): f["id"] for f in files}
    by_name = {}
    for f in files:
        by_name.setdefault(nfc(f["name"]), f)
    jars = []
    if not ROOT.is_dir():
        return jars
    for d in ROOT.iterdir():
        if not d.is_dir() or d.name.startswith("."):
            continue
        members, foreign = [], []
        for e in sorted(d.iterdir(), key=lambda p: p.name):
            if e.name.startswith(".") or e.name == "README.txt":
                continue
            fid = None
            if e.is_symlink():
                target = os.path.normpath(os.path.join(str(d), os.readlink(e)))
                fid = by_path.get(nfc(target))
            elif e.is_file():  # an APFS clone or copy: match by original name and size
                f = by_name.get(nfc(DATE_PREFIX.sub("", e.name)))
                if f and e.stat().st_size == f["size"]:
                    fid = f["id"]
            if fid:
                members.append({"id": fid, "link": e.name, "symlink": e.is_symlink()})
            else:
                foreign.append(e.name)
        st = d.stat()
        jars.append({"name": d.name, "birth": getattr(st, "st_birthtime", st.st_ctime),
                     "members": members, "foreign": foreign})
    jars.sort(key=lambda j: (j["birth"], j["name"]))
    return jars


def all_jars(ctx, files):
    jars = scan(files)
    names = {j["name"] for j in jars}
    pending = [p for p in _load(ctx, "pending.json", []) if p["name"] not in names]
    for p in pending:
        jars.append({"name": p["name"], "birth": p["at"], "members": [], "foreign": [], "pending": True})
    return jars


def homes(jars):
    out = {}
    for j in jars:
        for m in j["members"]:
            out.setdefault(m["id"], j["name"])
    return out


def handled_keys(ctx, files, jars):
    """Cards that are settled: a member lives in a jar, or it was let lie less than a year ago."""
    home = homes(jars)
    lying = _load(ctx, "lying.json", {})
    cutoff = (dt.date.today() - dt.timedelta(days=LIE_DAYS)).isoformat()
    done = set()
    for c in cards_of(files):
        if any(i in home for i in c["ids"]):
            done.add(c["key"])
        elif c["key"] in lying and lying[c["key"]]["date"] > cutoff:
            done.add(c["key"])
    return done


# ---------- the hand ----------

def doy_dist(a, today):
    """Days between a's month/day and today's, ignoring the year (wrapping round New Year)."""
    try:
        same = a.replace(year=today.year)
    except ValueError:  # Feb 29
        same = dt.date(today.year, 2, 28)
    d = abs((same - today).days)
    return min(d, 365 - d)


def deal(ctx, files, jars, size, deal_n):
    rng = random.Random(f"{dt.date.today()}-{size}-{deal_n}")
    cards = cards_of(files)
    done = handled_keys(ctx, files, jars)
    pool = [c for c in cards if c["key"] not in done]
    history = _load(ctx, "history.json", {})
    k = max(1, size // 5)
    quota = {"day": k, "never": 2 * k, "near": k}
    quota["wild"] = size - sum(quota.values())
    hand, used = [], set()

    def take(c, why):
        used.add(c["key"])
        hand.append({"key": c["key"], "ids": c["ids"], "why": why})

    today = dt.date.today()
    # on this day: same month and day in an earlier year, else the nearest date
    scored = []
    for c in pool:
        best = min(((doy_dist(dt.date.fromisoformat(d), today), d) for d in c["dates"]), default=None)
        if best:
            scored.append((best[0], rng.random(), best[1], c))
    scored.sort(key=lambda t: (t[0], t[1]))
    for dist, _, d, c in scored[:quota["day"]]:
        when = dt.date.fromisoformat(d).strftime("%b %-d, %Y")
        take(c, f"on this day · {when}" if dist == 0 else f"nearest to today · {when} ({dist} days off)")
    # never heard
    never = [c for c in pool if c["key"] not in used and not any(i in history for i in c["ids"])]
    for c in rng.sample(never, min(len(never), quota["never"])):
        take(c, "never heard")
    # near the fullest jar
    full = max((j for j in jars if j["members"]), key=lambda j: len(j["members"]), default=None)
    near_n = quota["near"]
    if full:
        twin = {f["id"]: f["twin_of"] for f in files if f["twin_of"]}
        card_of = {i: c for c in pool for i in c["ids"]}
        score = {}
        for m in full["members"]:
            for r in ctx.db.execute("SELECT other_id, score FROM neighbors WHERE file_id=?", (m["id"],)):
                oid = twin.get(r["other_id"], r["other_id"])
                c = card_of.get(oid)
                if c and c["key"] not in used:
                    score[c["key"]] = score.get(c["key"], 0) + r["score"]
        ranked = sorted(score, key=lambda key: -score[key])
        by_key = {c["key"]: c for c in pool}
        for key in ranked[:near_n]:
            take(by_key[key], f"sounds like the “{full['name']}” jar")
        near_n -= min(near_n, len(ranked))
    # wildcards (and whatever the other slots couldn't fill)
    rest = [c for c in pool if c["key"] not in used]
    rng.shuffle(rest)
    for c in rest[:size - len(hand)]:
        take(c, "wildcard" if full or near_n == 0 else "wildcard (no jars yet)")
    return hand


# ---------- filing ----------

def ensure_root():
    created = not ROOT.exists()
    ROOT.mkdir(parents=True, exist_ok=True)
    if not (ROOT / "README.txt").exists():
        (ROOT / "README.txt").write_text(README)
    return created


def free_name(d, name):
    p = d / name
    stem, ext = os.path.splitext(name)
    n = 2
    while p.exists() or p.is_symlink():
        p = d / f"{stem} ({n}){ext}"
        n += 1
    return p


def file_into(ctx, fid, jar):
    f = ctx.file(fid)
    if not f:
        return 404, {"error": "no such file"}
    if not jar or BAD_JAR.search(jar):
        return 400, {"error": "bad jar name"}
    files = ctx.files()
    jars = scan(files)
    created = ensure_root()
    jd = ROOT / jar
    jd.mkdir(exist_ok=True)
    _save(ctx, "pending.json", [p for p in _load(ctx, "pending.json", []) if p["name"] != jar])
    frm = None
    for j in jars:
        for m in j["members"]:
            if m["id"] != fid:
                continue
            if j["name"] == jar:
                return {"ok": True, "already": True, "link": str(jd / m["link"]), "created_root": created}
            src = ROOT / j["name"] / m["link"]
            if m["symlink"]:
                dst = free_name(jd, m["link"])
                os.rename(src, dst)  # keep the link's name: she may have renamed it in Finder
                frm = frm or j["name"]
                link = dst
    if not frm:
        link = free_name(jd, f"{f['date'] or 'undated'} {f['name']}")
        os.symlink(f["path"], link)
    return {"ok": True, "from": frm, "link": str(link), "created_root": created}


def unfile(ctx, fid):
    removed = []
    for j in scan(ctx.files()):
        for m in j["members"]:
            p = ROOT / j["name"] / m["link"]
            if m["id"] == fid and m["symlink"]:
                p.unlink()
                removed.append(str(p))
    return {"ok": True, "removed": removed}


# ---------- handler ----------

def handle(method, path, query, body, ctx):
    body = body or {}
    if method == "GET" and path == "state":
        files = ctx.files()
        jars = all_jars(ctx, files)
        return {"root": str(ROOT), "root_exists": ROOT.is_dir(), "jars": jars,
                "lying": _load(ctx, "lying.json", {}), "history": _load(ctx, "history.json", {}),
                "concepts": _load(ctx, "concepts.json", []), "dismissed": _load(ctx, "dismissed.json", {}),
                "ring_at": RING_AT, "handled": sorted(handled_keys(ctx, files, jars)),
                "sweep_at": _load(ctx, "sweep.json", {}).get("at")}

    if method == "GET" and path == "dig":
        size = int(query.get("size", 5))
        deal_n = int(query.get("deal", 0))
        today = dt.date.today().isoformat()
        saved = _load(ctx, "dig.json", {})
        if saved.get("date") != today:
            saved = {"date": today, "hands": {}}
        slot = f"{size}-{deal_n}"
        if slot not in saved["hands"]:  # deal once; a reload keeps the hand and shows what's settled
            files = ctx.files()
            saved["hands"][slot] = deal(ctx, files, all_jars(ctx, files), size, deal_n)
            _save(ctx, "dig.json", saved)
        return {"date": today, "size": size, "deal": deal_n, "hand": saved["hands"][slot]}

    if method == "GET" and path == "sweep":
        return {"hand": [{"key": c["key"], "ids": c["ids"], "why": "sweep · " + (c["first"] or "undated")}
                         for c in cards_of(ctx.files())]}

    if method == "POST" and path == "sweep-at":
        _save(ctx, "sweep.json", {"at": body.get("key")})
        return {"ok": True}

    if method == "POST" and path == "jar":
        name = (body.get("name") or "").strip()
        if not name or BAD_JAR.search(name):
            return 400, {"error": "a jar name can't contain / or : or start with ."}
        pending = _load(ctx, "pending.json", [])
        if not (ROOT / name).is_dir() and all(p["name"] != name for p in pending):
            pending.append({"name": name, "at": time.time()})
            _save(ctx, "pending.json", pending)
        return {"ok": True}

    if method == "POST" and path == "file":
        return file_into(ctx, body["file_id"], (body.get("jar") or "").strip())

    if method == "POST" and path == "unfile":
        return unfile(ctx, body["file_id"])

    if method == "POST" and path in ("lie", "unlie"):
        lying = _load(ctx, "lying.json", {})
        if path == "lie":
            lying[body["key"]] = {"date": dt.date.today().isoformat(), "ids": body.get("ids", [])}
        else:
            lying.pop(body["key"], None)
        _save(ctx, "lying.json", lying)
        return {"ok": True}

    if method == "POST" and path == "heard":
        h = _load(ctx, "history.json", {})
        e = h.get(body["id"], {"n": 0})
        h[body["id"]] = {"n": e["n"] + 1, "last": dt.datetime.now().isoformat(timespec="seconds")}
        _save(ctx, "history.json", h)
        return {"ok": True}

    if method == "POST" and path == "dismiss":
        d = _load(ctx, "dismissed.json", {})
        d[body["jar"]] = body.get("count", 0)
        _save(ctx, "dismissed.json", d)
        return {"ok": True}

    if method == "POST" and path == "concept":
        cs = _load(ctx, "concepts.json", [])
        c = {"id": f"c{int(time.time())}", "jar": body["jar"], "title": body["title"].strip(),
             "feeling": body.get("feeling", "").strip(), "ids": body.get("ids", []),
             "created": dt.datetime.now().isoformat(timespec="seconds"), "box": None}
        cs.append(c)
        _save(ctx, "concepts.json", cs)
        return c

    if method == "POST" and path == "concept-box":
        cs = _load(ctx, "concepts.json", [])
        for c in cs:
            if c["id"] == body["concept"]:
                c["box"] = body["box"]
        _save(ctx, "concepts.json", cs)
        return {"ok": True}

    if method == "POST" and path == "box-preview":
        title = (body.get("title") or "").strip()
        fs = [ctx.file(i) for i in body.get("ids", [])]
        fs = [f for f in fs if f]
        if not title or not fs:
            return 400, {"error": "need a title and members"}
        fs.sort(key=lambda f: f["date"] or "9999")
        oldest = fs[0]["date"] or dt.date.today().isoformat()
        name = f"{oldest.replace('-', '')} {BAD_BOX.sub('-', title).strip()}"
        exists = (ctx.config.BOXES / name).exists()
        today = dt.date.today().isoformat()
        jar = body.get("jar", "")
        lines = []
        for f in fs:
            why = f"from the {jar} jar, bounced {f['date']}"
            lines.append({"id": f["id"], "why": why,
                          "line": f"- {today} · [{f['name']}]({ctx.vault.file_url(f['path'])}) · {why}"})
        return {"box": name, "exists": exists, "date": oldest, "lines": lines,
                "cli": f'shoebox new "{title}" --date {oldest.replace("-", "")}',
                "lid": str(ctx.config.BOXES / name / f"{name}.md")}

    return 404, {"error": f"unknown: {method} {path}"}
