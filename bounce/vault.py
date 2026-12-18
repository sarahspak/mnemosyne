"""Read and write shoeboxes, following the vault's AGENTS.md rules: boxes are made with the `shoebox` CLI, audio is
linked with file:// (never copied), and a write adds lines to a section of the box's note (its "lid") and bumps
`updated`. Nothing else in the note changes, byte for byte. Only shoeboxes.py writes through here, from a preview.

A note is replaced whole, one write at a time, so it can't be left half written. Other programs edit notes too
(Obsidian, the `shoebox` watcher): _put() makes sure an edit of theirs that lands in the same moment is kept.
"""
import ctypes
import datetime as dt
import errno
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from . import config

LINK_RE = re.compile(r"\]\((file://[^)]+)\)")
BAD_CHARS = re.compile(r'[\\/:#^\[\]|*"<>?]')       # the CLI's: what a box name can't have
lock = threading.RLock()      # every write to the vault holds it, from the first look to the last line


class NoBox(LookupError):
    """There's no box by that name (or it's not a name inside Shoeboxes/)."""


def file_url(path):
    return "file://" + urllib.parse.quote(str(path))


def _frontmatter(text):
    if not text.startswith("---"):
        return {}, text
    end = text.find("\n---", 3)
    if end < 0:
        return {}, text
    fm, body = text[3:end].strip("\n"), text[end + 4:]
    out, cur = {}, None
    for line in fm.splitlines():
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            cur = m[1]
            v = m[2].strip()
            out[cur] = [] if v in ("", "[]") and cur in ("aliases", "ableton", "tags") else v.strip('"') if v else None
        elif cur and line.strip().startswith("- "):
            if not isinstance(out.get(cur), list):
                out[cur] = []
            out[cur].append(line.strip()[2:].strip().strip('"'))
    return out, body


def _sections(body):
    secs, cur = {}, None
    for line in body.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
            secs[cur] = []
        elif cur:
            secs[cur].append(line)
    return secs


def box_dir(name):
    try:
        d = (config.BOXES / name).resolve()
        if d.parent == config.BOXES.resolve() and d.is_dir():
            return d
    except (TypeError, ValueError, OSError):       # not text, or not something that can be a path
        pass
    raise NoBox(f"There's no box called {str(name)[:200]}.")


def read_box(d):
    lid = d / f"{d.name}.md"
    if not lid.exists():
        return None
    text = lid.read_text()
    fm, body = _frontmatter(text)
    secs = _sections(body)
    clean = lambda ls: [l for l in ls if l.strip() and not l.strip().startswith("%%")]
    linked = [urllib.parse.unquote(u[len("file://"):]) for u in LINK_RE.findall(text)]
    m = re.match(r"^(\d{8}) (.+)$", d.name)
    cover = fm.get("cover")
    cm = re.search(r"\[\[([^\]|]+)", cover or "")
    return {
        "name": d.name, "title": m[2] if m else d.name, "started": m and f"{m[1][:4]}-{m[1][4:6]}-{m[1][6:]}",
        "stage": fm.get("stage"), "bpm": fm.get("bpm"), "key": fm.get("key"), "updated": fm.get("updated"),
        "ableton": fm.get("ableton") or [], "cover": cm[1] if cm else None,
        "feeling": "\n".join(clean(secs.get("The feeling", []))).strip(),
        "items": clean(secs.get("In the box", [])), "production": clean(secs.get("Production", [])),
        "threads": clean(secs.get("Threads", [])), "linked_paths": linked,
        "obsidian": "obsidian://open?vault=" + urllib.parse.quote(config.VAULT.name) + "&file="
                    + urllib.parse.quote(f"Shoeboxes/{d.name}/{d.name}"),
    }


def there():
    """Is there a vault to adopt songs into: a Shoeboxes folder, and the `shoebox` command that makes boxes?"""
    return config.BOXES.is_dir() and config.SHOEBOX_CLI.is_file()


def list_boxes():
    if not config.BOXES.exists():
        return []
    out = [read_box(d) for d in sorted(config.BOXES.iterdir()) if d.is_dir()]
    return [b for b in out if b]


# ---------- making a box ----------

def _cli_new(title, date, ableton, env):
    """Run the user's own `shoebox new`. Returns the note it made."""
    cmd = ["/usr/bin/python3", str(config.SHOEBOX_CLI), "new", "--date", date.replace("-", "")]
    for a in ableton:
        cmd += ["--ableton", a]
    r = subprocess.run([*cmd, "--", title], capture_output=True, text=True, env={**os.environ, **env}, timeout=30)
    if r.returncode:
        said = (r.stderr or r.stdout).strip().splitlines()
        raise RuntimeError(f"the shoebox command failed ({said[-1] if said else r.returncode})")
    return Path(r.stdout.strip().splitlines()[-1])


