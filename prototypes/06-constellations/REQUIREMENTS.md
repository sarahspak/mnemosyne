# Constellations: requirements

Sonar's map with Lineages' families on it, plus connecting songs by title. Agreed with Sarah on
2026-12-16. Her decisions:

- Exact title matches that nothing else backs up go into the "same song?" queue; they don't join on their own.
- Families start pulled together; G spreads the dots out to where their sound puts them.
- Keep islands, and keep saved searches with freeze-to-island.
- No next-move marks.
- Keep Lineages' timeline, as a second view, instead of Sonar's year slider.

## The map (from Sonar)

1. Every bounce is a dot placed by how it sounds, coloured by year (Sonar's colours), with zoom and pan.
   C switches between the CLAP map and the librosa map.
2. Hovering plays the nearest 2–3 dots at once. Clicking plays one in the deck at the bottom, with a scrub
   bar. Space plays/pauses, M mutes hover, F freezes the listening point, Esc closes.
3. Text search ("dusty dub chords") lights up matching families. The results list says which version
   and which 10 seconds matched best. + and − on a result nudge the search toward or away from it.
4. Saved searches: saving keeps the recipe (name, words, + and − bounces), not the results. Opening one
   re-runs it on the whole archive, so new bounces that fit appear by themselves. Listed on the left,
   each can be deleted.
5. Freeze: turns a saved search's current results (or the search on screen) into an island.
6. Islands: shift-drag a loop around dots to make a named island, a fixed group you picked by hand
   (an album idea). Islands can overlap, are drawn as a soft outline around their dots, are listed on
   the left, can be deleted, and clicking one focuses the map on it.
7. Shoeboxes sit along the right edge of the map. Dropping a dot on one shows the exact line first, then
   appends it under "In the box".

## Families (from Lineages)

8. Families are found the same way as in Lineages: shared audio, names, stems and Ableton projects.
   Connections of strength 0.5 or more join files into one family.
9. Families start pulled together: each family is a tight cluster, placed where its versions sound like
   on average, and clusters don't overlap. G animates every dot out to its own sound position, and back.
10. Each family is drawn as a line through its versions, oldest to newest. Stems are small dots around
    their mix. mp3/wav copies of one bounce are one dot.
11. Family list on the left: search by title, sort by first date, last touched or size, and filter to
    songs with more than one version.
12. Selecting a family (on the map, the list or the timeline) dims everything else and opens its panel:
    each version with its date, A/B with Tab, star the best with S, and each connection with its reason
    ("same name, same day") and strength.
13. Play the line (L): the busiest 15 seconds of each version, oldest to newest, crossfaded.
14. Weaker possible connections (strength 0.15 to 0.5) show as dashed lines from the selected family.
    Each can be confirmed or rejected in the panel.
15. Adopt a family into a new shoebox, with Lineages' preview of the exact lines.
16. Timeline view (T): Lineages' timeline, every family as a row on a 2019–2022 strip with a dot for each
    version on its date. It shares the selection with the map.

## Connecting songs by title (new)

17. The same core title plus a version mark or other agreement joins, as in Lineages: GOLDEN and
    GOLDEN_V3 are one family. Version marks (v3, _2, final, new, edit, fixed), dates, bpm and key are
    stripped to get the core title.
18. "Same song?" queue, for pairs of families that might be one song:
    - the same core title with nothing else backing it up ("grimes remix" / "piano riff grimes")
    - one title containing the other ("tourist" / "tourist attempt drumsonly")
    - titles a letter or two apart ("max purr" / "maxpurring")
    - initials ("htd remix" / "hands tied down idm rmx")

    One key each: Y yes, R yes and remember it as a title rule, N no. A rejected pair never comes back.
19. Manual connect: drag a dot onto a dot of another family, confirm, and they're one song. Split: drag a
    version out of its cluster, or press "split off" on it in the panel.
20. Title rules ("htd = hands tied down", "manila grey = manila"): files whose core title matches a rule
    join automatically, including future bounces. Rules are listed, and each can be deleted.
21. Rename a family's display title. Files are never renamed.

## Same as everywhere else

22. The original bounces are never moved, renamed or written. Decisions live in `data/06-constellations/`;
    islands and saved searches in `data/state/06-constellations.json`. The vault is only written after a
    preview she confirms, through `bounce/vault.py` and the `shoebox` CLI.
23. A new tab at localhost:8417 (Alt+6). Sonar and Lineages stay as they are. No new analysis: it reuses
    Sonar's CLAP map and search and Lineages' audio fingerprints.
24. Works offline: CLAP's weights are in the repo (`models/hf`).

---

# Build contract (for the agents building it)

Three builders work in parallel. Each owns its files; nobody edits another builder's files. Shared
files (`index.html`, `style.css`, `store.js`, `app.js`) belong to the lead; ask in your final report if
you need a change there, or make the smallest possible addition and say so.

## Files and owners

| Owner | Files | Requirements |
| --- | --- | --- |
| lead | `meta.json`, `index.html`, `style.css`, `store.js`, `app.js`, this file | wiring, T/G/C keys, tabs |
| **backend** | `api.py`, `rules.js`, `timeline.js`, `timeline.css` | 8, 14 (data), 15 (preview), 16, 17, 18 (data), 19 (data), 20, 21, 22 |
| **map** | `map.js`, `player.js`, `search.js`, `islands.js`, `map.css` | 1–7, 9, 10, 14 (lines), 19 (drag), deck |
| **panels** | `list.js`, `panel.js`, `queue.js`, `panels.css` | 11, 12, 13 (button/key), 14 (confirm/reject), 15 (sheet), 18 (UI), 19 (split button), 21 (UI) |

Every JS module exports `init()`; `app.js` calls them after `loadAll()`. Reuse code freely from
`prototypes/02-sonar/sonar.js` (map, voices, deck, search, islands), `prototypes/04-lineages/app.js` and
`api.py` (families, ladder, A/B, adopt, timeline) and `prototypes/03-station/station.js` (crossfades).

## DOM regions (in index.html)

- `#sky` canvas, full screen: map.
- `#timeline` div over the same area, hidden unless view is "timeline": backend builder.
- `#hud` top left: title and the C / G / T buttons (lead).
- `#left` below the hud: tabs `#tab-families` (panels), `#tab-queue` (panels), `#tab-islands` (map),
  `#tab-searches` (map), `#tab-rules` (backend). The tab bar is the lead's; `#qn` in it shows the queue count
  (panels sets its text).
- `#search` right top: search box and results (map).
- `#family` right, below search: the selected family's panel (panels).
- `#deck` bottom centre: the player (map).
- Modals and popovers: each builder appends its own to `document.body`, ids prefixed `m-` (map), `p-`
  (panels), `b-` (backend). Use the `.panel`, `.modal`, `.card`, `.btns` classes from `style.css`.
- `toast(text, isError)` from `store.js` for short messages.

## Shared state and events (store.js)

`store` holds:

- `files`, `byId` (Map), `families`, `famById` (Map), `famOf` (Map file id → family id), `stats`
- `clap` ({file id: [x, y]} in 0..1 from Sonar, or null), `boxes` (shoeboxes)
- `state` ({islands: [], searches: []}, persisted; call `saveState()` after changing it)
- `ui`: `selected` (family id or null), `focus` (file id or null), `view` ("map" | "timeline"),
  `layout` ("gathered" | "sound"), `mapBy` ("clap" | "librosa"), `search` (Sonar's search response, or
  null), `compare` ({a, b} family ids from the queue, or null)

`on(event, fn)` / `emit(event, data)`. Events:

| event | data | who emits | who listens |
| --- | --- | --- | --- |
| `families` | — | store after `reloadFamilies()` | everyone |
| `select` | family id or null | anyone, via `select(id)` | map, list, panel, timeline |
| `focus` | file id or null | panel (A/B), map (click) via `focusFile(id)` | map, panel, timeline |
| `search` | response or null | search.js via `setSearch(res)` | map, list |
| `state` | — | after islands/searches change | map, islands, search |
| `view` | "map" or "timeline" | lead (T) | map, timeline |
| `layout` | "gathered" or "sound" | lead (G) | map |
| `mapBy` | "clap" or "librosa" | lead (C) | map |
| `compare` | {a, b} or null | queue via `compare(a, b)` | map, panel |
| `playing` | {id, t, dur, playing} or null | player | panel, timeline, map |
| `boxes` | — | after `reloadBoxes()` | map |

The player (`player.js`, map builder) exports, for everyone:

- `play(id, at)`: solo-play a file from `at` seconds (default: its busiest point) in the deck.
- `toggle()`, `stop()`, `current()` → {id, t, dur, playing} or null.
- `playLine(items, {clip: 15, fade: 1.5})`: items are `[{id, at}]`; plays each for `clip` seconds,
  crossfaded, and emits `playing` as it goes; returns `{stop()}`. Starting any other playback stops it.
- Hover voices are internal to the map, and are silenced while the deck plays.

## Keys

Ignore keys while focus is in an input or textarea. Owners:

- lead: T map/timeline, G gather/spread, C CLAP/librosa, Esc deselect (only if no modal is open).
- map: Space play/pause, M mute hover, F freeze listening point, 0 reset zoom, / focus search,
  shift-drag island, drag a dot (onto a shoebox: drop; onto another family's dot: same song; out of its
  cluster into empty space: split).
- panels: ↑/↓ or j/k previous/next family (in list order), Tab A/B, S star, L play the line,
  Q open the queue tab; in the queue tab, Y yes, R yes and make a rule, N no.

## Backend API: `/api/p/06-constellations/...`

- `GET families` → `{stats, families, file_family, ms}`. Each family is Lineages' shape (`id`, `title`,
  `auto_title`, `first`, `last`, `untouched_days`, `n_files`, `n_rungs`, `n_stems`, `rungs` [{ids, main,
  date, stems, next_link}], `loose_stems`, `links` [{a, b, type, conf, evidence [{type, conf, why}],
  verdict?}], `maybe` [{..link, from, to}], `star`, `boxes`, `adopted`, `projects`, `bpm`, `key`,
  `idea_keys`), minus `marks`/`visited`, plus `members` (all file ids). `file_family` maps every file
  id to its family id. A family's id is its oldest mix's file id.
