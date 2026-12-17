#!/bin/sh
# Start Mnemosyne on http://localhost:8417.
# First moves any prototype-era data into place (once), then picks up new bounces: the index (minus
# ignore.txt), audio features, fingerprints and CLAP embeddings (weights in models/hf). Each step only
# does new files; the maps and neighbour lists are rebuilt every time.
cd "$(dirname "$0")"
uv run python -m bounce.migrate || exit 1
uv run python -m bounce.scan || exit 1
uv run python -m bounce.analyze || exit 1
uv run python -m bounce.fingerprint
uv run python -m bounce.embed
exec uv run python -m bounce.server
