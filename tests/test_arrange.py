import json
import os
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

    def test_nothing_is_ever_overwritten(self):
        self.make("one/plan.pdf", "one/x.mov", "two/plan.pdf", "two/y.mov", "All/x.mov")
        files = self.files()
        _count, stays = self.go("All: 1-5")
        self.assertEqual(sorted(self.files().values()), sorted(files.values()))
        self.assertEqual({path for path, _why in stays}, {"one/plan.pdf", "two/plan.pdf", "one/x.mov"})
        self.assertIn("All/y.mov", self.files())
        self.assertIn("one/plan.pdf", self.files())
        self.assertEqual(self.files()["All/x.mov"], "All/x.mov")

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

    def test_a_folder_with_a_shortcut_out_of_it_stays(self):
        self.make("Cottage/IMG_1.jpg", "notes.txt")
        os.symlink("../notes.txt", self.root / "Cottage/link")
        moves, stays = arrange.plan_moves(self.root, self.preview("Photos: 1, 2"))
        self.assertEqual([path for path, _why in stays], ["Cottage"])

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


@unittest.skipUnless(sys.platform == "darwin" and os.environ.get("TEST_EXFAT"), "set TEST_EXFAT=1 to try a Windows-style disk")
class MovingOnExfat(Moving):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        image = str(Path(cls.home.name) / "disk.dmg")
        subprocess.run(["hdiutil", "create", "-size", "40m", "-fs", "ExFAT", "-volname", "DTTEST", image], check=True,
                       capture_output=True)
        cls.place = str(Path(cls.home.name) / "mnt")
        subprocess.run(["hdiutil", "attach", image, "-mountpoint", cls.place, "-nobrowse"], check=True, capture_output=True)

    @classmethod
    def tearDownClass(cls):
        subprocess.run(["hdiutil", "detach", cls.place, "-force"], capture_output=True)
        cls.home.cleanup()


if __name__ == "__main__":
    unittest.main()
