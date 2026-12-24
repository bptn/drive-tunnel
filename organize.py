#!/usr/bin/env python3
"""Plan and apply folder renames on a contractor disk.

The word lists live in a rules file you pass in. This program does not contain
them. It never renames camera clips, never zips, and never deletes a folder.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import secrets
import sys
import tempfile
from collections import Counter
from pathlib import Path

import filetypes

SKIP_FILES = {".ds_store", ".drive-tunnel-organize-plan.json", ".drive-tunnel-organize-undo.json"}
CARD_ROOTS = {"DCIM", "PRIVATE", "XDROOT", "SONY"}
ADOBE_PREFIXES = ("Adobe Premiere Pro", "Adobe After Effects", "Premiere Composer Files")
# Three digits, then a letter or underscore. A year such as 2024 must not match.
# Six or more digits alone is a folder a camera or recorder made. RDM and RDC folders are one RED card or clip.
CARD_NAME = re.compile(r"^(\d{3}[_A-Z][_A-Z0-9]*|\d{6,}|(?i:.+\.(RDM|RDC)|AVCHD|BDMV))$")
# What is inside a template or project package finds its files by folder name.
TEMPLATE = re.compile(r"(?<![A-Za-z])templates?(?![A-Za-z])", re.IGNORECASE)
SPEED_TEST = re.compile(r"disk[ _-]?speed[ _-]?test([ _-]?temp)?[ _-]?\d*(\.(tmp|dat|bin))?", re.IGNORECASE)
SHARED_HOME, NOT_MEDIA = "Shared_MultiEvent_PromotionalAssets", "_NotEventMedia"
# Words often written on event folders, for catching a slip such as "Atendees".
EVENT_WORDS = ("Attendees", "Audience", "Ceremony", "Entrance", "Footage", "Highlights", "Interview", "Interviews",
               "Keynote", "Networking", "Photographer", "Reception", "Registration", "Speaker", "Speakers",
               "Sponsor", "Sponsors", "Testimonials", "Videographer", "Volunteers")
SHARED_KINDS = ("Shared_Audio_SoundEffects", "Shared_Audio_Music", "Shared_PromotionalAssets_Logos")
FROM_ABOVE = ("location", "places", "subjects", "teams", "guess")  # what belongs to one event and year
KIND_LABELS = {"RawFootage", "Edited"}
RAW_WORDS = ("rawfootage", "rushes", "footage", "original", "raw")
EDITED_WORDS = ("exported", "edited", "exports", "export", "recap", "outro", "sizzle", "edit")
# A stage or area, as opposed to what was filmed there. Subfolders take it, like the day.
PLACE = re.compile(r"(?<![A-Za-z])([A-Za-z]*stage|[A-Za-z]*lounge|hall|(ball|green|break|class)?room|theat(er|re)|circle|suite|"
                   r"pavilion)s?(?![A-Za-z])", re.IGNORECASE)
# What was filmed. Subfolders take it too, unless they say something of their own.
FOOTAGE = {"interviews", "interview", "broll", "panel", "panels", "paneldiscussion", "paneldiscussions", "keynote",
           "keynotes", "behindthescenes", "bts", "headshot", "headshots", "testimonial", "testimonials"}
# These say nothing, so they go once the name has something better. "New" goes only from "new folder".
FILLER = {"misc", "miscellaneous", "stuff", "untitled", "folder"}
YEAR_EDGE = r"(?<=[A-Za-z]{4})(?=20\d\d(?!\d))|(?<=20\d\d)(?=[A-Za-z])"  # "Harbor2024" is two words, "C2024" is a clip
PLAN_NAME = ".drive-tunnel-organize-plan.json"
UNDO_NAME = ".drive-tunnel-organize-undo.json"
# Copies of a camera card and the copy tool's own records: paths inside them must not change.
RECORDS = re.compile(r"(?i:ingest[ _]?records|transfer[ _]?logs|duplicate[ _]?logs|pana_grp)|(?<![A-Za-z])PRIVATE(?![A-Za-z])")
SYSTEM_DIRS = {"$recycle.bin", "system volume information", "found.000"}


# Undo records live on this computer. A contractor disk must not be able to say what gets moved.
if sys.platform == "darwin":
    UNDO_DIR = Path.home() / "Library" / "Application Support" / "drive-tunnel" / "organize-undo"
else:
    UNDO_DIR = Path.home() / ".config" / "drive-tunnel" / "organize-undo"


def eprint(message: str) -> None:
    print(message, file=sys.stderr)


def load_rules(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text())
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read the rules file: {exc}") from None
    if not isinstance(raw, dict):
        raise SystemExit("The rules file must be a JSON object.")
    required = ("events", "locations", "content_types", "components", "contractors")
    missing = [key for key in required if not isinstance(raw.get(key), list)]
    if missing:
        raise SystemExit(f"Rules file is missing a list for: {', '.join(missing)}")
    raw.setdefault("shared_words", ["logo", "logos", "music", "sound effect", "sound effects"])
    for key in (*required, "shared_words"):
        words = raw[key]
        if not isinstance(words, list) or not all(isinstance(word, str) and word.strip() for word in words):
            raise SystemExit(f"The rules file list for {key} must hold only words.")
    written, confirmed = raw.setdefault("written_as", {}), raw.setdefault("confirmed", [])
    if not isinstance(written, dict) or not all(plain_name(name) for name in written.values()):
        raise SystemExit("The rules file entry written_as must pair an event with one folder name.")
    spelling = raw.setdefault("spelling", {})
    if not isinstance(spelling, dict) or not all(plain_name(right) for right in spelling.values()):
        raise SystemExit("The rules file entry spelling must pair a word with its correct spelling.")
    if not isinstance(confirmed, list) or not all(
            isinstance(pair, list) and len(pair) == 2 and all(isinstance(word, str) for word in pair) for pair in confirmed):
        raise SystemExit("The rules file entry confirmed must pair an event and year with a city.")
    complete(raw)
    return raw


def lists_from_text(text: str) -> dict:
    """Pull the word lists out of the plain-text rules. The words stay on disk."""
    rules = {
        "events": [],
        "locations": [],
        "content_types": [],
        "components": [],
        "contractors": [],
        "shared_words": ["logo", "logos", "music", "sound effect", "sound effects"],
        "written_as": {},  # an event as said on folders: how it is written in a name
        "spelling": {},  # a word as written: how it should be; the same word twice means leave it
        "confirmed": [],  # [event and year, city] the owner has confirmed
    }
    search: list = []
    for line in text.splitlines():
        if line.startswith("Event:"):
            rules["events"] = comma_words(line.split(":", 1)[1])
        elif line.startswith("ContentType:"):
            rules["content_types"] = comma_words(line.split(":", 1)[1])
        elif line.startswith("Location:"):
            # The first city may be followed by a sentence about it; later ones stand alone.
            first, *others = line.split(":", 1)[1].split(".")[0].split(",")
            cities = first.split()[:1] + [part.strip() for part in others if len(part.split()) == 1]
            if cities:
                rules["locations"] = cities
        elif "EventComponent" in line and ":" in line:
            rules["components"] = comma_words(line.split(":", 1)[1])
        elif line.lower().startswith("contractor") and ":" in line:
            rules["contractors"] = comma_words(line.split(":", 1)[1])
        elif line.lower().startswith("useful search words") and ":" in line:
            search = comma_words(line.split(":", 1)[1])
        elif line.lower().startswith("written as:") and "=" in line:
            said, wanted = (part.strip() for part in line.split(":", 1)[1].split("=", 1))
            if said and plain_name(wanted):
                rules["written_as"][said] = wanted
        elif line.lower().startswith("spelling:"):
            for pair in line.split(":", 1)[1].split(","):
                wrong, _equals, right = (part.strip() for part in pair.partition("="))
                if re.fullmatch(r"[A-Za-z]+", wrong) and plain_name(right):
                    rules["spelling"][wrong] = right
        elif line.lower().startswith("confirmed city:") and "=" in line:
            named, city = line.split(":", 1)[1].split("=", 1)
            rules["confirmed"] += [[one.strip(), city.strip()] for one in named.split(",") if one.strip() and city.strip()]
    complete(rules)
    types = {word.casefold() for word in rules["content_types"]}
    rules["components"] += [
        word for word in search if label(word).casefold() not in types and word not in rules["components"]]
    return rules


def complete(rules: dict) -> None:
    """An event with its own spelling is an event, and a confirmed city is a city."""
    rules["events"] += [said for said in rules["written_as"] if said not in rules["events"]]
    rules["locations"] += [city for _named, city in rules["confirmed"] if city not in rules["locations"]]


def short_year(name: str, rules: dict) -> str:
    """'Northstar25' is Northstar 2025. Only when it is joined to an event: "northstar_25" may be the 25th clip."""
    events = {event.casefold() for event in rules["events"]}  # one may really be called "Harbor25"
    for event in sorted(rules["events"], key=len, reverse=True):
        start = word_pattern(event).rsplit("(?!", 1)[0]
        name = re.sub(rf"({start})(2\d)(?!\d)", lambda match: match.group() if match.group().casefold() in events
                      else f"{match.group(1)} 20{match.groups()[-1]} ", name, flags=re.IGNORECASE)
    return name


def one_slip(word: str, right: str) -> bool:
    """One letter missing, one too many, or one out of its place, inside the word.

    A different letter is not counted: that is as likely to be another word.
    """
    if word[0] != right[0] or word[-1] != right[-1]:
        return False
    def without_one(text):
        return {text[:at] + text[at + 1:] for at in range(len(text))}
    if len(word) == len(right):
        return word != right and sorted(word) == sorted(right) and bool(without_one(word) & without_one(right))
    return right in without_one(word) or word in without_one(right)


def spelled(name: str, rules: dict) -> tuple:
    """(the name with its misspelled words put right, [[as written, corrected], ...]).

    Only the owner's own list, the words in the rules and a few event words are used, and the plan shows each one.
    """
    name = short_year(re.sub(YEAR_EDGE, " ", name), rules).strip()
    told = {wrong.casefold(): right for wrong, right in rules.get("spelling", {}).items()}
    known = {word.casefold(): word for word in EVENT_WORDS}
    for key in ("events", "locations", "content_types", "components", "contractors"):
        known.update({piece.casefold(): piece for word in rules[key] for piece in re.findall(r"[A-Za-z]+", word)})
    listed = [word for key in ("events", "locations", "content_types", "components", "contractors") for word in rules[key]]
    listed += rules.get("written_as", {}).values()
    exact = [match.span() for word in listed for match in re.finditer(word_pattern(word), name, re.IGNORECASE)]
    fixed = []

    def fix(match):
        word = match.group()
        low = word.casefold()
        right = told.get(low)
        already = any(start < match.end() and match.start() < end for start, end in exact)
        if right is None and not already and len(word) >= 5 and low not in known:
            near = [known[each] for each in known if len(each) >= 5 and one_slip(low, each)]
            right = near[0] if len(near) == 1 else None
        if right is None or right.casefold() == low:
            return word
        fixed.append([word, right])
        return right

    return re.sub(r"[A-Za-z]+", fix, name), fixed


def comma_words(blob: str) -> list:
    """The comma-separated words before the first full stop. A search term may be two or three words."""
    words = []
    for part in blob.split(".")[0].split(","):
        word = part.strip()
        if word and len(word.split()) <= 3:
            words.append(word)
    return words


def count_media(root: Path) -> dict:
    """MOV, MXF and MP4 one by one, other video, photos and sound by kind, and the rest as "files"."""
    counts = {"mov": 0, "mxf": 0, "mp4": 0, "video": 0, "photos": 0, "audio": 0, "files": 0}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in {".Trashes", ".Spotlight-V100", ".fseventsd"}]
        for name in filenames:
            if name.lower() in SKIP_FILES or name.startswith("._") or name.endswith("_README.txt"):
                continue
            ext = filetypes.extension(name)
            if ext[1:] in ("mov", "mxf", "mp4"):
                counts[ext[1:]] += 1
            elif filetypes.format_of(name):
                counts[filetypes.format_of(name).lower()] += 1
            else:
                counts["files"] += 1
    return counts


def protected(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    if any(part in CARD_ROOTS or part.startswith(ADOBE_PREFIXES) for part in relative.parts):
        return True
    if any(TEMPLATE.search(part) for part in relative.parts[:-1]):  # the template folder itself may be renamed
        return True
    return any(CARD_NAME.match(part) or RECORDS.search(part) for part in relative.parts)


NUMBER_WORDS = ("zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine")


def word_pattern(word: str) -> str:
    """'Panel Discussions' also matches Panel_Discussions and PanelDiscussions, and 'Day1' DAY 1 and Day one."""
    spaced = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", word.strip())  # CameraOne is also "Camera One"
    spaced = re.sub(r"^(main|back|side)(?=stage$)", r"\1 ", spaced, flags=re.IGNORECASE)
    pieces = [re.escape(piece) for piece in re.split(r"[\s_-]+", spaced) if piece]
    numbered = re.fullmatch(r"([A-Za-z]+)(\d)", word.strip())
    if numbered:
        base, digit = numbered.groups()
        pieces = [base, f"(?:0?{digit}|{NUMBER_WORDS[int(digit)]})"]
    joined = r"[\s_\u00ae-]*".join(pieces)  # a registered mark may follow a company name
    return rf"(?<![A-Za-z0-9]){joined}(?![A-Za-z0-9])"


def boundary_matches(name: str, words: list) -> list:
    """Vocabulary words written in the name, in the order they appear. A longer one wins an overlap."""
    taken: list = []
    for word in sorted(words, key=len, reverse=True):
        for match in re.finditer(word_pattern(word), name, re.IGNORECASE):
            if all(match.end() <= start or match.start() >= end for start, end, _ in taken):
                taken.append((match.start(), match.end(), word))
    return list(dict.fromkeys(word for _start, _end, word in sorted(taken)))


def boundary_find(name: str, words: list) -> str | None:
    """The one vocabulary word in the name. None when there is none, or more than one."""
    found = boundary_matches(name, words)
    return found[0] if len(found) == 1 else None


def label(word: str) -> str:
    """How a word is written in a folder name: two words are joined, not split by underscores."""
    if " " not in word:
        return word
    return "".join(piece[:1].upper() + piece[1:] for piece in word.split())


def kind_word(name: str) -> str | None:
    lower = name.lower()
    for word in EDITED_WORDS:
        if re.search(rf"(?<![a-z0-9]){word}(?![a-z0-9])", lower):
            return "Edited"
    for word in RAW_WORDS:
        if re.search(rf"(?<![a-z0-9]){word}(?![a-z0-9])", lower):
            return "RawFootage"
    return None


def media_counts(counts: dict) -> dict:
    """The counts that must be the same before and after a rename."""
    return {key: count for key, count in counts.items() if key != "files"}


def file_kinds(directory: Path) -> Counter:
    """How many files of each media kind are in this folder. Symlinks are not opened."""
    kinds: Counter = Counter()
    if directory.is_symlink() or not directory.is_dir():
        return kinds
    try:
        names = os.listdir(directory)
    except OSError:
        return kinds
    for name in names:
        kind = None if name.startswith("._") else filetypes.format_of(name)
        path = directory / name
        if kind and not path.is_symlink() and path.is_file():
            kinds[kind] += 1
    return kinds


def event_label(event: str, rules: dict) -> str:
    return rules.get("written_as", {}).get(event) or label(event)


def confirmed_city(event: str, year: str, rules: dict) -> str | None:
    """The city the owner confirmed for this event and year."""
    for named, city in rules.get("confirmed", []):
        facts = own_facts(named, rules)
        if (facts["event"], facts["year"]) == (event, year):
            return city
    return None


def own_facts(name: str, rules: dict) -> dict:
    """What this folder's own name says."""
    spelled = {wanted: said for said, wanted in rules.get("written_as", {}).items() if wanted not in rules["events"]}
    events = list(dict.fromkeys(spelled.get(word, word) for word in boundary_matches(name, [*rules["events"], *spelled])))
    years = sorted(set(re.findall(r"(?<!\d)(20\d{2})(?!\d)", name)))
    locations = boundary_matches(name, rules["locations"])
    components = boundary_matches(name, [word for word in rules["components"] if word not in KIND_LABELS])
    if "Logos" in rules["components"] and "Logos" not in components and boundary_matches(name, ["logo"]):
        components.append("Logos")
    return {
        "events": events,
        "years": years,
        "locations": locations,
        "event": events[0] if len(events) == 1 else None,
        "year": years[0] if len(years) == 1 else None,
        "location": locations[0] if len(locations) == 1 else None,
        "contents": boundary_matches(name, rules["content_types"]),
        "components": components,
        "contractors": boundary_matches(name, rules["contractors"]),
        "kind": kind_word(name),
        "shared": bool(boundary_matches(name, rules.get("shared_words", []))),
    }


