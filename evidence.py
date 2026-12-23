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
from filetypes import AUDIO, HELPERS, NOTES, PHOTOS, SUBTITLES, VIDEO, extension, format_of

SPOKEN = VIDEO | AUDIO | PHOTOS
# (what the owner's rules may call it, file types that can show it, clear words, unclear words)
SUBJECTS = (
    (("interview", "interviews"), SPOKEN,
     ("interview", "talking head", "sit down", "vox pop", "testimonial"), ("int", "intv", "intvw")),
    (("broll", "b-roll", "b roll"), SPOKEN,
     ("b roll", "b rol", "b rolll", "cutaway"), ("crowd", "audience", "drone", "venue", "slow motion", "slow mo")),
    (("panel", "panels", "panel discussion", "panel discussions"), SPOKEN,
     ("panel discussion", "panelist", "round table", "fireside chat"), ("panel",)),
    (("keynote", "keynotes"), SPOKEN, ("keynote", "key note"), ("opening", "speech")),
    (("behindthescenes", "behind the scenes", "bts"), SPOKEN, ("behind the scenes", "bts"), ("setup",)),
    (("headshot", "headshots"), PHOTOS, ("headshot",), ("portrait",)),
    (("promotionalassets", "promotional assets"), None,
     ("logo", "lower third", "end card", "watermark"), ("font",)),
    (("subtitles",), SUBTITLES, ("subtitle", "caption"), ()),
)
# A view of the room, not a subject of its own: "panel_audience" is still the panel.
VIEWS = {"broll"}
# "led_panel" is equipment, not a discussion. It is no clue, so the person is asked what it is.
FULL_DATE = re.compile(r"(?<!\d)(20\d\d)(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)")  # 20250427
SHORT_DAY = re.compile(r"(?<![A-Za-z0-9])D0?([1-9])(?![A-Za-z0-9])")
NEGATED = re.compile(r"(?<![a-z])(?:no|not)[\s_.-]*$", re.IGNORECASE)
CAMERA = re.compile(r"(?<![a-z])(?:cam(?:era)?[\s_-]*0?([a-d1-9])(?![a-z0-9])|([a-d])[\s_-]*cam(?:era)?(?![a-z]))", re.IGNORECASE)
EQUIPMENT = re.compile(r"(?<![a-z])(?:led|lcd|solar|control|electrical)[\s_.-]*$", re.IGNORECASE)
CAMERA_WORDS = {
    "pana", "dsc", "dscf", "dscn", "gopr", "gopro", "sony", "canon", "nikon", "tascam", "bmpcc", "mavic",
    "dji", "zoom", "img", "mvi", "movi", "lumix", "osmo", "insta", "hero",
}
CAMERA_NUMBER = re.compile(rf"(?<![A-Za-z])(?:{'|'.join(sorted(CAMERA_WORDS))})[_-]?\d+|(?<![A-Za-z])[A-Z]{{1,3}}\d{{4,}}", re.IGNORECASE)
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
    if any(map(format_of, told)):  # a shot list beside the clips does not make them less clear
        told = [name for name in told if extension(name) not in NOTES]
    return told or [name for name in names if extension(name) in SUBTITLES]


def phrase_pattern(phrase: str) -> str:
    """The words of a phrase, joined or apart, with or without a last s. Digits may touch it."""
    return r"(?<![A-Za-z])" + r"[\s_.-]*".join(map(re.escape, phrase.split())) + r"s?(?![A-Za-z])"


def squeezed(word: str) -> str:
    """'Panel Discussions', 'panel_discussions' and 'PanelDiscussions' are one label."""
    return re.sub(r"[\s_-]", "", word).casefold()


