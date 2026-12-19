# Mnemosyne: requirements

What Mnemosyne must do, as agreed with its owner. It was named on 2026-12-17, after Aby Warburg's Mnemosyne
Atlas and the Greek goddess of memory.

## Vision

In the owner's words (2026-12-17), the app is "a tool to access my artistic practice, papers, documents,
ephemera but we're focusing on songs for now". Mnemosyne will grow beyond bounced audio to
papers, documents and ephemera. For now it covers songs only: the audio in the folder the user chooses (28).

## What it is

Sonar's map with Lineages' families on it, plus connecting songs by title. (Sonar and Lineages were two of
five throwaway prototypes; [HISTORY.md](HISTORY.md) explains them.) Requirements 1–24 were agreed
on 2026-12-16; later ones carry the date they were asked for. How it's built: [ARCHITECTURE.md](ARCHITECTURE.md).
What's done so far: [IMPLEMENTED.md](IMPLEMENTED.md).

**Changing this list.** New behaviour gets the next number and the date it was asked for. A changed
requirement keeps its number, and the change is written into it with its date. Nothing is deleted: a dropped
requirement says that it was dropped, and when.

## Decisions (2026-12-16)

- Exact title matches that nothing else backs up go into the "same song?" queue; they don't join on their own.
- Families start pulled together; G spreads the dots out to where their sound puts them.
- Keep islands, and keep saved searches with freeze-to-island.
- No next-move marks.
- Keep Lineages' timeline, as a second view, instead of Sonar's year slider.

## The map (from Sonar)