def other_words(name: str, rules: dict) -> list:
    """The words the lists do not cover. They stay in the name, so nothing about a folder is lost."""
    patterns = [word_pattern(word) for key in ("events", "locations", "content_types", "components", "contractors")
                for word in rules[key]]
    patterns = [word_pattern(wanted) for wanted in rules.get("written_as", {}).values()] + patterns
    patterns += [rf"(?<![A-Za-z0-9]){word}(?![A-Za-z0-9])" for word in (*RAW_WORDS, *EDITED_WORDS)
                 if not word.startswith("export")]  # worth searching for, so it stays
    if "Logos" in rules["components"]:
        patterns.append(word_pattern("logo"))
    # A year on its own, not one inside a date such as 11-06-2025.
    patterns += [r"(?<!\d)(?<!\d[-.])20\d{2}(?!\d)(?![-.]\d)", "YearUnconfirmed", "LocationUnconfirmed"]
    left = name
    for pattern in patterns:
        left = re.sub(pattern, " ", left, flags=re.IGNORECASE)
    words = [word.strip("-.\u00ae") for word in re.split(r"[\s_,()\[\]]+", left)]
    words = [word for word in words if word]
    order = re.match(r"\d+", name)  # "00_" and "01 " only put folders in order
    if order and len(words) > 0 and words[0] == order.group() and name != words[0]:
        words.pop(0)
    return words


