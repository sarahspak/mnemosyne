"""Read a bounce's file name: dates, bpm, key, version, type words, and an idea key for grouping versions.

Rough on purpose. Every field says where it came from so the app can show confidence.
"""
import datetime as dt
import re

from . import config

AUDIO_EXT = {".wav", ".mp3", ".aif", ".aiff", ".flac", ".m4a", ".ogg"}
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}

# word in a file name -> type word (character of the sound)
TYPE_WORDS = {
    "amb": "ambient", "ambient": "ambient", "ambientvibes": "ambient", "drone": "drone", "pad": "pad",
    "techno": "techno", "tech": "techno", "house": "house", "disco": "disco", "trance": "trance", "idm": "idm",
    "dnb": "dnb", "jungle": "dnb", "breaks": "breaks", "breakbeat": "breaks", "twostep": "2-step", "garage": "2-step",
    "dub": "dub", "dubstep": "dub", "trap": "trap", "hiphop": "hiphop", "rnb": "rnb", "lofi": "lofi",
    "kpop": "kpop", "girlgroup": "kpop", "smgirlgroup": "kpop", "pop": "pop", "ballad": "ballad", "rock": "rock",
    "rockinspired": "rock", "dance": "dance", "edm": "dance", "waltz": "waltz", "microsound": "microsound",
    "remix": "remix", "rmx": "remix", "rework": "remix", "cover": "cover", "transcription": "cover",
    "jam": "jam", "jam1": "jam", "loop": "loop", "patt": "pattern", "pattern": "pattern", "beat": "beat", "beats": "beat",
    "piano": "piano", "guitar": "guitar", "gtr": "guitar", "bass": "bass", "bassline": "bass", "808": "808", "808s": "808",
    "drums": "drums", "drum": "drums", "perc": "percussion", "percussion": "percussion", "kick": "drums", "snare": "drums",
    "synth": "synth", "synths": "synth", "arp": "synth", "arped": "synth", "brass": "brass", "marimba": "mallets",
    "mallet": "mallets", "chords": "chords", "melody": "melody", "riff": "riff",
    "vox": "vocals", "vocals": "vocals", "vocal": "vocals", "acapella": "vocals", "spoken": "spoken word",
    "podcast": "spoken word", "fx": "fx", "riser": "fx",
    "sad": "sad", "dark": "dark", "dusty": "dusty", "hard": "hard", "gnarly": "hard", "ashy": "dusty",
    "groovy": "groovy", "groovyboi": "groovy", "stutter": "glitch", "glitch": "glitch", "noise": "noise",
    "stems": "stems", "stem": "stems", "mastered": "master", "master": "master", "demo": "demo", "idea": "idea",
}
PHRASES = {r"drum[ _]?n[ _]?bass": "dnb", r"spoken[ _]word": "spoken word", r"two[ _]?step": "2-step",
           r"hip[ _-]?hop": "hiphop", r"k[ _-]pop": "kpop", r"girl[ _]?group": "kpop", r"sub[ _]?harm": "drone"}

VERSION_WORDS = {"update", "updated", "final", "fixed", "new", "newdrums", "edit", "edits", "alt", "arrange",
                 "rework", "mix", "finalmix", "draft", "rlybad", "fail", "bit", "attempt", "copy"}
# words that name nothing; with the user's own names (settings.json, "own_names"), which turn up in file names too
FILLER = {"the", "a", "of", "and", "my", "n", "to", "with", "w", "in", "for", "on", "bpm", "or",
          "audio", "track", "song", "something", "random", "type", "style", "part", "all"} | config.OWN_NAMES

DATE8 = re.compile(r"(?<!\d)(20[0-3]\d)(0[1-9]|1[0-2])([0-2]\d|3[01])(?!\d)")
DATE_DMY_WORD = re.compile(r"(?<![a-z\d])(\d{1,2})(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)(\d{2})(?!\d)")
DATE_M_D_YY = re.compile(r"(?<!\d)(\d{1,2})[_.](\d{1,2})[_.](\d{2})(?!\d)")
DATE_ISO = re.compile(r"(20\d\d)-(\d\d)-(\d\d)")
BPM_RE = re.compile(r"(\d{2,3}(?:\.\d+)?)\s*_?bpm", re.I)
KEY_RE = re.compile(
    r"(?<![a-z])([a-g])(#|b|sharp|flat)?[ _-]?(harmonic[ _-]?minor|minor|major|majorr|min|maj|m)(?![a-z])", re.I)
VERSION_RE = re.compile(r"(?<![a-z])(?:v|ver|version|draft|idea|finalmix|take|jam)[ _-]?(\d{1,2})(?!\d)", re.I)
ROMAN_RE = re.compile(r"(?<![A-Za-z])(I{1,3}|IV|VI{0,3}|IX|X)(?![A-Za-z])")


def _date(y, m, d):
    try:
        return dt.date(int(y), int(m), int(d))
    except ValueError:
        return None