- `GET queue` → `{items: [{key, a: {family, file, title}, b: {...}, kind: "exact" | "contains" | "near" |
  "initials", why, conf, rule: {from, to}}]}`, best first. `file` is the family's representative file
  (its oldest mix); `key` is `"<fileA>|<fileB>"`.
- `POST decide` `{pairs: [[a, b]], verdict: "confirm" | "reject" | "clear"}` (file ids), as in Lineages.
- `POST join` `{a, b}` (any member file of each family) → confirmed link.
- `POST split` `{ids: [...]}` → rejects every link between those files and the rest of their family.
- `POST star` `{family: [member ids], file}`; `POST title` `{family, title}`.
- `GET rules` → `{rules: [{id, from, to, created}]}`; `POST rules` `{from, to}`; `POST rules/delete` `{id}`.
- `POST adopt-preview`, `POST adopted`: as in Lineages.
- Search and the CLAP map come straight from Sonar: `POST /api/p/02-sonar/search`, `GET /api/p/02-sonar/map`.

## Testing

- Never test against the real `data/` or the real vault. Each builder runs its own server on its own port,
  pointed at its own copies:
  `BOUNCE_PORT=<port> BOUNCE_DATA=<copy of data/> BOUNCE_VAULT=<copy of the vault's LOG.md + Shoeboxes/> uv run python -m bounce.server`.
  Ports: backend 8431, map 8432, panels 8433.
- Drive the page with `tools/cdp.mjs` (headless Chrome, every step times out) and look at screenshots with
  the Read tool. **Don't use the Chrome extension's javascript tool**: builders hung in it for an hour.
  Wrap each node run with a time limit (`node test.mjs & P=$!; ... kill $P`); there's no `timeout`
  command on this Mac.
- Before reporting done: no console errors (`b.errors`), every requirement you own exercised once, and
  screenshots looked at.
