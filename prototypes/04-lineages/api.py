"""Lineages backend: links between bounces → families (one piece each) → ladders of versions.

Links come from four kinds of evidence, each with a confidence 0–1, combined per pair (noisy-or):
  twin            same audio, different file (mp3/wav, re-export)        index twin_of, or fingerprint ≥60% at offset 0
  version         same idea name (idea_key), boosted by version marks, same day, same project, same bpm
  stem-of         a stem → the mix it belongs to (fingerprint, same project, or same idea)
  shared-section  fingerprint: the same audio at some time offset (a section reused, a theme, a sample)
  same-project    matched to the same Ableton project
Links ≥ 0.5 (or confirmed by her) join files into one family; rejected links never do.
Her decisions live in data/04-lineages/decisions.json. Fingerprints: fingerprint.py → matches.json.
"""
import datetime as dt
import json
import math
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

from bounce import names, vault

JOIN = 0.5
TYPE_RANK = {"twin": 0, "stem-of": 1, "version": 2, "shared-section": 3, "same-project": 4}
MOVES = ["rework", "re-amp", "play live", "send to Simen", "freeze"]


def _load(ctx, name, default):
    p = ctx.data_dir / name
    return json.loads(p.read_text()) if p.exists() else default


def _save(ctx, name, obj):
    p = ctx.data_dir / name
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1))
    tmp.replace(p)


def decisions(ctx):
    d = _load(ctx, "decisions.json", {})
    for k in ("links", "stars", "marks", "adopted", "titles"):
        d.setdefault(k, {})
    return d


def pair(a, b):
    return (a, b) if a < b else (b, a)


def digits(f):
    """The numbers in a name, minus its date: v4 vs v5, newdrums2 vs newdrums2_2."""
    return re.findall(r"\d+", re.sub(r"(?<!\d)20\d{6}(?!\d)", "", f["stem"]))


def fp_conf(m):
    clarity = min(1.0, (m["hits"] / (m["second"] + 1)) / 5)
    return round(min(0.97, (1 - math.exp(-m["seconds"] / 18)) * clarity), 3)


def stem_prefix(f):
    s = re.sub(r"^\d{8}[ _]?", "", f["stem"].lower())
    return s


