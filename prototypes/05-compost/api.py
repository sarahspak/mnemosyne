"""Compost backend: the freshness clock, harvesting a sketch into loops and hits, the pantry, the soil.

  GET  heap                   every file with its last-touched date and age (the clock)
  POST touch {id}             she listened to it here: resets its clock
  POST harvest {id}           slice it: ~8 bar-aligned loops + ~8 one-shot hits (cached per file)
  GET  slices/<id>             the cached slices, if it was harvested before (doesn't touch the clock)
  GET  slice/<id>/<name>.wav  a rendered slice (24-bit, original sample rate) to audition
  POST export {id, keep[]}    copy the kept slices into the pantry with full names + a sidecar json
  GET  soil                   what has been harvested, by parent
  GET  pantry?path=           a pantry file, to play it back
  POST piece-preview {title, parents[]}   the exact lines "new piece from compost" would write

The originals are only read (ffmpeg / librosa). The pantry is BOUNCE_COMPOST_ROOT
(default /Volumes/T7/12_compost), made on the first real export only.
"""
import datetime as dt
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np

from bounce import vault

HEAP_DAYS = 183
PANTRY = Path(os.environ.get("BOUNCE_COMPOST_ROOT", "/Volumes/T7/12_compost"))
LOOP_BARS = [4, 4, 4, 2, 2, 2, 1, 1]
N_HITS = 8
ANALYSE_SECONDS = 600


def _state(ctx):
    p = ctx.data_dir / "state.json"
    s = json.loads(p.read_text()) if p.exists() else {}
    s.setdefault("touched", {})
    s.setdefault("harvests", {})
    return s


def _save(ctx, s):
    p = ctx.data_dir / "state.json"
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s, indent=1))
    tmp.replace(p)


def short_key(k):
    if not k:
        return ""
    m = re.match(r"([A-G][#b]?) (major|minor|harmonic minor)", k)
    if not m:
        return ""
    return m[1] + {"major": "maj", "minor": "min", "harmonic minor": "hmin"}[m[2]]


def fmt_bpm(b):
    return f"{b:g}bpm" if b == round(b, 2) else f"{round(b, 2)}bpm"


def heap(ctx):
    s = _state(ctx)
    today = dt.date.today()
    out = []
    for f in ctx.files():
        touched = max(filter(None, [f["date"], s["touched"].get(f["id"], "")[:10]]), default=None)
        age = (today - dt.date.fromisoformat(touched)).days if touched else None
        h = s["harvests"].get(f["id"])
        out.append({"id": f["id"], "touched": touched, "age": age, "in_heap": age is None or age > HEAP_DAYS,
                    "harvested": bool(h and h.get("exported")), "sliced": bool(h)})
    return {"files": out, "heap_days": HEAP_DAYS, "pantry": str(PANTRY), "pantry_exists": PANTRY.exists()}


def render(src, start, dur, out, sr, fade_ms=0):
    af = []
    if fade_ms:
        af.append(f"afade=t=out:st={max(0.0, dur - fade_ms / 1000):.4f}:d={fade_ms / 1000:.4f}")
        af.append("afade=t=in:st=0:d=0.002")
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.4f}", "-i", str(src), "-t", f"{dur:.4f}",
           "-ar", str(sr), "-c:a", "pcm_s24le"] + (["-af", ",".join(af)] if af else []) + [str(out)]
    subprocess.run(cmd, check=True, capture_output=True)


