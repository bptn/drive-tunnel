"""desktop.py, started and spoken to the way the Mac app does it, against a pretend Google Drive."""

import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]
import desktop  # noqa: E402
import fake_drive  # noqa: E402
import themes  # noqa: E402

fake_drive.faults.update(drop=0, rate=0, partial=0)
MY_DRIVE = {"id": "root", "name": "My Drive"}
RULES = {"events": ["Northstar"], "locations": ["Baycity"], "content_types": ["Video"], "components": ["Day1"],
         "contractors": ["CameraOne"], "shared_words": ["logo"]}


@unittest.skipUnless(sys.platform == "darwin", "the app is for a Mac")
class App(unittest.TestCase):
    signed_in, rules = True, None

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name).resolve()
        self.ssd = self.tmp / "SSD"
        self.ssd.mkdir()
        fake_drive.files.clear()
        self.state, self.got = {}, queue.Queue()
        env = {**os.environ, "no_proxy": "*", **({"RULES": json.dumps(self.rules)} if self.rules else {})}
        env.pop("DRIVE_TUNNEL_APP", None)
        self.app = subprocess.Popen(
            [sys.executable, "-B", str(Path(__file__).with_name("desktop_child.py")), fake_drive.base, str(self.tmp),
             *(["signed-in"] if self.signed_in else [])], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, text=True)
        threading.Thread(target=self.read, daemon=True).start()
        self.errors = []
        threading.Thread(target=lambda: self.errors.extend(self.app.stderr), daemon=True).start()
        self.addCleanup(self.close)
        self.hello = self.wait("hello")

    def read(self):
        for line in self.app.stdout:
            self.got.put(json.loads(line))

    def close(self):
        if self.app.poll() is None:
            self.app.stdin.close()
            self.app.wait(20)
        for pipe in (self.app.stdin, self.app.stdout, self.app.stderr):
            pipe.close()

    def say(self, do, **more):
        self.app.stdin.write(json.dumps({"do": do, **more}) + "\n")
        self.app.stdin.flush()

    def wait(self, kind, good=lambda message: True, seconds=8):
        """The next message of this kind that fits. The others are passed over, as the app shows them and goes on."""
        end, seen = time.time() + seconds, []
        while time.time() < end:
            try:
                message = self.got.get(timeout=0.2)
            except queue.Empty:
                continue
            seen.append(message)
            if message["type"] == "state":
                self.state = message["state"]
            if message["type"] == kind and good(message):
                return message
        self.fail(f"no {kind}; got {seen[-6:]} {''.join(self.errors)[-800:]}")

    def question(self):
        return self.wait("question", lambda message: message["question"])["question"]

    def answer(self, question, answer):
        self.say("answer", id=question["id"], answer=answer)

    def until(self, good):
        return good(self.state) or self.wait("state", lambda message: good(message["state"]))