class Words:
    """What the words in a name mean, from the owner's rules and the clear and unclear words above."""

    def __init__(self, rules: dict):
        self.rules = rules
        self.subjects, slips = [], set()
        listed = {squeezed(word): word for key in ("content_types", "components") for word in rules[key]}
        named = {squeezed(called) for names, *_rest in SUBJECTS for called in names}
        for called, types, clear, unclear in SUBJECTS:
            own = next((listed[squeezed(name)] for name in called if squeezed(name) in listed), None)
            if own is None:
                continue  # the owner's rules do not have it, so it is never suggested
            # A word the owner uses as a label of its own, such as Testimonials, means that label.
            clear, unclear = (tuple(word for word in some if squeezed(word) in called
                                    or not {squeezed(word), squeezed(word) + "s"} & (listed.keys() - named))
                              for some in (clear, unclear))
            self.subjects.append((organize.label(own), called[0], types, clear, unclear))
        for plain, own in listed.items():
            if plain not in named and plain not in GENERAL and not (
                    organize.is_day(own) or organize.is_place(own)):
                word = re.sub(r"s$", "", re.sub(r"[\s_-]+", " ", split_joined(own)).casefold())
                self.subjects.append((organize.label(own), plain, None, (word,), ()))
        for _own, _called, _types, clear, _unclear in self.subjects:
            slips.update(form for word in clear if " " not in word and len(word) >= 5 for form in (word, word + "s"))
        self.subjects = [(own, called, types, self.pattern(clear), self.pattern(unclear))
                         for own, called, types, clear, unclear in self.subjects]
        self.listed = {form for key in ("events", "locations", "content_types", "components", "contractors", "shared_words")
                       for word in rules.get(key, []) for piece in re.findall(
                           r"[^\W\d_]+", without_accents(split_joined(word)).casefold())
                       for form in (piece, re.sub(r"s$", "", piece))}
        self.told = {wrong.casefold(): right for wrong, right in rules.get("spelling", {}).items()}
        self.slips, self.seen, self.read = slips, {}, {}
        lists = ("events", "locations", "content_types", "components", "contractors")
        self.written = {without_accents(word): word for key in lists for word in rules[key]}
        self.plain = {**rules, **{key: [without_accents(word) for word in rules[key]] for key in lists}}
        self.numbers = {digits for word in self.written for digits in re.findall(r"\d{2,}", word)}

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
        """([the name as written, the name with joined words apart], its corrected words)."""
        fixed = []

        def fix(match):
            word, right = match.group(), self.right(match.group())
            if right.casefold() != word.casefold():
                fixed.append([word, right])
            return right

        plain = without_accents(name)
        whole, apart = (re.sub(r"[A-Za-z]+", fix, each) for each in (plain, split_joined(plain)))
        return [whole, apart], [list(pair) for pair in dict.fromkeys(map(tuple, fixed))]

    def clues(self, name: str, ending: str | None = None) -> tuple:
        """({subject: (clear, the word)}, corrected words) for one file, or for a folder's own name."""
        texts, fixed = self.text(name)
        found, views = {}, set()
        for subject, called, types, clear, unclear in self.subjects:
            if ending is not None and types is not None and ending not in types:
                continue
            for sure, pattern in ((True, clear), (False, unclear)):
                if not sure and called in VIEWS and ending is not None and ending not in VIDEO:
                    continue  # a photo of the crowd is a photo
                match = next((each for text in texts for each in pattern.finditer(text)
                              if not NEGATED.search(text[:each.start()])
                              and not (called == "panel" and not sure and EQUIPMENT.search(text[:each.start()]))),
                             None) if pattern else None
                if match:
                    found[subject] = (sure, re.sub(r"[\s_.-]+", " ", match.group()).casefold())
                    if called in VIEWS:
                        views.add(subject)
                        if ending is None and not sure:
                            del found[subject]  # a folder called "Drone" keeps that word, and it says no more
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
        stem = organize.short_year(without_accents(Path(filename).stem), self.plain)
        stem = re.sub(r"(?<![A-Za-z])(D|Day[\s_-]*)0([1-9])(?!\d)", r"\1\2", stem, flags=re.IGNORECASE)
        stem = FULL_DATE.sub(r"\1 ", CAMERA_NUMBER.sub(" ", stem))
        # Numbered takes say the same thing, so each name is read once. Years and the rules' own numbers stay.
        key = re.sub(r"\d{2,}", lambda digits: digits.group() if re.fullmatch(r"20\d\d", digits.group())
                     or digits.group() in self.numbers else "00", stem)
        if key not in self.read:
            # The bar keeps a phrase from being made of the end of one spelling and the start of the next.
            apart = re.sub(organize.YEAR_EDGE, " ", key)
            spellings = f"{key} | {apart} | {split_joined(apart)}"
            facts = organize.own_facts(spellings, self.plain)
            if facts["events"] and SHORT_DAY.search(spellings):  # alone, "D2" is as likely to be a camera
                facts = organize.own_facts(SHORT_DAY.sub(r"Day\1", spellings), self.plain)
            self.read[key] = {
                "event": facts["events"], "year": facts["years"], "location": facts["locations"],
                "components": [word for word in facts["components"] if organize.is_day(word) or organize.is_place(word)],
                "contractors": facts["contractors"]}
            for name, found in self.read[key].items():
                self.read[key][name] = [self.written.get(word, word) for word in found]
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
    support: dict = {}  # subject: {which file: (clear, word)}
    spelling, silent = [], []
    for at, name in enumerate(names):
        clues, fixed = words.file(name)
        if clues:
            spelling += [pair for pair in fixed if pair not in spelling]
        else:
            silent.append(name)
        for subject, clue in clues.items():
            support.setdefault(subject, {})[at] = clue
    total, told = len(names), len(names) - len(silent)
    ranked = sorted(support, key=lambda subject: len(support[subject]), reverse=True)
    answer = result("nothing", why="The file names don't say what's inside.")
    if ranked:
        lead = ranked[0]
        files = support[lead]
        odd = [names[at] for at in sorted({at for subject in ranked[1:] for at in support[subject]})]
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
        answer.update(spelling=spelling, clear=clear, share=clear / total, files=len(files), said=said[0])
    if answer["status"] != "strong":
        repeated = repeated_word(silent, words, context)
        if repeated and (repeated[1] >= max(ASK_FILES, ASK_SHARE * total) or repeated[1] == total):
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
    if len(top) < 2:
        return None
    together = [word for word in files if files[word] == top][:3]
    said = re.compile(phrase_pattern(" ".join(together)), re.IGNORECASE)
    if not all(said.search(split_joined(without_accents(names[at]))) for at in top):
        together = together[:1]
    return " ".join(together), len(top)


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
    # A question with no agreed subject must reach the folder above. Otherwise that folder's
    # own name is shown as certain while the files asked for something else.
    questions = [part for part in parts if part["status"] == "ask"]
    if questions:  # a sibling with a subject must not hide a question
        return questions[0]
    subjects = list(dict.fromkeys(subject for part in parts for subject in (
        part["subjects"] if part["status"] == "mixed" else [part["subject"]]) if subject))
    if len(subjects) > 1:
        return result("mixed", subjects=subjects, why=f"This folder has {spoken(subjects)}.")
    if subjects and all(part["subject"] for part in parts):
        odd = [name for part in parts for name in part["odd"]]
        sure = not odd and all(part["status"] == "strong" for part in parts)
        return result("strong" if sure else "weak", subjects[0], subjects=subjects, odd=odd, clear=sum(part.get("clear", 0) for part in parts),
                      share=min(part.get("share", 1) for part in parts),
            why=f"Everything inside is {subjects[0]}{', apart from the odd files' if odd else ''}.")
    return result("nothing", why="The folders inside don't all say the same thing.")