def harvest(ctx, fid, force=False):
    import librosa
    f = ctx.file(fid)
    cache = ctx.data_dir / "cache" / fid
    meta_p = cache / "slices.json"
    if meta_p.exists() and not force:
        return json.loads(meta_p.read_text())
    cache.mkdir(parents=True, exist_ok=True)
    y, sr = librosa.load(f["path"], sr=22050, mono=True, duration=ANALYSE_SECONDS)
    total = len(y) / sr
    hop = 512
    oenv = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
    name_bpm = f["bpm"] if f["bpm"] and 50 <= f["bpm"] <= 200 else None
    _, beats = librosa.beat.beat_track(onset_envelope=oenv, sr=sr, hop_length=hop, units="time",
                                       start_bpm=name_bpm or (f.get("tempo") or 120), tightness=400 if name_bpm else 100)
    if name_bpm:
        bpm, bpm_source = float(name_bpm), "name"
    else:
        ibi = np.median(np.diff(beats)) if len(beats) > 2 else 0.5
        bpm, bpm_source = round(60.0 / ibi, 2), "beat tracking"
    beat = 60.0 / bpm
    if len(beats) < 8:   # no clear pulse: a grid from the first onset
        first = float(librosa.onset.onset_detect(onset_envelope=oenv, sr=sr, hop_length=hop, units="time")[:1].sum())
        beats = np.arange(first, total, beat)
    # the downbeat: the beat phase (of 4) with the strongest onsets
    frames = librosa.time_to_frames(beats, sr=sr, hop_length=hop).clip(0, len(oenv) - 1)
    phase = int(np.argmax([oenv[frames[p::4]].mean() if len(frames[p::4]) else 0 for p in range(4)]))
    bars = beats[phase::4]
    rms = librosa.feature.rms(y=y, hop_length=hop)[0]
    rms_db = 20 * np.log10(rms + 1e-9)
    loud_floor = rms_db.max() - 24

    def window_db(a, b):
        fa, fb = librosa.time_to_frames([a, b], sr=sr, hop_length=hop)
        seg = rms_db[fa:max(fa + 1, fb)]
        return float(np.mean(seg)) if len(seg) else -120.0

    loops, used = [], []
    n = len(LOOP_BARS)
    for i, nb in enumerate(LOOP_BARS):
        length = nb * 4 * beat
        lo, hi = total * i / n, total * (i + 1) / n
        cands = [b for b in bars if lo <= b < hi and b + length <= total]
        if not cands:
            cands = [b for b in bars if b + length <= total]
        cands = [b for b in cands if all(abs(b - u) > 1.5 * beat for u in used)]
        if not cands:
            continue
        scored = [(window_db(b, b + length), b) for b in cands]
        db, start = max(scored)
        if db < loud_floor:
            continue
        used.append(start)
        loops.append({"kind": "loop", "bars": nb, "start": round(float(start), 4), "dur": round(length, 4), "db": round(db, 1)})
    loops.sort(key=lambda s: s["start"])
    # hits: strong onsets, spread from low thumps to high clicks
    on = librosa.onset.onset_detect(onset_envelope=oenv, sr=sr, hop_length=hop, backtrack=True, units="time")
    on_frames = librosa.onset.onset_detect(onset_envelope=oenv, sr=sr, hop_length=hop, units="frames")
    strength = oenv[on_frames[:len(on)]] if len(on_frames) >= len(on) else np.ones(len(on))
    cent = librosa.feature.spectral_centroid(y=y, sr=sr, hop_length=hop)[0]
    hits = []
    if len(on):
        top = np.argsort(-strength)[:60]
        cand = []
        for k in top:
            t = float(on[k])
            nxt = float(on[k + 1]) if k + 1 < len(on) else total
            dur = float(np.clip(nxt - t, 0.12, 0.8))
            fa, fb = librosa.time_to_frames([t, t + min(dur, 0.1)], sr=sr, hop_length=hop)
            c = float(np.mean(cent[fa:max(fa + 1, fb)]))
            cand.append((c, t, dur, float(strength[k])))
        cand.sort()
        picks = np.linspace(0, len(cand) - 1, min(N_HITS * 2, len(cand))).astype(int)
        for j in picks:
            c, t, dur, st = cand[j]
            if all(abs(t - h["start"]) > 0.25 for h in hits):
                hits.append({"kind": "hit", "start": round(t, 4), "dur": round(dur, 4), "centroid": round(c), "strength": round(st, 2)})
            if len(hits) >= N_HITS:
                break
    # render each slice from the original at its own sample rate, 24-bit
    osr = f["sample_rate"] or 44100
    slices = []
    for i, s in enumerate(loops):
        s["name"] = f"loop{i + 1:02d}"
        s["label"] = f"{s['bars']} bar{'s' if s['bars'] > 1 else ''}"
        slices.append(s)
    for i, s in enumerate(sorted(hits, key=lambda h: h["centroid"])):
        s["name"] = f"hit{i + 1:02d}"
        s["label"] = f"{s['dur']:.2f} s"
        slices.append(s)
    for s in slices:
        render(f["path"], s["start"], s["dur"], cache / f"{s['name']}.wav", osr, fade_ms=8 if s["kind"] == "hit" else 0)
    meta = {"id": fid, "bpm": bpm, "bpm_source": bpm_source, "key": f["key"], "key_source": "name" if f["key"] else None,
            "sample_rate": osr, "analysed_seconds": round(total, 1), "downbeat_phase": phase, "slices": slices,
            "made": dt.datetime.now().isoformat(timespec="seconds")}
    meta_p.write_text(json.dumps(meta, indent=1))
    return meta


def export_name(f, meta, s):
    parent = f["stem"].replace("/", "-")
    if s["kind"] == "loop":
        k = short_key(meta.get("key"))
        return f"{parent}__{s['name']}_{s['bars']}bar_{fmt_bpm(meta['bpm'])}{'_' + k if k else ''}.wav"
    return f"{parent}__{s['name']}_{s['dur']:.2f}s.wav"


