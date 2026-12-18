"""Families: links (links.py) plus the user's title rules, a "same song?" queue, joins and splits.

Links come from links.build_links (fingerprints, names, stems, Ableton projects) plus the title rules
("lf = lantern ferry": every file whose core title is either side is one song, re-applied on every call
so future bounces join by themselves). Links ≥ 0.5 or confirmed by the user join files into one family; rejected
links never do.

The user's decisions live in decisions.json (config.DECISIONS):
  links    {"a|b": "confirm" | "reject"}   (file id pairs; join, split, queue answers and panel ✓/✗ all land here)
  stars    {file id: when}
  titles   {family id: display title}
  adopted  {family id: {box, at}}
  rules    [{id, from, to, created}]
A families call takes 10–15 ms on ~380 files (the queue ~25 ms), so nothing is cached.

The server calls handle(method, path, body, files) for /api/<path>; `files` returns the index rows.
"""
import datetime as dt
import json
import re
import threading
import time
import uuid
from collections import Counter, defaultdict

from . import config, names
from . import links as lin

pair = lin.pair
JOIN = lin.JOIN
TYPE_RANK = {"twin": 0, "stem-of": 1, "rule": 2, "version": 3, "shared-section": 4, "same-project": 5}
KIND_RANK = {"exact": 0, "initials": 1, "contains": 2, "near": 3}
GENERIC = set(names.TYPE_WORDS) | set(names.VERSION_WORDS) | set(names.FILLER) | {
    "beat", "dance", "song", "idea", "loop", "jam", "mix", "test", "untitled", "new", "track", "sound"}
GET_ROUTES = {"families", "queue", "rules"}
POST_ROUTES = {"decide", "join", "split", "star", "title", "rules", "rules/delete"}
_lock = threading.Lock()


# ---------- decisions ----------
def decisions():
    p = config.DECISIONS
    d = json.loads(p.read_text()) if p.exists() else {}
    for k in ("links", "stars", "titles", "adopted"):
        d.setdefault(k, {})
    d.setdefault("rules", [])
    return d


def save(d):
    p = config.DECISIONS
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(p)


# ---------- titles ----------
def core_tokens(tokens):
    """The words of a title that name the idea (same filter names.parse uses to make idea_key)."""
    out = []
    for t in tokens or []:
        t2 = re.sub(r"\d{1,2}$", "", t) if not re.fullmatch(r"[a-z]+\d{3,}", t) else t
        if not t2 or t2 in names.VERSION_WORDS or t2 in names.TYPE_WORDS or t in names.TYPE_WORDS:
            continue
        out.append(t2)
    return out


def norm(text):
    """A rule side → the idea_key a file with that title would get."""
    text = (text or "").strip().lower()
    return names.parse(text)["idea_key"] if text else None


def lev(a, b, cap=3):
    if abs(len(a) - len(b)) >= cap:
        return cap
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) >= cap:
            return cap
        prev = cur
    return prev[-1]


# ---------- links ----------
def _finish(L):
    p_not = 1.0
    for e in L["evidence"]:
        p_not *= 1 - e["conf"]
    L["conf"] = round(1 - p_not, 3)
    # a rule names the link only when nothing else would have joined it
    ev = [e for e in L["evidence"] if e["type"] != "rule" and e["conf"] >= JOIN] or L["evidence"]
    L["type"] = min(ev, key=lambda e: (TYPE_RANK.get(e["type"], 9), -e["conf"]))["type"]