def one_stray(part: dict) -> bool:
    """One clip that names another subject, among files that do not. A strong or mixed reading is not a stray."""
    return part["status"] not in ("strong", "mixed") and part.get("clear", 0) <= 1 and part.get("share", 1) < 0.5


def part_subjects(part: dict) -> list:
    if part["status"] == "mixed":
        return [subject for subject in part["subjects"] if subject]
    return [part["subject"]] if part.get("subject") else []


def only_strays(clear_subject: str, pieces: list) -> bool:
    """True when the other subject is one stray clip in all, even if the clips sit in different cards."""
    others = [part for part in pieces if any(subject != clear_subject for subject in part_subjects(part))]
    if not others or any(part["status"] in ("strong", "mixed", "ask") for part in others):
        return False
    return sum(part.get("clear", 0) for part in others) <= 1 and all(part.get("share", 1) < 0.5 for part in others)


def from_the_files(clear_subject: str, pieces: list, where: str) -> dict | None:
    """A question or a real disagreement that a combined answer can drop when a sibling says nothing."""
    questions = [part for part in pieces if part["status"] == "ask"]
    if questions:
        return questions[0]
    if only_strays(clear_subject, pieces):
        return None
    others = []
    for part in pieces:
        for subject in part_subjects(part):
            if subject != clear_subject and subject not in others:
                others.append(subject)
    if not others:
        return None
    whose = "its" if where[0] == chr(34) else "these"
    return result("ask", subjects=list(dict.fromkeys([clear_subject, *others])),
                  why=f"{where} says {clear_subject}, but {whose} files say {spoken(others)}.")


