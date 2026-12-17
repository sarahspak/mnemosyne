# bounce archive

A local web app to explore, sort and connect bounced audio, after Pavel Milyakov's way of archiving
(sound folders, keep 1–2%, albums that grow out of the archive), tied into the Obsidian shoeboxes.

Right now it is **five throwaway prototypes behind one switcher**, each testing a different architecture,
so the good parts can be kept and the rest dropped.

    ./run.sh            # rescan + analyze new files, then serve http://localhost:8417

- `bounce/scan.py` indexes `/Volumes/T7/01_bounced_audio` (read-only) into `data/archive.sqlite`:
  parsed name fields (dates, bpm, key, version, type words, idea key), ffprobe info, matched Ableton project.
- `bounce/analyze.py` listens once to each file (librosa): peaks, tempo, key, brightness, loudness,
  timbre vector, a t-SNE map and 12 nearest neighbours.
- `bounce/server.py` serves the switcher (`web/index.html`), each prototype at `/p/<id>/`, and the API
  (documented at the top of the file). A prototype may add `prototypes/<id>/api.py`.
- `bounce/vault.py` reads shoeboxes and, only on a click, makes a box (`shoebox new`) or appends one line
  to a lid. Audio is linked with file://, never copied.

The originals are never moved, renamed or written. Notes on each prototype (the switcher's "notes" panel)
are saved in `data/feedback.json`.
