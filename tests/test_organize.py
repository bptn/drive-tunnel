"""The organizer plans renames and can put them back. No network and no real names."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import organize

RULES = {
    "events": ["Northstar", "Harbor"],
    "locations": ["Baycity"],
    "content_types": ["Video", "Photos", "Audio", "PromotionalAssets"],
    "components": ["Day1", "Mainstage"],
    "contractors": ["CameraOne"],
    "shared_words": ["logo", "logos", "music"],
}


class Plan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def folder(self, relative, filename="clip.MOV"):
        path = self.root / relative
        path.mkdir(parents=True)
        if filename:
            (path / filename).write_bytes(b"frame")
        return path

    def names(self):
        plan = organize.build_plan(self.root, RULES)
        return {item["path"]: item for item in plan["changes"]}

    def test_builds_a_name_only_from_words_on_the_folder(self):
        self.folder("Northstar 2024 Baycity footage")
        item = self.names()["Northstar 2024 Baycity footage"]
        self.assertEqual(item["action"], "rename")
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity_Video_RawFootage")

    def test_does_not_invent_a_component(self):
        self.folder("Northstar 2024 Baycity")
        self.assertNotIn("Mainstage", self.names()["Northstar 2024 Baycity"]["new_name"])

    def test_missing_year_and_city_are_marked_not_guessed(self):
        self.folder("Northstar talks")
        item = self.names()["Northstar talks"]
        self.assertIn("YearUnconfirmed", item["new_name"])
        self.assertIn("LocationUnconfirmed", item["new_name"])

    def test_a_folder_with_no_event_is_not_renamed(self):
        self.folder("misc notes")
        self.assertEqual(self.names()["misc notes"]["action"], "needs-decision")

    def test_card_and_adobe_folders_stay(self):
        self.folder("DCIM/105_S1_2")
        self.folder("Adobe Premiere Pro Auto-Save", filename="")
        paths = set(self.names())
        self.assertNotIn("DCIM", paths)
        self.assertNotIn("DCIM/105_S1_2", paths)
        self.assertNotIn("Adobe Premiere Pro Auto-Save", paths)

    def test_child_repeats_the_parent_event_and_year(self):
        self.folder("Northstar 2024 Baycity/Day1", filename="talk.mp4")
        item = self.names()["Northstar 2024 Baycity/Day1"]
        self.assertEqual(item["new_name"], "Northstar_2024_Video_Day1")

    def test_mixed_media_parent_stops_at_event_year_location(self):
        self.folder("Northstar 2024 Baycity/stills", filename="face.JPG")
        self.folder("Northstar 2024 Baycity/talks", filename="talk.mp4")
        item = self.names()["Northstar 2024 Baycity"]
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity")

    def test_import_reads_lists_and_not_sentences(self):
        text = "\n".join(
            [
                "Event: Northstar, Harbor.",
                "Location: Baycity for the sample, once confirmed.",
                "ContentType: Video, Photos.",
                "EventComponent, when the folder already says it: Day1, Mainstage.",
                "Contractor or camera, when the folder already says it: CameraOne.",
            ]
        )
        rules = organize.lists_from_text(text)
        self.assertEqual(rules["events"], ["Northstar", "Harbor"])
        self.assertEqual(rules["locations"], ["Baycity"])
        self.assertEqual(rules["components"], ["Day1", "Mainstage"])
        self.assertNotIn("once", rules["locations"])

    def test_a_year_folder_is_not_treated_as_a_camera_card(self):
        self.folder("2024")
        self.folder("2024_NORTHSTAR")
        paths = self.names()
        self.assertIn("2024", paths)
        self.assertEqual(paths["2024"]["action"], "needs-decision")
        self.assertEqual(paths["2024_NORTHSTAR"]["action"], "rename")
        self.assertIn("Northstar", paths["2024_NORTHSTAR"]["new_name"])

    def test_two_events_are_not_collapsed_to_the_longer_word(self):
        self.folder("Northstar and Harbor 2024 Baycity")
        item = self.names()["Northstar and Harbor 2024 Baycity"]
        self.assertEqual(item["action"], "needs-decision")
        self.assertEqual(item["new_name"], "")

    def test_kind_word_does_not_replace_a_component(self):
        rules = dict(RULES)
        rules["components"] = ["Day1", "Mainstage", "RawFootage", "Edited"]
        self.folder("Northstar 2024 Baycity Edited Day1")
        plan = organize.build_plan(self.root, rules)
        item = {row["path"]: row for row in plan["changes"]}["Northstar 2024 Baycity Edited Day1"]
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity_Video_Edited_Day1")

    def test_a_mixed_subfolder_keeps_the_parent_untyped(self):
        day = self.folder("Northstar 2024 Baycity/Day1", filename="clip.MOV")
        (day / "face.JPG").write_bytes(b"still")
        self.folder("Northstar 2024 Baycity/Day2", filename="talk.mp4")
        item = self.names()["Northstar 2024 Baycity"]
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity")

    def test_two_folders_that_would_share_a_name_are_skipped(self):
        self.folder("Northstar 2024 Baycity/talks", filename="a.mp4")
        self.folder("Northstar 2024 Baycity/more", filename="b.mp4")
        rows = self.names()
        self.assertEqual(rows["Northstar 2024 Baycity/talks"]["action"], "needs-decision")
        self.assertEqual(rows["Northstar 2024 Baycity/more"]["action"], "needs-decision")

    def test_case_only_rename_is_skipped(self):
        self.folder("northstar_2024_baycity_video")
        item = self.names()["northstar_2024_baycity_video"]
        self.assertEqual(item["action"], "needs-decision")

    def test_a_renamed_raw_folder_is_left_alone(self):
        self.folder("Northstar 2024 Baycity footage")
        organize.apply_plan(self.root, organize.build_plan(self.root, RULES))
        again = [item for item in organize.build_plan(self.root, RULES)["changes"] if item["action"] == "rename"]
        self.assertEqual(again, [])

    def test_a_rules_file_must_be_an_object(self):
        path = self.root / "rules.json"
        path.write_text("[]")
        with self.assertRaises(SystemExit):
            organize.load_rules(path)

    def test_an_unreadable_folder_does_not_raise(self):
        locked = self.root / "locked"
        locked.mkdir()
        locked.chmod(0)
        try:
            self.assertEqual(organize.file_kinds(locked), set())
        finally:
            locked.chmod(0o700)

    def test_other_files_do_not_include_video(self):
        self.folder("Northstar 2024 Baycity footage")
        plan = organize.build_plan(self.root, RULES)
        self.assertEqual(plan["counts"]["mov"], 1)
        self.assertEqual(plan["counts"]["files"], 0)


class Apply(unittest.TestCase):
    def test_rename_keeps_a_hidden_shortcut_and_undo_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Northstar 2024 Baycity footage"
            folder.mkdir()
            (folder / "clip.MOV").write_bytes(b"frame")
            plan = organize.build_plan(root, RULES)
            organize.apply_plan(root, plan)
            new_folder = root / "Northstar_2024_Baycity_Video_RawFootage"
            shortcut = root / "Northstar 2024 Baycity footage"
            self.assertTrue(new_folder.is_dir())
            self.assertTrue(shortcut.is_symlink())
            self.assertEqual(shortcut.resolve(), new_folder.resolve())
            note = new_folder / "Northstar_2024_Baycity_Video_RawFootage_README.txt"
            drive_note = root / f"{root.name}_Drive_README.txt"
            self.assertTrue(note.is_file())
            self.assertTrue(note.read_text().startswith("Northstar_2024_Baycity_Video_RawFootage\n"))
            self.assertTrue(drive_note.is_file())
            self.assertTrue(drive_note.read_text().startswith(f"{root.name}\n"))
            self.assertEqual(organize.count_media(root)["mov"], 1)
            record = json.loads((root / organize.UNDO_NAME).read_text())
            if sys.platform == "darwin":
                hidden = getattr(os, "UF_HIDDEN", 0x8000)
                self.assertTrue(os.lstat(shortcut).st_flags & hidden)
                self.assertFalse(os.lstat(new_folder).st_flags & hidden)
            organize.undo_actions(root, record["actions"])
            self.assertTrue(folder.is_dir())
            self.assertFalse(shortcut.is_symlink())
            self.assertTrue((folder / "clip.MOV").is_file())

    def test_apply_leaves_zip_partials_and_ignores_old_shortcuts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Northstar 2024 Baycity footage"
            folder.mkdir()
            (folder / "clip.MOV").write_bytes(b"frame")
            (root / "clip.zip.partial").write_bytes(b"partial")
            organize.apply_plan(root, organize.build_plan(root, RULES))
            self.assertTrue((root / "clip.zip.partial").is_file())
            again = {item["path"]: item for item in organize.build_plan(root, RULES)["changes"]}
            self.assertNotIn("Northstar 2024 Baycity footage", again)

    def test_a_failed_shortcut_puts_the_folder_back(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Northstar 2024 Baycity footage"
            folder.mkdir()
            (folder / "clip.MOV").write_bytes(b"frame")
            plan = organize.build_plan(root, RULES)
            with mock.patch("organize.os.symlink", side_effect=OSError("no symlinks")):
                with self.assertRaises(OSError):
                    organize.apply_plan(root, plan)
            self.assertTrue(folder.is_dir())
            self.assertTrue((folder / "clip.MOV").is_file())
            self.assertFalse((root / organize.UNDO_NAME).exists())
            self.assertFalse((root / "Northstar_2024_Baycity_Video_RawFootage").exists())

    def test_apply_refuses_when_an_undo_record_is_already_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Northstar 2024 Baycity footage"
            folder.mkdir()
            (folder / "clip.MOV").write_bytes(b"frame")
            plan = organize.build_plan(root, RULES)
            (root / organize.UNDO_NAME).write_text("{}\n")
            with self.assertRaises(SystemExit):
                organize.apply_plan(root, plan)
            self.assertTrue(folder.is_dir())


class PlantedFiles(unittest.TestCase):
    """A contractor disk is not trusted: nothing on it may reach the rest of the computer."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.disk, self.outside = base / "disk", base / "outside"
        (self.disk / "Northstar 2024").mkdir(parents=True)
        (self.outside / "victim").mkdir(parents=True)
        (self.outside / "precious.txt").write_text("keep me")

    def untouched(self):
        self.assertEqual(sorted(p.name for p in self.outside.iterdir()), ["precious.txt", "victim"])
        self.assertEqual((self.outside / "precious.txt").read_text(), "keep me")

    def test_an_undo_record_cannot_leave_the_disk(self):
        good = {"parent": ".", "old": "a", "new": "b", "readme": ""}
        for bad in (dict(good, parent=str(self.outside), new="victim"), dict(good, parent="../outside", new="victim"),
                    dict(good, old="../outside/x"), dict(good, readme="../outside/precious.txt")):
            (self.disk / organize.UNDO_NAME).write_text(json.dumps({"actions": [bad], "root_readme": ""}))
            with self.assertRaises(SystemExit):
                organize.read_undo(self.disk)
        (self.disk / organize.UNDO_NAME).write_text(
            json.dumps({"actions": [], "root_readme": "../outside/precious.txt"}))
        with self.assertRaises(SystemExit):
            organize.read_undo(self.disk)
        self.untouched()

    def test_a_plan_cannot_rename_outside_the_disk(self):
        for path in (str(self.outside / "victim"), "../outside/victim"):
            plan = {"root": str(self.disk), "counts": organize.count_media(self.disk),
                    "changes": [{"path": path, "action": "rename", "new_name": "moved", "note": ""}]}
            with self.assertRaises(SystemExit):
                organize.apply_plan(self.disk, plan)
        self.untouched()

    def test_a_planted_shortcut_is_not_written_through(self):
        for name in (organize.PLAN_NAME, organize.UNDO_NAME):
            (self.disk / name).symlink_to(self.outside / "precious.txt")
            with self.assertRaises(SystemExit):
                organize.write_text_safely(self.disk / name, "gone")
        plan = organize.build_plan(self.disk, RULES)
        with self.assertRaises(SystemExit):
            organize.apply_plan(self.disk, plan)
        self.assertTrue((self.disk / "Northstar 2024").is_dir())
        self.untouched()

    def test_system_folders_are_left_alone(self):
        (self.disk / "$RECYCLE.BIN" / "Harbor 2025 old").mkdir(parents=True)
        paths = [item["path"] for item in organize.build_plan(self.disk, RULES)["changes"]]
        self.assertEqual(paths, ["Northstar 2024"])


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.disk = Path(tmp.name).resolve() / "disk"
        self.old = self.disk / "Northstar 2024"
        self.old.mkdir(parents=True)

    def apply(self):
        organize.apply_plan(self.disk, organize.build_plan(self.disk, RULES))
        return next(p for p in self.disk.iterdir() if p.is_dir() and not p.is_symlink())

    def test_the_disk_itself_is_never_renamed(self):
        plan = {"root": str(self.disk), "counts": organize.count_media(self.disk),
                "changes": [{"path": ".", "action": "rename", "new_name": "moved", "note": ""}]}
        with self.assertRaises(SystemExit):
            organize.apply_plan(self.disk, plan)
        self.assertTrue(self.disk.is_dir())

    def test_writing_does_not_empty_a_file_shared_by_another_name(self):
        keep = self.disk / "keep.txt"
        keep.write_text("keep me")
        os.link(keep, self.disk / organize.PLAN_NAME)
        organize.write_text_safely(self.disk / organize.PLAN_NAME, "new")
        self.assertEqual(keep.read_text(), "keep me")

    def test_an_interrupted_apply_is_put_back(self):
        with mock.patch.object(organize.os, "symlink", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.apply()
        self.assertTrue(self.old.is_dir() and not self.old.is_symlink())
        self.assertFalse((self.disk / organize.UNDO_NAME).exists())

    def test_a_replaced_note_survives_undo(self):
        new = self.apply()
        note = new / organize.folder_note_name(new.name)
        note.write_text("my own notes")
        self.assertEqual(organize.undo(self.disk), [])
        self.assertEqual((self.old / note.name).read_text(), "my own notes")

    def test_the_record_stays_while_something_is_in_the_way(self):
        new = self.apply()
        self.old.unlink()
        self.old.mkdir()
        self.assertEqual(len(organize.undo(self.disk)), 1)
        self.assertTrue(new.is_dir() and (self.disk / organize.UNDO_NAME).is_file())
        self.old.rmdir()
        self.assertEqual(organize.undo(self.disk), [])
        self.assertTrue(self.old.is_dir())

    def test_a_taken_name_is_skipped_not_attempted(self):
        (self.disk / "Northstar_2024_LocationUnconfirmed").write_text("a file")
        changes = organize.build_plan(self.disk, RULES)["changes"]
        self.assertEqual([item["action"] for item in changes], ["needs-decision"])

    def test_children_wait_until_their_parent_is_back(self):
        (self.old / "Day1").mkdir()
        new = self.apply()
        child = next(p.name for p in new.iterdir() if p.is_dir() and not p.is_symlink())
        self.old.unlink()
        (self.old / child).mkdir(parents=True)  # somebody else's folder with the child's new name
        self.assertEqual(len(organize.undo(self.disk)), 2)
        self.assertTrue((self.old / child).is_dir() and (new / child).is_dir())
        self.assertFalse((self.old / "Day1").exists())

    def test_another_folder_with_the_same_name_needs_a_new_plan(self):
        plan = organize.build_plan(self.disk, RULES)
        self.old.rename(self.disk.parent / "aside")
        self.old.mkdir()
        with self.assertRaises(SystemExit):
            organize.apply_plan(self.disk, plan)
        self.assertTrue(self.old.is_dir())

    def test_a_note_with_added_lines_survives_undo(self):
        new = self.apply()
        note = new / organize.folder_note_name(new.name)
        note.write_text(note.read_text() + "call the editor\n")
        organize.undo(self.disk)
        self.assertIn("call the editor", (self.old / note.name).read_text())

    def test_rules_must_hold_only_words(self):
        path = self.disk / "rules.json"
        path.write_text(json.dumps(dict(RULES, events=[1])))
        with self.assertRaises(SystemExit):
            organize.load_rules(path)


if __name__ == "__main__":
    unittest.main()
