"""Checks for choosing an audio folder (bounce/library.py), run by verify_backend.py in sandboxes of their own.

    uv run python tools/arch/library_checks.py [name ...]      run them alone (all, or the named sessions)

Sessions: stems (scan's rule for folders of stems), first (no data at all, small synthetic folders, cancelling,
restarting), without (no weights, no ffmpeg, no folder, a busy port), archive (a copy of data/: switch away and back).
Everything is synthetic except the archive copy, whose files are only ever named by count or hash.
"""
import hashlib
import http.client
import json
import os
import shutil
import signal
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sandbox as sb  # noqa: E402

ROOT = sb.ROOT


class Api:
    def __init__(self, port):
        self.port = port

    def raw(self, method, path, body=None, headers=None, timeout=60):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        h = dict(headers or {})
        data = json.dumps(body).encode() if body is not None else None
        if data:
            h.setdefault("Content-Type", "application/json")
        try:
            c.request(method, "/api/" + path, body=data, headers=h)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def __call__(self, method, path, body=None, **kw):
        st, raw = self.raw(method, path, body, **kw)
        return st, json.loads(raw)

    def get(self, path):
        return self("GET", path)[1]

    def open(self, folder, until=lambda lib: False, limit=180):
        """POST library/open and poll as the page does. Returns (status, the last GET library, polls that failed, jobs seen)."""
        st, r = self("POST", "library/open", {"folder": str(folder)})
        seen, failed, lib = [], 0, None
        if st != 202:
            return st, r, 0, []
        end = time.time() + limit
        while time.time() < end:
            try:
                lib = self.get("library")
            except (OSError, http.client.HTTPException):
                failed += 1
                time.sleep(0.05)
                continue
            job = lib["job"]
            if job and (not seen or seen[-1] != job):
                seen.append(job)
            if job is None or job["state"] in ("failed", "cancelled") or until(lib):
                break
            time.sleep(0.1)
        return st, lib, failed, seen


def digest(root, skip=()):
    out = {}
    for d, _, fs in os.walk(root):
        for f in fs:
            p = os.path.join(d, f)
            rel = os.path.relpath(p, root)
            if rel not in skip:
                out[rel] = hashlib.sha256(Path(p).read_bytes()).hexdigest()
    return out


def songs(families):
    """/api/families without what may change between two identical calls: its timing, and the order of links."""
    fam = json.loads(json.dumps(families))
    fam.pop("ms")
    for F in fam["families"]:
        for k in ("links", "maybe"):
            F[k].sort(key=lambda x: json.dumps(x, sort_keys=True))
    return fam


def kids(pid):
    return [(p, cmd) for p, pp, _, cmd in sb.ps_table() if pp == pid]


def job_processes(data):
    """Step processes (and their pool workers and ffmpegs) working on this data folder, whoever their parent is now:
    told from another sandbox's by BOUNCE_DATA in their environment."""
    out = subprocess.run(["ps", "-A", "-E", "-ww", "-o", "pid=,command="], capture_output=True, text=True).stdout
    return [l.split()[0] for l in out.splitlines() if f"BOUNCE_DATA={data}" in l and "BOUNCE_LIBRARY=" in l]


def work_dir(name):
    return Path(tempfile.mkdtemp(prefix=f"mnemosyne-{name}-", dir=os.environ.get("TMPDIR"))).resolve()


# ================================================================ stems

