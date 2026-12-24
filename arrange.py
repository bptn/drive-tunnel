"""Move things into the layout a preview showed, and put them back.

Nothing is overwritten and no file is deleted. The way back is written down before the first move. Anything that
is not exactly what the preview showed stops the round, and everything already moved goes back.
"""

from __future__ import annotations

import ctypes
import errno
import hashlib
import json
import os
import secrets
import stat
import sys
import time
from pathlib import Path

import organize
import tidy

RECORDS = organize.UNDO_DIR.parent / "arrange-undo"  # on this Mac, not on the drive
FINDER_FILE = ".DS_Store"  # how a Finder window looked. The Mac makes a new one when it needs it
MAC_NOTE = b"\x00\x05\x16\x07"  # how such a hidden file starts
BESIDE = "._"  # on exFAT the Mac keeps its notes about a file in a hidden file beside it, and moves the two together


def mark(path: Path) -> list:
    """What this file or folder is, so another one with its name is not taken for it."""
    info = os.stat(path, follow_symlinks=False)
    folder = stat.S_ISDIR(info.st_mode)
    return [folder, info.st_ino, getattr(info, "st_birthtime", 0), 0 if folder else info.st_size,
            0 if folder else info.st_mtime_ns]


def same(path: Path, known: list) -> bool:
    try:
        now = mark(path)
    except OSError:
        return False
    # Drives made for both Mac and Windows (exFAT) can give a moved file a new number, so the rest can stand in for it.
    return now[0] == known[0] and now[2:] == known[2:]


def held(folder: Path) -> str:
    """Everything in a folder that moves as one piece, in short, so a change since the preview is noticed.

    Empty text if part of it cannot be read.
    """
    seen, unread = hashlib.sha256(), []
    try:
        for here, folders, files in os.walk(folder, onerror=unread.append):
            folders.sort()
            for name in sorted(folders + files):
                if name == FINDER_FILE or name.startswith(BESIDE):
                    continue
                path = os.path.join(here, name)
                info = os.lstat(path)
                inner = stat.S_ISDIR(info.st_mode)
                # exFAT can give an empty file a new number at any time, so those go by their dates.
                seen.update(repr((os.path.relpath(path, folder), stat.S_IFMT(info.st_mode),
                                  info.st_ino if inner or info.st_size else 0, getattr(info, "st_birthtime", 0),
                                  0 if inner else info.st_size, 0 if inner else info.st_mtime_ns)).encode())
    except OSError:
        return ""
    return "" if unread else seen.hexdigest()


def rename_new(source: Path, target: Path) -> None:
    """Rename only if nothing is at the target, decided by the disk itself where it can."""
    if sys.platform == "darwin":
        call = ctypes.CDLL(None, use_errno=True).renamex_np
        call.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        if call(os.fsencode(source), os.fsencode(target), 4) == 0:  # RENAME_EXCL
            return
        problem = ctypes.get_errno()
        if problem not in (errno.ENOTSUP, errno.EINVAL):
            raise OSError(problem, os.strerror(problem), str(target))
    if os.path.lexists(target):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(target))
    os.rename(source, target)


def within(path: str, folders: set) -> bool:
    """True if this path is one of these folders, or inside one."""
    parts = path.casefold().split("/")
    return any("/".join(parts[:depth]) in folders for depth in range(1, len(parts) + 1))


