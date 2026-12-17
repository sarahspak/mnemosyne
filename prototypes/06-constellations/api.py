"""Constellations backend. PLACEHOLDER (lead): serves Lineages' families read-only until the backend
builder replaces this file. See REQUIREMENTS.md, "Backend API"."""
import importlib.util
from pathlib import Path

_LIN = Path(__file__).resolve().parent.parent / "04-lineages" / "api.py"


def _lineages():
    spec = importlib.util.spec_from_file_location("lineages_for_06", _LIN)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class _LinCtx:
    def __init__(self, ctx):
        self.__dict__.update(ctx.__dict__)
        self.data_dir = ctx.config.DATA / "04-lineages"


def handle(method, path, query, body, ctx):
    if path == "families" and method == "GET":
        return _lineages().families(_LinCtx(ctx))
    return 404, {"error": f"not built yet: {method} {path}"}
