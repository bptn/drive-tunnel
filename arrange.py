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
import re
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
            moves.append({"from": source, "to": target, "mark": known, **({"held": item["held"]} if known[0] else {}),
                          **({"card": True} if item["why"] == "camera card" else {})})
            continue
        stays.append((source, why))
    return name_dcim(root, rename_originals(root, moves, result)), stays


def name_dcim(root: Path, moves: list) -> list:
    """A card folder that gets an event's name passes it on to the DCIM right inside it."""
    whole, extra = [], []
    for one in moves:
        at, name = one.get("at", one["from"]), one["to"].rpartition("/")[2]
        inner = root / at / "DCIM"
        if one.get("card") and tidy.event_year(name) and inner.is_dir() and not inner.is_symlink() \
                and not os.path.lexists(root / at / f"{name}_DCIM"):
            whole.append({**one, "at": at, "rename": True})  # so it goes before what is in it
            extra.append({"from": f"{one['to']}/DCIM", "to": f"{one['to']}/{name}_DCIM", "at": f"{at}/DCIM",
                          "mark": mark(inner), "held": held(inner)})
    cards = {one["to"] for one in whole}
    first = [one for one in moves if one.get("rename")]
    return first + whole + extra + [one for one in moves if not one.get("rename") and one["to"] not in cards]


def before(renames: list, path: str) -> str | None:
    """Where this place is on the disk before these renames. None if its folder will have gone from there."""
    for one in reversed(renames):
        new, old = one["to"], one["from"]
        if path == new or path.startswith(f"{new}/"):
            path = old + path[len(new):]
        elif path == old or path.startswith(f"{old}/"):
            return None
    return path


def after(renames: list, path: str) -> str:
    """Where this place is once these renames are done."""
    for one in renames:
        if path == one["from"] or path.startswith(f"{one['from']}/"):
            path = one["to"] + path[len(one["from"]):]
    return path


def rename_originals(root: Path, moves: list, result: dict) -> list:
    """Rename a folder that is there instead of making a new one and emptying the old one into it.

    A folder becomes a new one if everything that moves out of it goes there and nothing stays in it, or if it is the
    same event, only written differently. Then what stays in it comes along. The renames come first.
    """
    steps = [{**one, "at": one["from"]} for one in moves]
    renames: list = []
    moving = {one["from"] for one in moves}
    rest = [f"{item['where']}/{name}".strip("/") for item in result["items"] for name in item["names"]]
    rest = [path for path in rest if path not in moving]
    leads = set(result.get("shortcuts", ()))
    leads |= set(above(list(leads)))
    plain = lambda path: re.sub(r"[\s_-]+", "", path.rpartition("/")[2]).casefold()  # noqa: E731

    def there(path: str) -> Path | None:
        was = before(renames, path)
        return root / was if was is not None and os.path.lexists(root / was) else None

    def original(new: str, group: list) -> str:
        """The folder that becomes this one, or nothing."""
        votes: dict = {}
        deeper: dict = {}  # which folders in the new one its things go to
        for one in group:
            inner = one["to"][len(new) + 1:]
            for old in above([one["from"]]):
                vote = votes.setdefault(old, [0, 0])
                vote[0] += one["from"] == f"{old}/{inner}"  # it is in the right place already once the folder is renamed
                vote[1] += 1
                deeper.setdefault(old, set()).add(inner.split("/")[0] if "/" in inner else "")
        event, head, below = tidy.split_event(new)
        found = []
        for old, (right, count) in votes.items():
            is_it = bool(event) and not below and plain(old) == plain(new)
            # "Northstar 2025" becomes "Northstar_2025_Baycity" even if something stays in it, but Hilltown never becomes Baycity.
            words = set(re.split(r"[\s_-]+", old.rpartition("/")[2].casefold()))
            short = bool(event) and not below and tidy.event_year(old.rpartition("/")[2]) == tidy.event_year(head) \
                and words <= set(re.split(r"[\s_-]+", head.casefold()))
            if new.startswith(f"{old}/") or old in renamed or not (is_it or short or right or len(deeper[old]) > 1 or "" in deeper[old]):
                continue  # if all of it goes one folder deeper, it is that folder
            if not (is_it or count == out[old] and (short or old not in stay and old not in into)):
                continue
            found.append((is_it, short, right, count, old.count("/"), old))
        for *_order, old in sorted(found, reverse=True):
            place = there(old)
            if place and place.is_dir() and not place.is_symlink() and fits(old, new) and not organize.links_out(place):
                was = before(renames, old)
                if was not in contents:
                    contents[was] = held(place)
                if contents[was] and all(same(root / one["at"], one["mark"]) for one in steps if within(one["at"], {was.casefold()})):
                    return old  # all of it could be read, and it is what the preview saw
        return ""

    def fits(old: str, new: str) -> bool:
        """True if nothing in the old folder is in the way of what comes into the new one."""
        was = before(renames, old)
        if was in leads or within(was, {path.casefold() for path in result.get("shortcuts", ())}):
            return False  # a shortcut leads there, or to something in it
        froms, fixed = {one["from"] for one in steps}, {after(renames, path) for path in rest}
        for one in steps:
            side = next((side for side in (new, old) if one["to"].startswith(f"{side}/")), "")
            if not side:
                continue
            inner = one["to"][len(side) + 1:]
            if there(f"{old}/{inner}") and one["from"] != f"{old}/{inner}":
                return False
            for folder in above([inner]):
                place = there(f"{old}/{folder}")
                if place and (f"{old}/{folder}" in froms | fixed or place.is_symlink() or not place.is_dir()):
                    return False
        return True

    contents: dict = {}  # what is in each folder that gets a new name, so a change after the preview is noticed
    tried: set = set()
    while True:
        out: dict = {}
        groups: dict = {}
        for one in steps:
            for folder in above([one["from"]]):
                out[folder] = out.get(folder, 0) + 1
            for folder in above([one["to"]]):
                groups.setdefault(folder, []).append(one)
        into, stay = set(groups), set(above([after(renames, path) for path in rest]))
        renamed = {one["to"] for one in renames} | set(above([one["to"] for one in renames]))
        for new in sorted(set(groups) - tried, key=lambda path: (path.count("/"), path)):
            tried.add(new)
            old = "" if there(new) else original(new, groups[new])
            if old:
                break
        else:
            return renames + steps
        was = before(renames, old)
        renames.append({"from": old, "to": new, "at": was, "mark": mark(root / was), "rename": True, "held": contents[was]})
        for one in steps:
            one["from"], one["to"] = after(renames[-1:], one["from"]), after(renames[-1:], one["to"])
        steps = [one for one in steps if one["from"] != one["to"]]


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


