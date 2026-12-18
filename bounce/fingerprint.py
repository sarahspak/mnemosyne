"""Audio fingerprints: which bounces share actual audio, and at what time offset. links.py reads the result.

    uv run python -m bounce.fingerprint          # fingerprint new files, then match all pairs

A Shazam-style constellation: spectrogram peaks, paired into (f1, f2, dt) hashes with their time.
Two files that share a section share many hashes at one consistent time offset, so for every pair we
histogram the offsets and keep the best one. That finds mp3/wav twins, re-bounces with new drums,
stems inside their mix, and a 2020 section reused in a 2021 track.

Writes data/fingerprints/fp/<id>.npz (one per file, cached) and data/fingerprints/matches.json.
Only files in the index are matched, so ignored files (ignore.txt) drop out of matches.json on the next run.
Reads the originals only (ffmpeg decode to 8 kHz mono); never writes next to them.
"""
import json
import sqlite3
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.ndimage import maximum_filter

from . import config
from .steps import progress, sweep, whole

OUT = config.FP_DIR
FP = OUT / "fp"
SR, NFFT, HOP = 8000, 1024, 256          # 32 ms frames
FPS = SR / HOP
PEAKS_PER_SEC, FAN, MAX_DT = 15, 5, 63
MAX_SECONDS = 1800                       # the 2-hour file: only its first 30 min