def rule_links(files, rules, links):
    """Add a "rule" link chain for every rule; returns {rule id: n_files}."""
    by_key = defaultdict(list)
    for f in files:
        if f["idea_key"]:
            by_key[f["idea_key"]].append(f)
    counts = {}
    for R in rules:
        keys = {k for k in (norm(R["from"]), norm(R["to"])) if k}
        fs = [f for k in keys for f in by_key.get(k, [])]
        counts[R["id"]] = len(fs)
        why = f"your rule: {R['from']} = {R['to']}"
        mixes = sorted((f for f in fs if not f["is_stem"]), key=lambda f: (f["date"] or "9999", f["name"]))
        stems = [f for f in fs if f["is_stem"]]
        chain = mixes or sorted(stems, key=lambda f: f["name"])

        def add(a, b):
            k = pair(a["id"], b["id"])
            L = links.setdefault(k, {"a": k[0], "b": k[1], "evidence": [], "conf": 0.0})
            if not any(e["type"] == "rule" and e["why"] == why for e in L["evidence"]):
                L["evidence"].append({"type": "rule", "conf": 1.0, "why": why})
            _finish(L)

        for a, b in zip(chain, chain[1:]):
            add(a, b)
        if mixes:   # each stem → the matched mix nearest its date
            for s in stems:
                sd = dt.date.fromisoformat(s["date"]) if s["date"] else None
                m = min(mixes, key=lambda m: abs((dt.date.fromisoformat(m["date"]) - sd).days)
                        if sd and m["date"] else 9999)
                add(s, m)
    return counts


def all_links(files, d):
    fp = lin.fingerprint_matches()
    links = lin.build_links(files, fp)
    ids = {f["id"] for f in files}
    fp_pairs = {pair(m["a"], m["b"]): m for m in fp if m["a"] in ids and m["b"] in ids}
    for L in links.values():
        _finish(L)
    rule_counts = rule_links(files, d["rules"], links)
    lin.fix_offsets(links, fp_pairs)
    for key, verdict in d["links"].items():
        a, b = key.split("|")
        if a not in ids or b not in ids:   # a file that's gone or ignored now
            continue
        k = pair(a, b)
        if verdict == "confirm":
            L = links.setdefault(k, {"a": k[0], "b": k[1], "evidence": [], "type": "version", "conf": 0})
            L["conf"], L["verdict"] = 1.0, "confirm"
            if not L["evidence"]:
                L["evidence"].append({"type": "version", "conf": 1.0, "why": "you joined these"})
        elif verdict == "reject" and k in links:
            links[k]["verdict"] = "reject"
    return links, fp_pairs, rule_counts


