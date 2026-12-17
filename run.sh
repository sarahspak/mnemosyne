#!/bin/sh
# Start the bounce archive on http://localhost:8417 (re-scan first so new bounces show up).
cd "$(dirname "$0")"
uv run python -m bounce.scan && uv run python -m bounce.analyze && exec uv run python -m bounce.server