def _name(title, date):
    return f"{date.replace('-', '')} {BAD_CHARS.sub('-', title).strip()}"


def next_name(title, date):
    """The name `shoebox new` would give the box now: the first of "X", "X 2", "X 3" that's free."""
    n, free = 1, _name(title, date)
    name = free
    while (config.BOXES / free).exists():
        n += 1
        free = f"{name} {n}"
    return free


def dry_run(title, date, ableton):
    """What `shoebox new` would write, found by running it on an empty stand-in for the vault. Returns {box, exists,
    cli: [the lines, for showing], log: is there a LOG.md?, text: the new note}."""
    box = next_name(title, date)
    log = (config.VAULT / "LOG.md").exists()
    with tempfile.TemporaryDirectory(prefix="mnemosyne-") as tmp:
        vault = Path(tmp) / "vault"
        for d in config.BOXES.glob(f"{date.replace('-', '')} *"):      # so the stand-in runs into the same names
            (vault / "Shoeboxes" / d.name).mkdir(parents=True)
        (vault / "Shoeboxes").mkdir(parents=True, exist_ok=True)
        if log:
            (vault / "LOG.md").write_text("")
        lid = _cli_new(title, date, ableton, {"SHOEBOX_VAULT": str(vault), "SHOEBOX_STATE": f"{tmp}/state"})
        text = lid.read_text()
        logged = [l for l in (vault / "LOG.md").read_text().splitlines() if l.strip()] if log else []
    fm, body = _frontmatter(text)
    cli = [f"Shoeboxes/{lid.stem}/{lid.name}  (new note, stage: {fm.get('stage')})"]
    cli += [f"frontmatter  {k}: {fm[k]}" for k in ("bpm", "key") if fm.get(k)]
    cli += [f'frontmatter  ableton: "{p}"' for p in fm.get("ableton") or []]
    cli += [f"## Production  ←  {l}" for l in _sections(body).get("Production", []) if l.strip() and not l.startswith("%%")]
    cli += [f"LOG.md  ←  {l}" for l in logged]
    return {"box": lid.stem, "exists": box != _name(title, date), "cli": cli, "log": log, "text": text}


def new_box(title, date, ableton, box):
    """Make the box for real. If it fails, the error's `written` says what there is all the same."""
    log = config.VAULT / "LOG.md"
    before = log.read_bytes() if log.exists() else b""
    try:
        made = _cli_new(title, date, ableton, {"SHOEBOX_VAULT": str(config.VAULT)}).parent.name
        if made != box:
            raise RuntimeError(f"the box was made as {made}")
    except Exception as e:
        e.written = [{"what": f"the box {box} and its note"}] if (config.BOXES / box / f"{box}.md").exists() else []
        if log.exists() and box.encode() in log.read_bytes()[len(before):]:
            e.written.append({"what": "its entry in LOG.md"})
        raise


# ---------- adding lines to a note ----------

def _links(text):
    return {urllib.parse.unquote(u[len("file://"):]) for u in LINK_RE.findall(text)}


def _insert(text, section, line):
    """The text with one line more, at the end of a section (made at the end of the note if there isn't one).
    Everything that was there stays, in the note's own line endings."""
    at, inside, last = None, False, 0         # where the section's last line with something on it ends; the note's
    pos = 0
    for l in text.split("\n"):
        end = pos + len(l.rstrip("\r"))
        if inside and l.startswith("## "):
            inside = False
        if l.strip() == f"## {section}" and at is None:
            inside = True
        if l.strip():
            last = end
            if inside:
                at = end
        pos += len(l) + 1
    new = line if at is not None else f"## {section}\n{line}"
    at, gap = (at, 1) if at is not None else (last, 2)
    after = text[at:] or text                  # no line ending there to go by: the note's
    eol = "\r\n" if after.startswith("\r\n") or (after is text and "\r\n" in text) else "\n"
    return text[:at] + ("\n" * gap + new).replace("\n", eol) + text[at:]


def _bump_updated(text):
    """`updated:` in the front matter (and only there) says now. A note without one is left without."""
    m = re.match(r"---\r?\n(?:.*\n)*?---\r?(?:\n|$)", text)
    head = m[0] if m else ""
    return re.sub(r"(?m)^updated:[^\r\n]*", f"updated: {dt.datetime.now():%Y-%m-%d %H:%M}", head, count=1) + text[len(head):]


