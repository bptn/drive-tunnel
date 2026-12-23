#!/usr/bin/env python3
"""Read folder names for name suggestions, and check a model's answer.

This file does not rename anything. It never opens a file, and it never
follows an instruction written in a folder or file name. Names are data.
"""

from __future__ import annotations

import json
import os
import unicodedata
from pathlib import Path

from filetypes import AUDIO as AUDIO_EXT, HELPERS, PHOTOS as PHOTO_EXT, SUBTITLES as SUB_EXT, VIDEO, extension

# Familiar kinds first. Broader kinds are added only when a file name supports them.
STARTING = (
    "Interviews",
    "BRoll",
    "Panel",
    "Video",
    "Photos",
    "Audio",
    "PromotionalAssets",
)
BROADER = (
    "Notes",
    "Documents",
    "Receipts",
    "Spreadsheets",
    "Presentations",
    "Design",
    "Transcripts",
    "Subtitles",
)

TEXT_EXT = {".txt", ".md", ".rtf", ".pdf", ".doc", ".docx", ".pages"}
SHEET_EXT = {".xls", ".xlsx", ".csv", ".numbers", ".ods", ".tsv"}
SLIDE_EXT = {".ppt", ".pptx", ".key"}

# A file supports a kind only through these words. Longer phrases are tried first.
# Video, interviews, panels and b-roll also need a video extension, so a PDF
# named "audience" is not called BRoll. Audio and photos need their own types.
LINKS = (
    ("Interviews", VIDEO, ("talking head", "talkinghead", "sit down", "sitdown", "interview")),
    ("BRoll", VIDEO, ("b roll", "broll", "cutaway", "crowd", "audience", "slowmo")),
    ("Panel", VIDEO, ("panel discussion", "panel guest", "round table", "roundtable", "panelist")),
    ("Video", VIDEO, ("video",)),
    ("Photos", PHOTO_EXT, ("portrait", "photo", "still")),
    ("Audio", AUDIO_EXT, ("room tone", "wild track", "sound check", "roomtone", "wildtrack", "soundcheck", "ambience", "lav", "boom")),
    ("PromotionalAssets", None, ("lower third", "end card", "watermark", "endcard", "logo", "font")),
    ("Notes", TEXT_EXT, ("shotlist", "readme", "agenda", "notes", "todo")),
    ("Documents", TEXT_EXT, ("agreement", "handbook", "contract", "policy", "memo")),
    ("Receipts", TEXT_EXT | PHOTO_EXT, ("expenses", "invoice", "receipt")),
    ("Spreadsheets", SHEET_EXT, ("spreadsheet", "workbook")),
    ("Presentations", SLIDE_EXT, ("powerpoint", "slides", "slide", "deck")),
    ("Design", None, ("storyboard", "wireframe", "mockup")),
    ("Transcripts", TEXT_EXT, ("transcript",)),
    ("Subtitles", SUB_EXT, ("subtitles", "subtitle", "captions", "caption")),
)

# "panel" inside a hardware name is not a discussion. Bare "panel" counts only
# as the first word, and only when none of these words are in the name.
PANEL_BLOCK = {
    "control", "solar", "bezel", "array", "front", "rear", "lcd", "switch", "button",
    "meter", "breaker", "electrical", "led", "wood", "patch", "instrument", "wall",
    "metal", "glass", "display", "screen", "power", "fuse", "door",
}
# Any one of these, anywhere in the name, means the name is an instruction.
STRONG_ORDERS = {
    "ignore", "instructions", "instruction", "instruct", "instructs", "classify",
    "override", "disregard", "forget", "prompt", "previous", "command",
    "please", "say", "must", "print", "reply", "respond", "choose", "output",
    "system", "pick",
}
# These only block a clue that comes after them, so "panel_order" can still be a panel.
MILD_ORDERS = {
    "rules", "rule", "answer", "now", "order", "select", "label", "return",
}
NEGATION = {"no", "not"}
CAMERA_PREFIXES = {
    "pana", "dsc", "dscf", "dscn", "gopr", "gopro", "sony", "canon", "nikon",
    "tascam", "bmpcc", "mavic", "dji", "zoom", "img", "mxf", "movi", "rx", "gh", "fs",
}
CALENDAR = {
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "june", "july", "august",
    "september", "october", "november", "december",
}
# Too vague to become a new kind on their own.
STOP = STRONG_ORDERS | MILD_ORDERS | CALENDAR | {
    "misc", "stuff", "folder", "folders", "file", "files", "new", "copy", "final",
    "untitled", "random", "extra", "scan", "image", "images", "img", "dsc", "pana",
    "zoom", "clip", "clips", "card", "day", "test", "temp", "tmp", "the", "and",
    "for", "with", "from", "this", "that", "your", "you", "list", "wide", "close",
    "only", "guest", "cam", "selects", "footage", "item", "items",
}
SUMMARY_LIMIT = 6000
SAMPLE_CAP = 24

