"""One zip beside each event folder, stored without recompressing, then compared byte for byte.

Nothing is deleted or replaced. The zip only gets its real name after the comparison passes.
"""

from __future__ import annotations

import os
import shutil
import stat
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

    Shortcuts go in as shortcuts and are never followed.
    """
    found = []
    for where, folders, files in os.walk(folder, onerror=failed):
        here = Path(where)
        links = [name for name in folders if (here / name).is_symlink()]
        folders[:] = sorted(name for name in folders if name not in links)
        inside = here.relative_to(folder.parent).as_posix()
        found.append((f"{inside}/", here))
        for name in sorted(files + links):
            if name not in LEFT_OUT and not name.startswith("._"):
                found.append((f"{inside}/{name}", here / name))
    return found


def size_of(entries: list) -> int:
    return sum(path.lstat().st_size for name, path in entries if not name.endswith("/") and not path.is_symlink())


def zip_path(folder: Path) -> Path:
    return folder.with_name(f"{folder.name}.zip")


def problem(folder: Path) -> str:
    """Why this folder cannot be zipped now, or ''."""
    target = zip_path(folder)
    if os.path.lexists(target):
        return "already has a zip"
    if os.path.lexists(f"{target}.partial"):
        return "has an unfinished .zip.partial beside it; move it to the Trash first"
    try:
        need = size_of(contents(folder)) + SPARE
        free = shutil.disk_usage(folder.parent).free
    except OSError as exc:
        return f"can't be read ({exc.strerror or exc})"
    if free < need:
        return f"needs {need / 1e9:.1f} GB free, and the disk has {free / 1e9:.1f} GB"
    return ""


def write(entries: list, partial: Path, step) -> None:
    with partial.open("xb") as raw:  # x: never write over anything
        with zipfile.ZipFile(raw, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:
            for name, path in entries:
                step(0)
                info = zipfile.ZipInfo.from_file(path, name, strict_timestamps=False)
                if path.is_symlink():
                    info = zipfile.ZipInfo(name, info.date_time)
                    info.create_system = 3
                    info.external_attr = (stat.S_IFLNK | 0o755) << 16
                    archive.writestr(info, os.fsencode(os.readlink(path)))
                elif name.endswith("/"):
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
            raise OSError("the folder's files changed while it was being zipped")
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
    reason = problem(folder)
    if reason:
        raise OSError(f"it {reason}")
    entries = contents(folder)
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
        compare(folder, partial, steps("Checking"))
        if os.path.lexists(target):
            raise OSError("a zip with that name appeared")
        partial.rename(target)
        made = False
    finally:
        if made:
            partial.unlink(missing_ok=True)  # our own unfinished file
    return sum(not name.endswith("/") for name, _path in entries)