def own_name(folder: Path, answer: dict, formats: Counter, words: Words, above: list, pieces: list | None = None) -> dict:
    """What the owner wrote on the folder wins, then the subject written on a folder above. If its contents say something else, ask."""
    name = organize.spelled(folder.name, words.rules)[0]
    clues, fixed = words.clues(name)
    clear = [subject for subject, (sure, _word) in clues.items() if sure]
    where, said = f'"{folder.name}"', "The folder's own name says so."
    if not clear and above:
        clear, fixed = list(map(organize.label, above)), []
        where, said = "The folder above", f"The folder above says {clear[0]}."
    stated = organize.own_facts(name, words.rules)["contents"]
    if len(stated) == 1 and stated[0] in ("Video", "Photos", "Audio") and formats:
        most, count = formats.most_common(1)[0]
        total = sum(formats.values())
        if most != stated[0] and count >= STRONG_SHARE * total:
            kind = {"Video": "video", "Photos": "photos", "Audio": "sound"}[most]
            return result("ask", subjects=answer["subjects"], why=f'"{folder.name}" says {stated[0]}, but '
                          f"{count} of its {total} files are {kind}.")
    if len(clear) == 1:
        # A question stands. So does a real disagreement. One stray clip among other files does not.
        pieces = pieces if pieces is not None else [answer]
        if answer["status"] == "ask":
            return answer
        if answer["status"] == "mixed" and not only_strays(clear[0], pieces):
            held = spoken(answer["subjects"])
            return result("ask", subjects=list(dict.fromkeys([clear[0], *answer["subjects"]])), odd=answer["odd"],
                          why=f"{where} says {clear[0]}, but {'its' if where[0] == chr(34) else 'these'} files say {held}.")
        found = from_the_files(clear[0], pieces, where)
        if found:
            return found
        other = answer.get("subject") not in (None, clear[0])
        if other and not one_stray(answer):
            held = spoken([answer["subject"]])
            return result("ask", subjects=list(dict.fromkeys([clear[0], *answer["subjects"]])), odd=answer["odd"],
                          why=f"{where} says {clear[0]}, but {'its' if where[0] == chr(34) else 'these'} files say {held}.")
        if other and answer.get("files", 0) > 1:  # unclear words are not a disagreement, but they are a doubt
            return result("weak", clear[0], subjects=clear, spelling=fixed,
                          why=f"{said[:-1]}, but {answer['files']} files mention {answer['said']}.")
        odd = answer["odd"] if answer["subject"] == clear[0] else []
        return result("strong", clear[0], subjects=clear, odd=odd, spelling=fixed, why=said)
    if len(clear) > 1:
        pieces = pieces if pieces is not None else [answer]
        if answer["status"] == "ask":
            return answer
        questions = [part for part in pieces if part["status"] == "ask"]
        if questions:
            return questions[0]
        outside, outside_parts = [], []
        for part in pieces:
            for subject in part_subjects(part):
                if subject not in clear:
                    outside_parts.append(part)
                    if subject not in outside:
                        outside.append(subject)
        if outside and not only_strays(clear[0], outside_parts):
            whose = "its" if where[0] == chr(34) else "these"
            return result("ask", subjects=list(dict.fromkeys([*clear, *outside])),
                          why=f"{where} says {spoken(clear)}, but {whose} files say {spoken(outside)}.")
        return result("mixed", subjects=list(dict.fromkeys([*clear, *(answer.get("subjects") or [])])),
                      why=f"{where} says {spoken(clear)}.")
    if answer["status"] == "nothing" and len(clues) == 1:
        (subject, (_sure, word)), = clues.items()
        return result("weak", subject, subjects=[subject], why=f'The folder\'s own name says "{word}".')
    return answer


def camera_in(name: str) -> str:
    """'A' or '2' for a name that says A cam or Cam 2, else nothing."""
    match = CAMERA.search(split_joined(without_accents(name)))
    return (match.group(1) or match.group(2)).upper() if match else ""


def weakest(*statuses: str) -> str:
    return "weak" if "weak" in statuses else "strong"


