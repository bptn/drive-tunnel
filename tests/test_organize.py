"""The organizer plans renames and can put them back. No network and no real names."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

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
            organize.undo_actions(root, record["actions"])
            self.assertTrue(folder.is_dir())
            self.assertFalse(shortcut.is_symlink())
            self.assertTrue((folder / "clip.MOV").is_file())


if __name__ == "__main__":
    unittest.main()
