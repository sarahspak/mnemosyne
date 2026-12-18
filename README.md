# Mnemosyne

**A map of everything you've recorded, arranged by how it sounds.**

If you make music, you probably have a folder of exported tracks: hundreds of files, half of them called `final_v3`.
Mnemosyne listens to all of them and shows them as a map. Tracks that sound alike sit near each other, and every
version of a song is joined up, oldest to newest. Hover to hear, click to play.

![The map with one song open: six versions joined in order, with their waveforms and stems listed at the side](docs/images/map.png)

It runs on your own computer. Nothing is uploaded, there's no account, and your audio files are only ever read, never
changed or moved.

## What you can do

**Describe a sound and find it.** Search for "slow, dreamy choir" or "dusty dub chords". It searches the sound itself,
not the file names.

![Search results for "slow, dreamy choir", lit up on the map](docs/images/search.png)

**See every version of a song together.** Versions are matched by the audio they share and by their names. When it
isn't sure, it asks you, and it remembers your answer.

![The "Same song?" list, comparing two songs with similar names](docs/images/same-song.png)

**Follow songs through time.** See what you were working on each year, and which songs you kept coming back to.

![A timeline with a row for each song and a dot for each version](docs/images/timeline.png)

**Group songs into islands.** Draw a loop around some dots and give it a name: an album idea, a set, a mood.

![Three named islands drawn around groups of songs](docs/images/islands.png)

**Wander by ear.** Spread every track out to its own spot, then move around and hear the nearest ones.

![Every track at its own position by sound, with the pointer between three that sound alike](docs/images/by-sound.png)

All the songs in these pictures are invented. They come from the demo library below.

## Set it up

You need a Mac with Apple silicon (M1 or later) on macOS 14 or later, and about 2 GB of space. Linux may work, but
nobody has tested it. Intel Macs aren't supported.

1. **Install two free tools.** With [Homebrew](https://brew.sh), open the Terminal app and paste:

       brew install uv ffmpeg

2. **Get Mnemosyne:**

       git clone https://github.com/sarahspak/mnemosyne.git
       cd mnemosyne

3. **Get the listening model** (about 600 MB, once). It's what makes search and the sound map work, and it runs on
   your Mac. Without it you still get playback, versions and a simpler map.

       HF_HOME="$PWD/models/hf" uv run hf download laion/clap-htsat-unfused

4. **Start it:**

       ./run.sh

5. **Open http://localhost:8417** and choose your audio folder.

![The first screen, which asks "Where is your audio?"](docs/images/folder.png)

The first time, it listens to every file: about a minute for 63 short tracks on a fast Mac. After that it only
listens to new ones. To stop it, press Ctrl-C in the Terminal window. To start it again, run
`./run.sh` from the same folder.

**No recordings handy?** Make a small library of invented songs, then choose that folder:

    uv run python tools/demo_library.py ~/mnemosyne-demo

## Good to know

- **File types:** wav, mp3, aiff, flac, m4a and ogg.
- **Switching folders:** click the folder's name at the top left. Each folder keeps its own songs, answers and
  islands, so you can go back and forth without losing anything.
- **Unplugged drive:** the app still opens, and the map and search still work. Only playing is off.
- **If you rename or move the folder,** the app treats it as a new one, without your earlier answers.
- **Leaving files out:** add a line to `ignore.txt`, such as `*podcast*`, and restart.
- **Your decisions are worth backing up.** They're in `decisions.json` and `state.json` inside `data/`. Everything else
  there can be worked out again.
- **Only your computer can open it.** It isn't visible to others on your network.

## Keys

| Key | Does |
| --- | --- |
| hover / click | listen / play |
| Space | play or pause |
| / | search by describing a sound |
| G | versions pulled together, or every track at its own spot |
| T | map or timeline |
| ↑ ↓ | previous or next song |
| Tab | switch between two versions while they play |
| S | star the best version |
| L | play 15 seconds of each version, oldest to newest |
| Q | the "Same song?" list: Y yes, N no, R yes and remember it as a rule |
| M | mute the hover sound |
| F | hold the listening point still |
| C | switch between the two sound maps |
| 0 | reset the zoom |
| Esc | close or deselect |
| shift-drag | draw an island |
| drag a dot | onto another song: they're the same song; out of its group: split it off |

## Optional settings

Set these before `./run.sh`, for example `BOUNCE_PORT=9000 ./run.sh`.

| Setting | For |
| --- | --- |
| `BOUNCE_PORT` | another port, if 8417 is taken |
| `BOUNCE_AUDIO_ROOT` | fixing the audio folder instead of choosing it in the app |
| `BOUNCE_DATA` | keeping the app's own files somewhere other than `data/` |
| `BOUNCE_ABLETON_ROOT` | a folder of Ableton projects, to match with your tracks |
| `BOUNCE_VAULT`, `BOUNCE_SHOEBOX_CLI` | turning songs into notes in an Obsidian vault, with a separate `shoebox` command |

## The name

Mnemosyne (nee-MOSS-uh-nee) is the Greek goddess of memory. The app is also named after Aby Warburg's *Mnemosyne Atlas*,
which pinned pictures from different centuries side by side because they belonged together. Songs come first; the longer
aim is a way into a whole artistic practice, with its papers, documents and ephemera.

## For developers

- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how it works.
- [docs/architecture/](docs/architecture/README.md): diagrams, with every claim checked by code, and known problems.
- [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) and [docs/IMPLEMENTED.md](docs/IMPLEMENTED.md): what it must do, and
  what's done.
- [docs/HISTORY.md](docs/HISTORY.md): how it got here.
- [AGENTS.md](AGENTS.md): rules for coding agents.
