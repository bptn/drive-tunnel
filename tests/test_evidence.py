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
        for stem, subject in (("women_in_power_panel", "PanelDiscussions"), ("display_panel", "PanelDiscussions"),
                              ("crowd_control_training", "Broll"), ("INT_guest", "Interviews"),
                              ("opening", "Keynotes"), ("panel_audience", "PanelDiscussions")):
            self.says(numbered(stem), "weak", subject)

        self.says(numbered("led_panel_wall"), "ask")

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
        self.says(numbered("not_interview"), "nothing")
        self.says(numbered("broll", ending=".pdf"), "nothing")

    def test_a_phrase_is_not_made_from_two_ends_of_a_name(self):
        self.says([f"roll_card_{number}_b.mov" for number in range(4)], "ask")
        answer = decide(["cooking_with_sarah_01.mov", "sarah_cooking_02.mov", "cooking_by_sarah_03.mov"])
        self.assertEqual(answer["word"], "cooking")

    def test_the_rules_may_join_a_label_or_call_it_a_content_type(self):
        joined = evidence.Words({**RULES, "components": ["PanelDiscussions"], "content_types": ["Video", "Interviews"]})
        self.assertEqual(decide(numbered("panel_discussion"), words=joined)["subject"], "PanelDiscussions")
        self.assertEqual(decide(numbered("interview"), words=joined)["subject"], "Interviews")

    def test_shared_words_are_known(self):
        self.says(numbered("music", ending=".wav"), "nothing")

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
        self.assertEqual(row["today"], "Northstar_2025_Baycity_Video_misc_stuff")
        self.assertEqual((row["status"], row["suggested"]), ("strong", "Northstar_2025_Baycity_Video_Broll"))

    def test_camera_only_folders_get_no_subject_and_raw_photos_are_photos(self):
        self.put("Northstar 2025 Baycity/a", [f"PANA{number}.mov" for number in range(3319, 3341)])
        self.put("Northstar 2025 Baycity/b", numbered("portrait", ending=".CR3"))
        rows = self.rows()
        self.assertEqual(rows["Northstar 2025 Baycity/a"]["suggested"], "Northstar_2025_Baycity_Video_a")
        self.assertEqual(rows["Northstar 2025 Baycity/b"]["suggested"], "Northstar_2025_Baycity_Photos_b")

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
        self.assertEqual((row["subject"], row["suggested"]), (None, "Northstar_2025_Baycity_Video_Mainstage_misc"))

    def test_the_owners_own_label_beats_ours(self):
        self.put("Northstar 2025 Baycity/misc", numbered("testimonial"))
        self.assertEqual(self.rows()["Northstar 2025 Baycity/misc"]["subject"], "Interviews")
        rules = {**RULES, "components": [*RULES["components"], "Testimonials"]}
        row = self.rows(rules)["Northstar 2025 Baycity/misc"]
        self.assertEqual((row["status"], row["suggested"]), ("strong", "Northstar_2025_Baycity_Video_Testimonials"))

    def test_a_named_folder_with_mixed_or_other_contents_is_asked_about(self):
        self.put("Harbor 2024/Interviews", numbered("interview", 2) + numbered("broll", 2))
        self.put("Harbor 2024/Photos Interviews", numbered("interview"))
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024/Interviews"]["why"],
                         '"Interviews" says Interviews, but its files say Broll and Interviews.')
        self.assertEqual(rows["Harbor 2024/Photos Interviews"]["status"], "ask")

    def test_a_subfolders_own_files_beat_a_guess_about_the_folder_above(self):
        self.put("dump/a", numbered("northstar_2025_baycity_interview", 40))
        self.put("dump/b", numbered("harbor_2024_interview"))
        self.put("dump two/a", numbered("northstar_2025_baycity_interview"))
        self.put("dump two/b", numbered("PANA33"))
        rows = self.rows()
        self.assertEqual(rows["dump"]["suggested"], "")
        self.assertEqual(rows["dump/b"]["suggested"], "Harbor_2024_Video_Interviews_b")
        self.assertEqual(rows["dump two/b"]["suggested"], "Northstar_2025_Baycity_Video_b")

    def test_years_and_cities_that_disagree_are_a_question(self):
        self.put("a", numbered("northstar_2024") + numbered("northstar_2025"))
        self.assertEqual(self.rows()["a"]["why"], "The files name more than one year: 2024 and 2025.")
        self.put("b", numbered("northstar_2025_marina"))
        rows = self.rows({**RULES, "locations": ["Baycity", "Marina"], "confirmed": [["Northstar 2025", "Baycity"]]})
        self.assertEqual(rows["b"]["why"], 'The city above or on "b" is Baycity, but 4 of its files say Marina.')

    def test_what_is_read_in_a_file_name(self):
        rules = {**RULES, "events": ["Harbor Gala", "Northstar"], "locations": ["Montr\u00e9al"],
                 "components": ["Day10", "Mainstage"]}
        words = evidence.Words(rules)
        self.assertEqual(words.listed_in("Northstar_interview_C2024.mov")["year"], [])
        self.assertEqual(words.listed_in("Gala_2025_interview_001_Harbor.mov")["event"], [])
        self.assertEqual(words.listed_in("northstar_day10_Montre\u0301al_044.mov"), {
            "event": ["Northstar"], "year": [], "location": ["Montr\u00e9al"], "components": ["Day10"], "contractors": []})

        read = WORDS.listed_in("Northstar_20250427_D01_Broll.mov")
        self.assertEqual((read["year"], read["components"]), (["2025"], ["Day1"]))
        self.assertEqual(WORDS.listed_in("D1_0001.mov")["components"], [])
        self.assertEqual(WORDS.listed_in("NorthStar2026Baycity_001.CR3")["event"], ["Northstar"])

    def test_a_written_name_does_not_hide_a_question_or_a_weak_disagreement(self):
        self.put("Harbor 2024/Interviews/cooking", numbered("cooking"))
        self.put("Harbor 2024/Interviews/two", numbered("broll", 2) + [f"PANA{number}.mov" for number in range(8)])
        self.put("Harbor 2024/Interviews/one", ["broll_01.mov"] + [f"PANA{number}.mov" for number in range(8)])
        self.put("Northstar 2025/Interviews/card", numbered("cooking"))
        self.put("Northstar 2024/Interviews/card 1", ["PANA3319.mov"])
        self.put("Northstar 2024/Interviews/card 2", numbered("broll"))
        self.put("Harbor 2025/Interviews/one", ["broll_01.mov"] + [f"PANA{number}.mov" for number in range(8)])
        self.put("Harbor 2025/Interviews/two", numbered("interview"))
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024/Interviews/cooking"]["status"], "ask")
        self.assertIn('say "cooking"', rows["Harbor 2024/Interviews/cooking"]["why"])
        self.assertEqual(rows["Harbor 2024/Interviews"]["status"], "ask")
        self.assertNotEqual(rows["Harbor 2024"]["status"], "strong")
        self.assertEqual(rows["Northstar 2025/Interviews/card"]["status"], "ask")
        self.assertEqual(rows["Northstar 2025/Interviews"]["status"], "ask")
        self.assertNotEqual(rows["Northstar 2025"]["status"], "strong")
        self.assertEqual(rows["Northstar 2024/Interviews"]["status"], "ask")
        self.assertIn("files say Broll", rows["Northstar 2024/Interviews"]["why"])
        self.assertNotEqual(rows["Northstar 2024"]["status"], "strong")
        self.assertEqual(rows["Harbor 2024/Interviews/two"]["status"], "ask")
        self.assertIn("these files say Broll", rows["Harbor 2024/Interviews/two"]["why"])
        self.assertEqual(rows["Harbor 2024/Interviews/one"]["status"], "strong")
        self.assertEqual(rows["Harbor 2024/Interviews/one"]["suggested"], "Harbor_2024_Video_Interviews_one")
        self.assertEqual(rows["Harbor 2025/Interviews"]["status"], "strong")
        self.assertEqual(rows["Harbor 2025/Interviews"]["subject"], "Interviews")

    def test_a_folder_in_between_does_not_hide_a_disagreement(self):
        self.put("Harbor 2024/Interviews/Day 1/A Cam", ["PANA3319.mov"])
        self.put("Harbor 2024/Interviews/Day 1/B Cam", numbered("broll"))
        self.put("Northstar 2025/Interviews/Day 1/A Cam", numbered("interview"))
        self.put("Northstar 2025/Interviews/Day 1/B Cam", numbered("cooking"))
        self.put("Harbor 2025/Interviews/Day 1/one", ["broll_01.mov"] + [f"PANA{number}.mov" for number in range(8)])
        self.put("Harbor 2025/Interviews/Day 1/two", numbered("interview"))
        self.put("Northstar 2024/Interviews/A", ["broll_01.mov"] + [f"PANA{number}.mov" for number in range(8)])
        self.put("Northstar 2024/Interviews/B", ["broll_02.mov"] + [f"PANA{number}.mov" for number in range(8)])
        self.put("Harbor 2026/Interviews/Talking Head/card 1", ["PANA3319.mov"])
        self.put("Harbor 2026/Interviews/Talking Head/card 2", numbered("broll"))
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024/Interviews"]["status"], "ask")
        self.assertNotEqual(rows["Harbor 2024"]["status"], "strong")
        self.assertEqual(rows["Northstar 2025/Interviews"]["status"], "ask")
        self.assertIn("cooking", rows["Northstar 2025/Interviews"]["why"])
        self.assertNotEqual(rows["Northstar 2025"]["status"], "strong")
        self.assertEqual((rows["Harbor 2025/Interviews"]["status"], rows["Harbor 2025/Interviews"]["subject"]),
                         ("strong", "Interviews"))
        self.assertEqual(rows["Northstar 2024/Interviews"]["status"], "ask")
        self.assertEqual(rows["Harbor 2026/Interviews"]["status"], "ask")
        self.assertNotEqual(rows["Harbor 2026"]["status"], "strong")
        self.put("Northstar 2026/Interviews/Photos", numbered("interview"))
        self.put("Harbor 2023/Interviews/Broll and Keynotes/card 1", ["PANA3319.mov"])
        self.put("Harbor 2023/Interviews/Broll and Keynotes/card 2", numbered("broll"))
        self.put("Harbor 2023/Interviews/Interviews and Broll/card 1", numbered("interview"))
        self.put("Harbor 2023/Interviews/Interviews and Broll/card 2", numbered("cooking"))
        rows = self.rows()
        self.assertEqual(rows["Northstar 2026/Interviews/Photos"]["status"], "ask")
        self.assertNotEqual(rows["Northstar 2026/Interviews"]["status"], "strong")
        self.assertEqual(rows["Harbor 2023/Interviews"]["status"], "ask")
        self.assertNotEqual(rows["Harbor 2023"]["status"], "strong")
        rules = {**RULES, "components": [*RULES["components"], "Day2", "Lounge"]}
        self.put("Harbor 2022/Interviews/Day 1", numbered("day2_interview"))
        self.put("Northstar 2022/Interviews/Broll and Keynotes", [f"PANA{number}.mov" for number in range(4)])
        self.put("Harbor 2021/Broll and Keynotes", numbered("interview"))
        rows = self.rows(rules)
        self.assertNotEqual(rows["Harbor 2022/Interviews"]["status"], "strong")
        self.assertNotIn("Day2", rows["Harbor 2022/Interviews"]["suggested"])
        self.assertNotEqual(rows["Northstar 2022/Interviews"]["status"], "strong")
        self.assertNotEqual(rows["Harbor 2021/Broll and Keynotes"]["status"], "strong")
        self.put("Northstar 2021/Mainstage/Day 1", numbered("day2_interview"))
        self.put("Northstar 2021/Mainstage/Other", numbered("day2_interview"))
        self.put("Harbor 2020/Interviews/A Cam", ["bcam_interview_01.mov", "bcam_interview_02.mov"])
        rows = self.rows(rules)
        self.assertNotEqual(rows["Northstar 2021/Mainstage"]["status"], "strong")
        self.assertNotIn("Day2", rows["Northstar 2021"]["suggested"])
        self.assertEqual(rows["Harbor 2020/Interviews/A Cam"]["status"], "ask")
        self.put("Northstar 2020/Interviews/A Cam", ["bcam_interview_01.mov", "bcam_interview_02.mov", "PANA0001.mov"])
        self.put("Northstar 2020/Interviews/Day 1", ["day2_interview_01.mov", "day2_interview_02.mov", "PANA0002.mov"])
        rows = self.rows(rules)
        self.assertEqual(rows["Northstar 2020/Interviews/A Cam"]["status"], "ask")
        self.assertEqual(rows["Northstar 2020/Interviews/Day 1"]["status"], "ask")
        self.put("Harbor 2019/Interviews/A Cam", ["bcam_interview_01.mov"])
        self.put("Harbor 2018/A Cam", ["bcam_interview_01.mov", "ccam_interview_01.mov"])
        self.put("Harbor 2019/Interviews/Day 1", ["day2_interview_01.mov"])
        rows = self.rows(rules)
        self.assertEqual(rows["Harbor 2019/Interviews/A Cam"]["status"], "ask")
        self.assertEqual(rows["Harbor 2018/A Cam"]["status"], "ask")
        self.assertEqual(rows["Harbor 2019/Interviews/Day 1"]["status"], "ask")

    def test_the_subject_above_is_used_and_a_disagreement_is_asked_about(self):
        self.put("Harbor 2024/Interviews/card 1", ["PANA3319.mov"])
        self.put("Harbor 2024/Interviews/card 2", numbered("broll"))
        self.put("Harbor 2024/CameraOne/x", numbered("CameraTwo_interview", 2))
        rows = self.rows({**RULES, "contractors": ["CameraOne", "CameraTwo"]})
        self.assertEqual(rows["Harbor 2024/Interviews/card 1"]["suggested"], "Harbor_2024_Video_Interviews_card_1")
        self.assertEqual(rows["Harbor 2024/Interviews/card 2"]["why"],
                         "The folder above says Interviews, but these files say Broll.")
        self.assertEqual(rows["Harbor 2024/Interviews"]["status"], "ask")
        self.assertNotEqual(rows["Harbor 2024"]["status"], "strong")
        self.assertEqual(rows["Harbor 2024/CameraOne/x"]["status"], "ask")

    def test_a_question_inside_does_not_hold_up_the_event_folder(self):
        self.put("Harbor 2024 Baycity/Day 1/a", numbered("sarah"))
        self.put("Harbor 2024 Baycity/Day 1/b", numbered("interview"))
        self.put("Harbor 2024 Baycity/Interviews/c", numbered("cooking"))
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024 Baycity/Day 1/a"]["status"], "ask")
        self.assertEqual([rows[path]["status"] for path in ("Harbor 2024 Baycity", "Harbor 2024 Baycity/Day 1")],
                         ["nothing", "nothing"])

    def test_unclear_words_make_a_written_subject_weak(self):
        self.put("Harbor 2024/Interviews", numbered("crowd"))
        self.put("Harbor 2024/one/Interviews", ["crowd_01.mov"] + numbered("PANA33"))
        rows = self.rows()
        self.assertEqual((rows["Harbor 2024/Interviews"]["status"], rows["Harbor 2024/Interviews"]["why"]),
                         ("weak", "The folder's own name says so, but 4 files mention crowd."))
        self.assertEqual(rows["Harbor 2024/one/Interviews"]["status"], "strong")

    def test_files_that_name_two_days_are_weak_or_a_question(self):
        self.put("Harbor 2024/a", numbered("day1_x", 18) + numbered("day2_x", 2))
        self.put("Harbor 2024/b", numbered("day1_x", 6) + numbered("day2_x", 4))
        rows = self.rows({**RULES, "components": ["Day1", "Day2"]})
        self.assertEqual((rows["Harbor 2024/a"]["status"], rows["Harbor 2024/a"]["suggested"]), ("weak", "Harbor_2024_Video_Day1_a"))
        self.assertEqual(rows["Harbor 2024/b"]["why"], "The files name more than one day: Day1 and Day2.")

    def test_a_card_knows_which_camera_the_folder_above_is_for(self):
        self.put("Harbor 2024/A Cam/card 1", numbered("BCam_broll"))
        self.put("Harbor 2024/A Cam/card 2", numbered("ACam_broll", 20))
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024/A Cam/card 1"]["why"], "The folder above says camera A, but 4 of its files say camera B.")
        self.assertEqual(rows["Harbor 2024/A Cam/card 2"]["status"], "strong")

    def test_a_missing_event_is_asked_for_and_notes_do_not_count(self):
        self.put("finals", numbered("keynote", 3) + ["shot list.txt", "order.csv"])
        row = self.rows()["finals"]
        self.assertEqual((row["status"], row["suggested"], row["why"]),
                         ("ask", "", "Which event is this? All 3 files mention keynote."))

    def test_a_few_files_for_another_day_are_enough_to_ask(self):
        self.put("Northstar 2025/Day 1", numbered("day2_a") + numbered("PANA33", 10))
        rows = self.rows({**RULES, "components": ["Day1", "Day2"]})
        self.assertEqual(rows["Northstar 2025/Day 1"]["why"],
                         'The day above or on "Day 1" is Day1, but 4 of its files say Day2.')

    def test_disagreements_are_not_hidden_by_size_or_subfolders(self):
        self.put("Harbor 2024 Interviews/a", numbered("broll"))
        self.put("Harbor 2024 Interviews/b", numbered("broll"))
        self.put("Harbor 2024/Interviews", ["broll_01.mov"])
        self.put("Harbor 2024/Mainstage/x", numbered("lounge_interview"))
        self.put("Harbor 2024/A Cam", numbered("acam", 6) + numbered("bcam"))
        rows = self.rows({**RULES, "components": [*RULES["components"], "Lounge"]})
        for path in ("Harbor 2024 Interviews", "Harbor 2024/Interviews", "Harbor 2024/Mainstage/x", "Harbor 2024/A Cam"):
            self.assertEqual(rows[path]["status"], "ask", (path, rows[path]["why"]))
        self.put("Northstar 2025/a", numbered("baycity", 9))
        self.put("Northstar 2025/b", ["marina_01.mov"])
        rows = self.rows({**RULES, "locations": ["Baycity", "Marina"]})
        self.assertEqual(rows["Northstar 2025"]["suggested"], "Northstar_2025_LocationUnconfirmed")

    def test_a_custom_label_may_be_a_content_type(self):
        self.put("Harbor 2024/a", numbered("testimonial"))
        row = self.rows({**RULES, "content_types": [*RULES["content_types"], "Testimonials"]})["Harbor 2024/a"]
        self.assertEqual(row["suggested"], "Harbor_2024_Video_Testimonials_a")

    def test_a_city_in_the_files_reaches_a_subfolders_name(self):
        self.put("Northstar 2025/a", numbered("baycity_interview"))
        self.assertEqual(self.rows()["Northstar 2025/a"]["suggested"], "Northstar_2025_Baycity_Video_Interviews_a")

    def test_a_folder_for_one_camera_with_files_from_another_is_asked_about(self):
        self.put("Harbor 2024/A Cam", numbered("BCam_broll"))
        self.put("Harbor 2024/Cam 1", numbered("broll_camA"))
        rows = self.rows()
        self.assertEqual(rows["Harbor 2024/A Cam"]["why"], '"A Cam" says camera A, but 4 of its files say camera B.')
        self.assertEqual(rows["Harbor 2024/Cam 1"]["status"], "strong")

    def test_short_years_joined_to_an_event_and_notes_beside_the_footage(self):
        self.put("dump", numbered("Harbor24_Baycity_interview"))
        self.put("dump/notes", ["questions.docx"])
        self.put("dump two", numbered("harbor_interview", 30))
        rows = self.rows()
        self.assertEqual((rows["dump"]["status"], rows["dump"]["suggested"]),
                         ("strong", "Harbor_2024_Baycity_Video_Interviews_dump"))
        self.assertEqual((rows["dump two"]["status"], rows["dump two"]["suggested"]),
                         ("weak", "Harbor_YearUnconfirmed_LocationUnconfirmed_Video_Interviews_dump_two"))

    def test_a_parent_is_only_weak_when_something_inside_is_odd(self):
        self.put("Harbor 2024/one/a", numbered("interview", 40) + ["broll_01.mov"])
        self.put("Harbor 2024/one/b", numbered("interview"))
        row = self.rows()["Harbor 2024/one"]
        self.assertEqual((row["status"], row["subject"], row["odd"]), ("weak", "Interviews", ["broll_01.mov"]))

    def test_same_named_files_on_two_cards_are_two_files(self):
        for card in ("100CANON", "101CANON", "102CANON"):
            self.put(f"Harbor 2024/one/DCIM/{card}", ["interview_01.mov"])
        row = self.rows()["Harbor 2024/one"]
        self.assertEqual((row["status"], row["why"]), ("strong", "All 3 files mention interview."))

    def test_a_chosen_template_gets_no_suggestion(self):
        self.put("Interview template", numbered("interview"))
        self.assertEqual([row["status"] for row in evidence.suggestions(self.root, RULES, "Interview template")], ["nothing"])

    def test_nothing_on_the_disk_changes(self):
        self.put("Northstar 2025 Baycity/misc stuff", numbered("broll", 3))
        before = sorted(os.walk(self.root))
        self.rows()
        self.assertEqual(sorted(os.walk(self.root)), before)


if __name__ == "__main__":
    unittest.main()
