"""Checks for requirement 29 (nothing reaches a shoebox unseen, nothing in one is lost), run by verify_backend.py.

    uv run python tools/arch/shoebox_checks.py [name ...]      run them alone (all, or the named sessions)

Sessions: notes (vault.py on notes of its own: every shape of note, another program's edits at the worst moments, a
kill, a full disk), boxes (preview and write through a server), gate (what every changing request must pass), names
(the user's own names in file names). Vaults, names and notes are all invented.
"""
import http.client
import json
import os
import random
import re
import shutil
import signal
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox as sb  # noqa: E402
from library_checks import Api, digest, work_dir  # noqa: E402

ROOT = sb.ROOT
HEAD = "---\ntype: shoebox\nupdated: 2026-01-01 09:00\n---\n"
NOTE = HEAD + "\n# a box\n\n## In the box\n- an old line\n\n## Threads\n- an old thread\n"


def py(code, *args, vault, **kw):
    """Run code with bounce's modules and this vault, in a process of its own."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("BOUNCE_")} | {
        "BOUNCE_VAULT": str(vault), "BOUNCE_DATA": str(Path(vault) / "no-data"), "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.Popen([sys.executable, "-c", code, *map(str, args)], cwd=ROOT, env=env, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, **kw)


def done(p, timeout=120):
    out, err = p.communicate(timeout=timeout)
    if p.returncode:
        raise RuntimeError(err.strip()[-400:])
    return json.loads(out) if out.strip() else None


def make_box(vault, name="20260101 notes", note=NOTE):
    d = vault / "Shoeboxes" / name
    d.mkdir(parents=True)
    lid = d / f"{name}.md"
    lid.write_bytes(note if isinstance(note, bytes) else note.encode())
    return lid


def still(note):
    """A note's bytes without the one thing a write may change in them: what `updated:` says in the front matter."""
    return re.sub(rb"(?m)^updated: [^\r\n]*", b"updated: -", note, count=1)


def temp_files(vault):
    return [p.name for p in Path(vault).rglob("*.tmp")]


# ================================================================ notes

ADD = '''
import json, sys
from bounce import vault
out = vault.add_lines(sys.argv[1], [{"section": s, "line": l} for s, l in json.loads(sys.argv[2])])
print(json.dumps([len(x) for x in out]))
'''

# Another program saves the note in a chosen gap: before the last look at it, or between that look and the swap.
EDITOR = '''
import json, os, sys
from bounce import vault
box, n = sys.argv[1], int(sys.argv[2])
lid = vault.lid_of(box)
real_fsync, real_swap = os.fsync, vault._swap
at = {"gap": None, "k": 0, "hits": 0}
def save(how):
    text = lid.read_bytes() + b"- theirs %d\\n" % at["k"]
    if how == "in place":
        lid.write_bytes(text)
    else:
        (lid.parent / "other").write_bytes(text); os.replace(lid.parent / "other", lid)
    at["gap"], at["hits"] = None, at["hits"] + 1
def fsync(fd):
    real_fsync(fd)
    if at["gap"] == "before the look": save(how)
def swap(a, b):
    if at["gap"] == "before the swap": save(how)
    return real_swap(a, b)
os.fsync, vault._swap, vault.QUIET_S = fsync, swap, 0.001
for k in range(n):
    how = ("in place", "by rename")[k % 2]
    at.update(gap=("before the look", "before the swap")[k // 2 % 2], k=k)
    vault.add_lines(box, [{"section": "In the box", "line": "- ours %d" % k}])
t = lid.read_text().splitlines()
print(json.dumps({"edits": at["hits"], "theirs_lost": sum(t.count("- theirs %d" % k) != 1 for k in range(n)),
                  "ours_lost": sum(t.count("- ours %d" % k) != 1 for k in range(n))}))
'''

# Another program that saves the note every few hundredths of a second, as fast as any person or sync could.
BUSY = '''
import random, sys, time
lid, n, end = sys.argv[1], 0, time.time() + float(sys.argv[2])
while time.time() < end:
    t = open(lid).read()
    n += 1
    open(lid, "w").write(t + f"- theirs {n}\\n")
    time.sleep(random.uniform(0, .06))
print(n)
'''


def notes(R):
    vault = work_dir("notes")
    try:
        _notes(R, vault)
    finally:
        subprocess.run(["chmod", "-R", "u+w", str(vault)])
        shutil.rmtree(vault)