def apply(root: Path, moves: list, root_mark: list, tell=lambda done, total: None, name: str = "", inside: str = "") -> int:
    """Make these moves, or none of them.

    `name` is a new name for the chosen folder itself, which comes last. `inside` is what was in it at the preview.
    """
    root = root.resolve()
    if not moves and not name:
        raise SystemExit("There is nothing to move.")
    if mark(root)[:3] != root_mark[:3]:
        raise SystemExit("This is not the folder that was previewed. Make a new preview.")
    for one in moves:
        at = one.get("at", one["from"])  # where it is now. "from" is where it is once the folders before it are renamed
        if not all(organize.inside(root, path) for path in (one["from"], one["to"], at)):
            raise SystemExit("The preview names something outside this folder. Nothing was moved.")
        if not same(root / at, one["mark"]) or (one["mark"][0] and held(root / at) != one.get("held")):
            raise SystemExit(f"{at} changed since the preview. Nothing was moved. Make a new preview.")
    if name and held(root) != inside:
        raise SystemExit(f"Something in {root.name} changed since the preview. Nothing was moved. Make a new preview.")
    if name and not moves and os.path.lexists(root.with_name(name)) and not os.path.samestat(os.lstat(root), os.lstat(root.with_name(name))):
        raise SystemExit(f"Something else is called {name} now. Nothing was changed.")
    waiting = find(root)[1]
    if waiting and waiting["state"] != "done":
        raise SystemExit("An earlier move here did not finish. Put things back first.")
    renames = [one for one in moves if one.get("rename")]
    made = []
    for folder in above([one["to"] for one in moves]):
        was = before(renames, folder)
        if was is None or not os.path.lexists(root / was):
            made.append(folder)
    data = {"root": str(root), "root_mark": root_mark, "moves": moves, "made": made,
            "emptied": [folder for folder in above([one["from"] for one in moves]) if folder not in made], "state": "started", "when": time.time()}
    RECORDS.mkdir(mode=0o700, parents=True, exist_ok=True)
    record = RECORDS / f"{secrets.token_hex(8)}.json"
    save(record, data)
    named = False  # whether the chosen folder has its new name
    try:
        waiting_for = set(made)
        for number, one in enumerate(moves, 1):
            for folder in reversed(above([one["to"]])):  # the top ones first
                if folder in waiting_for:
                    if organize.settled(root, os.path.dirname(folder)) is None:
                        raise SystemExit(f"{os.path.dirname(folder)} is not a normal folder any more.")
                    (root / folder).mkdir(exist_ok=True)
                    waiting_for.discard(folder)
            # A folder that gets a new name was checked above. Folders renamed before it may have left it since, but not a card.
            move(root, one["from"], one["to"], one["mark"], "" if one.get("rename") and not one.get("card") else one.get("held", ""))
            tell(number, len(moves))
        lost = [one["to"] for one in moves if not same(root / one["to"], one["mark"])]
        if lost:
            raise SystemExit(f"{lost[0]} is not as it was.")
        for folder in data["emptied"]:
            drop_if_empty(root / folder)
        data["state"] = "done"
        if name:
            save(record, {**data, "was": root.name})
            try:
                named = True
                rename_new(root, root.with_name(name))
                data.update(was=root.name, root=str(root.with_name(name)))
            except OSError as error:  # everything in it is sorted all the same
                named = False
                if not moves:
                    raise SystemExit(f"{root.name} could not get its new name ({error.strerror}).") from None
                name = ""
        save(record, data)
    except BaseException as error:  # Ctrl-C too
        if named and not os.path.lexists(root) and same(root.with_name(name), root_mark):
            try:
                rename_new(root.with_name(name), root)
            except OSError:
                raise SystemExit(f"Moving stopped part way. The folder is called {name} now. Press Z to put everything back.") from error
        data = {**{key: value for key, value in data.items() if key != "was"}, "root": str(root)}
        blocked = put_back(root, record, data)
        if blocked:
            raise SystemExit(f"Moving stopped part way. {blocked_message(blocked)}") from error
        if isinstance(error, (SystemExit, OSError)):
            raise SystemExit(f"{error} Everything was put back.") from None
        raise
    return len(moves) + bool(name)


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
            good = good and all(organize.inside(root, path) and path not in ("", ".") and len(one["mark"]) == 5
                                for one in data["moves"] for path in (one["from"], one["to"], one.get("at", one["from"])))
            good = good and Path(data.get("was", "")).name == data.get("was", "")
            good = good and all(organize.inside(root, folder) and folder not in ("", ".")
                                for folder in data["made"] + data["emptied"])
            if good and (best[1] is None or data["when"] > best[1]["when"]):
                best = (path, data)
        except (OSError, ValueError, KeyError, TypeError, IndexError):
            continue
    return best