def plan_moves(root: Path, result: dict) -> tuple:
    """(moves, what stays and why). Anything in doubt stays where it is."""
    wanted, stays = [], []
    kept = set()  # folders that move as one piece: nothing else goes into them, before or after
    for item in result["items"]:
        for name in item["names"]:
            source = f"{item['where']}/{name}".strip("/")
            target = source if item.get("private") else (
                tidy.target(item["folder_to"], item) if item["folder"] else f"{item['folder_to']}/{name}".strip("/"))
            if item["folder"] and (item["why"] or item.get("private") or source.casefold() != target.casefold()):
                kept |= {source.casefold(), target.casefold()}  # an ordinary folder that is not moving can take more
            wanted.append((source, target, item["marks"][name], item))
    names, folders = {}, set()
    for source, target, _known, _item in wanted:
        names[target.casefold()] = names.get(target.casefold(), 0) + 1
        parts = target.casefold().split("/")
        folders.update("/".join(parts[:depth]) for depth in range(1, len(parts)))
    leads = {path.casefold() for path in result.get("shortcuts", ())}
    beyond = {"/".join(parts[:depth]) for parts in (path.split("/") for path in leads) for depth in range(1, len(parts))}
    moves = []
    for source, target, known, item in wanted:
        if source == target:
            continue
        there, parent = root / target, target.rpartition("/")[0]
        if os.path.lexists(there):
            try:
                if os.path.samestat(os.lstat(there), os.lstat(root / source)):  # the same place, written with other capitals
                    continue
            except OSError:
                pass
            why = "something with that name is already there"
        elif names[target.casefold()] > 1 or target.casefold() in folders:
            why = "two things would have the same name"
        elif parent and within(parent, kept):
            why = "it would go inside a folder that is kept whole"
        elif within(source, leads) or source.casefold() in beyond:
            why = "a shortcut leads there, such as an old name that a project still uses"
        elif item.get("holds_private"):
            why = "something inside looks private"
        elif known[0] and not item.get("held"):
            why = "part of it could not be opened"
        elif known[0] and organize.links_out(root / source):
            why = "a shortcut inside would stop working"
        elif not clear_way(root, parent):
            why = "a file is where the new folder would be"
        else:
            moves.append({"from": source, "to": target, "mark": known, **({"held": item["held"]} if known[0] else {})})
            continue
        stays.append((source, why))
    return moves, stays


def clear_way(root: Path, folder: str) -> bool:
    """True if every part of this path is a normal folder, or is not there yet."""
    here = root
    for part in [part for part in folder.split("/") if part]:
        here = here / part
        if not os.path.lexists(here):
            return True
        if here.is_symlink() or not here.is_dir():
            return False
    return True


def above(paths: list) -> list:
    """Every folder these are in, below the chosen one, deepest first."""
    found = set()
    for path in paths:
        parts = path.split("/")[:-1]
        found.update("/".join(parts[:depth]) for depth in range(1, len(parts) + 1))
    return sorted(found, key=lambda path: (-path.count("/"), path))


def save(record: Path, data: dict) -> None:
    organize.write_text_safely(record, json.dumps(data))


def is_mac_note(path: Path) -> bool:
    if path.is_symlink() or not path.is_file():
        return False
    with path.open("rb") as file:
        return file.read(4) == MAC_NOTE


def drop_if_empty(folder: Path) -> bool:
    """Remove a folder with nothing in it. A Finder window note does not count as something."""
    try:
        if folder.is_symlink() or not folder.is_dir():
            return False
        left = set(os.listdir(folder))
        notes = {FINDER_FILE}
        beside = folder / (BESIDE + FINDER_FILE)
        if left == {FINDER_FILE, beside.name} and is_mac_note(beside):
            notes.add(beside.name)  # really the Mac's note about the other one
        if left - notes or any((folder / name).is_dir() for name in left):
            return False
        for name in left:
            (folder / name).unlink(missing_ok=True)  # on exFAT the one beside it can go with it
        folder.rmdir()
        return True
    except OSError:
        return False


def move(root: Path, source: str, target: str, known: list, inside: str = "") -> None:
    """One move, with everything looked at again right before it."""
    for path in (source, target):
        if organize.settled(root, os.path.dirname(path)) is None:
            raise SystemExit(f"{os.path.dirname(path) or root.name} is not a normal folder any more.")
    if not same(root / source, known) or (inside and held(root / source) != inside):
        raise SystemExit(f"{source} changed since the preview.")
    try:
        rename_new(root / source, root / target)
    except FileExistsError:
        raise SystemExit(f"Something is already at {target}.") from None
    except OSError as error:
        raise SystemExit(f"{source} could not be moved ({error.strerror}).") from None