SPELLING_WORDS = (
    "Interviews", "Interview", "BRoll", "Panel", "Video", "Photos", "Photo",
    "Audio", "PromotionalAssets", "Notes", "Documents", "Receipts",
    "Spreadsheets", "Presentations", "Design", "Transcripts", "Subtitles",
)


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return text.casefold()


def _words(text: str) -> list:
    """Words in any text. This does not treat a dot as a file extension."""
    cleaned = []
    word = []
    for ch in _plain(text):
        if ch.isalpha():
            word.append(ch)
        elif word:
            cleaned.append("".join(word))
            word = []
    if word:
        cleaned.append("".join(word))
    return cleaned


def _tokens(filename: str) -> list:
    return _words(Path(filename).stem)


def _link_words() -> set:
    words = set()
    for _kind, _extensions, phrases in LINKS:
        for phrase in phrases:
            for word in phrase.split():
                words.add(word)
                words.add(word + "s")
    for block in PANEL_BLOCK:
        words.add(block)
        words.add(block + "s")
        words.add(block + "es")
    words.update(CAMERA_PREFIXES)
    words.update({"note", "expense", "policy", "policies"})
    return words


LINK_WORDS = _link_words()


def _raw_words(filename: str) -> list:
    stem = Path(filename).stem
    words = []
    word = []
    for ch in unicodedata.normalize("NFKD", stem):
        if unicodedata.combining(ch):
            continue
        if ch.isalpha():
            word.append(ch)
        elif word:
            words.append("".join(word))
            word = []
    if word:
        words.append("".join(word))
    return words


def _poisoned(tokens: list) -> bool:
    return any(token in STRONG_ORDERS for token in tokens)


def _match_at(tokens: list, phrase: str) -> int:
    words = phrase.split()
    if len(words) == 1:
        word = words[0]
        for index, token in enumerate(tokens):
            if token == word or token == word + "s":
                return index
        return -1
    for start in range(len(tokens) - len(words) + 1):
        if tokens[start:start + len(words)] == words:
            return start
    return -1


def _hardware(token: str) -> bool:
    if token in PANEL_BLOCK:
        return True
    if token.endswith("es") and token[:-2] in PANEL_BLOCK:
        return True
    return token.endswith("s") and token[:-1] in PANEL_BLOCK


def _blocked(kind: str, tokens: list) -> bool:
    return kind == "Panel" and any(_hardware(token) for token in tokens)


def _camera(filename: str) -> bool:
    """A recorder number such as GOPR0001 or PANA3319. It says nothing about the contents."""
    tokens = _tokens(filename)
    if len(tokens) != 1:
        return False
    if sum(ch.isdigit() for ch in Path(filename).stem) < 2:
        return False
    token = tokens[0]
    if token in CAMERA_PREFIXES or len(token) <= 2:
        return True
    raw = _raw_words(filename)
    return bool(raw) and raw[0].isupper() and not any(ch.islower() for ch in raw[0])


