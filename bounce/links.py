"""Links between bounces, from evidence. families.py turns them into families.

Each kind of evidence has a confidence 0–1; a pair's confidence combines them (noisy-or):
  twin            same audio, different file (mp3/wav, re-export)        index twin_of, or fingerprint ≥60% at offset 0
  version         same idea name (idea_key), boosted by version marks, same day, same project, same bpm
  stem-of         a stem → the mix it belongs to (fingerprint, same project, or same idea)
  shared-section  fingerprint: the same audio at some time offset (a section reused, a theme, a sample)
  same-project    matched to the same Ableton project
Fingerprint matches come from fingerprint.py (data/fingerprints/matches.json).
"""
import datetime as dt
import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path

from . import config, vault

JOIN = 0.5
TYPE_RANK = {"twin": 0, "stem-of": 1, "version": 2, "shared-section": 3, "same-project": 4}


def pair(a, b):
    return (a, b) if a < b else (b, a)


def fingerprint_matches():
    """The fingerprint pairs: [{a, b, hits, second, offset, a_start, a_end, seconds}, ...]."""
    p = config.FP_DIR / "matches.json"
    return json.loads(p.read_text())["pairs"] if p.exists() else []


def digits(f):
    """The numbers in a name, minus its date: v4 vs v5, newdrums2 vs newdrums2_2."""
    return re.findall(r"\d+", re.sub(r"(?<!\d)20\d{6}(?!\d)", "", f["stem"]))


def fp_conf(m):
    clarity = min(1.0, (m["hits"] / (m["second"] + 1)) / 5)
    return round(min(0.97, (1 - math.exp(-m["seconds"] / 18)) * clarity), 3)


def stem_prefix(f):
    return re.sub(r"^\d{8}[ _]?", "", f["stem"].lower())


def fmt_t(s):
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


def build_links(files, fp):
    """files: the index rows; fp: fingerprint_matches(). Returns {(a, b): link}."""
    by_id = {f["id"]: f for f in files}
    links = {}

    def add(a, b, typ, conf, why, **extra):
        if a == b or a not in by_id or b not in by_id:
            return
        k = pair(a, b)
        L = links.setdefault(k, {"a": k[0], "b": k[1], "evidence": [], "conf": 0.0})
        L["evidence"].append({"type": typ, "conf": round(conf, 3), "why": why, **extra})

    # fingerprints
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


def fix_offsets(links, fp_pairs):
    """Make every link's offset mean: time in link.b = time in link.a + offset."""
    for k, L in links.items():
        m = fp_pairs.get(k)
        if m:
            L["offset"] = m["offset"] if m["a"] == L["a"] else -m["offset"]
        else:
            L.pop("offset", None)


def adopt_preview(files, body):
    """The exact lines Adopt would write: shoebox new (lid + Production + LOG.md), then appended lines."""
    by_id = {f["id"]: f for f in files}
    title = (body.get("title") or "").strip() or "untitled"
    date = body["date"]
    projects = [p for p in body.get("projects", []) if p]
    safe = re.sub(r'[\\/:#^\[\]|*"<>?]', "-", title).strip()
    box = f"{date.replace('-', '')} {safe}"
    exists = (config.BOXES / box).exists()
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
                      "line": f"- ★ best version: {f['name']} (starred, {dt.date.today():%Y-%m-%d})"})
    return {"box": box, "exists": exists, "title": title, "date": date, "projects": projects,
            "cli": cli, "lines": lines}
