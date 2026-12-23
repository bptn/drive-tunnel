#!/usr/bin/env python3
"""Work out what a folder holds from the names in it, and say how sure that is.

Plain code, no AI. It reads names only: it never opens, moves or renames a file.
It suggests only labels that are in the owner's rules file. A wrong name is worse than no name.
"""

from __future__ import annotations

import argparse
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path

import organize
from filetypes import AUDIO, HELPERS, PHOTOS, SUBTITLES, VIDEO, extension, format_of

SPOKEN = VIDEO | AUDIO | PHOTOS
# (what the owner's rules may call it, file types that can show it, clear words, unclear words)
SUBJECTS = (
    (("interview", "interviews"), SPOKEN,
     ("interview", "talking head", "sit down", "vox pop", "testimonial"), ("int",)),
    (("broll", "b-roll", "b roll"), VIDEO,
     ("b roll", "cutaway"), ("crowd", "audience", "drone", "venue", "slow motion", "slow mo")),
    (("panel", "panels", "panel discussion", "panel discussions"), SPOKEN,
     ("panel discussion", "panelist", "round table", "fireside chat"), ("panel",)),
    (("keynote", "keynotes"), SPOKEN, ("keynote",), ("opening", "speech")),
    (("behindthescenes", "behind the scenes", "bts"), SPOKEN, ("behind the scenes", "bts"), ("setup",)),
    (("headshot", "headshots"), PHOTOS, ("headshot",), ("portrait",)),
    (("promotionalassets", "promotional assets"), None,
     ("logo", "lower third", "end card", "watermark"), ("font",)),
    (("subtitles",), SUBTITLES, ("subtitle", "caption"), ()),
)
# A view of the room, not a subject of its own: "panel_audience" is still the panel.
VIEWS = {"broll"}
CAMERA_WORDS = {
    "pana", "dsc", "dscf", "dscn", "gopr", "gopro", "sony", "canon", "nikon", "tascam", "bmpcc", "mavic",
    "dji", "zoom", "img", "mvi", "movi", "lumix", "osmo", "insta", "hero",
}
# Words that say nothing about what is in a folder, so nobody is asked about them.
GENERAL = CAMERA_WORDS | {
    "about", "after", "again", "angle", "audio", "backup", "before", "best", "camera", "card", "clip", "clips",
    "close", "copy", "deleted", "down", "edit", "edited", "export", "exported", "extra", "file", "files", "final",
    "folder", "folders", "footage", "from", "full", "good", "guest", "host", "image", "images", "into", "item",
    "last", "left", "list", "main", "master", "misc", "more", "movie", "multicam", "next", "only", "original",
    "part", "photo", "photos", "pick", "picks", "pickup", "proxy", "random", "recording", "render", "right",
    "scan", "scene", "select", "selects", "sequence", "setup", "shot", "shots", "side", "sound", "stuff", "sync",
    "synced", "take", "takes", "temp", "test", "that", "they", "this", "tight", "timeline", "track", "untitled",
    "version", "video", "videos", "what", "wide", "with", "your",
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february", "march",
    "april", "june", "july", "august", "september", "october", "november", "december", "morning", "afternoon",
    "evening", "night",
}
YEAR_EDGE = r"(?<=[A-Za-z])(?=20\d\d(?!\d))|(?<=20\d\d)(?=[A-Za-z])"  # "Harbor2024" is two words
STRONG_FILES, STRONG_SHARE, STRONG_ODD, MIXED_ODD = 3, 0.8, 0.05, 0.2
ASK_FILES, ASK_SHARE = 3, 0.2