1. Every bounce is a dot placed by how it sounds, coloured by year (Sonar's colours), with zoom and pan.
   C switches between the CLAP map and the librosa map.
2. Hovering plays the nearest 2–3 dots at once. Clicking plays one in the deck at the bottom, with a scrub
   bar. Space plays/pauses, M mutes hover, F freezes the listening point, Esc closes.
3. Text search ("dusty dub chords") lights up matching families. The results list says which version
   and which 10 seconds matched best. + and − on a result nudge the search toward or away from it.
4. Saved searches: saving keeps the recipe (name, words, + and − bounces), not the results. Opening one
   re-runs it on the whole archive, so new bounces that fit appear by themselves. Listed on the left,
   each can be deleted.
5. Freeze: turns a saved search's current results (or the search on screen) into an island.
6. Islands: shift-drag a loop around dots to make a named island, a fixed group you picked by hand
   (an album idea). Islands can overlap, are drawn as a soft outline around their dots, are listed on
   the left, can be deleted, and clicking one focuses the map on it.
7. Shoeboxes sit along the right edge of the map. Dropping a dot on one shows the exact line first, then
   appends it under "In the box".

## Families (from Lineages)

8. Families are found the same way as in Lineages: shared audio, names, stems and Ableton projects.
   Connections of strength 0.5 or more join files into one family.
9. Families start pulled together: each family is a tight cluster, placed where its versions sound like
   on average, and clusters don't overlap. G animates every dot out to its own sound position, and back.
10. Each family is drawn as a line through its versions, oldest to newest. mp3/wav copies of one bounce
    are one dot.
    (Agreed on 2026-12-16 with "stems are small dots around their mix". On 2026-12-17 stems came off the
    map: see 27.)
11. Family list on the left: search by title, sort by first date, last touched or size, and filter to
    songs with more than one version.
12. Selecting a family (on the map, the list or the timeline) dims everything else and opens its panel:
    each version with its date, A/B with Tab, star the best with S, and each connection with its reason
    ("same name, same day") and strength.
13. Play the line (L): the busiest 15 seconds of each version, oldest to newest, crossfaded.
14. Weaker possible connections (strength 0.15 to 0.5) show as dashed lines from the selected family.
    Each can be confirmed or rejected in the panel.
15. Adopt a family into a new shoebox, with Lineages' preview of the exact lines.
16. Timeline view (T): Lineages' timeline, every family as a row on a 2019–2022 strip with a dot for each
    version on its date. It shares the selection with the map.

## Connecting songs by title (new)

17. The same core title plus a version mark or other agreement joins, as in Lineages: GOLDEN and
    GOLDEN_V3 are one family. Version marks (v3, _2, final, new, edit, fixed), dates, bpm and key are
    stripped to get the core title.
18. "Same song?" queue, for pairs of families that might be one song:
    - the same core title with nothing else backing it up ("grimes remix" / "piano riff grimes")
    - one title containing the other ("tourist" / "tourist attempt drumsonly")
    - titles a letter or two apart ("max purr" / "maxpurring")
    - initials ("htd remix" / "hands tied down idm rmx")

    One key each: Y yes, R yes and remember it as a title rule, N no. A rejected pair never comes back.
19. Manual connect: drag a dot onto a dot of another family, confirm, and they're one song. Split: drag a
    version out of its cluster, or press "split off" on it in the panel.
20. Title rules ("htd = hands tied down", "manila grey = manila"): files whose core title matches a rule
    join automatically, including future bounces. Rules are listed, and each can be deleted.
21. Rename a family's display title. Files are never renamed.

## Same as everywhere else

22. The original bounces are never moved, renamed or written. The user's decisions live in `data/decisions.json`;
    islands and saved searches in `data/state.json`. The vault is only written after a preview the user
    confirms, through `bounce/vault.py` and the `shoebox` CLI.
    (2026-12-17: these files moved from `data/06-constellations/decisions.json` and
    `data/state/06-constellations.json`; the decisions were carried over.)
23. No new analysis: it reuses Sonar's CLAP map and search and Lineages' audio fingerprints. It runs at
    localhost:8417.
    (Agreed on 2026-12-16 as "a new tab at localhost:8417 (Alt+6); Sonar and Lineages stay as they are".
    On 2026-12-17 the tab became the whole app: see 26.)
24. Works offline: CLAP's weights are in the repo (`models/hf`).

## Added later

25. **Leaving bounces out** (asked for on 2026-12-17). Bounces listed in `ignore.txt` (in the repo) are
    left out of the app entirely: they aren't indexed, and they aren't on the map, in families, in the
    "same song?" queue or in search. The files stay where they are on the T7; only the app ignores them.
    First use: the Feeling Asian podcast (7 files, including `20201108_BPandYM.mp3`, which shares the
    show's intro audio) and Minor Legends ep1 (4 files), which are podcast episodes, not music.
26. **One app** (asked for on 2026-12-17). Mnemosyne is the whole app, at http://localhost:8417,
    with no switcher. The five earlier prototypes (Jars, Sonar, Station, Lineages, Compost) were removed
    on 2026-12-17; they can be recovered from git at commit 284d2d6.
27. **Stems off the map** (asked for on 2026-12-17). Stems aren't shown on the map; a version that has
    stems shows a small marker; clicking a version lists its stems in the panel, where each can be played;
    a song that is only stems (no mix) appears on the map as one dot for the whole set.
    As asked: "i don't want to show the stems for a song in the embedding map (e.g.,
    20200912_140bpm_whodoyouthinkyouare_Cmin_VICTON_ chorus.wav), but i do want to know that it exists / be
    able to click and listen to it if I click on 20200912_140bpm_whodoyouthinkyouare_Cmin_VICTON wav".

28. **Choose your own audio folder** (asked for on 2026-12-17: "allow users to select the path that contains
    their audio files"). Anyone can point the app at their own folder, in the app, without editing code or
    setting anything in a terminal.
    - **First time:** with no folder chosen yet, the page opens and asks for one before anything else.
    - **Two ways to choose:** a button that opens the Mac's own folder window, or a box to paste a path into
      (which also works where there is no such window).
    - **Changing it later:** the current folder's name is shown at the top left; clicking it opens the same choice,
      with the folders used before listed.
    - **Before anything starts**, the app says how many audio files it found there and asks to go ahead. It
      refuses, in plain words, a folder that doesn't exist, can't be read or has no audio in it.
    - **While it listens to the files**, the page shows which step it's on and how far along it is, and it can be
      cancelled. The folder in use stays in use until the new one is ready, and if the new one fails.
    - **Nothing is lost by switching.** Each folder has its own songs, decisions, islands and saved searches.
      Going back to a folder brings all of it back. The archive already in use keeps everything where it is.
    - **If the folder isn't there** (an unplugged drive), the app still opens: the map, songs and search work from
      what it already knows, it says the folder is missing, and only playing is off.
    - The chosen folder is only ever read, as in 22.
    - `BOUNCE_AUDIO_ROOT` still overrides the choice, for tests and scripts; the page then says so.
    Amends 22 and 23, which named one folder on one drive. The Ableton folder, the vault and the shoebox command
    stay optional settings.

29. **Nothing reaches a shoebox unseen, and nothing in one is lost** (asked for on 2026-12-18, after the design review's
    checks found otherwise).
    - The app writes **exactly the lines the user was shown**, and nothing else. Changing the title or the note means a
      new preview, and the write button waits until it's on screen. The server enforces this: it writes only what it
      previewed, once.
    - One piece of code builds the lines, on the server. The page shows what it's given.
    - Adopting a song shows **the whole new note**, the blank template included, and the lines for `LOG.md` (asked for on
      2026-12-18; until then the template was summed up as "new note"). The note's two times are only known when it's
      written, and it says so.
    - **Writes never overlap**, and a box's note is replaced whole, so it can't be left half written or lose older text. If
      the note was changed somewhere else (in Obsidian, say) in the same moment, the change is kept.
    - If adopting a song fails partway, the app says what was written and what wasn't. It never guesses or writes twice.
    - **Other websites can't make the app change anything**: every request that changes something is checked for where it
      came from.
    Strengthens 7, 15 and 22.

## Build contract

Replaced by [ARCHITECTURE.md](ARCHITECTURE.md), which describes how the app is built now.
