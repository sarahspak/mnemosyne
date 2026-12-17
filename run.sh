#!/bin/sh
# Start the bounce archive on http://localhost:8417.
# First picks up any new bounces: index, audio features, Lineages fingerprints, and Sonar's CLAP
# embeddings (only if the CLAP venv on the T7 is still there). Each step only does new files.
cd "$(dirname "$0")"
uv run python -m bounce.scan || exit 1
uv run python -m bounce.analyze || exit 1
uv run python prototypes/04-lineages/fingerprint.py
CLAP=/Volumes/T7/agent-scratch/bounce-clap
if [ -x "$CLAP/venv/bin/python" ]; then
  HF_HOME="$CLAP/hf" "$CLAP/venv/bin/python" prototypes/02-sonar/embed.py
else
  echo "Sonar: CLAP venv not found in $CLAP, so new files won't get CLAP embeddings (see prototypes/02-sonar/embed.py)"
fi
exec uv run python -m bounce.server
