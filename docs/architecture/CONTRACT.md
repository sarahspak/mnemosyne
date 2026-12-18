# Architecture diagram: build contract

The rules and file formats behind the diagram. To read or rebuild it, start with [README.md](README.md). Scratch
paths and the names BE, FE, DG and Lead are from the first build, by three agents and a lead.

Goal: a draw.io architecture diagram of Mnemosyne for a principal engineer's design review, where **every
box, arrow, number and claim on it is checked by code**. Nothing is drawn because someone believes it. If a
check can't be written for a claim, the claim does not go on the diagram.

This file was the contract between the three builders and the lead (2026-12-17).

## How it fits together

```
code + a running sandbox ──► verifiers ──► results/*.json ─┐
model/*.json (what we claim) ──────────────────────────────┼─► build.py ──► mnemosyne.drawio ──► draw.io export (svg/png)
tools/arch/layout.json (where things sit) ─────────────────┘                     │
                                                         validate.py runs it all, re-checks the .drawio, writes VALIDATION.md
```

- **Model** (`docs/architecture/model/*.json`): the claims. Nodes, edges, flows, invariants, each with
  evidence (file + anchor text) and the ids of the checks that prove it.
- **Verifiers** check the model against the code and against a running sandbox server, and write
  `docs/architecture/results/*.json`. A verifier also checks the model is **complete** (see below), so a
  missing module or route fails the run, not only a wrong one.
- **build.py** turns model + results + layout into `docs/architecture/mnemosyne.drawio`. It refuses to build
  if any element lacks a passing check, an evidence anchor is not found, an id is unknown or duplicated, or a
  label contains a number that didn't come from a measurement placeholder.
- **validate.py** runs both verifiers, then build.py, then re-parses the .drawio and checks it (well-formed
  mxGraph, every cell carries its checks, no overlapping boxes, labels fit), exports every page with the
  draw.io CLI, checks each export contains every label, and writes `docs/architecture/VALIDATION.md`.

## Who owns what (only edit your own files)

| Owner | Files |
|---|---|
| **BE** (backend and system) | `docs/architecture/model/backend.json`, `tools/arch/verify_backend.py`, `tools/arch/sandbox.py`, `tools/arch/gen_backend_model.py` (writes `backend.json`), `docs/architecture/results/backend.json` (generated) |
| **FE** (front end and flows) | `docs/architecture/model/frontend.json`, `tools/arch/verify_frontend.mjs`, `tools/cdp.mjs` (extend it, stay backward compatible), `docs/architecture/results/frontend.json` (generated) |
| **DG** (diagram) | `tools/arch/build.py`, `tools/arch/metrics.py` (text widths), `tools/arch/layout.json`, `tools/arch/validate.py`, `docs/architecture/mnemosyne.drawio` and `docs/architecture/export/` (generated), `docs/architecture/VALIDATION.md` (generated) |
| **Lead** | this file, `docs/architecture/README.md`, `docs/ARCHITECTURE.md`, `docs/IMPLEMENTED.md`, commits |

Nobody commits. The lead integrates and commits.

## Pages (draw.io tabs) and owners

| Page id | Title | Model owner | Shows |
|---|---|---|---|
| `context` | System context | BE | the user, the browser, the server process, everything outside the repo it touches: T7 bounces (read-only), T7 Ableton projects, the vault and the `shoebox` CLI, ffmpeg, macOS `open`, `models/hf` |
| `backend` | Backend components | BE | `run.sh` stages in order, the server's modules and their imports, which routes go to which module, the CLAP helper subprocess, which module reads or writes which store |
| `data` | Data and storage | BE | every store under `data/` and `models/`, SQLite tables and columns, JSON files, embeddings and fingerprints, who writes and who reads each |
| `frontend` | Front-end components | FE | `index.html`, every `web/*.js` module and its imports, the store/event bus, which module calls which endpoint, vendored d3, Web Audio |
| `flows` | Key runtime flows | FE | 4 to 6 sequences, each recorded from real traffic: page load; click a dot (play); search (CLAP helper); same-song decision then families recomputed; island/state save; adopt into a shoebox (preview, then confirm, then vault write) |
| `invariants` | Guarantees and trust boundaries | BE | each guarantee with the test that proves it: originals read-only, loopback-only bind, vault writes only through `vault.py` and only after preview, path-traversal guards, offline model load, dependencies in the repo |
| `measurements` | Measured | BE (FE may add) | scale and speed: files, songs, families, windows; startup per stage; families compute p50/p95; search cold and warm; memory of server and CLAP helper; data sizes |

| `findings` | Review findings | BE and FE | added 2026-12-17 after the first pass: defects and risks the verifiers found, each a `finding:<name>` element whose checks **reproduce** it (the check passes when the behaviour is observed); one shown only by a static check says "read from the code". No severity or advice on the diagram: those are opinions and go in README.md's review notes |