# ---------- families ----------
def compute(files):
    """Everything the endpoints need: files, links, families and who belongs where."""
    by_id = {f["id"]: f for f in files}
    d = decisions()
    links, fp_pairs, rule_counts = all_links(files, d)
    joins = lambda L: L.get("verdict") != "reject" and L["conf"] >= JOIN  # noqa: E731

    parent = {f["id"]: f["id"] for f in files}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for L in links.values():
        if joins(L):
            ra, rb = find(L["a"]), find(L["b"])
            if ra != rb:
                parent[ra] = rb
    groups = defaultdict(list)
    for f in files:
        groups[find(f["id"])].append(f)

    # twins (mp3/wav of one bounce) collapse into one rung
    tparent = {f["id"]: f["id"] for f in files}

    def tfind(x):
        while tparent[x] != x:
            tparent[x] = tparent[tparent[x]]
            x = tparent[x]
        return x

    for L in links.values():
        if L["type"] == "twin" and joins(L):
            tparent[tfind(L["a"])] = tfind(L["b"])

    stem_mix = {}
    for L in links.values():
        if not joins(L):
            continue
        for e in L["evidence"]:
            if e["type"] == "stem-of":
                s, m = (L["a"], L["b"]) if by_id[L["a"]]["is_stem"] else (L["b"], L["a"])
                if not by_id[m]["is_stem"] and (s not in stem_mix or e["conf"] > stem_mix[s][1]):
                    stem_mix[s] = (m, e["conf"])

    member_links = defaultdict(list)
    for L in links.values():
        member_links[L["a"]].append(L)
        member_links[L["b"]].append(L)

    today = dt.date.today()
    out, file_family = [], {}
    for root, fs in groups.items():
        ids = {f["id"] for f in fs}
        mixes = [f for f in fs if not f["is_stem"]]
        stems = [f for f in fs if f["is_stem"]]
        rung_of = defaultdict(list)
        for f in mixes:
            rung_of[tfind(f["id"])].append(f)
        rungs = []
        for group in rung_of.values():
            group.sort(key=lambda f: (f["ext"] != "wav", f["name"]))
            rungs.append({"ids": [g["id"] for g in group], "main": group[0]["id"], "date": group[0]["date"], "stems": []})
        rungs.sort(key=lambda r: (by_id[r["main"]]["date"] or "9999", by_id[r["main"]]["version_n"] or 0,
                                  by_id[r["main"]]["name"]))
        rung_idx = {i: n for n, r in enumerate(rungs) for i in r["ids"]}
        loose = []
        for s in sorted(stems, key=lambda f: f["name"]):
            m = stem_mix.get(s["id"])
            if m and m[0] in rung_idx:
                rungs[rung_idx[m[0]]]["stems"].append(s["id"])
            else:
                loose.append(s["id"])
        for n in range(len(rungs) - 1):
            A, B = set(rungs[n]["ids"]), set(rungs[n + 1]["ids"])
            best = None
            for i in A:
                for L in member_links[i]:
                    other = L["b"] if L["a"] == i else L["a"]
                    if other in B and (best is None or L["conf"] > best["conf"]):
                        best = L
            rungs[n]["next_link"] = best
        dates = sorted(f["date"] for f in fs if f["date"])
        first, last = (dates[0], dates[-1]) if dates else (None, None)
        oldest = sorted(mixes or fs, key=lambda f: (f["date"] or "9999", f["name"]))[0]
        fam_id = oldest["id"]
        auto = oldest["title"] or oldest["stem"]
        if not mixes:   # a stem set with no mix: name it after its folder
            g = oldest["stem_group"] or oldest["folder"] or ""
            auto = names.parse(g.rsplit("/", 1)[-1])["title"] if g else auto
        # the user's title / adoption follow the family when it merges (its id is then another file's)
        title = d["titles"].get(fam_id) or next((d["titles"][i] for i in sorted(ids) if i in d["titles"]), None) or auto
        adopted = d["adopted"].get(fam_id) or next((d["adopted"][i] for i in sorted(ids) if i in d["adopted"]), None)
        star = None
        for i in ids:
            if i in d["stars"] and (star is None or d["stars"][i] > d["stars"][star]):
                star = i
        maybe = []
        for i in ids:
            for L in member_links[i]:
                other = L["b"] if L["a"] == i else L["a"]
                if other not in ids and L.get("verdict") != "reject" and 0.15 <= L["conf"] < JOIN:
                    maybe.append({**L, "from": i, "to": other})
        maybe.sort(key=lambda L: -L["conf"])
        inner = [L for L in {id(L): L for i in ids for L in member_links[i]}.values() if L["a"] in ids and L["b"] in ids]
        bpms = Counter(f["bpm"] for f in mixes if f["bpm"])
        keys = Counter(f["key"] for f in mixes if f["key"])
        members = [i for r in rungs for i in r["ids"] + r["stems"]] + loose
        for i in members:
            file_family[i] = fam_id
        out.append({
            "id": fam_id, "title": title, "auto_title": auto, "first": first, "last": last,
            "untouched_days": (today - dt.date.fromisoformat(last)).days if last else None,
            "n_files": len(fs), "n_rungs": len(rungs), "n_stems": len(stems),
            "rungs": rungs, "loose_stems": loose, "links": inner, "maybe": maybe[:6],
            "star": star, "boxes": sorted({b for f in fs for b in f["boxes"]}), "adopted": adopted,
            "projects": sorted({f["ableton_project"] for f in fs if f["ableton_project"]}),
            "bpm": bpms.most_common(1)[0][0] if bpms else None,
            "key": keys.most_common(1)[0][0] if keys else None,
            "types": sorted({w for f in fs for w in (f["type_words"] or []) if w != "stems"}),
            "idea_keys": list(Counter(f["idea_key"] for f in mixes if f["idea_key"])),
            "members": members,
        })
    out.sort(key=lambda F: (F["first"] or "9999", F["title"]))
    multi = [F for F in out if F["n_files"] > 1]
    stats = {
        "files": len(files), "pieces": len(out), "families": len(multi), "singles": len(out) - len(multi),
        "links": sum(1 for L in links.values() if joins(L)),
        "confirmed": sum(1 for v in d["links"].values() if v == "confirm"),
        "rejected": sum(1 for v in d["links"].values() if v == "reject"),
        "rules": len(d["rules"]), "fingerprinted": len(fp_pairs),
        "by_type": dict(Counter(L["type"] for L in links.values() if joins(L))),
    }
    return {"files": files, "by_id": by_id, "d": d, "links": links, "families": out,
            "file_family": file_family, "stats": stats, "rule_counts": rule_counts}