class SignedIn(App):
    def setUp(self):
        super().setUp()
        self.until(lambda state: state.get("account"))

    def test_the_app_gets_every_theme_and_no_secret(self):
        self.assertEqual([one["id"] for one in self.hello["picker"]], list(themes.PICKER_IDS))
        self.assertEqual({one["id"]: one["bg"] for one in self.hello["themes"]}, {key: one.bg for key, one in themes.THEMES.items()})
        self.assertEqual((self.state["account"], self.state["step"]), ("t@example.com", "folder"))
        self.assertNotIn("client_secret", json.dumps([self.hello, self.state]))

    def test_an_upload_needs_its_own_yes_and_arrives_whole(self):
        film = self.ssd / "film.mov"
        film.write_bytes(os.urandom(300_000))
        self.say("upload", paths=[str(film)], stack=[MY_DRIVE])
        question = self.question()
        self.assertEqual((question["kind"], question["to"], question["items"][0]["name"]), ("upload", "My Drive", "film.mov"))
        self.say("answer", id=question["id"] - 1, answer="y")  # a yes to something else
        self.say("answer", id=question["id"], answer="maybe")
        self.wait("note", lambda message: "Nothing was uploaded" in message["text"])
        self.assertEqual((self.state["uploads"], fake_drive.files), ([], {}))
        self.say("upload", paths=[str(film)], stack=[MY_DRIVE])
        self.answer(self.question(), "y")
        self.wait("show", lambda message: message["tab"] == "uploads")
        self.until(lambda state: [item["status"] for item in state["uploads"]] == ["done"])
        self.assertEqual([one["data"] for one in fake_drive.files.values()], [film.read_bytes()])
        self.assertEqual(self.state["step"], "ready")
        self.say("clear_done")
        self.until(lambda state: not state["uploads"])
        self.assertTrue(film.exists())

    def test_a_taken_name_is_asked_about_and_replacing_is_asked_twice(self):
        fake_drive.files["old"] = {"name": "film.mov", "parent": "root", "mime": "video", "data": b"another film"}
        (self.ssd / "film.mov").write_bytes(b"my film")
        self.say("upload", paths=[str(self.ssd / "film.mov")], stack=[MY_DRIVE])
        self.answer(self.question(), "y")
        self.until(lambda state: any(item["ask"] for item in state["uploads"]))
        item = self.state["uploads"][0]
        self.assertNotRegex(item["detail"], "Enter|Press")
        self.say("fix", id=item["id"])
        question = self.question()
        self.assertEqual([one["id"] for one in question["choices"]], ["copy", "replace"])
        self.answer(question, "replace")
        sure = self.question()
        self.assertTrue(sure["danger"])
        self.answer(sure, "n")
        self.wait("question", lambda message: message["question"] is None)
        time.sleep(1)
        self.assertEqual(fake_drive.files["old"]["data"], b"another film")
        self.say("fix", id=item["id"])
        self.answer(self.question(), "copy")
        self.until(lambda state: state["uploads"][0]["status"] == "done")
        self.assertEqual(sorted(one["name"] for one in fake_drive.files.values()), ["film (2).mov", "film.mov"])

    def test_sorting_sends_nothing_and_moves_nothing_before_each_yes(self):
        folder = self.ssd / "Harbor things"
        folder.mkdir()
        for name in ("alpha.pdf", "beta plan.xyz"):
            (folder / name).write_text(name)
        before = sorted(path.name for path in folder.rglob("*"))
        self.say("sort", path=str(folder), trail=[str(self.ssd)])
        first = self.question()
        self.assertIn("Drive Tunnel AI on this Mac", first["title"])
        self.answer(first, "n")
        self.wait("note", lambda message: "Nothing was sent" in message["text"])
        self.assertFalse((self.tmp / "sent.txt").exists())
        self.say("sort", path=str(folder), trail=[str(self.ssd)])
        self.answer(self.question(), "y")
        names = self.question()
        self.assertIn("beta plan.xyz", "\n".join(names["list"]))
        self.assertFalse((self.tmp / "sent.txt").exists())
        self.answer(names, "y")
        preview = self.wait("organize", lambda message: message["preview"])["preview"]
        self.assertEqual(sorted(path.name for path in folder.rglob("*")), before)
        self.say("accept", id=preview["id"] - 1)  # a yes to an older preview
        self.assertFalse(self.wait("organize")["preview"]["done"])
        self.assertEqual(sorted(path.name for path in folder.rglob("*")), before)
        self.say("accept", id=preview["id"])
        done = self.wait("organize", lambda message: message["preview"] and message["preview"]["done"])["preview"]
        self.assertTrue((Path(done["path"]) / "Papers").is_dir())
        self.say("put_back", path=done["path"], trail=[str(self.ssd)])
        self.answer(self.question(), "y")
        self.wait("note", lambda message: "back where it was" in message["text"])
        self.assertEqual(sorted(path.name for path in folder.rglob("*")), before)

    def test_a_zip_is_asked_about_and_checked(self):
        folder = self.ssd / "Harbor"
        folder.mkdir()
        (folder / "a.txt").write_text("a" * 1000)
        self.say("compress", path=str(folder), trail=[str(self.ssd)])
        self.answer(self.question(), "y")
        said = self.wait("organize", lambda message: message["result"])["result"]
        self.assertIn("Every byte", " ".join(said))
        self.assertTrue((self.ssd / "Harbor.zip").exists() and (folder / "a.txt").exists())
        self.say("compress", path=str(self.ssd), trail=[])  # never a whole disk by accident
        self.wait("note", lambda message: "inside it" in message["text"])
        self.say("compress", path=str(folder), trail=[str(self.ssd), str(folder)])  # the open folder itself, which stays open
        self.wait("organize", lambda message: message["trail"] == [str(self.ssd), str(folder)])

    def test_folders_and_drives_are_listed(self):
        (self.ssd / "Films").mkdir()
        (self.ssd / "Films" / "a.mov").write_bytes(b"x" * 2000)
        (self.ssd / "notes.txt").write_text("hi")
        self.say("folder", path="")
        self.assertEqual([(row["name"], row["disk"]) for row in self.wait("folder")["rows"]], [("SSD", True)])
        self.say("folder", path=str(self.ssd))
        self.assertEqual([(row["name"], row["folder"], row["size"]) for row in self.wait("folder")["rows"]],
                         [("Films", True, "\u2026"), ("notes.txt", False, "2 B")])
        self.say("folder", path="")  # a disk came or went: the open folder is still measured
        self.assertEqual(self.wait("sizes")["sizes"], {str(self.ssd / "Films"): "2.0 KB"})
        self.say("drive", id="")
        self.assertEqual([(row["name"], row["mine"]) for row in self.wait("drive")["rows"]], [("My Drive", True), ("Team drive", False)])
        self.say("new_folder", stack=[MY_DRIVE], name="Raw")
        self.answer(self.question(), "y")
        self.wait("refresh")
        self.say("drive", id="root")
        self.assertEqual([(row["name"], row["folder"]) for row in self.wait("drive")["rows"]], [("Raw", True)])

    def test_one_thing_at_a_time_and_closing_is_no(self):
        film = self.ssd / "film.mov"
        film.write_bytes(b"film")
        self.say("upload", paths=[str(film)], stack=[MY_DRIVE])
        self.question()
        self.say("upload", paths=[str(film)], stack=[MY_DRIVE])
        self.wait("note", lambda message: "Finish what is open first" in message["text"])
        self.app.stdin.close()
        self.assertEqual(self.app.wait(20), 0)
        self.assertEqual(fake_drive.files, {})

    def test_a_second_window_does_not_open(self):
        second = subprocess.run([*self.app.args], input="", capture_output=True, text=True, timeout=20)
        self.assertEqual(json.loads(second.stdout.splitlines()[0])["type"], "fatal")

    def test_signing_out_is_asked_and_clears_the_list(self):
        self.say("account", choice="out")
        self.answer(self.question(), "n")
        self.wait("question", lambda message: message["question"] is None)
        self.assertEqual(self.state["account"], "t@example.com")
        self.say("account", choice="out")
        self.answer(self.question(), "y")
        self.until(lambda state: state["step"] == "signin")
        self.assertFalse((self.tmp / "app/token.json").exists())

    def test_the_theme_is_kept(self):
        self.say("theme", theme="jade-dark")
        self.until(lambda state: state["theme"] == "jade-dark")
        self.say("theme", theme="no such theme")
        self.say("theme", theme="auto")
        self.until(lambda state: state["theme"] == "auto")


