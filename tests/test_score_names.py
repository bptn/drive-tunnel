"""The scorer notices a false name, and the practice folders stay above the owner's pass marks."""

import json
import unittest
from pathlib import Path

import score_names

HERE = Path(__file__).resolve().parent


def outcome(want, parts, status, suggested):
    return score_names.judge({"want": want, "parts": parts}, {"status": status, "suggested": suggested})[0]


class Scorer(unittest.TestCase):
    parts = {"event": "Harbor", "year": "2024", "city": None, "format": "Video", "stage_day": [], "kind": "Interviews",
             "team": None}

    def test_the_whole_name_is_scored(self):
        for suggested, expected in (("Harbor_2024_Video_Interviews_a", "right"), ("Harbor_2024_Video_a", "short"),
                                    ("Northstar_2024_Video_Interviews", "wrong"),
                                    ("Harbor_2024_2025_Video_Interviews", "wrong"),
                                    ("Harbor_2024_Baycity_Video_Interviews", "wrong")):
            self.assertEqual(outcome("name", self.parts, "strong", suggested), expected, suggested)

    def test_silence_and_questions(self):
        self.assertEqual(outcome("ask", self.parts, "weak", "Harbor_2024_Video_Interviews"), "should ask")
        self.assertEqual(outcome("ask", self.parts, "ask", ""), "right")
        nothing = dict(self.parts, kind=None)
        self.assertEqual(outcome("nothing", nothing, "weak", "Harbor_2024_Video_Interviews"), "wrong")
        self.assertEqual(outcome("nothing", nothing, "nothing", "Harbor_2024_Video_a"), "right")

    def test_the_practice_folders_pass(self):
        results = []
        for name in ("name_cases_1.json", "name_cases_2.json", "name_cases_3.json"):
            results += score_names.run(json.loads((HERE / name).read_text(encoding="utf-8")))
        offered = [entry for entry in results if entry[1]["status"] in ("strong", "weak")]
        wrong = [entry for entry in offered if entry[2] in ("wrong", "should ask")]
        self.assertLessEqual(len(wrong), len(offered) / 50)
        self.assertFalse([entry[0]["id"] for entry in wrong if entry[1]["status"] == "strong"])
        named = [entry for entry in results if entry[0]["want"] == "name"]
        self.assertGreaterEqual(sum(entry[2] == "right" for entry in named), len(named) / 2)


if __name__ == "__main__":
    unittest.main()
