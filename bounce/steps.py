"""What the steps (scan, analyze, fingerprint, embed) share: progress, files written whole, small maps."""
import contextlib
import os
import uuid

import numpy as np


def progress(done, total):
    """Tell library.py how far a step is: one "@ done total" line, only when it asked (BOUNCE_PROGRESS)."""
    if os.environ.get("BOUNCE_PROGRESS"):
        print(f"@ {done} {total}", flush=True)


@contextlib.contextmanager
def whole(path):
    """Yields a temp path beside `path` to write to, then puts it in place, so a step stopped midway never leaves
    half a file under the real name."""
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex[:8]}.tmp")
    try:
        yield tmp
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    tmp.replace(path)


def sweep(folder):
    """Delete temp files a stopped step left behind."""
    for p in folder.glob(".*.tmp"):
        p.unlink(missing_ok=True)


def place(X, **tsne):
    """A spot on the map (0–1) for each row: t-SNE, or a ring when there are too few files or they're all alike."""
    n = len(X)
    if n >= 5:
        from sklearn.manifold import TSNE
        try:
            xy = TSNE(n_components=2, init="pca", random_state=7, **tsne).fit_transform(X)
        except ValueError:       # every file the same: nothing to spread out
            xy = np.full((n, 2), np.nan)
        if np.isfinite(xy).all() and (xy.max(0) > xy.min(0)).all():
            return (xy - xy.min(0)) / (xy.max(0) - xy.min(0))
    if n == 1:
        return np.array([[0.5, 0.5]])
    a = 2 * np.pi * np.arange(n) / n
    return 0.5 + 0.4 * np.c_[np.cos(a), np.sin(a)]