class FirstStart(App):
    signed_in = False

    def test_the_connection_file_comes_first(self):
        self.until(lambda state: state.get("step") == "connect")
        wrong, right = self.tmp / "film.json", self.tmp / "client_secret_1.json"
        wrong.write_text("{}")
        right.write_text(json.dumps({"installed": {"client_id": "x", "client_secret": "very-private"}}))
        self.say("connection", path=str(wrong))
        self.wait("note", lambda message: message["color"] == "error")
        self.say("connection", path=str(right))
        self.until(lambda state: state["step"] == "signin")
        self.assertNotIn("very-private", json.dumps(self.state))


class WithRules(App):
    rules = RULES

    def test_a_rename_plan_is_shown_first_and_can_be_put_back(self):
        folder = self.ssd / "Northstar 2024 Baycity video"
        folder.mkdir()
        (folder / "clip.mov").write_bytes(b"clip")
        self.until(lambda state: state.get("account"))
        self.say("sort", path=str(folder), trail=[str(self.ssd)])
        plan = self.wait("organize", lambda message: message["plan"])["plan"]
        self.assertTrue(folder.is_dir())
        self.assertEqual((plan["ready"], plan["rows"][0]["kind"]), (1, "rename"))
        self.say("accept", id=plan["id"])
        self.assertIn("Done.", self.wait("organize", lambda message: message["result"])["result"][0])
        renamed = self.ssd / plan["rows"][0]["new"]
        self.assertTrue(renamed.is_dir())
        self.say("put_back", path=str(renamed), trail=[str(self.ssd)])
        self.answer(self.question(), "y")
        self.wait("organize", lambda message: message["result"])
        self.assertTrue(folder.is_dir())


