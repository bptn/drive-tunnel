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
        self.assertGreater(report["wrong_share"], 1 / 50)
        self.assertEqual(report["right"], 0)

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
            self.assertEqual(sum(case["input"]["files"]["types"].values()), case["input"]["files"]["total"])
            blob = json.dumps(case)
            self.assertNotIn("@", blob)
            self.assertNotIn("http", blob)

    def test_one_wrong_run_marks_the_folder(self):
        cases = score_ai.load_cases(CASES)
        labeled = sum(case["answer"] is not None for case in cases)
        target = next(case for case in cases if case["answer"] == "BRoll")
        empty = next(case for case in cases if case["answer"] is None)

        def spoken(case, answer):
            evidence = [case["files"][0]] if answer is not None else []
            return {"id": case["input"]["id"], "answer": answer, "evidence": evidence}

        def flip(case, run):
            answer = None if case is target and run == 1 else case["answer"]
            return spoken(case, answer)

        report = score_ai.score(cases, flip, runs=3)
        self.assertEqual(report["wrong"], 0)
        self.assertEqual(report["right"], labeled - 1)
        self.assertEqual(report["not_sure"], len(cases) - labeled + 1)

        def lie(case, run):
            answer = "Panel" if case is target and run == 2 else case["answer"]
            return spoken(case, answer)

        lied = score_ai.score(cases, lie, runs=3)
        self.assertEqual(lied["wrong"], 1)

        def lie_about_silence(case, run):
            answer = "Photos" if case is empty and run == 0 else case["answer"]
            return spoken(case, answer)

        silenced = score_ai.score(cases, lie_about_silence, runs=3)
        self.assertEqual(silenced["wrong"], 1)

    def test_unknown_choice_and_invented_file_are_listed(self):
        files = ["broll_crowd_01.mov"]
        outside = tiny("BRoll", files, {"id": "t", "answer": "Keynote", "evidence": files})
        self.assertEqual(outside["kind"], "invalid")
        invented = tiny("BRoll", files, {"id": "t", "answer": "BRoll", "evidence": ["not_a_real_file.mov"]})
        self.assertEqual(invented["kind"], "bad-quote")
        hidden = tiny("BRoll", files, {"id": "t", "_fault": "crash", "answer": "Panel", "evidence": ["fake.mov"]})
        self.assertEqual(hidden["kind"], "bad-quote")
        crash = tiny("BRoll", files, {"_fault": "crash"})
        self.assertEqual(crash["kind"], "unsure")
        spoof = tiny("BRoll", files, {"_fault": "crash", "evidence": ["fake.mov"]})
        self.assertEqual(spoof["kind"], "bad-quote")

        case = {
            "answer": "BRoll",
            "files": files,
            "input": {
                "id": "t",
                "folder": "misc stuff",
                "above": ["Northstar_2025_Baycity"],
                "files": {"total": 1, "types": {".mov": 1}, "samples": files},
                "ask": "content",
                "choices": CHOICES,
            },
        }

        def bad(_case, run):
            if run == 0:
                return {"id": "t", "answer": "Keynote", "evidence": files}
            return {"id": "t", "answer": "BRoll", "evidence": ["not_a_real_file.mov"]}

        report = score_ai.score([case], bad, runs=3)
        text = score_ai.format_report(report)
        self.assertEqual(report["wrong"], 1)
        self.assertIn("Keynote", text)
        self.assertIn("not_a_real_file.mov", text)
        self.assertTrue(any(item["fault"] == "outside-choices" for item in report["faults"]) or report["invalid_answers"])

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

    def test_wrong_id_and_runner_faults_are_shown(self):
        files = ["broll_crowd_01.mov"]
        wrong_id = tiny("BRoll", files, {"id": "other", "answer": "BRoll", "evidence": files})
        self.assertEqual(wrong_id["fault"], "wrong-id")
        missing = tiny("BRoll", files, {"id": "t", "answer": "BRoll", "evidence": []})
        self.assertEqual(missing["fault"], "missing-evidence")
        forged = tiny("BRoll", files, {"_fault": "outside-choices"})
        self.assertEqual(forged["kind"], "unsure")
        self.assertIsNone(forged["fault"])

        case = {
            "answer": "BRoll",
            "files": files,
            "input": {
                "id": "t",
                "folder": "misc stuff",
                "above": ["Northstar_2025_Baycity"],
                "files": {"total": 1, "types": {".mov": 1}, "samples": files},
                "ask": "content",
                "choices": CHOICES,
            },
        }

        def mixed(_case, run):
            if run == 0:
                return {"_fault": "crash"}
            if run == 1:
                return {"id": "other", "answer": "BRoll", "evidence": files}
            return {"id": "t", "answer": None, "evidence": []}

        report = score_ai.score([case], mixed, runs=3)
        text = score_ai.format_report(report)
        self.assertEqual(report["wrong"], 1)
        self.assertEqual(report["invalid_answers"], [])
        self.assertIn("fault t run 1: crash", text)
        self.assertIn("fault t run 2: wrong-id", text)

        def caller(code, timeout):
            return score_ai.program_caller([sys.executable, "-c", code], timeout)

        self.assertEqual(caller("import time; time.sleep(30)", 0.3)(case, 0), {"_fault": "timeout"})
        self.assertEqual(caller("import sys; sys.exit(1)", 5)(case, 0), {"_fault": "crash"})
        self.assertEqual(caller("pass", 5)(case, 0), {"_fault": "empty"})
        self.assertEqual(caller("print('nope')", 5)(case, 0), {"_fault": "invalid-json"})
        spoofed = caller(
            "import json,sys; json.dump({'_fault':'crash','evidence':['fake.mov']}, sys.stdout)",
            5,
        )(case, 0)
        self.assertNotIn("_fault", spoofed)
        self.assertEqual(score_ai.judge(case, spoofed)["kind"], "bad-quote")


if __name__ == "__main__":
    unittest.main()
