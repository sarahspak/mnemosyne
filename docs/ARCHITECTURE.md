# Mnemosyne: how it works

A local web app: a Python server (standard library only, plus numpy and the analysis libraries) on
http://localhost:8417, bound to 127.0.0.1, and a front end in plain JavaScript modules with no build step
(d3 is vendored). It reads the audio in the folder the user chose and never writes there.
What it must do is in [REQUIREMENTS.md](REQUIREMENTS.md); what's done is in [IMPLEMENTED.md](IMPLEMENTED.md);
how it got here is in [HISTORY.md](HISTORY.md). The draw.io diagrams for a design review, each claim checked by
code, are in [architecture/](architecture/README.md); re-run `uv run python tools/arch/validate.py` after a change.

The name Mnemosyne (after Aby Warburg's Mnemosyne Atlas and the Greek goddess of memory) is in three places
in the code: the `APP_NAME` constant in `web/store.js`, and the `<title>` and the hud's `<h1>` in
`web/index.html`. The repo lives in `~/repos/mnemosyne`; the Python package is still called `bounce`.

## Layout

```
README.md  AGENTS.md  CLAUDE.md (@AGENTS.md)  ignore.txt  run.sh  pyproject.toml  uv.lock
docs/      REQUIREMENTS.md  IMPLEMENTED.md  ARCHITECTURE.md  HISTORY.md
bounce/    the Python back end (run each script with `uv run python -m bounce.<name>`)
  config.py        paths and ports; every one can be overridden by an environment variable
  library.py       the audio folder: choosing, checking and switching it, and the job that reads a new one
  steps.py         shared by the steps: progress, files written whole, maps for tiny folders
  names.py         parses a file name: dates, bpm, key, version mark, type words, the core title (idea_key)
  scan.py          read-only walk of the audio folder → data/archive.sqlite; applies ignore.txt
  analyze.py       one listen per file with librosa: peaks, tempo, key, loudness, timbre, librosa map, neighbours
  fingerprint.py   audio fingerprints and which files share audio → data/fingerprints/
  embed.py         CLAP embeddings, the CLAP map and neighbours → data/clap/
  clap.py          the CLAP map and text search for the server; starts clap_helper.py
  clap_helper.py   long-lived process that turns search words into CLAP vectors
  links.py         evidence → links between files (build_links, fp_conf, fix_offsets)
  families.py      links + the user's decisions → families, the "same song?" queue, join, split, star, title, rules
  vault.py         reads shoeboxes; the only code that writes to the vault: one write at a time, each note replaced whole
  shoeboxes.py     what a write would be (the preview) and its one-time token; writes only what was previewed
  migrate.py       one-time move of the prototype-era data folders (safe to re-run)
  server.py        the HTTP server: the API under /api/ and the static files in web/
web/       the front end
  index.html  app.js  store.js  lib.js  library.js (the first screen and the folder dialog)
  writes.js (the Adopt and drop sheets)  map.js  player.js  search.js  islands.js  list.js  panel.js  queue.js  timeline.js  rules.js
  style.css  map.css  panels.css  timeline.css  library.css  vendor/d3-7.9.0.min.js
tools/cdp.mjs   drives headless Chrome for tests
tools/demo_library.py  tools/screenshots.mjs   an invented library, and the README's pictures of it
models/hf/      CLAP weights, about 0.6 GB (git-ignored)
data/           everything the app writes (git-ignored)
```

## Startup (`run.sh`)

`./run.sh` runs these in order, then serves the app. Steps 2–5 run only when a folder has been chosen and is there;
the app starts either way.

1. `bounce.migrate`: moves the old prototype data folders to the new names if they're still there, and writes
   `settings.json` for an archive from before folders could be chosen.
2. `bounce.scan`: indexes new and changed bounces.
3. `bounce.analyze`: analyses files not analysed yet, then rebuilds the librosa map and neighbours.
4. `bounce.fingerprint`: fingerprints new files and matches all pairs.
5. `bounce.embed`: embeds new files with CLAP, then rebuilds the CLAP map and neighbours.
6. `bounce.server`: serves http://localhost:8417.

Each step only does new work, so a normal start takes seconds. Nothing in it needs the internet: CLAP loads
its weights from `models/hf` with Hugging Face's offline mode on.

## Data (`data/`, git-ignored)

`settings.json` says which audio folder is in use and lists the ones used before: `{current, libraries: {id: {folder, dir}}}`.
Each folder is a **library** with its own copy of everything in the table below, so switching never mixes or loses
decisions. A library's files are in `data/libraries/<id>/`; an archive from before 2026-12-17 stays directly in `data/`
(`dir: "."`). `bounce/library.py` describes the API and the job: it reads the new folder as child processes, makes it
current only when that worked, then restarts the server in place so that no module keeps old paths. The server refuses
every request that changes something when it comes from another website.

An optional `"own_names": ["…"]` in `settings.json` lists words that turn up in the user's file names but say nothing about a
song, such as their own name. `names.py` skips them when it works out titles.

| Path | What's in it | Made by |
| --- | --- | --- |
| `archive.sqlite` | The index: `files` (path, parsed name fields, duration, matched Ableton project, mp3/wav twin), `features` (tempo, key, loudness, brightness, busiest point, librosa map position), `peaks` (1200 waveform peaks per file), `neighbors` (12 nearest by librosa) | scan, analyze |
| `cache/` | WAV copies of AIFF bounces, because Chrome can't play AIFF | server, on first play |
| `analyze.log` | analyze's log | analyze |
| `clap/` | `emb/<id>.npz` (per file: up to 24 ten-second windows, 512 numbers each), `windows.npy` + `windows.json` (all windows stacked), `files.npy` + `files.json` (one average per file), `clap_map.json` (t-SNE position per file, 0–1), `clap_neighbors.json` (12 nearest per file), `manifest.json` (model, counts), `text_cache.<model>.json` (search words already embedded, so saved searches run without the helper) | embed, clap |
| `fingerprints/` | `fp/<id>.npz` (each file's fingerprint) and `matches.json` (every pair that shares audio: hits, offset, span) | fingerprint |
| `decisions.json` | **The user's decisions**: `links` (`{"a\|b": "confirm" \| "reject"}`; joins, splits, queue answers and the panel's ✓/✗ all land here), `stars` (`{file id: when}`), `titles` (`{family id: display title}`), `adopted` (`{family id: {box, at}}`), `rules` (`[{id, from, to, created}]`) | families |
| `state.json` | UI state: `islands` (`[{id, name, members, col, created}]`) and `searches` (`[{id, name, q, pins, unpins, created}]`; recipes, not results) | the front end, through `PUT /api/state` |

A file's id is the first 10 hex characters of the SHA-1 of its path inside the chosen folder. So ids are
stable across rescans, but renaming or moving a bounce gives it a new id, and decisions about the
old id no longer apply to it.

Only `decisions.json` and `state.json` hold anything the user made. Everything else can be rebuilt from the
originals by `run.sh` (deleting `clap/` or `fingerprints/` means a few minutes of recomputing).

## How families are found

Families are **computed fresh on every load** from evidence; nothing about them is stored except the user's
decisions. A families call takes 10–15 ms (the queue about 25 ms), so there's no cache to go stale.

1. **Evidence → links** (`bounce/links.py`). Each kind of evidence gives a pair of files a confidence 0–1:
   - *fingerprints* (Shazam-style: spectrogram peaks paired into hashes; two files that share audio share
     many hashes at one time offset). Depending on how much is shared and where, a match counts as a
     *twin* (the same bounce twice), *stem-of* (a stem heard inside a mix), *version* (mostly the same
     audio) or *shared-section* (a passage reused);
   - *twins* from the index (same name, mp3 and wav): 0.98;
   - *version*: the same core title, 0.4, plus 0.15 if both are marked as versions, 0.15 for the same day,
     0.2 for the same Ableton project and 0.1 for the same bpm (at most 0.95);
   - *stems*: stems bounced into one folder belong together (0.9), and the set belongs to its mix (0.9 if
     heard in it, else 0.75 by project, idea and date);
   - *same Ableton project*: mixes matched to one project, chained by date (0.6).

   A pair's confidence combines its evidence: 1 − (1 − c₁)(1 − c₂)…
2. **Title rules** (`bounce/families.py`): every file whose core title is either side of a rule
   ("htd = hands tied down") is chained together at 1.0. Rules are re-applied on every load, so future
   bounces join by themselves.
3. **The user's verdicts**: a confirmed pair counts as 1.0; a rejected pair never joins.
4. **Families**: links of 0.5 or more (and not rejected) join files, and each connected group is one
   family. Its id is its oldest mix's file id. mp3/wav twins collapse into one version ("rung"); stems hang
   off the version they belong to, or stay loose. Links of 0.15 to 0.5 to files outside the family are its
   "maybe" links (up to 6).
5. Titles, stars and adoptions are stored by file id and follow the family when it merges or its id
   changes.

**The "same song?" queue** is computed the same way, fresh, from the families: pairs of families with the
same core title (and nothing else joining them), one title inside the other, titles a letter or two apart,
or initials. Each gets a score from bpm, Ableton project, dates and any weak link between them. A family pair
the user has rejected never comes back. Y writes a `confirm`, N a `reject`, R a `confirm` plus a rule.

## API (all under `/api/`)

Files, audio and the vault:

| Method and path | What it does |
| --- | --- |
| `GET files` | every indexed file, with parsed name fields, features and the boxes linking to it |
| `GET files/<id>` | one file, plus its 12 nearest neighbours |
| `GET audio/<id>` | the audio (HTTP Range, so the player can seek); AIFF is served as a cached WAV |
| `GET peaks/<id>` | 1200 waveform peaks, 0–255 |
| `GET shoeboxes` | every box: stage, bpm, key, feeling, items, linked file paths |
| `POST shoeboxes/preview` | `{do: "drop", box, file_id, why?}` or `{do: "adopt", family, title, date, …}` → `{token, box, writes: [{section, line, there}]}`, and for an adopt `note` (the whole new note) and `log` (the lines for `LOG.md`); writes nothing |
| `POST shoeboxes/write` | `{token}`: writes exactly what that preview said, once. 410: the token is used, unknown or over 15 minutes old. 409: the box came or went since. 500: what was written and what wasn't |
| `GET vault-file?box=&file=` | a file inside a box (e.g. its cover) |
| `POST reveal/<id>` | shows the bounce in Finder |
| `POST open-als/<id>` | opens the matched Ableton set in Live |
| `GET state`, `PUT state` | `{islands, searches}` in `data/state.json` |

Families (`bounce/families.py`):

| Method and path | What it does |
| --- | --- |
| `GET families` | `{stats, families, file_family, ms}`. Each family: `id`, `title`, `auto_title`, `first`, `last`, `untouched_days`, `n_files`, `n_rungs`, `n_stems`, `rungs` [{ids, main, date, stems, next_link}], `loose_stems`, `links` [{a, b, type, conf, evidence [{type, conf, why}], verdict?}], `maybe` [{...link, from, to}], `star`, `boxes`, `adopted`, `projects`, `bpm`, `key`, `types`, `idea_keys`, `members` (every file id). `file_family` maps every file id to its family id. |
| `GET queue` | `{items: [{key, a: {family, file, title}, b, kind: "exact" \| "contains" \| "near" \| "initials", why, conf, rule: {from, to}}]}`, best first; `key` is `"<fileA>\|<fileB>"` |
| `POST decide` | `{pairs: [[a, b]], verdict: "confirm" \| "reject" \| "clear"}` (file ids) |
| `POST join` | `{a, b}` (any member file of each family): a confirmed link |
| `POST split` | `{ids: [...]}`: rejects every link between those files (with their twin and stems) and the rest of their family, and keeps the rest in one piece |
| `POST star` | `{family: [member ids], file}` |
| `POST title` | `{family, title}` (an empty title goes back to the one from the files) |
| `GET rules` | `{rules: [{id, from, to, created, n_files, keys}]}` |
| `POST rules` | `{from, to}` |
| `POST rules/delete` | `{id}` |

CLAP (`bounce/clap.py`):

| Method and path | What it does |
| --- | --- |
| `GET map` | `{clap: {id: [x, y]}, neighbors: {id: [[id, cos], ...]}, manifest}`, or `{clap: null}` before the first embed |
| `POST search` | `{q?, pins?[], unpins?[], k?}` → `{results: [{id, score, best_start, windows}], norm, best_start}`. Pins and unpins nudge the search toward or away from those files. |
| `GET search/status` | what's embedded, and whether the CLAP weights and the helper are there |

`GET /` serves `web/index.html`; any other path serves a static file from `web/`. The prototype-era routes
(`/prototypes.json`, `/p/...`, `/api/p/...`, `/api/state/<proto>`, `/api/feedback`, `/api/groups`) are gone.

## Front end (`web/`)

`app.js` loads everything (`loadAll()` in `store.js`), calls each module's `init()`, and owns the tabs and
the T / G / C / Esc keys. `lib.js` has the small helpers (`api.get("families")`, `api.post("join", {a, b})`,
`api.put("state", obj)`, `audioUrl`, `drawPeaks`, date and duration formats).

**Regions of the page** (`index.html`):

- `#sky`: the map (canvas, full screen). `#timeline`: the timeline, over the same area, shown when the view is "timeline".
- `#hud`, top left: the name, the G / T / C buttons and a count of bounces and songs.
- `#left`: tabs `#tab-families` (Songs), `#tab-queue` ("Same song?", with the count in `#qn`), `#tab-islands`,
  `#tab-searches`, `#tab-rules`. `window.showTab(name)` switches tabs.
- `#search`, right top: the search box and results. `#family`, right, below it: the selected family's panel.
- `#deck`, bottom centre: the player. `#toast`: short messages, through `toast(text, isError)` from `store.js`.
- Modals and popovers are appended to `document.body` and use the `.panel`, `.modal`, `.card` and `.btns`
  classes from `style.css`. Their ids are prefixed by module (`m-` map, player, search and islands;
  `p-` list, panel and queue; `b-` timeline and rules).

**Shared state** (`store.js`): `store` holds

- `files`, `byId` (Map), `families`, `famById` (Map), `famOf` (Map file id → family id), `stats`;
- `clap` ({file id: [x, y]} in 0–1, or null), `boxes` (shoeboxes);
- `state` ({islands, searches}, saved to `data/state.json`; call `saveState()` after changing it);
- `ui`: `selected` (family id or null), `focus` (file id or null), `view` ("map" | "timeline"),
  `layout` ("gathered" | "sound"), `mapBy` ("clap" | "librosa"), `search` (the search response, or null),
  `compare` ({a, b} family ids from the queue, or null).

`reloadFamilies()` fetches families again after any decision (the selection follows the focused file if its
family merged or split); `reloadBoxes()` does the same for shoeboxes.

**Events**: `on(event, fn)` / `emit(event, data)`.

| Event | Data | Sent through | Who sends it | Who listens |
| --- | --- | --- | --- | --- |
| `families` | — | `reloadFamilies()` | map, panel, queue, rules | app, list, map, panel, queue, rules, search, timeline |
| `select` | family id or null | `select(id)`, `reloadFamilies()` | app, list, map, panel, player, queue, rules, search, timeline | list, map, panel, queue, timeline |
| `focus` | file id or null | `focusFile(id)` | map, panel, player, search, timeline | map, panel, timeline |
| `search` | response or null | `setSearch(res)` | search | list, map, search |
| `state` | — | `saveState()` | islands, search | islands, search |
| `view` | "map" or "timeline" | `setView` | app (T) | app, map, timeline |
| `layout` | "gathered" or "sound" | `setLayout` | app (G) | app, map |
| `mapBy` | "clap" or "librosa" | `setMapBy` | app (C) | app, map |
| `compare` | {a, b} or null | `compare(a, b)` | map, queue | map |
| `playing` | {id, t, dur, playing} or null | `emit()` | player | panel, queue, timeline |
| `boxes` | — | `reloadBoxes()` | map, panel | map |

(Corrected 2026-12-17: `tools/arch/verify_frontend.mjs` reads this from the code.)

`playing` fires when playback changes (start, pause, next clip, stop), not continuously as the playhead moves.

**The player** (`player.js`), for every module:

- `play(id, at)`: plays a file in the deck from `at` seconds (default: its busiest point).
- `toggle()`, `stop()`, `current()` → {id, t, dur, playing} or null.
- `playLine(items, {clip: 15, fade: 1.5})`: `items` are `[{id, at}]`; plays each for `clip` seconds,
  crossfaded, emitting `playing` as it goes; returns `{stop()}`. Starting any other playback stops it.
- A gentle level match (quiet bounces up, loud ones down) applies to everything it plays.
- The map's hover voices go through the same audio graph and are silenced while the deck is playing.

**Keys** (ignored while typing in a field; most also ignored while a dialog is open):

| Key | Does | Module |
| --- | --- | --- |
| T | map / timeline | app |
| G | gathered / by sound | app |
| C | CLAP map / librosa map | app |
| Esc | close the player, unfreeze, end a comparison, deselect | app, map |
| Space | play / pause | map |
| M | mute hover | map |
| F | freeze the listening point | map |
| 0 | reset zoom | map |
| / | focus the search box (Enter searches) | search |
| ↑ ↓ or j k | previous / next song in the list (in the queue tab: previous / next pair) | list, queue |
| Tab | A/B between versions (in the queue tab with nothing selected: between the two songs) | panel, queue |
| S | star the focused version (the one last clicked or switched to with Tab) | panel |
| L | play the line | panel |
| Q | open / close the "same song?" tab | queue |
| Y / R / N | in the queue tab: same song / same song and make a rule / not the same | queue |

Mouse: hover to listen, click to play, scroll to zoom, drag empty space to pan; shift-drag a loop to make an
island; drag a dot onto a shoebox (drop it in), onto another song's dot (same song) or out of its cluster
into empty space (split it off).

## What the map is called

In data-visualisation terms the map is an **embedding map**: a t-SNE scatterplot of CLAP audio embeddings,
where closeness means the model hears the two bounces as similar (the librosa map is the same kind of plot,
from librosa's features). Each song's versions are joined oldest to newest, which makes each song a small
**connected scatterplot**. Taken whole it's a **node-link diagram**: bounces are nodes, versions are linked,
and in the gathered layout a **force-directed layout** (d3's force simulation) pulls each song's cluster
toward where its versions sound like on average while keeping clusters from overlapping. Informally, a
constellation map.

## Testing

Never test against the real `data/`, the real vault (`~/Documents/Art`) or the server on port 8417. Run your
own server on another port, pointed at copies in your scratch folder:

```
cd ~/repos/mnemosyne
cp -R data <scratch>/data                        # a few tens of MB
mkdir -p <scratch>/vault && cp -R ~/Documents/Art/{LOG.md,AGENTS.md,Shoeboxes} <scratch>/vault/
BOUNCE_PORT=<port> BOUNCE_DATA=<scratch>/data BOUNCE_VAULT=<scratch>/vault \
  SHOEBOX_STATE=<scratch>/shoebox-state uv run python -m bounce.server
```

`SHOEBOX_STATE` keeps the `shoebox` CLI's own state (its log and what it has seen) out of the test. Use a port
other than 8417 (8431–8439 have been used for tests). The audio itself is still read from the real folder, read-only. `BOUNCE_AUDIO_ROOT` points a test at another one.

Drive the page with `tools/cdp.mjs` (headless Chrome; every step times out after 15 s):

```js
import { launch } from "./tools/cdp.mjs";   // run from the repo
const b = await launch("http://localhost:<port>/", { width: 1600, height: 1000 });
await b.wait(1500);
await b.key("g"); await b.click(600, 400); await b.drag(500, 300, 700, 500, { shift: true });
console.log(await b.eval("document.title"));   // promises are awaited
await b.shot("/abs/path/shot.png");            // then look at it with the Read tool
console.log(b.errors);                         // console errors and uncaught exceptions
await b.close();
```

- Test hooks for `b.eval`: `(await import('/map.js')).where(fileId)` gives a dot's screen position (click
  there to play it), `dots()` lists every drawn dot (kind `rung` or `set`, stem counts), `famBox(famId)` a
  cluster's centre and radius; `(await import('/player.js')).current()` is what's playing;
  `(await import('/store.js')).store` holds the data and `store.ui` the selection. A row inside the panel may
  be below the fold: `scrollIntoView()` it before clicking.
- If there's a new data copy, run `uv run python -m bounce.migrate` and `uv run python -m bounce.scan` with
  `BOUNCE_DATA` pointing at it first, so the layout and the ignore list match the real app.
- Never use the Chrome extension (`mcp__claude-in-chrome`): agents hung in it for an hour.
- macOS has no `timeout` command. Wrap each run:
  `(node t.mjs & P=$!; for i in $(seq 1 120); do kill -0 $P 2>/dev/null || break; sleep 1; done; kill $P 2>/dev/null; wait $P)`.
- API checks with curl against your own port.
- Before calling a change done: no console errors, every requirement you touched exercised once, and the
  screenshots looked at. Then stop your server and delete your scratch copies.
