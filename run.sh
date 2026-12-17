#!/bin/sh
# Start the bounce archive on http://localhost:8417.
# First picks up any new bounces: index, audio features, Lineages fingerprints, and Sonar's CLAP
# embeddings (weights in models/hf). Each step only does new files.
cd "$(dirname "$0")"
uv run python -m bounce.scan || exit 1
uv run python -m bounce.analyze || exit 1
uv run python prototypes/04-lineages/fingerprint.py
uv run python prototypes/02-sonar/embed.py
exec uv run python -m bounce.server
