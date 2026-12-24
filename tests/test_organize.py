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


def setUpModule():
    """Undo records go to a throwaway folder, never to the real app folder."""
    tmp = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(tmp.cleanup)
    patch = mock.patch.object(organize, "UNDO_DIR", Path(tmp.name) / "undo")
    patch.start()
    unittest.addModuleCleanup(patch.stop)


def plant(record: dict) -> None:
    organize.UNDO_DIR.mkdir(parents=True, exist_ok=True)
    (organize.UNDO_DIR / "planted.json").write_text(json.dumps(record))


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
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity_Video_Day1")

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
        self.folder("Northstar 2024 Baycity/talks day", filename="a.mp4")
        self.folder("Northstar 2024 Baycity/talks_day", filename="b.mp4")
        rows = self.names()
        self.assertEqual(rows["Northstar 2024 Baycity/talks day"]["action"], "needs-decision")
        self.assertEqual(rows["Northstar 2024 Baycity/talks_day"]["action"], "needs-decision")

    def test_words_the_lists_do_not_cover_stay_in_the_name(self):
        self.folder("Northstar 2024 Baycity/00_Opening remarks", filename="a.mp4")
        self.folder("Northstar_2024_Baycity_Video_RawFootage_UPLOADED-TO-DRIVE")
        rows = self.names()
        self.assertEqual(rows["Northstar 2024 Baycity/00_Opening remarks"]["new_name"],
                         "Northstar_2024_Baycity_Video_Opening_remarks")
        self.assertEqual(rows["Northstar_2024_Baycity_Video_RawFootage_UPLOADED-TO-DRIVE"]["action"], "keep")

    def test_card_copies_and_ingest_records_are_left_alone(self):
        for inner in ("zz_IngestRecords/TransferLogs", "Panasonic_PRIVATE/PANA_GRP", "Transfer Logs"):
            self.folder(f"Northstar 2024 Baycity/{inner}", filename="log.txt")
        self.folder("Northstar 2024 Private Dinner")
        paths = set(self.names())
        self.assertEqual(paths, {"Northstar 2024 Baycity", "Northstar 2024 Private Dinner"})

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
            self.assertFalse(organize.file_kinds(locked))
        finally:
            locked.chmod(0o700)

    def test_other_files_do_not_include_video(self):
        self.folder("Northstar 2024 Baycity footage")
        plan = organize.build_plan(self.root, RULES)
        self.assertEqual(plan["counts"]["mov"], 1)
        self.assertEqual(plan["counts"]["files"], 0)


    def test_camera_raw_photos_and_video_are_recognized(self):
        for number, (filename, kind) in enumerate({"a.CR3": "Photos", "a.arw": "Photos", "a.NEF": "Photos",
                "a.dng": "Photos", "a.braw": "Video", "a.R3D": "Video", "a.mts": "Video", "a.avi": "Video",
                "a.m4a": "Audio"}.items()):
            folder = self.folder(f"Northstar 2024 Baycity/pics {number}", filename)
            self.assertEqual(organize.file_kinds(folder), {kind: 1}, filename)
            self.assertIn(f"_{kind}_", self.names()[f"Northstar 2024 Baycity/{folder.name}"]["new_name"])

    def test_every_kind_of_media_is_counted_before_and_after(self):
        folder = self.folder("Northstar 2024 Baycity", "a.CR3")
        (folder / "a.xmp").touch()
        plan = organize.build_plan(self.root, RULES)
        self.assertEqual((plan["counts"]["photos"], plan["counts"]["files"]), (1, 1))
        self.assertIn("1 photos, 0 sound files, 1 other files.", organize.render(plan))
        (folder / "a.CR3").rename(folder / "a.braw")
        with self.assertRaisesRegex(SystemExit, "changed after the plan"):
            organize.apply_plan(self.root, plan)
        self.assertTrue(folder.is_dir())
        old = dict(plan, counts={"mov": 0, "mxf": 0, "mp4": 0, "files": 2})
        with self.assertRaisesRegex(SystemExit, "Run plan again"):
            organize.render(old)

    def test_red_and_avchd_card_folders_stay(self):
        self.folder("Northstar 2024 Baycity/A001_0101AB.RDM/A001_C001_0101AB.RDC", "A001_C001.R3D")
        self.folder("Northstar 2024 Baycity/AVCHD/BDMV/STREAM", "00001.MTS")
        self.folder("Northstar 2024 Baycity/a002.rdm", "A002.R3D")
        self.folder("Northstar 2024 Baycity/day/avchd", "00002.MTS")
        self.assertEqual(list(self.names()), ["Northstar 2024 Baycity", "Northstar 2024 Baycity/day"])


    def test_city_day_and_stage_come_from_the_folders_above(self):
        for path in ("Northstar 2024 Baycity/Day 1/Mainstage/A", "Northstar 2024 Baycity/Day 1/Harbor 2025/B",
                     "Northstar 2024 Baycity/Mainstage/Lounge/C"):
            self.folder(path)
        self.folder("Northstar Baycity/Day 1/Harbor 2025")
        self.folder("Northstar Baycity/2025/D")
        rules = dict(RULES, components=["Day1", "Mainstage", "Lounge", "Interviews"])
        rows = {item["path"]: item["new_name"] for item in organize.build_plan(self.root, rules)["changes"]}
        self.assertEqual(rows["Northstar 2024 Baycity/Day 1/Mainstage/A"], "Northstar_2024_Baycity_Video_Day1_Mainstage_A")
        self.assertEqual(rows["Northstar 2024 Baycity/Day 1/Harbor 2025/B"], "Harbor_2025_Video_B")
        self.assertEqual(rows["Northstar 2024 Baycity/Day 1/Harbor 2025"], "Harbor_2025_Video")
        self.assertEqual(rows["Northstar Baycity/Day 1/Harbor 2025"], "Harbor_2025_Video")
        self.folder("Northstar 2024 Baycity/Harbor/E")
        self.folder("2024/Northstar talks")
        rows.update({item["path"]: item["new_name"] for item in organize.build_plan(self.root, rules)["changes"]})
        self.assertEqual(rows["Northstar 2024 Baycity/Harbor"], "Harbor_YearUnconfirmed_Video")
        self.assertEqual(rows["Northstar 2024 Baycity/Harbor/E"], "Harbor_YearUnconfirmed_Video_E")
        self.assertEqual(rows["2024/Northstar talks"], "Northstar_2024_Video_talks")
        self.assertEqual(rows["Northstar Baycity/2025/D"], "Northstar_2025_Baycity_Video_D")
        self.assertEqual(rows["Northstar 2024 Baycity/Mainstage/Lounge/C"], "Northstar_2024_Baycity_Video_Lounge_C")

    def test_the_subject_and_camera_team_come_from_above_unless_the_folder_says_its_own(self):
        base = "Northstar 2024 Baycity/"
        for path in ("Interviews/Camera One/A", "Interviews/Broll", "Interviews/Harbor 2025", "Interviews Broll/C"):
            self.folder(base + path)
        rules = dict(RULES, components=["Interviews", "Broll"])
        rows = {item["path"][len(base):]: item["new_name"] for item in organize.build_plan(self.root, rules)["changes"]}
        start = "Northstar_2024_Baycity_Video"
        self.assertEqual(rows["Interviews/Camera One/A"], start + "_Interviews_CameraOne_A")
        self.assertEqual(rows["Interviews/Broll"], start + "_Broll")
        self.assertEqual(rows["Interviews/Harbor 2025"], "Harbor_2025_Video")
        self.assertEqual(rows["Interviews Broll/C"], start + "_C")

    def test_days_and_stages_are_read_however_they_are_spaced(self):
        for name in ("Day 02", "Day02", "DAY_2", "day two"):
            self.assertEqual(organize.boundary_matches(name, ["Day2"]), ["Day2"], name)
        self.assertEqual(organize.boundary_matches("Day 12", ["Day1", "Day2"]), [])
        self.assertEqual(organize.boundary_matches("Main Stage", ["Mainstage"]), ["Mainstage"])

    def test_a_stage_is_a_word_not_part_of_one(self):
        self.assertTrue(all(map(organize.is_place, ("Mainstage", "Lounges", "Executive Circle", "MainHall", "Ballroom"))))
        self.assertFalse(any(map(organize.is_place, ("Challenge", "Mushroom", "Interviews"))))

    def test_an_event_that_ends_in_digits_is_not_a_year(self):
        rules = dict(RULES, events=["Harbor", "Harbor25"])
        self.assertEqual(organize.spelled("Harbor25 2024", rules)[0], "Harbor25 2024")
        self.assertEqual(organize.spelled("Harbor24", rules)[0], "Harbor 2024")

    def test_filler_goes_only_when_there_is_a_subject_and_numbers_keep_folders_apart(self):
        base = "Northstar 2024 Baycity/"
        rules = dict(RULES, components=["Interviews"])
        for name in ("Untitled folder 3", "misc stuff", "New ideas"):
            self.folder(f"{base}plain/{name}")
            self.folder(f"{base}{name} interviews")
        for name in ("one/interviews folder 1", "one/interviews folder 2", "two/interviews misc", "two/interviews stuff"):
            self.folder(base + name)
        def plan():
            return {item["path"]: item for item in organize.build_plan(self.root, rules)["changes"]}
        rows = {path.removeprefix(base) if hasattr(path, "removeprefix") else path[len(base):]: item["new_name"]
                for path, item in plan().items()}
        start = "Northstar_2024_Baycity_Video_"
        self.assertEqual(rows["plain/Untitled folder 3"], start + "Untitled_folder_3")
        self.assertEqual(rows["New ideas interviews"], start + "Interviews_New_ideas")
        self.assertEqual({rows["Untitled folder 3 interviews"], rows["misc stuff interviews"]},
                         {start + "Interviews_3", start + "Interviews_misc_stuff"})
        self.assertEqual({rows["one/interviews folder 1"], rows["one/interviews folder 2"]},
                         {start + "Interviews_1", start + "Interviews_2"})
        self.assertEqual({rows["two/interviews misc"], rows["two/interviews stuff"]},
                         {start + "Interviews_misc", start + "Interviews_stuff"})
        self.assertFalse(any("fuller" in item for item in plan().values()))