def decode(path):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-t", str(MAX_SECONDS), "-i", str(path),
           "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def fingerprint(y):
    if len(y) < NFFT * 4:
        return np.zeros(0, np.uint32), np.zeros(0, np.uint32)
    n = 1 + (len(y) - NFFT) // HOP
    frames = np.lib.stride_tricks.as_strided(y, (n, NFFT), (y.strides[0] * HOP, y.strides[0]))
    S = np.abs(np.fft.rfft(frames * np.hanning(NFFT).astype(np.float32), axis=1))[:, :512]
    S = 20 * np.log10(S + 1e-6)
    floor = S.max() - 60
    peak = (S == maximum_filter(S, size=(15, 21))) & (S > floor)
    t, f = np.nonzero(peak)
    mag = S[t, f]
    # keep the strongest PEAKS_PER_SEC in each one-second block, so quiet sections still count
    block = (t // int(FPS)).astype(np.int64)
    order = np.lexsort((-mag, block))
    t, f, block = t[order], f[order], block[order]
    first = np.r_[0, np.flatnonzero(np.diff(block)) + 1]
    rank = np.arange(len(block)) - np.repeat(first, np.diff(np.r_[first, len(block)]))
    keep = rank < PEAKS_PER_SEC
    t, f = t[keep], f[keep]
    order = np.lexsort((f, t))
    t, f = t[order], f[order]
    hs, ts = [], []
    for k in range(1, FAN + 1):
        dt = t[k:] - t[:-k]
        ok = (dt >= 1) & (dt <= MAX_DT)
        h = (f[:-k][ok].astype(np.uint32) << 15) | (f[k:][ok].astype(np.uint32) << 6) | dt[ok].astype(np.uint32)
        hs.append(h)
        ts.append(t[:-k][ok].astype(np.uint32))
    return np.concatenate(hs), np.concatenate(ts)


def work(item):
    fid, path = item
    out = FP / f"{fid}.npz"
    if out.exists():
        return fid, "cached"
    try:
        h, t = fingerprint(decode(path))
    except Exception as e:  # noqa: BLE001
        return fid, f"error {e}"
    with whole(out) as tmp, open(tmp, "wb") as f:
        np.savez_compressed(f, h=h, t=t)
    return fid, len(h)


def match(ids):
    """For each file, histogram offsets against every other file; keep pairs with a clear peak."""
    if len(ids) < 2:
        return []
    H, T, F = [], [], []
    for i, fid in enumerate(ids):
        z = np.load(FP / f"{fid}.npz")
        H.append(z["h"]); T.append(z["t"].astype(np.int64)); F.append(np.full(len(z["h"]), i, np.int32))
    H, T, F = np.concatenate(H), np.concatenate(T), np.concatenate(F)
    order = np.argsort(H, kind="stable")
    H, T, F = H[order], T[order], F[order]
    uh, start, cnt = np.unique(H, return_index=True, return_counts=True)
    # hashes found in too many files are noise (silence, a sub hum): drop them
    common = set(uh[cnt > 60].tolist())
    print(f"{len(H):,} hashes, {len(uh):,} distinct, {len(common):,} too common", flush=True)
    pairs = {}
    for i, fid in enumerate(ids):
        sel = F == i
        hq, tq = H[sel], T[sel]
        if not len(hq):
            continue
        lo = np.searchsorted(H, hq, "left")
        hi = np.searchsorted(H, hq, "right")
        n = hi - lo
        n[n > 60] = 0
        if not n.sum():
            continue
        q = np.repeat(np.arange(len(hq)), n)
        idx = np.repeat(lo - np.cumsum(np.r_[0, n[:-1]]), n) + np.arange(n.sum())
        other, toff = F[idx], T[idx]
        keep = other > i                      # each pair once
        other, dtq, tqq = other[keep], (toff[keep] - tq[q][keep]), tq[q][keep]
        if not len(other):
            continue
        obin = dtq // 2                       # 64 ms offset bins
        key = other.astype(np.int64) * 10_000_000 + (obin + 5_000_000)
        uk, inv, c = np.unique(key, return_inverse=True, return_counts=True)
        o_of = uk // 10_000_000
        # best offset per other file, and the runner-up (to see if the peak is clear)
        for o in np.unique(o_of):
            m = o_of == o
            cs = c[m]
            b = int(np.argmax(cs))
            best = int(cs[b])
            if best < 8:
                continue
            ks = uk[m]
            bkey = ks[b]
            # neighbouring bins (±1) count too: decoder delay jitter
            near = np.isin(ks, [bkey - 1, bkey + 1])
            best_total = best + int(cs[near].sum())
            rest = np.delete(cs, np.r_[b, np.flatnonzero(near)])
            second = int(rest.max()) if len(rest) else 0
            if best_total < 12 or best_total < 3 * max(second, 2):
                continue
            hit = np.isin(inv, np.flatnonzero(m)[[b, *np.flatnonzero(near)]])
            ta = tqq[hit] / FPS
            secs = np.unique((ta).astype(int))
            off = float((bkey % 10_000_000 - 5_000_000) * 2 / FPS)
            pairs[(i, int(o))] = {
                "a": fid, "b": ids[int(o)], "hits": best_total, "second": second,
                "offset": round(off, 2),            # time in b = time in a + offset
                "a_start": round(float(ta.min()), 1), "a_end": round(float(ta.max()), 1),
                "seconds": int(len(secs)),          # distinct seconds of a that matched
            }
        if i % 40 == 0:
            print(f"  matched {i}/{len(ids)}", flush=True)
    return list(pairs.values())


def main():
    FP.mkdir(parents=True, exist_ok=True)
    sweep(FP)
    c = sqlite3.connect(config.DB)
    rows = c.execute("SELECT id, path FROM files WHERE missing=0 AND codec IS NOT NULL ORDER BY id").fetchall()
    t0 = time.time()
    todo = [r for r in rows if not (FP / f"{r[0]}.npz").exists()]
    print(f"{len(rows)} files, {len(todo)} to fingerprint", flush=True)
    with ProcessPoolExecutor(max_workers=8) as ex:
        for k, (fid, res) in enumerate(ex.map(work, todo, chunksize=2)):
            if k % 20 == 0 or str(res).startswith("error"):
                print(f"  {k}/{len(todo)} {fid} {res}  {time.time() - t0:.0f}s", flush=True)
            progress(k + 1, len(todo))
    ids = [r[0] for r in rows if (FP / f"{r[0]}.npz").exists()]
    matches = match(ids)
    with whole(OUT / "matches.json") as tmp:
        tmp.write_text(json.dumps({"made": time.strftime("%Y-%m-%d %H:%M"), "fps": FPS, "pairs": matches}, indent=0))
    print(f"{len(matches)} matching pairs → {OUT / 'matches.json'}  ({time.time() - t0:.0f}s)", flush=True)


if __name__ == "__main__":
    main()
