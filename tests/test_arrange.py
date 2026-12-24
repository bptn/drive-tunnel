import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import arrange  # noqa: E402
import tidy  # noqa: E402


class Moving(unittest.TestCase):
    place = None  # another disk, for the exFAT round

    def setUp(self):
        # On exFAT a Mac cannot always delete a folder with an accent in its name, whoever made it. That disk is thrown away.
        base = Path(tempfile.mkdtemp(dir=self.place)).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=bool(self.place))
        self.root = base / "Work"
        self.root.mkdir()
        for module, name, value in ((arrange, "RECORDS", base / "records"), (tidy, "SAVED", base / "saved.json")):
            patch = mock.patch.object(module, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def replug(self):
        """Eject the disk and plug it in again. On the Mac's own disk there is nothing to do."""

    def make(self, *names):
        for name in names:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(name)

    def files(self):
        return {str(path.relative_to(self.root)): path.read_text() for path in self.root.rglob("*")
                if path.is_file() and not path.name.startswith("._")}

    def tree(self):
        return sorted(str(path.relative_to(self.root)) for path in self.root.rglob("*") if not path.name.startswith("._"))

    def preview(self, answer):
        return tidy.plan(self.root, ask=lambda text: (answer, 1, 1), agree=lambda items, text: True)

    def go(self, answer):
        result = self.preview(answer)
        moves, stays = arrange.plan_moves(self.root, result)
        return arrange.apply(self.root, moves, result["root_mark"]), stays

    def test_files_move_and_go_back_exactly(self):
        self.make("lisbon ticket.pdf", "stuff/lisbon hotel.pdf", "stuff/deep/banana bread.docx", "zoom.pkg", "Cottage/IMG_1.jpg")
        before, files = self.tree(), self.files()
        count, stays = self.go("Lisbon: 1, 2\nRecipes: 3\nPhotos: 4\nLisbon: 5")
        self.assertEqual(stays, [])
        self.assertGreater(count, 3)
        self.assertEqual(sorted(self.files().values()), sorted(files.values()))
        self.assertFalse((self.root / "stuff").exists())  # nothing was left in it
        self.assertTrue((self.root / "Installers/zoom.pkg").is_file())
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual((self.tree(), self.files()), (before, files))
        with self.assertRaises(SystemExit):
            arrange.undo(self.root)

    def test_event_folders_get_their_full_name_and_go_back(self):
        self.make("Northstar 2024 Harbor photos/NS_001.jpg", "Northstar 2024 Harbor photos/NS_002.jpg", "talk.mov")
        before, top = self.tree(), "Northstar_2024_Harbor"
        _count, stays = self.go(f"{top}/Day 1: 1\n{top}: 2")  # files are listed before folders
        self.assertEqual((stays, sorted(self.files())), ([], [f"{top}/{top}_Photos/NS_001.jpg", f"{top}/{top}_Photos/NS_002.jpg",
                                                              f"{top}/{top}_Video_Day1/talk.mov"]))
        self.assertEqual(tidy.prepare(self.root)["rest"], [])  # in order now, so the next time nothing is sent
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual(self.tree(), before)

    def test_nothing_is_ever_overwritten(self):
        self.make("one/plan.pdf", "one/x.mov", "two/plan.pdf", "two/y.mov", "All/x.mov")
        files = self.files()
        with mock.patch.object(tidy, "keep_apart"):  # the guard on its own
            _count, stays = self.go("All: 1-5")
        self.assertEqual(sorted(self.files().values()), sorted(files.values()))
        self.assertEqual({path for path, _why in stays}, {"one/plan.pdf", "two/plan.pdf", "one/x.mov"})
        self.assertIn("All/y.mov", self.files())
        self.assertIn("one/plan.pdf", self.files())
        self.assertEqual(self.files()["All/x.mov"], "All/x.mov")

    def test_same_names_all_move_and_stay_apart(self):
        top = "Northstar_2025_Baycity"
        self.make(*(f"Card {card}/{name}" for card in "AB" for name in ("C0001.MP4", "C0001.XML", "C0002.MP4")), "C0001.MP4",
                  "Cam 1/Selects/P1.jpg", "Cam 2/Selects/P1.jpg", "Cam 3/Selects/P1.jpg", "one/plan.pdf", "two/plan.pdf", "All/x.pdf",
                  "one/x.pdf")
        before, files = self.tree(), self.files()
        result = tidy.prepare(self.root)
        for item in result["items"]:
            name = item["names"][0]
            item["by"], item["folder_to"] = "ergo", (f"{top}/Photos" if name == "Selects" or name.endswith("jpg") else
                                                     "All" if name.endswith("pdf") or name == "All" else f"{top}/Video")
        tidy.name_events(result["items"], "Work")
        tidy.keep_apart(result["items"], "Work")
        moves, stays = arrange.plan_moves(self.root, result)
        self.assertEqual(stays, [])
        arrange.apply(self.root, moves, result["root_mark"])
        now = self.files()
        self.assertEqual(sorted(now.values()), sorted(files.values()))
        self.assertEqual(sorted(Path(path).name for path in now), sorted(Path(path).name for path in files))
        for path, was in now.items():  # nothing is left behind, and what came together is together
            if was.startswith("Card A/"):
                self.assertTrue(path.startswith(f"{top}/{top}_Video"), path)
                self.assertIn("Card_A", path)
        self.assertEqual(len({str(Path(path).parent) for path, was in now.items() if "Selects" in was}), 3)
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual((self.tree(), self.files()), (before, files))

    def apart(self, root, to):
        result = tidy.prepare(root)
        for item in result["items"]:
            item["by"], item["folder_to"] = "ergo", to
        tidy.name_events(result["items"], root.name)
        tidy.keep_apart(result["items"], root.name, root)
        moves, stays = arrange.plan_moves(root, result)
        self.assertEqual([stay for stay in stays if "same name" in stay[1]], [])
        arrange.apply(root, moves, result["root_mark"])
        return stays

    def test_awkward_names_still_keep_apart(self):
        long = "n" * 250
        self.make("long/a.txt", f"{long}/a.txt", f"x/{long}/a.txt", "A/Caf\u00e9/b.txt", "B/Cafe\u0301/b.txt")
        files = self.files()
        self.apart(self.root, "All")
        self.assertEqual(sorted(self.files().values()), sorted(files.values()))
        self.assertTrue(all(path.startswith("All/") for path in self.files()))

    def test_a_shortcut_in_the_way_is_stepped_around(self):
        self.make("one/x.pdf", "two/x.pdf", "one/y.pdf", "All/z.pdf")
        try:
            (self.root / "All/one").symlink_to(self.root / "All")
        except OSError:
            self.skipTest("no shortcuts on this disk")
        result = tidy.prepare(self.root)
        for item in result["items"]:
            item["by"], item["folder_to"] = "ergo", "All"
        tidy.keep_apart(result["items"], "Work", self.root)
        self.assertNotIn("All/one", {item["folder_to"] for item in result["items"]})

    def test_clips_put_right_into_the_chosen_event_get_its_name(self):
        name = "Northstar_2025_Baycity"
        self.make(*(f"{name}/Card {card}/{file}" for card in "AB" for file in ("C1.MP4", "plan.pdf")))
        root = self.root / name
        result = tidy.prepare(root)
        items = [{**result["items"][0], "folder": False, "why": "", "where": f"Card {card}", "names": ["C1.MP4"], "folder_to": ""} for card in "AB"]
        tidy.keep_apart(items, name, root)
        self.assertEqual([item["folder_to"] for item in items], [f"{name}_Video_Card_A", f"{name}_Video_Card_B"])

    def sort(self, root, *places):
        """A preview where these patterns decide, as Ergo would. Returns (result, moves, stays)."""
        result = tidy.prepare(root)
        for item in result["items"]:
            if item["folder_to"] is None:
                path = f"{item['where']}/{item['names'][0]}".strip("/")
                item["by"], item["folder_to"] = "ergo", next((to for part, to in places if part in path), "To Sort")
        result["new_name"] = tidy.new_name(root, result["items"], result["shortcuts"])
        result["inside"] = arrange.held(root)
        called = result["new_name"] or result["name"]
        tidy.name_events(result["items"], called)
        tidy.keep_apart(result["items"], called, root)
        moves, stays = arrange.plan_moves(root, result)
        return result, moves, stays

    EVENT_FILES = ("Day 1/C0001.MP4", "Day 2/C0001.MP4", "Photos/P1.jpg", "Photos/plan.docx", "run of show.pdf")
    EVENT = "Northstar_2025_Baycity"
    PLACES = (("Day 1", f"{EVENT}/Video/Day 1"), ("Day 2", f"{EVENT}/Video/Day 2"), ("Photos", f"{EVENT}/Photos"), ("", f"{EVENT}/Documents"))

    def test_the_folders_that_are_there_get_the_new_names(self):
        self.make(*(f"SSD/Northstar 2025 Baycity/{name}" for name in (*self.EVENT_FILES, "passport scan.pdf")))
        before, files, top = self.tree(), self.files(), self.root / "SSD"
        kept = {name: (top / "Northstar 2025 Baycity" / name).stat().st_ino for name in ("", "Photos", "Day 1")}
        result, moves, stays = self.sort(top, *self.PLACES)
        self.assertEqual(stays, [])
        self.assertIn("Northstar 2025 Baycity becomes Northstar_2025_Baycity", " ".join(tidy.sections(result, stays, moves)["notes"]))
        self.assertNotIn("Northstar 2025 Baycity/", "\n".join(tidy.sections(result, stays, moves)["after"]))
        arrange.apply(top, moves, result["root_mark"])
        self.assertEqual(self.seen(top), [self.EVENT])
        if not self.place:  # exFAT can give out new numbers
            for name, now in (("", ""), ("Photos", f"{self.EVENT}_Photos"), ("Day 1", f"{self.EVENT}_Video/{self.EVENT}_Video_Day1")):
                self.assertEqual((top / self.EVENT / now).stat().st_ino, kept[name], now)
        self.assertTrue((top / self.EVENT / "passport scan.pdf").is_file())  # private: it was not touched
        self.assertEqual(arrange.undo(top), [])
        self.assertEqual((self.tree(), self.files()), (before, files))

    def test_the_chosen_folder_gets_its_name_too_if_it_is_the_event(self):
        for name, new in (("Northstar 2025 Baycity", self.EVENT), ("Northstar footage", self.EVENT), ("MISC", ""), (self.EVENT, "")):
            self.make(*(f"SSD/{name}/{file}" for file in self.EVENT_FILES))
            before, files, top = self.tree(), self.files(), self.root / "SSD" / name
            result, moves, stays = self.sort(top, *self.PLACES)
            self.assertEqual((result["new_name"], stays), (new, []))
            count = arrange.apply(top, moves, result["root_mark"], name=new, inside=result["inside"])
            self.assertEqual(count, len(moves) + bool(new))
            now = arrange.new_place(top, new)
            self.assertEqual(self.seen(self.root / "SSD"), [new or name])
            inside = now if new or name == self.EVENT else now / self.EVENT
            self.assertEqual(self.seen(inside), [f"{self.EVENT}_{kind}" for kind in ("Documents", "Photos", "Video")])
            self.assertEqual(sorted(self.files().values()), sorted(files.values()))
            self.assertEqual(arrange.undo(now), [])
            self.assertEqual((self.tree(), self.files()), (before, files))
            shutil.rmtree(self.root / "SSD")

    def test_a_card_with_only_photos_is_not_called_video(self):
        top = self.root / "SSD/Northstar 2025 Baycity"
        for clip, name, empty in ((None, "Photos_Raw", True), ("C1.MP4", "Video_RawFootage", True), (None, "Photos_Raw_Card", False)):
            card = "SSD/Northstar 2025 Baycity/Northstar 2025 Raw Photos/DCIM"
            self.make(f"{card}/100CAM/_A1.CR3", f"{card}/100CAM/_A2.CR3", f"{card}/MSC/M1.CTG", *([f"{card}/100CAM/{clip}"] if clip else []),
                      "SSD/Northstar 2025 Baycity/RAW & JPEG/_B1.RAF", "SSD/Northstar 2025 Baycity/RAW & JPEG/_B1.JPG")
            if empty:  # beside DCIM, so DCIM is the card. Without it, the folder around DCIM is
                (top / "Northstar 2025 Raw Photos/MISC").mkdir()
            before = self.tree()
            result, moves, stays = self.sort(top, ("", f"{self.EVENT}_Raw_Photos"))
            self.assertEqual(stays, [])
            arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"])
            now = self.root / "SSD" / self.EVENT
            place = next(now.rglob("100CAM")).parent
            self.assertTrue(place.name.startswith(f"{self.EVENT}_{name}") and place.name.endswith("_DCIM"), place.name)
            self.assertEqual(list(now.rglob("DCIM")), [])
            if not clip and empty:
                self.assertEqual(place.parent, now / f"{self.EVENT}_Photos_Raw")
            self.assertEqual(arrange.undo(now), [])
            self.assertEqual(self.tree(), before)
            shutil.rmtree(self.root / "SSD")

    def test_every_dcim_says_which_card_it_was(self):
        self.make("Card 1/DCIM/100CAM/C1.MP4", "Card 2/DCIM/100CAM/C1.MP4", "Card 3/PRIVATE/M4ROOT/CLIP/C1.MP4",
                  "Card 4/DCIM/100CAM/C1.MP4", "Card 4/notes.txt", "Card 5/DCIM/100CAM/C1.MP4", "Card 5/notes.txt")
        before, files = self.tree(), self.files()
        result, moves, stays = self.sort(self.root, ("notes", f"{self.EVENT}/Documents"), ("", f"{self.EVENT}/Raw Footage"))
        self.assertEqual(stays, [])
        arrange.apply(self.root, moves, result["root_mark"])
        raw = f"{self.EVENT}_Video_RawFootage_Card"
        self.assertEqual(sorted(path.parent.name for path in self.root.rglob("100CAM")),
                         [f"{raw}_1_DCIM", f"{raw}_2_DCIM", f"{raw}_4_DCIM", f"{raw}_5_DCIM"])
        self.assertEqual(next(self.root.rglob("PRIVATE")).parent.name, f"{raw}_3")  # editing programs need that name
        self.assertEqual(sorted(self.files().values()), sorted(files.values()))
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual((self.tree(), self.files()), (before, files))

    def test_dcim_in_a_website_keeps_its_name(self):
        self.make("site/index.html", "site/DCIM/logo.jpg", "site/css/a.css")
        result = tidy.prepare(self.root)
        for item in result["items"]:
            item.update(by="ergo", folder_to=self.EVENT, lands=f"{self.EVENT}/{self.EVENT}_Site")
        moves, _stays = arrange.plan_moves(self.root, result)
        self.assertEqual([one["to"] for one in moves], [f"{self.EVENT}/{self.EVENT}_Site"])

    def test_a_card_that_changes_while_another_moves_stops_it(self):
        self.make(*(f"Card {n}/{part}/100CAM/C1.MP4" for n in (1, 2) for part in ("DCIM", "PRIVATE")))
        before = self.tree()
        result, moves, _stays = self.sort(self.root, ("", f"{self.EVENT}/Raw Footage"))
        late = self.root / "Card 2/PRIVATE/late.xml"
        with self.assertRaisesRegex(SystemExit, "changed since the preview"):
            arrange.apply(self.root, moves, result["root_mark"], lambda done, _all: late.write_text("late") if done == 1 else None)
        late.unlink()
        self.assertEqual(self.tree(), before)

    def test_an_event_of_only_photo_cards_is_not_one_card(self):
        self.make("a/DCIM/100CAM/P1.CR3", "a/notes.txt", "b/DCIM/100CAM/P1.CR3", "b/notes.txt")
        result, moves, _stays = self.sort(self.root, ("notes", "Papers"), ("", self.EVENT))
        arrange.apply(self.root, moves, result["root_mark"])
        self.assertEqual(self.seen(self.root / self.EVENT), [f"{self.EVENT}_Photos_Raw_A_DCIM", f"{self.EVENT}_Photos_Raw_B_DCIM"])
        self.assertNotIn(self.EVENT, [item["names"][0] for item in tidy.prepare(self.root)["rest"]])
        self.assertEqual(tidy.prepare(self.root / self.EVENT)["rest"], [])

    def test_every_new_dcim_name_is_shown_and_the_next_sort_leaves_it_alone(self):
        self.make(*(f"Card {n}/DCIM/{part}" for n in range(1, 9) for part in ("100CAM/C1.MP4", "MSC/M1.CTG")))
        result, moves, stays = self.sort(self.root, ("", f"{self.EVENT}/Raw Footage"))
        shown = "\n".join(tidy.sections(result, stays, moves)["after"])
        for n in range(1, 9):
            self.assertIn(f"DCIM in it becomes {self.EVENT}_Video_RawFootage_Card_{n}_DCIM", shown)
        arrange.apply(self.root, moves, result["root_mark"])
        self.assertEqual(tidy.prepare(self.root)["rest"], [])
        with self.assertRaises(tidy.Trouble):
            tidy.prepare(next(self.root.rglob("*_Card_1_DCIM")))

    def test_a_chosen_folder_keeps_its_name_when_that_is_safer(self):
        self.make(*(f"SSD/Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES), f"SSD/{self.EVENT}/other.txt")
        top = self.root / "SSD/Northstar 2025 Baycity"
        self.assertEqual(self.sort(top, *self.PLACES)[0]["new_name"], "")  # that name is taken
        shutil.rmtree(self.root / "SSD" / self.EVENT)
        self.assertEqual(self.sort(top, *self.PLACES)[0]["new_name"], self.EVENT)
        with mock.patch.object(Path, "home", return_value=self.root / "SSD"):
            self.assertEqual(self.sort(top, *self.PLACES)[0]["new_name"], "")
        try:
            (self.root / "SSD/old name").symlink_to(top)
        except OSError:
            return  # no shortcuts on this disk
        self.assertEqual(self.sort(top, *self.PLACES)[0]["new_name"], "")
        (self.root / "SSD/old name").unlink()
        (self.root / "SSD/latest").symlink_to(top / "Photos")
        self.assertEqual(self.sort(top, *self.PLACES)[0]["new_name"], "")
        (self.root / "SSD/latest").unlink()
        (self.root / "SSD" / self.EVENT).symlink_to(self.root / "gone")
        self.assertEqual(self.sort(top, *self.PLACES)[0]["new_name"], "")

    def test_a_name_taken_meanwhile_leaves_the_folder_its_own(self):
        self.make(*(f"SSD/Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES))
        before, top = self.tree(), self.root / "SSD/Northstar 2025 Baycity"
        result, moves, _stays = self.sort(top, *self.PLACES)
        (self.root / "SSD" / self.EVENT).mkdir()
        self.assertEqual(arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"]), len(moves))
        self.assertEqual(arrange.new_place(top, self.EVENT), top)
        self.assertEqual(arrange.undo(top), [])
        (self.root / "SSD" / self.EVENT).rmdir()
        self.assertEqual(self.tree(), before)

    def seen(self, folder):
        return sorted(name for name in os.listdir(folder) if not name.startswith("._"))

    def test_a_change_inside_a_folder_that_gets_a_new_name_stops_it(self):
        for where, name in (("SSD", "Northstar 2025 Baycity"), ("SSD/Northstar 2025 Baycity", "")):
            for change in ("new", "other"):
                self.make(*(f"SSD/Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES))
                top = self.root / where
                result, moves, _stays = self.sort(top, *self.PLACES)
                if change == "new":
                    (top / name / "Photos/late.jpg").write_text("late")
                else:
                    (top / name / "Photos/P1.jpg").write_text("another picture")
                before = self.tree()
                with self.assertRaisesRegex(SystemExit, "changed since the preview"):
                    arrange.apply(top, moves, result["root_mark"], name=result["new_name"], inside=result["inside"])
                self.assertEqual((self.tree(), arrange.find(top)), (before, (None, None)))
                shutil.rmtree(self.root / "SSD")

    def test_a_failed_last_save_puts_the_chosen_folders_name_back_too(self):
        self.make(*(f"SSD/Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES))
        before, top, real, count = self.tree(), self.root / "SSD/Northstar 2025 Baycity", arrange.save, [0]
        result, moves, _stays = self.sort(top, *self.PLACES)

        def fails(record, data):
            count[0] += 1
            if count[0] == 3:  # after the rename of the chosen folder
                raise OSError(28, "No space left on device")
            real(record, data)
        with mock.patch.object(arrange, "save", fails), self.assertRaisesRegex(SystemExit, "Everything was put back"):
            arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"])
        self.assertEqual((self.tree(), arrange.find(top)), (before, (None, None)))

    def test_an_old_name_that_is_taken_keeps_the_way_back(self):
        self.make(*(f"SSD/Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES))
        before, top = self.tree(), self.root / "SSD/Northstar 2025 Baycity"
        result, moves, _stays = self.sort(top, *self.PLACES)
        arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"])
        top.mkdir()
        sorted_now = self.tree()
        with self.assertRaisesRegex(SystemExit, "Something else is called"):
            arrange.undo(self.root / "SSD" / self.EVENT)
        self.assertEqual(self.tree(), sorted_now)
        top.rmdir()
        self.assertEqual(arrange.undo(self.root / "SSD" / self.EVENT), [])
        self.assertEqual(self.tree(), before)

    def test_a_strangers_folder_is_never_renamed_on_the_way_back(self):
        self.make(f"SSD/Northstar 2025 Baycity/{self.EVENT}_Photos/P1.jpg")
        top, other = self.root / "SSD/Northstar 2025 Baycity", self.root / "SSD" / self.EVENT
        result, moves, _stays = self.sort(top)
        real = arrange.rename_new

        def swapped(source, target):
            if source == top:  # moved away in the Finder, and another folder took the new name
                top.rename(self.root / "elsewhere")
                other.mkdir()
            real(source, target)
        with mock.patch.object(arrange, "rename_new", swapped), self.assertRaises((SystemExit, OSError)):
            arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"])
        self.assertTrue(other.is_dir())
        self.assertFalse(top.exists())

    def test_a_way_back_blocked_twice_leaves_nothing_extra(self):
        self.make(*(f"SSD/Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES))
        before, top = self.tree(), self.root / "SSD"
        result, moves, _stays = self.sort(top, *self.PLACES)
        arrange.apply(top, moves, result["root_mark"])
        extra = top / self.EVENT / f"{self.EVENT}_Documents/mine.txt"
        extra.write_text("mine")
        (top / "Northstar 2025 Baycity").mkdir()
        self.assertNotEqual(arrange.undo(top), [])
        self.assertTrue(extra.is_file())
        extra.unlink()
        (top / "Northstar 2025 Baycity").rmdir()
        self.assertEqual(arrange.undo(top), [])
        self.assertEqual(self.tree(), before)

    def test_only_a_new_name_for_the_chosen_folder(self):
        self.make(f"SSD/Northstar 2025 Baycity/{self.EVENT}_Photos/P1.jpg", f"SSD/Northstar 2025 Baycity/{self.EVENT}_Video/C1.MP4")
        before, top = self.tree(), self.root / "SSD/Northstar 2025 Baycity"
        result, moves, _stays = self.sort(top)
        self.assertEqual((moves, result["new_name"]), ([], self.EVENT))
        (self.root / "SSD" / self.EVENT).mkdir()
        with self.assertRaisesRegex(SystemExit, "Something else is called"):
            arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"])
        self.assertEqual(arrange.find(top), (None, None))
        (self.root / "SSD" / self.EVENT).rmdir()
        self.assertEqual(arrange.apply(top, moves, result["root_mark"], name=self.EVENT, inside=result["inside"]), 1)
        self.assertEqual(arrange.undo(self.root / "SSD" / self.EVENT), [])
        self.assertEqual(self.tree(), before)

    def test_another_city_is_another_event(self):
        self.make("Northstar 2025 Baycity/hill.jpg", "Northstar 2025 Baycity/bay notes.docx", "Northstar 2025 Baycity/passport scan.pdf")
        _result, moves, _stays = self.sort(self.root, ("hill", "Northstar_2025_Hilltown/Photos"), ("bay", "Northstar_2025_Hilltown/Documents"))
        self.assertEqual([one for one in moves if one.get("rename")], [])

    def test_a_folder_a_shortcut_leads_into_is_not_renamed(self):
        self.make(*(f"Northstar 2025 Baycity/{file}" for file in self.EVENT_FILES))
        try:
            (self.root / "old").symlink_to(self.root / "Northstar 2025 Baycity/Day 1")
        except OSError:
            self.skipTest("no shortcuts on this disk")
        _result, moves, stays = self.sort(self.root, *self.PLACES)
        self.assertNotIn("Northstar 2025 Baycity", [one["from"] for one in moves if one.get("rename")])
        self.assertIn("Northstar 2025 Baycity/Day 1", [path for path, _why in stays])

    def test_random_layouts_come_back_even_after_a_crash(self):
        class Crash(BaseException):
            pass
        rolls, real = random.Random(7), arrange.rename_new
        folders = ["", "a", "b", "a/Selects", "b/Selects", "Northstar 2025 Baycity", "Northstar 2025 Baycity/Day 1", "c/Card 1", "d/Card 1",
                   "Photos", "e/DCIM/100CAM", "a/DCIM/100CAM", "Northstar 2025 Baycity/Card 2/DCIM/100CAM", "a/x/y", "docs", "docs/All", f"Northstar 2025 Baycity/{self.EVENT}_Photos", "b/passport scans"]
        places = [f"{self.EVENT}/Photos", f"{self.EVENT}/Video", f"{self.EVENT}/Video/Day 1", self.EVENT, "Photos", "All", "a", "Papers/All", "Papers"]

        def crashing(after):
            left = [after]

            def rename(source, target):
                if not left[0]:
                    raise Crash
                left[0] -= 1
                real(source, target)
            return mock.patch.object(arrange, "rename_new", rename)
        renamed = crashed = 0
        for turn in range(15 if self.place else 120):
            hold = self.root / f"round {turn}"
            top = hold / rolls.choice(["Work", "Northstar 2025 Baycity", "Northstar stuff"])
            self.make(*{f"{top.relative_to(self.root)}/{rolls.choice(folders)}/{rolls.choice(['C1.MP4', 'C1.XML', 'P1.jpg', 'plan.pdf', 'x.wav'])}"
                        for _ in range(rolls.randint(2, 22))})
            before, files = self.tree(), self.files()
            few = rolls.sample(places, rolls.randint(1, 4))
            with mock.patch.object(tidy, "obvious", lambda item, root="": None):
                result = tidy.prepare(top)
            for item in result["items"]:
                if not item["private"]:
                    item["by"], item["folder_to"] = "ergo", rolls.choice(few)
            name = result["new_name"] = tidy.new_name(top, result["items"], result["shortcuts"])
            tidy.name_events(result["items"], name or top.name)
            tidy.keep_apart(result["items"], name or top.name, top)
            moves, stays = arrange.plan_moves(top, result)
            self.assertEqual([stay for stay in stays if "same name" in stay[1]], [], turn)
            renamed += sum(bool(one.get("rename")) for one in moves)
            if moves or name:
                try:
                    with crashing(rolls.randint(0, len(moves)) if turn % 2 else 9999), mock.patch.object(arrange, "put_back", lambda *a: []):
                        arrange.apply(top, moves, result["root_mark"], name=name, inside=arrange.held(top))
                except Crash:
                    crashed += 1
                self.assertEqual(sorted(self.files().values()), sorted(files.values()), turn)
                for after in (rolls.randint(0, len(moves)), 9999):  # the way back can be cut off too
                    try:
                        with crashing(after):
                            self.assertEqual(arrange.undo(next(path for path in hold.iterdir() if path.is_dir())), [], turn)
                        break
                    except Crash:
                        crashed += 1
            self.assertEqual((self.tree(), self.files()), (before, files), turn)
        self.assertGreater(renamed, 10)
        self.assertGreater(crashed, 5)

    def test_the_disk_itself_refuses_to_replace(self):
        self.make("a.txt", "b.txt")
        with self.assertRaises(OSError):
            arrange.rename_new(self.root / "a.txt", self.root / "b.txt")
        self.assertEqual(self.files(), {"a.txt": "a.txt", "b.txt": "b.txt"})

    def test_a_file_changed_since_the_preview_stops_it(self):
        self.make("alpha plan.pdf", "beta plan.pdf")
        result = self.preview("Plans: 1, 2")
        moves, _stays = arrange.plan_moves(self.root, result)
        (self.root / "beta plan.pdf").write_text("something longer than it was")
        with self.assertRaises(SystemExit):
            arrange.apply(self.root, moves, result["root_mark"])
        self.assertIn("alpha plan.pdf", self.files())

    def test_a_folder_that_got_something_new_since_the_preview_stops_it(self):
        self.make("Cottage/IMG_1.jpg", "alpha plan.pdf")
        for change in ("Cottage/IMG_2.jpg", "Cottage/IMG_1.jpg", "swap"):
            result = self.preview("Photos: 1, 2")
            moves, _stays = arrange.plan_moves(self.root, result)
            self.assertEqual(len(moves), 2)
            if change == "swap":  # another file with the same name, size and date
                old, new = self.root / "Cottage/IMG_1.jpg", self.root.parent / "new"
                new.write_text("X" * old.stat().st_size)
                os.utime(new, ns=(old.stat().st_mtime_ns,) * 2)
                os.replace(new, old)
            else:
                (self.root / change).write_text("arrived a moment ago, and longer")
            with self.assertRaises(SystemExit):
                arrange.apply(self.root, moves, result["root_mark"])
            self.assertTrue((self.root / "Cottage").is_dir() and (self.root / "alpha plan.pdf").is_file())
        moves, _stays = arrange.plan_moves(self.root, self.preview("Photos: 1, 2"))
        (self.root / "Cottage/.DS_Store").write_text("a Finder window was opened")
        self.assertEqual(arrange.apply(self.root, moves, arrange.mark(self.root)), 2)

    def test_a_folder_holding_something_private_stays(self):
        self.make("Reports/index.html", "Reports/deep/payroll.xlsx", "Site/index.html", "Site/.server.pem", "Cottage/IMG_1.jpg")
        moves, stays = arrange.plan_moves(self.root, self.preview("Archive: 1-3"))
        self.assertEqual(stays, [(name, "something inside looks private") for name in ("Reports", "Site")])
        self.assertEqual([one["from"] for one in moves], ["Cottage"])

    def test_a_broken_shortcut_in_the_way_only_stops_its_own_item(self):
        self.make("alpha plan.pdf", "beta notes.pdf")
        (self.root / "Papers").mkdir()
        os.symlink("nowhere", self.root / "Papers/alpha plan.pdf")
        moves, stays = arrange.plan_moves(self.root, self.preview("Papers: 1, 2"))
        self.assertEqual([path for path, _why in stays], ["alpha plan.pdf"])
        self.assertEqual([one["from"] for one in moves], ["beta notes.pdf"])

    def test_going_back_works_after_the_drive_was_unplugged(self):
        self.make("lisbon ticket.pdf", "stuff/lisbon hotel.pdf", "Cottage/IMG_1.jpg")
        (self.root / "nothing yet.txt").touch()  # exFAT makes up a new number for an empty file
        before = self.tree()
        self.go("Trips/Lisbon: 1-9")
        self.assertNotEqual(self.tree(), before)
        self.replug()
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual(self.tree(), before)

    def test_only_the_macs_own_notes_are_cleared_from_an_empty_folder(self):
        for number, (text, gone) in enumerate(((b"mine", False), (b"\x00\x05\x16\x07more", True))):
            folder = self.root / f"f{number}"
            folder.mkdir()
            (folder / "._.DS_Store").write_bytes(text)
            if os.listdir(folder) == ["._.DS_Store"]:
                self.assertFalse(arrange.drop_if_empty(folder))  # nothing beside it that it could be about
            (folder / ".DS_Store").write_bytes(b"x")
            if (folder / "._.DS_Store").is_file() and (folder / "._.DS_Store").read_bytes() == text:
                self.assertEqual(arrange.drop_if_empty(folder), gone)

    def test_a_problem_part_way_puts_everything_back(self):
        self.make("alpha plan.pdf", "beta notes.pdf", "gamma list.pdf")
        before = self.tree()
        result = self.preview("Papers/Work: 1-3")
        moves, _stays = arrange.plan_moves(self.root, result)
        real, calls = arrange.rename_new, []

        def third_fails(source, target):
            calls.append(source)
            if len(calls) == 3:
                raise OSError(5, "Input/output error")
            real(source, target)

        for error in (None, KeyboardInterrupt):
            calls.clear()
            with mock.patch.object(arrange, "rename_new", third_fails), self.assertRaises((SystemExit, KeyboardInterrupt)):
                arrange.apply(self.root, moves, result["root_mark"],
                              tell=(lambda *a: (_ for _ in ()).throw(error())) if error else lambda *a: None)
            self.assertEqual(self.tree(), before)
        self.assertEqual(arrange.find(self.root), (None, None))

    def test_a_crash_part_way_can_be_put_back_later(self):
        self.make("alpha plan.pdf", "stuff/beta notes.pdf")
        before = self.tree()
        result = self.preview("Papers: 1-2")
        moves, _stays = arrange.plan_moves(self.root, result)
        with mock.patch.object(arrange, "put_back", return_value=[{"to": "x"}]), self.assertRaises(SystemExit):
            arrange.apply(self.root, moves, result["root_mark"], tell=lambda done, total: 1 / 0)
        self.assertNotEqual(self.tree(), before)
        with self.assertRaises(SystemExit):  # nothing new on top of a half-finished round
            again = self.preview("Other: 1-2")
            arrange.apply(self.root, [{"from": "stuff/beta notes.pdf", "to": "q/beta notes.pdf",
                                       "mark": arrange.mark(next(self.root.rglob("beta notes.pdf")))}], again["root_mark"])
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual(self.tree(), before)

    def test_something_in_the_way_of_going_back_is_reported_and_kept(self):
        self.make("alpha plan.pdf", "beta notes.pdf")
        self.go("Papers: 1-2")
        (self.root / "alpha plan.pdf").write_text("a new one")
        blocked = arrange.undo(self.root)
        self.assertEqual([one["from"] for one in blocked], ["alpha plan.pdf"])
        self.assertEqual(self.files()["Papers/alpha plan.pdf"], "alpha plan.pdf")
        self.assertIn("beta notes.pdf", self.files())
        (self.root / "alpha plan.pdf").unlink()
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual(self.tree(), ["alpha plan.pdf", "beta notes.pdf"])

    def test_new_files_in_the_new_folders_survive_going_back(self):
        self.make("alpha plan.pdf")
        self.go("Papers: 1")
        self.make("Papers/later.pdf")
        self.assertEqual(arrange.undo(self.root), [])
        self.assertEqual(sorted(self.files()), ["Papers/later.pdf", "alpha plan.pdf"])

    def test_two_rounds_go_back_one_at_a_time(self):
        self.make("alpha plan.pdf")
        self.go("Papers: 1")
        self.go("Archive/Papers: 1")
        self.assertEqual(sorted(self.files()), ["Archive/Papers/alpha plan.pdf"])
        arrange.undo(self.root)
        self.assertEqual(sorted(self.files()), ["Papers/alpha plan.pdf"])
        arrange.undo(self.root)
        self.assertEqual(self.tree(), ["alpha plan.pdf"])

    def test_nothing_goes_into_a_kept_folder_or_through_a_shortcut(self):
        self.make("Shop/index.html", "loose thing.css", "alpha plan.pdf")
        os.symlink(self.root.parent, self.root / "Out")
        result = self.preview("Shop: 2\nOut: 1\nShop: 3")
        moves, stays = arrange.plan_moves(self.root, result)
        self.assertEqual(moves, [])
        self.assertEqual(len(stays), 2)

    def test_what_an_old_name_leads_to_stays(self):
        self.make("Cottage/IMG_1.jpg", "Trip/deep/a talk.mov", "Trip/b notes.pdf", "Trip/c menu.txt")
        os.symlink("Cottage", self.root / "old cottage")  # left by the renaming, so projects still open
        os.symlink("Trip/deep/a talk.mov", self.root / "talk")
        moves, stays = arrange.plan_moves(self.root, self.preview("Photos: 1-9"))
        self.assertEqual({path for path, _why in stays}, {"Cottage", "Trip/deep"})
        self.assertEqual({one["from"] for one in moves}, {"Trip/b notes.pdf", "Trip/c menu.txt"})
        os.symlink("Trip", self.root / "old trip")
        moves, _stays = arrange.plan_moves(self.root, self.preview("Photos: 1-9"))
        self.assertEqual(moves, [])

    def test_a_folder_with_a_shortcut_out_of_it_stays(self):
        self.make("Cottage/IMG_1.jpg", "notes.txt")
        os.symlink("../notes.txt", self.root / "Cottage/link")
        moves, stays = arrange.plan_moves(self.root, self.preview("Photos: 1, 2"))
        self.assertEqual({path for path, _why in stays}, {"Cottage", "notes.txt"})  # both ends of the shortcut

    def test_a_record_cannot_reach_outside(self):
        self.make("a.txt")
        arrange.RECORDS.mkdir()
        mark = arrange.mark(self.root / "a.txt")
        (arrange.RECORDS / "x.json").write_text(json.dumps({
            "root": str(self.root), "root_mark": arrange.mark(self.root), "made": [], "emptied": [], "state": "done",
            "when": 1, "moves": [{"from": "../../evil", "to": "a.txt", "mark": mark}]}))
        self.assertEqual(arrange.find(self.root), (None, None))
        with self.assertRaises(SystemExit):
            arrange.apply(self.root, [{"from": "a.txt", "to": "../b.txt", "mark": mark}], arrange.mark(self.root))

    def test_private_names_are_not_sent_and_do_not_move(self):
        private = ["Termination Letter.pdf", "JaneResume2025.pdf", "HR/lunch plan.docx", "attendee-list.csv", "server.pem",
                   "jane@example.com notes.txt"]
        self.make(*private, "banana bread.docx")
        sent = []
        result = tidy.plan(self.root, ask=lambda text: (sent.append(text), ("Recipes: 1", 1, 1))[1],
                           agree=lambda items, text: True)
        moves, _stays = arrange.plan_moves(self.root, result)
        self.assertEqual([one["from"] for one in moves], ["banana bread.docx"])
        for word in ("Termination", "Jane", "lunch", "attendee", "pem", "jane@"):
            self.assertNotIn(word, sent[0])
        self.assertIn("look private", tidy.render(self.root, result))

    def test_ordinary_names_are_not_private(self):
        for name in ("Singing contest.mov", "Hrvatska trip.jpg", "banker's lamp.png", "launchpad.mov", "dinner menu.pdf",
                     "Business plan.pdf", "remember the milk.txt", "attendee_testimonial_1.mov", "resumed session.mov", "INV-101 fernhill.pdf"):
            self.assertFalse(tidy.is_private(name), name)


class OnADisk:
    """The same tests on a made-up disk of another format. Slower, so only when asked for."""

    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        cls.image, cls.place = str(Path(cls.home.name) / "disk.dmg"), str(Path(cls.home.name) / "mnt")
        subprocess.run(["hdiutil", "create", "-size", "40m", "-fs", cls.kind, "-volname", "DTTEST", cls.image], check=True,
                       capture_output=True)
        cls.plug_in()

    @classmethod
    def plug_in(cls):
        subprocess.run(["hdiutil", "attach", cls.image, "-mountpoint", cls.place, "-nobrowse"], check=True, capture_output=True)

    def replug(self):
        subprocess.run(["hdiutil", "detach", self.place], check=True, capture_output=True)
        self.plug_in()

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["hdiutil", "detach", cls.place, "-force"], capture_output=True)
        cls.home.cleanup()


if sys.platform == "darwin" and os.environ.get("TEST_DISKS"):
    class MovingOnExfat(OnADisk, Moving):
        kind = "ExFAT"  # for both Mac and Windows

    class MovingOnApfs(OnADisk, Moving):
        kind = "APFS"  # what a Mac uses now

    class MovingOnCaseSensitiveApfs(OnADisk, Moving):
        kind = "Case-sensitive APFS"

    class MovingOnMacOsExtended(OnADisk, Moving):
        kind = "HFS+J"  # older Mac drives


if __name__ == "__main__":
    unittest.main()
