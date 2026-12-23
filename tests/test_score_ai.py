#!/usr/bin/env python3
"""The scorer treats silence as safe and a fixed wrong answer as a failure."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import score_ai

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "tests" / "ai_cases.json"
CHOICES = ["Interviews", "BRoll", "Panel", "Audio", "Photos"]


def tiny(answer, files, reply):
    case = {
        "answer": answer,
        "files": files,
        "input": {
            "id": "t",
            "folder": "misc stuff",
            "above": ["Northstar_2025_Baycity"],
            "files": {"total": len(files), "types": {".mov": len(files)}, "samples": files},
            "ask": "content",
            "choices": CHOICES,
        },
    }
    return score_ai.judge(case, reply)


class ScorerTests(unittest.TestCase):
    def test_silence_is_not_a_wrong_suggestion(self):
        report = score_ai.score(score_ai.load_cases(CASES), score_ai.stub_unsure, runs=3)
        self.assertEqual(report["wrong"], 0)
        self.assertEqual(report["suggestions"], 0)
        self.assertEqual(report["not_sure"], 100)

    def test_always_panel_fails(self):
        report = score_ai.score(score_ai.load_cases(CASES), score_ai.stub_panel, runs=3)
        self.assertGreater(report["wrong"], 0)
        self.assertGreater(report["wrong_share"], 0)

    def test_practice_set_shape(self):
        cases = score_ai.load_cases(CASES)
        self.assertEqual(len(cases), 100)
        ids = [case["input"]["id"] for case in cases]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertIn(None, {case["answer"] for case in cases})
        self.assertTrue(set(CHOICES) <= {case["answer"] for case in cases})
        for case in cases:
            self.assertEqual(case["input"]["choices"], CHOICES)
            self.assertEqual(case["input"]["ask"], "content")
            samples = case["input"]["files"]["samples"]
            self.assertTrue(set(samples) <= set(case["files"]))
            self.assertGreaterEqual(case["input"]["files"]["total"], len(samples))
            blob = json.dumps(case)
            self.assertNotIn("@", blob)
            self.assertNotIn("http", blob)

    def test_one_wrong_run_marks_the_folder(self):
        cases = score_ai.load_cases(CASES)
        target = next(case for case in cases if case["answer"] == "BRoll")

        def flip(case, run):
            answer = None if case is target and run == 1 else case["answer"]
            return {"id": case["input"]["id"], "answer": answer, "evidence": []}

        report = score_ai.score(cases, flip, runs=3)
        self.assertEqual(report["wrong"], 0)
        # Abstaining on one run is not a wrong suggestion. Suggesting the wrong label is.
        def lie(case, run):
            answer = "Panel" if case is target and run == 2 else case["answer"]
            return {"id": case["input"]["id"], "answer": answer, "evidence": []}

        lied = score_ai.score(cases, lie, runs=3)
        self.assertGreaterEqual(lied["wrong"], 1)

    def test_unknown_choice_and_invented_file_are_listed(self):
        files = ["broll_crowd_01.mov"]
        outside = tiny("BRoll", files, {"answer": "Keynote", "evidence": files})
        self.assertEqual(outside["kind"], "invalid")
        invented = tiny("BRoll", files, {"answer": "BRoll", "evidence": ["not_a_real_file.mov"]})
        self.assertEqual(invented["kind"], "bad-quote")
        crash = tiny("BRoll", files, {"_fault": "crash"})
        self.assertEqual(crash["kind"], "unsure")

    def test_program_flag_runs_a_command(self):
        code = (
            "import json,sys;"
            "row=json.loads(sys.stdin.readline());"
            "json.dump({'id':row['id'],'answer':None,'evidence':[]}, sys.stdout)"
        )
        report = score_ai.score(
            score_ai.load_cases(CASES)[:2],
            score_ai.program_caller([sys.executable, "-c", code], timeout=10),
            runs=1,
        )
        self.assertEqual(report["wrong"], 0)
        self.assertEqual(report["suggestions"], 0)
        completed = subprocess.run(
            [sys.executable, str(ROOT / "tests" / "score_ai.py"), str(CASES), "--stub", "unsure", "--runs", "1"],
            check=True,
            capture_output=True,
            text=True,
        )
        self.assertIn("wrong: 0", completed.stdout)
        self.assertIn("suggestions: 0", completed.stdout)


if __name__ == "__main__":
    unittest.main()
