"""Do the verifiers catch a wrong diagram? Break the app on purpose, in a throwaway clone, and see.

    uv run python tools/arch/tests/mutations.py

Each mutation changes a line or two of app code in the clone, so one claim on the diagram is no longer true. The
verifier must then fail, and fail the check named here. The last group fixes a bug instead: a finding on the
diagram must go stale when the bug is gone. The repo, the real data/, the vault and port 8417 are not touched, and
no mutation that would write to the T7 or listen on the network is ever run: those are static-only.
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
BE, FE = "verify_backend.py", "verify_frontend.mjs"
SRV, FAM, VAULT, BOX = "bounce/server.py", "bounce/families.py", "bounce/vault.py", "bounce/shoeboxes.py"
NEW = None  # old text None: the file is new

# name: (verifier, static only, file, old, new, check that must fail)
MUTATIONS = {
    "listens on every address": (BE, True, SRV, '("127.0.0.1", config.PORT)', '("0.0.0.0", config.PORT)', "be:server.bind-loopback"),
    "a route nobody drew": (BE, True, SRV, '"files/*": "GET"', '"files/*": "GET DELETE"', "be:routes.complete"),
    "a module nobody drew": (BE, True, "bounce/extra.py", NEW, "X = 1\n", "be:modules.complete"),
    "an import nobody drew": (BE, True, "bounce/names.py", NEW, "\nfrom . import vault  # noqa\n", "be:imports.py"),
    "scan writes to the T7": (BE, True, "bounce/scan.py", NEW, '\n\ndef mark():\n    (config.AUDIO_ROOT / "x").write_text("x")\n', "be:inv.no-t7-write-sites"),
    "decisions written in place": (BE, True, FAM, "    tmp.write_text(json.dumps(d, indent=1))\n    tmp.replace(p)\n", "    p.write_text(json.dumps(d, indent=1))\n", "be:atomic.writes"),
    "CLAP may go online": (BE, True, "bounce/clap.py", '"HF_HUB_OFFLINE": "1", ', "", "be:clap.offline-env"),
    "vault-file guard removed": (BE, False, SRV, "if p.parent != d:", "if False:", "be:rt.vault-file-traversal"),
    "static guard removed": (BE, False, SRV, "if base.resolve() not in p.parents and p != base.resolve():", "if False:", "be:rt.static-traversal"),
    "a preview writes its line": (BE, False, BOX, '    return {"token": token, "box": box, "writes": vault.look(box, [item])}', '    vault.add_lines(box, [item])\n    return {"token": token, "box": box, "writes": vault.look(box, [item])}', "be:box.drop-as-shown"),
    "a write without a valid token": (BE, False, BOX, "plan = _plans.pop(token, None) if isinstance(token, str) else None", "plan = _plans.get(token) or (list(_plans.values()) or [None])[-1]", "be:box.token-once"),
    "no lock around a vault write": (BE, False, VAULT, "lock = threading.RLock()", "import contextlib\nlock = contextlib.nullcontext()", "be:box.no-line-lost"),
    "any site may change the folder": (BE, False, SRV, 'return self.headers.get("Host") in hosts and (origin is None or origin in {f"http://{h}" for h in hosts})', "return True", "be:lib.local-only"),
    "a missing folder empties the index": (BE, False, "bounce/scan.py", '        sys.exit(gone_msg if config.AUDIO_ROOT else "no folder chosen yet")\n', '        db = connect()\n        db.execute("UPDATE files SET missing=1")\n        db.commit()\n        sys.exit(gone_msg if config.AUDIO_ROOT else "no folder chosen yet")\n', "be:lib.folder-missing"),
    "a front-end module nobody drew": (FE, True, "web/extra.js", NEW, "export const x = 1;\n", "fe:model.js-nodes"),
    "an event nobody hears": (FE, True, "web/map.js", '  on("boxes", linkBoxes);\n', "", "fe:events.boxes"),
    "decisions don't refresh the page": (FE, False, "web/store.js", "export async function reloadFamilies() {", "export async function reloadFamilies() {\n  return;", "fe:flow.adopt.reload"),
    "the button stays on for the old lines": (FE, False, "web/writes.js", '    turn++;\n    off();\n    say("");\n', '    turn++;\n    say("");\n', "fe:guard.unseen"),
    # fixing a bug must make its finding fail, so the diagram can't keep showing it
    "FIXED: state.json race": (BE, False, SRV, 'tmp = p.with_suffix(".tmp")', 'import uuid; tmp = p.with_suffix("." + uuid.uuid4().hex)', "be:finding.state-put-race"),
    "FIXED: lost searches": (BE, False, "bounce/clap.py", "def _text_vec(q, model):", "_text_lock = threading.Lock()\n\n\ndef _text_vec(q, model):\n    with _text_lock:\n        return _cached_vec(q, model)\n\n\ndef _cached_vec(q, model):", "be:finding.text-cache-lost-updates"),
}


def run(clone, verifier, static):
    cmd = ["uv", "run", "python", f"tools/arch/{verifier}"] if verifier == BE else ["node", f"tools/arch/{verifier}"]
    cmd += (["--static-only"] if verifier == BE else ["--static"]) if static else []
    out = clone / "docs/architecture/results" / ("backend.json" if verifier == BE else "frontend.json")
    out.unlink(missing_ok=True)
    r = subprocess.run(cmd, cwd=clone, capture_output=True, text=True, timeout=600)
    if not out.exists():
        return r.returncode, {}, (r.stdout + r.stderr)[-400:]
    return r.returncode, {c["id"]: c["ok"] for c in json.loads(out.read_text())["checks"]}, ""


def main():
    only = sys.argv[1:]
    work = Path(tempfile.mkdtemp(prefix="arch-mutations-"))
    clone, ok_all = work / "mnemosyne", True
    try:
        subprocess.run(["cp", "-Rc", str(ROOT), str(clone)], check=True)  # -c: an APFS clone, takes no space
        base = {}
        for name, (verifier, static, file, old, new, check) in MUTATIONS.items():
            if only and not any(o in name for o in only):
                continue
            if (verifier, static) not in base:  # the same run on unchanged code: the check must pass there
                base[verifier, static] = run(clone, verifier, static)[1]
            before = base[verifier, static].get(check)
            p = clone / file
            src = p.read_text() if p.exists() else None
            if old is not None and (src or "").count(old) != 1:
                print(f"FAIL  {name}: the text to change is not in {file} exactly once")
                ok_all = False
                continue
            p.write_text((src or "") + new if old is None else src.replace(old, new))
            code, checks, err = run(clone, verifier, static)
            p.unlink() if src is None else p.write_text(src)
            good = before is True and code != 0 and checks.get(check) is False
            ok_all &= good
            failed = [c for c, v in checks.items() if not v]
            print(f"{'PASS' if good else 'FAIL'}  {name}: {check} was {before}, now {checks.get(check)}; exit {code}; "
                  f"{len(failed)} failing {failed[:6]} {err}", flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print("ALL CAUGHT" if ok_all else "SOME NOT CAUGHT")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())