def families(files):
    t = time.time()
    r = compute(files)
    return {"stats": r["stats"], "families": r["families"], "file_family": r["file_family"],
            "ms": int((time.time() - t) * 1000)}


# ---------- the "same song?" queue ----------
def queue(files, r=None):
    r = r or compute(files)
    by_id, fam_of, d = r["by_id"], r["file_family"], r["d"]
    fams = {F["id"]: F for F in r["families"]}

    # family pairs the user has said no to (any rejected file pair between them)
    no = set()
    for k, v in d["links"].items():
        if v == "reject":
            a, b = k.split("|")
            fa, fb = fam_of.get(a), fam_of.get(b)
            if fa and fb and fa != fb:
                no.add(pair(fa, fb))

    # each core title: which families have it, and how it reads
    key_fams = defaultdict(set)
    readable = defaultdict(Counter)
    initials = defaultdict(set)   # "lf" → {(family, "lantern ferry")}
    for F in fams.values():
        for i in (i for rg in F["rungs"] for i in rg["ids"]):
            f = by_id[i]
            if not f["idea_key"]:
                continue
            key_fams[f["idea_key"]].add(F["id"])
            core = core_tokens(f["tokens"])
            if "".join(core)[:40] == f["idea_key"]:
                readable[f["idea_key"]][" ".join(core)] += 1
            if len(core) >= 2 and all(len(t) >= 2 for t in core):
                initials["".join(t[0] for t in core)].add((F["id"], " ".join(core)))
    # spelled out beats run together: "lantern ferry", not "lanternferry"
    read = lambda k: max(readable[k], key=lambda s: (s.count(" "), readable[k][s])) if readable[k] else k  # noqa: E731

    cross = {}   # best weak link between two families
    for L in r["links"].values():
        fa, fb = fam_of.get(L["a"]), fam_of.get(L["b"])
        if fa and fb and fa != fb and L.get("verdict") != "reject" and L["conf"] >= 0.15:
            k = pair(fa, fb)
            cross[k] = max(cross.get(k, 0), L["conf"])

    cands = {}

    def consider(kind, fa, fb, ka, kb, target, why):
        """fa has key ka, fb has kb; target is the family the rule points to."""
        if fa == fb or pair(fa, fb) in no:
            return
        k = pair(fa, fb)
        old = cands.get(k)
        if old and KIND_RANK[old["kind"]] <= KIND_RANK[kind]:
            return
        cands[k] = {"kind": kind, "fa": fa, "fb": fb, "ka": ka, "kb": kb, "target": target, "why": why}

    # exact: one core title in two families that nothing else joined
    for key, fs in key_fams.items():
        fs = sorted(fs, key=lambda i: (-fams[i]["n_rungs"], fams[i]["first"] or "9999"))
        for n, fa in enumerate(fs):
            for fb in fs[n + 1:]:
                consider("exact", fa, fb, key, key, fs[0], f"same core title “{read(key)}”")
    # initials: "lf" ↔ "lantern ferry"
    for ini, ents in initials.items():
        for fb in key_fams.get(ini, ()):
            for fa, phrase in ents:
                consider("initials", fa, fb, norm(phrase) or ini, ini, fa, f"“{read(ini)}” = initials of “{phrase}”")
    # contains / near
    keys = sorted(key_fams)
    for n, ka in enumerate(keys):
        for kb in keys[n + 1:]:
            short, long_ = sorted((ka, kb), key=len)
            if len(short) >= 4 and short in long_ and short not in GENERIC:
                kind, why = "contains", f"“{read(long_)}” contains “{read(short)}”"
            elif len(short) >= 5 and abs(len(ka) - len(kb)) <= 2 and (dist := lev(ka, kb)) <= 2:
                kind, why = "near", f"“{read(ka)}” and “{read(kb)}” are {dist} letter{'s' if dist > 1 else ''} apart"
            else:
                continue
            for fa in key_fams[ka]:
                for fb in key_fams[kb]:
                    if kind == "contains":
                        target = fa if ka == short else fb
                    else:
                        target = min(fa, fb, key=lambda i: fams[i]["first"] or "9999")
                    consider(kind, fa, fb, ka, kb, target, why)

    items = []
    for (x, y), c in cands.items():
        A, B = fams[c["fa"]], fams[c["fb"]]
        conf, why = {"exact": 0.4, "initials": 0.35, "near": 0.3, "contains": 0.25}[c["kind"]], [c["why"]]
        if c["kind"] == "contains":
            conf += 0.15 * min(len(c["ka"]), len(c["kb"])) / max(len(c["ka"]), len(c["kb"]))
        if A["bpm"] and A["bpm"] == B["bpm"]:
            conf += 0.1; why.append("same bpm")
        if set(A["projects"]) & set(B["projects"]):
            conf += 0.2; why.append("same Ableton project")
        da = {r_["date"] for r_ in A["rungs"] if r_["date"]}
        db = {r_["date"] for r_ in B["rungs"] if r_["date"]}
        gap = min((abs((dt.date.fromisoformat(p) - dt.date.fromisoformat(q)).days) for p in da for q in db), default=None)
        if gap == 0:
            conf += 0.15; why.append("same day")
        elif gap is not None and gap <= 14:
            conf += 0.08; why.append(f"{gap} day{'s' if gap > 1 else ''} apart")
        weak = cross.get(pair(A["id"], B["id"]), 0)   # a weak link between them backs it up too
        if weak:
            conf = 1 - (1 - conf) * (1 - weak); why.append(f"a weak link ({weak:.2f}) already")
        tgt = fams[c["target"]]
        other_key = c["kb"] if c["target"] == c["fa"] else c["ka"]
        tgt_key = c["ka"] if c["target"] == c["fa"] else c["kb"]
        other = B if c["target"] == c["fa"] else A
        # read the way it's said: "lf = lantern ferry", "silver pine = pine"; the user's own title if there is one
        to = tgt["title"] if tgt["title"] != tgt["auto_title"] and norm(tgt["title"]) == tgt_key else read(tgt_key)
        fr = read(other_key)
        if norm(fr) == norm(to):   # exact: "piano riff harbour = harbour", not "harbour = harbour"
            fr = other["title"] if norm(other["title"]) == other_key else fr
        side = lambda F: {"family": F["id"], "file": F["id"], "title": F["title"]}  # noqa: E731
        items.append({
            "key": "|".join(pair(A["id"], B["id"])), "a": side(A), "b": side(B), "kind": c["kind"],
            "why": ", ".join(why), "conf": round(min(conf, 0.95), 2), "rule": {"from": fr, "to": to},
        })
    items.sort(key=lambda it: (KIND_RANK[it["kind"]], -it["conf"], it["a"]["title"]))
    return {"items": items}


