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
from pathlib import Path

MEDIA = {".mov", ".mxf", ".mp4"}
SKIP_FILES = {".ds_store", ".drive-tunnel-organize-plan.json", ".drive-tunnel-organize-undo.json"}
CARD_ROOTS = {"DCIM", "PRIVATE", "XDROOT", "SONY"}
ADOBE_PREFIXES = ("Adobe Premiere Pro", "Adobe After Effects", "Premiere Composer Files")
# Three digits, then a letter or underscore. A year such as 2024 must not match.
CARD_NAME = re.compile(r"^\d{3}[_A-Z][_A-Z0-9]*$")
KIND_LABELS = {"RawFootage", "Edited"}
RAW_WORDS = ("rawfootage", "rushes", "footage", "original", "raw")
EDITED_WORDS = ("exported", "edited", "recap", "outro", "sizzle", "edit")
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
    types = {word.casefold() for word in rules["content_types"]}
    rules["components"] += [
        word for word in search if label(word).casefold() not in types and word not in rules["components"]]
    return rules


def comma_words(blob: str) -> list:
    """The comma-separated words before the first full stop. A search term may be two or three words."""
    words = []
    for part in blob.split(".")[0].split(","):
        word = part.strip()
        if word and len(word.split()) <= 3:
            words.append(word)
    return words


def count_media(root: Path) -> dict:
    counts = {"mov": 0, "mxf": 0, "mp4": 0, "files": 0}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in {".Trashes", ".Spotlight-V100", ".fseventsd"}]
        for name in filenames:
            if name.lower() in SKIP_FILES or name.startswith("._") or name.endswith("_README.txt"):
                continue
            ext = Path(name).suffix.lower()
            if ext in MEDIA:
                counts[ext[1:]] += 1
            else:
                counts["files"] += 1
    return counts