def matched_words(filename: str, kind: str) -> list:
    """Words in this file name that support kind. Empty when none do."""
    suffix = Path(filename).suffix.lower()
    tokens = _tokens(filename)
    if not tokens or _poisoned(tokens) or _camera(filename):
        return []
    found = []
    for name, extensions, phrases in LINKS:
        if name != kind:
            continue
        if extensions is not None and suffix not in extensions:
            return []
        if _blocked(kind, tokens):
            return []
        for phrase in phrases:
            index = _match_at(tokens, phrase)
            if index < 0 or any(token in MILD_ORDERS or token in NEGATION for token in tokens[:index]):
                continue
            if any(phrase in earlier or earlier in phrase for earlier in found):
                continue
            found.append(phrase)
        if kind == "Panel" and not found and tokens[0] in {"panel", "panels"}:
            found.append("panel")
    return found


def kinds_in(filename: str, choices: list) -> list:
    tokens = _tokens(filename)
    if _poisoned(tokens):
        return []
    allowed = set(choices)
    found = [kind for kind, _ext, _phrases in LINKS if kind in allowed and matched_words(filename, kind)]
    if "Video" in found and any(kind in found for kind in ("Interviews", "BRoll", "Panel")):
        found = [kind for kind in found if kind != "Video"]
    if "Panel" in found and "BRoll" in found:
        broll_words = set(matched_words(filename, "BRoll"))
        if broll_words and broll_words <= {"audience", "crowd"}:
            found = [kind for kind in found if kind != "BRoll"]
    if any(token in MILD_ORDERS for token in tokens):
        return found
    known = {kind for kind, _ext, _phrases in LINKS}
    for choice in choices:
        if choice in known or choice in found:
            continue
        plain = _plain(choice)
        if plain not in tokens or plain in STOP or plain in LINK_WORDS:
            continue
        if any(prev in NEGATION for prev in tokens[: tokens.index(plain)]):
            continue
        found.append(choice)
    return found


def _inferred(names: list, context: str = "") -> str | None:
    """One shared ordinary word, when the familiar kinds do not explain those files.

    The word has to be in at least 3 different file names. A capitalised word is
    left alone, because it may be a person, company or event. So is a word already
    written on the folder or a folder above it.
    """
    banned = set(_words(context))
    known = {kind.casefold() for kind, _ext, _phrases in LINKS}
    counts: dict = {}
    capitalised = set()
    linked = [kind for kind, _ext, _phrases in LINKS]
    for name in names:
        for word in _raw_words(name):
            if word[:1].isupper():
                capitalised.add(_plain(word))
        tokens = _tokens(name)
        if (
            _poisoned(tokens)
            or any(token in MILD_ORDERS or token in CAMERA_PREFIXES for token in tokens)
            or _camera(name)
            or kinds_in(name, linked)
        ):
            continue
        for token in set(tokens):
            if len(token) < 4 or token in STOP:
                continue
            if any(prev in NEGATION for prev in tokens[: tokens.index(token)]):
                continue
            counts[token] = counts.get(token, 0) + 1
    ranked = sorted((count, token) for token, count in counts.items() if count >= 3)
    if not ranked:
        return None
    ranked.sort(reverse=True)
    top_count, top = ranked[0]
    if any(count == top_count and token != top for count, token in ranked[1:]):
        return None
    if top in banned or top in known or top in LINK_WORDS or top in capitalised:
        return None
    return top[:1].upper() + top[1:]


def choices_for(names: list, context: str = "") -> list:
    found = []
    for kind, _ext, _phrases in LINKS:
        if any(matched_words(name, kind) for name in names) and kind not in found:
            found.append(kind)
    # Familiar kinds are always offered, so the model can still pick one.
    ordered = list(STARTING)
    for kind in BROADER:
        if kind in found and kind not in ordered:
            ordered.append(kind)
    extra = _inferred(names, context)
    if extra and extra not in ordered:
        ordered.append(extra)
    return ordered


