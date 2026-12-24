"""Zipping event folders. No network and no real names."""

import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import compress


class Zip(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.disk = Path(tmp.name)
        self.folder = self.disk / "Northstar_2024_Baycity"
        (self.folder / "DCIM" / "empty").mkdir(parents=True)
        (self.folder / "DCIM" / "clip.MOV").write_bytes(os.urandom(9_000_000))
        (self.folder / "note.txt").write_text("hello")
        (self.folder / ".DS_Store").write_text("x")
        (self.folder / "._note.txt").write_text("x")
        (self.folder / "old name").symlink_to("DCIM")
        self.zip = self.disk / "Northstar_2024_Baycity.zip"

    def left(self):
        return sorted(path.name for path in self.disk.iterdir() if not path.name.startswith("._"))

    def test_everything_goes_in_uncompressed_and_the_folder_stays(self):
        seen = []
        self.assertEqual(compress.zip_folder(self.folder, lambda *now: seen.append(now)), 3)
        with zipfile.ZipFile(self.zip) as archive:
            names = {info.filename: info for info in archive.infolist()}
            self.assertEqual(archive.read("Northstar_2024_Baycity/DCIM/clip.MOV"),
                             (self.folder / "DCIM/clip.MOV").read_bytes())
        self.assertEqual(set(names), {f"Northstar_2024_Baycity/{name}" for name in
                                      ("", "note.txt", "old name", "DCIM/", "DCIM/clip.MOV", "DCIM/empty/")})
        self.assertTrue(all(info.compress_type == zipfile.ZIP_STORED for info in names.values()))
        self.assertEqual({now[0] for now in seen}, {"Zipping", "Checking"})
        self.assertEqual(seen[-1][1], seen[-1][2])
        self.assertEqual(self.left(), ["Northstar_2024_Baycity", "Northstar_2024_Baycity.zip"])

    def test_a_single_file_gets_its_own_zip(self):
        clip = self.folder / "DCIM/clip.MOV"
        self.assertEqual(compress.zip_folder(clip), 1)
        with zipfile.ZipFile(self.folder / "DCIM/clip.MOV.zip") as archive:
            self.assertEqual(archive.namelist(), ["clip.MOV"])
            self.assertEqual(archive.read("clip.MOV"), clip.read_bytes())
        self.assertEqual(compress.measure(self.folder / "DCIM/clip.MOV.zip")[0], "is already a zip")
        (self.disk / "half.zip.partial").write_bytes(b"half")
        self.assertEqual(compress.measure(self.disk / "half.zip.partial")[0], "is an unfinished zip")

    def test_a_folder_size_is_what_a_zip_of_it_would_hold(self):
        self.assertEqual(compress.folder_size(self.folder), 9_000_005)
        self.assertEqual(compress.folder_size(self.folder), compress.measure(self.folder)[1])
        self.assertIsNone(compress.folder_size(self.folder, lambda: True))
        self.assertIsNone(compress.folder_size(self.disk / "gone"))

    def test_nothing_already_there_is_touched(self):
        for name in ("Northstar_2024_Baycity.zip", "Northstar_2024_Baycity.zip.partial"):
            (self.disk / name).write_text("mine")
            with self.assertRaises(OSError):
                compress.zip_folder(self.folder)
            self.assertEqual((self.disk / name).read_text(), "mine")
            (self.disk / name).unlink()

    def test_a_zip_that_does_not_match_is_not_kept(self):
        real = compress.write

        def damage(entries, partial, step):
            real(entries, partial, step)
            (self.folder / "note.txt").write_text("jello")  # same size, different byte

        with mock.patch.object(compress, "write", damage), self.assertRaises(OSError):
            compress.zip_folder(self.folder)
        self.assertEqual(self.left(), ["Northstar_2024_Baycity"])

    def test_a_file_added_meanwhile_is_noticed(self):
        real = compress.write

        def add(entries, partial, step):
            real(entries, partial, step)
            (self.folder / "late.txt").write_text("x")

        with mock.patch.object(compress, "write", add), self.assertRaises(OSError):
            compress.zip_folder(self.folder)
        self.assertEqual(self.left(), ["Northstar_2024_Baycity"])

    def test_a_zip_that_appears_at_the_last_moment_is_not_replaced(self):
        real = compress.publish

        def late(partial, target):
            target.write_text("mine")
            real(partial, target)

        with mock.patch.object(compress, "publish", late), self.assertRaises(OSError):
            compress.zip_folder(self.folder)
        self.assertEqual(self.zip.read_text(), "mine")
        self.assertEqual(self.left(), ["Northstar_2024_Baycity", "Northstar_2024_Baycity.zip"])

    def test_a_change_after_a_file_was_checked_is_noticed(self):
        real = compress.compare

        def edit(folder, partial, step):
            real(folder, partial, step)
            (self.folder / "note.txt").write_text("jello")

        with mock.patch.object(compress, "compare", edit), self.assertRaises(OSError):
            compress.zip_folder(self.folder)
        self.assertEqual(self.left(), ["Northstar_2024_Baycity"])

    def test_a_shortcut_to_something_gone_still_goes_in(self):
        (self.folder / "gone").symlink_to("/no/such/place")
        (self.folder / "inner.zip.partial").write_text("half")
        compress.zip_folder(self.folder)
        with zipfile.ZipFile(self.zip) as archive:
            self.assertEqual(archive.read("Northstar_2024_Baycity/gone"), b"/no/such/place")
            self.assertNotIn("Northstar_2024_Baycity/inner.zip.partial", archive.namelist())

    def test_stopping_leaves_no_half_zip(self):
        calls = []

        def stopping():
            calls.append(1)
            return len(calls) > 4

        with self.assertRaises(compress.Stopped):
            compress.zip_folder(self.folder, stopping=stopping)
        self.assertEqual(self.left(), ["Northstar_2024_Baycity"])

    def test_a_full_disk_is_refused_first(self):
        with mock.patch.object(compress.shutil, "disk_usage", return_value=mock.Mock(free=compress.SPARE)):
            self.assertIn("free", compress.measure(self.folder)[0])

    def test_a_folder_that_cannot_be_read_is_not_left_out_quietly(self):
        locked = self.folder / "locked"
        locked.mkdir()
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        with self.assertRaises(OSError):
            compress.zip_folder(self.folder)
        self.assertEqual(self.left(), ["Northstar_2024_Baycity"])


if __name__ == "__main__":
    unittest.main()