class TopDown(unittest.TestCase):
    setUp, folder = Plan.setUp, Plan.folder
    rules = dict(RULES, events=["Northstar", "Harbor", "Star_Gala"], locations=["Baycity", "Lakeside"],
                 components=["Day1", "Mainstage", "Panel Discussions", "Lounges"])

    def names(self):
        return {item["path"]: item for item in organize.build_plan(self.root, self.rules)["changes"]}

    def test_a_skipped_parent_still_hands_down_its_event_and_year(self):
        self.folder("Northstar 2024/Harbor 2025 Baycity Lakeside/Day1", filename="a.mp4")
        rows = self.names()
        self.assertEqual(rows["Northstar 2024/Harbor 2025 Baycity Lakeside"]["action"], "needs-decision")
        self.assertEqual(rows["Northstar 2024/Harbor 2025 Baycity Lakeside/Day1"]["new_name"],
                         "Harbor_2025_Video_Day1")

    def test_an_event_with_an_underscore_reaches_subfolders(self):
        self.folder("Star_Gala 2025/Day1", filename="a.mp4")
        self.assertEqual(self.names()["Star_Gala 2025/Day1"]["new_name"], "Star_Gala_2025_Video_Day1")

    def test_a_year_on_a_folder_with_no_event_reaches_subfolders(self):
        self.folder("2024/Northstar talks", filename="a.mp4")
        self.assertEqual(self.names()["2024/Northstar talks"]["new_name"], "Northstar_2024_Video_talks")

    def test_two_word_terms_and_several_components_are_kept(self):
        self.folder("Northstar 2024 Baycity/panel_discussions Lounges Day1", filename="a.mp4")
        item = self.names()["Northstar 2024 Baycity/panel_discussions Lounges Day1"]
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity_Video_PanelDiscussions_Lounges_Day1")

    def test_camera_card_video_makes_a_folder_mixed(self):
        folder = self.folder("Northstar 2024 Baycity raw Day1", filename="face.JPG")
        (folder / "DCIM").mkdir()
        (folder / "DCIM" / "a.mp4").write_bytes(b"frame")
        self.assertEqual(self.names()["Northstar 2024 Baycity raw Day1"]["new_name"], "Northstar_2024_Baycity")

    def test_planning_again_changes_nothing(self):
        self.folder("Northstar 2024 Baycity/Day1 raw footage", filename="a.mp4")
        self.folder("Northstar 2024 Baycity/panel discussions", filename="b.jpg")
        self.folder("Star_Gala sizzle Lakeside", filename="c.mov")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.rules))
        again = [item for item in self.names().values() if item["action"] == "rename"]
        self.assertEqual(again, [])

    def test_two_content_words_on_one_folder_are_both_kept_or_stop_at_the_place(self):
        self.folder("Northstar 2024 Baycity Video Photos")
        self.folder("Northstar 2024 Lakeside/Video Photos", filename="a.mp4")
        rows = self.names()
        self.assertEqual(rows["Northstar 2024 Baycity Video Photos"]["new_name"], "Northstar_2024_Baycity")
        self.assertEqual(rows["Northstar 2024 Lakeside/Video Photos"]["new_name"], "Northstar_2024_Lakeside_Video_Photos")

    def test_a_line_break_in_a_name_cannot_add_a_row_to_the_preview(self):
        self.folder("Northstar 2024\nrename  a  ->  b")
        rows = organize.render(organize.build_plan(self.root, self.rules)).splitlines()
        self.assertEqual(sum(row.startswith("rename  ") for row in rows), 1)

    def test_search_words_are_imported_and_joined(self):
        rules = organize.lists_from_text(
            "Event: Northstar.\nContentType: Video, PromotionalAssets.\nEventComponent, if written: Day1.\n"
            "Useful search words, when they are already on the folder: Opening Night, Lounges, Promotional Assets.")
        self.assertEqual(rules["components"], ["Day1", "Opening Night", "Lounges"])
        self.folder("Northstar 2024/opening night", filename="a.mp4")
        rows = {item["path"]: item for item in organize.build_plan(self.root, rules)["changes"]}
        self.assertEqual(rows["Northstar 2024/opening night"]["new_name"], "Northstar_2024_Video_OpeningNight")

    def test_a_city_not_in_the_list_keeps_its_place(self):
        self.folder("Northstar_2024_Farville_RawFootage")
        self.folder("Northstar_2024_Oldtown", filename="a.txt")
        self.folder("Northstar_2024_talks_notes", filename="a.txt")
        self.folder("Northstar_2024_Lunch_Recap")
        rows = self.names()
        self.assertEqual(rows["Northstar_2024_Farville_RawFootage"]["new_name"],
                         "Northstar_2024_Farville_Video_RawFootage")
        self.assertEqual(rows["Northstar_2024_Oldtown"]["action"], "keep")
        for unclear in ("Northstar_2024_talks_notes", "Northstar_2024_Lunch_Recap"):
            self.assertIn("LocationUnconfirmed", rows[unclear]["new_name"])

    def plan(self, root):
        return {item["path"]: item for item in organize.build_plan(root, self.rules)["changes"]}

    def test_an_event_folder_chosen_directly_hands_down_its_event_and_year(self):
        self.folder("Northstar 2024 Baycity/Day1 footage/stills", filename="a.jpg")
        event = self.root / "Northstar 2024 Baycity"
        rows = self.plan(event)
        self.assertEqual(rows["Day1 footage"]["new_name"], "Northstar_2024_Baycity_Photos_RawFootage_Day1")
        self.assertEqual(rows["Day1 footage/stills"]["new_name"], "Northstar_2024_Baycity_Photos_Day1_stills")
        # the same names come out from further up or further down
        self.assertEqual(self.names()["Northstar 2024 Baycity/Day1 footage"]["new_name"], rows["Day1 footage"]["new_name"])
        self.assertEqual(self.plan(event / "Day1 footage")["stills"]["new_name"], rows["Day1 footage/stills"]["new_name"])

    def test_an_event_folder_chosen_directly_can_be_renamed_and_undone(self):
        self.folder("Northstar 2024 Baycity/Day1", filename="a.mp4")
        event = self.root / "Northstar 2024 Baycity"
        organize.apply_plan(event, organize.build_plan(event, self.rules))
        self.assertTrue((event / "Northstar_2024_Baycity_Video_Day1").is_dir())
        self.assertEqual([path.name for path in event.glob("*_Drive_README.txt")], [])
        self.assertEqual(organize.undo(event), [])
        self.assertEqual([path.name for path in event.iterdir() if not path.name.startswith("._")], ["Day1"])

    def test_a_folder_with_only_an_event_word_names_nothing_below_it(self):
        self.folder("NORTHSTAR_EVENTS/misc", filename="a.mp4")
        self.assertEqual(self.plan(self.root / "NORTHSTAR_EVENTS")["misc"]["action"], "needs-decision")

    def test_a_drive_name_is_never_used(self):
        self.assertEqual(organize.event_above(Path("/Volumes/Northstar 2024"), self.rules), {})
        self.assertEqual(organize.event_above(Path("/Volumes/Northstar 2024/Harbor 2025"), self.rules)["event"], "Harbor")

    def test_a_folder_inside_a_numbered_card_cannot_be_planned(self):
        (self.root / "105_S1_2" / "plain").mkdir(parents=True)
        with self.assertRaises(SystemExit):
            organize.build_plan(self.root / "105_S1_2" / "plain", self.rules)

    def test_a_card_or_log_folder_cannot_be_planned_on_its_own(self):
        for inner in ("DCIM", "DCIM/105_S1_2", "Panasonic_PRIVATE/PANA_GRP", "TransferLogs"):
            (self.root / inner).mkdir(parents=True, exist_ok=True)
            with self.assertRaises(SystemExit):
                organize.build_plan(self.root / inner, self.rules)

    def test_every_city_is_imported(self):
        rules = organize.lists_from_text("Location: Baycity, Lakeside.\nEvent: Northstar.")
        self.assertEqual(rules["locations"], ["Baycity", "Lakeside"])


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
            drive_note = root / organize.drive_note_name(root)
            self.assertTrue(note.is_file())
            self.assertTrue(note.read_text().startswith("Northstar_2024_Baycity_Video_RawFootage\n"))
            self.assertTrue(drive_note.is_file())
            self.assertTrue(drive_note.read_text().startswith(f"{root.name}\n"))
            self.assertEqual(organize.count_media(root)["mov"], 1)
            record = organize.find_undo(root)[1]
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
            self.assertIsNone(organize.find_undo(root)[1])
            self.assertFalse((root / "Northstar_2024_Baycity_Video_RawFootage").exists())

    def test_apply_refuses_while_an_earlier_round_is_unfinished(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "Northstar 2024 Baycity footage"
            folder.mkdir()
            (folder / "clip.MOV").write_bytes(b"frame")
            organize.apply_plan(root, organize.build_plan(root, RULES))
            folder = next(p for p in root.iterdir() if p.is_dir() and not p.is_symlink())
            (root / "Harbor 2024 Baycity footage").mkdir()
            path, record = organize.find_undo(root)
            path.write_text(json.dumps(dict(record, unfinished=True)))
            plan = organize.build_plan(root, RULES)
            with self.assertRaisesRegex(SystemExit, "did not finish"):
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
        self.assertEqual(sorted(p.name for p in self.outside.iterdir() if not p.name.startswith("._")), ["precious.txt", "victim"])
        self.assertEqual((self.outside / "precious.txt").read_text(), "keep me")

    def entry(self, **changes):
        folder = self.disk / "Northstar 2024"
        entry = {"parent": ".", "old": "was", "new": folder.name, "readme": "", "identity": organize.identity(folder)}
        return dict(entry, **changes)

    def test_an_undo_record_cannot_leave_the_disk(self):
        for bad in (self.entry(parent=str(self.outside)), self.entry(parent="../outside"),
                    self.entry(old="../outside/x"), self.entry(readme="../outside/precious.txt")):
            plant({"actions": [self.entry(), bad], "root_readme": ""})
            with self.assertRaises(SystemExit):
                organize.read_undo(self.disk)
        plant({"actions": [self.entry()], "root_readme": "../outside/precious.txt"})
        with self.assertRaises(SystemExit):
            organize.read_undo(self.disk)
        (organize.UNDO_DIR / "planted.json").unlink()
        self.untouched()

    def test_an_undo_record_on_the_disk_is_ignored(self):
        (self.disk / organize.UNDO_NAME).write_text(json.dumps({"actions": [self.entry()], "root_readme": ""}))
        with self.assertRaises(SystemExit):
            organize.undo(self.disk)
        self.assertTrue((self.disk / "Northstar 2024").is_dir())

    def test_a_restored_parent_cannot_lead_off_the_disk(self):
        folder = self.disk / "Northstar 2024"
        (folder / "link").symlink_to(self.outside)
        (self.outside / "moved").mkdir()
        inner = {"parent": "was/link", "old": "victim2", "new": "moved", "readme": "",
                 "identity": organize.identity(self.outside / "moved")}
        record = self.disk.parent / "record.json"
        blocked = organize.finish_undo(self.disk, record, [self.entry(), inner], "")
        self.assertEqual(blocked, [inner])
        self.assertTrue((self.outside / "moved").is_dir())
        self.assertFalse((self.outside / "victim2").exists())

    def test_a_plan_cannot_rename_outside_the_disk(self):
        for path in (str(self.outside / "victim"), "../outside/victim"):
            plan = {"root": str(self.disk), "counts": organize.count_media(self.disk),
                    "changes": [{"path": path, "action": "rename", "new_name": "moved", "note": ""}]}
            with self.assertRaises(SystemExit):
                organize.apply_plan(self.disk, plan)
        self.untouched()

    def test_a_planted_shortcut_is_not_written_through(self):
        (self.disk / organize.PLAN_NAME).symlink_to(self.outside / "precious.txt")
        with self.assertRaises(SystemExit):
            organize.write_text_safely(self.disk / organize.PLAN_NAME, "gone")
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
        self.assertTrue(new.is_dir() and organize.find_undo(self.disk)[1])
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

    def test_undo_does_not_move_another_folder_with_the_new_name(self):
        (self.disk / "Harbor 2025").mkdir()
        organize.apply_plan(self.disk, organize.build_plan(self.disk, RULES))
        new = self.disk / "Northstar_2024_LocationUnconfirmed"
        new.rename(self.disk.parent / "aside")
        new.mkdir()
        self.assertEqual(len(organize.undo(self.disk)), 1)
        self.assertTrue(new.is_dir() and self.old.is_symlink())

    def test_the_record_is_found_after_the_disk_is_renamed(self):
        self.apply()
        moved = self.disk.parent / "other name"
        self.disk.rename(moved)
        self.assertEqual(organize.undo(moved), [])
        self.assertTrue((moved / "Northstar 2024").is_dir())

    def test_a_folder_swapped_during_apply_is_not_moved(self):
        (self.disk / "Harbor 2025").mkdir()
        plan = organize.build_plan(self.disk, RULES)
        later = self.disk / [item["path"] for item in plan["changes"]][-1]
        real = os.symlink

        def swap(target, link, *args, **kwargs):
            real(target, link, *args, **kwargs)
            if later.is_dir() and not later.is_symlink() and not (self.disk.parent / "aside").exists():
                later.rename(self.disk.parent / "aside")
                later.mkdir()

        with mock.patch.object(organize.os, "symlink", side_effect=swap):
            with self.assertRaises(SystemExit):
                organize.apply_plan(self.disk, plan)
        self.assertTrue(later.is_dir() and not later.is_symlink())
        self.assertEqual(len([p for p in self.disk.iterdir() if p.is_dir()]), 2)

    def test_a_folder_that_cannot_move_back_keeps_its_shortcut(self):
        new = self.apply()
        with mock.patch.object(organize.Path, "rename", side_effect=PermissionError("locked")):
            self.assertEqual(len(organize.undo(self.disk)), 1)
        self.assertTrue(self.old.is_symlink() and new.is_dir())
        self.assertEqual(organize.undo(self.disk), [])

    def test_rules_must_hold_only_words(self):
        path = self.disk / "rules.json"
        path.write_text(json.dumps(dict(RULES, events=[1])))
        with self.assertRaises(SystemExit):
            organize.load_rules(path)


class FullNames(unittest.TestCase):
    """Names on a drive with several years of one event, and the two moves."""

    setUp, folder = Plan.setUp, Plan.folder

    RULES = dict(RULES, events=["Northstar", "Harbor", "Harbor Gala"], components=["Day1", "Day2", "Logos", "Music"],
                 written_as={"Harbor Gala": "Harbor\u00ae_Gala"},
                 confirmed=[["Northstar 2024", "Baycity"], ["Harbor Gala 2026", "Baycity"]])

    def plan(self):
        return {item["path"]: item for item in organize.build_plan(self.root, self.RULES)["changes"]}

    def new(self, path):
        return self.plan()[path]["new_name"]

    def test_a_confirmed_city_and_spelling_are_used_only_for_that_event_and_year(self):
        for name in ("NORTHSTAR 2024", "Northstar 2023", "HARBOR GALA 2026"):
            self.folder(name + "/Footage")
            self.folder(name + "/Music", "song.wav")
        self.assertEqual(self.new("NORTHSTAR 2024"), "Northstar_2024_Baycity")
        self.assertEqual(self.new("Northstar 2023"), "Northstar_2023_LocationUnconfirmed")
        self.assertEqual(self.new("HARBOR GALA 2026"), "Harbor\u00ae_Gala_2026_Baycity")
        self.assertEqual(self.new("HARBOR GALA 2026/Footage"), "Harbor\u00ae_Gala_2026_Baycity_Video_RawFootage")

    def test_a_written_city_wins_over_the_confirmed_one(self):
        self.folder("Northstar_2024_Farville_Video")
        self.assertIn("_Farville", self.new("Northstar_2024_Farville_Video"))

    def test_days_cards_and_dates_stay_apart(self):
        for name in ("DAY 1 Card 1", "Day two Card 2", "DAY 1 - 11-06-2024"):
            self.folder("Northstar 2024/Footage/" + name)
        base = "Northstar 2024/Footage/"
        self.assertEqual(self.new(base + "DAY 1 Card 1"), "Northstar_2024_Baycity_Video_RawFootage_Day1_Card_1")
        self.assertEqual(self.new(base + "Day two Card 2"), "Northstar_2024_Baycity_Video_RawFootage_Day2_Card_2")
        self.assertEqual(self.new(base + "DAY 1 - 11-06-2024"), "Northstar_2024_Baycity_Video_RawFootage_Day1_11-06-2024")

    def test_a_few_stills_do_not_change_what_a_subfolder_is(self):
        path = self.folder("Northstar 2024/Interviews", None)
        for number in range(9):
            (path / f"{number}.mov").write_bytes(b"x")
        (path / "still.jpg").write_bytes(b"x")
        self.assertEqual(self.new("Northstar 2024/Interviews"), "Northstar_2024_Baycity_Video_Interviews")

    def test_camera_numbers_and_template_insides_are_left_alone(self):
        self.folder("Northstar 2024/Footage/09034919")
        self.folder("Northstar 2024/Title templates/Footage")
        plan = self.plan()
        for path in ("Northstar 2024/Footage/09034919", "Northstar 2024/Title templates/Footage"):
            self.assertNotEqual(plan.get(path, {}).get("action"), "rename")
        self.assertEqual(plan["Northstar 2024/Title templates"]["action"], "rename")

    def test_the_two_moves_and_undo(self):
        self.folder("MISC/Logos", "mark.png")
        self.folder("MISC/Sound Effects", "hit.wav")
        (self.root / "MISC/DiskSpeedTestTemp1").write_bytes(b"speed")
        before = sorted(str(path) for path in self.root.rglob("*"))
        home = self.root / organize.SHARED_HOME
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        self.assertEqual((home / "Shared_PromotionalAssets_Logos/mark.png").read_bytes(), b"frame")
        self.assertEqual((self.root / "MISC/Sound Effects/hit.wav").read_bytes(), b"frame")  # through the shortcut
        self.assertEqual((self.root / organize.NOT_MEDIA / "DiskSpeedTestTemp1").read_bytes(), b"speed")
        self.assertFalse([i for i in self.plan().values() if i["action"] == "rename"])
        self.assertEqual(organize.undo(self.root), [])
        self.assertEqual(sorted(str(path) for path in self.root.rglob("*")), before)

    def test_undo_keeps_an_added_folder_that_holds_something_new(self):
        self.folder("MISC/Logos", "mark.png")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        mine = self.root / organize.SHARED_HOME / "mine.txt"
        mine.write_text("keep")
        organize.undo(self.root)
        self.assertEqual(mine.read_text(), "keep")
        self.assertTrue((self.root / "MISC/Logos/mark.png").is_file())

    def test_a_plan_cannot_move_somewhere_else(self):
        self.folder("MISC/Logos", "mark.png")
        plan = organize.build_plan(self.root, self.RULES)
        for item in plan["changes"]:
            if item.get("to"):
                item["to"] = "../" + item["new_name"]
        with self.assertRaises(SystemExit):
            organize.apply_plan(self.root, plan)

    def test_two_shared_folders_with_one_destination_are_not_merged(self):
        self.folder("One/Logos", "a.png")
        self.folder("Two/Logos", "b.png")
        self.assertNotIn("rename", [self.plan()[name]["action"] for name in ("One/Logos", "Two/Logos")])

    def test_names_this_tool_writes_are_read_back(self):
        rules = json.loads(json.dumps(dict(self.RULES, written_as={"Harbor Gala": "Gala"},
                                           confirmed=[["Northstar 2024", "New Town"]])))
        organize.complete(rules)
        self.assertTrue(organize.is_event_folder("Gala_2026_Baycity", rules))
        self.folder("Northstar 2024 Interviews")
        self.folder("HARBOR GALA 2026 Baycity")
        organize.apply_plan(self.root, organize.build_plan(self.root, rules))
        self.assertTrue((self.root / "Gala_2026_Baycity_Video").is_dir() or (self.root / "Gala_2026_Baycity").is_dir())
        self.assertFalse([i for i in organize.build_plan(self.root, rules)["changes"] if i["action"] == "rename"])

    def test_only_a_speed_test_is_a_speed_test(self):
        (self.root / "Disk Speed Testimonial.mov").write_bytes(b"x")
        (self.root / "DiskSpeedTest.mov").write_bytes(b"x")
        (self.root / "Disk Speed Test 2.tmp").write_bytes(b"x")
        self.assertEqual(list(self.plan()), ["Disk Speed Test 2.tmp"])

    def test_a_folder_with_a_link_leading_out_is_not_moved(self):
        self.folder("MISC/Logos", "mark.png")
        os.symlink("../other.png", self.root / "MISC/Logos/link.png")
        self.assertEqual(self.plan()["MISC/Logos"]["action"], "needs-decision")

    def test_a_move_never_lands_on_something_already_there(self):
        self.folder("MISC/Logos", "mark.png")
        (self.root / organize.SHARED_HOME).mkdir()
        mine = self.root / organize.SHARED_HOME / "Shared_PromotionalAssets_Logos"
        before = organize.build_plan(self.root, self.RULES)
        os.symlink("../MISC/Logos", mine)
        self.assertEqual(self.plan()["MISC/Logos"]["action"], "needs-decision")
        with self.assertRaises(SystemExit):
            organize.apply_plan(self.root, before)
        self.assertTrue(mine.is_symlink())

    def test_undo_leaves_a_folder_that_replaced_the_added_one(self):
        self.folder("MISC/Logos", "mark.png")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        home = self.root / organize.SHARED_HOME
        home.rename(self.root / "aside")
        home.mkdir()
        (self.root / "aside/Shared_PromotionalAssets_Logos").rename(home / "Shared_PromotionalAssets_Logos")
        self.assertEqual(organize.undo(self.root), [])
        self.assertTrue(home.is_dir())

    def test_a_retried_undo_still_removes_the_added_folder(self):
        for number in (1, 2):
            (self.root / f"DiskSpeedTest{number}").write_bytes(b"x")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        for number in (1, 2):  # whichever of them made the folder
            (self.root / f"DiskSpeedTest{number}").write_bytes(b"in the way")
            organize.undo(self.root)
            (self.root / f"DiskSpeedTest{number}").unlink()
            self.assertEqual(organize.undo(self.root), [])
            self.assertFalse((self.root / organize.NOT_MEDIA).exists())
            if number == 1:
                organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))

    def test_shared_folders_from_an_earlier_version_are_gathered(self):
        self.folder("Shared_Audio_Music", "song.wav")
        self.assertEqual(self.plan()["Shared_Audio_Music"]["to"], f"{organize.SHARED_HOME}/Shared_Audio_Music")

    def test_choosing_the_shared_folder_itself_moves_nothing(self):
        self.folder(f"{organize.SHARED_HOME}/Shared_Audio_Music", "song.wav")
        plan = organize.build_plan(self.root / organize.SHARED_HOME, self.RULES)
        self.assertEqual([item["action"] for item in plan["changes"]], ["keep"])

    def test_template_samples_do_not_name_the_parent(self):
        path = self.folder("Northstar 2024/Stills", "still.jpg")
        (path / "Title templates").mkdir()
        for number in range(9):
            (path / "Title templates" / f"{number}.mov").write_bytes(b"x")
        self.assertEqual(self.new("Northstar 2024/Stills"), "Northstar_2024_Baycity_Photos_Stills")

    def test_moves_are_counted_apart_from_renames(self):
        self.assertEqual(organize.counted([{}, {}, {"to": "x"}], "rename", "move"), "rename 2 folders and move 1 item")

    def test_a_slip_in_a_word_is_corrected_and_shown(self):
        self.folder("NORTSHTAR 2024/Atendees 2pm")
        plan = self.plan()
        self.assertEqual(plan["NORTSHTAR 2024"]["new_name"], "Northstar_2024_Baycity")
        item = plan["NORTSHTAR 2024/Atendees 2pm"]
        self.assertEqual(item["new_name"], "Northstar_2024_Baycity_Video_Attendees_2pm")
        self.assertIn("Atendees becomes Attendees", item["note"])
        self.assertIn("Atendees becomes Attendees", organize.render(organize.build_plan(self.root, self.RULES)))

    def test_a_letter_out_of_place_is_a_slip(self):
        self.assertEqual(organize.spelled("Habror", self.RULES)[0], "Harbor")  # neighbors
        self.assertEqual(organize.spelled("Habo" + "rr", self.RULES)[0], "Harbor")  # further along
        self.assertEqual(organize.spelled("Hrbaor", self.RULES)[0], "Harbor")

    def test_a_second_round_can_be_undone_and_then_the_first(self):
        self.folder("Northstar 2024/Atendees 2pm")
        start = sorted(str(path) for path in self.root.rglob("*"))
        with mock.patch.object(organize, "spelled", side_effect=lambda name, rules: (name, [])):
            organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        middle = sorted(str(path) for path in self.root.rglob("*"))
        done = organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        self.assertEqual([entry["new"] for entry in done], ["Northstar_2024_Baycity_Video_Attendees_2pm"])
        self.assertTrue((self.root / "Northstar 2024/Atendees 2pm/clip.MOV").is_file())  # through both shortcuts
        self.assertEqual(organize.undo(self.root), [])
        self.assertEqual(sorted(str(path) for path in self.root.rglob("*")), middle)
        self.assertEqual(organize.undo(self.root), [])
        self.assertEqual(sorted(str(path) for path in self.root.rglob("*")), start)

    def second_round(self):
        """Two finished rounds on one drive. Returns the folder the second one renamed."""
        self.folder("Northstar 2024/Footage")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        self.folder("Harbor 2024 talks")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        return next(p for p in self.root.iterdir() if p.name.startswith("Harbor_"))

    def test_a_later_round_never_replaces_an_earlier_shortcut(self):
        folder = self.folder("Northstar 2024 Baycity")
        plan = organize.build_plan(self.root, self.RULES)
        organize.apply_plan(self.root, plan)
        new = self.root / plan["changes"][0]["new_name"]
        again = organize.build_plan(self.root, self.RULES)
        again["changes"] = [dict(organize.row(Path(new.name), "rename", folder.name, ""), identity=organize.identity(new))]
        with self.assertRaises(SystemExit):
            organize.apply_plan(self.root, again)
        self.assertTrue(folder.is_symlink() and new.is_dir())

    def test_the_newest_round_comes_first_even_when_its_folder_was_moved(self):
        newest = self.second_round()
        (self.root / "elsewhere").mkdir()
        newest.rename(self.root / "elsewhere" / newest.name)
        self.assertEqual(len(organize.undo(self.root)), 1)
        self.assertTrue((self.root / "Northstar 2024").is_symlink())  # the first round was not touched
        with self.assertRaisesRegex(SystemExit, "did not finish"):
            organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))

    def test_an_interrupted_undo_is_not_taken_for_finished(self):
        self.second_round()
        with mock.patch.object(organize, "undo_actions", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                organize.undo(self.root)
        self.assertFalse(organize.finished(self.root, organize.find_undo(self.root)[1]))

    def test_a_record_from_before_rounds_were_marked_is_checked(self):
        self.folder("Northstar 2024/Footage")
        self.folder("MISC/Logos", "mark.png")
        organize.apply_plan(self.root, organize.build_plan(self.root, self.RULES))
        record = organize.find_undo(self.root)[1]
        del record["unfinished"]
        self.assertTrue(organize.finished(self.root, record))
        (self.root / "MISC/Logos").unlink()
        (self.root / record["actions"][0]["to"] if record["actions"][0].get("to") else
         self.root / next(a["to"] for a in record["actions"] if a.get("to"))).rename(self.root / "MISC/Logos")
        self.assertFalse(organize.finished(self.root, record))

    def test_a_name_already_on_the_lists_is_never_corrected(self):
        rules = dict(self.RULES, events=["Harbor Gala", "HarbourGala"], written_as={})
        for name in ("HarborGala_2024", "Harbor Gala 2024", "HarbourGala_2024"):
            self.assertEqual(organize.spelled(name, rules), (name, []))

    def test_a_corrected_shared_folder_goes_to_its_own_place(self):
        self.folder("Mussic", "song.wav")
        item = self.plan()["Mussic"]
        self.assertEqual((item["to"], item["spelling"]),
                         (f"{organize.SHARED_HOME}/Shared_Audio_Music", [["Mussic", "Music"]]))

    def test_a_misspelled_event_folder_chosen_directly_still_names_what_is_inside(self):
        self.folder("Nortshtar 2024/Footage")
        plan = organize.build_plan(self.root / "Nortshtar 2024", self.RULES)
        self.assertEqual(plan["changes"][0]["new_name"], "Northstar_2024_Baycity_Video_RawFootage")

    def test_other_words_and_names_are_not_corrected(self):
        for name in ("Speakers", "Audit", "Marlowe", "Interviewed", "Harper", "clip"):
            self.assertEqual(organize.spelled(name, self.RULES), (name, []))

    def test_the_owner_can_add_a_spelling_or_refuse_one(self):
        rules = organize.lists_from_text("Spelling: Brol = BRoll, Atendees = Atendees\nContentType: Video, Photos.\n")
        self.assertEqual(organize.spelled("Brol Atendees", rules)[0], "BRoll Atendees")

    def test_the_two_extra_lines_are_imported(self):
        rules = organize.lists_from_text("Confirmed city: Northstar 2024, Harbor 2025 = Baycity\n"
                                         "Written as: Harbor Gala = Harbor_Gala\nContentType: Video, Photos.\n")
        self.assertEqual(rules["confirmed"], [["Northstar 2024", "Baycity"], ["Harbor 2025", "Baycity"]])
        self.assertEqual(rules["written_as"], {"Harbor Gala": "Harbor_Gala"})


class SameThing(unittest.TestCase):
    def test_only_an_empty_file_on_exfat_goes_by_its_date(self):
        high = organize.MADE_UP + 5
        self.assertTrue(organize.same_identity([high, 1.5], [high + 9, 1.5]))
        self.assertFalse(organize.same_identity([high, 1.5], [high, 1.6]))
        self.assertFalse(organize.same_identity([7, 1.5], [8, 1.5]))
        self.assertFalse(organize.same_identity([7, 1.5], []))
        self.assertFalse(organize.same_identity([7, 1.5], None))  # a round that stopped before it was written down


if __name__ == "__main__":
    unittest.main()