def parse(stem, folder=""):
    """Return a dict of what the name says. `stem` is the file name without extension."""
    raw = stem
    low = stem.lower()
    out = {"dates": [], "date": None, "date_source": None, "bpm": None, "bpm_source": None,
           "key": None, "key_alt": None, "version": None, "version_n": None, "type_words": [],
           "title": "", "idea_key": None, "tokens": []}

    # dates: every date in the name, the first is "the" date
    for m in DATE8.finditer(low):
        d = _date(*m.groups())
        if d:
            out["dates"].append(d.isoformat())
    for m in DATE_DMY_WORD.finditer(low):
        d = _date(2000 + int(m[3]), MONTHS[m[2]], m[1])
        if d:
            out["dates"].append(d.isoformat())
    for m in DATE_ISO.finditer(low):
        d = _date(*m.groups())
        if d:
            out["dates"].append(d.isoformat())
    if not out["dates"]:
        for m in DATE_M_D_YY.finditer(low):
            d = _date(2000 + int(m[3]), m[1], m[2])
            if d:
                out["dates"].append(d.isoformat())
    if out["dates"]:
        out["date"], out["date_source"] = out["dates"][0], "name"

    # bpm
    m = BPM_RE.search(low)
    if m:
        out["bpm"], out["bpm_source"] = float(m[1]), "name"
    else:
        for t in re.split(r"[_\s\-]+", low):
            if re.fullmatch(r"\d{2,3}", t) and 60 <= int(t) <= 200:
                out["bpm"], out["bpm_source"] = float(t), "guess"
                break
    if not out["bpm"] and folder:
        m = BPM_RE.search(folder.lower()) or re.match(r"(\d{2,3})_", folder)
        if m:
            out["bpm"], out["bpm_source"] = float(m[1]), "folder"

    # key (two keys when the name isn't sure: Emin_or_Amin, BorGmajor)
    keys = []
    for m in KEY_RE.finditer(raw):
        letter, acc, qual = m[1].upper(), (m[2] or "").lower(), m[3].lower()
        if qual == "m" and m[1].islower():
            continue  # "bm", "am" inside words: too ambiguous unless capitalised (C#m)
        acc = {"sharp": "#", "flat": "b"}.get(acc, acc)
        mode = ("harmonic minor" if qual.startswith("harm") else
                "minor" if qual.startswith("min") or qual == "m" else "major")
        keys.append(f"{letter}{acc} {mode}")
    m = re.search(r"(?<![a-z])([a-g])or([a-g])(major|minor)", low)
    if m:
        keys = [f"{m[1].upper()} {m[3]}", f"{m[2].upper()} {m[3]}"]
    if keys:
        out["key"] = keys[0]
        out["key_alt"] = keys[1] if len(keys) > 1 and keys[1] != keys[0] else None

    # version
    m = VERSION_RE.search(low)
    if m:
        out["version"], out["version_n"] = m[0], int(m[1])
    else:
        m = re.search(r"(?<=[a-z])(\d{1,2})$|[_\- ](\d{1,2})$", low)
        if m:
            n = m[1] or m[2]
            out["version"], out["version_n"] = n, int(n)
        else:
            m = ROMAN_RE.search(raw)
            if m and len(m[1]) > 1:
                out["version"] = m[1]
    words = set(re.split(r"[_\s\-.\[\]()]+", low))
    flags = sorted(w for w in words if w in VERSION_WORDS)
    if flags:
        out["version"] = " ".join(filter(None, [out["version"], *flags]))

    # type words
    tw = []
    for pat, word in PHRASES.items():
        if re.search(pat, low):
            tw.append(word)
    tokens = [t for t in re.split(r"[_\s\-.\[\]()]+", low) if t]
    for t in tokens:
        base = re.sub(r"\d+$", "", t) if not t.startswith("808") else t
        if t in TYPE_WORDS:
            tw.append(TYPE_WORDS[t])
        elif base in TYPE_WORDS:
            tw.append(TYPE_WORDS[base])
    if folder and "stem" in folder.lower():
        tw.append("stems")
    out["type_words"] = sorted(set(tw))

    # title: what's left after dates, bpm, keys, versions
    rest = low
    for pat in (DATE8, DATE_DMY_WORD, DATE_ISO, re.compile(r"\[[^\]]*\]"), BPM_RE, KEY_RE, VERSION_RE):
        rest = pat.sub(" ", rest)
    title_tokens = []
    for t in re.split(r"[_\s\-.\[\]()]+", rest):
        if not t or re.fullmatch(r"\d+", t) or t in FILLER:
            continue
        title_tokens.append(t)
    out["tokens"] = title_tokens
    out["title"] = " ".join(title_tokens) or low

    # idea key: the words that name the idea, not its genre or version. Groups v1..v7, drafts, updates.
    core = []
    for t in title_tokens:
        t2 = re.sub(r"\d{1,2}$", "", t) if not re.fullmatch(r"[a-z]+\d{3,}", t) else t
        if not t2 or t2 in VERSION_WORDS or t2 in TYPE_WORDS or t in TYPE_WORDS:
            continue
        core.append(t2)
    out["idea_key"] = "".join(core)[:40] or None
    return out


if __name__ == "__main__":
    import json
    import sys
    for s in sys.argv[1:]:
        print(s, json.dumps(parse(s), indent=None))
