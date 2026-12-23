#!/usr/bin/env python3
"""A folder is named only for what its files clearly say. Unknown words are asked about, never used."""

from __future__ import annotations

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import evidence

RULES = {
    "events": ["Northstar", "Harbor"],
    "locations": ["Baycity"],
    "content_types": ["Video", "Photos", "Audio", "PromotionalAssets"],
    "components": ["Mainstage", "Day1", "Broll", "Interviews", "Panel Discussions", "Keynotes"],
    "contractors": ["CameraOne"],
    "shared_words": ["logo", "logos", "music"],
}
WORDS = evidence.Words(RULES)


def numbered(stem: str, count: int = 4, ending: str = ".mov") -> list:
    return [f"{stem}_{number:02}{ending}" for number in range(1, count + 1)]


def decide(names: list, context: str = "", words=WORDS) -> dict:
    return evidence.decide(names, words, context)


class Files(unittest.TestCase):
    def says(self, names, status, subject=None):
        answer = decide(names)
        self.assertEqual((answer["status"], answer["subject"]), (status, subject), (names[:2], answer["why"]))
        return answer

    def test_a_few_odd_files_are_listed_and_do_not_cancel_the_rest(self):
        names = numbered("interview", 199) + ["broll_01.mov"]
        answer = self.says(names, "strong", "Interviews")
        self.assertEqual(answer["odd"], ["broll_01.mov"])
        self.assertEqual(answer["why"], "199 of 200 files mention interview.")
        self.says(numbered("interview", 9) + ["broll_01.mov"], "weak", "Interviews")
        self.assertEqual(self.says(numbered("interview", 3) + numbered("broll", 2), "mixed")["why"],
                         "This folder has Interviews and Broll.")
        self.says(numbered("interview", 2) + numbered("broll", 2) + numbered("PANA33", 40), "mixed")

    def test_ordinary_words_are_not_orders(self):
        for stem, subject in (("previous_winner_interview", "Interviews"), ("interview_pick_ups", "Interviews"),
                              ("interview_what_they_say", "Interviews"),
                              ("glass_ceiling_panel_discussion", "PanelDiscussions")):
            self.says(numbered(stem), "strong", subject)
        self.says(numbered("logo_print", ending=".ai"), "strong", "PromotionalAssets")

    def test_unclear_words_are_never_strong(self):
        for stem, subject in (("women_in_power_panel", "PanelDiscussions"), ("control_panel", "PanelDiscussions"),
                              ("crowd_control_training", "Broll"), ("INT_guest", "Interviews"),
                              ("opening", "Keynotes"), ("panel_audience", "PanelDiscussions")):
            self.says(numbered(stem), "weak", subject)

    def test_joined_words_are_read(self):
        self.says(numbered("InterviewJohn"), "strong", "Interviews")
        self.says(numbered("BRollLobby"), "strong", "Broll")
        self.says(numbered("CrowdShots"), "weak", "Broll")
        self.says(numbered("INTSarah"), "weak", "Interviews")
        self.says(numbered("integration"), "ask")

    def test_a_name_or_an_unknown_word_is_asked_about(self):
        for stem in ("sarah", "Sarah", "harborview", "patel", "acme", "cooking"):
            answer = self.says(numbered(stem), "ask")
            self.assertEqual(answer["why"], f'4 files say "{stem.casefold()}". What is that?')
        self.assertEqual(self.says(numbered("sarah_jones"), "ask")["word"], "sarah jones")
        self.assertEqual(decide(numbered("sarah"), "Sarah and team")["status"], "nothing")

    def test_a_listed_word_is_not_an_unknown_one(self):
        for stem in ("mainstage", "northstar", "baycity", "setup", "host", "video"):
            self.says(numbered(stem), "nothing")

    def test_a_misspelled_clear_word_counts_and_is_shown(self):
        answer = self.says(numbered("intervew_a"), "strong", "Interviews")
        self.assertEqual(answer["spelling"], [["intervew", "interview"]])
        kept = evidence.Words({**RULES, "spelling": {"Intervew": "Intervew"}})
        self.assertEqual(decide(numbered("intervew_a"), words=kept)["status"], "ask")

    def test_separate_sound_is_the_same_subject_and_helpers_are_not_counted(self):
        self.says(numbered("interview", 2) + numbered("interview", 2, ".wav"), "strong", "Interviews")
        clips = numbered("PANA33")
        self.says(numbered("interview") + [name[:-3] + end for name in clips for end in ("xml", "LRV", "thm")],
                  "strong", "Interviews")

    def test_camera_names_and_empty_folders_say_nothing(self):
        for names in ([f"PANA{number}.mov" for number in range(3319, 3341)], numbered("A7S87", ending=".MP4"),
                      ["A001_C003.mxf", "A001_C004.mxf", "A001_C005.mxf"], numbered("img"), numbered("gopr_hero"), []):
            self.says(names, "nothing")

    def test_only_labels_in_the_owners_rules_are_suggested(self):
        few = evidence.Words({**RULES, "components": ["Mainstage"]})
        self.assertEqual(decide(numbered("interview"), words=few)["status"], "ask")
        self.assertEqual(decide(numbered("behind_the_scenes"))["status"], "ask")

    def test_a_refusal_or_the_wrong_file_type_is_not_a_clue(self):
        self.says(numbered("not_interview"), "ask")
        self.says(numbered("broll", ending=".pdf"), "nothing")

    def test_ten_thousand_files_are_quick(self):
        start = time.monotonic()
        decide([f"interview guest {number}.mov" for number in range(10_000)])
        self.assertLess(time.monotonic() - start, 5)