def _add(text, items):
    """(the new text, [items added], [items whose file is linked already])."""
    new, written, already = text, [], []
    for i in items:
        if _links(i["line"]) & _links(new):
            already.append(i)
        else:
            new = _insert(new, i["section"], i["line"])
            written.append(i)
    return (_bump_updated(new) if written else text), written, already


def look(name, items, text=None):
    """The items as the page shows them: which are there already, so wouldn't be written?"""
    if text is None:
        text = lid_of(name).read_bytes().decode("utf-8", "surrogateescape")
    _, _, already = _add(text, items)
    return [{**i, "there": i in already} for i in items]


def lid_of(name):
    d = box_dir(name)
    lid = d / f"{d.name}.md"
    if not lid.is_file():
        raise NoBox(f"The box {d.name} has no note.")
    return lid.resolve()


def add_lines(name, items):
    """Add these lines to a box's note, all of them or none. Returns (written, already there)."""
    with lock:
        out = []

        def change(raw):
            text, *out[:] = _add(raw.decode("utf-8", "surrogateescape"), items)
            return text.encode("utf-8", "surrogateescape")

        _put(lid_of(name), change)
        return tuple(out)


# ---------- replacing a file whole ----------
TMP = ".mnemosyne-*.tmp"
QUIET_S, GIVE_UP_S = 0.05, 5
_libc = ctypes.CDLL(None, use_errno=True)
_last = {}                    # note -> what we left there (inode, mtime): our own write is no reason to wait


def _swap(a, b):
    """Exchange two files in one step. False where the disk can't."""
    if not hasattr(_libc, "renamex_np"):
        return False
    if _libc.renamex_np(os.fsencode(a), os.fsencode(b), 2) == 0:       # RENAME_SWAP
        return True
    e = ctypes.get_errno()
    if e in (errno.ENOTSUP, errno.EINVAL):
        return False
    raise OSError(e, os.strerror(e))


def _copy(src, dst):
    """A copy with everything that isn't content too: permissions, Finder tags, the date it was made."""
    if hasattr(_libc, "copyfile") and _libc.copyfile(os.fsencode(src), os.fsencode(dst), None, 15) == 0:     # COPYFILE_ALL
        born = src.stat().st_birthtime
        os.utime(dst, (born, born))
    else:
        shutil.copy2(src, dst)


def _put(lid, change):
    """Replace a note with change(its bytes), keeping any edit another program makes meanwhile. The new text goes to a
    temp file first; if the note is no longer what was read, start again from what it is now."""
    sweep(lid.parent)
    end = time.time() + GIVE_UP_S
    while time.time() < end:
        st = lid.stat()
        if _last.get(lid) != (st.st_ino, st.st_mtime_ns) and time.time() - st.st_mtime < QUIET_S and time.time() < end - GIVE_UP_S / 2:
            time.sleep(QUIET_S / 5)          # just saved by someone else: they may not be done
            continue
        old = lid.read_bytes()
        if not old:                          # emptied, and about to be written
            time.sleep(QUIET_S / 5)
            continue
        new = change(old)
        if new == old:
            return
        if not os.access(lid, os.W_OK):
            raise PermissionError(errno.EACCES, "the note can't be written to")
        tmp = lid.with_name(TMP.replace("*", secrets.token_hex(4)))
        try:
            _copy(lid, tmp)
            with open(tmp, "r+b") as f:
                f.truncate()
                f.write(new)
                f.flush()
                os.fsync(f.fileno())
            if lid.read_bytes() != old:
                continue
            if not _swap(tmp, lid):
                tmp.replace(lid)
            elif tmp.read_bytes() != old:    # an edit landed between that look and the swap: put it back
                _swap(tmp, lid)
                continue
            st = lid.stat()
            _last[lid] = (st.st_ino, st.st_mtime_ns)
            return
        finally:
            tmp.unlink(missing_ok=True)
    raise RuntimeError("another program keeps changing the note. Try again in a moment")


def sweep(folder=None):
    """Delete temp files left by a write that was cut off (a crash, a power cut). The note itself was never touched."""
    for p in (folder.glob(TMP) if folder else config.BOXES.glob(f"*/{TMP}")):
        p.unlink(missing_ok=True)


def plain(e):
    """An error in words for the page."""
    if isinstance(e, subprocess.TimeoutExpired):
        return "the shoebox command took too long."
    said = {errno.ENOSPC: "the disk is full", errno.EROFS: "the disk can only be read", errno.EACCES: "there's no permission to write there",
            errno.EPERM: "there's no permission to write there"}
    if isinstance(e, OSError) and e.errno:
        return said.get(e.errno, e.strerror) + "."
    return f"{str(e).rstrip('.')}."
