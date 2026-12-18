#!/bin/sh
# Start Mnemosyne on http://localhost:8417.
# First the data's layout is brought up to date (once). Then, if an audio folder has been chosen and is there, new
# files are picked up: the index (minus ignore.txt), audio features, fingerprints and CLAP embeddings (weights in
# models/hf). Each step only does new files; the maps and neighbour lists are rebuilt every time.
# The app starts either way: with no folder it asks for one, without the drive it shows what it already knows.
cd "$(dirname "$0")"
uv run python -m bounce.migrate || exit 1
if uv run python -m bounce.library; then
  uv run python -m bounce.scan && uv run python -m bounce.analyze && {
    uv run python -m bounce.fingerprint
    uv run python -m bounce.embed
  }
fi
exec uv run python -m bounce.server
