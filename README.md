# Mnemosyne

Mnemosyne is a local web app for exploring Sarah's bounced audio: every bounce in
`/Volumes/T7/01_bounced_audio` is a dot on a map placed by how it sounds, and the versions of one song are
gathered into a cluster joined oldest to newest. You hover to hear, click to play, search in words
("dusty dub chords"), connect bounces that are the same song, group album ideas into islands, and drop
bounces into Obsidian shoeboxes. It's built around Pavel Milyakov's way of archiving: sound folders, keep
1–2%, albums that grow out of the archive.

The name comes from Aby Warburg's Mnemosyne Atlas, which pinned images from different centuries side by side
by affinity, and from the Greek goddess of memory (say nee-MOSS-uh-nee).

**Vision.** In Sarah's words, it's "a tool to access my artistic practice, papers, documents, ephemera but
we're focusing on songs for now". It will grow beyond bounced audio to her papers, documents and ephemera;
for now it covers songs only.

## Run it

    cd ~/repos/mnemosyne
    ./run.sh

then open http://localhost:8417. Sarah keeps it running in her Rex tab "mnemosyne server"; stop it there with
Ctrl-C. The T7 must be plugged in.

`run.sh` first catches up on anything new, then starts the server. Each step only does new files:

1. moves data from the old prototype folders into place, if any is left (only ever does anything once);
2. indexes new bounces on the T7, skipping anything in `ignore.txt`;
3. listens to new bounces once (tempo, key, loudness, waveform) and redraws the librosa map;
4. fingerprints new bounces, to find ones that share audio;
5. runs the CLAP model on new bounces and redraws the CLAP map;
6. serves the app on http://localhost:8417 (only this Mac can reach it).

## Where things live

- **The bounces** stay on the T7 in `/Volumes/T7/01_bounced_audio`. The app only reads them: it never moves,
  renames, changes or deletes them.
- **`data/`** (not in git) holds everything the app works out or remembers. The parts that matter are
  `data/decisions.json` (her joins, rejects, stars, song titles and title rules) and `data/state.json`
  (islands and saved searches). Everything else in `data/` can be rebuilt by `run.sh`. Only Time Machine
  backs `data/` up.
- **`models/hf`** (not in git, about 0.6 GB) holds the CLAP model's weights, so search works offline. If
  it's ever deleted, run `HF_HUB_OFFLINE=0 uv run python -m bounce.embed` once to download them again
  (free, no account).
- **Shoeboxes** are in the vault (`~/Documents/Art/Shoeboxes`). The app writes there only when you click,
  and only after showing you the exact line it will add.

### Leaving bounces out: `ignore.txt`

`ignore.txt` lists bounces the app leaves out completely (not on the map, not in songs, the queue or search).
The files themselves stay on the T7. One pattern per line; `*` matches anything; capitals don't matter; a
line starting with `#` is a note. A pattern is compared with the file's name (or its path inside
`01_bounced_audio`, for files in folders). For example:

    # Podcast episodes, not music (2026-12-17)
    *feeling_asian*
    20201108_BPandYM.mp3
    *minorlegends_ep1*

To leave something else out, add a line (with a dated `#` note saying why), then restart: Ctrl-C in the
"mnemosyne server" tab and `./run.sh` again. To bring a bounce back, delete its line and restart.

## Keys at a glance

| Key | Does |
| --- | --- |
| hover / click | listen / play in the player at the bottom |
| Space | play / pause |
| Esc | close the player, deselect |
| M | mute hover sound |
| F | freeze the listening point |
| 0 | reset zoom |
| / | search in words |
| G | songs gathered into clusters / every bounce at its own sound position |
| T | map / timeline |
| C | CLAP map / librosa map |
| ↑ ↓ (or j k) | previous / next song |
| Tab | A/B between versions |
| S | star the best version |
| L | play the line: 15 seconds of each version, oldest to newest |
| Q | the "same song?" queue; there Y = same song, R = same song and remember the title rule, N = not the same |
| shift-drag | draw an island around dots |
| drag a dot | onto a shoebox: drop it in; onto another song: same song; out of its cluster: split it off |

## Docs

- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md): what the app must do, numbered, with Sarah's decisions.
- [docs/IMPLEMENTED.md](docs/IMPLEMENTED.md): what's built, how it was tested, the log and known gaps.
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works: files, data, API, front end, testing.
- [docs/architecture/](docs/architecture/README.md): draw.io diagrams for a design review, with every claim checked by code.
- [docs/HISTORY.md](docs/HISTORY.md): the five prototypes it grew out of.
- [AGENTS.md](AGENTS.md): rules for coding agents working here.
