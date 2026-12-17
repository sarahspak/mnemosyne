"""Paths. Override with environment variables (tests point BOUNCE_DATA and BOUNCE_VAULT at scratch copies)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIO_ROOT = Path(os.environ.get("BOUNCE_AUDIO_ROOT", "/Volumes/T7/01_bounced_audio"))
ABLETON_ROOT = Path(os.environ.get("BOUNCE_ABLETON_ROOT", "/Volumes/T7/Splice_Ableton_Projects"))
VAULT = Path(os.environ.get("BOUNCE_VAULT", Path.home() / "Documents/Art"))
BOXES = VAULT / "Shoeboxes"
PORT = int(os.environ.get("BOUNCE_PORT", "8417"))
SHOEBOX_CLI = Path(os.environ.get("BOUNCE_SHOEBOX_CLI", Path.home() / ".local/bin/shoebox"))
WEB = ROOT / "web"
HF_HOME = ROOT / "models/hf"          # CLAP weights (git-ignored)
IGNORE = Path(os.environ.get("BOUNCE_IGNORE", ROOT / "ignore.txt"))   # tracked: bounces the app leaves out

# Everything the app writes lives under DATA (git-ignored).
DATA = Path(os.environ.get("BOUNCE_DATA", ROOT / "data"))
DB = DATA / "archive.sqlite"          # the index: files, features, peaks, neighbors
CACHE = DATA / "cache"                # WAV copies of AIFF bounces (Chrome can't play AIFF)
CLAP_DIR = DATA / "clap"              # CLAP embeddings, map, neighbours, text cache (embed.py)
FP_DIR = DATA / "fingerprints"        # audio fingerprints fp/<id>.npz and matches.json (fingerprint.py)
DECISIONS = DATA / "decisions.json"   # her joins, rejects, stars, titles, rules, adoptions
STATE_FILE = DATA / "state.json"      # UI state: islands, saved searches
