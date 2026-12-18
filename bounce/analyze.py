"""Listen to every indexed file once: waveform peaks, tempo, key, brightness, loudness, timbre vector,
then a 2D similarity map (t-SNE) and nearest neighbours. Results go to SQLite.

    uv run python -m bounce.analyze            # only files not analyzed yet
    uv run python -m bounce.analyze --force    # everything again
"""
import datetime as dt
import json
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor, as_completed

import numpy as np

from .scan import connect
from .steps import place, progress

SR = 22050
MAX_SECONDS = 600
N_PEAKS = 1200
# Krumhansl–Kessler key profiles
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
PITCHES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]


def decode(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-t", str(MAX_SECONDS), "-ac", "1",
                          "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, timeout=300).stdout
    return np.frombuffer(raw, dtype=np.float32).copy()


def estimate_key(chroma_mean):
    best = (-2, None, 0)
    scores = []
    for i in range(12):
        for prof, mode in ((MAJOR, "major"), (MINOR, "minor")):
            r = np.corrcoef(chroma_mean, np.roll(prof, i))[0, 1]
            scores.append(r)
            if r > best[0]:
                best = (r, f"{PITCHES[i]} {mode}", r)
    s = sorted(scores, reverse=True)
    return best[1], float(s[0] - s[1])  # confidence: margin over the runner-up


def analyze(file_id, path):
    import librosa
    y = decode(path)
    if len(y) < SR:
        return file_id, None, None
    # peaks for drawing
    n = len(y) // N_PEAKS
    peaks = np.abs(y[: n * N_PEAKS]).reshape(N_PEAKS, n).max(axis=1)
    peaks = (np.clip(peaks / (peaks.max() or 1), 0, 1) * 255).astype(int).tolist()

    S = np.abs(librosa.stft(y, n_fft=2048, hop_length=512))
    hop_s = 512 / SR
    rms = librosa.feature.rms(S=S)[0]
    db = 20 * np.log10(rms + 1e-6)
    loud = db[db > -60]
    loudness = float(np.mean(loud)) if len(loud) else -60.0
    dyn = float(np.percentile(loud, 95) - np.percentile(loud, 10)) if len(loud) else 0.0
    centroid = librosa.feature.spectral_centroid(S=S, sr=SR)[0]
    flat = librosa.feature.spectral_flatness(S=S)[0]
    contrast = librosa.feature.spectral_contrast(S=S, sr=SR)
    mel = librosa.feature.melspectrogram(S=S ** 2, sr=SR)
    mfcc = librosa.feature.mfcc(S=librosa.power_to_db(mel), n_mfcc=20)
    freqs = librosa.fft_frequencies(sr=SR, n_fft=2048)
    power = (S ** 2).sum(axis=1)
    tot = power.sum() or 1
    low, mid, high = (float(power[freqs < 250].sum() / tot), float(power[(freqs >= 250) & (freqs < 4000)].sum() / tot),
                      float(power[freqs >= 4000].sum() / tot))
    onset_env = librosa.onset.onset_strength(S=librosa.power_to_db(mel), sr=SR)
    onsets = librosa.onset.onset_detect(onset_envelope=onset_env, sr=SR)
    dur = len(y) / SR
    onset_rate = len(onsets) / dur
    tempo = float(np.atleast_1d(librosa.feature.tempo(onset_envelope=onset_env, sr=SR))[0])
    chroma = librosa.feature.chroma_stft(S=S ** 2, sr=SR)
    est_key, key_conf = estimate_key(chroma.mean(axis=1))
    # busiest 20 s: where a preview should start
    win = max(1, int(20 / hop_s))
    energy = np.convolve(rms * (1 + onset_env[: len(rms)] / (onset_env.max() or 1)), np.ones(win), "valid")
    busiest = float(np.argmax(energy) * hop_s) if len(energy) else 0.0

    vec = np.concatenate([mfcc.mean(axis=1), mfcc.std(axis=1), contrast.mean(axis=1),
                          [np.log(centroid.mean() + 1), flat.mean(), onset_rate, low, mid, high, loudness / 10, dyn / 10],
                          chroma.std(axis=1)]).astype(float)
    feats = {"tempo": round(tempo, 2), "est_key": est_key, "key_conf": round(key_conf, 4),
             "loudness": round(loudness, 2), "dyn_range": round(dyn, 2), "brightness": round(float(centroid.mean()), 1),
             "flatness": round(float(flat.mean()), 5), "onset_rate": round(onset_rate, 3), "low": round(low, 4),
             "mid": round(mid, 4), "high": round(high, 4), "busiest": round(busiest, 1),
             "vec": json.dumps([round(v, 5) for v in vec.tolist()])}
    return file_id, feats, peaks


def build_map(db):
    from sklearn.decomposition import PCA
    rows = db.execute("SELECT file_id, vec FROM features WHERE vec IS NOT NULL").fetchall()
    if not rows:
        return
    ids = [r["file_id"] for r in rows]
    X = np.nan_to_num(np.array([json.loads(r["vec"]) for r in rows]))
    X = (X - X.mean(0)) / (X.std(0) + 1e-9)
    Z = PCA(n_components=min(16, X.shape[1], len(X) - 1)).fit_transform(X) if len(X) > 1 else X
    xy = place(Z, perplexity=min(30, max(1, len(X) // 4)))
    db.executemany("UPDATE features SET map_x=?, map_y=? WHERE file_id=?",
                   [(float(x), float(y), i) for (x, y), i in zip(xy, ids)])
    U = Z / (np.linalg.norm(Z, axis=1, keepdims=True) + 1e-9)
    sim = U @ U.T
    db.execute("DELETE FROM neighbors")
    out = []
    for a, i in enumerate(ids):
        order = np.argsort(-sim[a])
        rank = 0
        for b in order:
            if b == a:
                continue
            out.append((i, ids[b], rank, round(float(sim[a, b]), 4)))
            rank += 1
            if rank == 12:
                break
    db.executemany("INSERT INTO neighbors VALUES (?,?,?,?)", out)
    db.commit()


def main():
    force = "--force" in sys.argv
    db = connect()
    q = "SELECT f.id, f.path FROM files f LEFT JOIN features x ON x.file_id=f.id WHERE f.missing=0 AND f.codec IS NOT NULL"
    if not force:
        q += " AND x.file_id IS NULL"
    todo = db.execute(q).fetchall()
    print(f"analyzing {len(todo)} files", flush=True)
    now = dt.datetime.now().isoformat(timespec="seconds")
    done = skipped = 0
    with ProcessPoolExecutor(10) as ex:
        futs = [ex.submit(analyze, r["id"], r["path"]) for r in todo]
        for fut in as_completed(futs):
            try:
                fid, feats, peaks = fut.result()
            except Exception as e:  # one bad file shouldn't stop the run
                print("failed:", e, flush=True)
                fid, feats, peaks = None, None, None
            done += 1
            skipped += not feats
            progress(done, len(todo))
            if feats:
                cols = list(feats)
                db.execute(f"INSERT OR REPLACE INTO features (file_id,{','.join(cols)},analyzed_at) "
                           f"VALUES (?,{','.join('?' * len(cols))},?)", [fid, *feats.values(), now])
                db.execute("INSERT OR REPLACE INTO peaks VALUES (?,?)", (fid, json.dumps(peaks)))
                db.commit()
            if done % 25 == 0:
                print(f"  {done}/{len(todo)}", flush=True)
    if skipped:
        print(f"{skipped} files skipped: unreadable, or under a second long", flush=True)
    build_map(db)
    print("map and neighbours built")


if __name__ == "__main__":
    main()
