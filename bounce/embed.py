"""Embed every bounce with CLAP (laion/clap-htsat-unfused), then build the CLAP map. clap.py serves the result.

(laion/larger_clap_music was tried first: its text tower maps every prompt to nearly the same vector,
cosine 0.999 between "solo piano" and "drum beat", so text search was useless. htsat-unfused works.)

Setup: nothing extra. torch and transformers are in the repo's uv environment (pyproject.toml), and the
weights (~0.6 GB) live in models/hf in the repo (git-ignored). If they aren't there, this step says how to fetch
them (clap.NO_WEIGHTS; free, no account needed) and leaves the rest of the app working without them.

Run (run.sh does this):

    uv run python -m bounce.embed

Incremental: a file already in data/clap/emb/<id>.npz (made with the same model) is skipped, so re-running only embeds new
bounces and then rebuilds the combined arrays, the t-SNE map and the neighbour lists. Those are rebuilt from the
files in the index only, so ignored files (ignore.txt) drop out of the map on the next run.

Each file gets up to 24 evenly spaced 10 s windows (48 kHz mono, decoded by ffmpeg with a seek per
window, so 2-hour jams cost the same as a 4-minute song). Outputs, all in data/clap/:
  emb/<id>.npz        per file: starts (s), emb (n x 512, unit length)
  windows.npy         every window, stacked (float32, unit length)
  windows.json        [[file_id, start_s], ...] in the same order
  files.npy / files.json   mean embedding per file (unit length) and the id order
  clap_map.json       {id: [x, y]} in 0..1 (t-SNE on cosine distance)
  clap_neighbors.json {id: [[other_id, cosine], ...12]}
  manifest.json       model, counts, timing
"""
import json
import os
import sqlite3
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from . import clap, config
from .steps import place, progress, sweep, whole