class Folders(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def put(self, folder, names):
        (self.root / folder).mkdir(parents=True, exist_ok=True)
        for name in names:
            (self.root / folder / name).touch()

    def rows(self, rules=RULES):
        return {row["path"]: row for row in evidence.suggestions(self.root, rules)}

    def test_a_vague_name_gets_its_subject_beside_its_format(self):
        self.put("Northstar 2025 Baycity/misc stuff", numbered("broll_crowd", 3))
        row = self.rows()["Northstar 2025 Baycity/misc stuff"]
        self.assertEqual(row["today"], "Northstar_2025_Video_misc_stuff")
        self.assertEqual((row["status"], row["suggested"]), ("strong", "Northstar_2025_Video_Broll_misc_stuff"))

    def test_camera_only_folders_get_no_subject_and_raw_photos_are_photos(self):
        self.put("Northstar 2025 Baycity/a", [f"PANA{number}.mov" for number in range(3319, 3341)])
        self.put("Northstar 2025 Baycity/b", numbered("portrait", ending=".CR3"))
        rows = self.rows()
        self.assertEqual(rows["Northstar 2025 Baycity/a"]["suggested"], "Northstar_2025_Video_a")
        self.assertEqual(rows["Northstar 2025 Baycity/b"]["suggested"], "Northstar_2025_Photos_b")

    def test_a_parent_keeps_only_what_its_subfolders_share(self):
        self.put("Harbor 2024 Baycity/one/cam a", numbered("interview"))
        self.put("Harbor 2024 Baycity/one/cam b", numbered("interview_b"))
        self.put("Harbor 2024 Baycity/two/cam a", numbered("interview"))
        self.put("Harbor 2024 Baycity/two/cam b", numbered("broll"))
        self.put("Harbor 2024 Baycity/three/cam a", numbered("interview"))
        self.put("Harbor 2024 Baycity/three/cam b", ["PANA3319.mov"])
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024 Baycity/one"]["subject"], "Interviews")
        self.assertEqual(rows["Harbor 2024 Baycity/two"]["why"], "This folder has Interviews and Broll.")
        self.assertEqual(rows["Harbor 2024 Baycity/two/cam b"]["subject"], "Broll")
        self.assertEqual(rows["Harbor 2024 Baycity/three"]["status"], "nothing")
        self.assertIsNone(rows["Harbor 2024 Baycity"]["subject"])

    def test_files_in_a_camera_card_belong_to_the_folder_above(self):
        self.put("Harbor 2024 Baycity/one/DCIM/100CANON", numbered("interview"))
        self.assertEqual(self.rows()["Harbor 2024 Baycity/one"]["subject"], "Interviews")

    def test_a_name_that_disagrees_with_its_files_is_asked_about(self):
        self.put("Harbor 2024/Photos", numbered("interview"))
        self.put("Harbor 2024/Interviews", numbered("broll"))
        self.put("Harbor 2024/Broll", numbered("PANA33"))
        rows = self.rows()
        self.assertEqual((rows["Harbor 2024/Photos"]["status"], rows["Harbor 2024/Photos"]["why"]),
                         ("ask", '"Photos" says Photos, but 4 of its 4 files are video.'))
        self.assertEqual((rows["Harbor 2024/Interviews"]["status"], rows["Harbor 2024/Interviews"]["why"]),
                         ("ask", '"Interviews" says Interviews, but its files say Broll.'))
        self.assertEqual(rows["Harbor 2024/Broll"]["suggested"], "Harbor_2024_Video_Broll")

    def test_event_year_and_city_come_from_the_file_names(self):
        self.put("Client delivery", ["northstar_2025_baycity_interview_01.mov"])
        self.put("Card dump/a", numbered("Harbor2024_broll"))
        rows = self.rows()
        self.assertEqual(rows["Client delivery"]["today"], "")
        self.assertEqual((rows["Client delivery"]["status"], rows["Client delivery"]["suggested"]),
                         ("weak", "Northstar_2025_Baycity_Video_Interviews_Client_delivery"))
        self.assertIn("The file names say Northstar, 2025 and Baycity.", rows["Client delivery"]["why"])
        self.assertEqual((rows["Card dump/a"]["status"], rows["Card dump/a"]["suggested"]),
                         ("strong", "Harbor_2024_Video_Broll_a"))
        self.assertEqual(rows["Card dump"]["suggested"], "Harbor_2024_LocationUnconfirmed_Video_Broll_Card_dump")

    def test_files_that_name_another_event_year_city_or_day_are_a_question(self):
        self.put("Northstar 2025 Baycity/a", numbered("harbor_interview"))
        self.put("Northstar 2025 Baycity/b", numbered("northstar_2024_interview"))
        self.put("Northstar 2025 Baycity/c", numbered("northstar_harbor"))
        self.put("mixed", numbered("northstar", 3) + numbered("harbor", 3))
        rows = self.rows()
        self.assertEqual(rows["Northstar 2025 Baycity/a"]["why"],
                         'The event above or on "a" is Northstar, but 4 of its files say Harbor.')
        self.assertEqual(rows["mixed"]["why"], "The files name more than one event: Harbor and Northstar.")
        for path in ("Northstar 2025 Baycity/a", "Northstar 2025 Baycity/b", "Northstar 2025 Baycity/c", "mixed"):
            self.assertEqual(rows[path]["status"], "ask", path)
            self.assertEqual(rows[path]["suggested"], rows[path]["today"])

    def test_a_camera_number_is_not_a_year(self):
        self.put("dump", ["DSC_2024.jpg", "DSC_2025.jpg", "northstar_group.jpg"])
        self.assertEqual(self.rows()["dump"]["suggested"], "Northstar_YearUnconfirmed_LocationUnconfirmed_Photos_dump")

    def test_a_stage_in_most_file_names_goes_in_its_own_place(self):
        self.put("Northstar 2025 Baycity/misc", numbered("mainstage"))
        row = self.rows()["Northstar 2025 Baycity/misc"]
        self.assertEqual((row["subject"], row["suggested"]), (None, "Northstar_2025_Video_Mainstage_misc"))

    def test_nothing_on_the_disk_changes(self):
        self.put("Northstar 2025 Baycity/misc stuff", numbered("broll", 3))
        before = sorted(os.walk(self.root))
        self.rows()
        self.assertEqual(sorted(os.walk(self.root)), before)


if __name__ == "__main__":
    unittest.main()
