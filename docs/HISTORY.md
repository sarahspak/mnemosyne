# History: five prototypes, then one app

Mnemosyne started as five throwaway prototypes behind one switcher, each testing a different idea of
what the archive is. The owner picked the parts that worked, and on 2026-12-17 they were combined into one app and
the prototypes removed. All of them can be recovered from git at commit **284d2d6** (the last commit with
all five, plus the combined tab): `git show 284d2d6:<path>`, or a checkout in a separate folder. The old code
expects the old data folders (`data/02-sonar`, `data/04-lineages`, `data/06-constellations`, ...), so run it
only on a copy of `data/`, never the real one.

## How the five were chosen (2026-12-16)

Three agents brainstormed in parallel, each from one angle: interaction (how it feels minute to minute),
data (where the truth lives, how files are understood) and creative workflow (the ritual that turns a pile
into an album). Their twelve proposals fell into five clusters with almost no overlap, so each prototype was
one cluster. All five shared one index of the 387 bounces and differed in everything else.

| # | Prototype | The question it tested | Source of truth |
|---|-----------|------------------------|-----------------|
| 1 | **Jars** | Do sound folders work, and as real folders? | Folders of symlinks on the T7 (`11_sound_folders`) |
| 2 | **Sonar** | Can a model hear connections a person can't name? | CLAP audio embeddings + saved text searches |
| 3 | **Station** | Are albums sequenced rather than sorted? | Shows (running orders) as JSON + M3U |
| 4 | **Lineages** | How many real pieces are there, and which deserve a box? | Links between files (fingerprints, versions, stems) |
| 5 | **Compost** | Is the archive worth more as a pantry than a catalogue? | Harvested loops on disk |

- **Jars:** a daily hand of five cards (on this day, two never heard, one near the fullest jar, a
  wildcard), filed into jars with number keys. A jar was a real folder of symlinks on the T7, so the sorting
  worked in Finder and in Live's browser. Risk: one home per file felt wrong for hybrids.
- **Sonar:** every bounce a dot in a dark sea, placed by a CLAP model (it maps audio and text into one
  space). The cursor plays the nearest two or three files at once. Lasso islands, search in words. Risk: the
  model's idea of "similar" might not match a person's taste, so a switch to the plain librosa map was there to
  compare.
- **Station:** radio mode played 25-second clips crossfaded, weighted to old and unheard material; decks
  mode offered five candidates for what comes next and the chosen transitions became a draft running order.
  Risk: lean-back listening may produce no decisions.
- **Lineages:** audio fingerprints and names link files into families (wav/mp3 twins, versions, stems
  inside their mix, shared sections, same Ableton project). Each family was a ladder of versions on a
  2019–2022 timeline; A/B neighbouring versions, star the best, adopt the family into a shoebox. Risk: common
  drum hits might make false links.
- **Compost:** sketches untouched for six months go on a heap; harvesting one slices it into bar-aligned
  loops and one-shots to audition and export as WAVs into a pantry on the T7. Risk: automatic slices may
  sound crude.

## What building them showed

- **Jars:** a jar really is a folder of symlinks named `<date> <original name>`, made only on the first
  filing; renaming or moving links in Finder carried over. Whether Live's browser follows the symlinks was
  never tested.
- **Sonar:** `laion/larger_clap_music` was useless for text search (every prompt got nearly the same
  vector), so it uses `laion/clap-htsat-unfused`: 6,862 ten-second windows, embedded in 2.2 minutes. On
  rough checks its neighbours beat librosa's (versions of one idea in the top 5: 31% vs 27%). It runs on the
  Mac's GPU, and since 2026-12-16 (commit 17bc777) the model and its weights live in the repo (`models/hf`)
  rather than in T7 scratch, so it works offline and nothing it needs can be wiped.
- **Station:** the decks offer one version per idea and never repeat an idea already on the tape.
- **Lineages:** the 387 bounces are **161 pieces**: 45 families with more than one file, plus 116 single
  sketches, from 448 links (165 version, 123 same-project, 92 stem-of, 54 shared-section, 14 wav/mp3 twin).
- **Compost:** at 130 bpm a 4-bar loop is exactly 7.38 s, so slices are cut on the bar.
- **Not built as its own prototype:** a plain-text ledger, where the vault is the database and SQLite only a
  cache rebuilt from it. It stays the strongest idea for a future storage layer.

## Why the app became Sonar's map plus Lineages' families

Sonar's map and Lineages' families were the parts worth keeping, so on 2026-12-16 a sixth tab, **Constellations**, was agreed
that combined them and added connecting songs by title (requirements 1–24 and the decisions behind them, in
[REQUIREMENTS.md](REQUIREMENTS.md)). Every song became a cluster of its versions on the CLAP map, joined
oldest to newest, with Lineages' timeline as a second view and a "same song?" queue for titles that might be
one song. Three agents built it in parallel against a shared contract (commit 284d2d6, 2026-12-17). On its
first run the queue had 18 pairs, two of them obviously wrong.

On 2026-12-17 the owner chose to keep only that combination: the five prototypes and the switcher were removed,
the combined tab became the whole app (served at `/`), and it was named **Mnemosyne**, after Aby Warburg's
Mnemosyne Atlas (panels that pinned images from different centuries side by side by affinity) and the Greek
goddess of memory. The repo folder became `~/repos/mnemosyne`; the Python package is still `bounce`. The
name "Constellations" now appears only in history like this.

## Commits

| Commit | Date | What |
|--------|------|------|
| 8708733 | 2026-12-16 | Shared foundation: index, audio analysis, server, prototype switcher |
| 1436a6f | 2026-12-16 | The five prototypes: Jars, Sonar, Station, Lineages, Compost |
| 17bc777 | 2026-12-16 | CLAP moved from T7 scratch into the repo (`models/hf`, the repo's uv env) |
| 5aa0a69 | 2026-12-16 | Constellations: requirements, build contract and skeleton |
| 284d2d6 | 2026-12-17 | Constellations built; last commit with all five prototypes |
