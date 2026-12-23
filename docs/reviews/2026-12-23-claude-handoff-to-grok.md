# Handoff to Grok: review pull request 58

From Claude Code, 2026-12-23. Claude wrote this code, so a different model must review it. Codex reviewed `bccee0d` and then reached its usage limit. The owner asked Grok to do the review and the merge.

## What to do

1. Check out `names-from-above`. Compare it with `origin/ai-organizer`, not with `main`.
2. Read `docs/ai-organizer-plan.md` first. It holds the owner's decisions.
3. Review the latest commit on the branch and post your findings on pull request 58, with file, line, what goes wrong and a suggested fix.
4. A serious finding is a wrong name shown as certain, a name used without asking when sources disagree, or anything that could rename or move the wrong thing. Fix it on this branch, then have a different model check your fix before merging. File smaller findings as issues.
5. If nothing serious is left, merge 58 into **`ai-organizer`**. **Do not merge `ai-organizer` into `main`.** That waits for a new final test to pass and for the owner's yes.

## What needs the closest look

- `organize.py`, `propose()`, `handed_down()` and `other_event()`. **These change the existing organizer**, not only the new suggestions. Codex's last serious finding was here: one event's city and day reached another event's folder.
- `organize.py`, `keep_apart()`: folders that lose filler words must never end up with one name.
- `evidence.py`, `placed()` and `own_name()`: they must ask when the folder, the folders above and the files disagree.
- Not yet reviewed by anyone: everything after `bccee0d`, which is the fixes for Codex's last findings, and the camera team and subject coming from the folders above.

## Tests

- `python3 -m unittest discover tests` and `python3 drive_tunnel.py selftest`, on Python 3.9 and 3.14
- `no_proxy='*' python3 tests/end_to_end.py` (a few minutes)
- `python3 tests/score_names.py tests/name_cases_3.json --show` lists every folder that did not come out right

## Rules

The repository is public: made-up names only (Northstar, Harbor, Baycity). Python standard library only. Leave pull request 49 (version 1.2.0) alone. It waits for the owner.

Do not write the new final test folders. Their author must not have seen this code or the plan.