def placed(names: list, known: dict, folder: Path, words: Words, split: bool) -> tuple:
    """(what the file names add to what is already written, "strong" or "weak", a question if they disagree, odd files).

    `known` is what the folder and those above it say. `split` is True when the files are in several subfolders.
    A year counts only beside an event's or a city's name: on its own it is as likely to be a camera's number.
    """
    names = counted(names)
    read = list(map(words.listed_in, names))
    adds, status, odd, known = {}, "strong", [], dict(known)
    where = f'"{folder.name}"'
    for key, what in (("event", "event"), ("year", "year"), ("location", "city")):
        event = known.get("event") or adds.get("event")
        if key == "location" and event and not known.get(key):
            confirmed = organize.confirmed_city(event, known.get("year") or adds.get("year"), words.rules)
            if confirmed:
                known[key] = confirmed
        said = {at: facts[key] for at, facts in enumerate(read) if facts[key] and (key == "event" or (
            set(facts["event"]) <= {event} and (key == "location" or facts["event"] or facts["location"])))}
        if not said:
            continue
        tally = Counter(value for values in said.values() for value in values)
        value = known.get(key) or tally.most_common(1)[0][0]
        others = [at for at, values in said.items() if values != [value]]
        if known.get(key):
            if len(others) > MIXED_ODD * len(said):
                other = next(each for each, _count in tally.most_common() if each != value)
                return {}, "", f"The {what} above or on {where} is {value}, but {tally[other]} of its files say {other}.", \
                    [names[at] for at in others]
        elif split and others:
            if key == "location":
                continue
            return {}, "", "", []  # it holds more than one, so it is named for neither
        elif len(others) > MIXED_ODD * len(said):
            return {}, "", f"The files name more than one {what}: {spoken(sorted(tally))}.", [names[at] for at in others]
        else:
            adds[key] = value
            if tally[value] < STRONG_FILES or tally[value] < STRONG_SHARE * len(names) \
                    or len(others) >= STRONG_ODD * len(said):
                status = "weak"
        odd += [names[at] for at in others]
    if "event" in adds and not {"year", "location"} & {*adds, *known}:
        status = "weak"  # one word, such as "harbor", may only be a word
    here, there = known.get("camera", ""), Counter(filter(None, map(camera_in, names)))
    others = Counter({camera: count for camera, count in there.items()
                      if camera != here and camera.isdigit() == here.isdigit()})  # A and 1 may be one camera
    other, count = next(iter(others.most_common(1)), ("", 0))
    wrong = sum(others.values())
    named = spoken(sorted(others)) if len(others) > 1 else other
    # One file that is the whole folder still counts. Two files count when none support this camera.
    if here and wrong > MIXED_ODD * sum(there.values()) and (
            wrong >= STRONG_FILES or wrong >= STRONG_SHARE * len(names) or (wrong >= 2 and there.get(here, 0) == 0)):
        whose = where if camera_in(folder.name) else "The folder above"
        return {}, "", f"{whose} says camera {here}, but {wrong} of its files say camera {named}.", []
    for key in ("components", "contractors"):
        tally = Counter(value for facts in read for value in facts[key])
        for alike, what in ((organize.is_day, "day"), (organize.is_place, "stage")) if key == "components" else (
                (bool, "camera team"),):
            written = list(filter(alike, known.get(key, [])))
            said = Counter({value: count for value, count in tally.items() if alike(value)})
            others = Counter({value: count for value, count in said.items() if value not in written})
            other, count = next(iter(others.most_common(1)), ("", 0))
            wrong = sum(others.values())
            named = spoken(sorted(others)) if len(others) > 1 else other
            supported = any(said.get(word, 0) for word in written)
            if written and wrong > MIXED_ODD * sum(said.values()) and (
                    wrong >= STRONG_FILES or wrong >= STRONG_SHARE * len(names) or (wrong >= 2 and not supported)):
                return {}, "", f"The {what} above or on {where} is {written[0]}, but {wrong} of its files say {named}.", []
            if not written and not split and len(said) > 1:
                top, most = said.most_common(1)[0]
                elsewhere = sum(1 for facts in read if any(map(alike, facts[key])) and top not in facts[key])
                named = most + elsewhere
                if elsewhere > MIXED_ODD * named and most >= STRONG_FILES:
                    return {}, "", f"The files name more than one {what}: {spoken(sorted(said))}.", []
                if elsewhere >= STRONG_ODD * named:
                    status = "weak"
        for value, count in tally.items():
            if count < STRONG_SHARE * len(names) or value in known.get(key, []):
                continue
            adds.setdefault(key, []).append(value)
            if count < STRONG_FILES:
                status = "weak"
    return adds, status, "", odd


