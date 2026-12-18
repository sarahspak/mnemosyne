"""One-time changes to the data's layout. Safe to run any time (run.sh runs it first).

    uv run python -m bounce.migrate

Each old path moves to its new path only if the old one exists and the new one doesn't; otherwise nothing
happens. Other leftovers (data/01-jars, 03-station, 05-compost, state/02-sonar.json) are left alone.

Then, if there's an index from before the audio folder could be chosen, it writes settings.json: that index's
folder is the one in use, and everything stays where it is.
"""
import datetime as dt
import shutil

from . import config, library

MOVES = [  # (was, now)
    (config.BASE / "02-sonar", config.BASE / "clap"),
    (config.BASE / "04-lineages", config.BASE / "fingerprints"),
    (config.BASE / "06-constellations" / "decisions.json", config.BASE / "decisions.json"),
    (config.BASE / "state" / "06-constellations.json", config.BASE / "state.json"),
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
        if was.parent != config.BASE and not any(was.parent.iterdir()):   # e.g. data/06-constellations, now empty
            was.parent.rmdir()
    if not moved:
        print("migrate: nothing to move", flush=True)
    settings = config.read_settings()           # with no library saved yet, worked out from the index
    if settings["current"] and "opened" not in settings["libraries"][settings["current"]]:
        settings["libraries"][settings["current"]]["opened"] = dt.datetime.now().isoformat(timespec="seconds")
        library.save_settings(settings)
        print(f"migrate: wrote {config.SETTINGS.name}; the folder in use stays "
              f"{settings['libraries'][settings['current']]['folder']}", flush=True)


if __name__ == "__main__":
    main()
