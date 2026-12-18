"""Fixture tests for tools/arch/build.py and validate.py: the good fixture passes, every broken variant is refused.

    uv run python tools/arch/tests/run_tests.py [--keep]

Works in a temporary folder (--keep leaves it and prints where). With draw.io desktop installed, the good fixture
is also exported for real; every other case skips the export.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
DRAWIO = Path("/Applications/draw.io.app/Contents/MacOS/draw.io")
FX = Path(tempfile.mkdtemp(prefix="arch-tests-"))
GOOD = FX / "good"
PY = sys.executable


def build(d, extra=()):
    r = subprocess.run([PY, REPO / "tools/arch/build.py", "--model-dir", d / "model", "--results-dir", d / "results",
                        "--layout", d / "layout.json", "--out", d / "out.drawio", "--repo",
                        d / "repo", *extra],
                       capture_output=True, text=True, cwd=REPO)
    return r.returncode, r.stdout + r.stderr


def validate(d, extra=("--no-export",)):
    r = subprocess.run([PY, REPO / "tools/arch/validate.py", "--no-verify", "--model-dir", d / "model",
                        "--results-dir", d / "results", "--layout", d / "layout.json", "--drawio", d / "out.drawio",
                        "--export-dir", d / "export", "--report", d / "VALIDATION.md", "--repo",
                        d / "repo", *extra],
                       capture_output=True, text=True, cwd=REPO)
    return r.returncode, r.stdout + r.stderr


def variant(name):
    d = FX / "variants" / name
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(GOOD, d, ignore=shutil.ignore_patterns("out.drawio", "export", "preview", "VALIDATION.md"))
    return d


class J:
    """Edit a JSON file in place: with J(path) as data: ..."""

    def __init__(self, p):
        self.p = Path(p)

    def __enter__(self):
        self.d = json.loads(self.p.read_text())
        return self.d

    def __exit__(self, *a):
        self.p.write_text(json.dumps(self.d, indent=1, ensure_ascii=False))


def node(data, id):
    return next(n for n in data.get("nodes", []) + data.get("invariants", []) if n["id"] == id)


def edge(data, id):
    return next(e for e in data["edges"] if e["id"] == id)


def backdate_model(d):
    """Model edits happen 'before' the verifier ran, unless the test is about staleness."""
    import datetime as dt
    rans = []
    for p in (d / "results").glob("*.json"):
        try:
            rans.append(json.loads(p.read_text())["ran_at"])
        except ValueError:
            pass
    ran = min(rans)
    t = dt.datetime.fromisoformat(ran).timestamp() - 30
    for p in (d / "model").glob("*.json"):
        os.utime(p, (t, t))


def m_be(d):
    return J(d / "model/backend.json")


def m_fe(d):
    return J(d / "model/frontend.json")


def r_be(d):
    return J(d / "results/backend.json")


def lay(d):
    return J(d / "layout.json")


BUILD_REFUSALS = {
    "anchor-missing": (lambda d: _set(m_be(d), lambda m: node(m, "py:server")["evidence"][0].update(
        anchor="def api(self, method, path, query, nope):")), "evidence anchor not found"),
    "anchor-ambiguous": (lambda d: _set(m_be(d), lambda m: node(m, "py:server")["evidence"][0].update(
        anchor="self.send_json(")), "times in bounce/server.py"),
    "evidence-outside-repo": (lambda d: _set(m_be(d), lambda m: node(m, "py:server")["evidence"][0].update(
        file="../../../etc/hosts")), "must be a path inside the repo"),
    "evidence-file-missing": (lambda d: _set(m_be(d), lambda m: node(m, "py:server")["evidence"][0].update(
        file="bounce/nope.py")), "evidence file not found"),
    "unknown-id": (lambda d: _set(m_be(d), lambda m: edge(m, "edge:py:server->py:clap").update(
        to="py:ghost", id="edge:py:server->py:ghost")), "'py:ghost' is not a node id"),
    "duplicate-id": (lambda d: _set(m_be(d), lambda m: m["nodes"].append(dict(node(m, "py:config")))),
                     "duplicate id py:config"),
    "check-missing": (lambda d: _set(m_be(d), lambda m: node(m, "py:server").update(checks=["be:does-not-exist"])),
                      "be:does-not-exist is not in any results file"),
    "check-failed": (lambda d: _set(r_be(d), lambda r: next(c for c in r["checks"] if c["id"] == "be:modules.py")
                                    .update(ok=False, observed="bounce/links.py has no node")),
                     "check FAILED: be:modules.py"),
    "check-failed-unreferenced": (lambda d: _set(r_be(d), lambda r: next(
        c for c in r["checks"] if c["id"] == "be:complete.modules").update(ok=False)),
                                  "check FAILED: be:complete.modules"),
    "placeholder-missing": (lambda d: _set(m_be(d), lambda m: node(m, "py:families").update(
        detail="{m:nope.count} families")), "{m:nope.count} has no measurement"),
    "typed-number": (lambda d: _set(m_be(d), lambda m: node(m, "py:families").update(detail="families in 12 ms")),
                     "typed number '12'"),
    "typed-ip": (lambda d: _set(m_be(d), lambda m: node(m, "proc:server").update(detail="bound to 127.0.0.1")),
                 "typed number '127.0.0.1'"),
    "typed-port-in-edge": (lambda d: _set(m_be(d), lambda m: edge(m, "edge:ext:browser->proc:server").update(
        label="HTTP on :8417")), "typed number '8417'"),
    "unanchored-identifier": (lambda d: _set(m_be(d), lambda m: node(m, "py:clap").update(detail="v2 window cache")),
                              "'v2' has a digit"),
    "unit-glued-number": (lambda d: _set(m_be(d), lambda m: node(m, "py:clap").update(detail="about 12ms a search")),
                          "'12ms' has a digit"),
    "number-word": (lambda d: _set(m_be(d), lambda m: node(m, "proc:run.sh").update(detail="six stages in order")),
                    "number word 'six'"),
    "unicode-digit": (lambda d: _set(m_be(d), lambda m: node(m, "py:clap").update(detail="½ of the windows")),
                      "typed number '½'"),
    "digit-in-step-label": (lambda d: _set(m_fe(d), lambda m: m["flows"][0]["steps"][4].update(
        label="scores 5210 windows")), "typed number '5210'"),
    "digit-in-flow-title": (lambda d: _set(m_fe(d), lambda m: m["flows"][1].update(title="Page load in 3 calls")),
                            "typed number '3'"),
    "digit-in-omitted-reason": (lambda d: _set(m_be(d), lambda m: m["omitted"][0].update(
        reason="all 14 modules import config")), "typed number '14'"),
    "layout-missing": (lambda d: _set(lay(d), lambda l: l["pages"]["context"].pop("actor:user")),
                       "no layout for actor:user"),
    "layout-stale": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"].update({"py:ghost": {
        "x": 0, "y": 0, "w": 10, "h": 10}})), "'py:ghost' names nothing"),
    "layout-stale-edge": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"].update({
        "edge:py:ghost->py:config": {"exit": "R"}})), "names nothing"),
    "edge-end-off-page": (lambda d: _set(m_be(d), lambda m: edge(m, "edge:py:server->py:families")["pages"].append(
        "data")), "isn't on that page"),
    "bad-page": (lambda d: _set(m_be(d), lambda m: node(m, "py:config").update(pages=["backend", "nope"])),
                 "unknown page 'nope'"),
    "stale-results": (None, "changed after the backend verifier ran"),
    "wrong-owner-check": (lambda d: _set(J(d / "results/frontend.json"), lambda r: r["checks"].append(
        {"id": "be:sneaky", "ok": True, "method": "static", "how": "", "expected": "", "observed": ""})),
                          "doesn't start with fe:"),
    "edge-id-mismatch": (lambda d: _set(m_be(d), lambda m: edge(m, "edge:py:server->py:clap").update(
        id="edge:py:server->py:vault")), "edge id must be edge:<from>-><to>"),
    "step-not-in-lanes": (lambda d: _set(m_fe(d), lambda m: m["flows"][0]["steps"][2].update(to="py:families")),
                          "is not one of the flow's lanes"),
    "no-checks": (lambda d: _set(m_be(d), lambda m: node(m, "py:server").update(checks=[])), "lists no checks"),
    "unknown-kind": (lambda d: _set(m_be(d), lambda m: node(m, "py:config").update(kind="service")),
                     "kind must be one of"),
    "kind-prefix-mismatch": (lambda d: _set(m_be(d), lambda m: node(m, "py:config").update(kind="store")),
                             "doesn't match id prefix py:"),
    "claim-free-with-measurement": (lambda d: _set(m_be(d), lambda m: node(m, "note:data.reading").update(
        detail="{m:files.indexed} files")), "can't show a measurement"),
    "drawio-placeholder": (lambda d: _set(m_be(d), lambda m: node(m, "py:config").update(label="%label% config")),
                           "draw.io would treat"),
    "typo-key": (lambda d: _set(m_be(d), lambda m: node(m, "py:config").update(evidance=[])), "unknown key(s)"),
    "via-wrong-turns": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"]["edge:py:server->py:clap"].update(
        via=[358, 700])), "turns can't lead from"),
    "straight-line-impossible": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"]["proc:run.sh"].update(
        y=700)), "can't be a straight line"),
    "flow-too-short": (lambda d: _set(lay(d), lambda l: l["pages"]["flows"]["flow:search"].update(h=200)),
                       "frame too short"),
    "omitted-matches-nothing": (lambda d: _set(m_be(d), lambda m: m["omitted"][0].update(
        what="edge:py:ghost->py:config")), "no node matches"),
    "results-not-json": (lambda d: (d / "results/backend.json").write_text("{nope"), "not valid JSON"),
    "results-missing": (lambda d: (d / "results/frontend.json").unlink(), "fe:modules is not in any results file"),
    "group-cycle": (lambda d: _set(m_be(d), lambda m: node(m, "grp:context.mac").update(group="grp:context.repo")),
                    "group cycle"),
    "area-heading-unknown": (lambda d: _set(lay(d), lambda l: l["pages"]["findings"]["_areas"].update(
        weather={"x": 400, "y": 90, "w": 200})), "'weather' must be one of"),
    "finding-without-area": (lambda d: _set(m_be(d), lambda m: m["findings"][0].pop("area")), 'a finding needs "area"'),
    "finding-on-wrong-page": (lambda d: _set(m_be(d), lambda m: m["findings"][0].update(pages=["data"])),
                              'a finding needs "area"'),
    "group-unknown": (lambda d: _set(m_be(d), lambda m: node(m, "py:config").update(group="grp:backend.ghost")),
                      "group 'grp:backend.ghost' is not a node id"),
}

VALIDATE_REFUSALS = {
    "overlap-siblings": (lambda d: _set(lay(d), lambda l: l["pages"]["frontend"]["js:lib"].update(x=640)),
                         "overlap"),
    "outside-page": (lambda d: _set(lay(d), lambda l: l["pages"]["data"]["note:data.reading"].update(y=600)),
                     "leaves the"),
    "label-too-tall": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"]["py:config"].update(h=24)),
                       "label needs"),
    "word-too-wide": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"]["py:server"].update(w=60)),
                      "a word is"),
    "inside-group-not-member": (lambda d: _set(lay(d), lambda l: l["pages"]["context"]["actor:user"].update(
        x=300, y=580)), "actor:user and grp:context.mac overlap"),
    "sticks-out-of-container": (lambda d: _set(lay(d), lambda l: l["pages"]["context"]["ext:t7-bounces"].update(
        x=200)), "sticks out of its container"),
    "container-label-collision": (lambda d: _set(lay(d), lambda l: l["pages"]["context"]["proc:server"].update(y=4)),
                                  "its label runs into proc:server"),
    "parallel-edges-same-ports": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"].update({
        k: {"exit": [0.35, 1], "entry": [0.35, 0]} for k in (
            "edge:py:clap->proc:clap-helper", "edge:py:clap->proc:clap-helper#2")})), "drawn as one line"),
    "step-label-too-wide": (lambda d: (_set(m_fe(d), lambda m: m["flows"][1]["steps"][2].update(
        label="GET_/api/families_then_the_queue_the_rules_and_the_sound_map_in_order")), backdate_model(d)),
                            "step label is"),
}


# refused only after looking at what draw.io drew (skipped when it isn't installed)
RENDER_REFUSALS = {
    "line-through-box": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"]["edge:py:server->py:clap"].update(
        exit="R@0.3", entry="L@0.3", via=[])), "edge:py:server->py:clap runs through py:families"),
    "strangers-on-one-line": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"]["edge:py:server->py:clap"].update(
        via=[470])), "have no end in common"),
    "label-hides-own-turn": (lambda d: _set(lay(d), lambda l: l["pages"]["backend"][
        "edge:py:families->store:data/decisions.json"].update(label_pos=0.12)), "hides a turn of its own line"),
    "label-over-box": (lambda d: _set(lay(d), lambda l: l["pages"]["context"]["grp:context.repo"].update(x=230)),
                       "the label of edge:ext:browser->proc:server covers"),
}


def tamper_xml(d, fn):
    p = d / "out.drawio"
    p.write_text(fn(p.read_text()))


def swap_pages(s):
    a = s.index('<diagram id="context"')
    b = s.index('<diagram id="backend"')
    c = s.index('<diagram id="data"')
    return s[:a] + s[b:c] + s[a:b] + s[c:]


def swap_step_y(s):
    s = s.replace('step="1" step_y="', 'step="1" step_y="9', 1)
    return s


TAMPERS = {
    "malformed-xml": (lambda s: s[: len(s) // 2], "not well-formed XML"),
    "duplicate-cell-id": (lambda s: s.replace('id="backend.py:config"', 'id="backend.py:clap"', 1),
                          "duplicate cell id backend.py:clap"),
    "dangling-edge-target": (lambda s: re.sub(r'target="frontend\.js:lib"', 'target="frontend.js:gone"', s, 1),
                             "target frontend.js:gone doesn't exist"),
    "cell-without-checks": (lambda s: re.sub(r' checks="fe:modules"', "", s, 1), "carries no claim_id/checks"),
    "check-not-in-results": (lambda s: s.replace('checks="be:routes"', 'checks="be:nope"', 1),
                             "check be:nope is not in the results"),
    "footer-count-wrong": (lambda s: s.replace('page_checks_ok="4"', 'page_checks_ok="5"', 1), "footer says"),
    "pages-out-of-order": (swap_pages, "the contract's order"),
    "steps-out-of-order": (swap_step_y, "steps don't go down in order"),
    "evidence-not-file-line": (lambda s: re.sub(r'evidence="bounce/server\.py:\d+"', 'evidence="bounce/server.py"', s,
                                                count=1), "isn't file:line"),
}


def _set(ctx, fn):
    with ctx as data:
        fn(data)


def main():
    subprocess.run([PY, HERE / "make_fixture.py", GOOD], check=True)
    ok_all = True
    code, out = build(GOOD)
    print(f"{'PASS' if code == 0 else 'FAIL'}  good fixture builds: {out.strip().splitlines()[-1]}")
    ok_all &= code == 0
    drawn = (GOOD / "out.drawio").read_text() if code == 0 else ""
    good = 'id="findings._area.data"' in drawn and 'id="findings._area.vault"' not in drawn
    print(f"{'PASS' if good else 'FAIL'}  an area with no findings gets no heading")
    ok_all &= good
    code, out = validate(GOOD, ())
    good = code == 2 and ("pass  export" in out) == DRAWIO.exists()
    print(f"{'PASS' if good else 'FAIL'}  good fixture validates (exit {code}: INCOMPLETE, the verifiers are skipped"
          f"{'' if DRAWIO.exists() else ' and draw.io is not installed'})")
    ok_all &= good
    if not good:
        print(out)
    for name, (mut, want) in BUILD_REFUSALS.items():
        d = variant(name)
        if mut:
            mut(d)
            backdate_model(d)
        else:  # stale: the model changes after the verifier ran
            time.sleep(0.01)
            t = time.time() + 60
            os.utime(d / "model/backend.json", (t, t))
        code, out = build(d)
        good = code == 1 and want in out and "BUILD REFUSED" in out
        ok_all &= good
        line = next((ln.strip() for ln in out.splitlines() if want in ln), out.strip().splitlines()[-1] if out else "")
        print(f"{'PASS' if good else 'FAIL'}  build refuses {name}: {line[:150]}")
    for name, (mut, want) in VALIDATE_REFUSALS.items():
        d = variant(name)
        mut(d)
        bcode, bout = build(d)
        code, out = validate(d)
        good = bcode == 0 and code == 1 and want in out
        ok_all &= good
        line = next((ln.strip() for ln in out.splitlines() if want in ln), out.strip().splitlines()[-1])
        print(f"{'PASS' if good else 'FAIL'}  validate refuses {name} (build ok: {bcode == 0}): {line[:150]}")
    for name, (mut, want) in RENDER_REFUSALS.items() if DRAWIO.exists() else ():
        d = variant(name)
        mut(d)
        code, out = validate(d, ())
        good = code == 1 and want in out
        ok_all &= good
        line = next((ln.strip() for ln in out.splitlines() if want in ln), out[-600:])
        print(f"{'PASS' if good else 'FAIL'}  validate refuses drawing {name}: {line[:150]}")
    for name, (fn, want) in TAMPERS.items():
        d = variant(name)
        shutil.copy(GOOD / "out.drawio", d / "out.drawio")
        tamper_xml(d, fn)
        code, out = validate(d, ["--no-build", "--no-export"])
        good = code == 1 and want in out
        ok_all &= good
        line = next((ln.strip() for ln in out.splitlines() if want in ln), out.strip().splitlines()[-1])
        print(f"{'PASS' if good else 'FAIL'}  validate refuses tampered {name}: {line[:150]}")
    print("ALL PASS" if ok_all else "SOME TESTS FAILED")
    return 0 if ok_all else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    finally:
        if "--keep" in sys.argv:
            print(f"kept {FX}")
        else:
            shutil.rmtree(FX, ignore_errors=True)
