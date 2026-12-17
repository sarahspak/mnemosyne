"""Paths. Override with environment variables (tests point BOUNCE_VAULT at a scratch copy)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AUDIO_ROOT = Path(os.environ.get("BOUNCE_AUDIO_ROOT", "/Volumes/T7/01_bounced_audio"))
ABLETON_ROOT = Path(os.environ.get("BOUNCE_ABLETON_ROOT", "/Volumes/T7/Splice_Ableton_Projects"))
VAULT = Path(os.environ.get("BOUNCE_VAULT", Path.home() / "Documents/Art"))
BOXES = VAULT / "Shoeboxes"
DATA = Path(os.environ.get("BOUNCE_DATA", ROOT / "data"))
DB = DATA / "archive.sqlite"
PORT = int(os.environ.get("BOUNCE_PORT", "8417"))
SHOEBOX_CLI = Path(os.environ.get("BOUNCE_SHOEBOX_CLI", Path.home() / ".local/bin/shoebox"))
