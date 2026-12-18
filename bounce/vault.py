"""Read and (only on an explicit click) write shoeboxes, following the vault's AGENTS.md rules:
boxes are made with the `shoebox` CLI, audio is linked with file:// (never copied), and a drop is one
appended line under "In the box" plus a bumped `updated`. Items are never rewritten, moved or deleted.
"""
import datetime as dt
import os
import re
import subprocess
import urllib.parse
from pathlib import Path

from . import config

LINK_RE = re.compile(r"\]\((file://[^)]+)\)")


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
    d = (config.BOXES / name).resolve()
    if d.parent != config.BOXES.resolve() or not d.is_dir():
        raise FileNotFoundError(name)
    return d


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


def new_box(title, date=None, ableton=()):
    """Make a box with the user's own `shoebox new` (it writes the lid and the LOG.md entry)."""
    cmd = ["/usr/bin/python3", str(config.SHOEBOX_CLI), "new", title]
    if date:
        cmd += ["--date", date.replace("-", "")]
    for a in ableton or ():
        if a:
            cmd += ["--ableton", a]
    env = {**os.environ, "SHOEBOX_VAULT": str(config.VAULT)}
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=30)
    if r.returncode:
        raise RuntimeError(r.stderr or r.stdout)
    lid = Path(r.stdout.strip().splitlines()[-1])
    return read_box(lid.parent)


def _bump_updated(text):
    now = f"{dt.datetime.now():%Y-%m-%d %H:%M}"
    return re.sub(r"(?m)^updated:.*$", f"updated: {now}", text, count=1)


def append_to_section(name, section, line):
    """Append one line at the end of a lid section. Returns False if the line's link is already there."""
    d = box_dir(name)
    lid = d / f"{d.name}.md"
    text = lid.read_text()
    link = LINK_RE.search(line)
    if link and link[1] in text:
        return False
    lines = text.split("\n")
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == f"## {section}")
    except StopIteration:
        lines += ["", f"## {section}"]
        start = len(lines) - 1
    end = next((i for i in range(start + 1, len(lines)) if lines[i].startswith("## ")), len(lines))
    insert = end
    while insert - 1 > start and not lines[insert - 1].strip():
        insert -= 1
    lines.insert(insert, line)
    lid.write_text(_bump_updated("\n".join(lines)))
    return True


def drop_bounce(name, row, why=""):
    """Drop a bounce in a box: a dated line under In the box with a file:// link (audio is never copied)."""
    today = dt.date.today().isoformat()
    why = why or f"bounce from {row.get('date')}"
    line = f"- {today} · [{row['name']}]({file_url(row['path'])}) · {why}"
    return append_to_section(name, "In the box", line)
