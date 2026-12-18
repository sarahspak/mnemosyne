# Rules for coding agents: Mnemosyne

Mnemosyne is a local web app for exploring a folder of bounced audio (see [README.md](README.md)). Its owner and
its users are musicians, not programmers: write plainly, and keep the docs readable for them. **Don't write the
owner's name or personal details in any file here**: say "the user" or "the owner".

Before you change anything, read [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md) (what it must do),
[docs/IMPLEMENTED.md](docs/IMPLEMENTED.md) (what's built and what's missing) and
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) (how it works, the API, the front end's store and events, testing).

## After every change: update the docs

- **Always update `docs/IMPLEMENTED.md`**: the requirement's row in the status table (status, where it lives,
  how you tested it, gaps), and a dated line in the Log with the commit hash. Move fixed items out of
  "Known gaps / next" and add new ones.
- **When behaviour changes, update `docs/REQUIREMENTS.md`**: new behaviour gets the next number with the
  date it was asked for; a changed requirement keeps its number, with the change and its date written in.
  Never delete a requirement; say it was dropped and when.
- If the layout, data files, API, events or keys change, update `docs/ARCHITECTURE.md` too, and
  `README.md` if what the user sees or runs changes.
- When the code changes, run `uv run python tools/arch/validate.py`. It fails if the draw.io diagram in
  `docs/architecture/` no longer matches the code; then fix its model (see docs/architecture/README.md).

## The originals are read-only

- The bounces under `/Volumes/T7/01_bounced_audio` are never moved, renamed, written or deleted, by the app
  or by you.
- To leave bounces out of the app, add a pattern to `ignore.txt` with a dated `#` note saying why. Never
  delete or move audio to get it out of the way.
- A bounce's id comes from its path, so renaming or moving one on the T7 loses the user's decisions about it.

## The user's decisions are the only irreplaceable data

- `data/decisions.json` (joins, rejects, stars, titles, title rules, adoptions) and `data/state.json`
  (islands, saved searches) hold what the user decided. Everything else in `data/` can be rebuilt by `run.sh`.
- Never delete or hand-edit them. If their format or location changes, add an idempotent step to
  `bounce/migrate.py` that carries them over, and back them up first.
- Families are computed fresh from evidence on every load; don't add a stored copy of them.

## Vault and shoeboxes

- Write to the vault (`~/Documents/Art`) only through `bounce/vault.py`, and only after the user has seen a
  preview of the exact lines and confirmed it. New boxes are made with the `shoebox new` CLI.
- Boxes are private: never publish or share their contents (no artifacts, no uploads, nothing sent outside
  this Mac).
- Never rewrite, tidy, rename, move or delete anything in a box. The app only appends a line under a
  section and bumps `updated`. Bounces are linked with `file://`, never copied. The vault's own rules are in
  `~/Documents/Art/AGENTS.md` ("Shoeboxes").

## Testing

- Never test against the real `data/`, the real vault or the user's server on port 8417. Run your own server on
  another port with copies in your scratch folder, set through `BOUNCE_DATA`, `BOUNCE_VAULT`,
  `SHOEBOX_STATE` and `BOUNCE_PORT`. The exact commands are in docs/ARCHITECTURE.md, "Testing".
- Drive the page with `tools/cdp.mjs` (headless Chrome, every step times out). **Never use the Chrome
  extension** (`mcp__claude-in-chrome` tools): agents have hung in it for an hour.
- macOS has no `timeout` command. Wrap long runs in a loop that kills the process after a limit (example in
  ARCHITECTURE.md), and never wait on a process with `pgrep -f` from a shell whose own command line contains
  the pattern.
- Before calling a change done: no console errors, every requirement you touched exercised once, screenshots
  looked at. Then stop your server and delete your scratch copies.

## Where things go

- App dependencies live in the repo, never on the T7 or in a scratch folder: Python packages in the repo's
  uv environment (`pyproject.toml`, `uv.lock`), the CLAP weights in `models/hf` (git-ignored), front-end
  libraries vendored in `web/vendor/`. The T7 can be unplugged and scratch can be wiped at any time.
- The app works offline: no CDNs, no downloads at run time.
- The back end is the Python package `bounce/` (the package keeps that name); the front end is plain
  JavaScript modules in `web/` with no build step.

## The name

The app is called **Mnemosyne**. In the code the name is only in `APP_NAME` in `web/store.js` and in
`<title>` and the hud's `<h1>` in `web/index.html`. Don't call the app "Constellations" (that was the
prototype tab it grew from); use that name only in history notes.

## The user's server

Mnemosyne runs on http://localhost:8417 in the owner's Rex tab **"mnemosyne server"**, started with `./run.sh`. Don't
start a second server on 8417. If your change needs a restart, restart it in that tab (Ctrl-C, then
`./run.sh`) so it stays where they expect it, or tell them it needs one.
If that tab is gone, start it again with `rex run --label "mnemosyne server" --cwd ~/repos/mnemosyne --keep-open --focus=false -- ./run.sh`
(stopping the server with Ctrl-C closes a tab that was started without `--keep-open`).

## Git

The repo is private on GitHub (`origin`). Commits use the owner's GitHub no-reply address, set in this
repo's git config. Never commit with or write down a personal email.