class Wording(unittest.TestCase):
    def test_no_message_names_a_key_of_the_terminal(self):
        import re

        import desktop
        for text in ("Old folder links will keep working. Press U to upload.",
                     "An earlier rename is still in place. Press Z again to go back further.",
                     "Put back the newer name first: highlight Films and press Z.", "The key is saved. Press A to sort with AI.",
                     "Moving stopped part way. The folder is called Films now. Press Z to put everything back.",
                     "The saved answer for this folder is gone. Nothing was sent. Press A to ask again.",
                     "Open a drive or folder, then highlight what to compress and press C.",
                     desktop.d.try_again(desktop.d.CANCELLED), desktop.d.try_again(desktop.d.OFFLINE + "."), desktop.d.try_again(desktop.d.REFUSED)):
            self.assertIsNone(re.search(r"[Pp]ress |highlight", desktop.words(text)), desktop.words(text))



class Account(unittest.TestCase):
    """Nothing about the account happens without its question, even when an upload ends at that moment."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.addCleanup(mock.patch.stopall)
        d, tmp = desktop.d, Path(temp.name)
        for name, value in (("APP_DIR", tmp), ("CONFIG_PATH", tmp / "config.json"), ("TOKEN_PATH", tmp / "token.json"),
                            ("SESSION_PATH", tmp / "sessions.json")):
            mock.patch.object(d, name, value).start()

    def app(self, uploading):
        sent = []
        app = desktop.Desktop(object(), "t@example.com", sent.append)
        app.uploads.current = uploading
        app.account_menu = mock.Mock(side_effect=AssertionError("went ahead"))
        return app, sent

    def test_an_upload_stops_it_before_anything_is_asked(self):
        for choice in ("out", "switch"):
            app, _sent = self.app({"id": "1"})
            app.do_account({"choice": choice})
            app.account_menu.assert_not_called()
            self.assertIn("Pause your uploads", app.note)

    def test_closing_during_the_sharing_question_saves_no_answer(self):
        app, _sent = self.app(None)
        app.leaving = True
        with mock.patch.object(desktop.d, "set_sharing") as saved:
            app.ask_to_share()
            saved.assert_not_called()
            self.assertFalse(app.yes_no("Anything?"))

    def test_an_unexpected_error_lets_the_next_action_start(self):
        app, sent = self.app(None)
        over = mock.Mock()
        app.do_rules = mock.Mock(side_effect=RuntimeError("odd"))
        app.act({"do": "rules"}, over)
        over.assert_called_once()
        self.assertIn("odd", [one["text"] for one in sent if one["type"] == "note"])


if __name__ == "__main__":
    unittest.main()