def written_place(name: str, facts: dict, rules: dict) -> str | None:
    """A city that is not in the list, when the name already has it in the city's place.

    Only in a name already built as Event_Year_City or Event_Year_City_Content.
    """
    start = f"{event_label(facts['event'], rules)}_" if facts["event"] else ""
    if not start or not name.casefold().startswith(start.casefold()):
        return None
    pieces = name[len(start):].split("_")
    if len(pieces) < 2 or pieces[0] != (facts["year"] or "YearUnconfirmed") or pieces[1] == "LocationUnconfirmed":
        return None
    place, formula = pieces[1], {*(label(word) for word in rules["content_types"]), *KIND_LABELS}
    if not place.isalpha() or other_words(place, rules) != [place]:
        return None
    return place if len(pieces) == 2 or pieces[2] in formula else None


def is_event_folder(name: str, rules: dict) -> bool:
    """A folder that gets its own zip: it names an event and a year, or is the shared one."""
    facts = own_facts(name, rules)
    return name.startswith("Shared_") or bool(facts["event"] and (facts["years"] or "YearUnconfirmed" in name))


def is_day(word: str) -> bool:
    return bool(re.fullmatch(r"day[\s_-]*\d+", word, re.IGNORECASE))


def is_place(word: str) -> bool:
    return bool(PLACE.search(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", word)))


def is_footage(word: str) -> bool:
    return re.sub(r"[\s_-]", "", word).casefold() in FOOTAGE


def own_subject(facts: dict) -> bool:
    """The folder says what it holds, so the subject above does not apply."""
    return "PromotionalAssets" in facts["contents"] or any(
        not is_day(word) and not is_place(word) for word in facts["components"])


def other_event(facts: dict, inherited: dict) -> bool:
    """This folder is for another event or year than the one above, so that one's city, days and stages do not apply."""
    return any(facts[many] and inherited.get(key) and facts[many] != [inherited[key]]
               for key, many in (("event", "events"), ("year", "years")))


def handed_down(name: str, facts: dict, inherited: dict, rules: dict) -> dict:
    """What a folder's subfolders take from it, whether or not the folder itself can be renamed.

    Its own clear event, year, city, day and stage replace the ones from above. If it names two, neither is passed on.
    """
    context = dict(inherited)
    for key, found in (("event", facts["events"]), ("year", facts["years"])):
        if len(found) == 1:
            context[key] = found[0]
        elif found:
            context.pop(key, None)
    if len(facts["events"]) > 1:
        context.pop("year", None)
    if other_event(facts, inherited):
        for key in FROM_ABOVE:
            context.pop(key, None)
        if context.get("event") != inherited.get("event") and inherited.get("event") and not facts["years"]:
            context.pop("year", None)
    if facts["locations"]:
        context["location"] = facts["location"]
    elif not context.get("location") and context.get("event"):
        context["location"] = written_place(name, facts, rules) or confirmed_city(
            context["event"], context.get("year"), rules)
    if facts["kind"]:  # camera originals and finished exports stay that all the way down
        context["kind"] = facts["kind"]
    places = context.get("places", [])
    for alike in (is_day, is_place):
        own = [word for word in facts["components"] if alike(word)]
        if own:
            places = [word for word in places if not alike(word)] + own[:1 if len(own) == 1 else 0]
    context["places"] = places
    if own_subject(facts):
        context["subjects"] = [word for word in facts["components"] if is_footage(word)]
        if len(context["subjects"]) > 1:  # it holds several, so it cannot speak for what is inside
            context["subjects"] = []
    if facts["contractors"]:
        context["teams"] = facts["contractors"] if len(facts["contractors"]) == 1 else []
    return context


def without_filler(words: list) -> tuple:
    """(the words that say something, the same with the number that followed the filler)."""
    kept, numbered, dropped = [], [], False
    for at, word in enumerate(words):
        low = word.casefold()
        if low in FILLER or (low == "new" and words[at + 1:at + 2] and words[at + 1].casefold() == "folder"):
            dropped = True
        elif dropped and word.isdigit():
            numbered.append(word)
        else:
            kept.append(word)
            numbered.append(word)
            dropped = False
    return kept, numbered


def walk_dirs(root: Path, only: str = "") -> list:
    """Every folder that may be renamed. With `only`, the others beside it are listed but not opened."""
    found = []
    for dirpath, dirnames, _filenames in os.walk(root):
        current = Path(dirpath)
        kept = []
        for name in sorted(dirnames):
            path = current / name
            if name.startswith(".") or name.lower() in SYSTEM_DIRS or path.is_symlink() or protected(path, root):
                continue
            if not only or current != root or name == only:
                kept.append(name)
            found.append(path)
        dirnames[:] = kept
    return found


def contents_of(path: Path, rules: dict) -> tuple:
    """(media files of each kind, content words on subfolders) anywhere under this folder.

    Files inside camera card folders count. The names of those folders are not read.
    """
    kinds, words = file_kinds(path), set()
    if path.is_symlink() or not path.is_dir():
        return kinds, words
    for dirpath, dirnames, _filenames in os.walk(path, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames
            if not name.startswith((".", *ADOBE_PREFIXES)) and not (current / name).is_symlink()
            and not TEMPLATE.search(name)  # sample clips are not event media
        ]
        if current == path:
            continue
        kinds.update(file_kinds(current))
        if not protected(current, path):
            facts = own_facts(spelled(current.name, rules)[0], rules)
            words.update(facts["contents"] or (["PromotionalAssets"] if "Logos" in facts["components"] else []))
    return kinds, words


def holds_cards(path: Path) -> bool:
    """Camera card folders directly inside mean this is what the camera wrote."""
    try:
        return any(child.is_dir() and (child.name in CARD_ROOTS or CARD_NAME.match(child.name)) for child in path.iterdir())
    except OSError:
        return False


def shared_row(relative: Path, name: str) -> dict:
    """Material for more than one event goes together in one folder at the top."""
    if re.search(r"sound[\s_-]*effect", name, re.IGNORECASE):
        new_name = "Shared_Audio_SoundEffects"
    elif re.search(r"music", name, re.IGNORECASE):
        new_name = "Shared_Audio_Music"
    elif re.search(r"logo", name, re.IGNORECASE):
        new_name = "Shared_PromotionalAssets_Logos"
    else:
        new_name = SHARED_HOME
    note = "No event name on the folder. Treated as shared material."
    if new_name == SHARED_HOME:
        return ready_or_same(relative, new_name, note)
    return dict(row(relative, "rename", new_name, note), to=f"{SHARED_HOME}/{new_name}")


def speed_tests(root: Path, only: str = "") -> list:
    """Disk speed test files are not event media."""
    found = []
    folders = walk_dirs(root, only)
    for folder in [path for path in folders if path.relative_to(root).parts[0] == only] if only else [root, *folders]:
        if folder.name == NOT_MEDIA:
            continue
        try:
            inside_it = sorted(folder.iterdir())
        except OSError:  # a folder that cannot be read is left alone
            continue
        for path in inside_it:
            if SPEED_TEST.fullmatch(path.name) and path.is_file() and not path.is_symlink():
                found.append(dict(row(path.relative_to(root), "rename", path.name, "A disk speed test, not event media."),
                                  to=f"{NOT_MEDIA}/{path.name}"))
    return found


def links_out(folder: Path) -> bool:
    """A relative link to something outside this folder would break if the folder moved."""
    base = os.path.abspath(folder)
    for dirpath, dirnames, filenames in os.walk(base):
        for name in (*dirnames, *filenames):
            link = os.path.join(dirpath, name)
            if os.path.islink(link) and not os.path.isabs(os.readlink(link)):
                leads = os.path.normpath(os.path.join(dirpath, os.readlink(link)))
                if leads != base and not leads.startswith(base + os.sep):
                    return True
    return False


def taken(item: dict, source: Path, target: Path) -> bool:
    """Something is already there. A plain rename may meet itself; a move, or an earlier round's shortcut, may not."""
    return os.path.lexists(target) and (
        bool(item.get("to")) or target.is_symlink() or not target.samefile(source))


def target_of(root: Path, item: dict) -> Path:
    """Where a row puts its folder or file."""
    return root / item["to"] if item.get("to") else (root / item["path"]).parent / item["new_name"]


def propose(path: Path, root: Path, rules: dict, inherited: dict, found: dict | None = None) -> dict:
    """The plan's row for one folder. `found` is what evidence.py read in its files: they only fill gaps."""
    found = found or {}
    subject = found.get("subject")
    relative = path.relative_to(root)
    name, fixed = spelled(path.name, rules)
    facts = own_facts(name, rules)
    if other_event(facts, inherited):
        inherited = {key: value for key, value in inherited.items() if key not in FROM_ABOVE}
        if facts["event"] and inherited.get("event") and facts["event"] != inherited["event"]:
            inherited.pop("year", None)  # Harbor inside Northstar 2024 need not be from 2024
    guess = inherited.get("guess", {})
    if path.name in SHARED_KINDS and not inherited.get("shared") and not inherited.get("event"):
        return shared_row(relative, relative.name)  # named before there was one place for these
    if path.name.startswith("Shared_") or path.name == NOT_MEDIA:
        return row(relative, "keep", path.name, "Already the shared or not-event folder.")
    for key, what in (("events", "event"), ("locations", "city"), ("years", "year")):
        if len(facts[key]) > 1:
            return row(relative, "needs-decision", "", f"The name has more than one {what}. Nothing was guessed.")
    event = facts["event"] or inherited.get("event") or found.get("event") or guess.get("event")
    if guess.get("event") != event or (found.get("year") and found["year"] != guess.get("year", found["year"])):
        guess = {}  # what these files say beats what the files of the whole folder above say
    year = facts["year"] or inherited.get("year") or found.get("year") or guess.get("year") or "YearUnconfirmed"
    top = len(relative.parts) == 1 and not inherited.get("inside")
    if inherited.get("shared") and not facts["event"]:
        return row(relative, "keep", relative.name, "Inside shared material. Left as it is.")
    if not event and facts["shared"]:
        return with_spelling(shared_row(relative, name), fixed)
    if not event:
        return row(relative, "needs-decision", "", "No event name on this folder or its parent. Nothing was guessed.")
    kinds, words = contents_of(path, rules)
    if TEMPLATE.search(path.name):  # its sample clips and pictures are not event media
        kinds, words = Counter(), set()
    words.update(facts["contents"])
    mixed = len(kinds) > 1 or len(words) > 1
    if subject == "PromotionalAssets":
        facts["contents"] = facts["contents"] or [subject]
    elif subject and subject not in map(label, facts["components"]):
        facts["components"] = [*facts["components"], subject]
    for key in ("components", "contractors"):
        facts[key] = [word for word in found.get(key, []) if word not in facts[key]] + facts[key]
    content = facts["contents"]  # every one the folder itself states
    if not content and "Logos" in facts["components"]:
        content = ["PromotionalAssets"]
    if not content and not mixed:
        content = sorted(words or kinds)
    elif not content and not top and kinds:  # a few stills among the clips do not make it something else
        most, count = kinds.most_common(1)[0]
        if count >= 0.8 * sum(kinds.values()) and not words - {most}:
            content = [most]
        elif most != "Video" and words == {"PromotionalAssets"}:  # logos, fonts and pictures together
            content = ["PromotionalAssets"]
    kind = facts["kind"]
    if not kind and (content == ["Video"] or (not content and kinds["Video"])):
        kind = inherited.get("kind") or ("RawFootage" if holds_cards(path) else None)
    if not top:
        facts["location"] = facts["location"] or inherited.get("location") or found.get("location") or guess.get("location")
        places = [word for word in inherited.get("places", []) + guess.get("places", []) if word not in facts["components"] and not any(
            alike(word) and any(map(alike, facts["components"])) for alike in (is_day, is_place))]
        above = [] if own_subject(facts) else inherited.get("subjects", [])
        facts["components"] = places + above + facts["components"]
        facts["contractors"] = facts["contractors"] or inherited.get("teams", [])
    fuller = []  # names that keep more of the old words, for when two folders would get the same one
    parts = [event_label(event, rules), year]
    if top and not facts["location"]:
        facts["location"] = written_place(name, facts, rules) or confirmed_city(event, year, rules) or found.get("location")
    if top:
        parts.append(label(facts["location"]) if facts["location"] else "LocationUnconfirmed")
    elif facts["location"]:
        parts.append(label(facts["location"]))
    stated = facts["contents"] or facts["kind"] or facts["components"] or facts["contractors"]
    if top and not stated and not mixed and not found:  # nothing to add but its own other words
        parts += [word for word in other_words(name, rules) if word != facts["location"]]
    elif top and mixed:  # it stops at the place, unless everything in it has one subject
        if subject and subject.casefold() not in [part.casefold() for part in parts]:
            parts.append(subject)
    else:
        for word in (*content, kind, *facts["components"], *facts["contractors"]):
            if word and label(word).casefold() not in [part.casefold() for part in parts]:
                parts.append(label(word))
        rest = [word for word in other_words(name, rules) if word != facts["location"]]  # repeats too: "Day 2 Card 2" is not "Day 2 Card"
        about = [word for word in facts["components"] if not is_day(word) and not is_place(word)]
        if about or "PromotionalAssets" in content:
            kept, numbered = without_filler(rest)
            fuller = ["_".join(parts + words) for words in (numbered, rest) if words != kept]
            rest = kept
        parts += rest
    new_name = "_".join(parts)
    note = "Some of it comes from the file names." if found else "Event and year come from the parent." if not facts["event"] or not facts["year"] else "Built only from words already on the folder."
    if top and "LocationUnconfirmed" in parts:
        note = "No city was written on the folder, so the name says LocationUnconfirmed."
    item = with_spelling(ready_or_same(relative, new_name, note), fixed)
    return dict(item, fuller=fuller) if fuller else item


def with_spelling(item: dict, fixed: list) -> dict:
    if fixed and item["action"] == "rename":
        item["spelling"] = fixed
        changes = ", ".join(f"{wrong} becomes {right}" for wrong, right in fixed)
        item["note"] = f"Spelling: {changes}. {item['note']}"
    return item


def row(relative: Path, action: str, new_name: str, note: str) -> dict:
    return {
        "path": relative.as_posix(),
        "action": action,
        "new_name": new_name,
        "note": note,
    }


def ready_or_same(relative: Path, new_name: str, note: str) -> dict:
    action = "keep" if relative.name == new_name else "rename"
    return row(relative, action, new_name, note)


def keep_apart(root: Path, changes: list) -> None:
    """Folders that lost only filler words, and would now share a name, get their number back, or else the words."""
    while True:
        used = Counter(target_of(Path("."), item).as_posix().casefold() for item in changes if item["new_name"])
        clashing = [item for item in changes if item.get("fuller") and (
            used[target_of(Path("."), item).as_posix().casefold()] > 1
            or taken(item, root / item["path"], target_of(root, item)))]
        if not clashing:
            break
        for item in clashing:
            item["new_name"] = item["fuller"].pop(0)
            item["action"] = "keep" if item["new_name"] == Path(item["path"]).name else "rename"
    for item in changes:
        item.pop("fuller", None)


def settle_targets(changes: list) -> None:
    """Ask instead of renaming when two folders would land on one name, or only the case would change."""
    groups = {}
    for item in changes:
        if item["action"] != "rename":
            continue
        groups.setdefault(target_of(Path("."), item).as_posix().casefold(), []).append(item)
    for group in groups.values():
        if len(group) < 2:
            continue
        for item in group:
            item["action"] = "needs-decision"
            item["new_name"] = ""
            item.pop("to", None)
            item["note"] = "Another folder here would get the same name. Nothing was guessed."
    for item in changes:
        if item["action"] != "rename":
            continue
        old = Path(item["path"]).name
        if old != item["new_name"] and old.casefold() == item["new_name"].casefold():
            item["action"] = "needs-decision"
            item["new_name"] = ""
            item["note"] = "The new name differs only by letter case, so the old shortcut cannot sit beside it."


def identity(path: Path) -> list:
    """Which folder this is, so that another one with the same name is not mistaken for it."""
    info = os.stat(path, follow_symlinks=False)
    return [info.st_ino, getattr(info, "st_birthtime", 0)]


MADE_UP = 2 ** 63  # exFAT gives an empty file a number from here up, and a new one now and then


def same_identity(now: list, known: list | None) -> bool:
    """`known` is empty if a round stopped before it was written down. Then nothing matches."""
    return now == known or (bool(known) and len(known) == 2 and now[1] == known[1] and min(now[0], known[0]) >= MADE_UP)


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def event_above(root: Path, rules: dict) -> dict:
    """What the chosen folder's subfolders take from it, if it is an event folder or inside one.

    Only a folder that states both an event and a year counts. A drive's own name never does:
    a drive named after a company is not one event.
    """
    context: dict = {}
    home, chosen = Path.home(), root.absolute()
    for folder in reversed([chosen, *chosen.parents]):
        if folder == home or folder in home.parents or folder.parent == Path("/Volumes"):
            continue
        name = spelled(folder.name, rules)[0]
        facts = own_facts(name, rules)
        if context or (facts["event"] and facts["year"]):
            context = handed_down(name, facts, {**context, "inside": True}, rules)
    return context


def build_plan(root: Path, rules: dict, only: str = "", found: dict | None = None) -> dict:
    """What would change inside `root`. With `only`, just that folder in it and everything below.

    `found` gives a folder's path what evidence.py read in its files. Without it, only the rules are used.
    """
    if any(part in CARD_ROOTS or part.startswith(ADOBE_PREFIXES) or RECORDS.search(part) or CARD_NAME.match(part)
           for part in (root / only).parts) or any(TEMPLATE.search(part) for part in root.parts):
        raise SystemExit("This is a camera card, template, editing or copy-log folder. Choose the event folder above it.")
    counts = count_media(root / only)
    changes = []
    inherited_by = {Path("."): event_above(root, rules)}
    if root.name.startswith("Shared_"):
        inherited_by[Path(".")]["shared"] = True
    for path in walk_dirs(root, only):  # parents come before their subfolders
        inherited = inherited_by.get(path.parent.relative_to(root), {})
        inside_it = (found or {}).get(path, {})
        changes.append(propose(path, root, rules, inherited, inside_it))
        name = spelled(path.name, rules)[0]
        handed = handed_down(name, own_facts(name, rules), inherited, rules)
        guess = {key: inside_it[key] for key in ("event", "year", "location") if inside_it.get(key)}
        if guess:  # read in its files, so kept apart from what is written on the folders
            guess["places"] = [word for word in inside_it.get("components", []) if is_day(word) or is_place(word)]
            handed["guess"] = {**{key: handed[key] for key in ("event", "year") if handed.get(key)}, **guess}
        inherited_by[path.relative_to(root)] = handed
        if path.name.startswith("Shared_") or changes[-1].get("to"):
            inherited_by[path.relative_to(root)]["shared"] = True
    changes += speed_tests(root, only)
    keep_apart(root, changes)
    settle_targets(changes)
    for item in changes:
        if item["action"] != "rename":
            continue
        source = root / item["path"]
        target = target_of(root, item)
        if item.get("to") and source.is_dir() and links_out(source):
            item["action"], item["new_name"] = "needs-decision", ""
            item.pop("to")
            item["note"] = "It holds a link to something outside it, and moving it would break that link."
        elif taken(item, source, target):
            item["action"], item["new_name"] = "needs-decision", ""
            item.pop("to", None)
            item["note"] = "Something here already has the new name. Nothing was guessed."
    if only:  # left until now, so a clash with a folder beside it is still noticed
        changes = [item for item in changes if item["path"].split("/")[0] == only]
    for item in changes:
        if item["action"] == "rename":
            item["identity"] = identity(root / item["path"])
    return {"root": str(root.resolve()), "identity": identity(root), "counts": counts, "changes": changes,
            "inside_event": bool(inherited_by[Path(".")]), "only": only}


def shown(text: str) -> str:
    """One row on screen, whatever is in a folder name."""
    return "".join(char if char.isprintable() else "?" for char in text)


def counted(items: list, rename: str, move: str) -> str:
    """'rename 3 folders and move 1 item', from plan rows or finished changes."""
    moves = sum(bool(item.get("to")) for item in items)
    said = [f"{word} {count} {what}{'' if count == 1 else 's'}"
            for word, count, what in ((rename, len(items) - moves, "folder"), (move, moves, "item")) if count]
    return " and ".join(said)


def render(plan: dict) -> str:
    if "photos" not in plan["counts"]:
        raise SystemExit("This plan was made by an older version. Run plan again.")
    lines = [
        f"Media before: {plan['counts']['mov']} MOV, {plan['counts']['mxf']} MXF, "
        f"{plan['counts']['mp4']} MP4, {plan['counts']['video']} other video, "
        f"{plan['counts']['photos']} photos, {plan['counts']['audio']} sound files, "
        f"{plan['counts']['files']} other files.",
        "No folder will be deleted. Camera files stay under their current names.",
        "",
    ]
    for item in plan["changes"]:
        if item["action"] == "rename":
            verb = "move  " if item.get("to") else "rename"
            lines.append(shown(f"{verb}  {item['path']}  ->  {item.get('to') or item['new_name']}"))
            lines.append(shown(f"        {item['note']}"))
        elif item["action"] == "needs-decision":
            lines.append(shown(f"skip    {item['path']}"))
            lines.append(shown(f"        {item['note']}"))
    if not any(item["action"] == "rename" for item in plan["changes"]):
        lines.append("No renames are ready.")
    return "\n".join(lines)


def safe_label(name: str) -> str:
    cleaned = re.sub(r"[^\w.-]+", "_", name.strip())
    return cleaned.strip("._") or "Drive"


def folder_note_name(folder_name: str) -> str:
    """The note is named for the folder it sits in, so search finds that event."""
    return f"{safe_label(folder_name)}_README.txt"


def drive_note_name(root: Path) -> str:
    """The drive list is named for the disk, not called README.txt."""
    return f"{safe_label(root.name)}_Drive_README.txt"


def readme_text(new_name: str, old_name: str, note: str) -> str:
    words = new_name.split("_") + re.split(r"[\s_,-]+", old_name)  # the old words stay searchable
    seen = {word.casefold(): word for word in reversed(words) if word}
    search = ", ".join(sorted(seen.values(), key=lambda word: words.index(word)))
    return (
        f"{new_name}\n"
        f"Renamed from {old_name}. {note}\n"
        f"Original folder name: {old_name}\n"
        f"Search: {search}\n"
    )


def hide(path: Path) -> None:
    """Hide a shortcut or plan file. Do not follow a symlink onto the renamed folder."""
    if sys.platform != "darwin":
        return
    flag = getattr(os, "UF_HIDDEN", 0x8000)
    try:
        os.lchflags(path, os.lstat(path).st_flags | flag)
    except (OSError, AttributeError):
        eprint(f"Could not hide the old-name shortcut: {path.name}")


def plain_name(name) -> bool:
    """One name, not a route to somewhere else."""
    return isinstance(name, str) and name not in ("", ".", "..") and "/" not in name and "\\" not in name


def inside(root: Path, relative) -> bool:
    """True if this path from a plan or undo file stays on the chosen disk."""
    if not isinstance(relative, str) or Path(relative).is_absolute() or ".." in Path(relative).parts:
        return False
    base, target = root.resolve(), (root / relative).resolve()
    return target == base or base in target.parents


def write_text_safely(path: Path, text: str) -> None:
    """Write beside, then swap in. Nothing already on the disk is emptied or written through."""
    if path.is_symlink() or (path.exists() and not path.is_file()):
        raise SystemExit(f"Something unexpected is at {path.name} on this disk, so it was not written.")
    handle, temporary = tempfile.mkstemp(prefix=".organize-", dir=path.parent)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            out.write(text)
        os.replace(temporary, path)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def is_folder(path: Path, known: list) -> bool:
    """True if this is the very folder the organizer renamed, not another with its name."""
    try:
        return not path.is_symlink() and (path.is_dir() or path.is_file()) and same_identity(identity(path), known)
    except OSError:
        return False


def settled(root: Path, relative: str) -> Path | None:
    """The folder at this path on the disk, only if no shortcut is followed to reach it."""
    current = root.resolve()
    for part in Path(relative).parts:
        current = current / part
        if part == ".." or current.is_symlink() or not current.is_dir():
            return None
    return current


def spots(root: Path, action: dict) -> tuple:
    """(old path, new path) of a recorded change, each None if its folder is not there."""
    parent = settled(root, action["parent"])
    where = settled(root, Path(action["to"]).parent.as_posix()) if action.get("to") else parent
    return parent and parent / action["old"], where and where / action["new"]


def find_undo(root: Path) -> tuple:
    """(file, record) for the renames made on this disk, or (None, None).

    A record belongs here if a folder it renamed is here, whatever the disk is called today.
    """
    if not UNDO_DIR.is_dir():
        return None, None
    found, later = None, {}  # later: a record's file name, and the round made after it
    for path in sorted(UNDO_DIR.glob("*.json"), key=lambda each: each.stat().st_mtime, reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if record.get("after"):
                later[record["after"]] = (path, record)
            if not found and any(place and is_folder(place, action["identity"])
                                 for action in record["actions"] for place in spots(root, action)):
                found = (path, record)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    # A later round comes first even if its folders have been moved away since.
    while found and found[0].name in later:
        found = later.pop(found[0].name)
    return found or (None, None)


def last_round(folder: Path) -> tuple:
    """(disk, file, record that must be undone first) for the last renames that touched this folder, or three Nones.

    They may have started from any folder above it. A folder counts only if it is the recorded one, not just its name.
    """
    records = []
    for path in UNDO_DIR.glob("*.json") if UNDO_DIR.is_dir() else ():
        try:
            records.append((path.stat().st_mtime_ns, path, json.loads(path.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    for _when, path, record in sorted(records, key=lambda one: one[0], reverse=True):
        for disk in (folder, *folder.parents):
            try:
                if any(place and (place == folder or place in folder.parents or folder in place.parents)
                       and is_folder(place, action["identity"])
                       for action in record["actions"] for place in spots(disk, action)):
                    first, newest = find_undo(disk)
                    return disk, path, newest if first and first != path else None
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
    return None, None, None


def finished(root: Path, record: dict) -> bool:
    """Every folder in this record is where the round put it, so another round may follow."""
    if "unfinished" in record:
        return not record["unfinished"]
    for action in record["actions"]:  # written before rounds were marked
        place = root / (action.get("to") or f"{action['parent']}/{action['new']}")
        if not is_folder(place.resolve(), action["identity"]):
            return False
    return True


def read_undo(root: Path) -> tuple:
    """The record for this disk, only if every entry stays on it."""
    path, record = find_undo(root)
    if not record:
        raise SystemExit("This computer has no organizer undo record for this disk.")
    refused = "The undo record is not one this tool can trust. Nothing was changed."
    try:
        note = record.get("root_readme") or ""
        good = not note or (plain_name(note) and note.endswith("_README.txt"))
        for action in record["actions"]:
            readme = action.get("readme") or ""
            good = good and inside(root, action["parent"]) and plain_name(action["old"]) and plain_name(action["new"])
            good = good and (not readme or (plain_name(readme) and readme.endswith("_README.txt")))
            to, made = action.get("to") or "", action.get("made") or ""
            good = good and (not to or (inside(root, to) and Path(to).name == action["new"]))
            good = good and made in ("", SHARED_HOME, NOT_MEDIA)
    except (ValueError, KeyError, TypeError, AttributeError):
        raise SystemExit(refused) from None
    if not good:
        raise SystemExit(refused)
    return path, record


def preflight(root: Path, renames: list) -> None:
    seen = {}
    for item in renames:
        if not inside(root, item.get("path")) or not plain_name(item.get("new_name")):
            raise SystemExit("The plan names something outside this disk. Nothing was changed.")
        source = root / item["path"]
        new_name = item["new_name"]
        if root.resolve() not in source.resolve().parents:
            raise SystemExit("The plan names the disk itself. Nothing was changed.")
        if item.get("to") and item["to"] not in (f"{SHARED_HOME}/{new_name}", f"{NOT_MEDIA}/{new_name}"):
            raise SystemExit("The plan moves something to a place this tool does not use. Nothing was changed.")
        if source.is_symlink() or not (source.is_dir() or (item.get("to") and source.is_file())):
            raise SystemExit(f"Missing folder, nothing was changed: {item['path']}")
        if not new_name or new_name in {".", ".."} or "/" in new_name or "\\" in new_name:
            raise SystemExit(f"Refusing the new name for {item['path']}. Nothing was changed.")
        key = target_of(Path("."), item).as_posix().casefold()
        if key in seen:
            raise SystemExit(f"{new_name} would be used twice. Nothing was changed.")
        seen[key] = item["path"]
        if not item.get("to") and source.name != new_name and source.name.casefold() == new_name.casefold():
            raise SystemExit(f"{item['path']} differs only by case from {new_name}. Nothing was changed.")
        target = target_of(root, item)
        if taken(item, source, target):
            raise SystemExit(f"{new_name} already exists. Nothing was changed.")


def rollback(root: Path, record: Path, done: list, root_readme: str, after: str) -> list:
    note = root / root_readme if root_readme else None
    sha = digest(note.read_text(encoding="utf-8")) if note and note.is_file() else ""
    return finish_undo(root, record, list(reversed(done)), root_readme, sha, after)


def shortcut_text(action: dict) -> str:
    """What the old-name shortcut points at, from where it sits."""
    return os.path.relpath(action["to"], action["parent"]) if action.get("to") else action["new"]


def apply_plan(root: Path, plan: dict) -> list:
    if Path(plan["root"]).resolve() != root.resolve():
        raise SystemExit("This plan was written for a different disk. Run plan again.")
    earlier_path, earlier = find_undo(root)
    follows = earlier_path.name if earlier else ""
    if earlier and not finished(root, earlier):  # a finished one is fine: undo takes the newest first
        raise SystemExit("An earlier rename or undo on this disk did not finish. Put the old names back first.")
    only = plan.get("only", "")
    before = count_media(root / only)
    if media_counts(before) != media_counts(plan["counts"]):
        raise SystemExit("The video, photo or sound count changed after the plan was written. Run plan again.")
    renames = [item for item in plan["changes"] if item["action"] == "rename"]
    renames.sort(key=lambda item: item["path"].count("/"), reverse=True)
    if not renames:
        raise SystemExit("No renames are ready. Nothing was changed.")
    preflight(root, renames)
    if plan.get("identity") != identity(root) or any(
        not same_identity(identity(root / item["path"]), item.get("identity") or []) for item in renames
    ):
        raise SystemExit("These are not the folders that were previewed. Make a new plan.")
    done = []
    root_readme = ""
    UNDO_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = UNDO_DIR / f"{secrets.token_hex(8)}.json"
    try:
        for item in renames:
            source = root / item["path"]
            old_name = source.name
            target = target_of(root, item)
            # Looked at again now: earlier renames take time, and only the previewed folder may move.
            parent = settled(root, Path(item["path"]).parent.as_posix())
            if not parent or not is_folder(parent / old_name, item["identity"]):
                raise SystemExit(f"{item['path']} changed since the preview.")
            entry = {
                "parent": source.parent.relative_to(root).as_posix(),
                "old": old_name,
                "new": item["new_name"],
                "identity": item["identity"],
                "readme": "",
            }
            if item.get("to"):
                entry["to"] = item["to"]
                if not os.path.lexists(target.parent):
                    entry["made"] = target.parent.name
            done.append(entry)
            save_undo(root, record, done, "", follows)  # written down before anything moves
            if taken(item, source, target):  # made since the check
                raise SystemExit(f"{item['new_name']} already exists.")
            if entry.get("made"):
                target.parent.mkdir()
                entry["made_identity"] = identity(target.parent)
                save_undo(root, record, done, "", follows)
            if item.get("to") and settled(root, target.parent.relative_to(root).as_posix()) is None:
                raise SystemExit(f"{target.parent.name} is not a normal folder on this disk.")
            source.rename(target)
            if target.is_file():
                continue  # a speed test: nothing points at it, and it needs no note
            os.symlink(shortcut_text(entry), source)
            hide(source)
            note_name = folder_note_name(item["new_name"])
            readme = target / note_name
            if not readme.exists() and not readme.is_symlink():
                text = readme_text(item["new_name"], old_name, item["note"])
                write_text_safely(readme, text)
                entry["readme"], entry["sha"] = note_name, digest(text)
                save_undo(root, record, done, "", follows)
        root_readme = write_root_readme(root, plan)
        after = count_media(root / only)
        if only:  # it may have a new name, and parts of it may have moved out
            now = [target_of(root, item) for item in renames if item["path"] == only] or [root / only]
            now += [root / item["to"] for item in renames if item.get("to") and item["path"] != only]
            found = [count_media(place) for place in now if place.is_dir()]
            after = {key: sum(one[key] for one in found) for key in before}
        if media_counts(before) != media_counts(after):
            raise SystemExit("Media counts changed.")
        save_undo(root, record, done, root_readme, follows, unfinished=False)
    except BaseException as exc:  # Ctrl-C too
        blocked = rollback(root, record, done, root_readme, follows)
        if blocked:
            raise SystemExit(f"Renaming stopped part way. {blocked_message(blocked)}") from exc
        if isinstance(exc, SystemExit):
            raise SystemExit(f"{exc} The renames were undone.") from None
        raise
    return done


def write_root_readme(root: Path, plan: dict) -> str:
    if plan.get("inside_event") or plan.get("only"):  # the list of all events belongs at the top of the drive
        return ""
    note_name = drive_note_name(root)
    readme = root / note_name
    if readme.exists() or readme.is_symlink():
        return ""
    label = root.name or "Drive"
    names = []
    for item in plan["changes"]:
        if item["path"].count("/") == 0 and item["new_name"] and item["action"] in {"rename", "keep"}:
            names.append(item["new_name"])
    lines = [label, "Event folders on this drive.", ""]
    lines.extend(f"- {name}" for name in names)
    lines.append("")
    write_text_safely(readme, "\n".join(lines))
    return note_name


def save_undo(root: Path, record: Path, done: list, root_readme: str, after: str, unfinished: bool = True) -> None:
    payload = {"actions": list(reversed(done)), "root_readme": root_readme, "after": after, "unfinished": unfinished}
    if root_readme:
        payload["root_sha"] = digest((root / root_readme).read_text(encoding="utf-8"))
    write_text_safely(record, json.dumps(payload, indent=2) + "\n")


def unchanged(path: Path, sha: str) -> bool:
    """A note this tool wrote that nobody has replaced or added to."""
    try:
        return path.is_file() and not path.is_symlink() and digest(path.read_text(encoding="utf-8")) == sha
    except (OSError, UnicodeError):
        return False


def undo_actions(root: Path, actions: list) -> list:
    """Put folders back, parents first. Returns the entries that could not be restored."""
    blocked: list = []
    made: list = []
    stuck: list = []  # original paths of folders that are not back under their old names
    for action in actions:
        here = Path(action["parent"]) / action["old"]
        # Looked at again for every entry: putting a parent back changes where a path leads.
        old_path, new_path = (None, None) if any(folder in here.parents for folder in stuck) else spots(root, action)
        if not old_path:
            blocked.append(action)
            stuck.append(here)
            continue
        if action.get("made"):
            made.append(action)
        if is_folder(old_path, action["identity"]):
            continue  # never moved, or already back
        if not new_path or not is_folder(new_path, action["identity"]):  # gone, or another folder took its name
            blocked.append(action)
            stuck.append(here)
            continue
        shortcut = old_path.is_symlink() and os.readlink(old_path) == shortcut_text(action)
        if shortcut:
            old_path.unlink()
        if os.path.lexists(old_path):  # something else has taken the old name
            blocked.append(action)
            stuck.append(here)
            continue
        try:
            new_path.rename(old_path)
        except OSError:  # locked, say: old project paths must keep working
            if shortcut and not os.path.lexists(old_path):
                os.symlink(shortcut_text(action), old_path)
                hide(old_path)
            blocked.append(action)
            stuck.append(here)
            continue
        note_name = action.get("readme") or ""
        if note_name == folder_note_name(action["new"]) and unchanged(old_path / note_name, action.get("sha")):
            (old_path / note_name).unlink()
    for action in made:  # a folder this tool added goes only if it is still that one and nothing is in it
        folder = root / action["made"]
        try:
            if is_folder(folder, action.get("made_identity")):
                folder.rmdir()
        except OSError:  # whoever is still in there clears it on the next undo
            for left in blocked:
                if left.get("to", "").startswith(action["made"] + "/"):
                    left["made"], left["made_identity"] = action["made"], action["made_identity"]
                    break
    return blocked


def finish_undo(root: Path, record: Path, actions: list, root_readme: str, root_sha: str = "",
                after: str = "") -> list:
    """Undo these entries. The record is removed only once every one of them is back."""
    blocked = undo_actions(root, actions)
    if blocked:
        left = {"actions": blocked, "root_readme": root_readme, "root_sha": root_sha, "after": after,
                "unfinished": True}
        write_text_safely(record, json.dumps(left, indent=2) + "\n")
        return blocked
    if root_readme == drive_note_name(root) and unchanged(root / root_readme, root_sha):
        (root / root_readme).unlink()
    record.unlink(missing_ok=True)
    return []


def undo(root: Path) -> list:
    path, record = read_undo(root)
    # Marked before anything moves, so a round cannot be added to a half-undone drive.
    write_text_safely(path, json.dumps(dict(record, unfinished=True), indent=2) + "\n")
    return finish_undo(root, path, record["actions"], record.get("root_readme") or "", record.get("root_sha") or "",
                       record.get("after") or "")


def blocked_message(blocked: list) -> str:
    names = ", ".join(action["new"] for action in blocked[:3])
    return f"{len(blocked)} could not be put back ({names}). Move what is in the way, then undo again."


def confirm(prompt: str, assume_yes: bool) -> None:
    if assume_yes:
        return
    if not sys.stdin.isatty():
        raise SystemExit("Refusing to change folders with no keyboard. Re-run with --yes after reading the plan.")
    answer = input(prompt)
    if answer.strip().lower() != "y":
        raise SystemExit("Cancelled. No folders were renamed.")


def command_import(args) -> None:
    rules = lists_from_text(Path(args.txt).expanduser().read_text())
    text = json.dumps(rules, indent=2) + "\n"
    if args.out:
        destination = Path(args.out).expanduser()
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(text)
        os.chmod(destination, 0o600)
        eprint(f"Wrote the word lists to {destination}")
        return
    print(text, end="")


def command_plan(args) -> None:
    root = Path(args.path).expanduser().resolve()
    if not root.is_dir():
        raise SystemExit(f"Not a folder: {root}")
    plan = build_plan(root, load_rules(Path(args.rules).expanduser()))
    print(render(plan))
    destination = root / PLAN_NAME
    write_text_safely(destination, json.dumps(plan, indent=2) + "\n")
    hide(destination)
    eprint(f"Plan saved on the disk as {PLAN_NAME}. Nothing was renamed.")


def command_apply(args) -> None:
    root = Path(args.path).expanduser().resolve()
    plan_path = root / PLAN_NAME
    if not plan_path.is_file():
        raise SystemExit("No plan on this disk. Run plan first.")
    plan = json.loads(plan_path.read_text())
    ready = [item for item in plan["changes"] if item["action"] == "rename"]
    print(render(plan))
    if not ready:
        return
    confirm(f"{counted(ready, 'Rename', 'move').capitalize()}? [y/N] ", args.yes)
    done = apply_plan(root, plan)
    print(f"{counted(done, 'Renamed', 'moved').capitalize()}. Old folder names remain as hidden shortcuts. undo puts them back.")


def command_undo(args) -> None:
    root = Path(args.path).expanduser().resolve()
    read_undo(root)  # refuse a bad record before asking
    confirm("Put the renamed folders back? [y/N] ", args.yes)
    blocked = undo(root)
    if blocked:
        raise SystemExit(blocked_message(blocked))
    print("Folders restored. Shortcuts created by the organizer were removed.")
    if find_undo(root)[1]:
        print("An earlier rename is still in place. Run undo again to go back further.")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Rename contractor folders from a local rules file. Deletes nothing.")
    sub = parser.add_subparsers(dest="command", required=True)
    imported = sub.add_parser("import-txt", help="Turn the plain-text rules into a local JSON word list")
    imported.add_argument("txt")
    imported.add_argument("--out")
    imported.set_defaults(func=command_import)
    plan = sub.add_parser("plan", help="Show renames and write them on the disk. Change nothing.")
    plan.add_argument("path")
    plan.add_argument("--rules", required=True)
    plan.set_defaults(func=command_plan)
    apply = sub.add_parser("apply", help="Rename the folders in the saved plan, after a yes")
    apply.add_argument("path")
    apply.add_argument("--yes", action="store_true")
    apply.set_defaults(func=command_apply)
    undo = sub.add_parser("undo", help="Put back the last organize apply")
    undo.add_argument("path")
    undo.add_argument("--yes", action="store_true")
    undo.set_defaults(func=command_undo)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