# ---------- split ----------
def split(files, ids):
    """Reject every link between `ids` (with their rung's twin and stems) and the rest of their family.
    If the rest falls apart because the split files were its bridge, confirm links to keep it whole."""
    r = compute(files)
    fams = {F["id"]: F for F in r["families"]}
    take = set()
    for i in ids:
        F = fams.get(r["file_family"].get(i))
        if not F:
            continue
        rung = next((rg for rg in F["rungs"] if i in rg["ids"]), None)
        take.update(rung["ids"] + rung["stems"] if rung else [i])
    d = r["d"]
    touched, n = set(), 0
    for i in take:
        F = fams[r["file_family"][i]]
        touched.add(F["id"])
        rest = set(F["members"]) - take
        if F["id"] in take and rest:   # its oldest version leaves: the title and box stay with the rest
            keep = sorted(rest)[0]
            for k in ("titles", "adopted"):
                if F["id"] in d[k]:
                    d[k][keep] = d[k].pop(F["id"])
        for L in r["links"].values():
            if (L["a"] == i and L["b"] in rest) or (L["b"] == i and L["a"] in rest):
                d["links"]["|".join(pair(L["a"], L["b"]))] = "reject"
                n += 1
    save(d)
    # keep what's left of each family in one piece
    r2 = compute(files)
    rebound = 0
    for fid in touched:
        rest = [m for m in fams[fid]["members"] if m not in take]
        pieces = sorted({r2["file_family"][m] for m in rest})
        if len(pieces) > 1:
            d = r2["d"]
            for a, b in zip(pieces, pieces[1:]):
                d["links"]["|".join(pair(a, b))] = "confirm"
                rebound += 1
            save(d)
    return {"ok": True, "ids": sorted(take), "rejected": n, "rebound": rebound}