def build_links(ctx, files):
    by_id = {f["id"]: f for f in files}
    links = {}

    def add(a, b, typ, conf, why, **extra):
        if a == b or a not in by_id or b not in by_id:
            return
        k = pair(a, b)
        L = links.setdefault(k, {"a": k[0], "b": k[1], "evidence": [], "conf": 0.0})
        L["evidence"].append({"type": typ, "conf": round(conf, 3), "why": why, **extra})

    # fingerprints
    fp = _load(ctx, "matches.json", {"pairs": []})["pairs"]
    fp_by = {}
    for m in fp:
        a, b = by_id.get(m["a"]), by_id.get(m["b"])
        if not a or not b:
            continue
        fp_by[pair(m["a"], m["b"])] = m
        c = fp_conf(m)
        da, db = min(a["duration"] or 0, 1800), min(b["duration"] or 0, 1800)
        short = max(1.0, min(da, db))
        ratio = min(da, db) / max(da, db, 1)
        span = f"{m['seconds']} s of shared audio"
        same_name = a["date"] == b["date"] and digits(a) == digits(b)
        if m["seconds"] >= 0.6 * short and abs(m["offset"]) <= 1 and ratio >= 0.85 and same_name:
            add(a["id"], b["id"], "twin", max(c, 0.9), f"same audio ({span})", offset=m["offset"])
        elif a["is_stem"] != b["is_stem"]:
            stem, mix = (a, b) if a["is_stem"] else (b, a)
            off = m["offset"] if stem is a else -m["offset"]
            add(stem["id"], mix["id"], "stem-of", c, f"stem heard inside the mix ({span})", offset=off)
        elif m["seconds"] >= 0.6 * short:
            add(a["id"], b["id"], "version", max(c, 0.8), f"mostly the same audio ({span}, offset {m['offset']:+.1f} s)",
                offset=m["offset"], a_start=m["a_start"], a_end=m["a_end"])
        else:
            add(a["id"], b["id"], "shared-section", c,
                f"shares {span}, from {fmt_t(m['a_start'])} in one, offset {m['offset']:+.1f} s in the other",
                offset=m["offset"], a_start=m["a_start"], a_end=m["a_end"])

    # index twins
    for f in files:
        if f["twin_of"] and f["twin_of"] in by_id:
            add(f["id"], f["twin_of"], "twin", 0.98, f"{f['ext']} twin of the {by_id[f['twin_of']]['ext']} (same name)")

    mixes = [f for f in files if not f["is_stem"]]
    # versions: same idea name
    groups = defaultdict(list)
    for f in mixes:
        if f["idea_key"] and len(f["idea_key"]) >= 3:
            groups[f["idea_key"]].append(f)
    for key, fs in groups.items():
        if len(fs) < 2 or len(fs) > 12:
            continue
        for i, a in enumerate(fs):
            for b in fs[i + 1:]:
                c, why = 0.4, [f"same idea name “{key}”"]
                pa, pb = stem_prefix(a), stem_prefix(b)
                if (a["version"] and b["version"]) or pa.startswith(pb) or pb.startswith(pa):
                    c += 0.15; why.append("marked as versions")
                if a["date"] and a["date"] == b["date"]:
                    c += 0.15; why.append("same day")
                if a["ableton_project"] and a["ableton_project"] == b["ableton_project"]:
                    c += 0.2; why.append("same Ableton project")
                if a["bpm"] and a["bpm"] == b["bpm"]:
                    c += 0.1; why.append("same bpm")
                add(a["id"], b["id"], "version", min(c, 0.95), ", ".join(why))

    # stems: siblings in one bounce folder, and the set → its mix
    sets = defaultdict(list)
    for f in files:
        if f["is_stem"]:
            sets[f["stem_group"] or f["folder"]].append(f)
    for g, stems in sets.items():
        stems.sort(key=lambda f: f["name"])
        for s in stems[1:]:
            add(stems[0]["id"], s["id"], "same-project", 0.9, f"stems bounced together into “{g}”")
        # pick the mix: fingerprint first, else same project/idea, nearest date
        cand = Counter()
        for s in stems:
            for m in mixes:
                k = pair(s["id"], m["id"])
                if k in fp_by and fp_conf(fp_by[k]) >= JOIN:
                    cand[m["id"]] += fp_by[k]["hits"] * 10
        if not cand:
            proj = {s["ableton_project"] for s in stems if s["ableton_project"]}
            ideas = {s["idea_key"] for s in stems if s["idea_key"]}
            sdate = min((s["date"] for s in stems if s["date"]), default=None)
            for m in mixes:
                score = 0
                if m["ableton_project"] and m["ableton_project"] in proj:
                    score += 50
                if m["idea_key"] and m["idea_key"] in ideas:
                    score += 30
                if score and sdate and m["date"]:
                    gap = abs((dt.date.fromisoformat(m["date"]) - dt.date.fromisoformat(sdate)).days)
                    score += max(0, 20 - gap)
                if score:
                    cand[m["id"]] = score
        if cand:
            mix_id, score = cand.most_common(1)[0]
            how = "heard in the mix" if score >= 100 else "same project/idea, nearest date"
            for s in stems:
                add(s["id"], mix_id, "stem-of", 0.9 if score >= 100 else 0.75, f"stem of {by_id[mix_id]['name']} ({how})")

    # same Ableton project (mixes): chain by date
    proj = defaultdict(list)
    for f in mixes:
        if f["ableton_project"]:
            proj[f["ableton_project"]].append(f)
    for p, fs in proj.items():
        fs.sort(key=lambda f: (f["date"] or "", f["name"]))
        name = p.rsplit("/", 1)[-1]
        for a, b in zip(fs, fs[1:]):
            add(a["id"], b["id"], "same-project", 0.6, f"both matched to “{name}”")

    for L in links.values():
        p_not = 1.0
        for e in L["evidence"]:
            p_not *= 1 - e["conf"]
        L["conf"] = round(1 - p_not, 3)
        best = min(L["evidence"], key=lambda e: (TYPE_RANK[e["type"]], -e["conf"]))
        L["type"] = best["type"]
    return links