OUT = config.CLAP_DIR
os.environ.setdefault("HF_HOME", str(config.HF_HOME))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", os.environ["HF_HUB_OFFLINE"])
EMB = OUT / "emb"
MODEL = "laion/clap-htsat-unfused"
SR = 48000
WIN = 10.0
MAX_WINDOWS = 24
BATCH = 24


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def window_starts(dur):
    if not dur or dur <= WIN:
        return [0.0]
    n = int(min(MAX_WINDOWS, max(1, dur // WIN)))
    return [float(s) for s in np.linspace(0, dur - WIN, n)]


def decode(path, start):
    """10 s of mono 48 kHz float32 starting at `start` (zero-padded if the file ends early); None if nothing decodes."""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{WIN}", "-i", path,
         "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True)
    x = np.frombuffer(r.stdout, dtype=np.float32)
    n = int(SR * WIN)
    if not len(x):
        return None
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    return x[:n].copy()


def files_to_do():
    c = sqlite3.connect(config.DB)
    c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute("SELECT id, path, duration FROM files WHERE missing=0 AND codec IS NOT NULL ORDER BY date, name")]
    return rows


def done(fid):
    p = EMB / f"{fid}.npz"
    if not p.exists():
        return False
    with np.load(p) as z:
        return "model" in z and str(z["model"]) == MODEL


def as_tensor(out):
    """transformers 4 returns the projected embedding; 5 wraps it in .pooler_output."""
    return out.pooler_output if hasattr(out, "pooler_output") else out


def embed_all(rows):
    import torch
    from transformers import ClapModel, ClapProcessor

    todo = [r for r in rows if not done(r["id"])]
    log(f"{len(rows)} files, {len(todo)} to embed")
    if not todo:
        return 0
    if not clap.WEIGHTS.exists():
        log(clap.NO_WEIGHTS)
        return 0
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    t0 = time.time()
    try:
        model = ClapModel.from_pretrained(MODEL).eval().to(dev)
        proc = ClapProcessor.from_pretrained(MODEL)
    except OSError:      # the folder is there but some of it isn't
        log(clap.NO_WEIGHTS)
        return 0
    log(f"model on {dev} in {time.time() - t0:.1f}s")

    pool = ThreadPoolExecutor(8)

    def load(r):
        starts = window_starts(r["duration"])
        audio = list(pool.map(lambda s: decode(r["path"], s), starts))
        if all(a is None for a in audio):      # not readable: leave it off the map rather than place its silence
            return r, starts, []
        return r, starts, [np.zeros(int(SR * WIN), np.float32) if a is None else a for a in audio]

    t1 = time.time()
    # decode the next file while the GPU works on this one
    with ThreadPoolExecutor(2) as pre:
        futs = [pre.submit(load, r) for r in todo[:2]]
        nxt = 2
        for i in range(len(todo)):
            r, starts, audio = futs[i].result()
            if nxt < len(todo):
                futs.append(pre.submit(load, todo[nxt]))
                nxt += 1
            progress(i + 1, len(todo))
            futs[i] = None
            if not audio:
                log(f"skipped {Path(r['path']).name[:60]}: can't be read")
                continue
            embs = []
            for b in range(0, len(audio), BATCH):
                inp = proc(audio=audio[b:b + BATCH], sampling_rate=SR, return_tensors="pt")
                inp = {k: v.to(dev) for k, v in inp.items()}
                with torch.no_grad():
                    e = as_tensor(model.get_audio_features(**inp))
                embs.append(e.float().cpu().numpy())
            e = np.concatenate(embs)
            with whole(EMB / f"{r['id']}.npz") as tmp, open(tmp, "wb") as f:
                np.savez(f, starts=np.array(starts, np.float32), emb=e.astype(np.float32), model=np.array(MODEL))
            if i % 10 == 0 or i == len(todo) - 1:
                el = time.time() - t1
                log(f"[{i + 1}/{len(todo)}] {Path(r['path']).name[:60]}  {len(starts)} win  "
                    f"{el:.0f}s elapsed, ~{el / (i + 1) * (len(todo) - i - 1):.0f}s left")
    pool.shutdown()
    return len(todo)


def build(rows, n_new, t):
    """The combined arrays, map and neighbours. All are written beside the old ones first and then put in place
    together, so stopping midway leaves the old set."""
    ids, means, W, widx = [], [], [], []
    for r in rows:
        p = EMB / f"{r['id']}.npz"
        if not done(r["id"]):
            continue
        z = np.load(p)
        e = z["emb"] / np.linalg.norm(z["emb"], axis=1, keepdims=True)
        m = e.mean(0)
        ids.append(r["id"])
        means.append(m / np.linalg.norm(m))
        W.append(e)
        widx += [[r["id"], round(float(s), 2)] for s in z["starts"]]
    if not ids:
        return log("nothing embedded: no CLAP map for this folder")
    F = np.stack(means).astype(np.float32)
    W = np.concatenate(W).astype(np.float32)
    xy = 0.04 + 0.92 * place(F, metric="cosine", perplexity=min(30, len(ids) - 1))
    S = F @ F.T
    np.fill_diagonal(S, -1)
    nb = {}
    for k, i in enumerate(ids):
        top = [j for j in np.argsort(-S[k])[:12] if j != k]
        nb[i] = [[ids[j], round(float(S[k, j]), 4)] for j in top]
    man = {"model": MODEL, "window_s": WIN, "max_windows": MAX_WINDOWS, "files": len(ids), "windows": len(widx),
           "embedded_this_run": n_new, "seconds": round(time.time() - t, 1),
           "built": time.strftime("%Y-%m-%dT%H:%M:%S")}
    with whole(OUT / "manifest.json") as m, whole(OUT / "clap_neighbors.json") as n, whole(OUT / "clap_map.json") as c, \
            whole(OUT / "windows.json") as wj, whole(OUT / "windows.npy") as w, whole(OUT / "files.json") as fj, \
            whole(OUT / "files.npy") as fn:
        with open(fn, "wb") as f:
            np.save(f, F)
        with open(w, "wb") as f:
            np.save(f, W)
        fj.write_text(json.dumps(ids))
        wj.write_text(json.dumps(widx))
        c.write_text(json.dumps({i: [round(float(a), 5), round(float(b), 5)] for i, (a, b) in zip(ids, xy)}))
        n.write_text(json.dumps(nb))
        m.write_text(json.dumps(man, indent=1))      # put in place last: clap.py reloads when it changes
    log(json.dumps(man))


def main():
    EMB.mkdir(parents=True, exist_ok=True)
    sweep(OUT)
    sweep(EMB)
    t = time.time()
    rows = files_to_do()
    n_new = embed_all(rows)
    build(rows, n_new, t)


if __name__ == "__main__":
    main()