Each page gets a footer built by build.py: commit, when it was checked, and how many checks passed.

### Findings (added after the first pass)

A finding is listed under `"findings"` in a model file. It uses the invariant schema plus `"area"` (`backend`,
`frontend`, `data` or `vault`) and `"pages": ["findings"]`. Its `label` says what happens, plainly, with numbers
from placeholders (e.g. "{m:state.concurrent_put_errors} of {m:state.concurrent_puts} simultaneous saves of
state.json fail with 500"). A finding whose only evidence is reading the code is allowed only if its check is
a static check that proves the code path exists (say so in `how`); prefer reproducing it in the sandbox.
Findings in docs (not the system), such as a stale table in ARCHITECTURE.md, are not findings: the lead
fixes the doc.

Results files may carry extra keys that start with `_` (e.g. `_summary`, `_findings`); build.py ignores them
without a warning.

Anything a model or a test depends on lives in the repo: if a model file is generated by a script, that script
lives in `tools/arch/` and the README says so. Fixture tests for build.py and validate.py live in
`tools/arch/tests/`.

## Ids (one namespace across all model files; build fails on unknown or duplicate ids)

- `actor:user`, `ext:browser`, `ext:t7-bounces`, `ext:t7-ableton`, `ext:vault`, `ext:shoebox-cli`, `ext:ffmpeg`, `ext:macos-open`
- `proc:run.sh`, `proc:server`, `proc:clap-helper`
- `py:<module>` for `bounce/<module>.py` (e.g. `py:server`, `py:clap_helper`)
- `api:<METHOD> <path>` exactly as served, with path parts as `<id>` and `<box>`, e.g. `api:GET /api/files/<id>`,
  `api:POST /api/shoeboxes/<box>/drop`, `api:POST /api/decide`, `api:GET /api/families`
- `store:<path>` relative to the repo, folders end in `/`: `store:data/archive.sqlite`, `store:data/decisions.json`,
  `store:data/state.json`, `store:data/clap/`, `store:data/fingerprints/`, `store:data/cache/`, `store:models/hf/`,
  `store:ignore.txt`. SQLite tables: `table:<name>` (e.g. `table:files`)
- `js:<stem>` for `web/<stem>.js`, `web:index.html`, `web:vendor/d3`, `web:css` (all stylesheets as one node)
- `flow:<name>`, `inv:<name>`, `grp:<page>.<name>` (containers), `note:<page>.<name>`
- Edges: `edge:<from>-><to>` plus `#<n>` if two edges join the same pair
- Check ids: `be:<name>` (from verify_backend.py) and `fe:<name>` (from verify_frontend.mjs)
- Measurement ids: `m:<name>` (e.g. `m:files.indexed`, `m:startup.embed_s`)

FE may refer to BE's ids (and the reverse). Read the other model file before using an id from it.

## Model file schema (`docs/architecture/model/<owner>.json`)

```json
{
  "owner": "backend",
  "nodes": [{
    "id": "py:server",
    "pages": ["backend", "context"],
    "group": "grp:backend.server",
    "kind": "actor | external | process | module | endpoint | store | table | group | note | invariant",
    "label": "server.py",
    "detail": "ThreadingHTTPServer · 127.0.0.1:{m:server.port}",
    "evidence": [{"file": "bounce/server.py", "anchor": "ThreadingHTTPServer((\"127.0.0.1\""}],
    "checks": ["be:server.bind-loopback"]
  }],
  "edges": [{
    "id": "edge:py:server->py:families",
    "pages": ["backend"],
    "from": "py:server", "to": "py:families",
    "kind": "import | call | http | spawn | ipc | read | write | exec",
    "label": "families.handle()",
    "evidence": [{"file": "bounce/server.py", "anchor": "families.handle(method, path, body, all_files)"}],
    "checks": ["be:imports.py"]
  }],
  "flows": [{
    "id": "flow:search",
    "pages": ["flows"],
    "title": "Search by sound",
    "trigger": "type a query and press Enter",
    "lanes": ["actor:user", "js:search", "py:server", "py:clap", "proc:clap-helper", "store:data/clap/"],
    "steps": [{"from": "js:search", "to": "py:server", "label": "POST /api/search", "kind": "http",
               "evidence": [...], "checks": ["fe:flow.search.request"]}]
  }],
  "invariants": [{
    "id": "inv:originals-read-only",
    "pages": ["invariants"],
    "label": "Originals on the T7 are never written",
    "detail": "{m:t7.files_checked} files: size and mtime identical before and after a full sandbox session",
    "evidence": [...], "checks": ["be:inv.t7-unchanged"]
  }],
  "omitted": [{"what": "edge:py:*->py:config", "reason": "every module imports config; shown once as a note", "checks": ["be:imports.py"]}]
}
```

Rules:
- **Evidence** is `{file, anchor}`. `file` is relative to the repo and `anchor` is literal text that must occur
  in it; build.py finds the line number, so evidence can't go stale silently. Pick anchors that occur once.
- **Every** node, edge, flow step and invariant lists at least one check, and every check must pass.
  `kind: group` and `kind: note` nodes may have `"checks": []` only if their text makes no claim.
- **No typed numbers.** A number in a label or detail comes from a `{m:<id>}` placeholder, filled from the
  results files. (Port 8417 too: measure it. Constants in code count as measurements when a check reads them.)
- **Completeness is checked**, not hoped for. The owning verifier fails unless:
  - BE: every `bounce/*.py` module (not `__init__`) is a `py:` node; every import between them is an
    `import` edge or covered by an `omitted` entry; every route the server answers (enumerated from the code,
    including `families.GET_ROUTES` / `POST_ROUTES`) is an `api:` node and every `api:` node is a real route;
    every path in `config.py` is a `store:` or `ext:` node; every SQLite table is a `table:` node.
  - FE: every `web/*.js` module is a `js:` node; every static import is an edge or omitted; every endpoint
    the front end calls (from the source and from recorded traffic) is an existing `api:` node; every `api:`
    node is called by some `js:` module or listed in `omitted` with why (e.g. called only by curl).
- Privacy: no song titles, bounce file names, shoebox names or vault text anywhere in model, results, diagram
  or exports. Use counts, ids of code, and generic paths. (Shoeboxes are private.)

## Results file schema (`docs/architecture/results/<owner>.json`, written by the verifier)

```json
{
  "owner": "backend",
  "tool": "tools/arch/verify_backend.py",
  "commit": "8d4cb01", "dirty": false,
  "ran_at": "2026-12-17T15:04:05-08:00",
  "checks": [{"id": "be:server.bind-loopback", "ok": true, "method": "static | runtime | measure",
              "how": "one line: what the code did", "expected": "127.0.0.1", "observed": "127.0.0.1"}],
  "measurements": {"m:files.indexed": {"value": 376, "unit": "files", "how": "SELECT count(*) FROM files on the sandbox copy"}}
}
```

A verifier exits non-zero if any check fails, and still writes the file so the failures are visible.

## The sandbox (BE writes it first: FE depends on it)

Never touch the real `data/`, the real vault (`~/Documents/Art`), the `shoebox` CLI's real state, or the
server on port 8417 (it is the user's running app). All runtime checks use `tools/arch/sandbox.py`:

```
uv run python tools/arch/sandbox.py up [--work DIR]
   → prints ONE JSON line: {"url": "http://127.0.0.1:<port>/", "port": <port>, "pid": <server pid>, "work": DIR,
     "data": DIR/data, "vault": DIR/vault, "open_log": DIR/open.log, "t7_before": DIR/t7-before.json}
uv run python tools/arch/sandbox.py down --work DIR [--keep]
   → stops the server (and the CLAP helper), snapshots the T7 again, prints ONE JSON line:
     {"t7_unchanged": true, "files_checked": <n>, "changed": []}, removes DIR unless --keep
```

What `up` does: copies `data/` into DIR; makes a synthetic fixture vault (a `Shoeboxes/` folder with one fake
box in the format `vault.py` expects, and nothing from the real vault); puts a stub `open` first on PATH that
appends its arguments to `open.log` instead of opening Finder or Ableton; points `SHOEBOX_STATE` into DIR;
decides from reading the `shoebox` CLI's source whether running the real CLI against the fixture is fully
isolated, and if not uses a stub via `BOUNCE_SHOEBOX_CLI` (say which in the check's `how`); picks a free port
that is not 8417; snapshots `/Volumes/T7/01_bounced_audio` (relative path, size, mtime_ns) to `t7_before`;
starts `python -m bounce.server` with `BOUNCE_PORT`, `BOUNCE_DATA`, `BOUNCE_VAULT`, `SHOEBOX_STATE` (and
`BOUNCE_SHOEBOX_CLI` if stubbed); waits until `/api/files` answers. Default DIR: a new folder under `$TMPDIR`.

## Working rules

- Scratch folders: BE `/private/tmp/claude-501/s/041599549766/scratchpad/arch/be`, FE `…/arch/fe`, DG `…/arch/dg`.
- Run Python with `uv run python …` from the repo. Node is v24. macOS has no `timeout` command.
- Drive the browser only with `tools/cdp.mjs` (headless Chrome). Never use the claude-in-chrome tools.
- `rm -rf` with a variable is blocked: use literal absolute paths or `"${S:?}"`.
- Don't change app code (`bounce/`, `web/`). If you find a bug, report it; don't fix it.
- The T7 must stay read-only; `sandbox.py down` proves it for every runtime session.
