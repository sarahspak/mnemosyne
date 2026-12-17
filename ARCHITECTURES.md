# Five architectures for the bounce archive (and a sixth that combines two)

Three agents brainstormed in parallel, each from one angle: **interaction** (how it feels minute to
minute), **data and intelligence** (where the truth lives, how files are understood) and **creative
workflow** (the ritual that turns a pile into an album). That gave twelve proposals. They fell into five
clusters with almost no overlap, so each prototype is one cluster, with its near-duplicates merged in.
All five sit behind one switcher (`./run.sh`, then http://localhost:8417), share one index of the
387 bounces, and differ in everything else.

| # | Prototype | The question it answers | Source of truth | Paradigm |
|---|-----------|-------------------------|-----------------|----------|
| 1 | **Jars** | Do sound folders work for me, and as real folders? | Folders of symlinks on the T7 (`11_sound_folders`) | Daily hand of cards, keyboard filing |
| 2 | **Sonar** | Can a model hear connections I can't name? | CLAP audio embeddings + saved text queries | Spatial map you listen to with the cursor |
| 3 | **Station** | Are albums sequenced rather than sorted? | Shows (running orders) as JSON + M3U | Lean-back radio, two decks |
| 4 | **Lineages** | How many real pieces are there, and which deserve a box? | A graph of links between files (fingerprints, versions, stems) | Version ladders on a timeline |
| 5 | **Compost** | Is the archive worth more as a pantry than a catalogue? | Harvested loops on disk with parent sidecars | Slice, audition, export |

## 1. Jars: the file system is the database
*Merged: Audible Crates (interaction) + Morning Dig (workflow) + Folders of links (data).*

A small daily dig: a hand of five cards ("on this day", two never heard, one near your fullest jar,
one wildcard). Each card is a whole version group. You file it into a jar by character with a number
key, audition a jar with Shift+number, or let it lie. Jars are real folders of symlinks on the T7, so
your sorting works in Finder and in Live's browser without the app. A jar that reaches eight
sketches rings: "Is this a record?"
- **Milyakov:** sound folders, keep 1–2%, albums growing out of full folders, old next to new.
- **Shoebox:** a ringing jar can become a box (dated with its oldest sketch) with every member dropped in.
- **Risk:** one home per file may feel wrong for hybrids (a grimes remix that's also ambient rock).

## 2. Sonar: a learned listening space
*Merged: Sonar (interaction) + CLAP listening map (data).*

Every bounce is a dot in a dark sea, placed by a CLAP model (it maps audio and text into one space).
Moving the cursor plays the nearest two or three files at once, panned by position, so your ear steers
your hand. You lasso islands (concepts, which can overlap) and search in words ("dusty dub chords, tape
hiss"). Sound folders become saved searches rather than places.
- **Milyakov:** connections noticed as material piles up, the concepts layer, old next to new.
- **Shoebox:** existing boxes are lit landmarks; drag a dot onto one to drop it in.
- **Risk:** the model's idea of "similar" may not match your taste; the switch to the plain
  librosa map lets you compare.

## 3. Station: the album is the set you played
*Merged: Night Shift Radio + Two Decks (interaction) + The Broadcast (workflow).*

Radio mode plays 25-second clips crossfaded, weighted to old and unheard material, and you only react
(keep, bury, "goes with the last one", stage a box). Decks mode offers five candidates for what comes
next, and the transitions you commit become a tape: a draft running order. Shows can be aired again and
exported as M3U.
- **Milyakov:** the radio show of unreleased sketches, ideas kept as audio, mixing eras.
- **Shoebox:** staged boxes and "aired on show N" lines, confirmed at the end of a session.
- **Risk:** lean-back listening may produce no decisions; unmastered bounces back to back can sound rough.

## 4. Lineages: the family tree of every song
*Merged: Lineage graph (data) + Lineages (workflow).*

Audio fingerprints and names link files into families: wav/mp3 twins, versions, stems that belong to a
mix, sections shared between songs, same Ableton project. Each family is a ladder on a 2019–2022+
timeline that shows how long it has been untouched. You A/B neighbouring versions at matched loudness,
star the best one, pick a next move, and adopt the family into a shoebox.
- **Milyakov:** tracks that change over years, releasing old recordings, working names → album names.
- **Shoebox:** the deliberate way to make boxes for old work: one family becomes one box, with every
  version under Production.
- **Risk:** common drum hits may create false links; it tells you whether you want to finish old pieces
  or only mine them.

## 5. Compost: the archive as a pantry
*From the workflow agent.*

Sketches untouched for six months go onto the heap. Harvest one and the server slices it into
bar-aligned loops and one-shot hits; audition them on pads and export the keepers as WAVs, named after
their parent, into a pantry on the T7 that Live can browse. A new piece made from compost gets a box
whose Threads list its parents.
- **Milyakov:** samples mostly his own, re-amping printed mixes, the 98% that isn't kept still feeds new work.
- **Risk:** automatic slices may sound crude.

## What building them showed (2026-12-16)
- **Jars:** a jar really is a folder of symlinks named `<date> <original name>`, created only on the first
  filing at `/Volumes/T7/11_sound_folders` (with a README). Membership is read back from the folders, so
  renaming or moving links in Finder carries over. Whether Live's browser follows the symlinks is untested.
- **Sonar:** `laion/larger_clap_music` was useless for text search (every prompt got nearly the same
  vector), so it uses `laion/clap-htsat-unfused`: 6,862 ten-second windows, embedded in 2.2 minutes.
  On rough checks its neighbours beat the librosa ones (versions of one idea in the top 5: 31% vs 27%;
  `kin_remix_draft2` → drafts 1, 4 and 3, where librosa finds unrelated tracks). It runs locally on
  the Mac GPU: torch and transformers are in the repo's uv environment and the weights (0.6 GB) are in
  `models/hf` (git-ignored), so it works offline and with the T7 unplugged (except for the audio itself).
- **Station:** the decks offer one version per idea and never repeat an idea already on the tape.
  Writes to the vault happen only from the wrap-up sheet, which previews every line.
- **Lineages:** the 387 bounces are **161 pieces**: 45 families with more than one file, plus 116 single
  sketches. That comes from 448 links: 165 version, 123 same-project, 92 stem-of, 54 shared-section and
  14 wav/mp3 twin. produce101 v1–v7 plus a topline bounce from three days later form one family.
- **Compost:** at 130 bpm a 4-bar loop is exactly 7.38 s, so slices are cut on the bar. Exports are 24-bit
  WAVs with a `_compost.json` sidecar, in `/Volumes/T7/12_compost/<parent>/`, a folder made only on the
  first export.

## 6. Constellations: Sonar's map with Lineages' families (2026-12-17)

Sarah liked Sonar's map and Lineages' families, so the sixth tab combines them. It adds a way to
connect songs by title. The agreed list and the build contract are in
`prototypes/06-constellations/REQUIREMENTS.md`.

- Every song is a cluster of its versions on the CLAP map, joined oldest to newest. Families start
  pulled together, and G spreads every dot to its own sound position. T switches to Lineages' timeline.
- Title connections: an exact core-title match with nothing else backing it up goes to a "same song?"
  queue, along with titles that contain one another, are a letter or two apart, or are initials ("htd" =
  "hands tied down"). Y joins, R joins and saves a title rule that also catches future bounces, N never
  asks again. On the first run there were 18 pairs, two of them obviously wrong.
- Islands (album ideas) and saved searches come from Sonar; freeze turns a search into an island.
- Built by three agents in parallel (backend and timeline, map and player, panels and queue), each owning
  its own files, against a shared store and an event contract. `tools/cdp.mjs` drives headless Chrome
  for tests, with a timeout on every step.

## Ideas not built as their own prototype
- **Plain-text ledger (data):** the vault is the database: every keep, discard and filing is an appended
  markdown line, and SQLite is only a cache rebuilt from it. It wasn't built because every prototype
  already writes to shoeboxes through one safe path, and giving it a folder in the vault would need your
  OK first. It's the strongest candidate for the *storage layer* of the real app, whichever UI wins.
- **Audible Crates, Morning Dig, Folders of links** → folded into Jars.
- **Night Shift Radio, Two Decks, The Broadcast** → folded into Station.
- **Lineage graph** → folded into Lineages. **CLAP listening map** → folded into Sonar.

## Shared foundation
- `bounce/scan.py`: read-only index of `/Volumes/T7/01_bounced_audio` → `data/archive.sqlite`. It parses
  dates (including `28nov20`, `8_18_20` and two-date names), bpm, keys (including `Emin_or_Amin`),
  versions, type words and an idea key; it matches 190 of 387 files to their Ableton project and links
  wav/mp3 twins.
- `bounce/analyze.py`: one listen per file with librosa: peaks, tempo, key, brightness, loudness, onset
  rate, a timbre vector, a t-SNE map and 12 nearest neighbours (about 3 minutes for 40 hours of audio).
- `bounce/vault.py`: reads shoeboxes; on a click only, it makes a box with your `shoebox new` and appends
  one line to a lid (bounces are linked with file://, never copied).
- `bounce/server.py`: switcher, prototypes, API. The switcher's notes panel keeps your verdict on each
  prototype in `data/feedback.json`.
