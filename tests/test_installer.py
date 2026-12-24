import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drive_tunnel  # noqa: E402

HERE = Path(__file__).resolve().parents[1] / "installer"
APP = "/Applications/Drive Tunnel.app/Contents/Resources"


@unittest.skipUnless(sys.platform == "darwin", "the installer is for a Mac")
class TerminalCommand(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)

    def test_it_starts_the_app_through_its_link_from_any_folder(self):
        inside = self.tmp / "Drive Tunnel.app"
        (inside / "python/bin").mkdir(parents=True)
        (inside / "drive-tunnel").write_bytes((HERE / "drive-tunnel").read_bytes())
        (inside / "python/bin/python3.14").write_text('#!/bin/bash\npwd\necho "$DRIVE_TUNNEL_APP"\nprintf "%s\\n" "$@"\n')
        for path in (inside / "drive-tunnel", inside / "python/bin/python3.14"):
            path.chmod(0o755)
        link, elsewhere = self.tmp / "command", self.tmp / "some where"
        link.symlink_to(inside / "drive-tunnel")
        elsewhere.mkdir()
        for start, where in ((link, elsewhere), (inside / "drive-tunnel", elsewhere), ("./drive-tunnel", inside)):
            said = subprocess.run([str(start), "sync", "my folder"], cwd=where, capture_output=True, text=True)
            self.assertEqual(said.stdout.splitlines(), [str(where.resolve()), "1", "-I", "-B", f"{inside.resolve()}/drive_tunnel.py",
                                                        "sync", "my folder"], said.stderr)

    def test_people_are_told_to_type_what_really_opens_it(self):
        mine = str(HERE.parent / "drive-tunnel")
        link = self.tmp / "command"
        with mock.patch.dict(os.environ, DRIVE_TUNNEL_APP="1"):
            self.assertEqual(drive_tunnel.typed_command(str(link)), shlex.quote(mine))  # no link, or someone else's
            link.symlink_to(mine)
            self.assertEqual(drive_tunnel.typed_command(str(link)), "drive-tunnel")
        with mock.patch.dict(os.environ):
            os.environ.pop("DRIVE_TUNNEL_APP", None)
            self.assertEqual(drive_tunnel.typed_command(str(link)), "python3 drive_tunnel.py")

    def link_step(self, link):
        """Only the part of postinstall that makes the link, with a link somewhere harmless."""
        text = (HERE / "scripts/postinstall").read_text()
        part = text[:text.index("# After a first install")].replace("/usr/local/bin/drive-tunnel", str(link))
        self.assertNotIn("/usr/local", part)
        subprocess.run(["/bin/bash", "-c", part], check=True)

    def test_the_link_never_replaces_something_else(self):
        link = self.tmp / "not there yet/bin/drive-tunnel"
        for _again in range(2):
            self.link_step(link)
            self.assertEqual(os.readlink(link), f"{APP}/drive-tunnel")
        other = self.tmp / "other"
        other.write_text("mine")
        self.link_step(other)
        self.assertEqual(other.read_text(), "mine")

    def test_an_update_notices_a_copy_opened_either_way(self):
        pattern = re.search(r"pgrep -qf '(.+)'", (HERE / "scripts/preinstall").read_text())[1]
        for line, running in (("python/bin/python3.14 -I -B drive_tunnel.py", True),
                              (f"{APP}/python/bin/python3.14 -I -B {APP}/drive_tunnel.py", True),
                              (f"{APP}/python/bin/python3.14 -I -B {APP}/drive_tunnel.py sync x", True),
                              (f"{APP}/python/bin/python3.14 -I -B {APP}/desktop.py", True),  # the window
                              ("python3 drive_tunnel.py", False), ("vim drive_tunnel.py", False)):
            found = subprocess.run(["grep", "-qE", pattern], input=line, text=True).returncode == 0
            self.assertEqual(found, running, line)


if __name__ == "__main__":
    unittest.main()