def handed(folder: Path, above: dict, words: Words) -> dict:
    """What is known in this folder: what it says itself, then what the folders above say."""
    name = organize.spelled(folder.name, words.rules)[0]
    facts = organize.own_facts(name, words.rules)
    known = organize.handed_down(name, facts, above, words.rules)
    known["components"] = list(dict.fromkeys(known["places"] + facts["components"]))
    known["contractors"] = known.get("teams", [])
    known["camera"] = camera_in(folder.name) or ("" if organize.other_event(facts, above) else above.get("camera", ""))
    known["subject above"] = [] if organize.own_subject(facts) else known.get("subjects", [])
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
        # Pieces stay separate through folders that do not name a subject, such as Day 1 or a camera card.
        # A folder that names a subject reports one answer, so it is not said back to itself.
        parts = [decide(names, words, over)] if counted(names) else []
        own = parts[0] if parts else None
        every = list(names)
        for child in inside:
            _child, held, below, child_parts = visit(child, context, known)
            formats.update(held)
            every += below
            if held or any(part.get("subject") or part["status"] == "ask" for part in child_parts):
                parts += child_parts  # a folder of notes has no say in what was filmed
        # One written subject reports one answer. Two, or none, pass the file readings through.
        sure_count = sum(sure for sure, _word in words.clues(organize.spelled(folder.name, words.rules)[0])[0].values())
        stated = sure_count == 1
        if not parts:
            return None, formats, every, []
        joined, disputed = together(parts), False
        if joined["status"] == "ask" and joined is not own:
            # The folder inside asks it. Only a folder that names a subject has to ask it too (see own_name).
            disputed = "word" not in joined  # the files in there may be in the wrong place, so nothing is taken from them
            joined = result("nothing", why="A folder inside has a question of its own.")
        answer = own_name(folder, joined, formats, words, known["subject above"], parts)
        if len(parts) > 1 and answer["status"] != "ask" and organize.own_facts(folder.name, words.rules)["event"] \
                and not any(sure for sure, _word in words.clues(folder.name)[0].values()):
            # An event folder is not named for one subject because that is all it holds today.
            answer = result("nothing", why="The folders inside are named one by one.")
        # The folder above hears what is really in here, not its own subject said back to it.
        upward = own_name(folder, joined, formats, words, [], parts) if known["subject above"] else answer
        reported = [upward] if stated or upward["status"] == "ask" else ([*parts, upward] if sure_count > 1 else parts)
        adds, status, question, odd = placed(every, known, folder, words, len(parts) > 1)
        if disputed:
            adds, question = {}, ""
        if question:
            asked = result("ask", why=question, odd=odd)
            asked["adds"] = {}
            answers[folder] = asked
            return asked, formats, every, [asked]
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
        if answer["status"] == "ask" and "word" not in answer:  # the folder and its files disagree: answer that first
            shown["adds"] = {}
        answers[folder] = shown
        return upward, formats, every, reported

    visit(top, "", above or {})
    return answers


def suggestions(root: Path, rules: dict, only: str = "") -> list:
    """Every folder the organizer may rename, with today's name from the rules and the one its contents suggest.

    Nothing is renamed. `today` and `suggested` are empty when there is no name.
    """
    words = Words(rules)
    above = organize.event_above(root, rules)
    answers = {}
    for top in direct_files(root)[1]:  # leaves out templates and the like, chosen or not
        if only and top.name != only:
            continue
        answers.update(look_inside(top, words, above))
    found = {path: answer["adds"] for path, answer in answers.items() if answer["adds"]}
    today = organize.build_plan(root, rules, only)["changes"]
    better = {row["path"]: row for row in organize.build_plan(root, rules, only, found)["changes"]}
    rows = []
    for before in today:
        after = better.get(before["path"])
        if after is None:  # it went while the disk was being read
            continue
        answer = dict(answers.get(root / before["path"]) or result("nothing", why="There are no files to go by."))
        if answer["status"] in ("strong", "weak") and not after["new_name"]:
            question = "No event name on this folder" in after["note"]  # the subject alone is not a name
            answer.update(status="ask" if question else "nothing",
                          why=f"Which event is this? {answer['why']}" if question else after["note"])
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
        name = "" if row["status"] == "ask" else f"  ->  {row['suggested'] or '(no name yet)'}"
        print(organize.shown(f"{row['status']:7} {row['path']}{name}"))
        print(organize.shown(f"        {row['why']}"))
    print("Nothing was renamed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
