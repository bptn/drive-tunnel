"""One zip beside a folder or file, stored without recompressing, then compared byte for byte.

Nothing is deleted or replaced. The zip only gets its real name after the comparison passes.
"""

from __future__ import annotations

import os
import shutil
import stat
import time
import zipfile
from pathlib import Path

SPARE = 2 * 1000**3  # leave this much free on the disk
CHUNK = 4 * 1024 * 1024
LEFT_OUT = {".drive-tunnel-organize-plan.json", ".drive-tunnel-organize-undo.json", ".DS_Store"}


class Stopped(Exception):
    """The person asked to stop."""


def failed(exc: OSError) -> None:
    raise exc  # a folder that cannot be read must not be left out quietly


def contents(folder: Path) -> list:
    """(name in the zip, path) for everything that goes in, in a fixed order.

    Shortcuts go in as shortcuts and are never followed. A single file goes in on its own.
    """
    if folder.is_file():
        return [(folder.name, folder)]
    found = []
    for where, folders, files in os.walk(folder, onerror=failed):
        here = Path(where)
        links = [name for name in folders if (here / name).is_symlink()]
        folders[:] = sorted(name for name in folders if name not in links)
        inside = here.relative_to(folder.parent).as_posix()
        found.append((f"{inside}/", here))
        for name in sorted(files + links):
            if name not in LEFT_OUT and not name.startswith("._") and not name.endswith(".zip.partial"):
                found.append((f"{inside}/{name}", here / name))
    return found


def snapshot(entries: list) -> list:
    """What is there now, so that any change while zipping or checking is noticed."""
    found = []
    for name, path in entries:
        info = path.lstat()
        # exFAT makes up a new number for an empty file now and then, so an empty one goes by its date alone.
        number = info.st_ino if name.endswith("/") or info.st_size else 0
        found.append((name, number) if name.endswith("/") else (name, number, info.st_size, info.st_mtime_ns))
    return found


def size_of(entries: list) -> int:
    return sum(path.lstat().st_size for name, path in entries if not name.endswith("/") and not path.is_symlink())


def folder_size(folder: Path, stopping=lambda: False) -> int | None:
    """Bytes in a folder, leaving out what a zip leaves out. None if it can't all be read, or on stopping."""
    total = 0
    try:
        for where, _folders, files in os.walk(folder, onerror=failed):
            if stopping():
                return None
            for name in files:
                if name in LEFT_OUT or name.startswith("._") or name.endswith(".zip.partial"):
                    continue
                info = os.lstat(os.path.join(where, name))
                if stat.S_ISREG(info.st_mode):
                    total += info.st_size
    except OSError:
        return None
    return total


def zip_path(folder: Path) -> Path:
    return folder.with_name(f"{folder.name}.zip")


def measure(folder: Path) -> tuple[str, int]:
    """(why this folder or file cannot be zipped now, or '', and its size in bytes)."""
    target = zip_path(folder)
    if folder.is_file() and folder.suffix.lower() == ".zip":
        return "is already a zip", 0
    if folder.name.lower().endswith(".zip.partial"):
        return "is an unfinished zip", 0
    if os.path.lexists(target):
        return "already has a zip", 0
    if os.path.lexists(f"{target}.partial"):
        return "has an unfinished .zip.partial beside it; move it to the Trash first", 0
    try:
        entries = contents(folder)
        size = size_of(entries)
        free = shutil.disk_usage(folder.parent).free
    except OSError as exc:
        return f"can't be read ({exc.strerror or exc})", 0
    need = size + SPARE + 1024 * 1024 + sum(400 + 4 * len(name) for name, _path in entries)  # and the zip's own index
    if free < need:
        return f"needs {need / 1e9:.1f} GB free, and the disk has {free / 1e9:.1f} GB", size
    return "", size


def publish(partial: Path, target: Path) -> None:
    """Give the checked zip its name, and never take that name from another file."""
    with target.open("xb") as held:  # fails if anything is there; from here the name is ours
        mine = os.fstat(held.fileno())
        now = target.lstat()  # while it is open: exFAT can give an empty file a new number later
    if (now.st_ino, now.st_size) != (mine.st_ino, 0):
        raise OSError("a zip with that name appeared")
    try:
        os.replace(partial, target)
    except OSError:
        target.unlink(missing_ok=True)  # the empty file made just above
        raise


def write(entries: list, partial: Path, step) -> None:
    with partial.open("xb") as raw:  # x: never write over anything
        with zipfile.ZipFile(raw, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
            for name, path in entries:
                step(0)
                if path.is_symlink():  # its target may be gone or on another disk
                    when = time.localtime(path.lstat().st_mtime)[:6]
                    info = zipfile.ZipInfo(name, min(max(when, (1980, 1, 1, 0, 0, 0)), (2107, 12, 31, 23, 59, 59)))
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o755) << 16
                    archive.writestr(info, os.fsencode(os.readlink(path)))
                    continue
                info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                if name.endswith("/"):
                    archive.writestr(info, b"")
                elif not path.is_file():
                    raise OSError(f"{path.name} is not a normal file")
                else:
                    with path.open("rb") as source, archive.open(info, "w") as out:
                        while chunk := source.read(CHUNK):
                            out.write(chunk)
                            step(len(chunk))
        raw.flush()
        os.fsync(raw.fileno())


def compare(folder: Path, partial: Path, step) -> None:
    """Raise unless the zip holds exactly what the folder holds now, byte for byte."""
    entries = contents(folder)
    with zipfile.ZipFile(partial) as archive:
        if archive.namelist() != [name for name, _path in entries]:
            raise OSError("something in it changed while it was being zipped")
        for name, path in entries:
            step(0)
            if name.endswith("/"):
                continue
            if path.is_symlink():
                if archive.read(name) != os.fsencode(os.readlink(path)):
                    raise OSError(f"{path.name} does not match")
                continue
            with path.open("rb") as original, archive.open(name) as copy:
                while True:
                    ours = original.read(CHUNK)
                    theirs = b""
                    while len(theirs) < len(ours) and (more := copy.read(len(ours) - len(theirs))):
                        theirs += more
                    if ours != theirs or (not ours and copy.read(1)):
                        raise OSError(f"{path.name} does not match")
                    if not ours:
                        break
                    step(len(ours))


def zip_folder(folder: Path, report=lambda phase, done, total: None, stopping=lambda: False) -> int:
    """Zip one folder and check it. Returns the number of files. Raises Stopped or OSError."""
    reason, _size = measure(folder)
    if reason:
        raise OSError(f"it {reason}")
    entries = contents(folder)
    before = snapshot(entries)
    total, target = size_of(entries), zip_path(folder)
    partial = Path(f"{target}.partial")

    def steps(phase: str):
        done = 0

        def step(size: int) -> None:
            nonlocal done
            if stopping():
                raise Stopped
            done += size
            report(phase, done, total)

        return step

    made = False
    try:
        step = steps("Zipping")
        step(0)
        made = True
        try:
            write(entries, partial, step)
        except FileExistsError:
            made = False  # someone else's; leave it
            raise
        step = steps("Checking")
        compare(folder, partial, step)
        if snapshot(contents(folder)) != before:
            raise OSError("something in it changed while it was being zipped")
        step(0)  # a last chance to stop
        try:
            publish(partial, target)
        except FileExistsError:
            raise OSError("a zip with that name appeared") from None
        made = False
    finally:
        if made:
            partial.unlink(missing_ok=True)  # our own unfinished file
    return sum(not name.endswith("/") for name, _path in entries)
