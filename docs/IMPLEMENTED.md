# Mnemosyne: what's implemented

The tracker of everything built, kept up to date with every change (see [AGENTS.md](../AGENTS.md)). The
numbers are the requirements in [REQUIREMENTS.md](REQUIREMENTS.md); how the pieces fit is in
[ARCHITECTURE.md](ARCHITECTURE.md).

**How to update it.** After every change: fix the requirement's row below (status, where, how it was
tested, gaps), add a dated line to the Log with the commit hash, and move anything fixed out of
"Known gaps / next". A new requirement gets a new row.

## Status

Status is **done**, **partly**, **in progress** (being built now) or **not yet**. "How tested" uses two labels:

- **E2E**: the lead's end-to-end run on 2026-12-17, in headless Chrome (`tools/cdp.mjs`) on copies of
  `data/` and the vault, with no console errors.
- **Builder**: the agent that built it exercised it in headless Chrome and with curl, on its own server
  and copies of the data and vault, on 2026-12-17.

| # | Requirement | Status | Where | How tested | Notes and gaps |
| --- | --- | --- | --- | --- | --- |
| 1 | Map placed by sound, year colours, zoom/pan, C switches CLAP/librosa | done | `web/map.js`, `web/app.js` (C); `bounce/clap.py` (`GET /api/map`), `bounce/analyze.py` (librosa map) | Builder; E2E (picking a song from the list zooms the map to it) | In tight clusters at normal zoom, version numbers overlap labels. |
| 2 | Hover plays nearest 2–3; click plays in the deck with a scrub bar; Space, M, F, Esc | done | `web/map.js` (hover voices, keys), `web/player.js` (deck) | Builder; E2E (click → play) | Hover sound comes back while the player is paused (it's only silenced while playing). The "click for sound" hint was only tested in headless Chrome. |
| 3 | Text search; results say which version and which 10 s matched; + and − nudge | done | `web/search.js`; `bounce/clap.py` (`POST /api/search`), `bounce/clap_helper.py` | Builder; E2E (a search gave 40 results grouped into 13 songs) | |
| 4 | Saved searches keep the recipe and re-run on the whole archive; listed, deletable | done | `web/search.js` (Searches tab); `data/state.json` via `GET/PUT /api/state` | Builder | |
| 5 | Freeze a search's results into an island | done | `web/search.js`, `web/islands.js` | Builder | |
| 6 | Islands: shift-drag lasso, named, overlapping, outlined, listed, deletable, click to focus | done | `web/islands.js`, `web/map.js` (lasso, outlines) | Builder; E2E (Islands tab) | |
| 7 | Shoeboxes on the right edge; dropping a dot shows the exact line, then appends it | done | `web/map.js`, `web/writes.js` (drop sheet); `bounce/shoeboxes.py`, `bounce/vault.py` (since 2026-12-18, see 29) | Builder, on a copy of the vault | |
| 8 | Families from shared audio, names, stems, Ableton projects; 0.5 joins | done | `bounce/links.py`, `bounce/families.py`, `bounce/fingerprint.py` | Builder (curl) | Computed fresh on every load; only the user's decisions are stored. |
| 9 | Families start gathered, clusters don't overlap; G spreads to sound positions and back | done | `web/map.js` (d3 force layout), `web/app.js` (G) | Builder; E2E (G) | |
| 10 | Each family a line oldest → newest; mp3/wav one dot (stems off the map since 2026-12-17, see 27) | done | `web/map.js` | Builder | Built with stems as small dots around their mix; taking them off is 27. |
| 11 | Song list: title search, sort by first / last touched / size, 2+ versions filter | done | `web/list.js` | Builder; E2E (picking from the list) | The list's sort and filter are remembered in the browser (localStorage), not in `data/`. |
| 12 | Selecting dims the rest and opens the panel: versions with dates, Tab A/B, S star, connections with reason and strength | done | `web/panel.js`, `web/store.js` (`select`); `bounce/families.py` (`POST /api/star`) | Builder; E2E (Tab A/B, S star) | A/B uses the player's general level match only; there's no extra loudness matching between the two versions. |
| 13 | Play the line (L): busiest 15 s of each version, crossfaded | done | `web/panel.js` (L, button), `web/player.js` (`playLine`) | Builder; E2E (L) | The `playing` event fires on changes only, not as a ticking playhead. |
| 14 | Weaker connections (0.15–0.5) dashed from the selected family; confirm/reject in the panel | done | `web/map.js` (dashed lines), `web/panel.js` (✓ / ✗); `bounce/families.py` (`maybe`, `POST /api/decide`) | Builder | A rejected link that other links still hold stays listed, struck through. |
| 15 | Adopt a family into a new shoebox, with a preview of the exact lines | done | `web/panel.js`, `web/writes.js` (adopt sheet); `bounce/shoeboxes.py`, `bounce/families.py` (`adopt`), `bounce/vault.py` (since 2026-12-18, see 29) | Builder, on a copy of the vault | |
| 16 | Timeline view (T), 2019–2022, shares the selection | done | `web/timeline.js`, `web/timeline.css`, `web/app.js` (T) | Builder; E2E (T; the timeline with the player open) | The ★ is small and the playing ring can cover it; versions on the same day overlap a little. |
| 17 | Same core title plus a version mark joins (GOLDEN / GOLDEN_V3) | done | `bounce/names.py` (core title = `idea_key`), `bounce/links.py` (version evidence) | Builder (curl) | |
| 18 | "Same song?" queue (exact, contains, near, initials); Y / R / N; rejected pairs never return | done | `bounce/families.py` (`GET /api/queue`), `web/queue.js` | Builder; E2E (Y joined "grimes remix" + "piano riff grimes"; N rejected "drumbeat" / "drumbeat"; R joined "htd remix" + "hands tied down") | Tab in the queue switches between the two songs without a time offset. The comparison shows only in the queue tab. |
| 19 | Manual connect by dragging dot onto dot; split by dragging out or "split off" | done | `web/map.js` (drag), `web/panel.js` (split off); `bounce/families.py` (`POST /api/join`, `/api/split`) | Builder | Splitting off a song's oldest version moves the selection to the split-off part. |
| 20 | Title rules join matching files, including future bounces; listed, deletable | done | `bounce/families.py` (rules), `web/rules.js` (Rules tab), `web/queue.js` (R) | Builder; E2E (R saved "htd = hands tied down", which caught 4 files; songs 161 → 159 on the copy; Rules tab) | |
| 21 | Rename a family's display title; files never renamed | done | `web/panel.js` (click the title); `bounce/families.py` (`POST /api/title`) | Builder | |
| 22 | Originals never written; decisions in `data/decisions.json`, islands and searches in `data/state.json`; vault only after a confirmed preview | done | `bounce/scan.py` (read-only), `bounce/families.py`, `bounce/server.py`, `bounce/vault.py`, `bounce/migrate.py` | Builder (all writes went to copies) | `data/` is backed up only by Time Machine. A bounce's id comes from its path, so renaming or moving it on the T7 loses decisions about it. |
| 23 | No new analysis: reuses the CLAP map and search and the fingerprints; runs at localhost:8417 | done | `bounce/clap.py`, `bounce/embed.py`, `bounce/fingerprint.py`, `run.sh` | Builder; E2E | |
| 24 | Works offline: CLAP weights in the repo | done | `models/hf` (git-ignored); `bounce/embed.py`, `bounce/clap.py` start CLAP in offline mode | Not tested with the network off | Since commit 17bc777 (2026-12-16). If `models/hf` is deleted, new text searches stop working until the weights are fetched again; the map and saved searches still work. |
| 25 | Bounces in `ignore.txt` left out entirely; files stay on the T7 | done | `ignore.txt`, `bounce/scan.py` (`ignore_patterns`, `is_ignored`; deletes their rows); `bounce/analyze.py`, `bounce/embed.py` rebuild the maps without them | The three patterns match exactly the 11 podcast files among the 387 indexed (checked 2026-12-17 against the index, read-only). Lead's final review on the real data (2026-12-17): after `./run.sh` the index has 376 files, the two podcast songs are gone from families, the queue and both maps, and the API returns none of them. | First use: Feeling Asian (7 files) and Minor Legends ep1 (4 files). |
| 26 | One app at localhost:8417, no switcher; the five prototypes removed | done | `web/index.html` (served at `/`), `bounce/server.py`; the prototypes are in git at 284d2d6 | E2E on the real server (2026-12-17): `/` serves Mnemosyne, old switcher URLs return 404, all 5 decisions carried over (3 joins, 2 rejects; 156 songs, 44 with versions), no console errors | Named Mnemosyne on 2026-12-17. |
| 27 | Stems off the map; a marker on versions with stems; clicking a version lists its stems in the panel to play; a stems-only song is one dot | done | `web/map.js` (no stem dots; ticks on versions with stems; one hollow dot per stems-only song, playing the stem nearest its centre), `web/player.js` (deck says "stem of <version>"), `web/panel.js` (stem chip per version; the focused version's stems open, each with ▶, short name, waveform, length) | Builders (map: 239 version dots + 2 stems-only dots, 0 stem dots; panel: VICTON stems, focus stays on the mix); E2E on the real server: clicking the VICTON mix lists its 31 stems, "chorus" plays, focus stays on the mix, the deck names the version | The mix named in the request, `20200912_…_VICTON.wav`, doesn't exist: the stems (folder `stems_for_phil/`, dated 0912) belong to `20200914_140bpm_whodoyouthinkyouare_Cmin_VICTON.mp3`, version 5. A lasso around a stems-only song's dot adds its representative stem to the island, so those songs can still go in an album idea. |
| 28 | Choose your own audio folder, in the app; each folder keeps its own decisions | done | `web/library.js` (first screen, dialog, progress), `bounce/library.py` (`/api/library…`), `bounce/config.py`, `bounce/migrate.py`, `run.sh` | Builders, in the sandbox: folders of 1, 2, 3 and 5 files, unreadable and missing ones, cancel and retry, switching back. Lead: old and new versions compared on copies of the real archive (files, songs, 441 links and decisions the same, before and after switching), and the README followed from a fresh clone | The real folder window was only tested with a stand-in. A renamed or moved folder counts as a new one, without its earlier decisions. |
| 29 | Nothing reaches a shoebox unseen, and nothing in one is lost | done | `bounce/shoeboxes.py` (preview and one-time token), `bounce/vault.py` (one write at a time, notes replaced whole), `bounce/server.py` (every changing request checked), `web/writes.js` (the sheets) | Builders: 1,200 overlapping writes, kills, full and read-only disks, other programs editing at the same moment, the original bug at several typing speeds. Lead: 60 writes at once, reused and made-up tokens, the old routes, requests from other sites, and the real archive compared before and after on copies | The sheet shows the whole new note, blank template included (2026-12-18). If another program saves an old copy over a note, the app's line can be lost; the app can't prevent that. |

## Log

Newest first.

- **2026-12-18**: the Adopt sheet shows the whole new note, blank template included, instead of a summary (requirement 29;
  commit: HASHNOTE). The checks compare the note in the vault with what was on screen, line for line.
- **2026-12-18**: requirement 29, safe shoebox writes (commit: d387cdc). A word that was in `names.py` for one person's file
  names moved to `own_names` in `data/settings.json`, which isn't in git; songs group the same.
- **2026-12-17**: requirement 28, choose your own audio folder (commit: dfd7c7d). The app starts without a folder or with
  the drive unplugged. Found by installing from scratch and fixed with it: subfolders by year or album no longer count as
  stems, missing ffmpeg or search model is said plainly, every year has a colour. New README for a wide audience, with
  pictures of an invented library (`tools/demo_library.py`). Personal names taken out of the docs.
- **2026-12-17**: pushed to a private GitHub repo. The commits were rewritten
  first to carry a GitHub no-reply address, so every commit ID changed; the IDs in these docs are the new ones.
- **2026-12-17**: architecture diagram for a design review (commit: 17f55a8; diagram and report generated in the
  commit after it). Eight draw.io pages in `docs/architecture/`, where every box, arrow and number has a check
  that passed (`tools/arch/validate.py`). No app code changed. Built by three agents in parallel; the lead added
  the shoebox write finding, the hand-off steps in the flows, and tests that break the app on purpose. The bugs
  it found are under "Known gaps / next". The events table in ARCHITECTURE.md was wrong and is corrected.
- **2026-12-17**: requirement 27 added (stems off the map, listed under their version in the panel);
  requirement 10 amended to match. Built by two agents in parallel (map, panel) and checked on the real server (commit: 2f713bc).
- **2026-12-17**: one app, named Mnemosyne (commit: 2f713bc). Repo renamed `~/repos/bounce-archive` → `~/repos/mnemosyne`; real `data/` migrated (all 5 decisions intact; backup in `data/decisions-backup-2026-12-17.json`); the old tabs' saved state moved to the Trash (`mnemosyne-old-prototype-state-2026-12-17`).
  - The combined tab became the whole app, served at `/` with no switcher (requirement 26). It was named
    Mnemosyne, after Aby Warburg's Mnemosyne Atlas and the Greek goddess of memory. The repo folder becomes
    `~/repos/mnemosyne`; the Python package stays `bounce`.
  - The five prototypes and the switcher deleted; they're recoverable from git at 284d2d6. Their Python moved
    into `bounce/` (`links.py`, `families.py`, `fingerprint.py`, `clap.py`, `clap_helper.py`, `embed.py`) and
    the front end into `web/`. The API moved from `/api/p/06-constellations/...` and `/api/p/02-sonar/...` to
    `/api/...`.
  - `ignore.txt` leaves out the Feeling Asian and Minor Legends podcast episodes (requirement 25).
  - Data moved by `bounce/migrate.py` (run by `run.sh` first): `data/02-sonar` → `data/clap`,
    `data/04-lineages` → `data/fingerprints`, `data/06-constellations/decisions.json` → `data/decisions.json`,
    `data/state/06-constellations.json` → `data/state.json`. The 5 decisions made in the tab (3 joins,
    2 rejects) carried over.
  - Docs: `README.md`, `AGENTS.md`, `CLAUDE.md`; the requirements moved to `docs/REQUIREMENTS.md` with a
    Vision paragraph; this tracker, `docs/ARCHITECTURE.md` and `docs/HISTORY.md` added.
- **2026-12-17**: the combined tab built, as "Constellations" (commit 284d2d6).
  - Built by three agents in parallel: backend + timeline + rules; map + player + search + islands;
    song list + family panel + same-song queue.
  - Lead fixes: a song picked from the list or timeline zooms the map to it; the timeline stays above the
    player; the test helper (`tools/cdp.mjs`) awaits promises.
  - Tested: each builder exercised its own requirements; the lead's end-to-end run is in the table above
    (E2E).
- **2026-12-16**: requirements for a combined tab agreed (the decisions and 1–24 in
  REQUIREMENTS.md); skeleton and build contract (commit 5aa0a69).
- **2026-12-16**: CLAP moved off the T7 scratch folder into the repo (`models/hf`, the repo's uv
  environment), because the T7 is removable and scratch can be wiped (commit 17bc777).
- **2026-12-16**: shared foundation (index of bounces, file-name parsing, librosa analysis, vault and
  shoebox writes, local server) and five throwaway prototypes behind a switcher: Jars, Sonar, Station,
  Lineages, Compost (commits 8708733 and 1436a6f).

## Known gaps / next

Found by the architecture checks on 2026-12-17, not fixed yet (details in
[architecture/README.md](architecture/README.md), "Review notes"):

- Overlapping saves of islands and searches can fail with an error (4, 6).
- A failed AIFF conversion leaves a broken copy that is then played from the cache.

Known before:

- In tight clusters at normal zoom, version numbers overlap labels (1).
- Hover sound returns while the player is paused; it's only silenced while playing (2).
- The sound-on hint was only tested in headless Chrome (2).
- A/B has no extra loudness matching between the two versions (12).
- Tab in the queue switches without a time offset (18).
- A rejected link that other links still hold stays listed, struck through (14).
- The queue comparison shows only in the queue tab (18).
- Splitting off a song's oldest version moves the selection to the split-off part (19).
- On the timeline the ★ is small and the playing ring can cover it, and same-day versions overlap a
  little (16).
- The `playing` event fires on changes only, not as a ticking playhead (13).
- `data/` (the user's decisions) isn't backed up except by Time Machine, and a bounce's id comes from its path, so
  renaming or moving a bounce loses decisions about it (22). The same goes for the whole folder (28).
- Offline use (24) hasn't been tested with the network actually off.
- Later, per the Vision: beyond songs, to papers, documents and ephemera.
