# Folder organizer

The organizer renames folders on a contractor disk so each name can be found by search. It can then make one zip per event folder. It does not upload or delete footage, and it moves only shared material and disk speed tests (see below).

Nothing is renamed until you read the plan and answer `y`. A hidden shortcut keeps the old name, so a project that points at the old folder still opens. Camera clip files are never renamed. Card folders and Adobe preview folders are left alone.

## Why the names are not in this repo

The word lists (which events, cities, and contractors exist) come from a rules file on your computer. This repository stays public, so those lists are not stored here. `organize_rules.example.json` is only a shape, with made-up words.

## In Drive Tunnel

Open Drive Tunnel. Click the **ORGANIZE** tab.

1. Drag in your naming steps file once. It is saved on this computer and is not uploaded. Without it, folders can be compressed but not renamed.
2. Pick a folder: move with the arrow keys, open with Enter or Right, go back with Left or Esc, and choose **Organize the folders inside** it. To organize just one folder, highlight it and press `S`: the plan covers its own name and every folder inside it, and nothing beside it. Or press `O` for a Finder window, or drag a folder onto the window. Tab moves between ORGANIZE, FOLDERS and UPLOADS.
3. Read the plan. `skip` means that folder is left alone.
4. Click **Rename these folders**, then click **Yes**.

Old names stay as hidden shortcuts. Click **Put the old names back**, then **Yes**, to undo. The undo record is kept on the computer that did the renaming, not on the disk, so undo on that computer. A drive can be organized again later; undo then goes back one round at a time, newest first. Undo only moves a folder that is the same one the organizer renamed. To upload, open **UPLOADS** and drop the folder.

If this computer has no Google sign-in, Drive Tunnel opens on Organize. Uploads stay closed until you sign in.

## Compress

The list shows the size of each folder and file. Folder sizes are worked out in the background, so `…` means it is still measuring.

To compress one thing, highlight any folder or file in the list, press `C`, then **Yes**. To see what is inside a drive, open it first; a whole drive is never compressed.

To compress every event folder, organize the drive, then press `C` or click **Compress into zip files**, then **Yes**. Each event folder gets one zip beside it with the same name. If you chose an event folder itself, that folder gets the zip.

- Files are stored, not recompressed, so a zip is about the size of its folder. `.DS_Store` and `._` files are left out, and shortcuts stay shortcuts.
- A folder is skipped if it already has a zip, or if the disk would have less than 2 GB left.
- Every file in the zip is compared with the original, byte for byte. The zip gets its name only if all of them match. Until then it ends in `.zip.partial`.
- Esc, twice, stops it and removes the unfinished zip.
- The original always stays.

## Commands

```bash
python3 organize.py import-txt ~/Desktop/Event_Folder_Naming_Steps.txt \
  --out "$HOME/Library/Application Support/drive-tunnel/organize_rules.json"

python3 organize.py plan /Volumes/SSD \
  --rules "$HOME/Library/Application Support/drive-tunnel/organize_rules.json"

python3 organize.py apply /Volumes/SSD
python3 organize.py undo /Volumes/SSD
```

`plan` prints every rename and writes `.drive-tunnel-organize-plan.json` on that disk. Folders it cannot name without guessing are listed as skip and are not renamed. `apply` asks once, then renames only the rows that are ready. The numbers of MOV, MXF, MP4 and all other video, photo and sound files are checked before and after. If they differ, the renames are undone. Unfinished `.zip.partial` files are left where they are. A second plan ignores the old-name shortcuts.

Each renamed folder gets a note named for that folder, `Folder_Name_README.txt`. The drive gets one list named for the disk, `DriveName_Drive_README.txt`. Neither file is called README.txt. `undo` puts the folders back and removes the shortcuts and note files this tool added.

## What a name is made of

From the folder's own name, and from the folders above for the event, year, city, day, stage, camera team and what was filmed (such as Interviews):

`Event_Year_Location_ContentType_Component_Contractor`

The parent also passes down whether the footage is raw or edited. A missing year becomes `YearUnconfirmed`. A top-level event folder with no city becomes `LocationUnconfirmed`. A city, stage, or contractor that is not already written on the folder or above it is not added. If a folder states its own city, day, stage, team or subject, that one is used. A folder for a different event or year takes none of them. A top-level folder that holds more than one kind of media stops at `Event_Year_Location`.

Folders are read from the top down. If you choose an event folder (its name states an event and a year), the folders inside take both from it, and the event folder itself keeps its name. A drive's own name is never used. A subfolder takes the event and year from the nearest folder above that states them clearly, even if that folder is skipped. Files inside camera card folders count toward the kind of media. Two-word search terms are joined, as in `PanelDiscussions`. Words the lists do not cover stay at the end of the name, so nothing is lost. The exceptions are "misc", "stuff", "untitled", "folder" and "new folder", which go once the name says what was filmed. If two folders would then share a name, their number or the old words stay (a mixed top folder still stops at the place). Camera card copies (RED and AVCHD folders too) and ingest or transfer log folders are left alone, along with everything inside them. The folder's old words also stay on the Search line of its note.

Some details:

- `DAY 1`, `Day 01` and `Day one` are read as `Day1`, `Main Stage` as `Mainstage` and `Camera One` as `CameraOne`, when that is on the list. Dates such as `11-06-2025` stay whole.
- A subfolder with a few stills among its clips is still named for the clips (at least 80% of the files).
- Folders inside a template folder, and folders whose name is only six or more digits (cameras make these), are left alone.

Two optional lines in the naming-steps file add what a folder name does not say:

```
Confirmed city: Northstar 2024, Northstar 2025 = Baycity
Written as: Harbor Gala = Harbor_Gala
```

Words with one letter missing, one too many, or one out of place (`Atendees`) are corrected when they are close to a word on your lists or a common event word. The plan shows each correction under its row. To add one, or to stop one, use a third line. The same word on both sides means leave it as it is:

```
Spelling: Brol = BRoll, Atendees = Atendees
```

Of the two lines above, the first gives the city of an event whose folder has none. The second sets how an event is spelled in a name.

## What it moves

The plan shows these as `move`, and undo puts them back.

- Logos, music and sound effects with no event name go into `Shared_MultiEvent_PromotionalAssets`. A hidden shortcut stays at the old place.
- Disk speed test files go into `_NotEventMedia`. They get no shortcut.

Nothing is moved onto something already there, and a folder holding a link to something outside it stays where it is.

## What this does not do yet

It does not sort other loose files or folders into other folders, and it does not delete an original after its zip is checked.

## Preview a clearer layout for any folder (being built)

`python3 tidy.py FOLDER` looks at any folder, not only event footage, and shows a before and after. It moves nothing and renames nothing. It is not in the app yet.

1. Python goes first. Camera cards, websites, code and edit projects stay whole. Look-alike names become one line. Installers, screenshots and names that say nothing are settled without asking.
2. The short list that is left goes to Amazon Ergo 1.0, after a yes. It holds file and folder names, never what is inside a file. `--list` shows the list and sends nothing.
3. Python checks the answer. Anything left out or put in two places goes to To Sort. Years nobody wrote and names that would clash are pointed out.

The same folder is not paid for twice: answers are kept on this Mac in `~/.drive-tunnel-previews.json`, which holds names and can be deleted. The key is read from the keychain (`bedrock-trial`) or `AWS_BEARER_TOKEN_BEDROCK`.

**Ergo is asked only with `--made-up`, which says every name in the folder is made up.** That stays until the owner says real names may go to Amazon.