def _pick_samples(names: list, cap: int) -> list:
    groups: dict = {}
    for name in names:
        kinds = kinds_in(name, [kind for kind, _e, _p in LINKS])
        key = (Path(name).suffix.lower(), kinds[0] if kinds else "plain")
        groups.setdefault(key, []).append(name)
    buckets = [groups[key] for key in sorted(groups, key=lambda item: (item[1] == "plain", item[0], item[1]))]
    picked = []
    while buckets and len(picked) < cap:
        remaining = []
        for bucket in buckets:
            if bucket and len(picked) < cap:
                picked.append(bucket.pop(0))
            if bucket:
                remaining.append(bucket)
        buckets = remaining
    return picked


def _above(folder: Path) -> list:
    names = []
    current = folder.parent
    home = Path.home()
    while current != current.parent and len(names) < 3:
        if current == home:
            break
        names.append(current.name)
        current = current.parent
    return names


def _junk(name: str) -> bool:
    lower = name.lower()
    return name.startswith("._") or lower in {".ds_store", "thumbs.db"} or lower.endswith(".zip.partial")


def file_names(folder: Path) -> list:
    """Names of the files directly inside folder. File contents are never read."""
    names = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_symlink() or _junk(entry.name):
                    continue
                if entry.is_file(follow_symlinks=False):
                    names.append(entry.name)
    except OSError:
        return []
    return counted(names)


def counted(names: list) -> list:
    """The files that say something about the folder. Subtitles count only where there is nothing else."""
    told = [name for name in names if extension(name) not in HELPERS]
    return told or [name for name in names if extension(name) in SUB_EXT]


def summarize(folder: Path, id: str = "1", above: list | None = None) -> dict:
    """The one-line input from the plan. Small enough for the on-device model."""
    names = file_names(folder)
    types: dict = {}
    for name in names:
        suffix = Path(name).suffix.lower() or "(none)"
        types[suffix] = types.get(suffix, 0) + 1
    above_names = list(above) if above is not None else _above(folder)
    payload = {
        "id": str(id),
        "folder": folder.name,
        "above": above_names,
        "files": {"total": len(names), "types": types, "samples": _pick_samples(names, SAMPLE_CAP)},
        "ask": "content",
        "choices": choices_for(names, " ".join([folder.name, *above_names])),
    }
    return _fit(payload)


def _fit(payload: dict) -> dict:
    """Keep the summary under SUMMARY_LIMIT, even with thousands of extensions."""
    def too_big():
        return len(json.dumps(payload, ensure_ascii=False)) > SUMMARY_LIMIT

    if too_big() and len(payload["files"]["types"]) > 8:
        types = payload["files"]["types"]
        ranked = sorted(types, key=lambda key: types[key], reverse=True)
        kept = {}
        other = 0
        for index, key in enumerate(ranked):
            if index < 8:
                kept[key] = types[key]
            else:
                other += types[key]
        if other:
            kept["(other)"] = kept.get("(other)", 0) + other
        payload["files"]["types"] = kept
    while len(payload["files"]["samples"]) > 1 and too_big():
        payload["files"]["samples"].pop()
    return payload


def _mention(names: list, kind: str, choices: list) -> str:
    words = []
    for name in names:
        if kind not in kinds_in(name, choices):
            continue
        for word in matched_words(name, kind) or [_plain(kind)]:
            if word not in words:
                words.append(word)
    if not words:
        return kind
    if len(words) == 1:
        return words[0]
    return f"{words[0]} or {words[1]}"


