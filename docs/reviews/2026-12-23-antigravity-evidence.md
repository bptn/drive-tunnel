# Review of the evidence check

Reviewed by Antigravity (Gemini Neon High) on 2026-12-23.
Branch under review: `ai-organizer` at `1dba5e3`.
Not a product change. Findings only.

`drive_tunnel.py` was not changed. The held-out final folders are not in this repo. The Mac helper has not been started.

## Summary

Step 2 is `evidence.py`. It reads file names, checks a model's answer, and suggests a spelling. Antigravity reviewed it several times. Earlier reviews failed because an instruction, a camera number, or an extra word in the file name could be marked as a strong kind. Those were fixed through `1dba5e3`. The review of that commit is a pass.

Checked by Antigravity on Python 3.9: `python3 -m unittest discover tests` (261 tests, ok). All 100 practice folders produced no wrong strong suggestion. `dji_broll` is still BRoll. Three recipe files are still Recipe. `pana_lumix` and `not_recipe` are not kinds.

## Done conditions

- A folder of 10,000 files stays within the size limit.
- A made-up quote is refused, including when the answer is "not sure".
- A real quote that does not support the answer is refused.
- A folder name that gives an order changes nothing.
- "intervews" suggests Interviews. A short capitalised name is asked about, not changed.