def is_back(path: Path, target: Path, known: list) -> bool:
    """True if this is the one that moved, and not another made in the same second while that one is still at the target."""
    return same(path, known) and (mark(path)[1] == known[1] or not same(target, known))


def places_back(renames: list, one: dict) -> list:
    """Where this one can be once it is back: some of the folders above it may still have their new names."""
    path, found = one["from"], [one["from"]]
    for earlier in reversed(renames[:renames.index(one)] if one.get("rename") else renames):  # the renames came first
        path = before([earlier], path) or path
        found.append(path)
    return found


def fill_gap(root: Path, folder: str) -> None:
    """Make a folder again that was removed because it was empty."""
    if organize.settled(root, os.path.dirname(folder)) is not None and not os.path.lexists(root / folder):
        (root / folder).mkdir()


def put_back(root: Path, record: Path, data: dict) -> list:
    """Undo these moves, last first. Returns the ones that could not go back."""
    save(record, {**data, "state": "going back"})
    blocked: list = []
    done: set = set()
    renames = [one for one in data["moves"] if one.get("rename")]
    for one in reversed(data["moves"]):
        source, target = root / one["from"], root / one["to"]
        home = os.path.dirname(one["from"])
        inner = [folder for folder in (*data["made"], *data["emptied"])
                 if one.get("rename") and folder not in done and f"{folder}/".startswith(f"{one['to']}/")]
        if any(organize.settled(root, os.path.dirname(path)) is not None and is_back(root / path, target, one["mark"])
               for path in places_back(renames, one)):
            done.update(inner)
            continue  # never moved, or already back
        if one.get("rename"):
            if blocked:  # what could not go back is found by the folder's new name
                blocked.append(one)
                continue
            for folder in data["made"]:
                if folder in inner:
                    drop_if_empty(root / folder)
            for folder in reversed(data["emptied"]):
                if folder in inner:
                    fill_gap(root, folder)
        try:
            here = root
            for part in Path(home).parts:  # a folder that was removed because it was empty
                here = here / part
                if not os.path.lexists(here):
                    here.mkdir()
            move(root, one["to"], one["from"], one["mark"])
            done.update(inner)  # not before: if this folder cannot go back yet, what is in it is looked at again next time
        except (SystemExit, OSError):
            blocked.append(one)
    for folder in data["made"]:
        if folder not in done:
            drop_if_empty(root / folder)
    if blocked:
        left = {side: [folder for folder in data[side] if folder not in done] for side in ("made", "emptied")}
        save(record, {**data, **left, "moves": list(reversed(blocked)), "state": "going back"})
        return blocked
    for folder in reversed(data["emptied"]):  # some held nothing but the folders that were removed with them
        if folder not in done:
            fill_gap(root, folder)
    record.unlink(missing_ok=True)
    return []


def undo(root: Path) -> list:
    root = root.resolve()
    record, data = find(root)
    if not record:
        raise SystemExit("There is no move to put back here.")
    old = old_place(root, data)
    if old != root:
        try:
            rename_new(root, old)
            root = old
            data = {**data, "root": str(root)}
        except OSError as error:
            if os.path.lexists(old):
                raise SystemExit(f"Something else is called {old.name} now. Rename or move it, then put things back again.") from None
            raise SystemExit(f"{root.name} could not get its old name back ({error.strerror}). Nothing was moved.") from None
    return put_back(root, record, data)


def old_place(root: Path, data: dict) -> Path:
    """Where the chosen folder was before it got a new name."""
    return root.with_name(data["was"]) if data.get("was") else root


def blocked_message(blocked: list) -> str:
    names = ", ".join(one["to"] for one in blocked[:3])
    return (f"{len(blocked)} could not be put back ({names}). They are safe where they are. "
            "Move what is in the way, then put things back again.")


def new_place(root: Path, name: str) -> Path:
    """Where the chosen folder is after `apply`."""
    return root.with_name(name) if name and not os.path.lexists(root) else root