def fmt_t(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def fix_offsets(links, fp_pairs):
    """Make every link's offset mean: time in link.b = time in link.a + offset."""
    for k, L in links.items():
        m = fp_pairs.get(k)
        if m:
            L["offset"] = m["offset"] if m["a"] == L["a"] else -m["offset"]
        else:
            L.pop("offset", None)


def families(ctx):
    files = ctx.files()
    by_id = {f["id"]: f for f in files}
    d = decisions(ctx)
    links = build_links(ctx, files)
    fp_pairs = {pair(m["a"], m["b"]): m for m in _load(ctx, "matches.json", {"pairs": []})["pairs"]}
    fix_offsets(links, fp_pairs)
    for key, verdict in d["links"].items():
        a, b = key.split("|")
        k = pair(a, b)
        if verdict == "confirm":
            L = links.setdefault(k, {"a": k[0], "b": k[1], "evidence": [], "type": "version", "conf": 0})
            L["conf"], L["verdict"] = 1.0, "confirm"
            if not L["evidence"]:
                L["evidence"].append({"type": "version", "conf": 1.0, "why": "you joined these"})
        elif verdict == "reject" and k in links:
            links[k]["verdict"] = "reject"

    parent = {f["id"]: f["id"] for f in files}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for L in links.values():
        if L.get("verdict") != "reject" and L["conf"] >= JOIN:
            ra, rb = find(L["a"]), find(L["b"])
            if ra != rb:
                parent[ra] = rb
    members = defaultdict(list)
    for f in files:
        members[find(f["id"])].append(f)

    # twins collapse into one rung
    tparent = {f["id"]: f["id"] for f in files}

    def tfind(x):
        while tparent[x] != x:
            tparent[x] = tparent[tparent[x]]
            x = tparent[x]
        return x

    for L in links.values():
        if L["type"] == "twin" and L.get("verdict") != "reject" and L["conf"] >= JOIN:
            tparent[tfind(L["a"])] = tfind(L["b"])

    stem_mix = {}
    for L in links.values():
        if L.get("verdict") == "reject" or L["conf"] < JOIN:
            continue
        for e in L["evidence"]:
            if e["type"] == "stem-of":
                s, m = (L["a"], L["b"]) if by_id[L["a"]]["is_stem"] else (L["b"], L["a"])
                if not by_id[m]["is_stem"] and (s not in stem_mix or e["conf"] > stem_mix[s][1]):
                    stem_mix[s] = (m, e["conf"])

    today = dt.date.today()
    out = []
    member_links = defaultdict(list)
    for k, L in links.items():
        member_links[L["a"]].append(L)
        member_links[L["b"]].append(L)
    for root, fs in members.items():
        ids = {f["id"] for f in fs}
        mixes = [f for f in fs if not f["is_stem"]]
        stems = [f for f in fs if f["is_stem"]]
        # rungs
        rung_of = defaultdict(list)
        for f in mixes:
            rung_of[tfind(f["id"])].append(f)
        rungs = []
        for tid, group in rung_of.items():
            group.sort(key=lambda f: (f["ext"] != "wav", f["name"]))
            main = group[0]
            rungs.append({"ids": [g["id"] for g in group], "main": main["id"], "date": main["date"],
                          "stems": []})
        rungs.sort(key=lambda r: (by_id[r["main"]]["date"] or "9999", by_id[r["main"]]["version_n"] or 0,
                                  by_id[r["main"]]["name"]))
        rung_idx = {i: n for n, r in enumerate(rungs) for i in r["ids"]}
        loose = []
        for s in sorted(stems, key=lambda f: f["name"]):
            m = stem_mix.get(s["id"])
            if m and m[0] in rung_idx:
                rungs[rung_idx[m[0]]]["stems"].append(s["id"])
            else:
                loose.append(s["id"])
        # the link between neighbouring rungs (best direct one)
        for n in range(len(rungs) - 1):
            A, B = set(rungs[n]["ids"]), set(rungs[n + 1]["ids"])
            best = None
            for i in A:
                for L in member_links[i]:
                    other = L["b"] if L["a"] == i else L["a"]
                    if other in B and (best is None or L["conf"] > best["conf"]):
                        best = L
            rungs[n]["next_link"] = best
        dates = sorted(f["date"] for f in fs if f["date"])
        first, last = (dates[0], dates[-1]) if dates else (None, None)
        main_titles = Counter(f["idea_key"] for f in mixes if f["idea_key"])
        oldest = sorted(mixes or fs, key=lambda f: (f["date"] or "9999", f["name"]))[0]
        fam_id = oldest["id"]
        auto = oldest["title"] or oldest["stem"]
        if not mixes:   # a stem set with no mix: name it after its folder
            g = oldest["stem_group"] or oldest["folder"] or ""
            auto = names.parse(g)["title"] if g else auto
        title = d["titles"].get(fam_id) or auto
        star = None
        for i in ids:
            if i in d["stars"] and (star is None or d["stars"][i] > d["stars"][star]):
                star = i
        marks = {}
        for i in ids:
            for mv, when in d["marks"].get(i, {}).items():
                marks[mv] = max(marks.get(mv, ""), when)
        visited = max([d["stars"].get(i, "")[:10] for i in ids] + [v[:10] for v in marks.values()] + [""]) or None
        untouched_days = (today - dt.date.fromisoformat(last)).days if last else None
        # weak links leaving the family: "maybe related"
        maybe = []
        for i in ids:
            for L in member_links[i]:
                other = L["b"] if L["a"] == i else L["a"]
                if other not in ids and L.get("verdict") != "reject" and 0.15 <= L["conf"] < JOIN:
                    maybe.append({**L, "from": i, "to": other})
        maybe.sort(key=lambda L: -L["conf"])
        inner = [L for k, L in links.items() if L["a"] in ids and L["b"] in ids]
        boxes = sorted({b for f in fs for b in f["boxes"]})
        bpms = Counter(f["bpm"] for f in mixes if f["bpm"])
        keys = Counter(f["key"] for f in mixes if f["key"])
        out.append({
            "id": fam_id, "title": title, "auto_title": auto, "first": first, "last": last,
            "visited": visited, "untouched_days": untouched_days,
            "n_files": len(fs), "n_rungs": len(rungs), "n_stems": len(stems),
            "rungs": rungs, "loose_stems": loose, "links": inner, "maybe": maybe[:6],
            "star": star, "marks": marks, "boxes": boxes,
            "adopted": d["adopted"].get(fam_id),
            "projects": sorted({f["ableton_project"] for f in fs if f["ableton_project"]}),
            "bpm": bpms.most_common(1)[0][0] if bpms else None,
            "key": keys.most_common(1)[0][0] if keys else None,
            "types": sorted({w for f in fs for w in (f["type_words"] or []) if w not in ("stems",)}),
            "idea_keys": list(main_titles),
        })
    out.sort(key=lambda F: (F["first"] or "9999", F["title"]))
    multi = [F for F in out if F["n_files"] > 1]
    stats = {
        "files": len(files), "pieces": len(out), "families": len(multi),
        "singles": len(out) - len(multi),
        "links": sum(1 for L in links.values() if L["conf"] >= JOIN and L.get("verdict") != "reject"),
        "confirmed": sum(1 for v in d["links"].values() if v == "confirm"),
        "rejected": sum(1 for v in d["links"].values() if v == "reject"),
        "fingerprinted": len(fp_pairs),
        "by_type": dict(Counter(L["type"] for L in links.values() if L["conf"] >= JOIN)),
    }
    return {"stats": stats, "families": out, "moves": MOVES}


def adopt_preview(ctx, body):
    """The exact lines Adopt would write: shoebox new (lid + Production + LOG.md), then appended lines."""
    by_id = {f["id"]: f for f in ctx.files()}
    title = (body.get("title") or "").strip() or "untitled"
    date = body["date"]
    projects = [p for p in body.get("projects", []) if p]
    safe = re.sub(r'[\\/:#^\[\]|*"<>?]', "-", title).strip()
    box = f"{date.replace('-', '')} {safe}"
    exists = (ctx.config.BOXES / box).exists()
    cli = [f"Shoeboxes/{box}/{box}.md  (new lid, stage: seed)"]
    for p in projects:
        pp = Path(p)
        sets = sorted(pp.glob("*.als"))
        main = next((x for x in sets if x.stem == pp.name.rsplit(" Project", 1)[0]), sets[0] if sets else None)
        links = ([f"[open in Live]({vault.file_url(main)})"] if main else []) + [f"[folder]({vault.file_url(pp)}/)"]
        cli.append(f"frontmatter  ableton: \"{p}\"")
        cli.append(f"## Production  ←  - {pp.name} · " + " · ".join(links))
    how = (f"Made automatically for the new Ableton project `{Path(projects[0]).name}`." if projects
           else "Made by hand with `shoebox new`.")
    cli.append(f"LOG.md  ←  ## [{dt.date.today():%Y-%m-%d}] shoebox | {box}")
    cli.append(f"LOG.md  ←  - Created [[{box}]] in `Shoeboxes/`. {how}")
    lines = []
    for fid in body.get("versions", []):
        f = by_id[fid]
        lines.append({"section": "Production", "line": f"- {f['name']} · [bounce]({vault.file_url(f['path'])})"})
    for fid in body.get("stems", []):
        f = by_id[fid]
        lines.append({"section": "Production", "line": f"- {f['name']} · [stem]({vault.file_url(f['path'])})"})
    if body.get("star") in by_id:
        f = by_id[body["star"]]
        lines.append({"section": "Production",
                      "line": f"- ★ best version: {f['name']} (starred in Lineages, {dt.date.today():%Y-%m-%d})"})
    return {"box": box, "exists": exists, "title": title, "date": date, "projects": projects,
            "cli": cli, "lines": lines}


def handle(method, path, query, body, ctx):
    if path == "families" and method == "GET":
        t = time.time()
        res = families(ctx)
        res["ms"] = int((time.time() - t) * 1000)
        return res
    d = decisions(ctx)
    now = dt.datetime.now().isoformat(timespec="seconds")
    if path == "decide" and method == "POST":
        for a, b in body["pairs"]:
            k = "|".join(pair(a, b))
            if body["verdict"] == "clear":
                d["links"].pop(k, None)
            else:
                d["links"][k] = body["verdict"]
        _save(ctx, "decisions.json", d)
        return {"ok": True}
    if path == "star" and method == "POST":
        for i in body.get("family", []):
            d["stars"].pop(i, None)
        if body.get("file"):
            d["stars"][body["file"]] = now
        _save(ctx, "decisions.json", d)
        return {"ok": True}
    if path == "mark" and method == "POST":
        m = d["marks"].setdefault(body["file"], {})
        if body.get("on"):
            m[body["move"]] = now
        else:
            m.pop(body["move"], None)
        _save(ctx, "decisions.json", d)
        return {"ok": True}
    if path == "title" and method == "POST":
        d["titles"][body["family"]] = body["title"]
        _save(ctx, "decisions.json", d)
        return {"ok": True}
    if path == "adopt-preview" and method == "POST":
        return adopt_preview(ctx, body)
    if path == "adopted" and method == "POST":
        d["adopted"][body["family"]] = {"box": body["box"], "at": now}
        _save(ctx, "decisions.json", d)
        return {"ok": True}
    return 404, {"error": "unknown"}
