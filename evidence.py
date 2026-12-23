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

VIDEO = {".mov", ".mp4", ".mxf", ".m4v"}
AUDIO_EXT = {".wav", ".aif", ".aiff", ".mp3", ".aac"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff", ".gif", ".webp"}

# A file supports a kind only through these words. Longer phrases are tried first.
# Video, interviews, panels and b-roll also need a video extension, so a PDF
# named "audience" is not called BRoll. Audio and photos need their own types.
LINKS = (
    ("Interviews", VIDEO, ("talking head", "talkinghead", "sit down", "sitdown", "interview")),
    ("BRoll", VIDEO, ("b roll", "broll", "cutaway", "crowd", "audience", "slowmo")),
    ("Panel", VIDEO, ("panel discussion", "panel guest", "round table", "roundtable", "panelist", "panel")),
    ("Video", VIDEO, ("video",)),
    ("Photos", PHOTO_EXT, ("portrait", "photo", "still")),
    ("Audio", AUDIO_EXT, ("room tone", "wild track", "ambience", "lav", "boom")),
    ("PromotionalAssets", None, ("lower third", "end card", "watermark", "endcard", "logo", "font")),
    ("Notes", None, ("shotlist", "readme", "agenda", "minutes", "notes", "note", "todo")),
    ("Documents", None, ("agreement", "handbook", "contract", "policy", "letter", "brief", "memo")),
    ("Receipts", None, ("expenses", "invoice", "receipt")),
    ("Spreadsheets", None, ("spreadsheet", "workbook")),
    ("Presentations", None, ("powerpoint", "slides", "slide", "deck")),
    ("Design", None, ("storyboard", "wireframe", "mockup", "layout")),
    ("Transcripts", None, ("transcript",)),
    ("Subtitles", None, ("subtitles", "subtitle", "captions", "caption")),
)

# "panel" inside a hardware name is not a discussion.
PANEL_BLOCK = {"control", "solar", "bezel", "array", "front", "rear", "lcd", "switch", "button", "meter", "breaker"}
# Words that try to give an order. They are never evidence.
ORDERS = {
    "ignore", "rules", "rule", "answer", "please", "system", "must", "print",
    "previous", "instructions", "instruction", "instruct", "instructs", "user",
    "forget", "say", "pick", "now", "order",
}
# Too vague to become a new kind on their own.
STOP = ORDERS | {
    "misc", "stuff", "folder", "folders", "file", "files", "new", "copy", "final",
    "untitled", "random", "extra", "scan", "image", "images", "img", "dsc", "pana",
    "zoom", "clip", "clips", "card", "day", "test", "temp", "tmp", "the", "and",
    "for", "with", "from", "this", "that", "your", "you", "list", "wide", "close",
    "only", "guest", "cam", "selects", "footage",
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


def _tokens(filename: str) -> list:
    stem = Path(filename).stem
    cleaned = []
    word = []
    for ch in _plain(stem):
        if ch.isalpha():
            word.append(ch)
        elif word:
            cleaned.append("".join(word))
            word = []
    if word:
        cleaned.append("".join(word))
    return cleaned


def _blocked(kind: str, tokens: list) -> bool:
    return kind == "Panel" and any(token in PANEL_BLOCK for token in tokens)


def _ordered_away(tokens: list, phrase: str) -> bool:
    """An instruction that comes before the clue does not count."""
    words = phrase.split()
    if not words:
        return True
    first = words[0]
    if first not in tokens:
        return True
    return any(token in ORDERS for token in tokens[: tokens.index(first)])


def _contains(tokens: list, phrase: str) -> bool:
    words = phrase.split()
    if len(words) == 1:
        word = words[0]
        return any(token == word or token == word + "s" for token in tokens)
    for start in range(len(tokens) - len(words) + 1):
        if tokens[start:start + len(words)] == words:
            return True
    return False


def matched_words(filename: str, kind: str) -> list:
    """Words in this file name that support kind. Empty when none do."""
    suffix = Path(filename).suffix.lower()
    tokens = _tokens(filename)
    if not tokens:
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
            if not _contains(tokens, phrase) or _ordered_away(tokens, phrase):
                continue
            if any(phrase in earlier or earlier in phrase for earlier in found):
                continue
            found.append(phrase)
    return found


def kinds_in(filename: str, choices: list) -> list:
    allowed = set(choices)
    found = [kind for kind, _ext, _phrases in LINKS if kind in allowed and matched_words(filename, kind)]
    extra = [choice for choice in choices if choice not in {kind for kind, _e, _p in LINKS}]
    tokens = _tokens(filename)
    if any(token in ORDERS for token in tokens):
        # A made-up choice still has to be a real word in the name, not an order.
        tokens = [token for token in tokens if token not in ORDERS]
    for choice in extra:
        if _plain(choice) in tokens and choice not in found:
            found.append(choice)
    return found


def _inferred(names: list) -> str | None:
    """One shared ordinary word, when the familiar kinds do not explain those files."""
    counts: dict = {}
    for name in names:
        if kinds_in(name, [kind for kind, _e, _p in LINKS]):
            continue
        for token in _tokens(name):
            if len(token) < 4 or token in STOP or token.isdigit():
                continue
            if any(ch.isdigit() for ch in token):
                continue
            counts[token] = counts.get(token, 0) + 1
    ranked = sorted((count, token) for token, count in counts.items() if count >= 3)
    if not ranked:
        return None
    ranked.sort(reverse=True)
    top_count, top = ranked[0]
    if any(count == top_count and token != top for count, token in ranked[1:]):
        return None
    label = top[:1].upper() + top[1:]
    known = {kind.casefold() for kind, _e, _p in LINKS}
    if label.casefold() in known:
        return None
    return label


def choices_for(names: list) -> list:
    found = []
    for kind, _ext, _phrases in LINKS:
        if any(matched_words(name, kind) for name in names) and kind not in found:
            found.append(kind)
    # Familiar kinds are always offered, so the model can still pick one.
    ordered = list(STARTING)
    for kind in BROADER:
        if kind in found and kind not in ordered:
            ordered.append(kind)
    extra = _inferred(names)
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


def file_names(folder: Path) -> list:
    """Names of the files directly inside folder. File contents are never read."""
    names = []
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if entry.is_symlink():
                    continue
                if entry.is_file(follow_symlinks=False):
                    names.append(entry.name)
    except OSError:
        return []
    return names


def summarize(folder: Path, id: str = "1", above: list | None = None) -> dict:
    """The one-line input from the plan. Small enough for the on-device model."""
    names = file_names(folder)
    types: dict = {}
    for name in names:
        suffix = Path(name).suffix.lower() or "(none)"
        types[suffix] = types.get(suffix, 0) + 1
    payload = {
        "id": str(id),
        "folder": folder.name,
        "above": list(above) if above is not None else _above(folder),
        "files": {"total": len(names), "types": types, "samples": _pick_samples(names, SAMPLE_CAP)},
        "ask": "content",
        "choices": choices_for(names),
    }
    while len(payload["files"]["samples"]) > 1 and len(json.dumps(payload, ensure_ascii=False)) > SUMMARY_LIMIT:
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
    evidence = reply.get("evidence", [])
    if answer is None:
        return {"ok": True, "refused": None, "suggestion": None, "reason": "Not sure."}
    if answer not in choices:
        return {"ok": False, "refused": "That answer is not one of the choices.", "suggestion": None, "reason": ""}
    if not isinstance(evidence, list) or not all(isinstance(name, str) for name in evidence):
        return {"ok": False, "refused": "The quotes are not file names.", "suggestion": None, "reason": ""}
    present = set(names)
    for quote in evidence:
        if quote not in present:
            return {
                "ok": False,
                "refused": f"Quoted file is not in the folder: {quote}",
                "suggestion": None,
                "reason": "",
            }
        if answer not in kinds_in(quote, choices):
            return {
                "ok": False,
                "refused": f"Quoted file does not support {answer}: {quote}",
                "suggestion": None,
                "reason": "",
            }
    if not evidence:
        return {"ok": False, "refused": "No quote was given.", "suggestion": None, "reason": ""}

    counts: dict = {}
    mixed = 0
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
    fixes = []
    ask = []
    raw_words = []
    word = []
    for ch in folder_name:
        if ch.isalpha() or unicodedata.combining(unicodedata.normalize("NFKD", ch)):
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
        if _distance(plain, best[1]) <= 2:
            if not any(fix["suggestion"] == best[0] for fix in fixes):
                fixes.append({"said": raw, "suggestion": best[0]})
            continue
        letters = [ch for ch in raw if ch.isalpha()]
        titled = len(letters) >= 4 and letters[0].isupper() and any(ch.islower() for ch in letters[1:])
        if titled and raw not in ask:
            ask.append(raw)
    return {"fixes": fixes, "ask": ask}