def export(ctx, fid, keep, dry=False):
    f = ctx.file(fid)
    meta = harvest(ctx, fid)
    by = {s["name"]: s for s in meta["slices"]}
    folder = PANTRY / f["stem"].replace("/", "-")
    plan = [{"slice": n, "file": str(folder / export_name(f, meta, by[n]))} for n in keep if n in by]
    if dry:
        return {"folder": str(folder), "files": plan, "sidecar": str(folder / "_compost.json"), "pantry_exists": PANTRY.exists()}
    folder.mkdir(parents=True, exist_ok=True)
    side_p = folder / "_compost.json"
    side = json.loads(side_p.read_text()) if side_p.exists() else {
        "parent": f["path"], "parent_id": fid, "bpm": meta["bpm"], "bpm_source": meta["bpm_source"],
        "key": meta["key"], "sample_rate": meta["sample_rate"], "slices": []}
    done = {x["file"] for x in side["slices"]}
    for p in plan:
        s = by[p["slice"]]
        shutil.copyfile(ctx.data_dir / "cache" / fid / f"{s['name']}.wav", p["file"])
        name = Path(p["file"]).name
        if name not in done:
            side["slices"].append({"file": name, "kind": s["kind"], "start": s["start"], "dur": s["dur"],
                                   "bars": s.get("bars"), "exported": dt.datetime.now().isoformat(timespec="seconds")})
    side_p.write_text(json.dumps(side, indent=1))
    st = _state(ctx)
    now = dt.datetime.now().isoformat(timespec="seconds")
    h = st["harvests"].setdefault(fid, {"exported": []})
    have = {e["file"] for e in h["exported"]}
    h["exported"] += [{"file": p["file"], "slice": p["slice"], "kind": by[p["slice"]]["kind"]} for p in plan if p["file"] not in have]
    h["folder"], h["at"] = str(folder), now
    st["touched"][fid] = now
    _save(ctx, st)
    return {"ok": True, "folder": str(folder), "written": [p["file"] for p in plan]}


def soil(ctx):
    st = _state(ctx)
    files = {f["id"]: f for f in ctx.files()}
    out = []
    for fid, h in st["harvests"].items():
        if not h.get("exported") or fid not in files:
            continue
        ex = [e for e in h["exported"] if Path(e["file"]).exists()]
        out.append({"id": fid, "at": h.get("at"), "folder": h.get("folder"), "exported": ex,
                    "missing": len(h["exported"]) - len(ex)})
    out.sort(key=lambda x: x["at"] or "", reverse=True)
    return {"parents": out, "pantry": str(PANTRY)}


def piece_preview(ctx, body):
    files = {f["id"]: f for f in ctx.files()}
    title = (body.get("title") or "").strip() or "untitled"
    today = dt.date.today()
    safe = re.sub(r'[\\/:#^\[\]|*"<>?]', "-", title).strip()
    box = f"{today:%Y%m%d} {safe}"
    lines = [{"section": "Threads", "line": f"- compost: {files[i]['name']} · [parent]({vault.file_url(files[i]['path'])})"}
             for i in body.get("parents", []) if i in files]
    return {"box": box, "title": title, "date": today.isoformat(), "exists": (ctx.config.BOXES / box).exists(),
            "cli": [f"Shoeboxes/{box}/{box}.md  (new lid, stage: seed)",
                    f"LOG.md  ←  ## [{today:%Y-%m-%d}] shoebox | {box}",
                    f"LOG.md  ←  - Created [[{box}]] in `Shoeboxes/`. Made by hand with `shoebox new`."],
            "lines": lines}


def handle(method, path, query, body, ctx):
    if path == "heap":
        return heap(ctx)
    if path == "touch" and method == "POST":
        st = _state(ctx)
        st["touched"][body["id"]] = dt.datetime.now().isoformat(timespec="seconds")
        _save(ctx, st)
        return {"ok": True}
    if path == "harvest" and method == "POST":
        meta = harvest(ctx, body["id"], force=bool(body.get("again")))
        st = _state(ctx)
        st["harvests"].setdefault(body["id"], {"exported": []})
        st["touched"][body["id"]] = dt.datetime.now().isoformat(timespec="seconds")
        _save(ctx, st)
        return meta
    m = re.match(r"^slices/(\w+)$", path)
    if m:
        p = ctx.data_dir / "cache" / m[1] / "slices.json"
        return json.loads(p.read_text()) if p.exists() else {"slices": None}
    m = re.match(r"^slice/(\w+)/(\w+)\.wav$", path)
    if m:
        p = ctx.data_dir / "cache" / m[1] / f"{m[2]}.wav"
        return (200, p) if p.exists() else (404, {"error": "not sliced"})
    if path == "export-plan" and method == "POST":
        return export(ctx, body["id"], body.get("keep", []), dry=True)
    if path == "export" and method == "POST":
        return export(ctx, body["id"], body.get("keep", []))
    if path == "soil":
        return soil(ctx)
    if path == "pantry":
        p = Path(query.get("path", "")).resolve()
        if PANTRY.resolve() not in p.parents or p.suffix != ".wav":
            return 403, {"error": "not in the pantry"}
        return 200, p
    if path == "piece-preview" and method == "POST":
        return piece_preview(ctx, body)
    return 404, {"error": "unknown"}
