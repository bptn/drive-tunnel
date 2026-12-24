import json
import os
import random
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
        self.temp = tempfile.TemporaryDirectory(dir=self.place)
        self.addCleanup(self.temp.cleanup)
        base = Path(self.temp.name).resolve()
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

    def test_random_layouts_lose_nothing(self):
        rolls = random.Random(7)
        folders = ["", "a", "b", "a/Selects", "b/Selects", "Northstar 2025 Baycity", "Northstar 2025 Baycity/Day 1", "c/Card 1", "d/Card 1", "Photos"]
        for turn in range(12 if self.place else 60):
            top = self.root / f"round {turn}"
            self.make(*{f"round {turn}/{rolls.choice(folders)}/{rolls.choice(['C1.MP4', 'C1.XML', 'P1.jpg', 'plan.pdf', 'x.wav'])}"
                        for _ in range(25)})
            before, files = self.tree(), self.files()
            result = tidy.prepare(top)
            for item in result["items"]:
                item["by"], item["folder_to"] = "ergo", rolls.choice(["Northstar_2025_Baycity/Photos", "Northstar_2025_Baycity/Video",
                                                                      "Photos", "All", "a"])
            tidy.name_events(result["items"], top.name)
            tidy.keep_apart(result["items"], top.name)
            moves, stays = arrange.plan_moves(top, result)
            self.assertEqual([stay for stay in stays if "same name" in stay[1]], [], turn)
            if moves:
                arrange.apply(top, moves, result["root_mark"])
                self.assertEqual(sorted(self.files().values()), sorted(files.values()))
                self.assertEqual(arrange.undo(top), [])
            self.assertEqual((self.tree(), self.files()), (before, files))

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
                                       "mark": arrange.mark(self.root / "stuff/beta notes.pdf")}], again["root_mark"])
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