def stems(R):
    tree = work_dir("stems")
    audio, data = tree / "audio", tree / "data"
    # folder: (files, seconds each or a list, is it stems, as which group)
    part = ["drums", "bass", "pad keys", "vocals"]
    cases = {
        "by year": {f"{y}/{y}0{m}01_tune{m}{y}.wav": (2 + m / 3 + y % 10, None) for y in (2023, 2024) for m in (1, 2, 3)},
        "album": {f"An Album/0{i} {t}.wav": (2 + i / 2, None) for i, t in enumerate(["Opening", "Piano Song", "Bass Line", "Closing"], 1)},
        "classical album": {f"Suite/Suite No 1_ {t}.wav": (2 + i / 2, None) for i, t in enumerate(["Allegro", "Adagio", "Presto"])},
        "nested by year": {f"more/2022/summer/2022070{i}_beach{'abc'[i - 1]}.wav": (2 + i / 2, None) for i in (1, 2, 3)},
        "versions, same length": {f"versions/skyline{v}.wav": (3, None) for v in (" v1", " v2", " final")},
        "versions without a part, same length": {f"bounces/harbour{v}.wav": (3, None) for v in ("", " no drums", " no bass")},
        "mp3/wav pair": {"pair/lantern.wav": (3, None), "pair/lantern.flac": (3, None)},
        "in the folder itself": {"20260101_alone.wav": (2, None)},
        "stems: Song_ track": {f"20250101_glass bounce/20250101_glass_ {t}.wav": (3, "20250101_glass bounce") for t in part},
        "stems: named stems, different lengths": {f"meadow stems/{t}.wav": (2 + i / 2, "meadow stems") for i, t in enumerate(part)},
        "stems: parts of one length": {f"orchard/orchard {t}.wav": (3, "orchard") for t in part},
        "stems: numbered parts": {f"canyon/canyon {t}.wav": (3, "canyon") for t in ("01 drums", "02 bass", "03 vox 1", "04 vox 2")},
        "versions of an instrumental, same length": {f"piano ideas/piano idea {v}.wav": (3, None) for v in ("1", "2", "v3")},
        "stems inside a year": {f"2025/river stems/{t}.wav": (3, "2025/river stems") for t in part},
        "stems: one folder of them per song": {f"Stems/{s}/{t}.wav": (n, f"Stems/{s}") for s, n in (("fern", 2), ("moss", 3)) for t in part[:2]},
        "a name that only contains the letters": {f"system tests/blip{'ab'[i]}.wav": (2 + i, None) for i in (0, 1)},
    }
    try:
        n = 0
        for files in cases.values():
            for rel, (secs, _) in files.items():
                n += 1
                if rel.endswith(".flac"):
                    subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio / rel).replace(".flac", ".wav"), str(audio / rel)], check=True)
                else:
                    sb.write_wav(audio / rel, n, secs, 8000)
        env = {k: v for k, v in os.environ.items() if not k.startswith("BOUNCE_")} | {
            "BOUNCE_DATA": str(data), "BOUNCE_AUDIO_ROOT": str(audio), "BOUNCE_ABLETON_ROOT": str(tree / "none"), "PYTHONDONTWRITEBYTECODE": "1"}
        p = subprocess.run([sys.executable, "-m", "bounce.scan"], cwd=ROOT, env=env, capture_output=True, text=True)
        db = next(data.rglob("archive.sqlite"))
        rows = {r[0]: (r[1], r[2]) for r in sqlite3.connect(db).execute("SELECT rel, is_stem, stem_group FROM files")}
        wrong = sorted(c for c, files in cases.items() if any(rows.get(rel) != (int(g is not None), g) for rel, (_, g) in files.items()))
        R.check("be:lib.stem-folders", p.returncode == 0 and len(rows) == n and not wrong, "runtime",
                "bounce.scan on a synthetic tree: folders by year, an album, nested folders, versions and pairs of one length, "
                "and several kinds of stems folder; is_stem and stem_group of every file", [], {"kinds": len(cases), "files": len(rows), "wrong": wrong})
    finally:
        shutil.rmtree(tree)


# ================================================================ a first run, small folders

def first(R):
    work = work_dir("first")
    work.rmdir()
    info = sb.up(work, fresh=True)
    try:
        _first(R, info, Path(info["work"]))
    finally:
        sb.down(work)