def protected(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    if any(part in CARD_ROOTS or part.startswith(ADOBE_PREFIXES) for part in relative.parts):
        return True
    return bool(CARD_NAME.match(path.name)) or any(RECORDS.search(part) for part in relative.parts)


def word_pattern(word: str) -> str:
    """'Panel Discussions' also matches Panel_Discussions and PanelDiscussions."""
    pieces = [re.escape(piece) for piece in re.split(r"[\s_-]+", word.strip()) if piece]
    joined = r"[\s_-]*".join(pieces)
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


def kind_of(filename: str) -> str | None:
    ext = Path(filename).suffix.lower()
    if ext in MEDIA:
        return "Video"
    if ext in {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff"}:
        return "Photos"
    if ext in {".wav", ".aif", ".aiff", ".mp3", ".aac"}:
        return "Audio"
    return None


def file_kinds(directory: Path) -> set:
    """Media kinds of files in this folder. Symlinks are not opened."""
    kinds = set()
    if directory.is_symlink() or not directory.is_dir():
        return kinds
    try:
        names = os.listdir(directory)
    except OSError:
        return kinds
    for name in names:
        path = directory / name
        if path.is_symlink() or not path.is_file():
            continue
        kind = kind_of(name)
        if kind:
            kinds.add(kind)
    return kinds


def own_facts(name: str, rules: dict) -> dict:
    """What this folder's own name says."""
    events = boundary_matches(name, rules["events"])
    years = sorted(set(re.findall(r"(?<!\d)(20\d{2})(?!\d)", name)))
    locations = boundary_matches(name, rules["locations"])
    return {
        "events": events,
        "years": years,
        "locations": locations,
        "event": events[0] if len(events) == 1 else None,
        "year": years[0] if len(years) == 1 else None,
        "location": locations[0] if len(locations) == 1 else None,
        "contents": boundary_matches(name, rules["content_types"]),
        "components": boundary_matches(name, [word for word in rules["components"] if word not in KIND_LABELS]),
        "contractors": boundary_matches(name, rules["contractors"]),
        "kind": kind_word(name),
        "shared": bool(boundary_matches(name, rules.get("shared_words", []))),
    }


def other_words(name: str, rules: dict) -> list:
    """The words the lists do not cover. They stay in the name, so nothing about a folder is lost."""
    patterns = [word_pattern(word) for key in ("events", "locations", "content_types", "components", "contractors")
                for word in rules[key]]
    patterns += [rf"(?<![A-Za-z0-9]){word}(?![A-Za-z0-9])" for word in (*RAW_WORDS, *EDITED_WORDS)]
    patterns += [r"(?<!\d)20\d{2}(?!\d)", "YearUnconfirmed", "LocationUnconfirmed"]
    for pattern in patterns:
        name = re.sub(pattern, " ", name, flags=re.IGNORECASE)
    words = [word.strip("-.") for word in re.split(r"[\s_,()\[\]]+", name)]
    words = [word for word in words if word]
    while words and words[0].isdigit():  # "00_" and "01 " only put folders in order
        words.pop(0)
    return words


def written_place(name: str, facts: dict, rules: dict) -> str | None:
    """A city that is not in the list, when the name already has it in the city's place.

    Only in a name already built as Event_Year_City or Event_Year_City_Content.
    """
    pieces = name.split("_")
    if len(pieces) < 3 or not facts["event"] or pieces[0].casefold() != label(facts["event"]).casefold():
        return None
    if pieces[1] != (facts["year"] or "YearUnconfirmed") or pieces[2] == "LocationUnconfirmed":
        return None

    def known(word: str) -> bool:
        found = own_facts(word, rules)
        return bool(found["contents"] or found["kind"])

    place = pieces[2]
    if not place.isalpha() or other_words(place, rules) != [place]:
        return None
    return place if len(pieces) == 3 or known(pieces[3]) else None


def is_event_folder(name: str, rules: dict) -> bool:
    """A folder that gets its own zip: it names an event and a year, or is the shared one."""
    facts = own_facts(name, rules)
    return name.startswith("Shared_") or bool(facts["event"] and (facts["years"] or "YearUnconfirmed" in name))


def handed_down(facts: dict, inherited: dict) -> dict:
    """What a folder's subfolders take from it, whether or not the folder itself can be renamed.

    Its own clear event and year replace the ones from above. If it names two, neither is passed on.
    """
    context = dict(inherited)
    for key, found in (("event", facts["events"]), ("year", facts["years"])):
        if len(found) == 1:
            context[key] = found[0]
        elif found:
            context.pop(key, None)
    if len(facts["events"]) > 1:
        context.pop("year", None)
    return context


def walk_dirs(root: Path) -> list:
    found = []
    for dirpath, dirnames, _filenames in os.walk(root):
        current = Path(dirpath)
        kept = []
        for name in sorted(dirnames):
            path = current / name
            if name.startswith(".") or name.lower() in SYSTEM_DIRS or path.is_symlink() or protected(path, root):
                continue
            kept.append(name)
            found.append(path)
        dirnames[:] = kept
    return found


def contents_of(path: Path, rules: dict) -> tuple:
    """(kinds of media files, content words on subfolders) anywhere under this folder.

    Files inside camera card folders count. The names of those folders are not read.
    """
    kinds, words = set(file_kinds(path)), set()
    if path.is_symlink() or not path.is_dir():
        return kinds, words
    for dirpath, dirnames, _filenames in os.walk(path, followlinks=False):
        current = Path(dirpath)
        dirnames[:] = [
            name for name in dirnames
            if not name.startswith((".", *ADOBE_PREFIXES)) and not (current / name).is_symlink()
        ]
        if current == path:
            continue
        kinds.update(file_kinds(current))
        if not protected(current, path):
            words.update(own_facts(current.name, rules)["contents"])
    return kinds, words


def propose(path: Path, root: Path, rules: dict, inherited: dict) -> dict:
    relative = path.relative_to(root)
    facts = own_facts(path.name, rules)
    for key, what in (("events", "event"), ("locations", "city"), ("years", "year")):
        if len(facts[key]) > 1:
            return row(relative, "needs-decision", "", f"The name has more than one {what}. Nothing was guessed.")
    event = facts["event"] or inherited.get("event")
    year = facts["year"] or inherited.get("year") or "YearUnconfirmed"
    top = len(relative.parts) == 1 and not inherited.get("inside")
    if not event and facts["shared"]:
        if re.search(r"music|sound effect", path.name, re.IGNORECASE):
            new_name = "Shared_Audio_Music"
        elif re.search(r"logo", path.name, re.IGNORECASE):
            new_name = "Shared_PromotionalAssets_Logos"
        else:
            new_name = "Shared_MultiEvent_PromotionalAssets"
        return ready_or_same(relative, new_name, "No event name on the folder. Treated as shared material.")
    if not event:
        return row(relative, "needs-decision", "", "No event name on this folder or its parent. Nothing was guessed.")
    kinds, words = contents_of(path, rules)
    words.update(facts["contents"])
    mixed = len(kinds) > 1 or len(words) > 1
    content = facts["contents"]  # every one the folder itself states
    if not content and not mixed:
        content = sorted(words or kinds)
    parts = [label(event), year]
    if top and not facts["location"]:
        facts["location"] = written_place(path.name, facts, rules)
    if top:
        parts.append(label(facts["location"]) if facts["location"] else "LocationUnconfirmed")
    elif facts["location"]:
        parts.append(label(facts["location"]))
    if not (top and mixed):  # a top folder holding several kinds stops at the place
        rest = [*content, facts["kind"], *facts["components"], *facts["contractors"]]
        rest += other_words(path.name, rules)
        for word in rest:
            if word and label(word).casefold() not in [part.casefold() for part in parts]:
                parts.append(label(word))
    new_name = "_".join(parts)
    note = "Event and year come from the parent." if not facts["event"] or not facts["year"] else "Built only from words already on the folder."
    if top and "LocationUnconfirmed" in parts:
        note = "No city was written on the folder, so the name says LocationUnconfirmed."
    return ready_or_same(relative, new_name, note)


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


def settle_targets(changes: list) -> None:
    """Ask instead of renaming when two folders would land on one name, or only the case would change."""
    groups = {}
    for item in changes:
        if item["action"] != "rename":
            continue
        parent = Path(item["path"]).parent.as_posix()
        groups.setdefault((parent, item["new_name"].casefold()), []).append(item)
    for group in groups.values():
        if len(group) < 2:
            continue
        for item in group:
            item["action"] = "needs-decision"
            item["new_name"] = ""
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
        facts = own_facts(folder.name, rules)
        if context or (facts["event"] and facts["year"]):
            context = handed_down(facts, {**context, "inside": True})
    return context


def build_plan(root: Path, rules: dict) -> dict:
    if any(part in CARD_ROOTS or part.startswith(ADOBE_PREFIXES) or RECORDS.search(part) or CARD_NAME.match(part)
           for part in root.parts):
        raise SystemExit("This is a camera card, editing or copy-log folder. Choose the event folder above it.")
    counts = count_media(root)
    changes = []
    inherited_by = {Path("."): event_above(root, rules)}
    for path in walk_dirs(root):  # parents come before their subfolders
        inherited = inherited_by.get(path.parent.relative_to(root), {})
        changes.append(propose(path, root, rules, inherited))
        inherited_by[path.relative_to(root)] = handed_down(own_facts(path.name, rules), inherited)
    settle_targets(changes)
    for item in changes:
        if item["action"] != "rename":
            continue
        source = root / item["path"]
        target = source.parent / item["new_name"]
        if (target.exists() or target.is_symlink()) and not (target.exists() and target.samefile(source)):
            item["action"], item["new_name"] = "needs-decision", ""
            item["note"] = "Something here already has the new name. Nothing was guessed."
    for item in changes:
        if item["action"] == "rename":
            item["identity"] = identity(root / item["path"])
    return {"root": str(root.resolve()), "identity": identity(root), "counts": counts, "changes": changes,
            "inside_event": bool(inherited_by[Path(".")])}


def shown(text: str) -> str:
    """One row on screen, whatever is in a folder name."""
    return "".join(char if char.isprintable() else "?" for char in text)


def render(plan: dict) -> str:
    lines = [
        f"Media before: {plan['counts']['mov']} MOV, {plan['counts']['mxf']} MXF, "
        f"{plan['counts']['mp4']} MP4, {plan['counts']['files']} other files.",
        "No folder will be deleted. Camera files stay under their current names.",
        "",
    ]
    for item in plan["changes"]:
        if item["action"] == "rename":
            lines.append(shown(f"rename  {item['path']}  ->  {item['new_name']}"))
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
        return not path.is_symlink() and path.is_dir() and identity(path) == known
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


def find_undo(root: Path) -> tuple:
    """(file, record) for the renames made on this disk, or (None, None).

    A record belongs here if a folder it renamed is here, whatever the disk is called today.
    """
    if not UNDO_DIR.is_dir():
        return None, None
    for path in sorted(UNDO_DIR.glob("*.json"), key=lambda each: each.stat().st_mtime, reverse=True):
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            for action in record["actions"]:
                parent = settled(root, action["parent"])
                if parent and any(is_folder(parent / action[key], action["identity"]) for key in ("new", "old")):
                    return path, record
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return None, None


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
        if source.is_symlink() or not source.is_dir():
            raise SystemExit(f"Missing folder, nothing was changed: {item['path']}")
        if not new_name or new_name in {".", ".."} or "/" in new_name or "\\" in new_name:
            raise SystemExit(f"Refusing the new name for {item['path']}. Nothing was changed.")
        parent = Path(item["path"]).parent.as_posix()
        key = (parent, new_name.casefold())
        if key in seen:
            raise SystemExit(f"{new_name} would be used twice. Nothing was changed.")
        seen[key] = item["path"]
        if source.name != new_name and source.name.casefold() == new_name.casefold():
            raise SystemExit(f"{item['path']} differs only by case from {new_name}. Nothing was changed.")
        target = source.parent / new_name
        if target.exists() and not target.samefile(source):
            raise SystemExit(f"{new_name} already exists. Nothing was changed.")


def rollback(root: Path, record: Path, done: list, root_readme: str) -> list:
    note = root / root_readme if root_readme else None
    sha = digest(note.read_text(encoding="utf-8")) if note and note.is_file() else ""
    return finish_undo(root, record, list(reversed(done)), root_readme, sha)


def apply_plan(root: Path, plan: dict) -> list:
    if Path(plan["root"]).resolve() != root.resolve():
        raise SystemExit("This plan was written for a different disk. Run plan again.")
    if find_undo(root)[1]:
        raise SystemExit("This disk already has an organizer undo record. Run undo before applying again.")
    before = count_media(root)
    if (before["mov"], before["mxf"], before["mp4"]) != (
        plan["counts"]["mov"],
        plan["counts"]["mxf"],
        plan["counts"]["mp4"],
    ):
        raise SystemExit("The MOV, MXF, or MP4 count changed after the plan was written. Run plan again.")
    renames = [item for item in plan["changes"] if item["action"] == "rename"]
    renames.sort(key=lambda item: item["path"].count("/"), reverse=True)
    if not renames:
        raise SystemExit("No renames are ready. Nothing was changed.")
    preflight(root, renames)
    if plan.get("identity") != identity(root) or any(
        item.get("identity") != identity(root / item["path"]) for item in renames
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
            target = source.parent / item["new_name"]
            # Looked at again now: earlier renames take time, and only the previewed folder may move.
            parent = settled(root, Path(item["path"]).parent.as_posix())
            if not parent or not is_folder(parent / old_name, item["identity"]):
                raise SystemExit(f"{item['path']} changed since the preview.")
            entry = {
                "parent": target.parent.relative_to(root).as_posix(),
                "old": old_name,
                "new": item["new_name"],
                "identity": item["identity"],
                "readme": "",
            }
            done.append(entry)
            save_undo(root, record, done, "")  # written down before anything moves
            if os.path.lexists(target) and not target.samefile(source):  # made since the check
                raise SystemExit(f"{item['new_name']} already exists.")
            source.rename(target)
            os.symlink(item["new_name"], target.parent / old_name)
            hide(target.parent / old_name)
            note_name = folder_note_name(item["new_name"])
            readme = target / note_name
            if not readme.exists() and not readme.is_symlink():
                text = readme_text(item["new_name"], old_name, item["note"])
                write_text_safely(readme, text)
                entry["readme"], entry["sha"] = note_name, digest(text)
                save_undo(root, record, done, "")
        root_readme = write_root_readme(root, plan)
        after = count_media(root)
        if (before["mov"], before["mxf"], before["mp4"]) != (after["mov"], after["mxf"], after["mp4"]):
            raise SystemExit("Media counts changed.")
        save_undo(root, record, done, root_readme)
    except BaseException as exc:  # Ctrl-C too
        blocked = rollback(root, record, done, root_readme)
        if blocked:
            raise SystemExit(f"Renaming stopped part way. {blocked_message(blocked)}") from exc
        if isinstance(exc, SystemExit):
            raise SystemExit(f"{exc} The renames were undone.") from None
        raise
    return done


def write_root_readme(root: Path, plan: dict) -> str:
    if plan.get("inside_event"):  # the list of events belongs at the top of the drive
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


def save_undo(root: Path, record: Path, done: list, root_readme: str) -> None:
    payload = {"actions": list(reversed(done)), "root_readme": root_readme}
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
    stuck: list = []  # original paths of folders that are not back under their old names
    for action in actions:
        here = Path(action["parent"]) / action["old"]
        # Looked at again for every entry: putting a parent back changes where a path leads.
        parent = None if any(folder in here.parents for folder in stuck) else settled(root, action["parent"])
        if not parent:
            blocked.append(action)
            stuck.append(here)
            continue
        new_path = parent / action["new"]
        old_path = parent / action["old"]
        if is_folder(old_path, action["identity"]):
            continue  # never moved, or already back
        if not is_folder(new_path, action["identity"]):  # gone, or another folder took its name
            blocked.append(action)
            stuck.append(here)
            continue
        shortcut = old_path.is_symlink() and os.readlink(old_path) == action["new"]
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
                os.symlink(action["new"], old_path)
                hide(old_path)
            blocked.append(action)
            stuck.append(here)
            continue
        note_name = action.get("readme") or ""
        if note_name == folder_note_name(action["new"]) and unchanged(old_path / note_name, action.get("sha")):
            (old_path / note_name).unlink()
    return blocked


def finish_undo(root: Path, record: Path, actions: list, root_readme: str, root_sha: str = "") -> list:
    """Undo these entries. The record is removed only once every one of them is back."""
    blocked = undo_actions(root, actions)
    if blocked:
        left = {"actions": blocked, "root_readme": root_readme, "root_sha": root_sha}
        write_text_safely(record, json.dumps(left, indent=2) + "\n")
        return blocked
    if root_readme == drive_note_name(root) and unchanged(root / root_readme, root_sha):
        (root / root_readme).unlink()
    record.unlink(missing_ok=True)
    return []


def undo(root: Path) -> list:
    path, record = read_undo(root)
    return finish_undo(
        root, path, record["actions"], record.get("root_readme") or "", record.get("root_sha") or "")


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
    confirm(f"Rename {len(ready)} folders? [y/N] ", args.yes)
    done = apply_plan(root, plan)
    print(f"Renamed {sum(1 for item in done if 'new' in item)} folders. Old names remain as hidden shortcuts. undo puts them back.")


def command_undo(args) -> None:
    root = Path(args.path).expanduser().resolve()
    read_undo(root)  # refuse a bad record before asking
    confirm("Put the renamed folders back? [y/N] ", args.yes)
    blocked = undo(root)
    if blocked:
        raise SystemExit(blocked_message(blocked))
    print("Folders restored. Shortcuts created by the organizer were removed.")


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