def apply(root: Path, moves: list, root_mark: list, tell=lambda done, total: None) -> int:
    """Make these moves, or none of them."""
    root = root.resolve()
    if not moves:
        raise SystemExit("There is nothing to move.")
    if mark(root)[:3] != root_mark[:3]:
        raise SystemExit("This is not the folder that was previewed. Make a new preview.")
    for one in moves:
        if not (organize.inside(root, one["from"]) and organize.inside(root, one["to"])):
            raise SystemExit("The preview names something outside this folder. Nothing was moved.")
        if not same(root / one["from"], one["mark"]) or (one["mark"][0] and held(root / one["from"]) != one.get("held")):
            raise SystemExit(f"{one['from']} changed since the preview. Nothing was moved. Make a new preview.")
    waiting = find(root)[1]
    if waiting and waiting["state"] != "done":
        raise SystemExit("An earlier move here did not finish. Put things back first.")
    made = [folder for folder in above([one["to"] for one in moves]) if not os.path.lexists(root / folder)]
    data = {"root": str(root), "root_mark": root_mark, "moves": moves, "made": made,
            "emptied": above([one["from"] for one in moves]), "state": "started", "when": time.time()}
    RECORDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = RECORDS / f"{secrets.token_hex(8)}.json"
    save(record, data)
    try:
        for folder in reversed(made):  # the top ones first
            if organize.settled(root, os.path.dirname(folder)) is None:
                raise SystemExit(f"{os.path.dirname(folder)} is not a normal folder any more.")
            (root / folder).mkdir(exist_ok=True)
        for number, one in enumerate(moves, 1):
            move(root, one["from"], one["to"], one["mark"], one.get("held", ""))
            tell(number, len(moves))
        lost = [one["to"] for one in moves if not same(root / one["to"], one["mark"])]
        if lost:
            raise SystemExit(f"{lost[0]} is not as it was.")
        for folder in data["emptied"]:
            drop_if_empty(root / folder)
        save(record, {**data, "state": "done"})
    except BaseException as error:  # Ctrl-C too
        blocked = put_back(root, record, data)
        if blocked:
            raise SystemExit(f"Moving stopped part way. {blocked_message(blocked)}") from error
        if isinstance(error, (SystemExit, OSError)):
            raise SystemExit(f"{error} Everything was put back.") from None
        raise
    return len(moves)


def find(root: Path) -> tuple:
    """(file, record) for the newest move made in this folder that can still be put back."""
    best: tuple = (None, None)
    try:
        now = mark(root.resolve())
        files = list(RECORDS.glob("*.json"))
    except OSError:
        return best
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            good = data["root_mark"][0] is True and data["root_mark"][2] == now[2] and (
                data["root_mark"][1] == now[1] or data["root"] == str(root.resolve()))
            good = good and all(organize.inside(root, one[side]) and one[side] not in ("", ".") and len(one["mark"]) == 5
                                for one in data["moves"] for side in ("from", "to"))
            good = good and all(organize.inside(root, folder) and folder not in ("", ".")
                                for folder in data["made"] + data["emptied"])
            if good and (best[1] is None or data["when"] > best[1]["when"]):
                best = (path, data)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    return best


def put_back(root: Path, record: Path, data: dict) -> list:
    """Undo these moves, last first. Returns the ones that could not go back."""
    save(record, {**data, "state": "going back"})
    blocked = []
    for one in reversed(data["moves"]):
        source, target = root / one["from"], root / one["to"]
        home = os.path.dirname(one["from"])
        if organize.settled(root, home) is not None and same(source, one["mark"]):
            continue  # never moved, or already back
        try:
            here = root
            for part in Path(home).parts:  # a folder that was removed because it was empty
                here = here / part
                if not os.path.lexists(here):
                    here.mkdir()
            move(root, one["to"], one["from"], one["mark"])
        except (SystemExit, OSError):
            blocked.append(one)
    for folder in data["made"]:
        drop_if_empty(root / folder)
    if blocked:
        save(record, {**data, "moves": list(reversed(blocked)), "state": "going back"})
        return blocked
    for folder in reversed(data["emptied"]):  # some held nothing but the folders that were removed with them
        if organize.settled(root, os.path.dirname(folder)) is not None and not os.path.lexists(root / folder):
            (root / folder).mkdir()
    record.unlink(missing_ok=True)
    return []


def undo(root: Path) -> list:
    root = root.resolve()
    record, data = find(root)
    if not record:
        raise SystemExit("There is no move to put back here.")
    return put_back(root, record, data)


def blocked_message(blocked: list) -> str:
    names = ", ".join(one["to"] for one in blocked[:3])
    return (f"{len(blocked)} could not be put back ({names}). They are safe where they are. "
            "Move what is in the way, then put things back again.")