def without_accents(text: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", text) if not unicodedata.combining(char))


def split_joined(text: str) -> str:
    """'InterviewJohn' is two words. So is 'INTSarah'."""
    return re.sub(r"(?<=[a-z])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", text)


def counted(names: list) -> list:
    """The files that say something about the folder. Subtitles count only where there is nothing else."""
    told = [name for name in names if extension(name) not in HELPERS]
    return told or [name for name in names if extension(name) in SUBTITLES]


def phrase_pattern(phrase: str) -> str:
    """The words of a phrase, joined or apart, with or without a last s. Digits may touch it."""
    return r"(?<![A-Za-z])" + r"[\s_.-]*".join(map(re.escape, phrase.split())) + r"s?(?![A-Za-z])"


class Words:
    """What the words in a name mean, from the owner's rules and the clear and unclear words above."""

    def __init__(self, rules: dict):
        self.rules = rules
        self.subjects, slips = [], set()
        listed = {word.casefold(): word for key in ("content_types", "components") for word in rules[key]}
        for called, types, clear, unclear in SUBJECTS:
            own = next((listed[name] for name in listed if name.replace("_", " ") in called), None)
            if own is None:
                continue  # the owner's rules do not have it, so it is never suggested
            slips.update(form for word in clear if " " not in word and len(word) >= 5 for form in (word, word + "s"))
            self.subjects.append((organize.label(own), called[0], types, self.pattern(clear), self.pattern(unclear)))
        self.listed = {piece.casefold() for key in ("events", "locations", "content_types", "components", "contractors")
                       for word in rules[key] for piece in re.findall(r"[^\W\d_]+", without_accents(split_joined(word)))}
        self.told = {wrong.casefold(): right for wrong, right in rules.get("spelling", {}).items()}
        self.slips, self.seen, self.read = slips, {}, {}

    @staticmethod
    def pattern(phrases: tuple):
        return re.compile("|".join(map(phrase_pattern, phrases)), re.IGNORECASE) if phrases else None

    def right(self, word: str) -> str:
        """The word, or its correct spelling when it is one slip away from a clear word."""
        low = word.casefold()
        if low not in self.seen:
            near = [] if low in self.listed or low in self.slips or len(low) < 5 else [
                each for each in self.slips if organize.one_slip(low, each)]
            self.seen[low] = self.told.get(low) or (near[0] if len(near) == 1 else None)
        return self.seen[low] or word

    def text(self, name: str) -> tuple:
        """(the name as written and with joined words apart, its corrected words)."""
        fixed = []

        def fix(match):
            word, right = match.group(), self.right(match.group())
            if right.casefold() != word.casefold():
                fixed.append([word, right])
            return right

        plain = without_accents(name)
        whole, apart = (re.sub(r"[A-Za-z]+", fix, each) for each in (plain, split_joined(plain)))
        return f"{whole}\n{apart}", [list(pair) for pair in dict.fromkeys(map(tuple, fixed))]

    def clues(self, name: str, ending: str | None = None) -> tuple:
        """({subject: (clear, the word)}, corrected words) for one file, or for a folder's own name."""
        text, fixed = self.text(name)
        found, views = {}, set()
        for subject, called, types, clear, unclear in self.subjects:
            if ending is not None and types is not None and ending not in types:
                continue
            for sure, pattern in ((True, clear), (False, unclear)):
                match = next((each for each in pattern.finditer(text)
                              if not re.search(r"(?<![a-z])(?:no|not)[\s_.-]*$", text[:each.start()], re.IGNORECASE)),
                             None) if pattern else None
                if match:
                    found[subject] = (sure, re.sub(r"[\s_.-]+", " ", match.group()).casefold())
                    if called in VIEWS:
                        views.add(subject)
                    break
        if any(sure for sure, _word in found.values()):  # "interview_crowd" is an interview
            found = {subject: clue for subject, clue in found.items() if clue[0]}
        elif len(found) > 1:
            found = {subject: clue for subject, clue in found.items() if subject not in views}
        return found, fixed

    def file(self, filename: str) -> tuple:
        return self.clues(Path(filename).stem, extension(filename))

    def listed_in(self, filename: str) -> dict:
        """The owner's events, years, cities, stages, days and camera teams written in a file name."""
        stem = without_accents(Path(filename).stem)
        # Numbered takes say the same thing, so each name is read once. Years and single digits (Day 1) stay.
        key = re.sub(r"\d{2,}", lambda digits: digits.group() if re.fullmatch(r"20\d\d", digits.group()) else "00", stem)
        if key not in self.read:
            facts = organize.own_facts(f"{key}\n{re.sub(YEAR_EDGE, ' ', split_joined(key))}", self.rules)
            subjects = {subject for subject, *_rest in self.subjects}
            self.read[key] = {
                "event": facts["events"], "year": facts["years"], "location": facts["locations"],
                "components": [word for word in facts["components"] if organize.label(word) not in subjects],
                "contractors": facts["contractors"]}
        return self.read[key]

    def unknown(self, filename: str, known: set) -> list:
        """Real words in a file name that no list explains. A camera's own name has none."""
        stem = without_accents(Path(filename).stem)
        if re.fullmatch(r"[A-Z]{1,8}[_-]?\d{3,}", stem):
            return []
        words = [word.casefold() for word in re.findall(r"[^\W\d_]+", split_joined(stem))]
        return list(dict.fromkeys(
            word for word in words
            if len(word) >= 4 and re.search(r"[aeiouy]|[^a-z]", word)
            and not {word, word.rstrip("s")} & (known | self.listed | GENERAL)))


def result(status: str, subject: str | None = None, **more) -> dict:
    """strong, weak, mixed, ask or nothing, with what a person needs to see to judge it."""
    return {"status": status, "subject": subject, "subjects": [], "why": "", "odd": [], "spelling": [], **more}


def spoken(words: list) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


def decide(names: list, words: Words, context: str = "") -> dict:
    """The subject of these files. `context` is what the folder and those above it are called."""
    names = counted(names)
    support: dict = {}  # subject: {file: (clear, word)}
    spelling, silent = [], []
    for name in names:
        clues, fixed = words.file(name)
        if clues:
            spelling += [pair for pair in fixed if pair not in spelling]
        else:
            silent.append(name)
        for subject, clue in clues.items():
            support.setdefault(subject, {})[name] = clue
    total, told = len(names), len(names) - len(silent)
    ranked = sorted(support, key=lambda subject: len(support[subject]), reverse=True)
    answer = result("nothing", why="The file names don't say what's inside.")
    if ranked:
        lead = ranked[0]
        files = support[lead]
        odd = sorted({name for subject in ranked[1:] for name in support[subject]})
        clear = sum(sure for sure, _word in files.values())
        said = [word for word, _count in Counter(word for _sure, word in files.values()).most_common(2)]
        why = f"{'All' if len(files) == total else 'Only' if len(files) < STRONG_SHARE * total else ''} " \
              f"{len(files)}{'' if len(files) == total else f' of {total}'} " \
              f"file{'' if total == 1 else 's'} mention{'s' if len(files) == 1 else ''} {' or '.join(said)}."
        why = why.strip() if total > 1 else f"The file mentions {said[0]}."
        tied = len(ranked) > 1 and len(support[ranked[1]]) == len(files)
        if tied or len(odd) > MIXED_ODD * told:
            answer = result("mixed", subjects=ranked, odd=odd, why=f"This folder has {spoken(ranked)}.")
        elif clear >= STRONG_FILES and clear >= STRONG_SHARE * total and len(odd) < STRONG_ODD * told:
            answer = result("strong", lead, subjects=ranked, odd=odd, why=why)
        else:
            answer = result("weak", lead, subjects=ranked, odd=odd, why=why)
        answer.update(spelling=spelling, clear=clear > 0)
    if answer["status"] != "strong":
        repeated = repeated_word(silent, words, context)
        if repeated and repeated[1] >= ASK_SHARE * total:
            word, count = repeated
            answer.update(status="ask", subject=None, word=word, why=f'{count} files say "{word}". What is that?')
    return answer


def repeated_word(names: list, words: Words, context: str) -> tuple | None:
    """(word, how many files say it) for the word a person should be asked about.

    Words always written together, such as a first and last name, are asked about together.
    """
    known = {word.casefold() for word in re.findall(r"[^\W\d_]+", without_accents(split_joined(context)))}
    files: dict = {}
    for at, name in enumerate(names):
        for word in words.unknown(name, known):
            files.setdefault(word, set()).add(at)
    if not files:
        return None
    top = max(files.values(), key=len)
    if len(top) < ASK_FILES:
        return None
    return " ".join([word for word in files if files[word] == top][:3]), len(top)


def direct_files(folder: Path) -> tuple:
    """(names of the files in this folder and in its camera cards, its other subfolders). Links are not followed."""
    names, inside = [], []
    try:
        with os.scandir(folder) as entries:
            found = sorted(entries, key=lambda entry: entry.name)
    except OSError:  # a folder that cannot be read says nothing
        return [], []
    for entry in found:
        lower = entry.name.casefold()
        if entry.is_symlink() or entry.name.startswith(".") or lower.endswith((".zip.partial", "_readme.txt")) \
                or lower == "thumbs.db":
            continue
        if entry.is_file():
            names.append(entry.name)
        elif entry.name in organize.CARD_ROOTS or organize.CARD_NAME.match(entry.name):
            for _path, dirnames, filenames in os.walk(entry.path):
                dirnames[:] = sorted(name for name in dirnames if not name.startswith("."))
                names += sorted(name for name in filenames if not name.startswith("."))
        elif not (entry.name.startswith(organize.ADOBE_PREFIXES) or organize.TEMPLATE.search(entry.name)
                  or organize.RECORDS.search(entry.name) or lower in organize.SYSTEM_DIRS):
            inside.append(Path(entry.path))
    return names, inside


def together(parts: list) -> dict:
    """One answer for a folder from its own files and its subfolders. It keeps only what they all share."""
    if len(parts) == 1:
        return parts[0]
    subjects = list(dict.fromkeys(subject for part in parts for subject in (
        part["subjects"] if part["status"] == "mixed" else [part["subject"]]) if subject))
    if len(subjects) > 1:
        return result("mixed", subjects=subjects, why=f"This folder has {spoken(subjects)}.")
    if subjects and all(part["subject"] for part in parts):
        return result("weak" if any(part["status"] == "weak" for part in parts) else "strong", subjects[0],
                      subjects=subjects, why=f"Everything inside is {subjects[0]}.",
                      odd=[name for part in parts for name in part["odd"]])
    return result("nothing", why="The folders inside don't all say the same thing.")


def own_name(folder: Path, answer: dict, formats: Counter, words: Words) -> dict:
    """What the owner wrote on the folder wins. If its contents say something else, ask."""
    clues, fixed = words.clues(folder.name)
    clear = [subject for subject, (sure, _word) in clues.items() if sure]
    sure_inside = answer["status"] == "strong" or (answer["status"] == "weak" and answer.get("clear"))
    if len(clear) == 1:
        if sure_inside and answer["subject"] != clear[0]:
            return result("ask", subjects=[clear[0], answer["subject"]], odd=answer["odd"],
                          why=f'"{folder.name}" says {clear[0]}, but its files say {answer["subject"]}.')
        return result("strong", clear[0], subjects=clear, spelling=fixed, why="The folder's own name says so.")
    stated = organize.own_facts(folder.name, words.rules)["contents"]
    if len(stated) == 1 and stated[0] in ("Video", "Photos", "Audio") and formats:
        most, count = formats.most_common(1)[0]
        total = sum(formats.values())
        if most != stated[0] and count >= STRONG_SHARE * total:
            kind = {"Video": "video", "Photos": "photos", "Audio": "sound"}[most]
            return result("ask", subjects=answer["subjects"], why=f'"{folder.name}" says {stated[0]}, but '
                          f"{count} of its {total} files are {kind}.")
    if answer["status"] == "nothing" and len(clues) == 1:
        (subject, (_sure, word)), = clues.items()
        return result("weak", subject, subjects=[subject], why=f'The folder\'s own name says "{word}".')
    return answer


def weakest(*statuses: str) -> str:
    return "weak" if "weak" in statuses else "strong"


def placed(names: list, known: dict, folder: Path, words: Words, split: bool) -> tuple:
    """(what the file names add to what is already written, "strong" or "weak", a question if they disagree, odd files).

    `known` is what the folder and those above it say. `split` is True when the files are in several subfolders.
    A year counts only beside an event's name: on its own it is as likely to be a camera's number.
    """
    names = counted(names)
    read = {name: words.listed_in(name) for name in names}
    adds, status, odd = {}, "strong", []
    where = f'"{folder.name}"'
    for key, what in (("event", "event"), ("year", "year"), ("location", "city")):
        event = known.get("event") or adds.get("event")
        said = {name: facts[key] for name, facts in read.items() if facts[key] and (
            key == "event" or (event in facts["event"] if key == "year" else set(facts["event"]) <= {event}))}
        if not said:
            continue
        tally = Counter(value for values in said.values() for value in values)
        value = known.get(key) or tally.most_common(1)[0][0]
        others = [name for name, values in said.items() if values != [value]]
        if len(others) > MIXED_ODD * len(said):
            if known.get(key):
                other = next(each for each, _count in tally.most_common() if each != value)
                return {}, "", f"The {what} above or on {where} is {value}, but {tally[other]} of its files say {other}.", others
            if key == "event":
                question = "" if split else f"The files name more than one event: {spoken(sorted(tally))}."
                return {}, "", question, others
            continue  # the name says it is not confirmed, or leaves it out
        odd += others
        if not known.get(key):
            adds[key] = value
            if tally[value] < STRONG_FILES or tally[value] < STRONG_SHARE * len(names) \
                    or len(others) >= STRONG_ODD * len(said):
                status = "weak"
    for key in ("components", "contractors"):
        tally = Counter(value for facts in read.values() for value in facts[key])
        for value, count in tally.items():
            if count < STRONG_FILES or count < STRONG_SHARE * len(names) or value in known.get(key, []):
                continue
            day = next((each for each in known.get(key, []) if is_day(each) and is_day(value)), None)
            if day:
                return {}, "", f"The day above or on {where} is {day}, but {count} of its files say {value}.", []
            adds.setdefault(key, []).append(value)
    return adds, status, "", odd


def is_day(word: str) -> bool:
    return bool(re.fullmatch(r"day[\s_-]*\d+", word, re.IGNORECASE))


def handed(folder: Path, above: dict, words: Words) -> dict:
    """What is known in this folder: what it says itself, then what the folders above say."""
    facts = organize.own_facts(organize.spelled(folder.name, words.rules)[0], words.rules)
    known = {**organize.handed_down(facts, above)}
    if len(facts["locations"]) == 1:
        known["location"] = facts["locations"][0]
    elif facts["event"] and facts["event"] != above.get("event"):
        known.pop("location", None)
    if known.get("event") and not known.get("location"):
        city = organize.confirmed_city(known["event"], known.get("year"), words.rules)
        if city:
            known["location"] = city
    days = any(is_day(word) for word in facts["components"])
    for key in ("components", "contractors"):
        kept = [word for word in above.get(key, []) if not (days and is_day(word))]
        known[key] = facts[key] + [word for word in kept if word not in facts[key]]
    return known


def look_inside(top: Path, words: Words, above: dict | None = None) -> dict:
    """{folder: what it holds} for `top` and every folder below it, the deepest ones first.

    "adds" is what the names inside supply for the folder's name. It is empty when there is a question about them.
    """
    answers: dict = {}

    def visit(folder: Path, over: str, inherited: dict) -> tuple:
        names, inside = direct_files(folder)
        context = f"{over} {folder.name}"
        known = handed(folder, inherited, words)
        formats = Counter(kind for kind in map(format_of, names) if kind)
        parts = [decide(names, words, context)] if counted(names) else []
        every = list(names)
        for child in inside:
            answer, held, below = visit(child, context, known)
            formats.update(held)
            every += below
            if answer:
                parts.append(answer)
        if not parts:
            return None, formats, every
        if len(parts) > 1 and organize.own_facts(folder.name, words.rules)["event"]:
            # An event folder is not named for one subject because that is all it holds today.
            parts = [result("nothing", why="The folders inside are named one by one.")]
        answer = own_name(folder, together(parts), formats, words)
        adds, status, question, odd = placed(every, known, folder, words, len(parts) > 1)
        if question:
            answers[folder] = {**answer, "status": "ask", "subject": None, "why": question, "odd": odd, "adds": {}}
            return answer, formats, every
        shown = dict(answer, adds=dict(adds))
        if answer["subject"]:
            shown["adds"]["subject"] = answer["subject"]
        if adds:
            told = spoken([str(organize.label(value)) for key in ("event", "year", "location", "components", "contractors")
                           if key in adds for value in ([adds[key]] if isinstance(adds[key], str) else adds[key])])
            extra = f"The file names say {told}."
            if answer["status"] in ("strong", "weak"):
                shown.update(status=weakest(answer["status"], status), why=f"{answer['why']} {extra}")
            elif answer["status"] == "nothing":
                shown.update(status=status, why=extra)
            else:
                shown["why"] = f"{answer['why']} {extra}"
            shown["odd"] = sorted({*answer["odd"], *odd})
        answers[folder] = shown
        return answer, formats, every

    visit(top, "", above or {})
    return answers


def suggestions(root: Path, rules: dict, only: str = "") -> list:
    """Every folder the organizer may rename, with today's name from the rules and the one its contents suggest.

    Nothing is renamed. `today` and `suggested` are empty when there is no name.
    """
    words = Words(rules)
    above = organize.event_above(root, rules)
    answers = {}
    for top in [root / only] if only else direct_files(root)[1]:
        answers.update(look_inside(top, words, above))
    found = {path: answer["adds"] for path, answer in answers.items() if answer["adds"]}
    today = organize.build_plan(root, rules, only)["changes"]
    better = organize.build_plan(root, rules, only, found)["changes"]
    rows = []
    for before, after in zip(today, better):
        answer = dict(answers.get(root / before["path"]) or result("nothing", why="There are no files to go by."))
        if answer["status"] in ("strong", "weak") and not after["new_name"]:
            answer.update(status="nothing", why=after["note"])  # the subject alone is not a name
        rows.append({**answer, "path": before["path"], "today": before["new_name"], "suggested": after["new_name"],
                     "note": after["note"]})
    return rows


def main(argv: list | None = None) -> int:
    """Show the suggestions for a drive or folder. Nothing is renamed."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--rules", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.folder.is_dir():
        raise SystemExit("That folder is not there.")
    for row in suggestions(args.folder, organize.load_rules(args.rules)):
        if row["status"] == "nothing":
            continue
        print(organize.shown(f"{row['status']:7} {row['path']}  ->  {row['suggested'] or '(no name yet)'}"))
        print(organize.shown(f"        {row['why']}"))
    print("Nothing was renamed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
