"""One-time move of the prototype-era data into the app's layout. Safe to run any time (run.sh runs it first).

    uv run python -m bounce.migrate

Each old path moves to its new path only if the old one exists and the new one doesn't; otherwise nothing
happens. Other leftovers (data/01-jars, 03-station, 05-compost, state/02-sonar.json) are left alone.
"""
import shutil

from . import config

MOVES = [  # (was, now)
    (config.DATA / "02-sonar", config.CLAP_DIR),
    (config.DATA / "04-lineages", config.FP_DIR),
    (config.DATA / "06-constellations" / "decisions.json", config.DECISIONS),
    (config.DATA / "state" / "06-constellations.json", config.STATE_FILE),
]


def main():
    moved = 0
    for was, now in MOVES:
        if not was.exists():
            continue
        if now.exists():
            print(f"left {was} alone: {now} already exists", flush=True)
            continue
        now.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(was), str(now))
        moved += 1
        print(f"moved {was} → {now}", flush=True)
        if was.parent != config.DATA and not any(was.parent.iterdir()):   # e.g. data/06-constellations, now empty
            was.parent.rmdir()
    if not moved:
        print("migrate: nothing to move", flush=True)


if __name__ == "__main__":
    main()
