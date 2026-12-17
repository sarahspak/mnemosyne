"""Embed every bounce with CLAP (laion/clap-htsat-unfused), then build the CLAP map.

(laion/larger_clap_music was tried first: its text tower maps every prompt to nearly the same vector,
cosine 0.999 between "solo piano" and "drum beat", so text search was useless. htsat-unfused works.)

Setup (once; ~2 GB on the T7: venv ~0.95 GB + weights ~1.1 GB; nothing on the internal SSD or in the repo venv):

    cd /Volumes/T7/agent-scratch/bounce-clap
    UV_CACHE_DIR=$PWD/uv-cache uv venv --python 3.11 venv
    UV_CACHE_DIR=$PWD/uv-cache uv pip install --python venv/bin/python torch "transformers<5" numpy scikit-learn
    rm -rf uv-cache   # only needed during the install
    # the weights download into HF_HOME on the first run below (leave out HF_HUB_OFFLINE then)

Run with the T7 venv's python (torch + transformers live there, not in the repo venv):

    HF_HOME=/Volumes/T7/agent-scratch/bounce-clap/hf \
      /Volumes/T7/agent-scratch/bounce-clap/venv/bin/python prototypes/02-sonar/embed.py

Incremental: a file already in data/02-sonar/emb/<id>.npz (made with the same model) is skipped, so re-running only embeds new
bounces and then rebuilds the combined arrays, the t-SNE map and the neighbour lists.

Each file gets up to 24 evenly spaced 10 s windows (48 kHz mono, decoded by ffmpeg with a seek per
window, so 2-hour jams cost the same as a 4-minute song). Outputs, all in data/02-sonar/:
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

ROOT = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("BOUNCE_DATA", ROOT / "data"))
OUT = DATA / "02-sonar"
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
    """10 s of mono 48 kHz float32 starting at `start` (zero-padded if the file ends early)."""
    r = subprocess.run(
        ["ffmpeg", "-v", "error", "-nostdin", "-ss", f"{start:.3f}", "-t", f"{WIN}", "-i", path,
         "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"],
        capture_output=True)
    x = np.frombuffer(r.stdout, dtype=np.float32)
    n = int(SR * WIN)
    if len(x) < n:
        x = np.pad(x, (0, n - len(x)))
    return x[:n].copy()


def files_to_do():
    c = sqlite3.connect(DATA / "archive.sqlite")
    c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute("SELECT id, path, duration FROM files WHERE missing=0 ORDER BY date, name")]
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
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    t0 = time.time()
    model = ClapModel.from_pretrained(MODEL).eval().to(dev)
    proc = ClapProcessor.from_pretrained(MODEL)
    log(f"model on {dev} in {time.time() - t0:.1f}s")

    pool = ThreadPoolExecutor(8)

    def load(r):
        starts = window_starts(r["duration"])
        audio = list(pool.map(lambda s: decode(r["path"], s), starts))
        return r, starts, audio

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
            embs = []
            for b in range(0, len(audio), BATCH):
                inp = proc(audio=audio[b:b + BATCH], sampling_rate=SR, return_tensors="pt")
                inp = {k: v.to(dev) for k, v in inp.items()}
                with torch.no_grad():
                    e = as_tensor(model.get_audio_features(**inp))
                embs.append(e.float().cpu().numpy())
            e = np.concatenate(embs)
            np.savez(EMB / f"{r['id']}.npz", starts=np.array(starts, np.float32), emb=e.astype(np.float32),
                     model=np.array(MODEL))
            futs[i] = None
            if i % 10 == 0 or i == len(todo) - 1:
                el = time.time() - t1
                log(f"[{i + 1}/{len(todo)}] {Path(r['path']).name[:60]}  {len(starts)} win  "
                    f"{el:.0f}s elapsed, ~{el / (i + 1) * (len(todo) - i - 1):.0f}s left")
    pool.shutdown()
    return len(todo)


def build(rows):
    from sklearn.manifold import TSNE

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
    F = np.stack(means).astype(np.float32)
    W = np.concatenate(W).astype(np.float32)
    np.save(OUT / "files.npy", F)
    (OUT / "files.json").write_text(json.dumps(ids))
    np.save(OUT / "windows.npy", W)
    (OUT / "windows.json").write_text(json.dumps(widx))

    xy = TSNE(n_components=2, metric="cosine", perplexity=min(30, len(ids) - 1), init="pca",
              random_state=7).fit_transform(F)
    xy = (xy - xy.min(0)) / (xy.max(0) - xy.min(0))
    xy = 0.04 + 0.92 * xy
    (OUT / "clap_map.json").write_text(json.dumps({i: [round(float(a), 5), round(float(b), 5)]
                                                    for i, (a, b) in zip(ids, xy)}))
    S = F @ F.T
    np.fill_diagonal(S, -1)
    nb = {}
    for k, i in enumerate(ids):
        top = np.argsort(-S[k])[:12]
        nb[i] = [[ids[j], round(float(S[k, j]), 4)] for j in top]
    (OUT / "clap_neighbors.json").write_text(json.dumps(nb))
    return len(ids), len(widx)


def main():
    EMB.mkdir(parents=True, exist_ok=True)
    t = time.time()
    rows = files_to_do()
    n_new = embed_all(rows)
    n_files, n_win = build(rows)
    man = {"model": MODEL, "window_s": WIN, "max_windows": MAX_WINDOWS, "files": n_files, "windows": n_win,
           "embedded_this_run": n_new, "seconds": round(time.time() - t, 1),
           "built": time.strftime("%Y-%m-%dT%H:%M:%S")}
    (OUT / "manifest.json").write_text(json.dumps(man, indent=1))
    log(json.dumps(man))


if __name__ == "__main__":
    main()
