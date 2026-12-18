"""The CLAP map and text search over CLAP window embeddings (made by embed.py, in data/clap/).

  GET  /api/map            {clap: {id: [x, y]}, neighbors: {id: [[id, cos], ...]}, manifest}
  POST /api/search         {q?, pins?[], unpins?[], k?} -> per-file scores + best-matching window
                           q is embedded by the CLAP helper (cached, so saved searches work offline);
                           pins/unpins nudge the query toward/away from those files (Rocchio)
  GET  /api/search/status  what's embedded, whether the CLAP weights (needed for new text queries) are there

The text encoder runs in a long-lived helper subprocess (clap_helper.py, the repo venv's python) started on
the first new query. Weights: models/hf in the repo (git-ignored).
"""
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np

from . import config

HELPER = Path(__file__).resolve().parent / "clap_helper.py"
WEIGHTS = config.HF_HOME / "hub/models--laion--clap-htsat-unfused"
NO_WEIGHTS = ("The CLAP weights are missing from models/hf. To fetch them (about 0.6 GB), run this in the app's folder: "
              'HF_HOME="$PWD/models/hf" uv run hf download laion/clap-htsat-unfused')
_G = {"proc": None, "lock": threading.Lock(), "info": None, "cache": {}}


# ---------- embeddings on disk ----------

def _load():
    d = config.CLAP_DIR
    man = d / "manifest.json"
    if not man.exists():
        return None
    key = (str(d), man.stat().st_mtime)
    c = _G["cache"]
    if c.get("key") != key:
        ids = json.loads((d / "files.json").read_text())
        widx = json.loads((d / "windows.json").read_text())
        c.clear()
        c.update(key=key, ids=ids, F=np.load(d / "files.npy"), W=np.load(d / "windows.npy"),
                 wfile=np.array([w[0] for w in widx]), wstart=np.array([w[1] for w in widx], np.float32),
                 row={i: k for k, i in enumerate(ids)}, manifest=json.loads(man.read_text()))
    return c


# ---------- text encoder helper ----------

def _helper_state():
    p = _G["proc"]
    if p and p.poll() is None:
        return "ready" if _G["info"] else "starting"
    return "missing" if not WEIGHTS.exists() else "idle"


def _embed_texts(texts):
    if not WEIGHTS.exists():
        raise RuntimeError("New searches don't work yet; saved ones and the map do. " + NO_WEIGHTS)
    with _G["lock"]:
        p = _G["proc"]
        if not p or p.poll() is not None:
            env = {**os.environ, "HF_HOME": str(config.HF_HOME), "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                   "TOKENIZERS_PARALLELISM": "false"}
            p = subprocess.Popen([sys.executable, str(HELPER)], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env,
                                 cwd=str(config.ROOT))
            _G["proc"], _G["info"] = p, None
            first = p.stdout.readline()
            if not first:
                raise RuntimeError("CLAP helper failed to start")
            _G["info"] = json.loads(first)
        try:
            p.stdin.write(json.dumps({"texts": texts}) + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
        except (BrokenPipeError, OSError):
            line = ""
        if not line:  # helper died: forget it so the next query starts a fresh one
            _G["proc"], _G["info"] = None, None
            raise RuntimeError("CLAP helper stopped; try the search again")
        res = json.loads(line)
    if "error" in res:
        raise RuntimeError(res["error"])
    return np.array(res["emb"], np.float32)


def stop():
    """End the helper (the server is going away, or starting again)."""
    p = _G["proc"]
    if p and p.poll() is None:
        p.kill()
        p.wait()


def _text_vec(q, model):
    """Query text -> unit vector, cached on disk (per model) so a saved search never needs the helper again."""
    path = config.CLAP_DIR / ("text_cache." + model.replace("/", "_") + ".json")
    cache = json.loads(path.read_text()) if path.exists() else {}
    if q not in cache:
        cache[q] = [round(float(v), 6) for v in _embed_texts([q])[0]]
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(cache))
        tmp.replace(path)
    v = np.array(cache[q], np.float32)
    return v / np.linalg.norm(v)


# ---------- search ----------

def _search(body):
    c = _load()
    if not c:
        return 409, {"error": "Nothing here has been placed by sound yet. " + (
            "Open the folder again, or restart the app, to do it." if WEIGHTS.exists() else NO_WEIGHTS)}
    q = (body.get("q") or "").strip()
    pins = [i for i in body.get("pins") or [] if i in c["row"]]
    unpins = [i for i in body.get("unpins") or [] if i in c["row"]]
    if not q and not pins:
        return 400, {"error": "empty query"}
    F = c["F"]
    v = _text_vec(q, c["manifest"]["model"]) if q else np.zeros(F.shape[1], np.float32)
    if pins:  # Rocchio nudge: toward what you pinned, away from what you unpinned
        v = v + (0.6 if q else 1.0) * F[[c["row"][i] for i in pins]].mean(0)
    if unpins:
        v = v - 0.35 * F[[c["row"][i] for i in unpins]].mean(0)
    v = v / np.linalg.norm(v)

    ws = c["W"] @ v
    best, best_start, top_windows = {}, {}, {}
    for k in np.argsort(-ws):
        f = c["wfile"][k]
        if f not in best:
            best[f] = float(ws[k])
            best_start[f] = float(c["wstart"][k])
            top_windows[f] = []
        if len(top_windows[f]) < 3:
            top_windows[f].append([float(c["wstart"][k]), round(float(ws[k]), 4)])
    # file score: its best window, plus a little of the whole-file match
    fs = c["F"] @ v
    score = {i: 0.75 * best[i] + 0.25 * float(fs[c["row"][i]]) for i in c["ids"]}
    vals = np.array(list(score.values()))
    lo, hi = float(np.percentile(vals, 50)), float(vals.max())
    norm = {i: round(max(0.0, (s - lo) / (hi - lo + 1e-9)), 4) for i, s in score.items()}
    k = int(body.get("k") or 30)
    skip = set(pins) if not q else set()  # "more like this": don't list the example itself
    ranked = [i for i in sorted(score, key=lambda i: -score[i]) if i not in skip][:k]
    return {
        "q": q, "pins": pins, "unpins": unpins,
        "results": [{"id": i, "score": round(score[i], 4), "best_start": best_start[i],
                     "windows": top_windows[i]} for i in ranked],
        "norm": norm,
        "best_start": {i: best_start[i] for i in c["ids"]},
    }


# ---------- endpoints ----------

def status():
    man = config.CLAP_DIR / "manifest.json"
    return {"embeddings": json.loads(man.read_text()) if man.exists() else None,
            "helper": _helper_state(), "helper_info": _G["info"], "weights": WEIGHTS.exists()}


def sound_map():
    d = config.CLAP_DIR
    if not (d / "clap_map.json").exists():
        return {"clap": None, "neighbors": None}
    return {"clap": json.loads((d / "clap_map.json").read_text()),
            "neighbors": json.loads((d / "clap_neighbors.json").read_text()),
            "manifest": json.loads((d / "manifest.json").read_text())}


def search(body):
    try:
        return _search(body if isinstance(body, dict) else {})
    except RuntimeError as e:
        return 503, {"error": str(e)}