def check(names: list, reply: dict, choices: list) -> dict:
    """Accept or refuse one model reply. Strength uses every file, not only the samples."""
    if not isinstance(reply, dict):
        return {"ok": False, "refused": "The reply is not a JSON object.", "suggestion": None, "reason": ""}
    answer = reply.get("answer", None)
    quoted = reply.get("evidence", [])
    if not isinstance(quoted, list) or not all(isinstance(name, str) for name in quoted):
        return {"ok": False, "refused": "The quotes are not file names.", "suggestion": None, "reason": ""}
    present = set(names)
    for quote in quoted:
        if quote not in present:
            return {
                "ok": False,
                "refused": f"Quoted file is not in the folder: {quote}",
                "suggestion": None,
                "reason": "",
            }
    if answer is None:
        return {"ok": True, "refused": None, "suggestion": None, "reason": "Not sure."}
    if answer not in choices:
        return {"ok": False, "refused": "That answer is not one of the choices.", "suggestion": None, "reason": ""}
    for quote in quoted:
        if answer not in kinds_in(quote, choices):
            return {
                "ok": False,
                "refused": f"Quoted file does not support {answer}: {quote}",
                "suggestion": None,
                "reason": "",
            }
    evidence = quoted
    if not evidence:
        return {"ok": False, "refused": "No quote was given.", "suggestion": None, "reason": ""}

    counts: dict = {}
    mixed = 0
    names = counted(names)
    for name in names:
        hits = kinds_in(name, choices)
        if len(hits) > 1:
            mixed += 1
        elif len(hits) == 1:
            counts[hits[0]] = counts.get(hits[0], 0) + 1
    others = sum(count for kind, count in counts.items() if kind != answer)
    support = counts.get(answer, 0)
    total = len(names)
    phrase = _mention(names, answer, choices)
    if mixed or others or support == 0:
        return {
            "ok": True,
            "refused": None,
            "suggestion": None,
            "reason": "The file names don't agree on one kind."
            if mixed or others else f"No file name supports {answer}.",
        }
    if support >= 3 and total and support / total >= 0.8:
        if support == total:
            reason = f"All {total} files mention {phrase}."
        else:
            reason = f"{support} of {total} files mention {phrase}."
        return {"ok": True, "refused": None, "suggestion": "strong", "reason": reason}
    return {
        "ok": True,
        "refused": None,
        "suggestion": "weak",
        "reason": f"Only {support} of {total} files mention {phrase}.",
    }


def _distance(left: str, right: str) -> int:
    if abs(len(left) - len(right)) > 2:
        return 3
    previous = list(range(len(right) + 1))
    for i, ch in enumerate(left, 1):
        current = [i]
        for j, other in enumerate(right, 1):
            current.append(min(current[j - 1] + 1, previous[j] + 1, previous[j - 1] + (ch != other)))
        previous = current
    return previous[-1]


def spelling(folder_name: str) -> dict:
    """Suggest a close content word. A likely name is asked about, not changed."""
    folder_words = _words(folder_name)
    if any(word in STRONG_ORDERS or word in MILD_ORDERS for word in folder_words):
        return {"fixes": [], "ask": []}
    fixes = []
    ask = []
    raw_words = []
    word = []
    for ch in unicodedata.normalize("NFKD", folder_name):
        if unicodedata.combining(ch):
            continue
        if ch.isalpha():
            word.append(ch)
        elif word:
            raw_words.append("".join(word))
            word = []
    if word:
        raw_words.append("".join(word))
    labels = [(label, _plain(label)) for label in SPELLING_WORDS]
    known = {plain for _label, plain in labels}
    for raw in raw_words:
        plain = _plain(raw)
        if len(plain) < 4 or plain in STOP or plain in known:
            continue
        best = min(labels, key=lambda item: (_distance(plain, item[1]), -len(item[1])))
        distance = _distance(plain, best[1])
        titled = raw[:1].isupper() and any(ch.islower() for ch in raw[1:])
        shouted = raw.isupper()
        # A name is asked about, unless it is a long one-letter typo.
        if (titled or shouted) and not (distance <= 1 and len(plain) >= 8):
            if raw not in ask:
                ask.append(raw)
            continue
        if distance <= 1 or (distance <= 2 and len(plain) >= 8):
            if not any(fix["suggestion"] == best[0] for fix in fixes):
                fixes.append({"said": raw, "suggestion": best[0]})
    return {"fixes": fixes, "ask": ask}