def _first(R, info, work):
    api, pid, audio, data = Api(info["port"]), info["pid"], work / "audio", work / "data"
    before = digest(audio)
    get = api.get

    def first_run():
        lib = get("library")
        empty = {"files": get("files") == [], "families": get("families")["families"] == [], "queue": get("queue") == {"items": []},
                 "rules": get("rules") == {"rules": []}, "state": get("state") is None, "map": get("map")["clap"] is None,
                 "search/status": get("search/status")["embeddings"] is None}
        writes = {p: api(m, p, b)[0] for m, p, b in (("PUT", "state", {"islands": []}), ("POST", "decide", {"pairs": [["a", "b"]], "verdict": "confirm"}),
                                                      ("POST", "search", {"q": "x"}))}
        lone = {p: api("GET", p)[0] for p in ("files/0000000000", "audio/0000000000", "peaks/0000000000")}
        ok = (lib["folder"] is None and lib["libraries"] == [] and lib["job"] is None and all(empty.values())
              and set(writes.values()) == {409} and set(lone.values()) == {404} and list(data.iterdir()) == [])
        return ok, "no folder, empty answers, writes refused, nothing written to data/", {
            "folder": lib["folder"], "empty": empty, "writes": writes, "one_file": lone, "in_data": len(list(data.iterdir()))}
    R.guard("be:lib.first-run", "runtime", "a server with an empty data folder: every GET, three writes, the data folder after", first_run)

    def refuses():
        (work / "afile.wav").write_bytes(b"x")
        (data / "inside").mkdir()
        sb.write_wav(data / "inside/a.wav", 1)
        asks = {"missing": audio / "nope", "empty": audio / "empty", "inside data/": data / "inside", "holds data/": work, "a file": work / "afile.wav",
                "relative": "audio/one", "nothing": "  ", "not text": 5, "~nobody": "~nobody-here/x", "null byte": "/tmp/\x00x"}
        said = {k: api("POST", "library/check", {"folder": v if isinstance(v, int) else str(v)})[1] for k, v in asks.items()}
        opened = {k: api("POST", "library/open", {"folder": str(v)})[0] for k, v in asks.items()}
        shutil.rmtree(data / "inside")
        good = {k: api("POST", "library/check", {"folder": v})[1] for k, v in {
            "plain": f"{audio}/three", "quoted": f"  '{audio}/three/' ", "double": f'"{audio}/three"', "up": f"{audio}/one/../three",
            "letter case": f"{audio}/THREE"}.items()}
        ok = (all(v["ok"] is False and v["error"].endswith(".") and "Error" not in v["error"] for v in said.values())
              and set(opened.values()) == {400} and all(v.get("files") == 3 for v in good.values()) and not (data / "settings.json").exists())
        return ok, "a plain sentence for each, 400 from open, nothing saved; spaces, quotes and .. are fine", {
            "refused": {k: v["error"].replace(str(work), "<work>") for k, v in said.items() if not v["ok"]}, "open": sorted(set(opened.values())),
            "accepted": sorted(k for k, v in good.items() if v["ok"])}
    R.guard("be:lib.refuses", "runtime", "POST library/check and library/open with ten folders that can't be used, and five ways to write a good one", refuses)

    def local_only():
        port, f = info["port"], {"folder": str(audio / "one")}
        hosts = {"localhost": (f"localhost:{port}", None, 200), "127.0.0.1": (f"127.0.0.1:{port}", None, 200),
                 "own page": (f"localhost:{port}", f"http://localhost:{port}", 200), "other host": (f"example.com:{port}", None, 403),
                 "other port": ("localhost:1", None, 403), "other site": (f"localhost:{port}", "https://example.com", 403),
                 "other local app": (f"localhost:{port}", "http://localhost:3000", 403), "null origin": (f"localhost:{port}", "null", 403)}
        got = {k: api("POST", "library/check", f, headers={"Host": h, **({"Origin": o} if o else {})})[0] for k, (h, o, _) in hosts.items()}
        rest = {p: api("POST", f"library/{p}", f, headers={"Origin": "https://example.com"})[0] for p in ("choose", "open", "cancel")}
        ok = all(got[k] == want for k, (_, _, want) in hosts.items()) and set(rest.values()) == {403} and get("library")["job"] is None
        return ok, "200 for this server's own Host and Origin, 403 for any other", {"check": got, "from_another_site": rest}
    R.guard("be:lib.local-only", "runtime", "POST library/check with eight Host and Origin pairs; choose, open and cancel from another site", local_only)

    def choose():
        pick, hold, log = work / "choose.txt", work / "choose-wait", work / "choose.log"
        cancelled = api("POST", "library/choose", {})
        pick.write_text(f"{audio}/two/\n")
        chosen = api("POST", "library/choose", {})
        out = {}

        def ask(name):
            out[name] = api("POST", "library/choose", {})
        hold.write_text("")
        a = threading.Thread(target=ask, args=("first",))
        a.start()
        time.sleep(0.6)
        b = threading.Thread(target=ask, args=("second",))
        b.start()
        a.join(10)
        one_left = len([c for _, c in kids(pid) if "osascript" in c])
        api("POST", "library/cancel", {})
        b.join(10)
        hold.unlink()
        left = len([c for _, c in kids(pid) if "osascript" in c])
        want = (200, {"cancelled": True})
        ok = (cancelled == want and chosen == (200, {"folder": f"{audio}/two"}) and out == {"first": want, "second": want}
              and one_left == 1 and left == 0 and len(log.read_text().split()) == 4)
        return ok, "the folder picked, or cancelled; a second window closes the first; cancel closes it", {
            "window_cancelled": cancelled[1], "picked": chosen[1] == {"folder": f"{audio}/two"}, "first_when_second_opens": out.get("first"),
            "windows_open_then": one_left, "after_cancel": out.get("second"), "windows_left": left}
    R.guard("be:lib.choose", "runtime", "POST library/choose with a stub osascript first on PATH (no window ever opens)", choose)

    def cancel_retry():
        res = {}
        for step in (2, 4):
            st, lib, _, seen = api.open(audio / "five", until=lambda l: l["job"]["step"] >= step)
            during = job_processes(data)
            t0 = time.time()
            api("POST", "library/cancel", {})
            lib = get("library")
            res[f"step {step}"] = {"state": lib["job"]["state"], "folder": lib["folder"], "listed": len(lib["libraries"]), "seconds": round(time.time() - t0, 1),
                                   "processes_before": len(during), "processes_left": len(job_processes(data)) + len(kids(pid))}
        api("POST", "library/cancel", {})
        dismissed = get("library")["job"] is None
        gate, two = threading.Barrier(2), []

        def ask(f):
            gate.wait()
            two.append(api("POST", "library/open", {"folder": str(audio / f)}))
        ts = [threading.Thread(target=ask, args=(f,)) for f in ("five", "five")]
        [t.start() for t in ts]
        [t.join() for t in ts]
        end = time.time() + 120
        while time.time() < end:
            try:
                lib = get("library")
                if not lib["job"] or lib["job"]["state"] == "failed":
                    break
            except OSError:
                pass
            time.sleep(0.2)
        good = all(v["state"] == "cancelled" and v["folder"] is None and v["listed"] == 0 and v["processes_before"] and v["processes_left"] == 0 for v in res.values())
        codes = sorted(s for s, _ in two)
        ok = good and dismissed and codes == [202, 409] and lib["name"] == "five" and lib["files"] == 5 and len(get("map")["clap"]) == 5
        return ok, "cancelled both times with nothing left running; then, of two opens at once, one runs and finishes", {
            **res, "dismissed": dismissed, "two_at_once": codes, "then": {"name": lib["name"], "files": lib["files"], "on_the_map": len(get("map")["clap"] or {})}}
    R.guard("be:lib.cancel-retry", "runtime", "open a 5-file folder, cancel at step 2 and again at step 4; processes after; then two opens "
            "at the same moment", cancel_retry)

    def small():
        res, polls = {}, []
        for name, n in (("one", 1), ("two", 2), ("three", 3), ("five", 5)):
            st, lib, failed, _ = api.open(audio / name)
            polls.append(failed)
            raw = api.raw("GET", "map")[1].decode()
            m, fs, fam = json.loads(raw)["clap"], get("files"), get("families")
            near = [len(json.loads(raw)["neighbors"][i]) for i in m]
            inside = all(0 <= v <= 1 for xy in m.values() for v in xy) and all(0 <= f["map_x"] <= 1 and 0 <= f["map_y"] <= 1 for f in fs)
            spots = len({tuple(v) for v in m.values()})
            res[name] = {"files": len(fs), "on_the_map": len(m), "apart": spots, "inside_0_1": inside, "neighbours": near and max(near),
                         "mapped_files": len(fam["file_family"]), "NaN": "NaN" in raw, "ok": lib["name"] == name and st == 202}
        s, r = api("POST", "search", {"q": "zq small folder bells"})
        ok = all(v["ok"] and v["files"] == v["on_the_map"] == v["apart"] == v["mapped_files"] == n and v["inside_0_1"] and not v["NaN"] and v["neighbours"] == n - 1
                 for (k, v), n in zip(res.items(), (1, 2, 3, 5))) and s == 200 and len(r["results"]) == 5
        return ok, "every file indexed, apart on both maps, with the others as neighbours; search answers", {**res, "search": s}
    R.guard("be:lib.small-folders", "runtime", "open folders of 1, 2, 3 and 5 synthetic files; files, map and families after each; one search", small)

    def restart_helper():
        before_lib = get("library")
        api("PUT", "state", {"islands": [], "searches": [], "mark": "five"})
        helper = [p for p, c in kids(pid) if "clap_helper" in c]
        old_id = next(l["id"] for l in before_lib["libraries"] if l["current"])
        st, lib, failed, seen = api.open(audio / "bad")
        left = [c for p, c in kids(pid)]
        new_id = next(l["id"] for l in lib["libraries"] if l["current"])
        # a page still showing the folder from before
        late = api("PUT", "state", {"islands": ["five's"]}, headers={"X-Mnemosyne-Library": old_id})
        late2 = api("POST", "decide", {"pairs": [["a", "b"]], "verdict": "confirm"}, headers={"X-Mnemosyne-Library": old_id})
        now = api("PUT", "state", {"islands": [], "mark": "bad"}, headers={"X-Mnemosyne-Library": new_id})
        files = {i: json.loads((data / f"libraries/{i}/state.json").read_text()).get("mark") for i in (old_id, new_id)}
        R.check("be:lib.restart", len(helper) == 1 and not sb.alive(helper[0]) and sb.alive(pid) and not left and lib["name"] == "bad"
                and [j["step"] for j in seen] == sorted(j["step"] for j in seen) and seen[-1]["step"] == 4, "runtime",
                "open another folder while the CLAP helper is running: the helper's pid, the server's pid and its children after",
                "helper gone, same server process, no children", {"helper_before": len(helper), "helper_alive_after": bool(helper) and sb.alive(helper[0]),
                                                                  "server_same_pid": sb.alive(pid), "children_after": len(left), "polls_that_failed": failed})
        ok = late[0] == late2[0] == 409 and late[1].get("other_library") is True and now[0] == 200 and files == {old_id: "five", new_id: "bad"} \
            and not (data / f"libraries/{new_id}/decisions.json").exists()
        return ok, "409 with other_library, nothing written; each folder keeps its own state", {
            "late_state": late[0], "late_decide": late2[0], "other_library": late[1].get("other_library"), "own_id": now[0], "each_kept_its_own": files == {old_id: "five", new_id: "bad"}}
    R.guard("be:lib.other-library", "runtime", "after a switch, PUT state and POST decide naming the folder from before (X-Mnemosyne-Library)", restart_helper)

    def unreadable():
        lib, fs, m, fam = get("library"), get("files"), get("map")["clap"], get("families")["file_family"]
        ok = lib["files"] == len(fs) == len(m) == len(fam) == 2 and lib["notes"] == ["1 file couldn't be read as audio and is left out."]
        return ok, "the job finishes; the file is left out of files, songs and map, and a note says so", {
            "files": len(fs), "on_the_map": len(m), "in_songs": len(fam), "notes": lib["notes"]}
    R.guard("be:lib.unreadable-file", "runtime", "a folder of two sounds and one .wav that isn't audio", unreadable)

    def keeps_writes():
        api.open(audio / "five")
        five = next(l["id"] for l in get("library")["libraries"] if l["current"])
        ok_n, codes, stop = [0], set(), threading.Event()

        def write():
            n = 0
            while not stop.is_set():
                n += 1
                try:
                    st, _ = api("PUT", "state", {"islands": [], "n": n}, headers={"X-Mnemosyne-Library": five}, timeout=10)
                    codes.add(st)
                    if st == 200:
                        ok_n[0] = n
                except (OSError, http.client.HTTPException, ValueError):
                    codes.add("no answer")
        t = threading.Thread(target=write)
        t.start()
        _, lib, _, _ = api.open(audio / "three")
        time.sleep(0.5)
        stop.set()
        t.join()
        saved = json.loads((data / f"libraries/{five}/state.json").read_text())["n"]
        other = next(l["id"] for l in lib["libraries"] if l["current"])
        ok = saved in (ok_n[0], ok_n[0] + 1) and ok_n[0] > 50 and 409 in codes and not (data / f"libraries/{other}/state.json").exists()
        return ok, "the last save answered 200 is the one in the old folder's file; none reaches the new one", {
            "saves_answered_200": ok_n[0], "last_saved": saved, "answers": sorted(map(str, codes))}
    R.guard("be:lib.switch-keeps-writes", "runtime", "PUT state without a pause while the server switches folder and starts again", keeps_writes)

    def fails():
        before_, gone = get("library"), work / "other-gone"
        moved = []

        def pull(lib):
            if lib["job"] and lib["job"]["step"] >= 2 and not moved:
                (audio / "other").rename(gone)       # as if the drive were unplugged midway
                moved.append(True)
            return False
        st, lib, _, _ = api.open(audio / "other", until=pull)
        gone.rename(audio / "other")
        job, left = lib["job"], len(job_processes(data))
        api("POST", "library/cancel", {})
        after = get("library")
        ok = job["state"] == "failed" and job["error"].endswith("went away before it was ready.") and not left and after["job"] is None \
            and (after["folder"], after["files"]) == (before_["folder"], before_["files"]) and len(after["libraries"]) == len(before_["libraries"])
        return ok, "failed, with a sentence; the folder in use stays, and the job can be dismissed", {
            "state": job["state"], "error": (job["error"] or "").replace(str(work), "<work>"), "processes_left": left,
            "folder_in_use_same": after["folder"] == before_["folder"], "dismissed": after["job"] is None}
    R.guard("be:lib.job-fails", "runtime", "the folder being opened is moved away while the job is at step 2", fails)

    def missing():
        gone, lib0, files0 = work / "audio-gone", get("library"), get("files")
        (audio / "three").rename(gone)
        try:
            lib = get("library")
            fid = files0[0]["id"]
            play = api.raw("GET", f"audio/{fid}")[0]
            again = api("POST", "library/open", {"folder": str(audio / "three")})
            env = sb.server_env(work)
            scan = subprocess.run([sys.executable, "-m", "bounce.scan"], cwd=ROOT, env=env, capture_output=True, text=True)
            same = get("files") == files0 and len(get("map")["clap"]) == 3 and api("POST", "search", {"q": "zq small folder bells"})[0] == 200
        finally:
            gone.rename(audio / "three")
        ok = lib["exists"] is False and lib["folder"] == lib0["folder"] and lib["files"] == 3 and play == 404 and again[0] == 400 \
            and scan.returncode and "isn't there" in scan.stderr and "Traceback" not in scan.stderr and same
        return ok, "the app keeps showing what it knows; only playing is off; scan leaves the index alone", {
            "exists": lib["exists"], "files": lib["files"], "play": play, "open": again[0], "scan_exit": scan.returncode, "files_map_search_same": same}
    R.guard("be:lib.folder-missing", "runtime", "the folder in use renamed away while the server runs: library, files, map, search, audio, and bounce.scan", missing)

    R.check("be:lib.folder-read-only", digest(audio) == before, "runtime", "sha256 of every file in the chosen folders before the first "
            "check and after every open", "unchanged", {"files": len(before), "unchanged": digest(audio) == before})


