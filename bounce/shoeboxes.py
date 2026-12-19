"""Putting songs into shoeboxes from the page: show exactly what would be written, then write that and nothing else.

  GET  /api/shoeboxes          every box
  POST /api/shoeboxes/preview  {do: "drop", box, file_id, why?}: one line under "In the box"
                               {do: "adopt", family, title, date, projects, versions, stems, star}: a new box for a song
                               → {token, box, writes: [{section, line, there}], ...}; writes nothing. For an adopt also
                                 note: the whole new note, and log: the lines for LOG.md
  POST /api/shoeboxes/write    {token} → does what that preview said → {box, written, already}

This is the only place that builds the lines, and a write has no way in but a token. A token works once, for 15
minutes, and lives in memory, so after a restart the page has to preview again. vault.py does the writing.
"""
import datetime as dt
import secrets
import threading
import time

from . import families, vault

KEEP_S = 15 * 60
_lock = threading.Lock()
_plans = {}                   # token -> {"at", "day", "box", "steps": [(items, do)], "check"}


class Refused(Exception):
    """Can't be done: (status, a plain sentence)."""


def _one_line(text):
    return " ".join(str(text or "").split())


def _keep(plan):
    token = secrets.token_urlsafe(24)
    now = time.time()
    with _lock:
        for t in [t for t, p in _plans.items() if now - p["at"] > KEEP_S]:
            del _plans[t]
        _plans[token] = {"at": now, "day": dt.date.today(), **plan}
    return token


def _take(token):
    with _lock:
        plan = _plans.pop(token, None) if isinstance(token, str) else None
    if not plan or time.time() - plan["at"] > KEEP_S or plan["day"] != dt.date.today():
        raise Refused(410, "That preview is out of date, so nothing was written. Look at the new one, then write it.")
    return plan


# ---------- what would be written ----------

def _drop(body, files):
    """One dated line under "In the box", with a file:// link (audio is never copied)."""
    f = next((f for f in files if f["id"] == body.get("file_id")), None)
    if not f:
        raise Refused(404, "That file isn't in the index.")
    box = vault.box_dir(body.get("box")).name
    why = _one_line(body.get("why")) or f"bounce from {f['date']}"
    item = {"section": "In the box", "line": f"- {dt.date.today().isoformat()} · [{_one_line(f['name'])}]({vault.file_url(f['path'])}) · {why}"}
    token = _keep({"box": box, "check": lambda: vault.lid_of(box), "steps": [([item], lambda: vault.add_lines(box, [item]))]})
    return {"token": token, "box": box, "writes": vault.look(box, [item])}


def _adopt(body, files):
    """A box made by `shoebox new`, a line for each version and stem, and the app's own record of it."""
    title, date, fam_id = _one_line(body.get("title")), body.get("date"), body.get("family")
    if not title:
        raise Refused(400, "Give the song a title first.")
    try:
        dt.date.fromisoformat(date)
    except (TypeError, ValueError):
        raise Refused(400, "The song has no date to start its box with.") from None
    fam = next((F for F in families.compute(files)["families"] if F["id"] == fam_id), None)
    by_id = {f["id"]: f for f in files}
    versions, stems = body.get("versions") or [], body.get("stems") or []
    if not fam or any(i not in by_id for i in [*versions, *stems]):
        raise Refused(404, "That song has changed since the page loaded. Reload the page.")
    if not vault.there():
        raise Refused(404, "There's no vault to put it in.")
    projects = [p for p in body.get("projects") or [] if p]
    try:
        made = vault.dry_run(title, date, projects)
    except Exception as e:  # noqa: BLE001  (a title the command can't use, or the command itself)
        raise Refused(400, f"The box can't be made: {vault.plain(e)}") from None
    items = [{"section": "Production", "line": f"- {_one_line(by_id[i]['name'])} · [{kind}]({vault.file_url(by_id[i]['path'])})"}
             for kind, ids in (("bounce", versions), ("stem", stems)) for i in ids]
    if body.get("star") in by_id:
        items.append({"section": "Production", "line": f"- ★ best version: {_one_line(by_id[body['star']]['name'])} "
                                                       f"(starred, {dt.date.today():%Y-%m-%d})"})
    box = made["box"]
    boxed = [{"what": f"the box {box} and its note"}] + ([{"what": "its entry in LOG.md"}] if made["log"] else [])
    noted = [{"what": "the app's record that this song is in the box"}]
    if title != fam["title"]:
        noted.append({"what": f"the song's title in the app: {title}"})

    def make():
        vault.new_box(title, date, projects, box)
        return boxed, []

    def note():
        families.adopt(fam_id, box, title if title != fam["title"] else None)
        return noted, []

    def check():
        if vault.next_name(title, date) != box:
            raise vault.NoBox(box)

    token = _keep({"box": box, "check": check, "steps": [(boxed, make), (items, lambda: vault.add_lines(box, items)), (noted, note)]})
    return {"token": token, "box": box, "new": True, "exists": made["exists"], "title": title, "date": date, "projects": projects,
            "note": vault.whole(made["text"], items), "log": made["log"], "writes": vault.look(None, items, made["text"])}


# ---------- writing it ----------

def _write(token):
    plan = _take(token)
    written, already = [], []
    with vault.lock:
        try:
            plan["check"]()
        except vault.NoBox:
            raise Refused(409, "The boxes have changed since that preview, so nothing was written. Look at the new one.") from None
        for n, (items, do) in enumerate(plan["steps"]):
            try:
                w, a = do()
            except Exception as e:  # noqa: BLE001  (say what there is, rather than only that something failed)
                done = getattr(e, "written", [])
                left = [i for i in items if i not in done] + [i for its, _ in plan["steps"][n + 1:] for i in its]
                return 500, {"error": f"{'It stopped partway' if written or done else 'Nothing was written'}: {vault.plain(e)}",
                             "box": plan["box"], "written": written + done, "not_written": left}
            written += w
            already += a
    return {"box": plan["box"], "written": written, "already": already}


def handle(method, path, body, files):
    """One /api/shoeboxes call. Returns a JSON-able object, or (status, object)."""
    if method == "GET" and path == "shoeboxes":
        return vault.list_boxes()
    body = body if isinstance(body, dict) else {}
    try:
        if method == "POST" and path == "shoeboxes/preview":
            do = {"drop": _drop, "adopt": _adopt}.get(body.get("do"))
            if not do:
                raise Refused(400, "A preview is for a drop or an adopt.")
            return do(body, files())
        if method == "POST" and path == "shoeboxes/write":
            return _write(body.get("token"))
    except Refused as e:
        return e.args[0], {"error": e.args[1]}
    return 404, {"error": f"unknown: {method} {path}"}
