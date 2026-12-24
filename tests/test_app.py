"""The Mac app's own code with desktop.py behind it, against a pretend Google Drive. Needs Xcode's command line tools."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(HERE), str(HERE / "tests")]


class Source(unittest.TestCase):
    def test_colors_are_only_in_themes_py(self):
        for path in (HERE / "mac").glob("*.swift"):
            self.assertIsNone(re.search(r"#[0-9A-Fa-f]{6}\b|0x[0-9A-Fa-f]{6}", path.read_text()), path.name)

    def test_a_letter_never_answers_a_question(self):
        for path in (HERE / "mac").glob("*.swift"):  # someone may be typing in a search field when it appears
            self.assertNotRegex(path.read_text(), r"modifiers: \[\]", path.name)

    def test_the_installer_carries_every_file_the_app_needs(self):
        copied = re.search(r"^cp (desktop\.py .*?) LICENSE", (HERE / "installer/build.sh").read_text(), re.M).group(1).split()
        for name in copied:
            text = (HERE / name).read_text()
            for wanted in re.findall(r"^import (\w+)", text, re.M):
                if (HERE / f"{wanted}.py").exists():
                    self.assertIn(f"{wanted}.py", copied, f"{name} needs it")


@unittest.skipUnless(sys.platform == "darwin" and shutil.which("swiftc"), "needs a Mac with Swift")
class Live(unittest.TestCase):
    def test_the_app_opens_a_folder_uploads_after_a_yes_and_closes(self):
        import fake_drive
        fake_drive.faults.update(drop=0, rate=0, partial=0)
        fake_drive.files.clear()
        with tempfile.TemporaryDirectory() as made:
            tmp = Path(made).resolve()
            inside = tmp / "Test.app/Contents"
            (inside / "MacOS").mkdir(parents=True)
            (inside / "Resources/python/bin").mkdir(parents=True)
            built = subprocess.run(["swiftc", "-swift-version", "5", "-D", "SNAPSHOT", "-parse-as-library", "-target", "arm64-apple-macos13.0",
                                    "-o", str(inside / "MacOS/Test"), *map(str, (HERE / "mac").glob("*.swift"))], capture_output=True, text=True)
            self.assertEqual(built.returncode, 0, built.stderr[-3000:])
            (inside / "Info.plist").write_text(
                '<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleIdentifier</key><string>test.drive-tunnel</string>'
                "<key>CFBundleExecutable</key><string>Test</string></dict></plist>")
            (tmp / "SSD").mkdir()
            film = os.urandom(400_000)
            (tmp / "SSD/film.mov").write_bytes(film)
            engine = inside / "Resources/python/bin/python3.14"  # what the app starts: here, desktop.py with a pretend Drive
            engine.write_text(f'#!/bin/bash\nexec "{sys.executable}" -B "{HERE}/tests/desktop_child.py" "{fake_drive.base}" "{tmp}" signed-in\n')
            engine.chmod(0o755)
            said = subprocess.run([str(inside / "MacOS/Test"), "live", str(tmp / "SSD"), str(tmp / "app.png")],
                                  capture_output=True, text=True, timeout=90, env={**os.environ, "no_proxy": "*"})
            self.assertIn("ok: closed safely", said.stdout, said.stdout + said.stderr[-2000:])
            self.assertEqual([one["data"] for one in fake_drive.files.values()], [film])
            self.assertGreater((tmp / "app.png").stat().st_size, 50_000)
            if os.environ.get("KEEP_PICTURE"):
                shutil.copy(tmp / "app.png", os.environ["KEEP_PICTURE"])


if __name__ == "__main__":
    unittest.main()