def _notes(R, vault):
    def shapes():
        new = "- a new line"
        # what the note is, and what it must be afterwards (@ stands for the new `updated` time)
        up = HEAD.replace("2026-01-01 09:00", "@")
        cases = {
            "plain": (HEAD + "## In the box\n- old\n\n## Threads\n", up + f"## In the box\n- old\n{new}\n\n## Threads\n"),
            "windows line endings": ((HEAD + "## In the box\n- old\n\n## Threads\n- t\n").replace("\n", "\r\n"),
                                     (up + f"## In the box\n- old\n{new}\n\n## Threads\n- t\n").replace("\n", "\r\n")),
            "no newline at the end": (HEAD + "## In the box\n- old", up + f"## In the box\n- old\n{new}"),
            "no newline at the end, windows": ((HEAD + "## In the box\n- old").replace("\n", "\r\n"), (up + f"## In the box\n- old\n{new}").replace("\n", "\r\n")),
            "no such section": (HEAD + "## Threads\n- t\n\n", up + f"## Threads\n- t\n\n## In the box\n{new}\n\n"),
            "an empty section": (HEAD + "## In the box\n\n\n## Threads\n", up + f"## In the box\n{new}\n\n\n## Threads\n"),
            "no updated line": ("---\ntype: shoebox\n---\n## In the box\n- old\n", f"---\ntype: shoebox\n---\n## In the box\n- old\n{new}\n"),
            "updated only in the text": ("---\ntype: shoebox\n---\n## In the box\nupdated: by hand\n", f"---\ntype: shoebox\n---\n## In the box\nupdated: by hand\n{new}\n"),
            "no front matter": ("## In the box\n- old\nupdated: x\n", f"## In the box\n- old\nupdated: x\n{new}\n"),
            "spaces that mean something": (HEAD + "## In the box\n- old  \n\t\n## Threads\n", up + f"## In the box\n- old  \n{new}\n\t\n## Threads\n"),
            "bytes that aren't text": (HEAD.encode() + b"## In the box\n- caf\xe9 \xff\n", up.encode() + b"## In the box\n- caf\xe9 \xff\n" + new.encode() + b"\n"),
            "only a section": ("## In the box", f"## In the box\n{new}"),
        }
        raw = lambda x: x if isinstance(x, bytes) else x.encode()  # noqa: E731
        wrong = []
        for n, (name, (note, want)) in enumerate(cases.items()):
            lid = make_box(vault, f"2026020{n} shape", note)
            t0 = time.strftime("%Y-%m-%d %H:%M")
            done(py(ADD, lid.stem, json.dumps([["In the box", new]]), vault=vault))
            if lid.read_bytes() not in {raw(want).replace(b"@", t.encode()) for t in (t0, time.strftime("%Y-%m-%d %H:%M"))}:
                wrong.append(name)
        lid = make_box(vault, "20260220 kept")
        lid.chmod(0o640)
        subprocess.run(["xattr", "-w", "com.apple.metadata:_kMDItemUserTags", "Red", str(lid)], check=True)
        os.utime(lid, (1.6e9, 1.6e9))
        kept = lambda: (oct(lid.stat().st_mode), subprocess.run(["xattr", "-p", "com.apple.metadata:_kMDItemUserTags", str(lid)],  # noqa: E731
                                                              capture_output=True, text=True).stdout.strip(), int(lid.stat().st_birthtime))
        was = kept()
        done(py(ADD, lid.stem, json.dumps([["In the box", new]]), vault=vault))
        return not wrong and kept() == was and not temp_files(vault), "the line added, `updated` set, every other byte the same; permissions, " \
            "Finder tag and creation date kept", {"shapes": len(cases), "wrong": wrong, "kept": kept() == was, "temp_files": len(temp_files(vault))}
    R.guard("be:box.note-shapes", "runtime", "vault.add_lines on twelve kinds of note (Windows line endings, no last newline, no such section, no "
            "`updated:`…), compared byte for byte with what's expected", shapes)

    def others():
        lid = make_box(vault, "20260221 edited")
        got = done(py(EDITOR, lid.stem, 400, vault=vault))
        start = NOTE.encode()
        rest = b"\n".join(l for l in still(lid.read_bytes()).split(b"\n") if not re.match(rb"- (ours|theirs) \d+$", l))
        R.measure("m:box.edits", got["edits"], "edits", "another program's saves placed in the two gaps of a write (be:box.edit-in-the-gap)")
        ok = got == {"edits": 400, "theirs_lost": 0, "ours_lost": 0} and rest == still(start) and not temp_files(vault)
        return ok, "400 edits, none lost on either side, the text from before the same", {**got, "older_text_same": rest == still(start)}
    R.guard("be:box.edit-in-the-gap", "runtime", "another program saves the note (in place, or by rename) in the two gaps of every write: before "
            "the last look at it, and between that look and the swap", others)

    def busy():
        lid = make_box(vault, "20260222 busy")
        ed = py(BUSY, lid, 12, vault=vault)
        n = 0
        while ed.poll() is None:
            n += 1
            done(py(ADD, lid.stem, json.dumps([["In the box", f"- ours {n}"]]), vault=vault))
        theirs = int(ed.communicate()[0])
        t = lid.read_text().splitlines()
        lost = [k for k in range(1, theirs + 1) if t.count(f"- theirs {k}") != 1]
        mine = [k for k in range(1, n + 1) if t.count(f"- ours {k}") != 1]
        return not lost and theirs > 100 and n > 20 and not temp_files(vault), "none of the other program's saves lost", {
            "their_saves": theirs, "theirs_lost": len(lost), "our_writes": n, "ours_overwritten_by_them": len(mine)}
    R.guard("be:box.busy-editor", "runtime", "12 s of writes while another process reads and saves the same note every 0 to 60 ms, at moments of its own", busy)

    def killed():
        loop = '''
import sys
from bounce import vault
k = 0
while True:
    vault.add_lines(sys.argv[1], [{"section": "In the box", "line": "- ours %d %s" % (k, "x" * 3000)}])
    k += 1
    print(k, flush=True)
'''
        rnd, broken, left, lines = random.Random(29), 0, 0, 0
        for i in range(40):
            lid = make_box(vault, f"202603{i:02d} killed", NOTE + "- filler\n" * 4000)
            start = lid.read_bytes()
            p = py(loop, lid.stem, vault=vault)
            p.stdout.readline()                       # it's writing now
            time.sleep(rnd.uniform(0, 0.03))
            p.send_signal(signal.SIGKILL)
            p.communicate()
            rows = lid.read_bytes().split(b"\n")
            ours = [l for l in rows if l.startswith(b"- ours ")]
            whole = all(l == b"- ours %d " % k + b"x" * 3000 for k, l in enumerate(ours))
            rest = b"\n".join(l for l in rows if not l.startswith(b"- ours "))
            broken += not (whole and ours and still(rest) == still(start))
            lines += len(ours)
            left += len(temp_files(lid.parent))
        done(py("from bounce import vault; vault.sweep()", vault=vault))      # what the server does when it starts
        R.measure("m:box.kills", 40, "kills", "SIGKILLs in the middle of adding lines (be:box.killed-midway)")
        return not broken and not temp_files(vault), "the note whole every time; nothing left once the app has started again", {
            "kills": 40, "broken_notes": broken, "lines_written": lines, "cut_off_with_a_temp_file": left, "temp_files_after_start": len(temp_files(vault))}
    R.guard("be:box.killed-midway", "runtime", "a process adding lines is killed (SIGKILL) at 40 random moments; the note, then vault.sweep()", killed)

    def disk():
        res, want = {}, {"same_note": True, "temp_files": 0}

        def attempt(name, lid, v, says):
            before = lid.read_bytes()
            p = py('''
import json, sys
from bounce import vault
try:
    vault.add_lines(sys.argv[1], [{"section": "In the box", "line": "- new " + "y" * 60000}]); print(json.dumps("written"))
except Exception as e:
    print(json.dumps(vault.plain(e)))
''', lid.stem, vault=v)
            said = done(p)
            res[name] = {"says": said, "same_note": lid.read_bytes() == before, "temp_files": len(temp_files(lid.parent))}
            return says in said
        a = make_box(vault, "20260501 folder")
        a.parent.chmod(0o555)
        ok = attempt("folder can't be written to", a, vault, "permission")
        a.parent.chmod(0o755)
        b = make_box(vault, "20260502 note")
        b.chmod(0o444)
        ok &= attempt("note can't be written to", b, vault, "permission")
        img, mnt = vault / "small.dmg", vault / "small"
        subprocess.run(["hdiutil", "create", "-quiet", "-size", "1m", "-fs", "HFS+", "-volname", "small", str(img)], check=True)
        hd = lambda *a: subprocess.run(["hdiutil", *a], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # noqa: E731
        hd("attach", str(img), "-nobrowse", "-mountpoint", str(mnt))
        try:
            c = make_box(mnt)
            wrote = done(py(ADD, c.stem, json.dumps([["In the box", "- fits"]]), vault=mnt)) == [1, 0] and b"- fits\n" in c.read_bytes()
            try:
                with open(mnt / "filler", "wb", buffering=0) as f:
                    while f.write(b"x" * 4096):
                        pass
            except OSError:
                pass
            ok &= attempt("disk full", c, mnt, "full")
            hd("detach", str(mnt))
            hd("attach", str(img), "-readonly", "-nobrowse", "-mountpoint", str(mnt))
            ok &= attempt("disk can only be read", mnt / c.relative_to(mnt), mnt, "")
        finally:
            subprocess.run(["hdiutil", "detach", "-force", str(mnt)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        good = ok and wrote and all({k: v[k] for k in want} == want and v["says"] != "written" for v in res.values())
        return good, "refused in words, the note untouched, no temp file; a disk that can't swap two files still works", {**res, "older_disk_works": wrote}
    R.guard("be:box.disk-trouble", "runtime", "a folder and a note without write permission; a real 1 MB disk (HFS+, so no atomic swap) used, then "
            "filled, then mounted read-only", disk)


# ================================================================ boxes: preview and write through a server

def boxes(R):
    work = work_dir("boxes")
    work.rmdir()
    info = sb.prepare(work)
    work = Path(info["work"])
    db = sqlite3.connect(work / "data/archive.sqlite")       # invented files to drop: each links to a path of its own
    db.executemany("INSERT INTO files (id, path, rel, name, stem, ext, date, dates, tokens, type_words, is_stem, missing, codec, size) "
                   "VALUES (?,?,?,?,?,'wav','2026-01-01','[]','[]','[]',0,0,'pcm',1)",
                   [(f"zz{i:08d}", f"/invented/tune {i}.wav", f"tune {i}.wav", f"tune {i}.wav", f"tune {i}") for i in range(1400)])
    db.commit()
    db.close()
    up = sb.start(work)
    try:
        _boxes(R, work, up)
    finally:
        sb.down(work)


def _boxes(R, work, up):
    api, vault = Api(up["port"]), work / "vault"
    lid = vault / "Shoeboxes" / sb.FIXTURE_BOX / f"{sb.FIXTURE_BOX}.md"
    n = iter(range(1400))

    def preview(body=None, **kw):
        return api("POST", "shoeboxes/preview", body or {"do": "drop", "box": sb.FIXTURE_BOX, "file_id": f"zz{next(n):08d}", **kw})

    def write(token):
        return api("POST", "shoeboxes/write", {"token": token})

    def together(jobs):
        """Run these at the same moment; their results."""
        gate, out = threading.Barrier(len(jobs)), [None] * len(jobs)

        def run(i, job):
            gate.wait()
            out[i] = job()
        ts = [threading.Thread(target=run, args=x) for x in enumerate(jobs)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        return out

    def drop():
        before, d = lid.read_bytes(), digest(work / "data")
        st, p = preview(why="two  spaces\nand a line")
        untouched = lid.read_bytes() == before and digest(work / "data") == d
        line = p["writes"][0]["line"]
        w = write(p["token"])
        added = [l for l in lid.read_text().split("\n") if l not in before.decode().split("\n") and not l.startswith("updated:")]
        again, same = preview({"do": "drop", "box": sb.FIXTURE_BOX, "file_id": "zz00000000"}), lid.read_bytes()
        w2 = write(again[1]["token"])
        ok = (st == 200 and untouched and w == (200, {"box": sb.FIXTURE_BOX, "written": [{"section": "In the box", "line": line}], "already": []})
              and added == [line] and line.endswith("· two spaces and a line") and again[1]["writes"][0]["there"] is True
              and w2[1]["written"] == [] and len(w2[1]["already"]) == 1 and lid.read_bytes() == same)
        return ok, "the preview writes nothing; the write adds exactly the line shown; a bounce that's there already isn't written again", {
            "preview_wrote_nothing": untouched, "lines_added": len(added), "is_the_line_shown": added == [line], "repeat": {"there": again[1]["writes"][0]["there"], "written": len(w2[1]["written"])}}
    R.guard("be:box.drop-as-shown", "runtime", "preview and write a drop on the fixture box, twice; the note and data/ around each", drop)

    def crowd():
        before = lid.read_bytes()
        shown, statuses = [], set()
        for _ in range(60):
            ps = [preview()[1] for _ in range(20)]
            shown += [p["writes"][0]["line"] for p in ps]
            statuses |= {s for s, _ in together([lambda p=p: write(p["token"]) for p in ps])}
        rows = lid.read_text().split("\n")
        counts = [rows.count(l) for l in shown]
        R.measure("m:box.writes", len(shown), "writes", "writes to one box in batches sent at the same moment (be:box.no-line-lost)")
        rest = "\n".join(l for l in rows if l not in set(shown)).encode()
        return statuses == {200} and set(counts) == {1} and still(rest) == still(before) and not temp_files(vault), \
            "all 1,200 lines there, once each; the text from before the same", {
                "batches": 60, "writes": len(shown), "missing": counts.count(0), "twice": sum(c > 1 for c in counts),
                "older_text_same": still(rest) == still(before), "statuses": sorted(statuses)}
    R.guard("be:box.no-line-lost", "runtime", "60 batches of 20 writes to one box at the same moment, each from its own preview", crowd)

    def tokens():
        before = lid.read_bytes()
        t = preview()[1]
        once = [s for s, _ in together([lambda: write(t["token"])] * 20)]
        n_lines = lid.read_text().count(t["writes"][0]["line"])
        after = lid.read_bytes()
        other = {"made up": write("not-a-token-anyone-was-given")[0], "none": write(None)[0], "a number": write(7)[0], "used": write(t["token"])[0]}
        late = preview()[1]["token"]
        sb.stop(work)
        (lid.parent / ".mnemosyne-dead.tmp").write_text("left by a crash")
        api.port = sb.start(work)["port"]
        other["from before a restart"], swept = write(late)[0], not temp_files(vault)
        aged = done(py('''
import json
from bounce import shoeboxes as s
s.vault.look = lambda *a: []
f = lambda: [{"id": "a", "name": "a.wav", "path": "/invented/a.wav", "date": "2026-01-01"}]
real = s.time.time
def after(secs, day=0):
    t = s.handle("POST", "shoeboxes/preview", {"do": "drop", "box": "%s", "file_id": "a"}, f)["token"]
    if day: s._plans[t]["day"] -= s.dt.timedelta(days=1)
    s._plans[t]["steps"] = []
    s.time.time = lambda: real() + secs
    r = s.handle("POST", "shoeboxes/write", {"token": t}, f); s.time.time = real
    return r[0] if isinstance(r, tuple) else 200
print(json.dumps({"14 min 50 s": after(890), "15 min 10 s": after(910), "past midnight": after(0, 1)}))
''' % sb.FIXTURE_BOX, vault=vault))
        ok = sorted(once) == [200] + [410] * 19 and n_lines == 1 and set(other.values()) == {410} and aged == {"14 min 50 s": 200, "15 min 10 s": 410, "past midnight": 410} \
            and lid.read_bytes() == after != before and swept
        return ok, "one of 20 writes; 410 for any token that's used, made up, old or from before a restart", {
            "same_token_20_times": {str(s): once.count(s) for s in set(once)}, "lines": n_lines, **other, "by_age": aged, "note_same_after_the_rest": lid.read_bytes() == after,
            "temp_file_gone_after_restart": swept}
    R.guard("be:box.token-once", "runtime", "one token sent 20 times at once; made-up, used and missing tokens; a restart; the clock moved on (in a "
            "process of its own)", tokens)

    fam = next(F for F in api.get("families")["families"] if len(F["rungs"]) >= 2 and F["projects"])
    song = {"do": "adopt", "family": fam["id"], "projects": fam["projects"][:1], "versions": [i for r in fam["rungs"] for i in r["ids"]],
            "stems": fam["loose_stems"][:2], "star": fam["rungs"][0]["main"]}

    def adopted():
        return (next(F for F in api.get("families")["families"] if F["id"] == fam["id"])["adopted"] or {}).get("box")

    def adopt():
        tree, log = digest(vault), (vault / "LOG.md").read_text()
        st, p = preview({**song, "title": "arch: adopted", "date": "2026-02-03"})
        quiet = digest(vault) == tree and adopted() is None
        s2, w = write(p["token"])
        note = vault / "Shoeboxes" / p["box"] / f"{p['box']}.md"
        text = note.read_text()
        added = (vault / "LOG.md").read_text()[len(log):]
        shown_log = [c.split("←  ", 1)[1] for c in p["cli"] if c.startswith("LOG.md")]
        prod = [l for l in text.split("## Production\n")[1].split("\n## ")[0].split("\n") if l.strip()]
        want = [c.split("←  ", 1)[1] for c in p["cli"] if c.startswith("## Production")] + [x["line"] for x in p["writes"]]
        front = all(c.split("  ", 1)[1].split(": ", 1)[1].strip('"') in text.split("---")[1] for c in p["cli"] if c.startswith("frontmatter"))
        changed = {k for k in digest(vault).items() ^ tree.items()}
        ok = (st == s2 == 200 and quiet and prod == want and front and [l for l in added.split("\n") if l.strip()] == shown_log
              and {k for k, _ in changed} == {"LOG.md", str(note.relative_to(vault))} and adopted() == p["box"] and w["already"] == [] and [x for x in w["written"] if "line" in x] ==
              [{"section": x["section"], "line": x["line"]} for x in p["writes"]])
        s3, p3 = preview({**song, "title": "arch: adopted", "date": "2026-02-03"})
        return ok and p3["exists"] and p3["box"] == p["box"] + " 2", "the note, the project lines and the log entry are what was shown, and nothing else in the vault changed", {
            "preview_wrote_nothing": quiet, "lines_shown": len(want), "lines_written": len(prod), "log_lines_shown": len(shown_log), "files_changed": len({k for k, _ in changed}),
            "same": prod == want, "remembered": adopted() == p["box"], "name_taken_next_time": p3["exists"]}
    R.guard("be:box.adopt-as-shown", "runtime", "preview and write an adopt (real `shoebox` command, one Ableton project); the new note, LOG.md and the "
            "whole vault compared with the preview", adopt)

    def partway():
        res = {}
        name = lambda x: x.get("what") or x["line"]  # noqa: E731
        for how in ("box", "half", "lines", "record"):
            st, p = preview({**song, "projects": [], "title": f"arch fails {how}", "date": "2026-02-04"})
            (work / "data").chmod(0o555) if how == "record" else (work / "shoebox-fail").write_text(how)
            s2, w = write(p["token"])
            (work / "data").chmod(0o755)
            (work / "shoebox-fail").unlink(missing_ok=True)
            d = vault / "Shoeboxes" / p["box"]
            note = (d / f"{d.name}.md").read_text() if d.exists() else None
            real = {"box": d.exists(), "log": p["box"] in (vault / "LOG.md").read_text(), "lines": sum(x["line"] in (note or "") for x in p["writes"]),
                    "record": adopted() == p["box"]}
            said = [name(x) for x in w["written"]]
            claims = {"box": any(x.startswith("the box ") for x in said), "log": any("LOG.md" in x for x in said),
                      "lines": sum(x["line"] in said for x in p["writes"]), "record": any(x.startswith("the app's record") for x in said)}
            total = len(p["writes"]) + 3 + (fam["title"] != f"arch fails {how}")
            res[how] = {"status": s2, "true": real == claims, "written": len(said), "not_written": len(w["not_written"]), "adds_up": len(said) + len(w["not_written"]) == total,
                        "says": w["error"]}
            if d.exists():
                d.chmod(0o755)
        counts = {k: v["written"] for k, v in res.items()}
        ok = all(v["status"] == 500 and v["true"] and v["adds_up"] for v in res.values()) and counts == {"box": 0, "half": 2, "lines": 2, "record": 2 + len(p["writes"])} \
            and not temp_files(vault)
        return ok, "what it says was written is what's there, and the rest is named as not written", res
    R.guard("be:box.adopt-partway", "runtime", "an adopt made to fail before the box, halfway through making it, at its lines and at the app's record; "
            "`written` compared with the vault and decisions.json", partway)

    def moved():
        a = preview({**song, "title": "arch moved", "date": "2026-02-05"})[1]
        (vault / "Shoeboxes" / a["box"]).mkdir()
        tree = digest(vault)
        appeared = write(a["token"])
        b = preview({"do": "drop", "box": sb.FIXTURE_BOX, "file_id": "zz00001399"})[1]
        away = lid.parent.rename(work / "away")
        went = write(b["token"])
        away.rename(lid.parent)
        same = digest(vault) == tree
        return (appeared[0], went[0]) == (409, 409) and "other_library" not in appeared[1] and same, "409 both times, nothing written", {
            "box_appeared": appeared[0], "box_went_away": went[0], "vault_same": same}
    R.guard("be:box.changed-since", "runtime", "a box of that name made after an adopt preview; the box moved away after a drop preview", moved)


# ================================================================ gate: what every changing request must pass

def gate(R):
    work = work_dir("gate")
    work.rmdir()
    info = sb.prepare(work)
    work = Path(info["work"])
    up = sb.start(work)
    try:
        _gate(R, work, up)
    finally:
        sb.down(work)


def _gate(R, work, up):
    port, api = up["port"], Api(up["port"])
    own = {"Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"}
    methods = done(py("import json; from bounce import server; print(json.dumps(server.METHODS))", vault=work / "vault"))
    fid = api.get("files")[0]["id"]
    path = lambda p: p.replace("*", fid)  # noqa: E731
    changing = [(m, path(p)) for p, ms in methods.items() for m in ms.split() if m != "GET"]
    # a body each route takes without doing anything lasting, or refuses on its own terms
    gentle = {"library/choose": {}, "decide": {"pairs": [], "verdict": "confirm"}, "star": {"family": []}, "title": {"family": "none", "title": ""}, "split": {},
              "state": {"islands": [], "searches": []}, "rules/delete": {"id": "none"}, "library/open": {"folder": "/no/such"}}
    world = lambda: (digest(work / "vault"), digest(work / "data"), (work / "open.log").read_text(), (work / "choose.log").read_text())  # noqa: E731

    def foreign():
        before, bad = world(), []
        wrong = {"other site": ({"Origin": "https://example.com"}, 403), "no origin of its own": ({"Origin": "null"}, 403), "other host": ({"Host": f"example.com:{port}"}, 403),
                 "other port": ({"Origin": "http://localhost:1"}, 403), "plain text": ({"Content-Type": "text/plain"}, 415),
                 "a form": ({"Content-Type": "application/x-www-form-urlencoded"}, 415), "no type": ({"Content-Type": ""}, 415)}
        for m, p in changing:
            for why, (h, want) in wrong.items():
                got = api(m, p, gentle.get(p, {"x": 1}) or {"x": 1}, headers={**own, **h})[0]
                if got != want:
                    bad.append(f"{m} {p} {why}: {got}")
        deletes = {api("DELETE", p, {"x": 1}, headers={**own, "Origin": "https://example.com"})[0] for p in ("files", "state", "shoeboxes/write")}
        same = world() == before
        R.measure("m:gate.routes", len(changing), "routes", "routes with a POST or PUT in server.METHODS")
        return not bad and same and deletes == {403}, "403 or 415 every time; nothing in the vault or data/ changed, nothing opened", {
            "routes": len(changing), "ways": len(wrong), "let_through": bad, "nothing_changed": same}
    R.guard("be:gate.foreign", "runtime", "every route that changes something, from another site, host or port, and with a body that isn't JSON", foreign)

    def ours():
        got = {f"{m} {p}": api(m, p, gentle.get(p, {"x": 1}), headers=own)[0] for m, p in changing}
        bare = api("POST", "library/check", {"folder": "/no/such"})[0]            # curl on this Mac: no Origin at all
        refused = {k: v for k, v in got.items() if v in (403, 405, 415) or v == 500}
        return not refused and bare == 200, "none refused at the gate, none crashes", {"routes": len(got), "refused": refused, "without_an_origin": bare}
    R.guard("be:gate.own-page", "runtime", "the same routes as the page sends them (its own Host and Origin, JSON)", ours)

    def only():
        # what each path should answer: the model, written by hand, so that loosening the server's own table shows here
        ids = [x["id"] for x in json.loads((ROOT / "docs/architecture/model/backend.json").read_text())["nodes"] if x["id"].startswith("api:")]
        should = {}
        for i in ids:
            m, p = i[4:].split(" ")
            should.setdefault(p.removeprefix("/api/").replace("<id>", "*"), set()).add(m)
        before, bad, n = world(), [], 0
        for p, ms in should.items():
            for m in {"GET", "POST", "PUT", "DELETE"} - ms:
                n += 1
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
                c.request(m, f"/api/{path(p)}", headers=own)
                r = c.getresponse()
                r.read()
                if r.status != 405 or set(r.headers["Allow"].split(", ")) != ms:
                    bad.append(f"{m} {p}: {r.status}")
                c.close()
        odd = {p: api("GET", p)[0] for p in ("audio", "files/a/b", "nope", "shoeboxes/new", "shoeboxes/x/drop", "adopted")}
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        c.request("POST", "/index.html", body=b"{}", headers={**own, "Content-Type": "application/json"})
        page = c.getresponse().status
        c.close()
        return not bad and set(odd.values()) == {404} and page == 405 and world() == before and set(should) == set(methods), "405 with the methods it does answer; 404 for a path that isn't one", {
            "tried": n, "wrong": bad, "not_routes": odd, "post_to_the_page": page}
    R.guard("be:gate.methods", "runtime", "every route in the model with every method it doesn't have there; paths that aren't routes", only)

    def bodies():
        inner = b"GET /api/search/status HTTP/1.1\r\nHost: x\r\n\r\n"
        h = f"Host: localhost:{port}\r\n"

        def ask(first, extra=""):
            """One request whose body is itself a request, then an honest one: the statuses that come back."""
            s = socket.create_connection(("127.0.0.1", port), timeout=3)
            s.sendall(f"{first} HTTP/1.1\r\n{h}{extra}Content-Length: {len(inner)}\r\n\r\n".encode() + inner + f"GET /api/rules HTTP/1.1\r\n{h}Connection: close\r\n\r\n".encode())
            got = b""
            try:
                while chunk := s.recv(65536):
                    got += chunk
            except OSError:
                pass
            return [int(c) for c in re.findall(rb"HTTP/1\.1 (\d{3}) ", got)], b'"rules"' in got
        asks = {"a read": ("GET /api/map", "", 200), "a read that isn't there": ("GET /api/nope", "", 404), "the wrong method": ("POST /api/files", "Content-Type: application/json\r\n", 400),
                "another site": ("POST /api/decide", "Origin: https://example.com\r\n", 403), "not JSON": ("POST /api/decide", "", 415), "the page": ("GET /", "", 200)}
        got = {k: ask(f, e) for k, (f, e, _) in asks.items()}
        s = socket.create_connection(("127.0.0.1", port), timeout=3)
        s.sendall(f"POST /api/decide HTTP/1.1\r\n{h}Transfer-Encoding: chunked\r\n\r\n5\r\nhello\r\n0\r\n\r\n".encode() + inner)
        chunked = b""
        while chunk := s.recv(65536):
            chunked += chunk
        ok = all(got[k] == ([want, 200], True) for k, (_, _, want) in asks.items()) and chunked.count(b"HTTP/1.1 ") == 1 and b" 400 " in chunked[:20]
        return ok, "one answer per request, the next one answered properly; a body of unknown length ends the connection", {
            **{k: v[0] for k, v in got.items()}, "unknown_length": chunked.count(b"HTTP/1.1 ")}
    R.guard("be:gate.body-read", "runtime", "raw sockets: six requests whose body is the text of another request, each followed by an honest one", bodies)

    def boxes_():
        names = {"outside": "..", "further out": "../..", "not there": "no such box", "a path": f"{sb.FIXTURE_BOX}/../..", "nothing": "", "a null": "a\x00b", "not text": 5}
        f = {k: api("POST", "shoeboxes/preview", {"do": "drop", "box": v, "file_id": fid}) for k, v in names.items()}
        g = {k: api("GET", "vault-file?box=" + urllib.parse.quote(str(v)) + "&file=cover.png") for k, v in names.items()}
        ok = all(s == 404 and r["error"].startswith("There's no box called") for s, r in [*f.values(), *g.values()])
        return ok, "404, in words", {"preview": {k: s for k, (s, _) in f.items()}, "vault_file": {k: s for k, (s, _) in g.items()}}
    R.guard("be:gate.box-names", "runtime", "seven box names that aren't boxes, to shoeboxes/preview and vault-file", boxes_)


# ================================================================ names

def names(R):
    tree = Path(tempfile.mkdtemp(prefix="mnemosyne-names-", dir=os.environ.get("TMPDIR")))
    try:
        def own():
            stems = ["20240301_zelkova_lantern_v2", "Zelkova - quiet harbour 120bpm", "zelkova", "lantern zelkovas_Dminor", "20240301_lantern_v2"]
            code = "import json, sys; from bounce import names, families; print(json.dumps([[names.parse(s) for s in json.loads(sys.argv[1])], 'zelkova' in families.GENERIC]))"

            def parse(settings, stems=stems):
                (tree / "no-data").mkdir(exist_ok=True)
                (tree / "no-data/settings.json").write_text(json.dumps(settings))
                return done(py(code, json.dumps(stems), vault=tree))
            (a, ga), (b, gb) = parse({"own_names": ["Zelkova"]}), parse({})
            # with the name in the list, the files read as if the name weren't in them
            bare = parse({}, ["20240301_lantern_v2", "quiet harbour 120bpm"])[0]
            same = [{k: x[k] for k in ("title", "tokens", "idea_key", "date", "bpm")} == {k: y[k] for k in ("title", "tokens", "idea_key", "date", "bpm")} for x, y in zip(a, bare)]
            ok = all(same) and a[3]["tokens"] == b[3]["tokens"] == ["lantern", "zelkovas"] and b[0]["tokens"] == ["zelkova", "lantern"] and a[4] == b[4] and ga and not gb
            return ok, "the name is skipped as a whole word only when it's in the list", {
                "read_as_if_not_there": same, "only_whole_words": a[3]["tokens"] == b[3]["tokens"], "without_the_list": b[0]["tokens"]}
        R.guard("be:names.own-names", "runtime", "names.parse on five invented file names, with an invented name in settings.json's own_names and without", own)
    finally:
        shutil.rmtree(tree)


SESSIONS = {"notes": notes, "boxes": boxes, "gate": gate, "names": names}


def run(R, which=SESSIONS):
    for n in which:
        SESSIONS[n](R)


if __name__ == "__main__":
    import verify_backend
    t = time.time()
    for name in sys.argv[1:] or SESSIONS:
        SESSIONS[name](verify_backend.R)
        print(f"-- {name}: {time.time() - t:.0f}s so far", file=sys.stderr)
    bad = [c for c in verify_backend.R.checks if not c["ok"]]
    for c in bad:
        print(json.dumps(c, indent=1, default=str))
    sys.exit(1 if bad else 0)
