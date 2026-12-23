#!/usr/bin/env python3
"""Score name suggestions against made-up drives: python3 tests/score_names.py CASES.json [--show].

Each case is a small drive, one folder to judge and the parts its name should have. The whole name is scored.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import evidence
import organize

RULES = {
    "events": ["Northstar", "Harbor", "Summit Gala"],
    "locations": ["Baycity", "Lakeside"],
    "content_types": ["Video", "Photos", "Audio", "PromotionalAssets"],
    "components": ["Mainstage", "Lounge", "Day1", "Day2", "Day3", "Broll", "Interviews", "Panel Discussions", "Keynotes"],
    "contractors": ["CameraOne", "CameraTwo"],
    "shared_words": ["logo", "logos", "music", "sound effect", "sound effects"],
}
PLACES = {"Mainstage", "Lounge", "Day1", "Day2", "Day3"}


def parts_of(name: str) -> dict:
    """What a finished folder name claims."""
    facts = organize.own_facts(name, RULES)
    return {"event": set(facts["events"]), "year": set(facts["years"]), "city": set(facts["locations"]),
            "format": set(facts["contents"]), "stage_day": {word for word in facts["components"] if word in PLACES},
            "kind": {word for word in facts["components"] if word not in PLACES}, "team": set(facts["contractors"])}


def as_set(value) -> set:
    return set(value) if isinstance(value, (list, set)) else {value} if value else set()


def judge(case: dict, row: dict) -> tuple:
    """(result, what was wrong). A name with a false part is wrong. One that only leaves a part out is short."""
    wanted, got = case["parts"], parts_of(row["suggested"])
    false = [f"{key}: {', '.join(sorted(as_set(got[key]) - as_set(wanted.get(key))))}"
             for key in got if as_set(got[key]) - as_set(wanted.get(key))]
    missing = [f"{key}: {', '.join(sorted(as_set(wanted.get(key)) - as_set(got[key])))}"
               for key in got if as_set(wanted.get(key)) - as_set(got[key])]
    offered = row["status"] in ("strong", "weak")
    if case["want"] == "name":
        if not offered:
            return ("asked" if row["status"] in ("ask", "mixed") else "missed"), missing
        return ("wrong", false) if false else ("short", missing) if missing else ("right", [])
    if case["want"] == "ask":
        return ("right", []) if row["status"] in ("ask", "mixed") else ("should ask", false) if offered else ("missed", [])
    return ("wrong", false) if offered and false else ("right", [])


def run(cases: list) -> list:
    results = []
    for case in cases:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "Drive"
            for folder, names in case["tree"].items():
                (root / folder).mkdir(parents=True, exist_ok=True)
                for name in names:
                    (root / folder / name).touch()
            rows = {row["path"]: row for row in evidence.suggestions(root, RULES)}
            row = rows.get(case["target"]) or evidence.result("nothing", why="The organizer leaves this folder alone.",
                                                               suggested="", today="")
        results.append((case, row, *judge(case, row)))
    return results


def report(results: list) -> str:
    offered = [entry for entry in results if entry[1]["status"] in ("strong", "weak")]
    wrong = [entry for entry in offered if entry[2] in ("wrong", "should ask")]
    named = [entry for entry in results if entry[0]["want"] == "name"]
    right = sum(entry[2] == "right" for entry in named)
    quiet = [entry for entry in results if entry[0]["want"] == "nothing"]
    asks = [entry for entry in results if entry[0]["want"] == "ask"]
    lines = [
        f"Folders: {len(results)}. Names suggested: {len(offered)}.",
        f"Wrong suggestions: {len(wrong)}, of them strong: {sum(entry[1]['status'] == 'strong' for entry in wrong)}.",
        f"Folders that have a right name: {len(named)}. Got it: {right}. {dict(Counter(entry[2] for entry in named))}",
        f"Folders with nothing to say: {len(quiet)}. Left alone or named truthfully: {sum(e[2] == 'right' for e in quiet)}.",
        f"Folders to ask about: {len(asks)}. Asked: {sum(e[2] == 'right' for e in asks)}.",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--show", action="store_true", help="list every folder that did not come out right")
    args = parser.parse_args()
    results = run(json.loads(args.cases.read_text(encoding="utf-8")))
    print(report(results))
    if args.show:
        for case, row, outcome, detail in results:
            if outcome != "right":
                print(f"\n{case['id']} {outcome} [{row['status']}] {case['target']}  ->  {row['suggested']}\n"
                      f"   {row['why']}\n   {'; '.join(detail)} | wanted {case['want']}: {case['why']}\n"
                      f"   {case['tree'].get(case['target'], ['(subfolders)'])[:4]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
