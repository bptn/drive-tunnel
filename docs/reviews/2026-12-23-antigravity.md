# Review of the name-suggestion scorer

Reviewed by Antigravity (Gemini Neon High) on 2026-12-23.
Branch under review: `ai-organizer` at `4dd5818`.
Not a product change. Findings only.

`drive_tunnel.py` and `installer/` were not changed. The held-out final folders are not in this repo. Step 2 has not started.

## Summary

Step 1 is the practice folders and the scorer in `tests/score_ai.py`. Antigravity reviewed it three times. The first two found bugs in how faults and empty evidence were scored. Those were fixed in `87c5b2b` and `4dd5818`. The third review, of `4dd5818`, is a pass. Two small notes stay open and do not block step 1.

Checked before that review, on Python 3.9: `python3 drive_tunnel.py selftest` (ok), `python3 -m unittest discover -s tests` (246 tests, ok), and `no_proxy='*' python3 tests/end_to_end.py` (ok). Python 3.14 is not installed on this machine, so that half of the merge check is still open.

## Done conditions

- A program that always answers "not sure" scores 0 wrong and 0 suggestions.
- A program that always answers "Panel" scores 100 wrong and 0 right. Empty evidence is a fault, so a correct label with no quote does not count.
- An answer outside the choices, and a quote of a file that is not in the folder, are both printed.
- A program cannot hide a bad quote by printing `_fault`.
- The committed names are made up (Northstar, Harbor, Baycity).

## Issues

### Issue 1 -- Severity: nit
- File: tests/score_ai.py:87
- Description: `judge` trusts a runner fault only when the reply is exactly `{"_fault": ...}` and the value is `timeout`, `crash`, `empty`, or `invalid-json`. Membership is tested against a set. If some other caller hands `judge` a sole `_fault` whose value is a list, `value in runner_faults` raises `TypeError`. A program started with `--program` cannot do this, because `program_caller` removes `_fault` before `judge` sees the reply.
- Suggestion: Require the value to be a string before the membership test.
- Status: open, noted for later

### Issue 2 -- Severity: nit
- File: tests/score_ai.py:94
- Description: If `evidence` is missing, null, or a list that is not all strings, `judge` returns `bad-evidence` at once. The folder still counts as wrong, and the fault is printed. An answer such as `Keynote`, or a string quote of a missing file mixed into that list, is not also listed under "answers outside the choices" or "quotes of a file that is not there".
- Suggestion: When the answer is outside the choices, record that even if the evidence is malformed. When evidence is a list, still list the string entries that are not real file names.
- Status: open, noted for later