# ================================================================ things that aren't there

def without(R):
    work = work_dir("without")
    work.rmdir()
    info = sb.prepare(work, fresh=True)
    work = Path(info["work"])
    audio, uv = work / "audio", shutil.which("uv")
    lean = work / "lean"             # a PATH with uv and the stubs, without ffmpeg
    lean.mkdir()
    (lean / "uv").symlink_to(uv)
    no_ffmpeg = f"{work}/bin:{lean}:/usr/bin:/bin"

    def run_sh(name, limit=90, **env):
        """The real run.sh until its server answers (or it ends): (GET library or None, what it printed, exit code)."""
        port, log = sb.free_port(), work / f"{name}.log"
        with open(log, "wb") as f:
            p = subprocess.Popen(["/bin/sh", str(ROOT / "run.sh")], cwd=work, env={**sb.server_env(work, port), "UV_OFFLINE": "1", **env},
                                 stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
        lib, end = None, time.time() + limit
        while lib is None and p.poll() is None and time.time() < end:
            try:
                lib = Api(port).get("library")
            except (OSError, ValueError):
                time.sleep(0.2)
        try:
            os.killpg(p.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        p.wait(10)
        if "Traceback" in log.read_text():
            print(log.read_text()[-3000:], file=sys.stderr)
        return lib, log.read_text(), port

    try:
        def starts():
            lib, out, _ = run_sh("no-folder")
            lib2, out2, _ = run_sh("gone-folder", BOUNCE_AUDIO_ROOT=str(work / "not-there"))
            lib3, out3, _ = run_sh("with-folder", BOUNCE_AUDIO_ROOT=str(audio / "two"))
            ran = {"no folder": "audio files, probing" in out, "missing folder": "audio files, probing" in out2, "a folder": "audio files, probing" in out3}
            ok = (lib and lib["folder"] is None and lib2 and lib2["exists"] is False and lib2["locked"] and lib3 and lib3["files"] == 2 and lib3["locked"]
                  and ran == {"no folder": False, "missing folder": False, "a folder": True} and "Traceback" not in out + out2 + out3)
            return ok, "the server answers all three times; the steps run only when the folder is there", {
                "answers": {"no folder": bool(lib), "missing folder": bool(lib2), "a folder": bool(lib3)}, "steps_ran": ran,
                "says": [next((l for l in o.splitlines() if w in l), "").replace(str(work), "<work>") for o, w in ((out, "chosen"), (out2, "isn't there"))]}
        R.guard("be:lib.always-starts", "runtime", "the real run.sh with no folder chosen, with a folder that isn't there, and with one that is", starts)

        def locked():
            up = sb.start(work, {"BOUNCE_AUDIO_ROOT": str(audio / "two")})
            api = Api(up["port"])
            lib, st = api.get("library"), api("POST", "library/open", {"folder": str(audio / "one")})
            sb.stop(work)
            cur = [l["folder"] for l in lib["libraries"] if l["current"]]
            boxes = work / "vault/Shoeboxes"
            boxes.rename(work / "vault/away")
            up = sb.start(work, {"BOUNCE_AUDIO_ROOT": str(audio / "two")})
            no_box = Api(up["port"]).get("library")["has_vault"]
            sb.stop(work)
            (work / "vault/away").rename(boxes)
            up = sb.start(work, {"BOUNCE_AUDIO_ROOT": str(audio / "two"), "BOUNCE_SHOEBOX_CLI": str(work / "no-such-command")})
            no_cli = Api(up["port"]).get("library")["has_vault"]
            sb.stop(work)
            vault = {"both": lib["has_vault"], "no Shoeboxes": no_box, "no command": no_cli}
            return vault == {"both": True, "no Shoeboxes": False, "no command": False} and lib["locked"] and st[0] == 409 and cur == [str(audio / "two")] and not (work / "data/settings.json").exists(), \
                "locked, open refused, settings.json not touched; has_vault only with both", {"locked": lib["locked"], "open": st[0], "current_listed": len(cur), "has_vault": vault}
        R.guard("be:lib.locked", "runtime", "a server with BOUNCE_AUDIO_ROOT set: GET library, POST library/open; has_vault with and "
                "without the Shoeboxes folder and the shoebox command", locked)

        def ffmpeg():
            up = sb.start(work, {"PATH": no_ffmpeg})
            st, r = Api(up["port"])("POST", "library/check", {"folder": str(audio / "one")})
            st2, _ = Api(up["port"])("POST", "library/open", {"folder": str(audio / "one")})
            sb.stop(work)
            lib, out, _ = run_sh("no-ffmpeg", PATH=no_ffmpeg, BOUNCE_AUDIO_ROOT=str(audio / "two"))
            says = [l for l in out.splitlines() if "ffmpeg" in l]
            return r["ok"] is False and "brew install ffmpeg" in r["error"] and st2 == 400 and lib and len(says) == 1 and "Traceback" not in out, \
                "check and open say it in a sentence; run.sh says it once and still starts", {"check": r.get("error"), "open": st2, "run_sh_lines": len(says), "run_sh_starts": bool(lib)}
        R.guard("be:lib.no-ffmpeg", "runtime", "a server and run.sh with a PATH that has no ffmpeg", ffmpeg)

        def busy():
            up = sb.start(work)
            p = subprocess.run([sys.executable, "-m", "bounce.server"], cwd=ROOT, env=sb.server_env(work, up["port"]), capture_output=True, text=True, timeout=30)
            sb.stop(work)
            lines = (p.stdout + p.stderr).strip().splitlines()
            return p.returncode != 0 and len(lines) == 1 and "already in use" in lines[0], "one sentence", {
                "exit": p.returncode, "lines": len(lines), "says": lines[0].replace(str(up["port"]), "<port>") if lines else ""}
        R.guard("be:lib.port-in-use", "runtime", "a second server on a port that's taken", busy)

        def no_weights():
            hf = work / "no-weights"
            hf.mkdir()
            up = sb.start(work, {"BOUNCE_HF_HOME": str(hf)})
            api = Api(up["port"])
            st, lib, _, seen = api.open(audio / "three")
            log = (work / "server.log").read_text()
            m, fs, q = api.get("map"), api.get("files"), api("POST", "search", {"q": "bells"})
            apart = len({(f["map_x"], f["map_y"]) for f in fs})
            sb.stop(work)
            ok = (st == 202 and lib["name"] == "three" and m["clap"] is None and apart == 3 and any("weights" in n for n in lib["notes"])
                  and q[0] == 409 and "hf download" in q[1]["error"] and "hf download" in log and "Traceback" not in log)
            return ok, "the folder opens on the librosa map; the note, search and log say how to fetch the weights, without a traceback", {
                "opened": lib["name"], "clap_map": m["clap"], "apart_on_the_librosa_map": apart, "notes": lib["notes"], "search": q[0],
                "traceback": "Traceback" in log}
        R.guard("be:lib.no-weights", "runtime", "open a folder with BOUNCE_HF_HOME naming an empty folder", no_weights)
    finally:
        sb.down(work)


# ================================================================ the archive: away and back

def archive(R):
    if not (sb.REAL_DATA / "archive.sqlite").exists():
        return
    work = work_dir("archive")
    work.rmdir()
    info = sb.prepare(work)
    work = Path(info["work"])
    data, audio = work / "data", work / "audio"
    try:
        def survives():
            src = digest(sb.REAL_DATA, skip=("settings.json",))
            copied = digest(data, skip=("settings.json",))
            moved = sorted(k for k in src if copied.get(k) != src[k] and not k.startswith("libraries/"))
            cols = "id, rel, path, is_stem, stem_group, stem_track, idea_key, twin_of"
            read = lambda: sqlite3.connect(f"file:{data / 'archive.sqlite'}?mode=ro", uri=True).execute(  # noqa: E731
                f"SELECT {cols} FROM files WHERE missing=0 ORDER BY id").fetchall()
            settings = json.loads((data / "settings.json").read_text())
            cur = settings["libraries"][settings["current"]]
            rows0 = read()
            own_folder = all(p == f"{cur['folder']}/{rel}" for _, rel, p, *_ in rows0)
            up = sb.start(work)
            api = Api(up["port"])
            a, b = [f["id"] for f in api.get("families")["families"]][:2]
            api("POST", "decide", {"pairs": [[a, b]], "verdict": "confirm"})
            api("PUT", "state", {"islands": [{"id": "x", "name": "x", "members": [a], "col": 0, "created": "2026-01-01"}], "searches": []})
            keep = ("decisions.json", "state.json")
            shas = {k: digest(data).get(k) for k in keep}
            before = {"songs": songs(api.get("families")), "files": api.get("files"), "map": api.get("map")["clap"]}
            _, away, _, _ = api.open(audio / "other")
            other = {"songs": len(api.get("families")["families"]), "decided": api.get("families")["stats"]["confirmed"], "state": api.get("state")}
            api("PUT", "state", {"islands": [], "searches": [], "other": True})
            _, back, _, seen = api.open(cur["folder"])
            after = {"songs": songs(api.get("families")), "files": api.get("files"), "map": api.get("map")["clap"]}
            for x in (before, after):
                for f in x["files"]:
                    f.pop("scanned_at")
            new = len(after["files"]) - len(before["files"])
            same = {k: before[k] == after[k] for k in before}
            same |= {k: digest(data).get(k) == shas[k] for k in keep}
            rows1 = read()
            ok = (not moved and cur["dir"] == "." and own_folder and away["name"] == "other" and other == {"songs": 3, "decided": 0, "state": None}
                  and back["folder"] == cur["folder"] and (all(same.values()) if not new else same["decisions.json"] and same["state.json"])
                  and (rows0 == rows1 if not new else True))
            return ok, "settings.json names the index's own folder and nothing in data/ moves; after switching away and back, ids, stems, " \
                "songs, files, map, decisions and state are the same", {
                    "files_changed_by_migrate": moved, "dir": cur["dir"], "every_path_is_in_that_folder": own_folder, "bounces": len(rows0),
                    "other_folder_starts_clean": other == {"songs": 3, "decided": 0, "state": None}, "same_after_coming_back": same,
                    "ids_and_stems_same": rows0 == rows1, "new_files_since": new, "songs": len(after["songs"]["families"])}
        R.guard("be:lib.archive-survives", "runtime", "a copy of data/: sha256 of every file around bounce.migrate; one decision and one island made; "
                "then another folder opened, and the first one again (all four steps)", survives)
    finally:
        d = sb.down(work)
        R.check("be:lib.archive-t7-unchanged", d["t7_unchanged"] and not d["orphans"], "runtime", "sandbox.py down after the switch: the "
                "originals' sizes and mtimes", True, {"t7_unchanged": d["t7_unchanged"], "orphans": d["orphans"]})


SESSIONS = {"stems": stems, "first": first, "without": without, "archive": archive}


def run(R, names=SESSIONS):
    for n in names:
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
