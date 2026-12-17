"""Station backend: listening history, reactions, staged boxes and shows (running orders), all in one
JSON file in data/03-station/. Shows export as .m3u with absolute paths. Nothing here writes to the vault;
the page does that through the shared shoebox API, after a confirm sheet."""
import datetime as dt
import json
import re
import uuid

EMPTY = {"history": {}, "buried": [], "kept": [], "pairs": [], "staged": [], "shows": []}


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def _load(ctx):
    p = ctx.data_dir / "station.json"
    s = json.loads(p.read_text()) if p.exists() else {}
    return {**json.loads(json.dumps(EMPTY)), **s}


def _save(ctx, s):
    p = ctx.data_dir / "station.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1))
    tmp.replace(p)


def _m3u(ctx, show):
    lines = ["#EXTM3U", f"#PLAYLIST:{show.get('name') or 'untitled show'}"]
    for t in show.get("tracks", []):
        f = ctx.file(t["id"])
        if not f:
            continue
        if t.get("note"):
            lines.append(f"# → {t['note']}")
        lines.append(f"#EXTINF:{int(f.get('duration') or -1)},{f['name']}")
        lines.append(f["path"])
    text = "\n".join(lines) + "\n"
    slug = re.sub(r"[^\w-]+", "_", show.get("name") or show["id"]).strip("_") or show["id"]
    (ctx.data_dir / f"{slug}.m3u").write_text(text)
    return text


def handle(method, path, query, body, ctx):
    s = _load(ctx)
    body = body or {}
    if path == "state" and method == "GET":
        return s
    if path == "react" and method == "POST":
        kind, fid = body.get("kind"), body.get("id")
        if kind == "listen":
            h = s["history"].setdefault(fid, {"n": 0})
            h["n"] += 1
            h["last"] = _now()
        elif kind in ("keep", "bury"):
            key = "kept" if kind == "keep" else "buried"
            if fid not in s[key]:
                s[key].append(fid)
        elif kind == "unbury":
            s["buried"] = [x for x in s["buried"] if x != fid]
        elif kind == "pair":
            s["pairs"].append({"a": body.get("other"), "b": fid, "at": _now()})
        elif kind == "stage":
            if not any(x["id"] == fid for x in s["staged"]):
                s["staged"].append({"id": fid, "at": _now(), "from": body.get("from", "radio")})
        elif kind == "unstage":
            s["staged"] = [x for x in s["staged"] if x["id"] != fid]
        else:
            return 400, {"error": f"unknown reaction {kind}"}
        _save(ctx, s)
        return {"ok": True}
    if path == "shows" and method == "PUT":
        show = body
        if not show.get("id"):
            show["id"] = uuid.uuid4().hex[:8]
            show["created"] = _now()
            show.setdefault("airings", 0)
        show["updated"] = _now()
        s["shows"] = [x for x in s["shows"] if x["id"] != show["id"]] + [show]
        _save(ctx, s)
        return show
    m = re.fullmatch(r"shows/(\w+)/aired", path)
    if m and method == "POST":
        for x in s["shows"]:
            if x["id"] == m[1]:
                x["airings"] = x.get("airings", 0) + 1
                x["last_aired"] = _now()
        _save(ctx, s)
        return {"ok": True}
    m = re.fullmatch(r"m3u/(\w+)", path)
    if m:
        show = next((x for x in s["shows"] if x["id"] == m[1]), None)
        if not show:
            return 404, {"error": "no such show"}
        return 200, _m3u(ctx, show).encode(), "audio/x-mpegurl"
    return 404, {"error": "unknown station call"}
