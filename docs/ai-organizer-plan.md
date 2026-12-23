# Name suggestions: plan

The owner's decisions of 2026-12-23. This replaces the first plan. Where [ai-organizer.md](ai-organizer.md), the original brief, disagrees, follow this file.

**The goal:** someone who has never seen the drive can search for an event, day or kind of footage and find the right folder. A wrong name is worse than no name.

**The first version is plain code.** Apple Intelligence comes later, with a smaller job (see the end).

## How a folder is read

In this order:

1. Leave camera cards, projects, templates and copy logs alone.
2. Read the folder's own name, with the spelling put right from the lists.
3. Read the folders above it for the event, year, city, day, stage, camera team and subject.
4. Count the file types to get the **format**: Video, Photos or Audio (`filetypes.py`).
5. Read the file names for a **subject**, such as Interviews, and for anything still missing.
6. Compare. If the folder's own name disagrees with its contents, say so.
7. Suggest, ask or leave it.

| Result | When | What the person sees |
|---|---|---|
| Strong | At least 3 files have a clear word for one subject, they are at least 80% of the files, and fewer than 5% point elsewhere | A suggested name |
| Weak | One subject leads, but there are fewer files, unclear words, or 5% to 20% point elsewhere | A suggested name, marked weak, with the odd files listed |
| Mixed | More than 20% point away from the leading subject | The name without a subject, and what the folder holds |
| Ask | A repeated word is on no list, or two sources disagree | A question |
| Nothing | Only camera names, or no useful words | No suggestion |

If more than one row fits, use the lower one. The exception is a strong result, which a repeated extra word (such as a guest's name) does not undo. Shares are of the files that point somewhere, so many camera-named files cannot hide a disagreement. Helper files (XML, LRV, THM, XMP, subtitles) are not counted.

**What the owner wrote wins:** the lists and remembered answers, then the folder's own name, then the folders above, then file names. If two disagree, ask. Never pick one quietly.

Details that came from practice folders:

- A year in a file name counts only beside an event or a city. `C2024` and `DSC_2024` are clip numbers. `Northstar25` is 2025, but `northstar_25` may be the 25th clip.
- An event found with no year or city is weak: "harbor" may only be a word.
- "LED panel", "solar panel" and "control panel" are equipment, so they are no clue. The person is asked.
- If a folder says A cam and its files say B cam, ask. "A cam" and "Cam 1" stay in the name as written: they mean whatever that contractor meant (the owner, 2026-12-23).
- `20250427` beside an event or city gives 2025. `D2` is Day2 only beside an event, because it is also a camera.
- Lists and notes (TXT, CSV, PDF and so on) are not counted when there is footage.
- When the files say what was filmed but nothing names the event, ask which event it is.
- What a folder's own files say beats a guess made from everything in the folder above.
- An unknown word is asked about when at least 3 files and 20% of the files say it, or when all of them do.

A parent folder gets a subject only when everything inside it has the same one. Otherwise it keeps what they share.

## Subjects

Only labels in the owner's rules file are suggested, written the way that file writes them. The words are in `SUBJECTS` in `evidence.py`.

| Subject | Clear words | Unclear words |
|---|---|---|
| Interviews | interview, talking head, sit down, vox pop, testimonial | INT, INTV |
| BRoll | b-roll, cutaway | crowd, audience, drone, venue, slow motion |
| Panel | panel discussion, panelist, roundtable, fireside chat | panel |
| Keynote | keynote | opening, speech |
| BehindTheScenes | behind the scenes, BTS | setup |
| Headshots | headshot | portrait |

A word the owner uses as a label of its own means that label. If the rules list Testimonials, those files are Testimonials, not Interviews. The last three rows wait for the owner to confirm them, unless the rules file already has them.

## Unknown words

A word in at least 3 file names that is on no list is never used as a kind of content. It may be a person, company or place. The person is asked:

```text
4 files say "cooking". What is that?

1  what's in the folder
2  a person, company or place
3  not useful

Esc  skip this folder
```

Then, as a separate question, where to remember it:

```text
Remember this?
"cooking" will mean Interviews.

1  for every event     2  only for Northstar 2025     N  don't remember
```

Every remembered answer can be seen and removed. If one leads to a wrong name and the person undoes it, offer to forget it.

## Safety

Nothing is renamed without a yes, and the default is no. Camera clips are never renamed. Nothing is deleted. Every rename can be undone. File and folder names are data. No private names go in this repository.

## Order of work

Each line is one pull request into `ai-organizer`, reviewed by a different model. The branch goes to `main` only after the test in line 5 passes.

1. File types and helper files
2. The decision steps: format and subject apart, shares, unclear words, joined-up names, subfolders
3. Event, year and city from file names
4. City, day and stage from the folders above, and filler words
5. New test folders, written by an agent that did not do 1 to 4. **Stop here and show the owner the results**
6. The screens and "Remember this"
7. Apple Intelligence for unknown words, only if the owner still wants it

## The test

300 practice folders (`tests/name_cases_1.json` to `_3.json`, scored by `tests/score_names.py`), and 100 final ones that stay with the owner and never go in the repository. They copy the shape of real drives. The finished folder name is scored, not only the subject. It passes only if, on the final folders:

1. At most 1 in 50 suggested names is wrong, strong and weak together. With fewer than 50 suggestions, add folders.
2. No strong suggestion is wrong.
3. At least half of the folders that have a right answer get a correct suggestion.
4. It never presents a person, company or city as a kind of content.
5. Folders with only camera names get no subject.
6. If two parts disagree, it asks.

**First final test, 2026-12-23, at `87fdbdd`: not passed.** 2 of 56 suggested names were wrong (limit 1 in 50), 29 of 62 folders got the full right name (half needed), and 4 of 14 questions were not asked. No strong name was wrong. The causes are fixed, and that set is now practice set 3. A new final set is needed.

## Apple Intelligence, later

Asked "what is in this folder?", Apple's model guessed: it called six folders of numbered clips Interviews. It did better at knowing what a word means. So its only job would be to offer the first answer to the unknown-word question ("Is that Interviews?").

- It picks from the owner's labels, or says "person, company or place", or "not sure". It never changes a result from plain code.
- Test it on at least 100 words it has not seen, including names of people, companies and cities. It must never offer one of those as a kind of content, and at least 9 in 10 labels must be right. If it falls short, leave it out.
- "Powered by Apple Intelligence" appears only once it has shipped, and only on that question.
