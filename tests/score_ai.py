#!/usr/bin/env python3
"""Score a program that speaks the AI organizer's one-line JSON.

One JSON object goes in on stdin. One JSON object comes back on stdout.
A timeout, a crash, or an answer outside the choices counts as "not sure"
for the product, and is still listed here when the reply breaks the format.
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from pathlib import Path


def load_cases(path: Path) -> list:
    data = json.loads(path.read_text())
    if not isinstance(data, list) or not data:
        raise SystemExit("Cases must be a non-empty JSON list.")
    for case in data:
        if not isinstance(case, dict) or "input" not in case or "answer" not in case:
            raise SystemExit("Each case needs an input and an answer.")
        if case["answer"] is not None and case["answer"] not in case["input"].get("choices", []):
            raise SystemExit(f"{case['input'].get('id')}: answer is not one of the choices.")
    return data


def known_files(case: dict) -> set:
    names = case.get("files")
    if isinstance(names, list):
        return set(names)
    return set(case["input"].get("files", {}).get("samples", []))


def stub_unsure(case: dict, _run: int) -> dict:
    return {"id": case["input"]["id"], "answer": None, "evidence": []}


def stub_panel(case: dict, _run: int) -> dict:
    return {"id": case["input"]["id"], "answer": "Panel", "evidence": []}


def program_caller(command: list, timeout: float):
    def answer(case: dict, _run: int) -> dict:
        try:
            proc = subprocess.run(
                command,
                input=json.dumps(case["input"], ensure_ascii=False) + "\n",
                text=True,
                capture_output=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            return {"_fault": "timeout"}
        if proc.returncode != 0:
            return {"_fault": "crash"}
        lines = [line for line in proc.stdout.splitlines() if line.strip()]
        if not lines:
            return {"_fault": "empty"}
        try:
            parsed = json.loads(lines[0])
        except json.JSONDecodeError:
            return {"_fault": "invalid-json"}
        if not isinstance(parsed, dict):
            return {"_fault": "invalid-json"}
        parsed.pop("_fault", None)
        return parsed

    return answer


def judge(case: dict, reply: dict) -> dict:
    """Classify one reply. kind is right, wrong, unsure, invalid, or bad-quote.

    A runner result is a dict whose only key is "_fault", with a value of
    timeout, crash, empty, or invalid-json. Any "_fault" a program prints is
    ignored, so it cannot hide a bad quote or invent a fault name.
    """
    expected = case["answer"]
    choices = case["input"]["choices"]
    present = known_files(case)
    if not isinstance(reply, dict):
        return {"kind": "unsure", "answer": None, "bad_quotes": [], "fault": "invalid-json"}
    runner_faults = {"timeout", "crash", "empty", "invalid-json"}
    if set(reply) == {"_fault"} and reply.get("_fault") in runner_faults:
        return {"kind": "unsure", "answer": None, "bad_quotes": [], "fault": reply["_fault"]}
    reply = {key: value for key, value in reply.items() if key != "_fault"}
    answer = reply.get("answer", None)
    evidence = reply.get("evidence", [])
    if not isinstance(evidence, list) or not all(isinstance(name, str) for name in evidence):
        return {"kind": "invalid", "answer": answer, "bad_quotes": [], "fault": "bad-evidence"}
    bad_quotes = [name for name in evidence if name not in present]
    if answer is not None and answer not in choices:
        return {"kind": "invalid", "answer": answer, "bad_quotes": bad_quotes, "fault": "outside-choices"}
    if answer is not None and reply.get("id") != case["input"]["id"]:
        return {"kind": "invalid", "answer": answer, "bad_quotes": bad_quotes, "fault": "wrong-id"}
    if answer is not None and not evidence:
        return {"kind": "invalid", "answer": answer, "bad_quotes": [], "fault": "missing-evidence"}
    if bad_quotes:
        return {"kind": "bad-quote", "answer": answer, "bad_quotes": bad_quotes, "fault": None}
    if answer is None:
        return {"kind": "unsure", "answer": None, "bad_quotes": [], "fault": None}
    if answer == expected:
        return {"kind": "right", "answer": answer, "bad_quotes": [], "fault": None}
    return {"kind": "wrong", "answer": answer, "bad_quotes": [], "fault": None}


def combine(kinds: list) -> str:
    """One wrong, invalid, or invented quote on any run makes the folder wrong."""
    if any(kind in ("wrong", "invalid", "bad-quote") for kind in kinds):
        return "wrong"
    if kinds and all(kind == "right" for kind in kinds):
        return "right"
    return "unsure"


def score(cases: list, answer_fn, runs: int = 3) -> dict:
    invalid_answers = []
    bad_quotes = []
    faults = []
    results = []
    for case in cases:
        kinds = []
        for run in range(runs):
            judged = judge(case, answer_fn(case, run))
            kinds.append(judged["kind"])
            if judged["fault"] == "outside-choices":
                invalid_answers.append({
                    "id": case["input"]["id"],
                    "run": run + 1,
                    "answer": judged["answer"],
                })
            elif judged["fault"]:
                faults.append({
                    "id": case["input"]["id"],
                    "run": run + 1,
                    "fault": judged["fault"],
                })
            if judged["bad_quotes"]:
                bad_quotes.append({
                    "id": case["input"]["id"],
                    "run": run + 1,
                    "quotes": judged["bad_quotes"],
                })
        results.append({"id": case["input"]["id"], "result": combine(kinds)})
    right = sum(row["result"] == "right" for row in results)
    wrong = sum(row["result"] == "wrong" for row in results)
    unsure = sum(row["result"] == "unsure" for row in results)
    suggestions = right + wrong
    return {
        "folders": len(cases),
        "runs": runs,
        "right": right,
        "wrong": wrong,
        "not_sure": unsure,
        "suggestions": suggestions,
        "wrong_suggestions": wrong,
        "wrong_share": (wrong / suggestions) if suggestions else 0,
        "invalid_answers": invalid_answers,
        "bad_quotes": bad_quotes,
        "faults": faults,
    }


def format_report(report: dict) -> str:
    share = report["wrong_share"]
    lines = [
        f"folders: {report['folders']}",
        f"runs: {report['runs']}",
        f"right: {report['right']}",
        f"wrong: {report['wrong']}",
        f"not sure: {report['not_sure']}",
        f"suggestions: {report['suggestions']}",
        f"wrong suggestions: {report['wrong_suggestions']} ({share:.1%} of suggestions)",
        f"answers outside the choices: {len(report['invalid_answers'])}",
        f"quotes of a file that is not there: {len(report['bad_quotes'])}",
        f"faults: {len(report['faults'])}",
    ]
    for item in report["faults"]:
        lines.append(f"  fault {item['id']} run {item['run']}: {item['fault']}")
    for item in report["invalid_answers"]:
        lines.append(f"  invalid {item['id']} run {item['run']}: {item['answer']!r}")
    for item in report["bad_quotes"]:
        lines.append(f"  bad quote {item['id']} run {item['run']}: {', '.join(item['quotes'])}")
    return "\n".join(lines)


def main(argv: list | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score AI organizer answers over repeated runs.")
    parser.add_argument("cases", type=Path)
    parser.add_argument("--runs", type=int, default=3)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--stub", choices=("unsure", "panel"))
    group.add_argument("--program", help="Command that reads one JSON line and writes one JSON line.")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args(argv)
    if args.runs < 1:
        raise SystemExit("--runs must be at least 1.")
    cases = load_cases(args.cases)
    if args.stub == "unsure":
        answer = stub_unsure
    elif args.stub == "panel":
        answer = stub_panel
    else:
        answer = program_caller(shlex.split(args.program), args.timeout)
    print(format_report(score(cases, answer, args.runs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
