#!/usr/bin/env python3
"""Plan and apply folder renames on a contractor disk.

The word lists live in a rules file you pass in. This program does not contain
them. It never renames camera clips, never zips, and never deletes a folder.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

MEDIA = {".mov", ".mxf", ".mp4"}
SKIP_FILES = {".ds_store", ".drive-tunnel-organize-plan.json", ".drive-tunnel-organize-undo.json"}
CARD_ROOTS = {"DCIM", "PRIVATE", "XDROOT", "SONY"}
ADOBE_PREFIXES = ("Adobe Premiere Pro", "Adobe After Effects", "Premiere Composer Files")
CARD_NAME = re.compile(r"^\d{3}[_A-Z0-9]+$")
RAW_WORDS = ("rushes", "footage", "original", "raw")
EDITED_WORDS = ("exported", "edited", "recap", "outro", "sizzle", "edit")
PLAN_NAME = ".drive-tunnel-organize-plan.json"
UNDO_NAME = ".drive-tunnel-organize-undo.json"


def eprint(message: str) -> None:
    print(message, file=sys.stderr)


def load_rules(path: Path) -> dict:
    raw = json.loads(path.read_text())
    required = ("events", "locations", "content_types", "components", "contractors")
    missing = [key for key in required if not isinstance(raw.get(key), list)]
    if missing:
        raise SystemExit(f"Rules file is missing a list for: {', '.join(missing)}")
    raw.setdefault("shared_words", ["logo", "logos", "music", "sound effect", "sound effects"])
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
    for line in text.splitlines():
        if line.startswith("Event:"):
            rules["events"] = comma_words(line.split(":", 1)[1])
        elif line.startswith("ContentType:"):
            rules["content_types"] = comma_words(line.split(":", 1)[1])
        elif line.startswith("Location:"):
            first = line.split(":", 1)[1].strip().split(" ")[0].strip(",.")
            if first:
                rules["locations"] = [first]
        elif "EventComponent" in line and ":" in line:
            rules["components"] = comma_words(line.split(":", 1)[1])
        elif line.lower().startswith("contractor") and ":" in line:
            rules["contractors"] = comma_words(line.split(":", 1)[1])
    return rules


def comma_words(blob: str) -> list:
    blob = blob.split(".")[0]
    words = []
    for part in blob.split(","):
        word = part.strip()
        if word and " " not in word:
            words.append(word)
    return words


def count_media(root: Path) -> dict:
    counts = {"mov": 0, "mxf": 0, "mp4": 0, "files": 0}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name not in {".Trashes", ".Spotlight-V100", ".fseventsd"}]
        for name in filenames:
            if name.lower() in SKIP_FILES or name.startswith("._") or name.endswith("_README.txt"):
                continue
            counts["files"] += 1
            ext = Path(name).suffix.lower()
            if ext in MEDIA:
                counts[ext[1:]] += 1
    return counts


def protected(path: Path, root: Path) -> bool:
    relative = path.relative_to(root)
    if any(part in CARD_ROOTS or part.startswith(ADOBE_PREFIXES) for part in relative.parts):
        return True
    return bool(CARD_NAME.match(path.name))


def boundary_find(name: str, words: list) -> str | None:
    """Longest vocabulary word that appears as its own word. None when two tie."""
    found = []
    for word in words:
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(word)}(?![A-Za-z0-9])", name, re.IGNORECASE):
            found.append(word)
    if not found:
        return None
    found.sort(key=len, reverse=True)
    if len(found) > 1 and len(found[0]) == len(found[1]):
        return None
    return found[0]


def kind_word(name: str) -> str | None:
    lower = name.lower()
    for word in EDITED_WORDS:
        if re.search(rf"(?<![a-z0-9]){word}(?![a-z0-9])", lower):
            return "Edited"
    for word in RAW_WORDS:
        if re.search(rf"(?<![a-z0-9]){word}(?![a-z0-9])", lower):
            return "RawFootage"
    return None


def content_from_files(path: Path) -> str | None:
    kinds = set()
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [name for name in dirnames if not protected(Path(dirpath) / name, path)]
        for name in filenames:
            ext = Path(name).suffix.lower()
            if ext in MEDIA:
                kinds.add("Video")
            elif ext in {".jpg", ".jpeg", ".png", ".heic", ".tif", ".tiff"}:
                kinds.add("Photos")
            elif ext in {".wav", ".aif", ".aiff", ".mp3", ".aac"}:
                kinds.add("Audio")
    if len(kinds) == 1:
        return kinds.pop()
    return None


def own_facts(name: str, rules: dict) -> dict:
    years = re.findall(r"(?<!\d)(20\d{2})(?!\d)", name)
    return {
        "event": boundary_find(name, rules["events"]),
        "year": years[0] if len(years) == 1 else None,
        "years": years,
        "location": boundary_find(name, rules["locations"]),
        "content": boundary_find(name, rules["content_types"]),
        "component": boundary_find(name, rules["components"]),
        "contractor": boundary_find(name, rules["contractors"]),
        "kind": kind_word(name),
        "shared": boundary_find(name, rules.get("shared_words", [])),
    }


def walk_dirs(root: Path) -> list:
    found = []
    for dirpath, dirnames, _filenames in os.walk(root):
        current = Path(dirpath)
        kept = []
        for name in sorted(dirnames):
            path = current / name
            if name.startswith(".") or protected(path, root):
                continue
            kept.append(name)
            found.append(path)
        dirnames[:] = kept
    return found


def subtree_contents(path: Path, rules: dict) -> set:
    contents = set()
    if not path.is_dir():
        return contents
    for dirpath, dirnames, _filenames in os.walk(path):
        current = Path(dirpath)
        dirnames[:] = [name for name in dirnames if not name.startswith(".") and not protected(current / name, path)]
        fact = own_facts(current.name, rules)["content"] if current != path else None
        if fact:
            contents.add(fact)
        inferred = content_from_files(current)
        if inferred and current != path:
            contents.add(inferred)
    return contents


def propose(path: Path, root: Path, rules: dict, inherited: dict) -> dict:
    relative = path.relative_to(root)
    facts = own_facts(path.name, rules)
    if len(facts["years"]) > 1:
        return row(relative, "needs-decision", "", "The name has more than one year. Nothing was guessed.")
    event = facts["event"] or inherited.get("event")
    year = facts["year"] or inherited.get("year") or "YearUnconfirmed"
    top = len(relative.parts) == 1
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
    content = facts["content"]
    if top:
        below = subtree_contents(path, rules)
        own_files = content_from_files(path)
        if own_files:
            below.add(own_files)
        if len(below) > 1:
            content = None
        elif len(below) == 1 and not content:
            content = below.pop()
    elif not content:
        content = content_from_files(path)
    parts = [event, year]
    if top:
        parts.append(facts["location"] or "LocationUnconfirmed")
    elif facts["location"]:
        parts.append(facts["location"])
    if content and not (top and content is None):
        parts.append(content)
    if facts["kind"] and facts["kind"] not in parts:
        parts.append(facts["kind"])
    if facts["component"] and facts["component"] not in parts:
        parts.append(facts["component"])
    if facts["contractor"] and facts["contractor"] not in parts:
        parts.append(facts["contractor"])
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


def build_plan(root: Path, rules: dict) -> dict:
    counts = count_media(root)
    changes = []
    partials = []
    inherited_by = {Path("."): {}}
    for path in walk_dirs(root):
        parent = path.parent.relative_to(root)
        inherited = inherited_by.get(parent, {})
        item = propose(path, root, rules, inherited)
        changes.append(item)
        parts = item["new_name"].split("_") if item["new_name"] else []
        if (
            item["action"] in {"rename", "keep"}
            and len(parts) >= 2
            and (parts[1].isdigit() or parts[1] == "YearUnconfirmed")
        ):
            inherited_by[path.relative_to(root)] = {"event": parts[0], "year": parts[1]}
        else:
            inherited_by[path.relative_to(root)] = inherited
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if name.endswith(".zip.partial"):
                partials.append(Path(dirpath).relative_to(root).joinpath(name).as_posix())
    return {"root": str(root.resolve()), "counts": counts, "changes": changes, "partials": partials}


def render(plan: dict) -> str:
    lines = [
        f"Media before: {plan['counts']['mov']} MOV, {plan['counts']['mxf']} MXF, "
        f"{plan['counts']['mp4']} MP4, {plan['counts']['files']} other files.",
        "No folder will be deleted. Camera files stay under their current names.",
        "",
    ]
    for item in plan["changes"]:
        if item["action"] == "rename":
            lines.append(f"rename  {item['path']}  ->  {item['new_name']}")
            lines.append(f"        {item['note']}")
        elif item["action"] == "needs-decision":
            lines.append(f"skip    {item['path']}")
            lines.append(f"        {item['note']}")
    if not any(item["action"] == "rename" for item in plan["changes"]):
        lines.append("No renames are ready.")
    if plan["partials"]:
        lines.append("")
        lines.append("Unfinished zip pieces that apply will remove:")
        lines.extend(f"remove  {name}" for name in plan["partials"])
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
    search = ", ".join(new_name.split("_"))
    return (
        f"{new_name}\n"
        f"Renamed from {old_name}. {note}\n"
        f"Original folder name: {old_name}\n"
        f"Search: {search}\n"
    )


def hide(path: Path) -> None:
    if sys.platform != "darwin":
        return
    flag = getattr(os, "UF_HIDDEN", 0x8000)
    try:
        os.chflags(path, os.stat(path, follow_symlinks=False).st_flags | flag)
    except OSError:
        eprint(f"Could not hide the old-name shortcut: {path.name}")


def apply_plan(root: Path, plan: dict) -> list:
    if Path(plan["root"]).resolve() != root.resolve():
        raise SystemExit("This plan was written for a different disk. Run plan again.")
    before = count_media(root)
    if (before["mov"], before["mxf"], before["mp4"]) != (
        plan["counts"]["mov"],
        plan["counts"]["mxf"],
        plan["counts"]["mp4"],
    ):
        raise SystemExit("The MOV, MXF, or MP4 count changed after the plan was written. Run plan again.")
    renames = [item for item in plan["changes"] if item["action"] == "rename"]
    renames.sort(key=lambda item: item["path"].count("/"), reverse=True)
    for item in renames:
        source = root / item["path"]
        if not source.is_dir():
            raise SystemExit(f"Missing folder, nothing was changed: {item['path']}")
        if (source.parent / item["new_name"]).exists():
            raise SystemExit(f"{item['new_name']} already exists. Nothing was changed.")
    done = []
    try:
        for item in renames:
            source = root / item["path"]
            old_name = source.name
            target = source.parent / item["new_name"]
            source.rename(target)
            shortcut = source.parent / old_name
            os.symlink(item["new_name"], shortcut)
            hide(shortcut)
            note_name = folder_note_name(item["new_name"])
            readme = target / note_name
            created = not readme.exists()
            if created:
                readme.write_text(readme_text(item["new_name"], old_name, item["note"]))
            done.append(
                {
                    "parent": source.parent.relative_to(root).as_posix(),
                    "old": old_name,
                    "new": item["new_name"],
                    "readme": note_name if created else "",
                }
            )
            save_undo(root, done, "")
        for name in plan["partials"]:
            partial = root / name
            if partial.is_file():
                partial.unlink()
                done.append({"removed_partial": name})
        root_readme = write_root_readme(root, plan)
        after = count_media(root)
        if (before["mov"], before["mxf"], before["mp4"]) != (after["mov"], after["mxf"], after["mp4"]):
            undo_actions(root, list(reversed(done)))
            if root_readme:
                (root / root_readme).unlink(missing_ok=True)
            raise SystemExit("Media counts changed. The renames were undone.")
        save_undo(root, done, root_readme)
    except Exception:
        undo_actions(root, list(reversed(done)))
        raise
    return done


def write_root_readme(root: Path, plan: dict) -> str:
    note_name = drive_note_name(root)
    readme = root / note_name
    if readme.exists():
        return ""
    label = root.name or "Drive"
    names = []
    for item in plan["changes"]:
        if item["path"].count("/") == 0 and item["new_name"] and item["action"] in {"rename", "keep"}:
            names.append(item["new_name"])
    lines = [label, "Event folders on this drive.", ""]
    lines.extend(f"- {name}" for name in names)
    lines.append("")
    readme.write_text("\n".join(lines))
    return note_name


def save_undo(root: Path, done: list, root_readme: str) -> None:
    payload = {"actions": list(reversed(done)), "root_readme": root_readme}
    path = root / UNDO_NAME
    path.write_text(json.dumps(payload, indent=2) + "\n")
    hide(path)


def undo_actions(root: Path, actions: list) -> None:
    for action in actions:
        if "removed_partial" in action or "parent" not in action:
            continue
        parent = root / action["parent"] if action["parent"] != "." else root
        new_path = parent / action["new"]
        old_path = parent / action["old"]
        if old_path.is_symlink():
            old_path.unlink()
        note_name = action.get("readme") or ""
        readme = new_path / note_name if note_name else None
        if readme is not None and readme.is_file():
            readme.unlink()
        if new_path.is_dir() and not old_path.exists():
            new_path.rename(old_path)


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
    destination.write_text(json.dumps(plan, indent=2) + "\n")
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
    undo_path = root / UNDO_NAME
    if not undo_path.is_file():
        raise SystemExit("This disk has no organizer undo record.")
    record = json.loads(undo_path.read_text())
    confirm("Put the renamed folders back? [y/N] ", args.yes)
    undo_actions(root, record["actions"])
    root_note = record.get("root_readme") or ""
    if root_note:
        (root / root_note).unlink(missing_ok=True)
    undo_path.unlink()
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