def adopt(family, box, title=None):
    """Remember that a family became a box, and its new title if it got one."""
    with _lock:
        d = decisions()
        d["adopted"][family] = {"box": box, "at": dt.datetime.now().isoformat(timespec="seconds")}
        if title:
            d["titles"][family] = title
        save(d)


# ---------- endpoints ----------
def handle(method, path, body, files):
    """One families call. Returns a JSON-able object, or (status, object)."""
    if method == "GET" and path == "families":
        return families(files())
    if method == "GET" and path == "queue":
        return queue(files())
    if method == "GET" and path == "rules":
        r = compute(files())
        return {"rules": [{**R, "n_files": r["rule_counts"].get(R["id"], 0),
                           "keys": [norm(R["from"]), norm(R["to"])]} for R in r["d"]["rules"]]}
    if method != "POST":
        return 404, {"error": f"unknown: {method} {path}"}
    body = body if isinstance(body, dict) else {}
    now = dt.datetime.now().isoformat(timespec="seconds")
    with _lock:
        d = decisions()
        if path == "decide":
            for a, b in body["pairs"]:
                k = "|".join(pair(a, b))
                if body["verdict"] == "clear":
                    d["links"].pop(k, None)
                elif body["verdict"] in ("confirm", "reject"):
                    d["links"][k] = body["verdict"]
                else:
                    return 400, {"error": f"verdict must be confirm, reject or clear, not {body['verdict']!r}"}
            save(d)
            return {"ok": True}
        if path == "join":
            a, b = body.get("a"), body.get("b")
            if not a or not b or a == b:
                return 400, {"error": "join needs two different files"}
            d["links"]["|".join(pair(a, b))] = "confirm"
            save(d)
            return {"ok": True}
        if path == "split":
            if not body.get("ids"):
                return 400, {"error": "split needs ids"}
            return split(files(), body["ids"])
        if path == "star":
            for i in body.get("family", []):
                d["stars"].pop(i, None)
            if body.get("file"):
                d["stars"][body["file"]] = now
            save(d)
            return {"ok": True}
        if path == "title":
            t = (body.get("title") or "").strip()
            if t:
                d["titles"][body["family"]] = t
            else:
                d["titles"].pop(body["family"], None)
            save(d)
            return {"ok": True}
        if path == "rules":
            fr, to = (body.get("from") or "").strip(), (body.get("to") or "").strip()
            kf, kt = norm(fr), norm(to)
            if not kf or not kt:
                bad = fr if not kf else to
                # 200, not 400: a typo isn't an error worth a red line in the console
                return {"ok": False, "error": f"“{bad}” has no core title left once version, genre and date words are taken out"}
            for R in d["rules"]:
                if {norm(R["from"]), norm(R["to"])} == {kf, kt}:
                    return {"ok": True, "rule": R, "existed": True}
            R = {"id": uuid.uuid4().hex[:8], "from": fr, "to": to, "created": now}
            d["rules"].append(R)
            save(d)
            return {"ok": True, "rule": R}
        if path == "rules/delete":
            d["rules"] = [R for R in d["rules"] if R["id"] != body.get("id")]
            save(d)
            return {"ok": True}
    return 404, {"error": f"unknown: {method} {path}"}
