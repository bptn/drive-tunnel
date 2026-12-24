"""Quick checks of the rules that protect files and accounts. No Google account or network.

    python3 -m unittest discover tests
"""

import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import importlib

import drive_tunnel


class Base(unittest.TestCase):
    """A fresh copy of the program with its files in a temporary folder."""

    def setUp(self):
        self.d = d = importlib.reload(drive_tunnel)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tmp = Path(folder.name).resolve()
        d.APP_DIR = self.tmp / "app"
        d.organize.UNDO_DIR = d.APP_DIR / "organize-undo"
        d.CONFIG_PATH, d.TOKEN_PATH, d.SESSION_PATH = (
            d.APP_DIR / name for name in ("config.json", "token.json", "sessions.json")
        )
        d.say = lambda *args: None
        d.CLICK_WAIT = 0
        key = mock.patch.object(d.tidy, "read_key", side_effect=d.tidy.KeyTrouble("No key in a test."))  # never this Mac's keychain
        key.start()
        self.addCleanup(key.stop)
        self.detect_theme = d.auto_theme
        appearance = mock.patch.object(d, "auto_theme", return_value="midnight")
        appearance.start()
        self.addCleanup(appearance.stop)
        d.post_form = lambda *args: None  # nothing is ever sent to Google
        for kind in ("HTTPConnection", "HTTPSConnection"):  # the tests never leave this computer
            offline = mock.patch.object(d.http.client, kind, side_effect=OSError("offline"))
            offline.start()
            self.addCleanup(offline.stop)
        self.big = self.file("big.bin", b"x" * 1000)

    def file(self, name, data):
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def folder(self, *names):
        for name in names:
            self.file(f"fold/{name}", name.encode())
        return self.tmp / "fold"

    def queued(self, path, **extra):
        item = {"id": "1", "path": str(path), "folder_id": "f", "location": "l", "size": 1,
                "status": "waiting", "detail": ""}
        return {**item, **extra}

    def drive_copy(self, data):
        return {"id": "there", "size": str(len(data)), "md5Checksum": hashlib.md5(data).hexdigest()}

    def intercept_upload(self):
        """Record what would be sent instead of sending it."""
        d, sent = self.d, []

        def start(auth, path, parent_id, file_id, name=""):
            sent.append((name, file_id))
            return "https://www.googleapis.com/u"

        d.start_session, d.stream_file = start, lambda *args: {"id": "new"}
        d.verify_remote = lambda *args: None
        d.find_child = lambda auth, parent, name: []
        return sent

    def upload(self, existing, **choice):
        return self.d.upload_one(None, self.big, "f", False, True, existing=existing, **choice)


class NothingIsReplacedWithoutAsking(Base):
    def test_a_different_file_with_the_name_raises(self):
        sent = self.intercept_upload()
        with self.assertRaises(self.d.Clash):
            self.upload([self.drive_copy(b"other")])
        self.assertEqual(sent, [])

    def test_copy_uses_the_next_free_number(self):
        sent = self.intercept_upload()
        taken = {"big (2).bin": [self.drive_copy(b"else")]}
        self.d.find_child = lambda auth, parent, name: taken.get(name, [])
        self.upload([self.drive_copy(b"other")], conflict="copy")
        self.assertEqual(sent, [("big (3).bin", None)])

    def test_a_copy_already_there_is_not_sent_twice(self):
        sent = self.intercept_upload()
        self.d.find_child = lambda auth, parent, name: [self.drive_copy(self.big.read_bytes())]
        self.assertEqual(self.upload([self.drive_copy(b"other")], conflict="copy"), "skipped")
        self.assertEqual(sent, [])

    def test_replace_only_when_chosen(self):
        sent = self.intercept_upload()
        self.upload([self.drive_copy(b"other")], conflict="replace")
        self.assertEqual(sent, [("big.bin", "there")])

    def test_approval_covers_only_the_file_that_was_shown(self):
        sent = self.intercept_upload()
        newcomer = dict(self.drive_copy(b"other"), id="someone-new")
        yes = frozenset({self.d.approval(self.big, "f", "there")})
        with self.assertRaises(self.d.Clash) as caught:
            self.upload([newcomer], conflict="replace", approved=yes)
        self.assertEqual(caught.exception.targets, [self.d.approval(self.big, "f", "someone-new")])
        # the approved Drive file, renamed so that a different local file now meets it
        other = self.file("other.bin", b"z" * 10)
        with self.assertRaises(self.d.Clash):
            self.d.upload_one(None, other, "f", False, True, existing=[self.drive_copy(b"other")],
                              conflict="replace", approved=yes)
        self.assertEqual(sent, [])
        self.upload([newcomer, self.drive_copy(b"other")], conflict="replace", approved=yes)
        self.assertEqual(sent, [("big.bin", "there")])

    def test_a_session_saved_by_an_older_version_is_not_resumed(self):
        d = self.d
        sent = self.intercept_upload()
        d.save_session(d.session_key(self.big, "f").rsplit("|", 1)[0], "https://www.googleapis.com/old")
        self.upload([])
        self.assertEqual(sent, [("big.bin", None)])

    def test_a_numbered_name_with_the_same_size_but_other_content_is_passed_over(self):
        sent = self.intercept_upload()
        taken = {"big (2).bin": [self.drive_copy(b"y" * 1000)]}
        self.d.find_child = lambda auth, parent, name: taken.get(name, [])
        self.upload([self.drive_copy(b"other")], conflict="copy")
        self.assertEqual(sent, [("big (3).bin", None)])

    def test_after_a_failed_check_replace_is_refused(self):
        sent = self.intercept_upload()
        for wrong in (self.drive_copy(b"y" * 1000), dict(self.drive_copy(self.big.read_bytes()), size="5")):
            with self.assertRaises(self.d.Clash) as caught:
                self.upload([wrong], recheck=True, conflict="replace")
            self.assertTrue(caught.exception.failed_check)
        self.assertEqual(sent, [])
        self.assertEqual(self.upload([self.drive_copy(self.big.read_bytes())], recheck=True), "skipped")

    def test_an_upload_that_could_not_be_checked_is_remembered(self):
        d = self.d
        self.intercept_upload()
        d.SINK = d.Uploads(None)

        def lost(*args):
            raise SystemExit("network")

        d.verify_remote = lost
        with self.assertRaises(SystemExit):
            self.upload([])
        self.assertIn(str(self.big), d.SINK.doubted)


class DailyLimit(Base):
    def test_a_resume_counts_only_what_drive_has_not_got(self):
        d = self.d
        d.DAILY_LIMIT = 1000
        d.record_sent(300, flush=True)
        d.save_session(d.session_key(self.big, "f"), "https://www.googleapis.com/u")
        d.query_session = lambda *args, **kwargs: (300, None)
        uploads = d.Uploads(None)
        uploads.items = [self.queued(self.big)]
        self.assertTrue(uploads.take())
        uploads.current, uploads.items[0]["status"] = None, "waiting"
        d.query_session = lambda *args, **kwargs: (0, None)
        self.assertFalse(uploads.take())
        self.assertTrue(uploads.holding)

    def sync(self, outcome, jobs=1):
        d = self.d
        d.index_children = lambda *args: {}
        d.upload_one = outcome
        root = self.folder("a", "b", "c")
        d.sync_tree(None, root, list(d.iter_local_files(root)), "p", jobs, True)

    def pretend_drive(self, wait=0.01, broken=""):
        """Folders in a made-up Drive: {id: {name: id}}, and how many were being made at the same moment."""
        d, lock = self.d, threading.Lock()
        tree, made, now = {"top": {"old": "id-old"}, "id-old": {}}, [], {"open": 0, "most": 0}

        def index(auth, parent):
            return {name: [{"id": key, "name": name, "mimeType": d.FOLDER_MIME}] for name, key in tree[parent].items()}

        def create(auth, parent, name, quiet=False):
            with lock:
                now["open"] += 1
                now["most"] = max(now["most"], now["open"])
            time.sleep(wait)
            with lock:
                now["open"] -= 1
                if name == broken:
                    raise SystemExit("Google said no")
                self.assertNotIn(name, tree[parent])  # never the same folder twice
                key = f"id{len(made)}"
                tree[parent][name], tree[key] = key, {}
                made.append(name)
            return key
        d.index_children, d.create_folder = index, create
        return tree, made, now

    def test_drive_folders_are_made_several_at_once_and_only_once(self):
        tree, made, now = self.pretend_drive()
        wanted = {Path(f"new{a}/sub{b}") for a in range(5) for b in range(5)} | {Path("old/more"), Path("old"), Path(".")}
        ids, listings = self.d.make_folders(None, wanted, "top")
        self.assertEqual(len(made), 5 + 25 + 1)  # "old" was there
        self.assertGreater(now["most"], 1)
        self.assertLessEqual(now["most"], self.d.FOLDER_JOBS)
        for path in wanted - {Path(".")}:
            place = "top"
            for part in path.parts:
                place = tree[place][part]
            self.assertEqual(ids[path], place)
            self.assertIn(place, listings)

    def test_a_folder_drive_refuses_stops_the_rest(self):
        _tree, made, _now = self.pretend_drive(broken="a00")
        with self.assertRaises(SystemExit):
            self.d.make_folders(None, {Path(f"a{n:02}/in") for n in range(60)}, "top")
        self.assertLess(len(made), 40)
        self.assertNotIn("in", made)
        self.d.STOP.set()
        self.addCleanup(self.d.STOP.clear)
        with self.assertRaises(KeyboardInterrupt):
            self.d.make_folders(None, {Path("b")}, "top")

    def test_ctrl_c_stops_folders_that_are_waiting_to_try_again(self):
        self.pretend_drive()
        waited = []

        def create(auth, parent, name, quiet=False):
            if name == "a":
                raise KeyboardInterrupt
            waited.append(self.d.STOP.wait(10))
        self.d.create_folder = create
        self.addCleanup(self.d.STOP.clear)

        def paused(auth, parent, name, quiet=False):
            self.d.STOP.set()
            raise SystemExit("Drive said there were too many requests")
        with self.assertRaises(KeyboardInterrupt):
            self.d.make_folders(None, {Path("a"), Path("b")}, "top")
        self.assertNotIn(False, waited)
        self.d.STOP.clear()
        self.d.create_folder = paused
        with self.assertRaises(KeyboardInterrupt):  # a pause, and not a problem with Drive
            self.d.make_folders(None, {Path("a")}, "top")

    def test_a_folder_stops_before_the_limit(self):
        d = self.d
        d.DAILY_LIMIT, d.SINK = 1000, d.Uploads(None)

        def send(auth, path, *args, reserve=None, **kwargs):
            reserve(path, 400, 0)
            d.record_sent(400, flush=True)
            return "uploaded"

        with self.assertRaises(d.NoRoom):
            self.sync(send)

    def test_the_smallest_refusal_decides_the_wait(self):
        d = self.d

        def refuse(auth, path, *args, **kwargs):
            raise d.NoRoom({"a": 7, "b": 900, "c": 50}[path.name], path)

        with self.assertRaises(d.NoRoom) as caught:
            self.sync(refuse, jobs=3)
        self.assertEqual(caught.exception.needed, 7)

    def test_a_real_failure_is_named_not_waited_out(self):
        d = self.d

        def mixed(auth, path, *args, **kwargs):
            raise SystemExit("disk read failed") if path.name == "a" else d.NoRoom(5, path)

        with self.assertRaises(SystemExit) as caught:
            self.sync(mixed)
        self.assertNotIsInstance(caught.exception, d.NoRoom)
        self.assertIn("a: disk read failed", str(caught.exception))

    def test_750_in_a_file_name_is_not_a_limit(self):
        d = self.d

        def clash(auth, path, *args, **kwargs):
            raise d.Clash('"750 GB.zip" differs')

        with self.assertRaises(d.Clash):
            self.sync(clash)


class Accounts(Base):
    def keys(self, *values):
        class Keys:
            pending = list(values)

            def idle(self, seconds):
                return True

            def wait(self, seconds):
                return False

            def discard_keys(self):
                pass

            def next(self):
                return "key", self.pending.pop(0)

            next_action = next

        return Keys()

    def view(self, *keys):
        d = self.d
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s", "account": "a@x.test"})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "old", "access_token": "a", "expiry": 9e12})
        d.save_json(d.APP_DIR / "queue.json", [self.queued(self.big, status="paused")])
        d.screen = lambda lines: None
        auth = d.Auth()
        browser = d.Browser(auth, "a@x.test", self.keys(*keys), d.Uploads(auth))
        browser.ready, browser.stack = True, [{"id": "f", "name": "Drive"}]
        return browser

    def test_saying_no_keeps_everything(self):
        browser = self.view("n")
        browser.handle("key", "s", [])
        self.assertTrue(browser.uploads.items)
        self.assertEqual(browser.account, "a@x.test")

    def test_another_account_inherits_nothing(self):
        d = self.d
        browser = self.view("1")
        d.sign_in = lambda *args: {"refresh_token": "new", "access_token": "n", "expiry": 9e12}
        d.account_of = lambda token: "b@x.test"
        browser.keyboard.pending_drops = []
        browser.cache, browser.search, browser.note = {"f": ["secret"]}, "secret", "secret"
        browser.uploads.trouble = browser.uploads.warning = browser.uploads.holding = "secret"
        browser.uploads.verified, browser.uploads.copied = {"secret"}, ["secret"]
        before = self.big.read_bytes()
        browser.run_command("/account")
        left = browser.uploads
        self.assertEqual((browser.cache, browser.search, left.trouble, left.warning, left.holding,
                          left.verified, left.copied), ({}, "", "", "", "", set(), []))
        self.assertNotIn("secret", browser.note)
        self.assertEqual(self.big.read_bytes(), before)
        self.assertEqual((browser.account, browser.uploads.items, browser.stack), ("b@x.test", [], []))
        self.assertFalse((d.APP_DIR / "queue.json").exists())

    def test_sign_out_removes_the_token_and_queue(self):
        d = self.d
        browser = self.view("2")
        browser.run_command("/account")
        self.assertTrue(browser.signed_out)
        self.assertFalse(d.TOKEN_PATH.exists())
        self.assertFalse((d.APP_DIR / "queue.json").exists())

    def test_sign_out_through_bar_and_email_click_leaves_the_window(self):
        d = self.d
        d.revoke = lambda refresh: None
        # Signing out through /account in the bar returns False from handle() so Browser.run() exits.
        browser = self.view("2")
        browser.ready = False
        for key in "/account":
            self.assertTrue(browser.handle("key", key, []))
        self.assertFalse(browser.handle("key", "\n", []))
        self.assertTrue(browser.signed_out)
        self.assertIsNone(browser.auth)
        # Signing out by clicking the email in row 1 also returns False from handle().
        browser = self.view("2")
        browser.ready = False
        browser.header_lines()
        self.assertTrue(browser.account_span)
        self.assertFalse(browser.handle("click", f"{browser.account_span[0]};1", []))
        self.assertTrue(browser.signed_out)
        self.assertIsNone(browser.auth)

    def test_a_click_on_an_account_choice_works_while_the_release_is_waiting(self):
        browser, frames = self.view(), []
        self.d.screen = lambda lines: frames.append(lines)
        browser.keyboard = mock.Mock()
        browser.keyboard.idle.return_value = False
        browser.keyboard.next_action.side_effect = lambda: (
            "click", f"3;{next(n for n, row in enumerate(frames[-1], 1) if 'unlock code' in row)}")
        with mock.patch.object(browser, "change_unlock_code") as chosen:
            browser.account_menu()
            self.assertTrue(chosen.called)
            chosen.reset_mock()
            browser.keyboard.next_action.side_effect = lambda: ("key", "4")  # part of pasted text
            browser.account_menu()
            self.assertFalse(chosen.called)

    def test_switch_account_without_auth_does_not_crash(self):
        d = self.d
        browser = self.view()
        browser.auth = None
        with mock.patch.object(d, "sign_in", side_effect=AssertionError("should not sign in")):
            browser.switch_account()
        self.assertIn("not signed in", browser.note.lower())

    def test_saved_work_from_an_unknown_owner_is_not_inherited(self):
        d = self.d
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "destination": {"folder_id": "f"}})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "old"})
        d.account_of = lambda token: "a@x.test"
        d.keep_sign_in({"refresh_token": "new"}, "b@x.test")
        self.assertNotIn("destination", d.load_config())


class SignedOut(Base):
    def test_signing_out_leaves_no_name_or_work_behind(self):
        d = self.d
        d.revoke = lambda refresh: None
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s"})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        d.use_account("first@x.test")
        d.record_sent(7, flush=True)
        d.save_json(d.APP_DIR / "queue.json", [self.queued(self.big)])
        d.sign_out()
        left = " ".join(path.read_text() for path in d.APP_DIR.rglob("*") if path.is_file())
        self.assertNotIn("first@x.test", left)
        self.assertNotIn("big.bin", left)
        self.assertEqual(d.load_client()["client_id"], "c")
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        with mock.patch.object(d, "record_sent", side_effect=OSError("disk full")):
            d.sign_out()
        self.assertFalse(d.TOKEN_PATH.exists())
        d.use_account("second@x.test")
        self.assertEqual(d.sent_last_day(), 0)
        d.use_account("first@x.test")
        self.assertEqual(d.sent_last_day(), 7)


    def test_a_full_disk_cannot_keep_the_window_signed_in(self):
        d = self.d
        d.revoke = lambda refresh: None
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s", "account": "a@x.test"})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        uploads = d.Uploads(object())
        uploads.items = [self.queued(self.big, status="paused")]
        browser = d.Browser(uploads.auth, "a@x.test", mock.Mock(pending=[]), uploads)
        browser.keyboard.next_action.return_value = ("key", "2")
        d.screen, uploads.shared.sync = lambda lines: None, lambda leaving: None
        with mock.patch.object(d, "save_json", side_effect=OSError("disk full")):
            browser.account_menu()
        self.assertTrue(browser.signed_out and not d.TOKEN_PATH.exists())
        self.assertEqual((uploads.auth, browser.auth, uploads.items), (None, None, []))
        self.assertIn("couldn't be cleared", browser.leftover)


class Questions(Base):
    def test_a_paste_does_not_approve_a_replace(self):
        d = self.d
        d.screen = lambda lines: None
        uploads = d.Uploads(None)
        uploads.items = [self.queued(self.big, status="failed", ask="differs", targets=["there"])]

        class Keys:
            events = []

            def idle(self, seconds):
                return True

            def discard_keys(self):
                pass

            def next(self):
                return self.events.pop(0)

            next_action = next

        d.load_config = lambda: {}
        keys = Keys()
        browser = d.Browser(None, "a", keys, uploads)
        keys.events = [("drop", "2")]
        browser.ask(uploads.items[0])
        self.assertEqual(uploads.items[0]["status"], "failed")
        keys.events = [("key", "2"), ("key", "y")]
        browser.ask(uploads.items[0])
        self.assertEqual((uploads.items[0]["status"], uploads.items[0]["approved"]), ("waiting", ["there"]))


class Replacing(Base):
    def answer(self, *events):
        d = self.d
        d.screen, d.load_config = lambda lines: None, lambda: {}
        uploads = d.Uploads(None)
        uploads.items = [self.queued(self.big, status="failed", ask="differs",
                                     targets=[d.approval(self.big, "f", "there")])]

        class Keys:
            queue = list(events)

            def idle(self, seconds):
                return True

            def discard_keys(self):
                pass

            def next(self):
                return self.queue.pop(0)

            next_action = next

        d.Browser(None, "a", Keys(), uploads).ask(uploads.items[0])
        return uploads.items[0]["status"]

    def test_pressing_2_any_number_of_times_replaces_nothing(self):
        r = ("key", "2")
        self.assertEqual(self.answer(*[r] * 20, ("key", "n"), ("key", "3")), "failed")
        self.assertEqual(self.answer(*[r] * 20, ("key", "N"), ("key", "ESC")), "failed")
        self.assertEqual(self.answer(r, r, r, ("key", "QUIT")), "failed")

    def test_a_click_confirms_only_on_the_words(self):
        os.environ["COLUMNS"] = "100"
        self.addCleanup(os.environ.pop, "COLUMNS", None)
        click = lambda column, row: ("click", f"{column};{row}")
        # the header is two rows, row 3 is the question, then "Y  Yes       N  No" is row 5
        self.assertEqual(self.answer(("key", "2"), click(3, 3), click(3, 6), ("key", "n"), ("key", "3")), "failed")
        self.assertEqual(self.answer(("key", "2"), click(45, 5), click(10, 5), click(15, 5), ("key", "3")), "failed")
        self.assertEqual(self.answer(("key", "2"), click(3, 5)), "waiting")

    def test_only_y_confirms(self):
        self.assertEqual(self.answer(("key", "2"), ("key", "\n"), ("key", " "), ("key", "y")), "waiting")
        self.assertEqual(self.answer(("key", "2"), ("key", "Y")), "waiting")
        self.assertEqual(self.answer(("key", "r")), "failed")  # letters no longer choose


class SameSize(Base):
    """Name and size alone never prove that Drive has this file."""

    def test_different_contents_of_the_same_size_are_asked_about(self):
        sent = self.intercept_upload()
        with self.assertRaises(self.d.Clash) as caught:
            self.upload([self.drive_copy(b"y" * 1000)])
        self.assertFalse(caught.exception.failed_check)
        self.assertEqual(sent, [])
        self.upload([self.drive_copy(b"y" * 1000)], conflict="replace")
        self.assertEqual(sent, [("big.bin", "there")])

    def test_the_same_contents_are_skipped_as_checked(self):
        d = self.d
        d.SINK = d.Uploads(None)
        self.assertEqual(self.upload([self.drive_copy(self.big.read_bytes())]), "skipped")
        self.assertEqual(d.SINK.already_there(False), "already in Drive and matches your original")

    def test_what_cannot_be_compared_is_not_called_checked(self):
        d = self.d
        nothing_to_compare = {"id": "there", "size": "1000"}
        for existing, verify in (([nothing_to_compare], True), ([self.drive_copy(self.big.read_bytes())], False)):
            d.SINK = d.Uploads(None)
            self.assertEqual(d.upload_one(None, self.big, "f", False, verify, existing=existing), "skipped")
            self.assertEqual(d.SINK.already_there(False), "already in Drive, contents not checked")

    def test_a_mismatch_is_not_hidden_by_an_unchecked_twin(self):
        sent = self.intercept_upload()
        with self.assertRaises(self.d.Clash):
            self.upload([self.drive_copy(b"y" * 1000), {"id": "other", "size": "1000"}])
        self.assertEqual(sent, [])

    def test_a_file_edited_while_being_checked_is_not_called_a_match(self):
        d = self.d
        real = d.md5_file

        def edited(path):
            digest = real(path)
            os.utime(path, ns=(1, 1))
            return digest

        d.md5_file = edited
        with self.assertRaises(SystemExit) as caught:
            self.upload([self.drive_copy(self.big.read_bytes())])
        self.assertIn("changed while", str(caught.exception))

    def test_a_folder_checked_only_in_part_says_so(self):
        uploads = self.d.Uploads(None)
        uploads.verified, uploads.unchecked = {"a", "b"}, {"c"}
        self.assertEqual(uploads.already_there(True), "already in Drive, 2 checked and matching, the rest not checked")


class Review(Base):
    def test_a_question_is_not_counted_as_a_failure(self):
        d = self.d
        uploads = d.Uploads(None)
        uploads.items = [self.queued(self.big, status="failed", ask="differs")]
        self.assertIn("1 to review", uploads.summary())
        self.assertNotIn("failed", uploads.summary())
        d.load_config = lambda: {}
        os.environ["NO_COLOR"] = "1"
        self.addCleanup(os.environ.pop, "NO_COLOR", None)
        self.assertIn("UPLOADS (1, 1 to review)", d.Browser(None, "a", None, uploads).tab_bar())
        uploads.items.append(self.queued(self.big, status="failed"))
        self.assertIn("UPLOADS (2, 1 failed)", d.Browser(None, "a", None, uploads).tab_bar())
        uploads.items = []
        self.assertIn("none yet", uploads.summary())


class Colors(Base):
    def test_only_the_state_is_colored_and_no_color_turns_it_off(self):
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            uploads = self.d.Uploads(None)
            item = self.queued(self.big, status="done")
            row = uploads.rows_for(item, 80)[0]
            theme = self.d.themes.THEMES["midnight"]
            done_sgr = self.d.themes.sgr(theme.verified, theme.bg, True)
            self.assertTrue(row.startswith(f"big.bin  (1 B)  {done_sgr}done"), repr(row))
            self.assertNotIn("\033[32m", row)
            os.environ["NO_COLOR"] = "1"
            self.assertNotIn("\033", uploads.rows_for(item, 80)[0] + self.d.paint_counts("1 done, 2 failed"))

    def test_current_upload_row_keeps_progress_and_colors_only_state(self):
        d = self.d
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            uploads = d.Uploads(None)
            progress = "42%  ·  4.2 GB of 10.0 GB  ·  50.0 MB/s  ·  2m left"
            uploads.progress = progress
            theme = d.themes.THEMES["midnight"]
            primary_sgr = d.themes.sgr(theme.primary, theme.bg, True)

            short_item = self.queued(self.file("clip.mov", b"1"), status="uploading")
            uploads.current = short_item
            rows = uploads.rows_for(short_item, 90)
            self.assertEqual(len(rows), 2)
            row = rows[0]
            self.assertTrue(row.startswith(f"clip.mov  {primary_sgr}42%"), repr(row))
            self.assertNotIn("(1 B)", row)
            self.assertIn("\u2588", rows[1])  # gradient progress bar

            long_item = self.queued(self.file("a very long event name for raw footage.mov", b"1"), status="uploading")
            uploads.current = long_item
            narrow = uploads.rows_for(long_item, 72)[0]
            plain = d.re.sub(r"\033\[[0-9;]*m", "", narrow)
            self.assertLessEqual(d.columns(plain), 72, repr(plain))
            self.assertIn("50.0 MB/s", plain)
            self.assertIn("2m left", plain)
            self.assertNotIn("(1 B)", plain)
            self.assertIn(f"…  {primary_sgr}42%", narrow)

            spaced_item = self.queued(self.file("My  Clip.mov", b"1"), status="uploading")
            uploads.current = spaced_item
            spaced = uploads.rows_for(spaced_item, 90)[0]
            self.assertTrue(spaced.startswith(f"My  Clip.mov  {primary_sgr}42%"), repr(spaced))


class Themes(Base):
    def browser(self):
        keys = mock.Mock(pending=[])
        keys.idle.return_value = True
        keys.next_action.return_value = ("key", "ESC")
        return self.d.Browser(None, "a@x.test", keys, self.d.Uploads(None))

    def test_auto_reads_appearance_on_a_mac_and_falls_back(self):
        d = self.d
        with mock.patch.object(d.subprocess, "run") as defaults:
            with mock.patch.object(d.sys, "platform", "linux"):
                self.assertEqual(self.detect_theme(), "midnight")
            defaults.assert_not_called()
            with mock.patch.object(d.sys, "platform", "darwin"):
                for status, output, error, theme in [
                    (0, "Dark\n", "", "midnight"),
                    (0, "Light\n", "", "daylight"),
                    (1, "", "The domain/default pair of (AppleInterfaceStyle) does not exist", "daylight"),
                    (1, "", "Error: Could not find key 'AppleInterfaceStyle' in domain 'kCFPreferencesAnyApplication'.", "daylight"),
                    (1, "", "Permission denied", "midnight"),
                    (0, "Broken\n", "", "midnight"),
                ]:
                    defaults.return_value = d.subprocess.CompletedProcess([], status, output, error)
                    self.assertEqual(self.detect_theme(), theme)
                defaults.assert_called_with(["defaults", "read", "-g", "AppleInterfaceStyle"],
                                            capture_output=True, text=True, timeout=0.5)
                for error in (FileNotFoundError(), d.subprocess.TimeoutExpired([], 0.5)):
                    defaults.side_effect = error
                    self.assertEqual(self.detect_theme(), "midnight")

    def test_theme_is_local_and_survives_account_changes_and_reopening(self):
        d = self.d
        d.auto_theme.return_value = "daylight"
        d.save_json(d.CONFIG_PATH, {"keep": "value", "account": "a@x.test", "destination": {"folder_id": ""}})
        browser = self.browser()
        self.assertEqual((browser.theme, browser.shown_theme()), ("auto", "daylight"))
        browser.run_command("/themes cyber-dark")
        self.assertEqual(d.load_config(), {"keep": "value", "account": "a@x.test",
                                           "destination": {"folder_id": ""}, "theme": "cyber-dark"})
        shared = browser.uploads.shared
        with mock.patch.object(shared, "ask", return_value={"id": "list"}) as send, \
                mock.patch.object(d, "computer_name", return_value="Mac"), mock.patch.object(d, "computer_id", return_value="mac"):
            shared.write(leaving=False)
        self.assertEqual(set(send.call_args.args[2]), {"name", "updated", "cleared", "items", "sent"})
        d.keep_sign_in({"refresh_token": "mock"}, "b@x.test")
        d.sign_out()
        self.assertEqual(d.load_config(), {"keep": "value", "theme": "cyber-dark"})
        fresh = self.browser()
        self.assertEqual(fresh.shown_theme(), "cyber-dark")
        fresh.run_command("/themes auto")
        self.assertEqual(self.browser().shown_theme(), "daylight")
        self.assertEqual(d.load_config()["theme"], "auto")

    def test_damaged_or_unknown_theme_values_use_auto(self):
        d = self.d
        d.auto_theme.return_value = "daylight"
        for value in ("night", "", {}, ["daylight"], 1, True, None):
            d.save_json(d.CONFIG_PATH, {"theme": value})
            browser = self.browser()
            self.assertEqual((browser.theme, browser.shown_theme()), ("auto", "daylight"))

    def test_preview_esc_enter_and_number(self):
        d, browser, frames = self.d, self.browser(), []
        d.screen = lambda lines: frames.append((browser.shown_theme(), lines))
        with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((80, 24))):
            browser.keyboard.next_action.side_effect = [("key", "DOWN"), ("key", "DOWN"), ("key", "ESC")]
            browser.theme_menu()
            self.assertEqual([theme for theme, _lines in frames], ["midnight", "midnight", "daylight"])
            plain = [d.SGR.sub("", row) for row in frames[-1][1]]
            self.assertTrue(plain[3].startswith("Choose a theme"))
            self.assertEqual([row.lstrip("\u203a ").split()[0] for row in plain[5:10]], list("12345"))
            self.assertTrue(plain[7].startswith("\u203a 3"))
            self.assertIn("Active", plain[5])
            self.assertIn("Crisp light mode", plain[7])
            self.assertTrue(all(len(row) < 80 for row in plain))
            self.assertTrue("stay saved on this Mac." in " ".join(plain))
            self.assertIn("3 of 17", plain[3])
            self.assertFalse(d.CONFIG_PATH.exists())
            self.assertEqual(browser.shown_theme(), "midnight")
            browser.keyboard.next_action.side_effect = [("key", "5")]
            browser.theme_menu()
            browser.keyboard.next_action.side_effect = [("key", "UP"), ("key", "\r")]
            browser.theme_menu()
        self.assertEqual((browser.shown_theme(), d.load_config()["theme"]), ("cyber-dark", "cyber-dark"))

    def test_header_and_picker_clicks_fit_at_80_and_in_smaller_windows(self):
        d, browser, frames = self.d, self.browser(), []
        d.screen = frames.append
        browser.update = "2.0.1"
        for width, height in ((80, 24), (45, 8), (26, 5)):
            with self.subTest(width=width), mock.patch.object(
                    d.shutil, "get_terminal_size", return_value=os.terminal_size((width, height))):
                browser.run_command("/themes auto")
                header, tabs = [d.SGR.sub("", row) for row in browser.header_lines()]
                button = header.index("[Theme]") + 1
                self.assertEqual(browser.theme_span, (button, button + 6))
                self.assertLess(d.columns(header), width)
                self.assertLess(d.columns(tabs), width)
                self.assertGreater(browser.account_span[0], button + 6)
                browser.keyboard.next_action.side_effect = [
                    ("key", "DOWN"), ("key", "DOWN"), ("click", f"2;{8 if height == 24 else 4 + min(2, height - 4)}"),
                ]
                self.assertTrue(browser.handle("click", f"{button};1", []))
                self.assertEqual(browser.theme, "daylight")
                with mock.patch.object(browser, "account_menu") as account:
                    browser.handle("click", f"{browser.account_span[0]};1", [])
                    account.assert_called_once()

    def test_header_click_leaves_the_question_waiting(self):
        d, browser, frames = self.d, self.browser(), []
        d.screen = frames.append
        d.CLICK_WAIT = 60  # even an immediate header click opens the picker
        browser.header_lines()
        browser.keyboard.next_action.side_effect = [
            ("click", f"{browser.theme_span[0]};1"), ("key", "5"), ("key", "n"),
        ]
        self.assertFalse(browser.yes_no("Upload these?"))
        self.assertEqual(browser.theme, "cyber-light")
        self.assertEqual(*([d.SGR.sub("", row) for row in frame] for frame in (frames[0], frames[-1])))
        self.assertIn("Choose a theme", "\n".join(frames[1]))
        self.assertEqual(frames[-1][-1], d.ANSWERS)

    def test_bar_commands_work_on_each_tab_and_help_lists_them(self):
        d, browser = self.d, self.browser()
        for tab in ("organize", "folders", "queue"):
            browser.show_tab(tab)
            for key in "/themes   daylight":
                self.assertTrue(browser.handle("key", key, []))
                self.assertFalse(browser.search)
            browser.handle("key", "\n", [])
            self.assertEqual((browser.theme, browser.bar), ("daylight", ""))
        with mock.patch.object(browser, "theme_menu") as picker:
            for command in ("/themes", "/th"):
                for key in command + "\n":
                    browser.handle("key", key, [])
            self.assertEqual(picker.call_count, 2)
        for key in "/themes unknown\n":
            browser.handle("key", key, [])
        self.assertTrue(all(name in browser.note for name in d.THEME_NAMES))
        self.assertEqual(browser.theme, "daylight")
        with mock.patch.object(d, "screen") as screen:
            browser.run_command("/help")
        self.assertIn("/themes", " ".join(screen.call_args.args[0]))
        self.assertTrue(all(name in " ".join(screen.call_args.args[0]).split() for name in d.THEME_NAMES))

    def test_save_failure_leaves_previous_theme_and_says_what_happened(self):
        d, browser, frames = self.d, self.browser(), []
        d.screen = frames.append
        with mock.patch.object(d, "save_json", side_effect=OSError("full disk")):
            browser.keyboard.next_action.side_effect = [("key", "DOWN"), ("key", "3"), ("key", "ESC")]
            browser.theme_menu()
        self.assertIn("Couldn't save the theme on this Mac.", "\n".join(frames[-1]))
        self.assertEqual((browser.theme, browser.shown_theme()), ("auto", "midnight"))
        self.assertFalse(d.CONFIG_PATH.exists())

    def test_screen_restores_the_background_after_resets_and_repaints(self):
        d, browser = self.d, self.browser()
        d.LOCAL.browser = browser
        rows = [d.Chrome("title\033[0m account"), "word\033[0m next", "", d.Selected("  selected")]
        with mock.patch.dict(os.environ, {"COLORTERM": "24bit"}), mock.patch.object(d, "eprint") as output:
            os.environ.pop("NO_COLOR", None)
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((80, 24))):
                d.screen(rows)
                d.screen(rows)
                output.assert_called_once()
                frame = output.call_args.args[0]
                midnight = d.themes.THEMES["midnight"]
                for bg_hex, text in ((midnight.surface, " account"), (midnight.bg, " next"), (midnight.surfaceHover, "")):
                    self.assertIn("\033[0m" + d.themes.sgr(midnight.textPrimary, bg_hex, True) + text, frame)
                painted = frame.split("\n")
                self.assertEqual(len(painted), 24)  # every row of the window, to its edge, in the theme
                self.assertTrue(all(len(d.re.sub(r"\033\[[0-9;]*[A-Za-z]", "", row)) == 80 for row in painted))
                self.assertTrue(painted[-1].endswith(d.themes.sgr(midnight.textPrimary, midnight.bg, True) + " " * 80))
                self.assertIn("\033[38;2;238;242;247;48;2;13;16;23m", frame)
                browser.apply_theme("daylight")
                d.screen(rows)
                self.assertEqual(output.call_count, 2)
                self.assertIn("\033[38;2;17;24;39;48;2;255;255;255m", output.call_args.args[0])
                os.environ["COLORTERM"] = "other"
                d.screen(rows)
                self.assertIn("\033[38;5;234;48;5;231m", output.call_args.args[0])
                os.environ["NO_COLOR"] = "1"
                d.screen([d.paint("Team", "primary"), rows[-1]])
                frame = output.call_args.args[0]
                self.assertNotIn("[38;", frame)
                self.assertNotIn("[48;", frame)
                self.assertNotIn("\033[34m", frame)
                self.assertIn("\033[7m  selected", frame)

    def test_selected_row_fills_surface_hover_and_only_neon_themes_draw_left_bar(self):
        d = self.d
        daylight = d.themes.THEMES["daylight"]
        row = d.themed_row(d.Selected("  clip.mov "), daylight, True, 20)
        self.assertEqual(d.SGR.sub("", row), "\033[K" + "  clip.mov ".ljust(20))
        self.assertIn(d.themes.sgr(daylight.textPrimary, daylight.surfaceHover, True), row)
        self.assertNotIn("\u258c", row)
        cyber = d.themes.THEMES["cyber-dark"]
        neon_row = d.themed_row(d.Selected("  clip.mov "), cyber, True, 20)
        self.assertIn(d.themes.sgr(cyber.primary, cyber.surfaceHover, True) + "\u258c", neon_row)
        self.assertEqual(len(d.re.sub(r"\033\[[0-9;]*[A-Za-z]", "", neon_row)), 20)

    def test_keys_and_answers_are_drawn_as_buttons(self):
        d = self.d
        cyber_light = d.themes.THEMES["cyber-light"]
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            browser = self.browser()
            browser.apply_theme("cyber-light")
            d.LOCAL.browser = browser
            self.addCleanup(setattr, d.LOCAL, "browser", None)
            keys = d.themed_row(d.legend([("S", "sort"), ("Esc", "back")], 60)[0], cyber_light, True, 60)
            self.assertIn(d.themes.sgr(cyber_light.textPrimary, cyber_light.chipBg, True, bold=True) + " S ", keys)
            self.assertIn(d.themes.sgr(cyber_light.textPrimary, cyber_light.chipBg, True, bold=True) + " Esc ", keys)
            self.assertEqual(d.SGR.sub("", keys).rstrip(), "\033[K S sort   Esc back")
            def drawn(role, ground):
                return d.themes.sgr(getattr(cyber_light, role), getattr(cyber_light, ground), True, bold=True)

            answers = d.themed_row(d.ANSWERS, cyber_light, True, 60)
            self.assertEqual(d.SGR.sub("", answers).rstrip(), "\033[K" + d.ANSWERS)  # a click counts by column
            self.assertIn(drawn("verified", "chipBg") + "Y  Yes", answers)
            self.assertIn(drawn("error", "chipBg") + "N  No", answers)
            active_tab = d.paint(" ORGANIZE ", "primary", bg="primaryBg", bold=True)
            self.assertIn(drawn("primary", "primaryBg") + " ORGANIZE ",
                          d.themed_row(d.Chrome(active_tab), cyber_light, True, 60))

    def roomy(self, width=120, height=36):
        """A signed-in view in a window with margins, and what reaches the terminal."""
        d, browser, out = self.d, self.browser(), []
        browser.uploads_open, browser.theme = True, "cyber-dark"
        d.LOCAL.browser = browser
        self.addCleanup(setattr, d.LOCAL, "browser", None)
        for patch in (mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}),
                      mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((width, height))),
                      mock.patch.object(d, "eprint", lambda text, **_more: out.append(text))):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("NO_COLOR", None)
        d.LOCAL.frame = None
        plain = lambda: [d.re.sub(r"\033\[[0-9;]*[A-Za-z]", "", row) for row in out[-1].split("\n")]
        return browser, plain

    def click_on(self, browser, plain, words):
        """What a click on these words, where they are in the window, does through the real keyboard code."""
        return browser.handle(*self.where(plain, words), getattr(browser, "drive_rows", []))

    def test_a_roomy_window_follows_the_design(self):
        browser, plain = self.roomy()
        browser.draw([{"id": "s", "name": "Films", "mimeType": self.d.FOLDER_MIME}])
        rows = plain()
        self.assertEqual((len(rows), {len(row) for row in rows}), (36, {120}))
        self.assertEqual(rows[0].strip(), "")
        self.assertRegex(rows[1], r"^  DRIVE TUNNEL    ORGANIZE    GOOGLE DRIVE    UPLOADS \(0\) +\[Theme\]  a@x.test   $")
        self.assertEqual(rows[2], "\u2582" * 120)
        self.assertEqual((rows[-3], rows[-1].strip()), ("\u2594" * 120, ""))
        self.assertRegex(rows[-2], r"^   Enter open   / search   Q quit")

    def test_drives_are_colored_lined_up_and_still_clicked_below_the_line(self):
        d = self.d
        browser, plain = self.roomy()
        drives = [{**d.MY_DRIVE, "mimeType": d.FOLDER_MIME},
                  *({"id": n, "name": n, "mimeType": d.FOLDER_MIME} for n in ("Films", "A longer drive name"))]
        browser.draw(drives)
        rows = plain()
        self.assertEqual(len({row.index("Personal") if "Personal" in row else row.index("Team ")
                              for row in rows if "Personal" in row or "Team " in row and "usually" not in row}), 1)
        self.assertEqual(sum(row.strip() == "\u2500" * 115 for row in rows), 1)
        for at, name in enumerate(("My Drive", "Films", "A longer drive name")):
            self.click_on(browser, plain, f"\u25b8 {name}")
            self.assertEqual(browser.index, at)
            browser.last_click = ()
        for width, height in ((80, 24), (40, 12), (26, 8)):  # nothing wraps or falls off in a small window
            d.shutil.get_terminal_size.return_value = os.terminal_size((width, height))
            browser.draw(drives)
            self.assertEqual({d.columns(row) for row in plain()}, {width})
            self.assertEqual(len(plain()), height)

    def test_clicks_land_on_the_words_inside_the_margins(self):
        browser, plain = self.roomy()
        drives = [{"id": n, "name": n, "mimeType": self.d.FOLDER_MIME} for n in ("Films", "Marketing")]
        browser.draw(drives)
        self.click_on(browser, plain, "Marketing")
        self.assertEqual((browser.index, browser.stack), (1, []))
        with mock.patch.object(browser, "account_menu") as account, mock.patch.object(browser, "theme_menu") as theme:
            self.click_on(browser, plain, "a@x.test")
            self.click_on(browser, plain, "[Theme]")
            self.assertEqual((account.call_count, theme.call_count), (1, 1))
        self.click_on(browser, plain, "UPLOADS")
        self.assertTrue(browser.ready)
        browser.draw([])
        self.click_on(browser, plain, "ORGANIZE")
        self.assertTrue(browser.organizing)

    def test_answers_and_themes_can_be_clicked_inside_the_margins(self):
        d = self.d
        for words, there in (("Y  Yes", True), ("N  No", False)):
            browser, plain = self.roomy()
            browser.keyboard.next_action.side_effect = lambda: self.where(plain, words)
            with mock.patch.object(d, "CLICK_WAIT", 0):
                self.assertEqual(browser.yes_no("Upload these?", ("In: Films",), True), there)
        browser, plain = self.roomy()
        browser.keyboard.next_action.side_effect = lambda: self.where(plain, "Daylight")
        browser.theme_menu()
        self.assertEqual(browser.theme, "daylight")

    def where(self, plain, words):
        row = next(n for n, line in enumerate(plain(), 1) if words in line)
        return self.press(plain()[row - 1].index(words) + 1, row)

    def press(self, column, row):
        """A mouse click on this cell of the window, as the keyboard code reports it."""
        with mock.patch.object(self.d.os, "read", return_value=f"\033[<0;{column};{row}M".encode()), \
                mock.patch.object(self.d.select, "select", return_value=([], [], [])):
            return self.d.Keyboard(0).next()

    def ready_for_taps(self):
        self.d.LOCAL.keycaps_since = 0  # these keys have been on screen for a while

    def test_keys_at_the_bottom_can_be_clicked(self):
        d = self.d
        films = [{"id": "s", "name": "Films", "mimeType": d.FOLDER_MIME}]
        for size in ((120, 36), (60, 20)):  # with margins, and without
            browser, plain = self.roomy(*size)
            browser.draw(films)
            self.assertEqual(self.where(plain, "Enter open"), ("none", ""))  # they have only just appeared
            for words, event in (("Enter open", ("key", "\r")), ("open   /", ("key", "\r")), ("/ search", ("key", "/")),
                                 ("Q quit", ("key", "q"))):
                self.ready_for_taps()
                self.assertEqual(self.where(plain, words), event, (size, words))
            self.click_on(browser, plain, "Enter open")
            self.assertEqual(browser.stack, [{"id": "s", "name": "Films"}])
            browser.draw(films)  # other keys now: the second half of a double click presses none of them
            self.assertEqual(self.where(plain, "U upload here"), ("none", ""))
            d.LOCAL.browser = None
            d.LOCAL.keycaps = {}

    def test_a_double_click_on_a_key_presses_it_once(self):
        d = self.d
        browser, plain = self.roomy()
        browser.draw([])
        self.ready_for_taps()
        row = next(n for n, line in enumerate(plain(), 1) if "Q quit" in line)
        click = f"\033[<0;{plain()[row - 1].index('Q quit') + 1};{row}M".encode()
        keyboard = d.Keyboard(0)
        with mock.patch.object(d.os, "read", return_value=click * 2), \
                mock.patch.object(d.select, "select", return_value=([], [], [])):
            self.assertEqual([keyboard.next(), keyboard.next()], [("key", "q"), ("none", "")])

    def test_a_double_click_on_a_key_cannot_answer_what_it_opened(self):
        d = self.d
        browser, plain = self.roomy(70, 20)
        browser.draw([])
        self.ready_for_taps()
        row = next(n for n, line in enumerate(plain(), 1) if "Q quit" in line)
        column = plain()[row - 1].index("Q quit") + 1
        click, keyboard = f"\033[<0;{column};{row}M".encode(), d.Keyboard(0)
        with mock.patch.object(d.os, "read", return_value=click), \
                mock.patch.object(d.select, "select", return_value=([], [], [])):
            self.assertEqual(keyboard.next(), ("key", "q"))
            d.screen([*[""] * (row - 1), d.ANSWERS])  # a question with its answers where the key was
            self.assertEqual(keyboard.next(), ("none", ""))
            keyboard.tapped -= d.TAP_WAIT
            self.assertEqual(keyboard.next(), ("click", f"{column};{row}"))

    def test_the_button_coming_up_does_not_cancel_a_clicked_key(self):
        d = self.d
        browser, plain = self.roomy()
        browser.ready = True
        browser.draw([])
        self.ready_for_taps()
        row = next(n for n, line in enumerate(plain(), 1) if "O add files" in line)
        at, keyboard = f"{plain()[row - 1].index('O add files') + 1};{row}", d.Keyboard(0)
        press, release = f"\033[<0;{at}M".encode(), f"\033[<0;{at}m".encode()
        # (what each read brings, whether nothing else is on its way)
        for reads, idle in (([press + release], True), ([press, release], True), ([press], True),
                            ([press + release + b"\x1b"], False), ([press, release, b"\x1b"], False), ([press, b"1"], False)):
            left = list(reads)
            keyboard.pending, keyboard.tapped = [], float("-inf")
            with mock.patch.object(d.os, "read", side_effect=lambda *_: left.pop(0)), \
                    mock.patch.object(d.select, "select", side_effect=lambda *_: ([0] if left else [], [], [])):
                self.assertEqual(keyboard.next(), ("key", "o"))
                self.assertEqual(keyboard.idle(0.1), idle, reads)
                if not idle:  # and what is on its way is still read
                    self.assertIn(keyboard.next(), (("key", "ESC"), ("key", "1")))

    def test_setup_offers_enter_only_when_it_opens_something(self):
        browser, plain = self.roomy()
        browser.setup, browser.stack = True, [{"id": "s", "name": "Films"}]
        for rows, offered in (([], False), ([{"id": "f", "name": "a.mov", "mimeType": "video/mp4"}], False),
                              ([{"id": "g", "name": "Raw", "mimeType": self.d.FOLDER_MIME}], True)):
            browser.draw(rows)
            self.assertEqual("Enter open" in "\n".join(plain()), offered)
            self.assertIn("Space use this folder", "\n".join(plain()))

    def test_a_clicked_letter_is_never_typed_and_never_a_yes(self):
        d = self.d
        browser, plain = self.roomy()
        browser.bar = "fi"
        browser.draw([])
        for words, event in (("Q quit", ("none", "")), ("Enter open", ("key", "\r"))):
            self.ready_for_taps()
            self.assertEqual(self.where(plain, words), event)
        rows = d.legend([("\u2191\u2193", "scroll"), ("Y", "send"), ("N", "don't send"), ("1-5", "pick")], 100)
        self.assertEqual([key for _start, _end, key in rows[0].spans], ["UP", "DOWN", "n"])
        text = d.SGR.sub("", rows[0])
        for start, _end, key in rows[0].spans[:2]:
            self.assertIn({"UP": "\u2191", "DOWN": "\u2193"}[key], text[start - 1:_end])

    def test_a_wrapped_key_list_is_clicked_on_the_right_row(self):
        for plain_colors in ("", "1"):
            with mock.patch.dict(os.environ, {"NO_COLOR": plain_colors}):
                rows = self.d.legend([("S", "sort"), ("U", "upload"), ("C", "compress"), ("Esc", "back")], 24)
                self.assertGreater(len(rows), 1)
                found = [(self.d.SGR.sub("", row)[start - 1:end].split(), key) for row in rows for start, end, key in row.spans]
                self.assertEqual(found, [(["S", "sort"], "s"), (["U", "upload"], "u"),
                                         (["C", "compress"], "c"), (["Esc", "back"], "ESC")])

    def test_plugged_in_disks_come_first_and_never_move_the_highlight(self):
        d = self.d
        browser, plain = self.roomy()
        disk = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, disk)
        home = disk / "home"
        (home / "Desktop").mkdir(parents=True)
        (home / "Documents").mkdir()
        browser.organizing = True
        with mock.patch.object(d.Path, "home", return_value=home), mock.patch.object(d, "connected_disks", return_value=[]) as disks:
            browser.draw([])
            self.assertEqual([row[0] for row in browser.listing()], ["Desktop", "Documents"])
            disks.return_value = [disk]
            browser.draw([])
            self.assertEqual([row[0] for row in browser.listing()], [disk.name, "Desktop", "Documents"])
            self.assertEqual(browser.listing()[browser.cursor][0], "Desktop")
            disks.return_value = []
            browser.draw([])
            self.assertEqual(browser.listing()[browser.cursor][0], "Desktop")
            browser.search, browser.cursor = "o", 0  # the same with a filter on
            browser.draw([])
            before = browser.listing()[browser.cursor][0]
            disks.return_value = [disk / "o"]
            (disk / "o").mkdir()
            browser.draw([])
            self.assertEqual((browser.listing()[0][0], browser.listing()[browser.cursor][0]), ("o", before))

    def test_a_small_window_keeps_the_bright_edge_and_the_arrow_hint(self):
        d = self.d
        browser, plain = self.roomy(70, 20)
        browser.draw([{"id": "s", "name": "Films", "mimeType": d.FOLDER_MIME}])
        self.assertTrue(any(row.startswith("\u258c\u25b8 Films") for row in plain()))
        browser.keyboard.next_action.return_value = ("key", "ESC")
        browser.theme_menu()
        self.assertTrue(any("\u2191\u2193 and Enter choose" in row for row in plain()))

    def test_a_big_folder_does_not_measure_every_name(self):
        browser, _plain = self.roomy()
        browser.stack = [{"id": "s", "name": "Films"}]
        rows = [{"id": str(n), "name": f"{n}.mov", "mimeType": "video/mp4"} for n in range(500)]
        with mock.patch.object(self.d, "printable", side_effect=self.d.printable) as cleaned:
            browser.draw(rows)
        self.assertLess(cleaned.call_count, 200)

    def test_a_click_after_resizing_answers_nothing(self):
        d = self.d
        browser, plain = self.roomy(80, 26)
        def resized():
            row = next(n for n, line in enumerate(plain(), 1) if "Y  Yes" in line)
            d.shutil.get_terminal_size.return_value = os.terminal_size((79, 26))
            return self.press(4, row - 1)  # the question, one row above the visible Yes
        for words, there in (("Y  Yes", True), ("N  No", False)):  # it stays open, and a fresh click answers it
            d.shutil.get_terminal_size.return_value = os.terminal_size((80, 26))
            turns = iter((resized, lambda: self.where(plain, words)))
            browser.keyboard.next_action.side_effect = lambda: next(turns)()
            with mock.patch.object(d, "CLICK_WAIT", 0):
                self.assertEqual(browser.yes_no("Upload these?", ("In: Films",), True), there)
            self.assertIsNone(next(turns, None))
        d.shutil.get_terminal_size.return_value = os.terminal_size((80, 26))
        browser.draw([])
        d.shutil.get_terminal_size.return_value = os.terminal_size((79, 26))
        self.assertTrue(all(self.press(column, row) == ("key", "RESIZED") for column in (1, 4, 15) for row in range(1, 27)))
        browser.draw([])  # drawn again for this size, so clicks count
        self.assertEqual(self.press(4, 5), ("click", "4;5"))

    def test_a_second_click_read_before_a_resize_is_dropped(self):
        d = self.d
        browser, _plain = self.roomy(120, 36)
        browser.draw([])
        keyboard = d.Keyboard(0)
        with mock.patch.object(d.os, "read", return_value=b"\033[<0;9;9M\033[<0;9;9M"), \
                mock.patch.object(d.select, "select", return_value=([], [], [])):
            self.assertEqual(keyboard.next(), ("click", "7;8"))
            d.shutil.get_terminal_size.return_value = os.terminal_size((79, 26))
            browser.draw([])
            self.assertEqual(keyboard.next(), ("key", "RESIZED"))

    def test_replacing_is_asked_again_after_a_resize(self):
        d = self.d
        browser, plain = self.roomy(81, 25)
        browser.keyboard.pending, browser.keyboard.next = [], mock.Mock(return_value=("key", "x"))
        name = "a long name " * 12 + "end.mov"
        def grown():
            d.shutil.get_terminal_size.return_value = os.terminal_size((81, 26))
            return "key", "y"
        turns = iter((grown, lambda: ("key", "n")))
        browser.keyboard.next_action.side_effect = lambda: next(turns)()
        self.assertFalse(browser.sure_to_replace([{"targets": [f"{name}|f|id"]}]))
        shown = " ".join(" ".join(plain()).split())
        self.assertIn(" ".join(name.split()), shown)  # all of it, inside the new margins
        turns = iter((lambda: ("key", "y"),))
        self.assertTrue(browser.sure_to_replace([{"targets": [f"{name}|f|id"]}]))

    def test_the_margins_cannot_be_clicked(self):
        browser, plain = self.roomy()
        browser.setup, browser.stack = True, [{"id": "t", "name": "Team"}]
        browser.draw([])
        row = next(n for n, line in enumerate(plain(), 1) if "Use this folder" in line)
        for column in (1, 2):
            self.assertEqual(self.press(column, row), ("none", ""))
        self.assertEqual(self.press(3, row)[0], "click")
        for column, row in ((30, 1), (30, 36), (119, 9), (120, 9)):
            self.assertEqual(self.press(column, row), ("none", ""))
        self.assertEqual(self.press(118, 35), ("click", "116;34"))

    def test_tabs_are_clicked_where_they_were_drawn(self):
        browser, plain = self.roomy(93, 36)
        browser.draw([])
        self.assertIn("UPLOADS", plain()[1])
        browser.uploads.items = [self.queued(self.big, status="failed", id=str(n)) for n in range(1000)]
        self.click_on(browser, plain, "UPLOADS")  # they would not fit on that row any more
        self.assertTrue(browser.ready)
        browser.draw([])
        self.assertIn("UPLOADS", plain()[2])

    def test_a_long_email_or_a_small_window_keeps_the_tabs_on_their_own_row(self):
        for width, height, account, first in ((120, 36, "a" * 60 + "@x.test", 1), (79, 36, "a@x.test", 0), (120, 25, "a@x.test", 0)):
            browser, plain = self.roomy(width, height)
            browser.account = account
            browser.draw([])
            self.assertNotIn("ORGANIZE", plain()[first])
            self.assertIn("ORGANIZE", plain()[first + 1])
            self.click_on(browser, plain, "ORGANIZE")
            self.assertTrue(browser.organizing)

    def test_exact_spec_hex_values_are_emitted_without_contrast_modification(self):
        d = self.d
        midnight = d.themes.THEMES["midnight"]
        cyber_light = d.themes.THEMES["cyber-light"]
        self.assertEqual(d.themes.sgr(midnight.primary, midnight.bg, True), "\033[38;2;91;156;246;48;2;13;16;23m")
        self.assertEqual(d.themes.sgr(midnight.textMuted, midnight.bg, True), "\033[38;2;94;107;130;48;2;13;16;23m")
        self.assertEqual(d.themes.sgr(cyber_light.primary, cyber_light.bg, True), "\033[38;2;0;140;179;48;2;246;248;255m")

    def test_view_resets_before_normal_output_on_quit_interrupt_and_error(self):
        d = self.d
        for failure in (None, KeyboardInterrupt, RuntimeError):
            def run(browser):
                d.screen(["Inside"])
                if failure:
                    raise failure

            with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}), mock.patch.object(d, "eprint") as output, \
                    mock.patch.object(d, "set_up", return_value=(None, "not signed in", "Skipped")), \
                    mock.patch.object(d, "keep_awake"), mock.patch.object(d.Browser, "run", run), \
                    mock.patch("sys.stdin") as stdin, mock.patch("termios.tcgetattr"), \
                    mock.patch("termios.tcsetattr"), mock.patch("tty.setcbreak"):
                os.environ.pop("NO_COLOR", None)
                os.environ.pop("DRIVE_TUNNEL_APP", None)
                stdin.isatty.return_value, stdin.fileno.return_value = True, 0
                if failure:
                    with self.assertRaises(failure):
                        d.command_start(None)
                else:
                    d.command_start(None)
                self.assertIn("\033[38;2;", output.call_args_list[1].args[0])
                self.assertTrue(output.call_args.args[0].startswith("\033[0m"))
                self.assertIn("\033[?1049l", output.call_args.args[0])
                self.assertIsNone(d.LOCAL.browser)
                midnight = d.themes.THEMES["midnight"]
                self.assertEqual(
                    d.tone("done", "verified", mock.Mock()),
                    f"{d.themes.sgr(midnight.verified, midnight.bg, True)}done\033[0m",
                )


class LongNames(Base):
    def test_the_name_is_shortened_before_the_message(self):
        os.environ["NO_COLOR"] = "1"
        self.addCleanup(os.environ.pop, "NO_COLOR", None)
        uploads = self.d.Uploads(None)
        item = self.queued(self.file("a very long name for a piece of footage.bin", b"1"),
                           status="done", detail="already in Drive and matches your original")
        row = uploads.rows_for(item, 78)[0]
        self.assertTrue(row.endswith("matches your original") and "…" in row and len(row) <= 78, row)


class Layout(Base):
    def test_a_line_break_in_a_name_does_not_move_the_answers(self):
        d = self.d
        os.environ["COLUMNS"], os.environ["NO_COLOR"] = "100", "1"
        self.addCleanup(os.environ.pop, "COLUMNS", None)
        self.addCleanup(os.environ.pop, "NO_COLOR", None)
        frames = []
        d.screen, d.load_config = frames.append, lambda: {}

        class Keys:
            def idle(self, seconds):
                return True

            def next(self):
                return "key", "n"

            next_action = next

        browser = d.Browser(None, "a", Keys(), d.Uploads(None))
        browser.sure_to_replace([{"targets": [d.approval(Path("/x/two\nlines.bin"), "f", "id")]}])
        self.assertFalse(any("\n" in line for line in frames[-1]))
        self.assertIn("two?lines.bin", frames[-1][2])

    def test_a_copy_of_a_file_edited_meanwhile_is_not_called_done(self):
        d = self.d
        sent = self.intercept_upload()

        def edited(*args):
            os.utime(self.big, ns=(1, 1))
            return "big (2).bin", True

        d.copy_name = edited
        with self.assertRaises(SystemExit):
            self.upload([self.drive_copy(b"other")], conflict="copy")
        self.assertEqual(sent, [])

    def test_an_arrow_after_a_slash_still_searches(self):
        d = self.d
        d.load_config = lambda: {}

        class Keys:
            pending = []
            waiting = [("key", "DOWN")]

            def idle(self, seconds):
                return not self.waiting

            def next(self):
                return self.waiting.pop(0)

        browser = d.Browser(None, "a", Keys(), d.Uploads(None))
        browser.stack = [{"id": "f", "name": "Drive"}]
        browser.handle("key", "/", [])
        self.assertEqual((browser.searching, browser.ready, Keys.pending), (True, False, [("key", "DOWN")]))


class SecondLook(Base):
    def keys(self, *events):
        class Keys:
            pending = list(events)

            def idle(self, seconds):
                return not self.pending

            def next(self):
                return self.pending.pop(0)

        return Keys()

    def searching(self, *after):
        d = self.d
        d.load_config = lambda: {}
        browser = d.Browser(None, "a", self.keys(*after), d.Uploads(None))
        browser.stack, browser.searching = [{"id": "f", "name": "Drive"}], True
        return browser

    def test_a_path_typed_out_while_searching_is_a_drop(self):
        for first, after in (("/", "U"), ("'", "/")):
            browser = self.searching(("key", after))
            browser.handle("key", first, [])
            self.assertEqual((browser.ready, browser.searching, browser.typed), (True, False, first), first)

    def test_an_apostrophe_in_a_search_stays_in_the_search(self):
        browser = self.searching(("key", "s"))
        browser.handle("key", "'", [])
        self.assertEqual((browser.ready, browser.search), (False, "'"))

    def test_a_swapped_file_of_the_same_size_and_date_is_not_called_a_match(self):
        d = self.d
        match = self.drive_copy(self.big.read_bytes())
        real = d.md5_file

        def swapped(path):
            digest, old = real(path), path.stat()
            other = self.file("other.bin", b"z" * old.st_size)
            os.utime(other, ns=(old.st_atime_ns, old.st_mtime_ns))
            os.replace(other, path)
            return digest

        d.md5_file = swapped
        with self.assertRaises(SystemExit):
            self.upload([match])

    def test_a_wide_name_leaves_room_for_the_warning(self):
        d = self.d
        os.environ["NO_COLOR"] = "1"
        self.addCleanup(os.environ.pop, "NO_COLOR", None)
        uploads = d.Uploads(None)
        item = self.queued(self.file("\u6f22" * 40 + ".bin", b"1"), status="done", unchecked=True, detail="contents not checked")
        row = uploads.rows_for(item, 60)[0]
        self.assertLessEqual(d.columns(row), 60)
        self.assertIn("(not checked)", row)

    def test_an_apostrophe_and_a_letter_in_one_read_stay_in_the_search(self):
        browser = self.searching()
        for kind, value in self.d.split_input(b"'s")[0]:
            browser.handle(kind, value, [])
        self.assertEqual((browser.ready, browser.searching, browser.search), (False, True, "'s"))

    def test_a_rewrite_that_restores_the_date_is_not_called_a_match(self):
        d = self.d
        match = self.drive_copy(self.big.read_bytes())
        real = d.md5_file

        def rewritten(path):
            digest, old = real(path), path.stat()
            with path.open("r+b") as handle:
                handle.write(b"z")
            os.utime(path, ns=(old.st_atime_ns, old.st_mtime_ns))
            return digest

        d.md5_file = rewritten
        with self.assertRaises(SystemExit):
            self.upload([match])

    def test_a_real_file_dropped_during_a_search_is_uploaded(self):
        browser, got = self.searching(), []
        browser.confirm = lambda paths: got.extend(paths) or False
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.big.parent)
        browser.handle("piece", f'"{self.big.name}"', [])
        self.assertEqual([path.name for path in got], [self.big.name])

    def test_a_file_name_cannot_mark_a_result_unchecked(self):
        item = self.queued(self.big, status="done", detail='saved in Drive as "not checked (2).bin"')
        self.assertNotIn("(not checked)", self.d.Uploads(None).line(item))

    def test_a_permissions_change_does_not_fail_an_unverified_upload(self):
        self.intercept_upload()

        def send(*args):
            self.big.chmod(0o600)
            return {"id": "new"}

        self.d.stream_file = send
        self.big.chmod(0o644)
        self.d.upload_one(None, self.big, "f", False, False, existing=[])

    def test_a_narrow_window_still_says_not_checked(self):
        os.environ["NO_COLOR"] = "1"
        self.addCleanup(os.environ.pop, "NO_COLOR", None)
        item = self.queued(self.file("clip.mov", b"1"), status="done", unchecked=True,
                           detail="already in Drive, contents not checked")
        self.assertIn("(not checked)", self.d.Uploads(None).rows_for(item, 50)[0])


class Searching(Base):
    def browser(self):
        d = self.d
        d.load_config = lambda: {}

        class Keys:
            def idle(self, seconds):
                return True

        browser = d.Browser(None, "a", Keys(), d.Uploads(None))
        browser.stack = [{"id": "f", "name": "Drive"}]
        return browser

    def test_every_letter_is_text_while_searching(self):
        browser = self.browser()
        for key in "/quotes uploads":
            self.assertTrue(browser.handle("key", key, []))
        self.assertEqual((browser.search, browser.ready), ("quotes uploads", False))
        browser.handle("key", "ESC", [])
        self.assertEqual((browser.search, browser.searching, len(browser.stack)), ("", False, 1))
        self.assertFalse(browser.handle("key", "q", []))

    def test_letters_do_not_search_on_their_own(self):
        browser = self.browser()
        browser.handle("key", "z", [])
        self.assertEqual(browser.search, "z")

    def test_bar_closes_searching_after_command_backspace_and_enter(self):
        # After a /command, searching is False so N, U, and Q match the Drive footer.
        browser = self.browser()
        for key in "/clear":
            self.assertTrue(browser.handle("key", key, []))
        self.assertTrue(browser.handle("key", "\n", []))
        self.assertEqual((browser.bar, browser.searching), ("", False))
        self.assertTrue(browser.handle("key", "n", []))
        self.assertEqual(browser.new_folder, "")
        browser.new_folder = None
        self.assertTrue(browser.handle("key", "u", []))
        self.assertTrue(browser.ready)
        browser.ready = False
        self.assertFalse(browser.handle("key", "q", []))

        # After / then Backspace, searching is False so N, U, and Q work again.
        browser = self.browser()
        browser.handle("key", "/", [])
        browser.handle("key", "\x7f", [])
        self.assertEqual((browser.bar, browser.search, browser.searching), ("", "", False))
        self.assertTrue(browser.handle("key", "n", []))
        self.assertEqual(browser.new_folder, "")
        browser.new_folder = None
        self.assertTrue(browser.handle("key", "u", []))
        self.assertTrue(browser.ready)
        browser.ready = False
        self.assertFalse(browser.handle("key", "q", []))

        # Enter on a plain filter (with or without leading /) keeps the filter and closes the bar for arrows.
        rows = [{"id": "1", "name": "B one", "mimeType": self.d.FOLDER_MIME},
                {"id": "2", "name": "B two", "mimeType": self.d.FOLDER_MIME}]
        for typed in ("/b", "b"):
            browser = self.browser()
            for key in typed:
                self.assertTrue(browser.handle("key", key, rows))
            self.assertTrue(browser.handle("key", "\n", rows))
            self.assertEqual((browser.bar, browser.search, browser.searching), ("", "b", False))
            self.assertTrue(browser.handle("key", "DOWN", rows))
            self.assertEqual(browser.index, 1)
            self.assertFalse(browser.handle("key", "q", rows))

    def test_typing_q_while_naming_a_new_folder_does_not_quit(self):
        d = self.d
        browser = self.browser()
        browser.auth = object()
        browser.yes_no = lambda title, more=(), **_extra: "Q1 Footage q" in title
        created = []
        with mock.patch.object(d, "create_folder", side_effect=lambda auth, parent, name, quiet: created.append(name) or "id"):
            self.assertTrue(browser.handle("key", "n", []))
            self.assertEqual(browser.new_folder, "")
            for key in "Q1 Footage q":
                self.assertTrue(browser.handle("key", key, []))
            self.assertEqual(browser.new_folder, "Q1 Footage q")
            self.assertTrue(browser.handle("key", "\n", []))
        self.assertIsNone(browser.new_folder)
        self.assertEqual(created, ["Q1 Footage q"])


class FolderScreen(Base):
    def test_results_show_in_color_without_opening_the_queue(self):
        d = self.d
        d.load_config, frames = lambda: {}, []
        d.screen = lambda lines: frames.extend(lines)
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            uploads = d.Uploads(None)
            uploads.items = [
                self.queued(self.big, status="done"),
                self.queued(self.file("other.bin", b"1"), status="failed", ask="differs"),
            ]
            browser = d.Browser(None, "a", None, uploads)
            browser.draw_folders([], [], 100, 40)
            midnight = d.themes.THEMES["midnight"]
            done_sgr = d.themes.sgr(midnight.verified, midnight.bg, True)
            attn_sgr = d.themes.sgr(midnight.attention, midnight.bg, True)
            self.assertTrue(any(done_sgr in line and "big.bin" in line for line in frames))
            self.assertTrue(any(attn_sgr in line and "other.bin" in line for line in frames))
            self.assertTrue(any("\033[4mEnter to fix\033[24m" in line for line in frames))


class NewComputer(Base):
    CLIENT = b'{"installed": {"client_id": "c", "client_secret": "s"}}'

    def answers(self, *typed):
        self.d.secure_dir()
        said = []
        self.d.eprint = lambda text="", end="": said.append(text)
        with mock.patch("builtins.input", side_effect=typed):
            self.d.first_time()
        return " ".join(said)

    def test_a_dragged_connection_file_is_saved_and_kept(self):
        path = self.file("my files/client_secret (1).json", self.CLIENT)
        self.d.secure_dir()
        self.d.save_json(self.d.CONFIG_PATH, {"account": "a@x.test"})
        self.assertIn("\u2713 Connection file added", self.answers(str(path).replace(" ", "\\ ").replace("(", "\\(").replace(")", "\\)") + " "))
        self.assertEqual(self.d.load_config(), {"account": "a@x.test", "client_id": "c", "client_secret": "s"})
        self.assertTrue(path.exists())
        self.assertEqual(self.d.CONFIG_PATH.stat().st_mode & 0o777, 0o600)

    def test_wrong_files_are_refused_and_asked_for_again(self):
        good = self.file("good.json", self.CLIENT)
        wrong = [self.file("list.json", b"[1]"), self.file("other.json", b'{"installed": "x"}'),
                 self.file("web.json", self.CLIENT.replace(b"installed", b"web")), self.big, self.tmp,
                 self.file("empty.json", b'{"client_id": "", "client_secret": "s"}'),
                 self.file("null.json", b'{"client_id": "c", "client_secret": null}'),
                 self.file("huge.json", self.CLIENT + b" " * 100_000)]
        os.mkfifo(self.tmp / "pipe")
        said = self.answers(*map(str, wrong), str(self.tmp / "pipe"), "~nobody-here/x", "file://[x", "/nowhere.json", f"{good} {self.big}", str(good))
        self.assertEqual(said.count("That isn't the connection file."), 13)
        self.assertEqual(self.d.load_client()["client_id"], "c")

    def test_a_refused_connection_can_be_replaced_at_the_sign_in(self):
        self.d.secure_dir()
        self.d.save_json(self.d.CONFIG_PATH, {"client_id": "old", "client_secret": "old"})
        used = []
        self.d.sign_in_with_keys = lambda latest: used.append(self.d.load_client()["client_id"]) or sys.exit(1)
        self.d.eprint = lambda *args, **more: None
        with mock.patch("builtins.input", side_effect=["oops", str(self.file("new.json", self.CLIENT)), "", EOFError]), \
                mock.patch("sys.stdin.isatty", return_value=True), self.assertRaises(EOFError):
            self.d.command_start(None)
        self.assertEqual(used, ["c"])

    def test_an_ended_sign_in_leads_back_to_the_sign_in_and_keeps_the_list(self):
        d = self.d
        d.secure_dir()
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s", "account": "a@x.test"})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "old"})
        d.save_json(d.APP_DIR / "queue.json", [self.queued(self.big)])
        d.eprint = lambda *args, **more: None
        asked = []
        d.sign_in_with_keys = lambda latest: asked.append(1) or sys.exit(1)
        for status, expected in ((503, []), (400, [1])):
            d.post_form = lambda *args: (status, {}, b"{}")
            with mock.patch("builtins.input", side_effect=["", EOFError]), mock.patch("sys.stdin.isatty", return_value=True), \
                    self.assertRaises((SystemExit, EOFError)):
                d.command_start(None)
            self.assertEqual(asked, expected)
        self.assertEqual(len(d.load_json(d.APP_DIR / "queue.json", [])), 1)

    def test_organizing_is_offered_until_the_sign_in_is_done(self):
        d = self.d
        d.secure_dir()
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s"})
        d.eprint = lambda *args, **more: None
        d.sign_in_with_keys = lambda latest: self.fail("no sign-in was asked for")
        opened = []
        d.Browser.run = lambda browser: opened.append((browser.organizing, browser.uploads_open))
        with mock.patch("builtins.input", side_effect=["Skip"]), mock.patch("sys.stdin") as stdin, \
                mock.patch("termios.tcgetattr"), mock.patch("termios.tcsetattr"), mock.patch("tty.setcbreak"), \
                mock.patch.object(d, "keep_awake"):
            stdin.isatty.return_value, stdin.fileno.return_value = True, 0
            d.command_start(None)
        self.assertEqual(opened, [(True, False)])

    def test_nobody_is_called_not_signed_in(self):
        d, frames = self.d, []
        d.secure_dir()
        browser = d.Browser(None, "not signed in", None, d.Uploads(None))
        browser.uploads_open, browser.organizing = False, True
        d.screen = lambda lines: frames.append(lines[0])
        browser.draw([])
        self.assertNotIn("Signed in as", frames[0])
        self.assertIn("Not signed in", frames[0])

    def test_enter_alone_never_skips_and_skip_saves_nothing(self):
        said = self.answers("", "  ", "SKIP")
        self.assertEqual(said.count("into this window first, or type skip"), 2)
        self.assertFalse(self.d.CONFIG_PATH.exists())

    def test_the_person_to_ask_comes_from_the_installer(self):
        d = self.d
        self.assertIn("ask the person who manages Drive Tunnel.", self.answers("skip"))
        self.file("contact.txt", b"Sam Example, sam@x.test\n")
        with mock.patch.object(d, "__file__", str(self.tmp / "drive_tunnel.py")):
            self.assertEqual(d.contact(), "Sam Example, sam@x.test")

    def test_sign_in_problems_say_what_to_do_and_can_be_tried_again(self):
        d, said = self.d, []
        d.secure_dir()
        d.eprint = lambda text="", end="": said.append(text)
        tries = [SystemExit(d.REFUSED), SystemExit(f"{d.OFFLINE}. Details: x"), None, SystemExit("Google didn't finish the sign-in. Try signing in again."),
                 {"refresh_token": "r"}]

        def attempt(latest):
            result = tries.pop(0)
            if isinstance(result, SystemExit):
                raise result
            return result

        d.sign_in_with_keys, d.account_of = attempt, lambda token: "a@x.test"
        with mock.patch("builtins.input", return_value=""):
            self.assertEqual(d.sign_in_step(True), "a@x.test")
        text = d.re.sub(r"\x1b\[[0-9;]*m", "", " ".join(said))
        self.assertTrue(all(len(row) < 80 for row in d.re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(said)).split("\n")))
        for words in ("Step 2 of 3: Sign in", "That account can't use Drive Tunnel. Press Enter, then choose your work account.",
                      "Can't reach Google. Check your internet connection, then press Enter to try again.",
                      "Sign-in was cancelled. Press Enter to try again.",
                      "Google didn't finish the sign-in. Press Enter to try again.", "\u2713 Signed in as a@x.test"):
            self.assertIn(words, text)
        self.assertEqual(d.load_json(d.TOKEN_PATH, {})["refresh_token"], "r")

    def test_a_refused_connection_file_says_how_to_replace_it(self):
        said = self.d.try_again("Google refused the sign-in. Ask the person who set up Drive Tunnel to check.")
        self.assertIn("for a new connection file, then drag it in here", said)

    def test_the_browser_is_not_opened_without_internet(self):
        with mock.patch.object(self.d.webbrowser, "open") as opened, self.assertRaises(SystemExit) as stopped:
            self.d.sign_in({"client_id": "c", "client_secret": "s"})
        self.assertIn("Can't reach Google", str(stopped.exception))
        opened.assert_not_called()

    def test_after_30_seconds_nobody_is_told_they_were_refused(self):
        d, said, clock = self.d, [], [0]
        d.secure_dir()
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s"})
        d.eprint = lambda text="", end="": said.append(text)

        def slow(client, pressed):
            for clock[0] in (1, 31, 32):
                self.assertEqual(pressed(), "")
            return {"refresh_token": "r"}  # still waiting, and it still works

        d.sign_in, d.waiting_key = slow, lambda keyboard: ""
        with mock.patch("termios.tcgetattr"), mock.patch("termios.tcsetattr"), mock.patch("tty.setcbreak"), \
                mock.patch("sys.stdin") as stdin, mock.patch.object(d.time, "monotonic", lambda: clock[0]):
            stdin.fileno.return_value = 0
            self.assertTrue(d.sign_in_with_keys(d.Latest()))
        self.assertEqual(sum("Still signing in? Take your time." in line for line in said), 1)
        self.assertNotIn("can't use Drive Tunnel", " ".join(said))

    def test_opening_a_tab_after_skipping_asks_for_the_skipped_step(self):
        d = self.d
        d.secure_dir()
        browser = d.Browser(None, "not signed in", None, d.Uploads(None))
        browser.uploads_open, browser.organizing, asked = False, True, []
        browser.finish_setup = lambda view: asked.append(1) and False
        browser.show_tab("folders")
        self.assertTrue(browser.organizing and asked)

        def done(view):
            view.uploads_open, view.setup, view.organizing = True, False, False
            return True

        browser.finish_setup = done
        browser.show_tab("queue")
        self.assertTrue(browser.ready and not browser.organizing)

    def test_a_late_sign_in_starts_from_what_is_on_disk(self):
        d = self.d
        d.secure_dir()
        d.save_json(d.APP_DIR / "queue.json", [self.queued(self.big)])  # an old install that never noted whose it was
        d.save_json(d.TOKEN_PATH, {"refresh_token": "old"})
        d.remember_destination({"drive_id": "t", "drive_name": "Old team", "folder_id": "t", "stack": [{"id": "t", "name": "Old team"}]})
        uploads = d.Uploads(None)
        browser = d.Browser(None, "not signed in", None, uploads)
        self.assertEqual((len(uploads.items), len(browser.stack)), (1, 1))
        d.revoke = lambda refresh: None
        d.account_of = mock.Mock(side_effect=SystemExit("ended"))
        d.keep_sign_in({"refresh_token": "new"}, "new@x.test")
        browser.late_sign_in(object(), "new@x.test")
        self.assertEqual((uploads.items, browser.stack, browser.setup), ([], [], True))

    def test_a_late_sign_in_keeps_the_same_persons_work(self):
        d = self.d
        d.secure_dir()
        d.use_account("a@x.test")
        d.save_json(d.APP_DIR / "queue.json", [self.queued(self.big)])
        d.remember_destination({"drive_id": "t", "drive_name": "Team", "folder_id": "t", "stack": [{"id": "t", "name": "Team"}]})
        uploads = d.Uploads(None)
        browser = d.Browser(None, "not signed in", None, uploads)
        d.keep_sign_in({"refresh_token": "new"}, "a@x.test")
        browser.late_sign_in(object(), "a@x.test")
        self.assertEqual(([item["status"] for item in uploads.items], browser.location(), browser.setup), (["paused"], "Team", False))

    def test_the_warning_matches_what_leaving_does(self):
        warn = self.d.leaving_warning(3, True)
        self.assertIn("clears your uploads list on this Mac", warn)
        self.assertIn("never deleted", warn)
        self.assertEqual(warn, self.d.leaving_warning(0, False))

    def test_disks_macos_hides_are_not_offered(self):
        d = self.d
        listed = ("/dev/disk3s5 on /Volumes/Recovery (apfs, local, journaled, nobrowse)\n"
                  "/dev/disk4s1 on /Volumes/My (old) SSD (exfat, local, nodev)\n")
        with mock.patch.object(d.subprocess, "run", return_value=mock.Mock(stdout=listed)), \
                mock.patch.object(d.sys, "platform", "darwin"):
            self.assertEqual(d.system_disks(("a",)), {"/Volumes/Recovery"})

    def test_waiting_for_the_browser_can_reopen_it_or_stop(self):
        d, actions = self.d, ["", "again", "cancel"]
        d.connection = lambda url, timeout: (mock.Mock(), "")
        d.eprint = lambda *args, **more: None
        with mock.patch.object(d.webbrowser, "open") as opened, mock.patch.object(d.HTTPServer, "handle_request"):
            self.assertIsNone(d.sign_in({"client_id": "c", "client_secret": "s"}, lambda: actions.pop(0)))
        self.assertEqual(opened.call_count, 2)
        self.assertIn("select_account", opened.call_args[0][0])


class ChoosingTheUploadFolder(Base):
    def browser(self):
        d = self.d
        d.secure_dir()
        browser = d.Browser(None, "a@x.test", mock.Mock(pending=[]), d.Uploads(None))
        browser.setup, self.frames = True, []
        d.screen = lambda lines: self.frames.append("\n".join(lines))
        return browser

    def test_step_three_ends_with_a_saved_folder(self):
        d, browser = self.d, self.browser()
        drives = [{"id": "t", "name": "Team", "mimeType": d.FOLDER_MIME}]
        browser.draw(drives)
        self.assertIn("Step 3 of 3: Choose your upload folder", self.frames[-1])
        keys = lambda: d.re.sub(r"\x1b\[[0-9;]*m", "", self.frames[-1])
        self.assertNotIn("U upload", keys())
        self.assertIn("Q quit", keys())
        browser.handle("key", "u", drives)
        self.assertIn("Open a drive first.", browser.note)
        self.assertTrue(browser.setup and not browser.ready)
        browser.handle("key", "\n", drives)
        browser.draw([])
        self.assertIn("Use this folder", keys())
        self.assertNotIn("U upload", keys())
        browser.handle("key", "\n", [])
        browser.draw([])
        self.assertEqual(keys().count("Team"), 1)
        self.assertIn("You're all set", self.frames[-1])
        self.assertEqual(self.frames[-1].count("You'll confirm"), 1)
        self.assertEqual(d.saved_destination()["folder_id"], "t")
        self.assertFalse(browser.setup)

    def test_the_folder_u_uses_is_named_even_when_the_name_is_long(self):
        d, browser = self.d, self.browser()
        browser.stack = [{"id": "t", "name": "A folder with quite a long name in the team drive"}]
        for browser.setup in (True, False):
            browser.draw([])
            text = d.re.sub(r"\x1b\[[0-9;]*m", "", self.frames[-1])
            if browser.setup:
                self.assertIn("Use this folder", text)
                self.assertNotIn("U upload", text)
            else:
                self.assertIn("U upload here", text)
                self.assertIn("A folder with quite a long name in the team drive", text)

    def test_setup_fits_in_80_columns(self):
        d, browser = self.d, self.browser()
        browser.note = d.Toned("\u2713 Signed in as a@x.test", "verified")
        with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((80, 24))):
            browser.draw([])
            browser.stack = [{"id": "t", "name": "Team"}]
            browser.handle("key", "u", [])
            browser.draw([])
            browser.keyboard.next_action.return_value = ("key", "n")
            browser.ask_to_share()
        for row in "\n".join(self.frames).split("\n"):
            self.assertLess(d.columns(d.re.sub(r"\x1b\[[0-9;]*m", "", row)), 80, row)

    def test_the_uploads_list_question_waits_for_the_first_finished_upload(self):
        d, browser = self.d, self.browser()
        browser.uploads.auth, browser.setup, browser.ready = object(), False, True
        asked = []
        browser.ask_to_share = lambda: asked.append(1) or d.set_sharing(False)
        browser.draw = lambda rows: None
        browser.keyboard.wait.return_value = True
        for status, expected in (("waiting", []), ("done", [1]), ("done", [1])):
            browser.uploads.items = [self.queued(self.big, status=status)]
            browser.keyboard.next.return_value = ("key", "q")
            browser.run()
            self.assertEqual(asked, expected)


class Updates(Base):
    def latest(self, body):
        reply = mock.MagicMock()
        reply.__enter__.return_value.read.return_value = body
        with mock.patch("urllib.request.urlopen", return_value=reply):
            return self.d.newer_version()

    def test_only_a_newer_version_is_mentioned(self):
        self.d.VERSION = "1.9.0"
        self.assertEqual(self.latest(b'{"tag_name": "v1.10.0"}'), "1.10.0")
        for body in (b'{"tag_name": "v1.9.0"}', b'{"tag_name": "v1.8.9"}', b'{"tag_name": "beta"}',
                     b'{"tag_name": null}', b"{}", b"[]", b"<html>"):
            self.assertEqual(self.latest(body), "", body)

    def test_no_internet_is_silent(self):
        with mock.patch("urllib.request.urlopen", side_effect=OSError("offline")):
            self.assertEqual(self.d.newer_version(), "")

    def test_the_message_never_wraps_or_hides_the_account(self):
        browser = self.d.Browser(None, "someone@x.test", None, self.d.Uploads(None))
        browser.organizing, browser.update = True, "1.10.0"
        frames = []
        self.d.screen = lambda lines: frames.append(self.d.re.sub(r"\033\[[0-9;]*m", "", lines[0]))
        for width in range(45, 140):
            with mock.patch("shutil.get_terminal_size", return_value=os.terminal_size((width, 30))):
                browser.draw([])
            self.assertLess(len(frames[-1]), width)
            self.assertTrue(frames[-1].endswith("someone@x.test"))
            self.assertIn("[Theme] someone@x.test", frames[-1])
            self.assertEqual("is out" in frames[-1], width >= 60, width)
        self.assertIn("Version 1.10.0 is out: github.com/bptn", frames[-1])
        self.assertTrue(any(frame.count("is out") and "github" not in frame for frame in frames))
        with mock.patch.object(self.d.sealed, "bundle", lambda: "locked"), \
                mock.patch("shutil.get_terminal_size", return_value=os.terminal_size((139, 30))):
            browser.draw([])
        self.assertIn("is out: ask the person who manages Drive Tunnel for it", frames[-1])


class PretendDrive:
    """Just enough of Drive to hold each computer's list."""

    def __init__(self, d):
        self.d, self.files, self.offline, self.token = d, {}, False, {}

    def call(self, url, method="GET", body=None, headers=None, retry=None, timeout=0, patient=True):
        d = self.d
        assert timeout == 10 and not patient, "the list must never hold anything up"
        if self.offline:
            raise SystemExit("Can't reach Google.")
        parts = d.urllib.parse.urlparse(url)
        query, file_id = d.urllib.parse.parse_qs(parts.query), parts.path.rsplit("/", 1)[-1]
        if method == "POST":
            file_id = f"f{len(self.files)}"
            self.files[file_id] = {**body, "data": b"", "trashed": False}
            reply = {"id": file_id}
        elif method == "PATCH":
            if "trashed" in body:
                self.files[file_id]["trashed"] = True
            else:
                self.files[file_id]["data"] = d.json.dumps(body).encode()
            reply = {"id": file_id}
        elif "q" in query:
            assert "'me' in owners" in query["q"][0]
            reply = {"files": [
                {"id": key, "md5Checksum": hashlib.md5(file["data"]).hexdigest(), "size": str(len(file["data"])),
                 "shared": file.get("shared", False), "appProperties": file["appProperties"]} for key, file in self.files.items() if not file["trashed"]]}
        elif file_id not in self.files:
            return 404, {}, b"{}"
        elif "alt" in query:
            return 200, {}, self.files[file_id]["data"]
        else:
            reply = {"id": file_id, "trashed": self.files[file_id]["trashed"],
                     "shared": self.files[file_id].get("shared", False)}
        return 200, {}, d.json.dumps(reply).encode()


class SeveralComputers(Base):
    def setUp(self):
        super().setUp()
        self.d.secure_dir()
        self.d.set_sharing(True)
        self.drive = PretendDrive(self.d)

    def computer(self, name):
        """The program on another computer, signed in to the same account."""
        uploads = self.d.Uploads(self.drive)
        uploads.path = self.tmp / name / "queue.json"
        uploads.path.parent.mkdir(exist_ok=True)
        uploads.items = self.d.load_json(uploads.path, [])
        uploads.shared = self.d.SharedList(uploads)
        uploads.name = name
        return uploads

    def sync(self, uploads, **how):
        with mock.patch.object(self.d, "computer_id", return_value=uploads.name), \
                mock.patch.object(self.d, "computer_name", return_value=uploads.name):
            uploads.shared.sync(**how)
        self.assertEqual(uploads.shared.trouble, "")

    def done(self, name, ended=1000.0, **extra):
        return {**self.queued(name, status="done", ended_at=ended, location="Drive / Footage"), "id": Path(name).name, **extra}

    def names(self, uploads):
        return [(item["path"].split("/")[-1], item["status"]) for item in uploads.listed()]

    def test_a_new_computer_shows_what_the_first_one_did(self):
        laptop, mini = self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.done("/disk/one.zip"), self.queued("/disk/two.zip", id="2", status="paused")]
        self.sync(laptop), self.sync(mini)
        self.assertEqual(self.names(mini), [("two.zip", "paused"), ("one.zip", "done")])
        self.assertIn("done on Laptop", mini.line(mini.listed()[1]))
        self.assertIn("1 paused, 1 done", mini.summary())
        self.assertEqual(mini.items, [], "another computer's upload never enters the queue that sends")
        self.assertIsNone(mini.next_waiting())
        self.assertNotIn("/disk", str([file["data"] for file in self.drive.files.values()]))

    def test_each_computer_keeps_one_file_and_only_writes_changes(self):
        laptop = self.computer("Laptop")
        for _ in range(3):
            self.sync(laptop)
        again = self.computer("Laptop")
        self.sync(again)
        self.assertEqual(len(self.drive.files), 1)
        before = self.drive.files["f0"]["data"]
        self.sync(again)
        self.assertEqual(self.drive.files["f0"]["data"], before)
        self.drive.files["f0"]["trashed"] = True
        again.items = [self.done("a.zip")]
        self.sync(again)
        self.assertEqual(len(self.drive.files), 2)

    def test_the_daily_limit_counts_every_computer(self):
        d, minute = self.d, str(int(time.time() // 60))
        laptop, mini = self.computer("Laptop"), self.computer("Mini")
        with mock.patch.object(d, "usage_buckets", return_value={minute: 700 * 10**9}):
            self.sync(laptop)
        self.sync(mini)
        self.assertEqual(d.sent_last_day(), 700 * 10**9)
        self.assertGreater(d.room_at(60 * 10**9), time.time())
        self.assertEqual(d.room_at(40 * 10**9), 0)
        d.record_sent(5, flush=True)
        self.assertEqual(sum(d.usage_buckets().values()), 5, "the other computer's count is not saved as ours")
        mini.clear()
        self.assertEqual(d.sent_last_day(), 5)

    def test_clearing_finished_uploads_clears_them_everywhere(self):
        laptop, mini = self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.done("one.zip", 1000.0), self.queued("two.zip", id="2", status="failed")]
        mini.items = [self.done("three.zip", 1500.0)]
        self.sync(laptop), self.sync(mini), self.sync(laptop)
        laptop.clear_done()
        self.assertEqual(self.names(laptop), [("two.zip", "failed")])
        mini.items.append(self.done("later.zip", 1.0))  # a clock that runs behind changes nothing
        self.sync(laptop), self.sync(mini), self.sync(laptop)
        for uploads in (laptop, mini):
            self.assertEqual(sorted(self.names(uploads)),
                             [("later.zip", "done"), ("two.zip", "failed")])
            self.assertEqual(uploads.shared.cleared, set(), "nothing left to remember")

    def test_a_clear_without_internet_arrives_later(self):
        laptop, mini = self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.done("one.zip")]
        self.sync(laptop), self.sync(mini)
        self.drive.offline = True
        mini.clear_done()
        mini.close()
        self.drive.offline = False
        mini = self.computer("Mini")
        self.sync(mini), self.sync(laptop)
        self.assertEqual(self.names(mini) + self.names(laptop), [])

    def test_a_key_acts_on_the_upload_that_was_on_screen(self):
        d, laptop, mini = self.d, self.computer("Laptop"), self.computer("Mini")
        mini.items = [self.done("one.zip"), self.queued("two.zip", id="2", status="paused"),
                      self.queued("three.zip", id="3", status="paused")]
        self.sync(mini), self.sync(laptop)

        class Keys:
            def idle(self, seconds):
                return True

        browser = d.Browser(self.drive, "a@x.test", Keys(), mini)
        browser.ready, browser.following, browser.chosen = True, False, 1
        d.screen = lambda lines: None
        browser.draw([])
        laptop.clear_done()
        self.sync(laptop), self.sync(mini)  # the first row goes before the key is read
        browser.queue_key("x")
        self.assertEqual(self.names(mini), [("three.zip", "paused")])
        mini.items.insert(0, self.done("four.zip"))
        browser.chosen = 0
        browser.draw([])
        self.sync(mini), self.sync(laptop), laptop.clear_done(), self.sync(laptop), self.sync(mini)
        browser.queue_key("x")
        self.assertEqual(self.names(mini), [("three.zip", "paused")])
        self.assertIn("another computer", browser.note)

    def test_no_upload_starts_before_the_other_computers_are_counted(self):
        mini = self.computer("Mini")
        mini.items = [self.queued("one.zip")]
        with mock.patch.object(mini.shared.thread, "is_alive", return_value=True):
            self.assertIsNone(mini.next_waiting())
            mini.shared.started -= 30  # a slow connection does not hold it for ever
            self.assertIsNotNone(mini.next_waiting())
            mini.shared.started += 30
            self.sync(mini)
            self.assertIsNotNone(mini.next_waiting())

    def test_the_file_is_kept_up_to_date_while_waiting_and_at_the_end(self):
        d, mini, minute = self.d, self.computer("Mini"), str(int(time.time() // 60))
        mini.items = [self.queued("one.zip")]
        self.sync(mini)
        written = lambda: d.json.loads(self.drive.files["f0"]["data"])
        first = written()["updated"]
        with mock.patch("time.time", return_value=time.time() + 130):
            self.sync(mini)
        self.assertGreater(written()["updated"], first)
        mini.shared.closing = True
        with mock.patch.object(d, "usage_buckets", return_value={minute: 9}):
            self.sync(mini)
        self.assertEqual(written()["sent"], {minute: 9})

    def test_a_long_history_does_not_push_out_current_uploads(self):
        mini = self.computer("Mini")
        mini.items = [self.queued("now.zip", id="now", status="paused")] + [self.done(f"{n}.zip") for n in range(600)]
        self.sync(mini)
        items = self.d.json.loads(self.drive.files["f0"]["data"])["items"]
        self.assertEqual((len(items), items[0]["path"], items[-1]["path"]), (301, "now.zip", "599.zip"))

    def test_nothing_new_is_written_to_a_file_others_can_read(self):
        mini = self.computer("Mini")
        self.sync(mini)
        for uploads in (mini, self.computer("Mini")):
            newest = f"f{len(self.drive.files) - 1}"
            self.drive.files[newest]["shared"] = True
            before = self.drive.files[newest]["data"]
            uploads.items = [self.done("private.zip")]
            uploads.shared.written = None
            self.sync(uploads)
            self.assertEqual(self.drive.files[newest]["data"], before)
        self.assertEqual(len(self.drive.files), 3)
        laptop = self.computer("Laptop")
        self.sync(laptop)
        self.assertEqual(self.names(laptop), [("private.zip", "done")], "one list for each computer")

    def test_a_command_line_upload_is_counted_everywhere(self):
        d = self.d
        d.Auth = lambda: self.drive
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        with d.uploading():
            pass
        self.assertEqual(self.drive.files, {})
        with d.uploading():
            d.record_sent(77)
        self.assertEqual(sum(d.json.loads(self.drive.files["f0"]["data"])["sent"].values()), 77)

    def test_finished_uploads_come_back_after_signing_out_and_in(self):
        laptop = self.computer("Laptop")
        laptop.items = [self.done("one.zip"), self.queued("two.zip", id="2", status="paused")]
        self.sync(laptop, leaving=True)
        laptop.clear()
        for uploads in (laptop, self.computer("Laptop")):
            uploads.save()
            for _ in range(2):
                self.sync(uploads)
            self.assertEqual(self.names(uploads), [("one.zip", "done")])

    def test_a_removed_upload_does_not_come_back(self):
        laptop = self.computer("Laptop")
        laptop.items = [self.done("one.zip")]
        laptop.save(), self.sync(laptop)
        laptop.remove(laptop.items[0])
        self.sync(laptop)
        again = self.computer("Laptop")
        self.sync(again)
        self.assertEqual(self.names(again), [])

    def test_a_computer_that_went_quiet_is_not_shown_as_uploading(self):
        laptop, mini = self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.queued("one.zip", status="uploading")]
        self.sync(laptop), self.sync(mini)
        self.assertEqual(self.names(mini), [("one.zip", "uploading")])
        with mock.patch("time.time", return_value=time.time() + 700):
            self.sync(mini)
        self.assertEqual(self.names(mini), [("one.zip", "paused")])

    def test_a_damaged_or_hostile_file_changes_nothing(self):
        d, mini = self.d, self.computer("Mini")
        mini.items = [self.done("mine.zip")]
        item = {"id": "x", "path": "a\x1b[2Jb", "size": 1, "status": "done", "location": "", "ended_at": 5}
        far = {"sent": {"99999999999": 9e20}, "items": [item, {**item, "status": "odd"}], "name": "N\x1b[31m"}
        for data in (b"{", b"[" * 200_000, b"[]", b'{"items": 5}', b'{"items": [{"status": "done", "size": Infinity}]}', b'{"cleared": 5}', b'{"cleared": [{}]}',
                     d.json.dumps(far).encode()):
            self.drive.files["bad"] = {"data": data, "trashed": False, "appProperties": {"computer": "Bad"}}
            self.sync(mini)
            self.assertEqual(self.names(mini)[0], ("mine.zip", "done"))
        self.assertEqual(len(mini.listed()), 2)
        self.assertNotIn("\x1b", mini.line(mini.listed()[1]))
        self.assertEqual(d.sent_last_day(), 0)
        self.drive.files["bad"]["data"] = d.json.dumps(
            {"sent": {str(int(time.time() // 60)): 10**400}, "items": [{**item, "size": 10**400}]}).encode()
        self.sync(mini)
        mini.summary(), [mini.line(one) for one in mini.listed()]

    def test_nothing_is_sent_without_a_yes(self):
        d, mini = self.d, self.computer("Mini")
        mini.items = [self.done("mine.zip")]
        answers = ["n", "3", "n", "3", "y", "3", "n"]

        class Keys:
            def discard_keys(self):
                pass

            def next_action(self):
                return "key", answers.pop(0)

            def idle(self, seconds):
                return True

        browser = d.Browser(self.drive, "a@x.test", Keys(), mini)
        shown = []
        d.screen = lambda lines: shown.append(" ".join(lines))
        d.forget_work()
        self.assertIsNone(d.sharing(), "each account is asked for itself")
        self.sync(mini)
        browser.ask_to_share()
        self.assertIn("in your own Google Drive", shown[-1])
        self.sync(mini)
        self.assertEqual((d.sharing(), self.drive.files), (False, {}))
        for expected in ((False, 0), (True, 1), (False, 1)):  # turning it on needs a yes too; off does not
            browser.account_menu()
            self.sync(mini)
            self.assertEqual((d.sharing(), len(self.drive.files)), expected)

    def test_turning_it_off_deletes_its_own_file_only_after_a_yes(self):
        d, laptop, mini = self.d, self.computer("Laptop"), self.computer("Mini")
        self.sync(laptop), self.sync(mini)
        browser = d.Browser(self.drive, "a@x.test", mock.Mock(), mini)
        d.screen = lambda lines: None
        gone = lambda: [file["trashed"] for file in self.drive.files.values()]
        for event, expected in ((("key", "x"), [False, False]), (("key", "Y"), [False, True])):
            d.set_sharing(True)
            browser.keyboard.next_action.return_value = event
            browser.keyboard.idle.return_value = True
            with mock.patch.object(d, "computer_id", return_value="Mini"):
                browser.stop_sharing()
            self.assertEqual((gone(), d.sharing()), (expected, False))

    def test_turning_it_off_leaves_a_file_the_person_shared(self):
        d, mini = self.d, self.computer("Mini")
        self.sync(mini)
        self.drive.files["f0"]["shared"] = True
        self.sync(mini)
        with mock.patch.object(d, "computer_id", return_value="Mini"):
            self.assertEqual(mini.shared.discard(), (1, 0))
            self.assertEqual([file["trashed"] for file in self.drive.files.values()], [False, True])
            self.assertEqual(mini.shared.discard(), (0, 0))

    def test_only_the_saved_file_in_use_is_deleted(self):
        d, mini = self.d, self.computer("Mini")
        self.sync(mini)
        self.drive.files["f0"]["shared"] = True
        self.sync(mini)  # starts a private one
        self.drive.files["f0"]["shared"] = False
        with mock.patch.object(d, "computer_id", return_value="Mini"):
            self.assertEqual(mini.shared.discard(), (1, 1))
        self.assertEqual([file["trashed"] for file in self.drive.files.values()], [False, True])

    def test_turning_it_off_looks_through_every_page(self):
        d, mini, trashed = self.d, self.computer("Mini"), []

        def ask(url, method="GET", body=None):
            if method == "PATCH":
                return trashed.append(url)
            if "pageToken=two" not in url:
                return {"files": [], "nextPageToken": "two"}
            return {"files": [{"id": "mine", "appProperties": {"computer": d.computer_id()}}]}

        mini.shared.ask = ask
        self.assertEqual(mini.shared.discard(), (1, 0))
        self.assertIn("/files/mine", trashed[0])

    def test_a_drop_or_quit_is_not_an_answer_about_sharing(self):
        d, mini = self.d, self.computer("Mini")
        d.screen = lambda lines: None
        for event in (("drop", str(self.big)), ("key", "q")):
            d.forget_work()
            browser = d.Browser(self.drive, "a@x.test", mock.Mock(pending=[]), mini)
            browser.keyboard.next_action.side_effect = [("key", "x"), event]
            browser.ask_to_share()
            self.assertEqual((d.sharing(), browser.keyboard.pending), (None, [event]))

    def test_sharing_is_turned_on_only_when_all_of_it_can_be_read(self):
        d, mini, shown = self.d, self.computer("Mini"), []
        d.screen = shown.append
        browser = d.Browser(self.drive, "a@x.test", mock.Mock(), mini)
        for answer in (("key", "y"), ("click", "2;%d")):
            for height, expected in ((10, False), (24, True)):
                d.set_sharing(False)
                with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((40, height))):
                    browser.keyboard.next_action.side_effect = lambda: (
                        (answer[0], answer[1].replace("%d", str(len(shown[-1])))) if len(shown) % 2 else ("key", "n"))
                    shown.clear()
                    browser.ask_to_share()
                self.assertEqual(d.sharing(), expected, (answer, height))
                self.assertEqual(any("this Mac's name" in " ".join(rows) for rows in shown), expected)
                self.assertEqual(any("larger" in " ".join(rows) for rows in shown), not expected)

    def test_the_answers_are_visible_in_a_short_window(self):
        d, mini, shown = self.d, self.computer("Mini"), []
        d.screen = shown.append
        browser = d.Browser(self.drive, "a@x.test", mock.Mock(), mini)
        browser.keyboard.next_action.return_value = ("key", "n")
        with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((40, 10))):
            browser.ask_to_share()
            browser.stop_sharing()
        for lines in shown:
            self.assertLessEqual(len(lines), 9)
            self.assertEqual(lines[-1], d.ANSWERS)

    def test_the_answers_can_be_clicked_where_they_are_shown(self):
        d, mini = self.d, self.computer("Mini")
        browser, shown = d.Browser(self.drive, "a@x.test", mock.Mock(), mini), []
        d.screen = shown.append
        browser.keyboard.next_action.side_effect = [("click", "1;1"), ("key", "n")]
        browser.ask_to_share()
        row = next(n for n, line in enumerate(shown[-1], start=1) if line.startswith("Y  "))
        for column, expected in ((1, True), (6, True), (7, False), (15, False), (60, False)):
            browser.keyboard.next_action.side_effect = [("click", f"{column};{row}"), ("key", "n")]
            browser.ask_to_share()
            self.assertEqual(d.sharing(), expected, column)

    def test_turning_it_off_and_on_forgets_nothing(self):
        d, laptop, mini = self.d, self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.done("one.zip")]
        self.sync(laptop, leaving=True)
        laptop.items = []
        laptop.shared.forget(fresh=False)  # signed in again, and sharing only turned on later
        self.sync(laptop), self.sync(mini)
        self.assertEqual(self.names(laptop) + self.names(mini), [("one.zip", "done")] * 2)
        self.drive.offline = True
        mini.clear_done()
        mini.shared.forget(fresh=False)
        self.drive.offline = False
        self.sync(mini), self.sync(laptop)
        self.assertEqual(self.names(laptop) + self.names(mini), [])

    def test_a_deleted_file_is_made_again_while_nothing_changes(self):
        mini = self.computer("Mini")
        mini.items = [self.done("one.zip")]
        self.sync(mini)
        self.drive.files["f0"]["trashed"] = True
        self.sync(mini)
        self.assertEqual(len(self.drive.files), 2)
        self.assertIn(b"one.zip", self.drive.files["f1"]["data"])

    def test_others_are_counted_before_uploads_may_start(self):
        mini = self.computer("Mini")
        mini.shared.show = lambda others: self.assertFalse(mini.shared.read_own)
        self.sync(mini)
        self.assertTrue(mini.shared.read_own)

    def test_a_new_sign_in_is_not_saved_while_finding_out_whose_it_is(self):
        d = self.d
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s", "account": "old@x.test", "share_list": True})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "old", "access_token": "old", "expiry": time.time() + 999})
        d.post_form = lambda *args: (200, {}, b'{"access_token": "renewed"}')
        d.signed_in_email = lambda auth: auth.access_token() and "new@x.test"
        used = []
        d.sign_in = lambda client: {"refresh_token": "new", "access_token": "new", "expiry": 0}
        d.SharedList.sync = lambda shared, leaving=False: used.append(shared.uploads.auth.token["refresh_token"])
        d.revoke = d.eprint = lambda *args, **more: None
        d.command_auth(mock.Mock(client=None))
        self.assertEqual(used, ["old"])
        self.assertEqual(d.load_json(d.TOKEN_PATH, {})["refresh_token"], "new")

    def test_a_copied_id_cannot_reach_this_computers_upload(self):
        d, mini, laptop = self.d, self.computer("Mini"), self.computer("Laptop")
        for uploads in (mini, laptop):
            uploads.items = [self.queued("one.zip", id="same", status="paused")]
        self.sync(laptop), self.sync(mini)
        browser = d.Browser(self.drive, "a@x.test", mock.Mock(), mini)
        browser.ready, browser.following, browser.chosen = True, False, 1
        d.screen = lambda lines: None
        browser.draw([])
        self.assertEqual(browser.chosen, 1)
        browser.queue_key("x")
        self.assertIn("on Laptop", browser.note)
        self.assertEqual(len(mini.items), 1)

    def test_a_damaged_list_does_not_stop_signing_out(self):
        d = self.d
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        (d.APP_DIR / "queue.json").write_text('[{"odd": 1}]')
        d.Auth, d.revoke, d.eprint = lambda: self.drive, lambda token: None, lambda *args, **more: None
        d.command_logout(None)
        self.assertFalse(d.TOKEN_PATH.exists())

    def test_a_slow_sign_in_renewal_does_not_hold_the_screen(self):
        d = self.d
        d.save_json(d.CONFIG_PATH, {"client_id": "c", "client_secret": "s"})
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        auth, asked = d.Auth(), []

        def slow(url, fields, retry=True, timeout=120):
            free = []

            def screen():
                free.append(d.STATE_LOCK.acquire(timeout=1))
                if free[0]:
                    d.STATE_LOCK.release()

            other = d.threading.Thread(target=screen)
            other.start(), other.join()
            asked.append((retry, timeout, free))
            return 200, {}, b'{"access_token": "new"}'

        d.post_form = slow
        self.assertEqual(auth.access_token(10, False), "new")
        self.assertEqual(asked, [(False, 10, [True])])
        self.assertEqual(d.load_json(d.TOKEN_PATH, {})["access_token"], "new")

    def test_signing_out_from_the_command_line_tells_the_others(self):
        d = self.d
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r"})
        d.save_json(d.APP_DIR / "queue.json", [self.done("one.zip"), self.queued("two.zip", id="2", status="paused")])
        d.Auth, d.revoke, d.eprint = lambda: self.drive, lambda token: None, lambda *args, **more: None
        d.command_logout(None)
        [file] = self.drive.files.values()
        self.assertEqual([item["path"] for item in d.json.loads(file["data"])["items"]], ["one.zip"])

    def test_no_internet_is_said_and_harmless(self):
        mini = self.computer("Mini")
        mini.items = [self.done("mine.zip")]
        self.drive.offline = True
        mini.shared.sync()
        self.assertIn("other computers", mini.shared.trouble)
        self.assertEqual(self.names(mini), [("mine.zip", "done")])
        self.drive.offline = False
        self.sync(mini)

    def test_signing_out_leaves_only_what_finished_and_stops(self):
        d, laptop = self.d, self.computer("Laptop")
        laptop.items = [self.done("one.zip"), self.queued("two.zip", id="2", status="paused")]

        class Keys:
            def discard_keys(self):
                pass

            def next_action(self):
                return "key", "2"

            def idle(self, seconds):
                return True

        browser = d.Browser(self.drive, "a@x.test", Keys(), laptop)
        d.screen, d.revoke = lambda lines: None, lambda token: None
        browser.account_menu()
        self.assertTrue(browser.signed_out)
        [file] = self.drive.files.values()
        self.assertEqual([item["path"] for item in d.json.loads(file["data"])["items"]], ["one.zip"])
        self.drive.files.clear()
        laptop.close()
        self.assertEqual(self.drive.files, {}, "nothing is written after signing out")

    def test_another_computers_upload_can_be_selected_but_not_changed(self):
        d, laptop, mini = self.d, self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.queued("one.zip", status="paused")]
        self.sync(laptop), self.sync(mini)

        class Keys:
            def idle(self, seconds):
                return True

        browser = d.Browser(self.drive, "a@x.test", Keys(), mini)
        browser.ready, frames = True, []
        d.screen = frames.append
        browser.draw([])
        [row] = [row for row, (action, _item) in browser.clicks.items() if action == "select"]
        self.assertIn("one.zip", frames[-1][row - 1])
        browser.click(f"3;{row}")
        for key in " udrx\n\r[]":
            browser.note = ""
            browser.queue_key(key)
            self.assertIn("on Laptop", browser.note)
        self.assertEqual(self.names(mini), [("one.zip", "paused")])

    def test_enter_cannot_retry_another_computers_failed_upload(self):
        d, laptop, mini = self.d, self.computer("Laptop"), self.computer("Mini")
        laptop.items = [self.queued("clip.mov", status="failed", detail="network error")]
        self.sync(laptop), self.sync(mini)

        class Keys:
            def idle(self, seconds):
                return True

        browser = d.Browser(self.drive, "a@x.test", Keys(), mini)
        browser.ready = True
        d.screen = lambda lines: None
        browser.draw([])
        with mock.patch.object(browser, "failed_actions", side_effect=AssertionError("should not retry remote")):
            for key in ("\n", "\r"):
                browser.note = ""
                browser.queue_key(key)
                self.assertIn("on Laptop", browser.note)
        self.assertEqual(self.names(mini), [("clip.mov", "failed")])


class Tabs(Base):
    def test_the_screen_you_are_on_is_highlighted(self):
        d = self.d
        d.load_config = lambda: {}
        with mock.patch.dict(os.environ, {"COLORTERM": "truecolor"}):
            os.environ.pop("NO_COLOR", None)
            browser = d.Browser(None, "a", None, d.Uploads(None))
            midnight = d.themes.THEMES["midnight"]
            active_sgr = d.themes.sgr(midnight.primary, midnight.primaryBg, True, bold=True)
            self.assertIn(f"{active_sgr} GOOGLE DRIVE ", browser.tab_bar())
            browser.ready = True
            self.assertIn(f"{active_sgr} UPLOADS (0) ", browser.tab_bar())


class Mouse(Base):
    def test_clicks_releases_and_the_wheel_are_read(self):
        events, tail = self.d.split_input(b"\x1b[<0;7;12M\x1b[<0;7;12m\x1b[<65;1;1M")
        self.assertEqual(events, [("click", "7;12"), ("none", ""), ("key", "DOWN")])

    def test_clicking_a_red_line_then_a_choice(self):
        d = self.d
        d.load_config, frames = lambda: {}, []
        d.screen = lambda lines: frames.append(lines)
        uploads = d.Uploads(None)
        long_name = self.file("a very long file name that would push the action off.bin", b"1")
        uploads.items = [self.queued(long_name, status="failed", ask="differs", detail="x", targets=["t"])]

        class Keys:
            def idle(self, seconds):
                return True

            def next_action(self):
                row = next(n for n, line in enumerate(frames[-1], 1) if line.startswith("1  "))
                return "click", f"3;{row}"

        browser = d.Browser(None, "a", Keys(), uploads)
        browser.draw_folders([], [], 80, 40)
        row = next(n for n, line in enumerate(frames[-1], 1) if "Enter to fix" in line)
        browser.handle("click", f"5;{row}", [])
        self.assertEqual((uploads.items[0]["status"], uploads.items[0]["conflict"]), ("waiting", "copy"))

    def test_choices_keep_their_rows_and_a_release_does_not_cancel(self):
        d = self.d
        d.load_config, frames = lambda: {}, []
        d.screen = lambda lines: frames.append(lines)
        uploads = d.Uploads(None)
        wide = self.file("\u6f22" * 60 + ".bin", b"1")
        uploads.items = [self.queued(wide, status="failed", ask="differs", detail="y " * 300, targets=["t"])]

        class Keys:
            answered = False

            def idle(self, seconds):
                return not self.answered  # the release is waiting behind the click

            def next_action(self):
                self.answered = True
                return "click", f"3;{next(n for n, row in enumerate(frames[-1], 1) if row.startswith('1  '))}"

        with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((60, 14))):
            d.Browser(None, "a", Keys(), uploads).ask(uploads.items[0])
        self.assertLess(len(frames[-1]), 14)
        self.assertEqual([row[:3] for row in frames[-1][-3:]], ["1  ", "2  ", "3  "])  # last, after what there is to read
        self.assertEqual(uploads.items[0]["conflict"], "copy")

    def test_half_a_mouse_report_waits_for_the_rest(self):
        events, tail = self.d.split_input(b"\x1b[<0;120;3")
        self.assertEqual((events, tail), ([], b"\x1b[<0;120;3"))
        self.assertEqual(self.d.split_input(tail + b"4M")[0], [("click", "120;34")])

    def test_tabs_can_be_clicked(self):
        d = self.d
        d.load_config = lambda: {}
        browser = d.Browser(None, "a", None, d.Uploads(None))
        browser.tab_bar()
        spans = {key: start for start, _end, key in browser.tab_spans}
        browser.handle("click", f"{spans['queue']};2", [])
        self.assertTrue(browser.ready)
        browser.handle("click", f"{spans['folders']};2", [])
        self.assertFalse(browser.ready)

    def test_organize_is_the_first_tab(self):
        self.d.load_config = lambda: {}
        browser = self.d.Browser(None, "a", None, self.d.Uploads(None))
        browser.tab_bar()
        self.assertEqual([key for _start, _end, key in browser.tab_spans], ["organize", "folders", "queue"])


class Outcome(Base):
    def test_the_line_says_the_name_used_in_drive(self):
        d = self.d
        self.intercept_upload()
        d.SINK = d.Uploads(None)
        self.upload([self.drive_copy(b"other")], conflict="copy")
        self.assertEqual(d.SINK.outcome(), 'saved in Drive as "big (2).bin"')

    def test_the_line_says_when_a_file_was_replaced(self):
        d = self.d
        self.intercept_upload()
        d.SINK = d.Uploads(None)
        self.upload([self.drive_copy(b"other")], conflict="replace")
        self.assertEqual(d.SINK.outcome(), "replaced the file in Drive")


class Wording(Base):
    def test_the_folder_is_named_and_the_action_comes_last_and_whole(self):
        d = self.d
        item = self.queued(self.big, status="failed", ask="differs", location="Team / Event Films")
        uploads = d.Uploads(None)
        for width in (40, 70, 200):
            rows = uploads.rows_for(item, width)
            self.assertTrue(rows[-1].replace("\033[0m", "").endswith("\033[4mEnter to fix\033[24m"), rows)
        self.assertIn('"Event Films" already has a file with this name.', uploads.line(item))


class ShortWindows(Base):
    def test_wide_characters_wrap_by_columns(self):
        d = self.d
        rows = d.wrap("\u6f22" * 50 + " end", 30)
        self.assertTrue(all(d.columns(row) <= 30 for row in rows), rows)
        self.assertEqual("".join(rows).replace(" ", ""), "\u6f22" * 50 + "end")

    def test_the_question_comes_after_the_destination_and_the_files(self):
        d = self.d
        d.load_config, frames = lambda: {}, []
        d.screen = lambda lines: frames.append(lines)

        class Keys:
            def discard_keys(self):
                pass

            def next(self):
                return "key", "n"

        browser = d.Browser(None, "a", Keys(), d.Uploads(None))
        browser.stack = [{"id": "f", "name": "Event Films"}]
        paths = [self.file(f"{n}.bin", b"1") for n in range(12)] + [self.file("\u6f22" * 60 + ".bin", b"1")]
        for height in (12, 14, 24, 60):
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((60, height))):
                browser.confirm(list(paths))
            self.assertLess(len(frames[-1]), height)
            self.assertTrue(any("Event Films" in row for row in frames[-1]))
            self.assertIn("Upload these?", frames[-1][-2])
            self.assertEqual(frames[-1][-1], "Y  Yes       N  No")
            self.assertTrue(all(d.columns(d.re.sub(r"\033\[[0-9;]*m", "", row)) < 60 for row in frames[-1]))

    def test_short_windows_keep_the_file_the_place_and_the_answers(self):
        d, frames, keys = self.d, [], mock.Mock()
        d.load_config, d.screen = lambda: {}, lambda lines: frames.append(lines)
        browser = d.Browser(None, "a", keys, d.Uploads(None))
        browser.stack = [dict(d.MY_DRIVE), *({"id": str(n), "name": f"A long\nfolder name {n}"} for n in range(9))]
        plain = lambda row: d.re.sub(r"\033\[[0-9;]*m", "", row)
        for height in range(6, 30):
            keys.next.side_effect = [("key", "y"), ("key", "n")]
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((40, height))):
                whole = len(d.wrap(d.printable(browser.location()), 33)) <= height - 10
                self.assertEqual(browser.confirm([self.big]), whole, height)
                keys.next_action.return_value = ("key", "n")
                browser.yes_no("Rename " + "long\nname " * 60 + "?", ("why",))
            for shown in (frames[-1], next(f for f in reversed(frames) if "Upload these?" in "".join(f))):
                self.assertLess(len(shown), height)
                self.assertEqual(shown[-1], d.ANSWERS)
                self.assertFalse(any("\n" in row for row in shown))
            self.assertEqual(any("larger" in row or "taller" in row for row in shown), not whole)
            if whole:
                self.assertTrue(any("big.bin" in row for row in shown), height)
                self.assertTrue(any(plain(row).startswith("To: ") for row in shown))

    def test_every_numbered_choice_is_on_screen_in_a_small_window(self):
        d, frames, keys = self.d, [], mock.Mock()
        d.load_config, d.screen = lambda: {}, lambda lines: frames.append(lines)
        uploads = d.Uploads(None)
        uploads.items = [self.queued(self.big, status="failed", ask="differs", detail="x " * 200),
                         self.queued(self.file("b.bin", b"1"), status="failed", ask="differs", detail="x", id="2")]
        keys.next_action.return_value = ("key", "n")
        for height in range(4, 30):
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((80, height))):
                self.assertFalse(d.Browser(None, "a", keys, uploads).sure_to_replace([{"targets": ["b.bin|f|1"]}], height))
            self.assertLessEqual(len(frames[-1]), height)
            self.assertEqual(frames[-1][-1], d.ANSWERS)
        for height in range(5, 30):
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((26, height))):
                d.Browser(None, "a", keys, uploads).ask(uploads.items[0])
            self.assertLess(len(frames[-1]), height)
            said = " ".join(frames[-1])
            self.assertTrue("also applies to 1 more with the same problem" in said or "For all 2 like this:" in said, height)
            self.assertEqual([row[:3] for row in frames[-1][-3:]], ["1  ", "2  ", "3  "])

    def test_the_upload_question_can_be_clicked_but_not_by_a_double_click(self):
        d, frames = self.d, []
        d.load_config, d.screen = lambda: {}, lambda lines: frames.append(lines)
        waiting = []
        keys = type("Keys", (), {"discard_keys": lambda self: None, "next": lambda self: waiting.pop(0)})()
        browser = d.Browser(None, "a", keys, d.Uploads(None))
        browser.stack = [{"id": "f", "name": "Event Films"}]
        for wait, clicks, expected in ((0, ("2;8",), True), (0, ("14;8",), False), (0, ("30;8", "10;8", "2;7", "2;9", "18;8"), False), (9, ("2;8",), False)):
            d.CLICK_WAIT, waiting[:] = wait, [*(("click", click) for click in clicks), ("key", "n")]
            self.assertEqual(browser.confirm([self.big]), expected, clicks)
            self.assertEqual(frames[-1][-1], d.ANSWERS)

    def test_the_scope_of_an_answer_is_above_the_choices(self):
        d = self.d
        d.load_config, frames = lambda: {}, []
        d.screen = lambda lines: frames.append(lines)
        uploads = d.Uploads(None)
        uploads.items = [
            self.queued(self.big, status="failed", ask="differs", detail="x"),
            self.queued(self.file("b.bin", b"1"), status="failed", ask="differs", detail="x", id="2"),
        ]

        class Keys:
            def idle(self, seconds):
                return True

            def next_action(self):
                return "key", "n"

        d.Browser(None, "a", Keys(), uploads).ask(uploads.items[0])
        scope = next(n for n, row in enumerate(frames[-1]) if "also applies to 1 more" in row)
        self.assertLess(scope, next(n for n, row in enumerate(frames[-1]) if row.startswith("1  ")))


class QueueInAShortWindow(Base):
    def setUp(self):
        super().setUp()
        self.uploads = self.d.Uploads(None)
        self.uploads.items = [self.queued(f"/x/Event {n}", id=str(n), status="done") for n in range(1, 7)]
        self.uploads.items += [self.queued(f"/x/Event {n}", id=str(n)) for n in (7, 8)]
        self.uploads.items[6]["status"] = "uploading"
        self.uploads.current = self.uploads.items[6]
        self.browser = self.d.Browser(None, "someone@example.com", None, self.uploads)
        self.browser.keyboard = type("Keys", (), {"idle": lambda self, seconds: True})()
        self.browser.ready = True
        self.browser.stack = [{"id": "d", "name": "Team"}, {"id": "f", "name": "Backups"}]

    def frame(self, width, height):
        found = []
        self.d.screen = found.append
        with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((width, height))):
            self.browser.draw([])
        self.assertLessEqual(len(found[0]), height)
        return found[0]

    def test_what_is_uploading_and_next_is_always_shown(self):
        for height in (12, 16, 22, 40):
            text = "\n".join(self.frame(100, height))
            self.assertIn("Event 7", text, height)
            self.assertIn("Event 8", text, height)
        self.assertIn("Event 7", "\n".join(self.frame(80, 8)))

    def test_the_list_follows_the_uploads_until_a_row_is_chosen(self):
        self.frame(100, 16)
        self.assertEqual(self.browser.chosen, 6)
        self.uploads.items[6]["status"], self.uploads.items[7]["status"] = "done", "uploading"
        self.uploads.current = self.uploads.items[7]
        self.frame(100, 16)
        self.assertEqual(self.browser.chosen, 7)
        self.browser.queue_key("UP")
        self.browser.queue_key("UP")
        self.frame(100, 16)
        self.assertEqual(self.browser.chosen, 5)
        self.browser.run_command("/clear")
        self.frame(100, 16)
        self.assertEqual([item["id"] for item in self.uploads.items], ["8"])
        self.assertEqual(self.browser.chosen, 0)

    def test_a_click_lands_on_the_row_it_shows(self):
        for height in (8, 12, 22):
            lines = self.frame(100, height)
            self.assertTrue(self.browser.clicks)
            for row, (_action, item) in self.browser.clicks.items():
                self.assertIn(f"Event {item['id']} ", lines[row - 1])

    def test_a_warning_shows_even_in_a_tiny_window(self):
        self.frame(100, 8)
        self.browser.queue_key("x")
        self.assertIn("Press X again", "\n".join(self.frame(100, 8)))
        self.assertEqual(len(self.uploads.items), 8)

    def test_filtered_uploads_only_act_on_visible_items(self):
        self.uploads.current = None
        self.uploads.items = [
            self.queued("/x/alpha.mov", id="1", status="waiting"),
            self.queued("/x/beta.mov", id="2", status="paused"),
        ]
        self.browser.following = False
        self.browser.search = "zzz"
        self.frame(100, 20)
        self.assertEqual(self.browser.drawn, ())
        self.browser.queue_key("x")
        self.browser.queue_key(" ")
        self.assertEqual([(item["id"], item["status"]) for item in self.uploads.items],
                         [("1", "waiting"), ("2", "paused")])
        self.assertEqual((self.browser.search, self.browser.bar), ("zzz", ""))

        self.browser.search = "beta"
        self.frame(100, 20)
        self.browser.queue_key(" ")
        self.assertEqual([(item["id"], item["status"]) for item in self.uploads.items],
                         [("1", "waiting"), ("2", "waiting")])
        self.browser.queue_key("x")
        self.assertEqual([item["id"] for item in self.uploads.items], ["1"])


class FileGone(Base):
    def test_why_an_upload_failed_is_never_cut_off(self):
        d = self.d
        d.secure_dir()
        uploads = d.Uploads(None)
        why = "Not found. Reconnect its drive and retry, or add it again if it moved."
        rows = uploads.rows_for(self.queued("/disk/interview.mov", status="failed", detail=why), 76)
        text = d.re.sub(r"\x1b\[[0-9;]*m", "", " ".join(rows))
        self.assertIn(why, " ".join(text.split()))
        self.assertIn("interview.mov", text)
        self.assertTrue(all(d.columns(d.re.sub(r"\x1b\[[0-9;]*m", "", row)) <= 76 for row in rows))
        long = self.queued(f"/disk/{'interview ' * 24}.mov", status="failed", detail=why)
        rows = uploads.rows_for(long, 76)
        self.assertIn(why, " ".join(d.re.sub(r"\x1b\[[0-9;]*m", "", " ".join(rows)).split()))
        self.assertLessEqual(len(rows), 3)
        self.assertEqual(len(uploads.rows_for(long, 76, short=True)), 1)

    def test_a_file_that_disappears_is_named_in_plain_words(self):
        d, frames = self.d, []
        d.secure_dir()
        browser = d.Browser(None, "a@x.test", mock.Mock(), d.Uploads(None))
        browser.ready = True
        browser.draw = mock.Mock(side_effect=FileNotFoundError(2, "No such file or directory", "/disk/interview.mov"))
        browser.keyboard.next_action.return_value = ("key", "q")
        d.screen = lambda lines: frames.append(" ".join(lines))
        browser.run()
        self.assertIn("Can't find interview.mov. Reconnect its drive", frames[-1])
        self.assertNotIn("Errno", frames[-1])


class Latest(Base):
    def test_the_one_that_just_finished_is_shown_even_if_it_is_first_in_the_queue(self):
        d = self.d
        d.load_config, frames = lambda: {}, []
        d.screen = lambda lines: frames.extend(lines)
        uploads = d.Uploads(None)
        names = [self.file(f"{n}.bin", b"1") for n in range(6)]
        uploads.items = [self.queued(path, status="done", ended_at=n) for n, path in enumerate(names)]
        uploads.items[0]["ended_at"] = 99
        d.Browser(None, "a", None, uploads).draw_folders([], [], 100, 40)
        shown = [line for line in frames if ".bin" in line]
        self.assertIn("0.bin", shown[-1])
        self.assertEqual(len(shown), 4)


class MyDrive(Base):
    def browser(self, *answers):
        d = self.d
        self.frames = []
        d.load_config, d.screen = lambda: {}, lambda lines: self.frames.append(lines)
        d.list_drives = lambda auth: [{"id": "s1", "name": "Team drive"}]

        class Keys:
            def discard_keys(self):
                pass

            def next(self):
                return "key", answers[0]

        return d.Browser(None, "a", Keys(), d.Uploads(None))

    def test_my_drive_is_listed_first_above_the_shared_drives(self):
        browser = self.browser()
        self.assertEqual([row["name"] for row in browser.rows()], ["My Drive", "Team drive"])
        self.assertEqual(browser.rows()[0]["id"], "root")

    def test_the_confirmation_says_the_files_will_be_yours(self):
        browser = self.browser("n")
        browser.stack = [dict(self.d.MY_DRIVE)]
        browser.confirm([self.big])
        shown = " ".join(self.frames[-1])  # the notice wraps in a narrow window
        self.assertIn("belong to you, not a team", " ".join(shown.split()))

    def test_a_shared_drive_called_my_drive_is_told_apart(self):
        browser = self.browser()
        self.d.list_drives = lambda auth: [{"id": "s2", "name": "my drive"}]
        self.assertEqual([row["name"] for row in browser.rows()], ["My Drive", "my drive (shared drive)"])


class Input(Base):
    def test_a_bad_paste_does_not_stick_to_the_next_drop(self):
        d = self.d
        d.load_config = lambda: {}
        browser = d.Browser(None, "a", None, None)
        browser.stack, got = [{"id": "f", "name": "D"}], []
        browser.confirm = lambda paths: got.extend(paths) or False
        browser.handle("drop", "/no/such/thing", [])
        browser.handle("drop", str(self.big), [])
        self.assertEqual(got, [self.big])


class OrganizeScreen(Base):
    def rules(self):
        self.d.APP_DIR.mkdir(parents=True, exist_ok=True)
        self.d.save_organize_rules(
            {
                "events": ["Northstar"],
                "locations": ["Baycity"],
                "content_types": ["Video"],
                "components": ["Day1"],
                "contractors": ["CameraOne"],
                "shared_words": ["logo"],
            }
        )

    def event(self):
        folder = self.tmp / "SSD" / "Northstar 2024 Baycity footage"
        folder.mkdir(parents=True)
        (folder / "clip.MOV").write_bytes(b"frame")
        return folder.parent

    def browser(self):
        self.d.load_config = lambda: {}
        browser = self.d.Browser(None, "not signed in", None, self.d.Uploads(None))
        browser.organizing = True
        browser.uploads_open = False
        return browser

    def test_organize_tab_is_a_click_and_uploads_stay_closed(self):
        browser = self.browser()
        browser.tab_bar()
        start, end, key = browser.tab_spans[0]
        self.assertEqual(key, "organize")
        browser.organizing = False
        browser.handle("click", f"{start};2", [])
        self.assertTrue(browser.organizing)
        browser.handle("click", "22;2", [])
        self.assertTrue(browser.organizing)
        self.assertFalse(browser.ready)

    def sorting(self, *events, answer="Papers: 1-9"):
        """The AI screen, with a pretend Ergo and these keys waiting."""
        d, sent, frames, config = self.d, [], [], {}
        root = self.tmp / "Desk" / "Mess"
        root.mkdir(parents=True)
        for name in ("alpha plan.pdf", "beta notes.pdf", "payroll 2025.xlsx"):
            (root / name).write_text(name)
        browser = self.browser()
        d.load_config = lambda: dict(config)
        d.set_ergo = lambda yes: config.update(ergo=yes)
        d.screen = lambda lines: frames.append("\n".join(lines))
        waiting = list(events)
        clean = mock.patch.dict(os.environ)  # a key set for the person running the tests must not count
        clean.start()
        self.addCleanup(clean.stop)
        os.environ.pop("AWS_BEARER_TOKEN_BEDROCK", None)
        browser.keyboard = type("Keys", (), {
            "discard_keys": lambda self: None, "idle": lambda self, seconds: True, "pending": [],
            "next": lambda self: ("key", waiting.pop(0)), "next_action": lambda self: ("key", waiting.pop(0))})()
        browser.trail, browser.cursor = [root.parent], 1
        for module, name, value in ((d.tidy, "ask_ergo", None), (d.tidy, "SAVED", self.tmp / "saved.json"),
                                    (d.tidy, "read_key", lambda: "x"), (d.arrange, "RECORDS", self.tmp / "records")):
            old = getattr(module, name)
            self.addCleanup(setattr, module, name, old)
            setattr(module, name, value)
        real = d.tidy.finish
        self.addCleanup(setattr, d.tidy, "finish", real)
        d.tidy.finish = lambda result, tell, send: real(
            result, ask=lambda text: (sent.append(text), (answer, 1, 1))[1], tell=tell, send=send)
        return browser, root, sent, frames, config

    def sending(self, *events):
        """The AI screen's folder, signed in, with a saved upload folder. Returns (browser, folder, what was queued, screens)."""
        browser, root, _sent, frames, config = self.sorting(*events)
        config["destination"] = {"stack": [{"id": "d", "name": "Films"}, {"id": "f", "name": "Backups"}], "folder_id": "f", "drive_id": "d"}
        self.d.remember_destination = lambda dest: config.update(destination=dest)
        added = []
        browser.uploads.add = lambda paths, folder, where: added.append((paths, folder, where)) or len(paths)
        browser.uploads_open, browser.rows = True, lambda: []
        return browser, root, added, frames

    def test_u_uploads_the_highlighted_folder_or_file_to_a_chosen_place(self):
        for inside in (False, True):
            browser, root, added, frames = self.sending("y")
            if inside:
                browser.trail, browser.cursor = [root.parent, root], 1
            path = root / "alpha plan.pdf" if inside else root
            browser.handle("key", "u", [])
            self.assertEqual((browser.organizing, browser.ready, browser.location()), (False, False, "Films / Backups"))
            browser.draw([])
            self.assertIn(f"Where should {path.name} go?", frames[-1])
            browser.handle("key", "LEFT", [])  # one up, and that is where it goes
            browser.handle("key", "U", [])
            self.assertEqual(added, [([path.resolve()], "d", "Films")])
            self.assertIn("Upload these?", frames[-1])
            self.assertTrue(browser.ready)
            self.assertIsNone(browser.sending)
            shutil.rmtree(root.parent)

    def test_a_file_dropped_on_the_question_is_uploaded_too(self):
        browser, root, added, frames = self.sending()
        events = [("drop", str(self.big)), ("key", "y")]
        browser.keyboard.next = lambda: events.pop(0)
        browser.handle("key", "u", [])
        browser.handle("key", "u", [])
        self.assertIn("big.bin", frames[-1])
        self.assertEqual(added[0][0], [root.resolve(), self.big])

    def test_another_account_does_not_get_the_last_ones_folder(self):
        browser, _root, _added, _frames = self.sending()
        browser.stack = [{"id": "old", "name": "Old"}]
        browser.handle("key", "u", [])
        browser.auth, browser.keyboard.discard_keys = mock.Mock(), lambda: None
        with mock.patch.multiple(self.d, load_client=lambda: {}, sign_in=lambda *a: {"t": 1}, account_of=lambda token: "b@x.test",
                                 keep_sign_in=lambda *a: None), mock.patch.object(browser.uploads.shared, "sync"):
            browser.switch_account()
        browser.show_tab("queue")
        self.assertEqual((browser.sending, browser.stack), (None, []))

    def test_the_drive_list_fits_the_window_and_setup_opens_what_is_highlighted(self):
        d, frames = self.d, []
        browser, _root, _added, _frames = self.sending()
        d.screen = lambda lines: frames.append(lines)
        folder = lambda n: {"id": str(n), "name": f"Team {n}", "mimeType": d.FOLDER_MIME}
        rows = [folder(n) for n in range(40)]
        browser.organizing, browser.stack = False, []
        for height in (14, 20, 30):
            with mock.patch.object(d.shutil, "get_terminal_size", return_value=os.terminal_size((90, height))):
                browser.draw(rows)
            self.assertLessEqual(len(frames[-1]), height)
        browser.setup, browser.stack = True, [{"id": "t", "name": "Team"}]
        browser.handle("key", "\n", rows)
        self.assertEqual((browser.setup, browser.stack[-1]["name"]), (True, "Team 0"))
        browser.draw(rows)
        row = next(n for n, line in enumerate(frames[-1], 1) if "Use this folder" in line)
        browser.handle("click", f"3;{row}", rows)
        self.assertEqual((browser.setup, d.load_config()["destination"]["folder_id"]), (False, "0"))

    def test_a_folder_that_cannot_be_made_says_so(self):
        browser, _root, _added, _frames = self.sending()
        browser.stack, browser.auth, browser.new_folder = [{"id": "t", "name": "Team"}], mock.Mock(), "New"
        asked = []
        for yes, said in ((True, "wasn't created"), (False, "No folder was created")):
            browser.new_folder = "New"
            browser.yes_no = lambda title, more=(), **_extra: asked.append((title, more)) or yes
            with mock.patch.object(self.d, "create_folder", side_effect=OSError("offline")) as create:
                browser.make_named_folder()
            self.assertIn(said, browser.note)
            self.assertEqual(create.called, yes)
        self.assertEqual(asked[0], ("Create the folder New?", ("In: Team",)))

    def test_choosing_a_place_before_setup_is_done_still_asks(self):
        browser, root, added, frames = self.sending("n", "y")
        browser.setup, browser.stack = True, []
        for answer in ("no", "yes"):
            browser.organizing, browser.trail, browser.cursor = True, [root.parent], 1
            browser.handle("key", "u", [])
            browser.stack = [{"id": "t", "name": "Team"}]
            browser.draw([])
            self.assertIn("Where should Mess go?", frames[-1])
            browser.handle("key", " ", [])
            self.assertEqual((browser.setup, browser.sending, added), (True, root.resolve(), []))
            browser.handle("key", "u", [])
            self.assertEqual((browser.setup, len(added)), (answer == "no", int(answer == "yes")))

    def test_a_third_click_opens_nothing_in_the_new_folder(self):
        d = self.d
        browser, _root, _added, _frames = self.sending()
        browser.organizing, browser.stack = False, []
        folder = lambda n: {"id": n, "name": n, "mimeType": d.FOLDER_MIME}
        for opened, rows in ((0, [folder("one")]), (1, [folder("one")]), (1, [folder("inner")])):
            browser.draw(rows)
            row = next(at for at, what in browser.clicks.items() if what[0] == "drive")
            browser.handle("click", f"4;{row}", rows)
            self.assertEqual(len(browser.stack), opened)

    def test_undo_is_the_same_as_z(self):
        browser, _root, _added, _frames = self.sending()
        with mock.patch.object(browser, "sorted_undo") as undo:
            browser.run_command("/undo")
            browser.handle("key", "z", [])
        self.assertEqual(len(undo.call_args_list), 2)
        self.assertEqual(undo.call_args_list[0], undo.call_args_list[1])
        browser.organizing = False
        browser.run_command("/undo")
        self.assertIn("Open ORGANIZE", browser.note)

    def test_commands_leave_the_queue_alone_before_sign_in(self):
        browser = self.browser()
        browser.uploads.items = [self.queued(self.big, status="paused"), self.queued(self.big, id="2", status="done")]
        for command in ("/resume-all", "/pause-all", "/clear"):
            browser.run_command(command)
            self.assertIn("sign in first", browser.note)
        self.assertEqual([item["status"] for item in browser.uploads.items], ["paused", "done"])

    def test_a_yes_needs_the_question_on_screen(self):
        browser, _root, _added, frames = self.sending(*["y"] * 40)
        for height in range(4, 24):
            for title in ("Create the folder New?", "Create the folder " + "long name " * 30 + "?"):
                with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((80, height))):
                    answer = browser.choose(title, ("In: My Drive",), True)[0]
                shown = " ".join(frames[-1].split("\n"))
                self.assertLessEqual(len(frames[-1].split("\n")), height)
                self.assertTrue(frames[-1].endswith(self.d.ANSWERS))
                self.assertEqual(answer == "y", "Create the folder" in shown and "In: My Drive" in shown and "\u2026" not in shown, height)
        self.assertEqual(answer, "y")

    def test_a_reordered_upload_stays_selected_in_a_search(self):
        browser, _root, _added, _frames = self.sending()
        browser.organizing, browser.ready, browser.following = False, True, False
        browser.uploads.items = [self.queued(name, id=name) for name in ("clip1.mov", "other.txt", "clip2.mov")]
        browser.search = "clip"
        for _ in range(2):
            browser.draw([])
            browser.queue_key("]")
            browser.draw([])
            self.assertEqual(browser.drawn[1], "clip1.mov")
        self.assertEqual([item["id"] for item in browser.uploads.items], ["other.txt", "clip2.mov", "clip1.mov"])

    def test_a_pasted_folder_name_is_a_name(self):
        browser, root, added, _frames = self.sending()
        browser.organizing, browser.stack = False, [{"id": "t", "name": "Team"}]
        for kind, text in (("drop", "Sample Folder"), ("piece", " 'A'"), ("drop", str(root))):
            browser.new_folder = "" if text == "Sample Folder" else browser.new_folder
            browser.handle(kind, text, [])
        self.assertEqual((browser.new_folder, browser.typed, added), (f"Sample Folder 'A'{root}", "", []))

    def test_a_quick_apostrophe_stays_in_the_search(self):
        browser, _root, _added, _frames = self.sending()
        browser.organizing, browser.stack = False, [{"id": "t", "name": "Team"}]
        for kind, text in (("key", "/"), ("key", "w"), ("piece", "'s"), ("key", "\n")):
            browser.handle(kind, text, [])
        self.assertEqual((browser.search, browser.bar), ("w's", ""))

    def test_the_command_bar_opens_over_a_preview(self):
        self.rules()
        disk, frames = self.event(), []
        self.d.screen = lambda lines: frames.append(lines)
        browser = self.browser()
        browser.keyboard = mock.Mock()
        browser.keyboard.idle.return_value = True
        browser.trail = [disk]
        browser.use_disk(disk, only=disk / "Northstar 2024 Baycity footage")
        browser.draw([])
        self.assertTrue(browser.plan_shown)
        with mock.patch.object(browser, "organize_apply") as renamed, mock.patch.object(browser, "show_help") as helped:
            for key in "/y":
                browser.handle("key", key, [])
                browser.draw([])
            self.assertIn("/y_", "\n".join(frames[-1]))
            for key in ("\x7f", *"help", "\n", "/", *"zzz", "\n"):
                browser.handle("key", key, [])
            self.assertTrue(helped.called)
            self.assertEqual(browser.search, "")
            browser.handle("key", "y", [])  # typed behind the bar, before the plan is back
            browser.handle("key", "r", [])
            self.assertFalse(renamed.called)
            browser.draw([])
            browser.handle("key", "y", [])
            self.assertTrue(renamed.called)

    def test_r_asks_nothing_while_the_plan_does_not_fit(self):
        self.rules()
        disk = self.event()
        browser = self.browser()
        browser.keyboard, browser.trail = mock.Mock(), [disk]
        browser.use_disk(disk, only=disk / "Northstar 2024 Baycity footage")
        with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((80, 8))):
            browser.draw([])
            with mock.patch.object(browser, "organize_apply") as renamed:
                browser.handle("key", "r", [])
                browser.organize_click(("rename",))
            self.assertFalse(renamed.called)

    def test_copy_error_needs_a_clipboard_and_tells_the_truth(self):
        browser, _root, _added, frames = self.sending("2", "2", "2")
        item = self.queued(self.big, status="failed", detail="No room")
        for there, code, note in ((None, 0, ""), ("/usr/bin/pbcopy", 1, "couldn't"), ("/usr/bin/pbcopy", 0, "Error copied")):
            browser.note = ""
            with mock.patch.object(self.d.shutil, "which", return_value=there), \
                    mock.patch.object(self.d.subprocess, "run", return_value=mock.Mock(returncode=code)) as run:
                browser.failed_actions(item)
            self.assertEqual((run.called, "Copy error" in frames[-1]), (bool(there), bool(there)))
            self.assertIn(note, browser.note)

    def test_ten_long_names_open_as_a_list_when_they_do_not_fit(self):
        for name, listed in (("short", False), ("long name " * 30, True)):
            browser, frames = self.browser(), []
            self.d.screen = lambda lines: frames.append(lines)
            browser.keyboard = mock.Mock()
            browser.keyboard.next_action.return_value = ("key", "n")
            result = {"rest": [1] * 9, "items": [], "text": "\n".join([name] * 9)}
            self.assertFalse(browser.may_send(result))
            self.assertEqual("Press L" in "\n".join(frames[-1]), listed)
            self.assertIn("Send 9 names", "\n".join(frames[-1]))

    def test_the_sent_list_takes_no_yes_in_a_tiny_window(self):
        for height in range(4, 14):
            browser, frames = self.browser(), []
            self.d.screen = lambda lines: frames.append(lines[:height])
            browser.keyboard = mock.Mock()
            browser.keyboard.idle.return_value = True
            browser.keyboard.next_action.side_effect = [("key", "y"), ("key", "n")]
            with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((80, height))):
                answer = browser.read_list(["one", "two"])
            self.assertIn(self.d.ANSWERS, frames[-1], height)
            self.assertEqual(answer == "y", "one" in frames[-1], height)

    def test_a_y_from_before_the_sent_list_appeared_sends_nothing(self):
        browser, frames = self.browser(), []
        self.d.screen = lambda lines: frames.append(lines)
        waiting = [("key", "l"), ("key", "y")]

        class Keys:
            def discard_keys(self):
                if frames and any("everything that would be sent" in line for line in frames[-1]):
                    waiting[:] = [("key", "n")]

            def next_action(self):
                return waiting.pop(0)

            def idle(self, _seconds):
                return True

        browser.keyboard = Keys()
        self.assertFalse(browser.may_send({"rest": [1] * 11, "items": [], "text": "one\ntwo"}))

    def test_z_on_the_folder_list_puts_old_names_back(self):
        self.rules()
        for by_folder in (True, False):
            disk = self.event() if by_folder else self.tmp / "SSD"
            before = sorted(path.name for path in disk.iterdir())
            browser = self.browser()
            browser.keyboard = mock.Mock()
            browser.trail, browser.yes_no = [disk], lambda *_a, **_k: True
            browser.use_disk(disk, only=disk / before[0])
            browser.organize_apply(confirmed=True)
            self.assertNotEqual(sorted(path.name for path in disk.iterdir()), before)
            browser.back()
            browser.trail, browser.cursor = [disk], int(by_folder)
            browser.draw([])
            self.assertIsNone(browser.plan)
            browser.handle("key", "z", [])
            self.assertEqual(sorted(path.name for path in disk.iterdir()), before)
            self.assertEqual((browser.plan, browser.trail), (None, [disk]))

    def test_z_leaves_the_new_name_of_another_folder(self):
        self.rules()
        disk = self.event()
        (disk / "Other").mkdir()
        browser = self.browser()
        browser.keyboard, browser.trail = mock.Mock(), [disk]
        browser.yes_no = lambda *_a, **_k: True
        browser.use_disk(disk, only=disk / "Northstar 2024 Baycity footage")
        browser.organize_apply(confirmed=True)
        after = sorted(path.name for path in disk.iterdir())
        browser.back()
        browser.trail = [disk]
        browser.draw([])
        browser.cursor = next(n for n, row in enumerate(browser.listing()) if row[0] == "Other/")
        browser.handle("key", "z", [])
        self.assertIn("nothing to put back", browser.note)
        self.assertEqual(sorted(path.name for path in disk.iterdir()), after)

    def renamed_twice(self):
        """Two events renamed one after the other, and a browser on their list."""
        self.rules()
        disk = self.event()
        (disk / "Northstar 2025 Baycity footage").mkdir()
        browser = self.browser()
        browser.keyboard, browser.trail = mock.Mock(), [disk]
        browser.yes_no = lambda *_a, **_k: True
        for old in ("Northstar 2024 Baycity footage", "Northstar 2025 Baycity footage"):
            browser.use_disk(disk, only=disk / old)
            browser.organize_apply(confirmed=True)
            browser.back()

        def z(name, inside=disk):
            browser.trail = [inside]
            browser.listed = ()
            browser.draw([])
            browser.cursor = next(n for n, row in enumerate(browser.listing()) if row[0].startswith(name))
            browser.note = ""
            browser.handle("key", "z", [])

        return disk, browser, z

    def test_z_says_which_newer_name_comes_first(self):
        disk, browser, z = self.renamed_twice()
        after = sorted(path.name for path in disk.iterdir())
        z("Northstar_2024")
        self.assertIn("newer name first: highlight Northstar_2025", browser.note)
        self.assertEqual(sorted(path.name for path in disk.iterdir()), after)
        z("Northstar_2025")
        z("Northstar_2024")
        self.assertEqual(sorted(path.name for path in disk.iterdir() if not path.is_symlink()),
                         ["Northstar 2024 Baycity footage", "Northstar 2025 Baycity footage"])

    def test_z_works_deep_inside_a_renamed_folder_and_not_on_a_stand_in(self):
        disk, browser, z = self.renamed_twice()
        new = next(path for path in disk.iterdir() if path.name.startswith("Northstar_2025"))
        (new / "one" / "two").mkdir(parents=True)
        with mock.patch.object(browser, "organize_undo") as undo:
            z("two", new / "one")
            self.assertTrue(undo.called)
        new.rename(disk / "elsewhere")
        new.mkdir()  # the same name, another folder
        with mock.patch.object(browser, "organize_undo") as undo:
            z("Northstar_2025")
            self.assertFalse(undo.called)
        self.assertIn("nothing to put back", browser.note)

    def test_undo_from_inside_leaves_a_folder_that_exists_open(self):
        disk, browser, z = self.renamed_twice()
        new = next(path for path in disk.iterdir() if path.name.startswith("Northstar_2025"))
        (new / "one" / "two").mkdir(parents=True)
        browser.trail = [disk, new, new / "one"]
        browser.draw([])
        browser.cursor = 1
        browser.handle("key", "z", [])
        self.assertTrue((disk / "Northstar 2025 Baycity footage" / "one" / "two").is_dir())
        self.assertEqual(browser.trail, [disk])

    def test_blank_space_beside_sign_out_does_nothing(self):
        browser, frames = self.browser(), []
        self.d.screen = lambda lines: frames.append(lines)
        browser.uploads_open, browser.keyboard = True, mock.Mock()
        row = lambda: next(n for n, line in enumerate(frames[-1], 1) if "2  Sign out" in line)
        with mock.patch.object(self.d, "sign_out", side_effect=AssertionError("signed out")):
            for column in (12, 40):
                browser.keyboard.next_action.side_effect = lambda: ("click", f"{column};{row()}")
                browser.account_menu()
            browser.keyboard.next_action.side_effect = lambda: ("click", f"11;{row()}")
            with self.assertRaisesRegex(AssertionError, "signed out"):
                browser.account_menu()

    def test_a_dropped_folder_ends_the_search(self):
        disk = self.event()
        browser = self.browser()
        browser.keyboard = mock.Mock()
        browser.trail, browser.bar, browser.search, browser.searching = [self.tmp], "/zzz", "zzz", True
        browser.handle("drop", str(disk), [])
        self.assertEqual((browser.bar, browser.search, browser.searching), ("", "", False))

    def test_a_window_narrower_than_the_question_takes_no_yes(self):
        browser, _root, _added, _frames = self.sending("y", "y")
        for width, answer in ((18, ""), (24, "y")):
            with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((width, 24))):
                self.assertEqual(browser.choose("Create the folder A long name here?", ("In: My Drive",), True)[0], answer)

    def test_replace_needs_the_whole_question_on_screen(self):
        browser, _root, _added, frames = self.sending(*["y", "n"] * 60)
        for name in ("clip.mov", "long name " * 20):
            for height in range(3, 16):
                for came_from in (0, 5):
                    with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((60, height))):
                        said = browser.sure_to_replace([{"targets": [f"{name}|f|id"]}], came_from)
                    shown = " ".join(frames[-1].split("\n")[:height])
                    self.assertEqual(said, "Are you sure" in shown and "with yours?" in shown and self.d.ANSWERS in shown, (name, height))
                    if said:
                        browser.keyboard.next()  # the N meant for a question that takes no Y
        self.assertTrue(said)

    def test_the_replace_question_has_the_header(self):
        browser, _root, _added, frames = self.sending("n")
        self.assertFalse(browser.sure_to_replace([{"targets": ["clip.mov|f|id"]}]))
        self.assertIn("[Theme]", self.d.SGR.sub("", frames[-1].split("\n")[0]))
        self.assertTrue(frames[-1].endswith(self.d.ANSWERS))

    def test_a_line_break_in_a_drive_name_moves_no_row(self):
        browser, _root, _added, frames = self.sending()
        browser.organizing, browser.stack = False, [{"id": "t", "name": "Te\nam"}]
        rows = [{"id": str(n), "name": name, "mimeType": self.d.FOLDER_MIME} for n, name in enumerate(("a\nb", "second"))]
        browser.draw(rows)
        shown = frames[-1].split("\n")
        row = next(at for at, what in browser.clicks.items() if what == ("drive", 1))
        self.assertIn("second", shown[row - 1])

    def test_a_drop_in_pieces_is_not_a_search(self):
        browser, _root, _added, _frames = self.sending()
        for organizing in (False, True):
            browser.ready, browser.typed = False, ""
            browser.organizing, browser.stack = organizing, [{"id": "t", "name": "Team"}]
            browser.keyboard = mock.Mock()
            browser.keyboard.idle.side_effect = lambda seconds: seconds < 0.4
            browser.handle("key", "/", [])
            browser.handle("piece", "/Volu", [])
            browser.handle("key", "m", [])
            self.assertEqual((browser.typed, browser.bar, browser.search), ("/Volum", "", ""))

    def test_tab_leaves_the_search(self):
        browser, _root, _added, _frames = self.sending()
        browser.organizing, browser.stack = False, [{"id": "t", "name": "Team"}]
        for key in ("/", "w", "\t"):
            browser.handle("key", key, [])
        self.assertEqual((browser.ready, browser.bar, browser.search), (True, "", ""))

    def test_a_new_unlock_code_updates_the_running_connection(self):
        browser, d = self.browser(), self.d
        browser.auth = mock.Mock(client={"client_id": "c", "client_secret": "old"})
        browser.keyboard = mock.Mock()
        for problem, client, kept in (("Wrong code.", "c", "old"), ("", "other", "old"), ("", "c", "new")):
            browser.keyboard.next_action.side_effect = [("key", "A"), ("key", "\n")]
            with mock.patch.object(d.sealed, "bundle", return_value="x"), mock.patch.object(d, "unlock", return_value=problem), \
                    mock.patch.object(d, "load_client", return_value={"client_id": client, "client_secret": "new"}):
                browser.change_unlock_code()
            self.assertEqual(browser.auth.client["client_secret"], kept)

    def test_retry_stays_on_screen_below_a_long_error(self):
        browser, _root, _added, frames = self.sending("1")
        with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((80, 10))):
            browser.failed_actions(self.queued(self.big, status="failed", detail="long error " * 200))
        self.assertIn("1  Retry", "\n".join(frames[-1].split("\n")[:10]))

    def test_a_folder_search_keeps_upload_questions_clickable(self):
        browser, _root, _added, _frames = self.sending()
        browser.organizing, browser.stack, browser.search = False, [{"id": "t", "name": "Team"}], "zzz"
        browser.uploads.items = [self.queued(self.big, status="failed", ask="differs", detail="Taken", ended_at=1)]
        browser.draw([])
        row = next(at for at, what in browser.clicks.items() if what[0] == "ask")
        with mock.patch.object(browser, "ask") as asked:
            browser.handle("click", f"4;{row}", [])
        self.assertTrue(asked.called)

    def test_pause_all_never_resumes(self):
        browser = self.browser()
        browser.uploads_open = True
        browser.uploads.items = [self.queued(self.big, id=str(n), status=status) for n, status in enumerate(("waiting", "paused"))]
        for _ in range(2):
            browser.run_command("/pause-all")
            self.assertEqual([item["status"] for item in browser.uploads.items], ["paused", "paused"])

    def test_resume_all_resumes_when_only_some_are_paused(self):
        browser = self.browser()
        browser.uploads_open = True
        browser.uploads.items = [self.queued(self.big, id=str(n), status=status) for n, status in enumerate(("waiting", "paused", "done"))]
        browser.run_command("/resume-all")
        self.assertEqual([item["status"] for item in browser.uploads.items], ["waiting", "waiting", "done"])

    def test_choosing_a_place_can_be_cancelled(self):
        for keys in (("\t",), ("LEFT", "LEFT", "LEFT"), ("ESC",), ("u",)):
            browser, root, added, _frames = self.sending("n")
            browser.handle("key", "u", [])
            for key in keys:
                browser.handle("key", key, [])
            self.assertEqual((added, browser.sending, browser.organizing), ([], None, True), keys)
            self.assertIn("Nothing was uploaded", browser.note)
            self.assertEqual(self.d.load_config()["destination"]["folder_id"], "f")  # the saved place is as it was
            self.assertEqual(browser.trail, [root.parent])
            shutil.rmtree(root.parent)

    def test_another_tab_forgets_what_was_waiting_for_a_place(self):
        browser, _root, added, _frames = self.sending()
        browser.stack = [{"id": "d", "name": "Films"}]
        browser.handle("key", "u", [])
        browser.show_tab("queue")
        browser.show_tab("folders")
        browser.handle("key", "u", [])  # the plain U of the FOLDERS tab
        self.assertEqual((added, browser.ready), ([], True))

    def test_cancelling_leaves_the_open_folder_as_it_was(self):
        for keys in (("\t",), ("u",)):
            browser, root, _added, _frames = self.sending("n")
            browser.stack = [{"id": "d", "name": "Films"}]
            browser.handle("key", "u", [])
            browser.stack.append({"id": "other", "name": "Other"})
            for key in keys:
                browser.handle("key", key, [])
            self.assertEqual([part["id"] for part in browser.stack], ["d"], keys)
            shutil.rmtree(root.parent)

    def test_a_piece_of_a_path_that_leads_nowhere_goes_back_to_choosing(self):
        browser, root, _added, _frames = self.sending()
        browser.handle("key", "u", [])
        browser.handle("piece", "/nowhere", [])
        browser.handle("key", "ESC", [])
        self.assertEqual((browser.ready, browser.sending), (False, root.resolve()))

    def test_the_preview_shows_both_answers_or_asks_for_a_taller_window(self):
        browser, root, _added, frames = self.sending("y", "y")
        browser.handle("key", "a", [])
        for height in range(8, 30):
            browser.sorted["shown"], browser.clicks = False, {}
            with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((60, height))):
                browser.draw([])
            rows = frames[-1].split("\n")
            self.assertLess(len(rows), height + 1, height)
            self.assertIn(self.d.ANSWERS, rows, height)
            self.assertEqual(bool(browser.sorted["shown"]), "taller" not in frames[-1], height)
        self.assertTrue(browser.sorted["shown"])
        self.assertFalse((root / "Papers").exists())

    def test_a_drop_while_choosing_a_place_is_what_is_uploaded(self):
        browser, _root, added, _frames = self.sending("y")
        browser.handle("key", "u", [])
        browser.handle("drop", str(self.big), [])
        self.assertEqual(([paths for paths, *_ in added], browser.sending), ([[self.big]], None))

    def test_u_works_from_the_plan_and_z_no_longer_compresses(self):
        browser, disk, _frames = self.zipping()
        browser.uploads_open, browser.rows = True, lambda: []
        browser.handle("key", "z", [])
        self.assertEqual(list(disk.glob("*.zip*")), [])
        browser.handle("key", "u", [])
        self.assertEqual((browser.sending, browser.organizing), (disk.resolve(), False))

    def test_the_home_folder_and_shortcuts_are_not_sent(self):
        browser, root, _added, _frames = self.sending()
        link = root / "link"
        link.symlink_to(root)
        for path in (Path.home(), Path("/"), Path("/Volumes"), link, None):
            browser.send_to_drive(path)
            self.assertEqual((browser.sending, browser.organizing), (None, True), path)
            self.assertTrue(browser.note)

    def test_a_file_that_is_gone_is_not_uploaded(self):
        browser, root, added, _frames = self.sending()
        browser.handle("key", "u", [])
        shutil.rmtree(root)
        browser.handle("key", "u", [])
        self.assertEqual((added, browser.organizing), ([], True))
        self.assertIn("isn't there any more", browser.note)

    def test_u_after_sorting_uploads_and_before_it_says_what_to_do(self):
        browser, root, added, frames = self.sending("y", "y", "y")
        browser.handle("key", "a", [])
        browser.draw([])
        browser.handle("key", "u", [])
        self.assertIn("Press Y to sort it first", browser.note)
        self.assertTrue(browser.organizing)
        browser.handle("key", "y", [])
        browser.draw([])
        self.assertIn("Press Z to put them back", frames[-1])
        self.assertTrue((root / "Papers").is_dir())
        browser.handle("key", "u", [])
        browser.handle("key", "u", [])
        self.assertEqual(added, [([root.resolve()], "f", "Films / Backups")])

    def test_n_leaves_the_preview_and_moves_nothing(self):
        browser, root, _added, frames = self.sending("y", "y")
        browser.handle("key", "a", [])
        browser.draw([])
        rows = frames[-1].split("\n")
        no = next(n for n, row in enumerate(rows, 1) if row == self.d.ANSWERS)
        browser.handle("click", f"40;{no}", [])
        self.assertTrue(browser.sorted)
        browser.handle("click", f"15;{no}", [])
        self.assertEqual((browser.sorted, (root / "Papers").exists()), ({}, False))

    def test_a_click_on_yes_sorts(self):
        browser, root, _added, frames = self.sending("y", "y")
        browser.handle("key", "a", [])
        browser.draw([])
        yes = next(n for n, row in enumerate(frames[-1].split("\n"), 1) if "Y  Yes" in row)
        browser.handle("click", f"2;{yes}", [])
        self.assertTrue((root / "Papers").is_dir())

    def test_a_skipped_sign_in_keeps_the_organize_tab(self):
        browser, _root, added, _frames = self.sending()
        browser.uploads_open, browser.finish_setup = False, lambda browser: False
        browser.handle("key", "u", [])
        self.assertEqual((browser.organizing, browser.sending, added), (True, None, []))

    def test_sorting_with_ai_sends_nothing_until_it_is_turned_on_and_agreed(self):
        for keys in (("n",), ("y", "n"), ("y", "l", "ESC", "ESC")):
            browser, root, sent, _frames, config = self.sorting(*keys)
            browser.handle("key", "a", [])
            self.assertEqual((sent, browser.sorted), ([], {}))
            self.assertEqual(config.get("ergo", False), keys[0] == "y")
            shutil.rmtree(root.parent)

    def test_sorting_with_ai_moves_only_after_it_is_accepted_and_goes_back(self):
        browser, root, sent, frames, _config = self.sorting("y", "y", "y", answer="Papers: 1-9\n? Whose is this?")
        before = sorted(path.name for path in root.iterdir() if not path.name.startswith("._"))
        browser.handle("key", "a", [])
        self.assertEqual(len(sent), 1)
        self.assertNotIn("payroll", sent[0])
        browser.draw([])
        self.assertIn("Nothing has moved yet", frames[-1])
        self.assertIn("Sort it this way? 2 items will move.", frames[-1])
        self.assertNotIn("Whose is this", frames[-1])
        for key in ("m", "\n"):
            browser.handle("key", key, [])
        self.assertEqual(sorted(path.name for path in root.iterdir() if not path.name.startswith("._")), before)
        browser.handle("key", "Y", [])  # nothing else is asked
        self.assertEqual(sorted(path.name for path in root.iterdir() if not path.name.startswith("._")), ["Papers", "payroll 2025.xlsx"])
        browser.draw([])
        self.assertIn("Done. Moved 2 items", frames[-1])
        browser.handle("key", "ESC", [])
        browser.draw([])
        self.assertIn("put back", frames[-1])
        browser.handle("key", "z", [])
        self.assertEqual(sorted(path.name for path in root.iterdir() if not path.name.startswith("._")), before)

    def test_a_yes_typed_before_the_preview_is_seen_is_forgotten(self):
        browser, root, _sent, frames, _config = self.sorting("y", "y")
        thrown = []
        browser.keyboard.discard_keys = lambda: thrown.append("AFTER" in frames[-1] if frames else False)
        browser.handle("key", "a", [])
        browser.handle("key", "y", [])  # not drawn yet
        self.assertTrue((root / "alpha plan.pdf").exists())
        browser.draw([])
        self.assertIs(thrown[-1], True)  # after the first frame, so nothing typed while it was made is left
        count = len(thrown)
        browser.draw([])
        self.assertEqual(len(thrown), count)  # and only then
        row = next(row for row, what in browser.clicks.items() if what[1][0] == "answer")
        browser.handle("click", f"7;{row}", [])  # the empty space beside the words
        self.assertTrue((root / "alpha plan.pdf").exists())
        browser.handle("click", f"5;{row}", [])
        self.assertTrue((root / "Papers/alpha plan.pdf").exists())

    def test_a_window_too_small_to_show_the_layout_accepts_nothing(self):
        browser, root, _sent, _frames, _config = self.sorting("y", "y")
        browser.handle("key", "a", [])
        real = self.d.shutil.get_terminal_size
        self.addCleanup(setattr, self.d.shutil, "get_terminal_size", real)
        self.d.shutil.get_terminal_size = lambda *a: os.terminal_size((40, 8))
        browser.draw([])
        browser.handle("key", "y", [])
        self.assertTrue((root / "alpha plan.pdf").exists())
        self.assertIn("taller", browser.note)
        browser.handle("key", "b", [])
        self.d.shutil.get_terminal_size = lambda *a: os.terminal_size((100, 40))
        browser.draw([])
        browser.handle("key", "y", [])  # only how things are now has been on screen
        self.assertTrue((root / "alpha plan.pdf").exists())

    def test_the_edit_project_warning_is_above_the_question(self):
        browser, root, _sent, frames, _config = self.sorting("y", "y")
        (root / "Film").mkdir()
        (root / "Film/film.prproj").write_text("x")
        browser.handle("key", "a", [])
        browser.draw([])
        rows = frames[-1].split("\n")
        warning = next(n for n, row in enumerate(rows) if "edit projects" in row)
        asked = next(n for n, row in enumerate(rows) if "Sort it this way?" in row)
        self.assertLess(warning, asked)
        self.assertEqual(rows[asked + 1], "Y  Yes       N  No")

    def test_files_do_not_move_while_they_are_being_uploaded(self):
        browser, root, _sent, _frames, _config = self.sorting("y", "y", "y")
        browser.handle("key", "a", [])
        browser.draw([])
        browser.uploads.current = {"path": str(root)}
        browser.handle("key", "y", [])
        self.assertIn("An upload is running", browser.note)
        self.assertTrue((root / "alpha plan.pdf").exists())

    def test_other_folder_can_sort_while_an_upload_is_running(self):
        browser, root, _sent, _frames, _config = self.sorting("y", "y", "y")
        other = root.parent / "other-event"
        other.mkdir()
        browser.uploads.current = {"path": str(other)}
        self.assertTrue(browser.hold_uploads([root]))
        browser.release_uploads()
        # A symlink inside root pointing elsewhere must still block sorting root.
        link = root / "link.mov"
        target = other / "real.mov"
        target.write_bytes(b"ok")
        link.symlink_to(target)
        browser.uploads.current = {"path": str(link)}
        self.assertFalse(browser.hold_uploads([root]))
        # A running upload with no path must fail safe and block sorting.
        browser.uploads.current = {}
        self.assertFalse(browser.hold_uploads([root]))

    def test_a_refused_key_can_be_replaced(self):
        browser, _root, _sent, _frames, _config = self.sorting("y", "y", "y")
        saved = []
        self.addCleanup(setattr, self.d.tidy, "save_key", self.d.tidy.save_key)
        self.d.tidy.save_key = saved.append

        def refuse(result, tell, send):
            raise self.d.tidy.KeyTrouble("Amazon didn't accept the Ergo key.")
        self.d.tidy.finish = refuse
        self.d.subprocess = type("Fake", (), {"run": staticmethod(lambda *a, **k: type("Out", (), {"stdout": "KEY"})())})
        browser.handle("key", "a", [])
        self.assertEqual(saved, ["KEY"])
        self.assertIn("Press A to sort with AI", browser.note)

    def test_a_bad_new_key_is_a_message_and_not_the_end(self):
        browser, _root, _sent, _frames, _config = self.sorting("y", "y", "y")

        def refuse(result, tell, send):
            raise self.d.tidy.KeyTrouble("Amazon didn't accept the Ergo key.")
        self.d.tidy.finish = refuse
        self.d.subprocess = type("Fake", (), {"run": staticmethod(lambda *a, **k: type("Out", (), {"stdout": "hello"})())})
        browser.handle("key", "a", [])
        self.assertIn("isn't an Ergo key", browser.note)
        browser, _root, _sent, _frames, _config = (shutil.rmtree(self.tmp / "Desk"), self.sorting("y", "y"))[1]
        self.d.tidy.finish = refuse
        with mock.patch.dict(os.environ, AWS_BEARER_TOKEN_BEDROCK="old"):  # a new key in the keychain would not be used
            browser.handle("key", "a", [])
        self.assertIn("AWS_BEARER_TOKEN_BEDROCK", browser.note)

    def test_a_saved_answer_that_vanishes_does_not_send_the_names(self):
        browser, _root, sent, _frames, _config = self.sorting()
        with mock.patch.object(self.d.tidy, "answered", lambda result: True):
            browser.handle("key", "a", [])
        self.assertEqual((sent, browser.sorted), ([], {}))
        self.assertIn("Nothing was sent", browser.note)

    def test_stopping_ends_the_work_before_its_next_step(self):
        browser, _root, _sent, _frames, _config = self.sorting("ESC")
        browser.keyboard = type("Keys", (), {"idle": lambda self, seconds: False, "next": lambda self: ("key", "ESC")})()
        go, ended, steps = threading.Event(), threading.Event(), []

        def work(tell):
            try:
                steps.append(1)
                go.wait(5)
                tell("next")
                steps.append(2)
            finally:
                ended.set()
        self.assertIsNone(browser.wait_for("Working", work))
        go.set()
        self.assertTrue(ended.wait(5))
        self.assertEqual(steps, [1])

    def test_keys_act_on_the_row_that_is_highlighted_after_a_drop(self):
        browser, root, _sent, _frames, _config = self.sorting()
        other = root.parent / "Other"
        other.mkdir()
        browser.handle("drop", str(root), [])  # there is no naming steps file, so the list stays on screen
        self.assertEqual(browser.highlighted_folder(), root.resolve())
        browser.trail, browser.cursor = [root.parent], 2
        self.assertEqual(browser.highlighted_folder(), other.resolve())
        browser.trail, browser.cursor = [root.parent, root], 1
        browser.use_disk(root)  # already open: the way back stays, and the keys act on this folder
        self.assertEqual((browser.trail, browser.highlighted_folder()), ([root.parent, root], root.resolve()))

    def test_sorting_can_be_put_back_after_the_folder_is_dropped_in_again(self):
        browser, root, _sent, frames, _config = self.sorting("y", "y", "y")
        self.rules()
        before = sorted(path.name for path in root.iterdir() if not path.name.startswith("._"))
        browser.handle("key", "a", [])
        browser.draw([])
        browser.handle("key", "y", [])
        self.assertTrue((root / "Papers").is_dir())
        browser.handle("key", "ESC", [])
        browser.handle("drop", str(root), [])
        self.assertIsNotNone(browser.plan)
        browser.draw([])
        self.assertIn("put back", frames[-1])
        browser.handle("key", "z", [])
        self.assertEqual(sorted(path.name for path in root.iterdir() if not path.name.startswith("._")), before)

    def test_long_names_are_never_cut_off_in_the_list_or_the_preview(self):
        long = "    " + "a name that goes on " * 9 + "and ends in SECRET.pdf"
        rows = self.d.whole_line(long, 50)
        self.assertTrue(all(self.d.columns(row) <= 50 for row in rows))
        self.assertEqual(" ".join(" ".join(rows).split()), " ".join(long.split()))
        browser, _root, _sent, frames, _config = self.sorting("ESC")
        browser.read_list([long])
        self.assertIn("SECRET.pdf", frames[-1])

    def zipping(self, idle=lambda self, seconds: True, event=("key", "ESC")):
        self.rules()
        disk = self.event()
        frames = []
        self.d.screen = lambda lines: frames.append("\n".join(lines))
        browser = self.browser()
        browser.keyboard = type("Keys", (), {
            "discard_keys": lambda self: None, "idle": idle, "next": lambda self: event})()
        browser.yes_no = lambda title, more=(), **_extra: True
        browser.use_disk(disk)
        return browser, disk, frames

    def test_folders_are_compressed_only_after_renaming(self):
        browser, disk, frames = self.zipping()
        browser.handle("key", "c", [])
        self.assertIn("Rename the folders first", browser.note)
        self.assertEqual(list(disk.glob("*.zip*")), [])
        browser.organize_apply()
        browser.handle("key", "c", [])
        self.assertEqual([path.name for path in disk.glob("*.zip*") if not path.name.startswith("._")], ["Northstar_2024_Baycity_Video_RawFootage.zip"])
        browser.draw([])
        self.assertIn("Done. Compressed 1 folder", frames[-1])
        self.assertTrue((disk / "Northstar_2024_Baycity_Video_RawFootage").is_dir())
        browser.handle("key", "c", [])
        self.assertIn("already has a zip", browser.result[1])

    def test_c_compresses_what_is_highlighted_in_the_list(self):
        browser, disk, frames = self.zipping()
        folder = next(disk.iterdir())
        (disk / "loose clip.mov").write_bytes(b"loose")
        (disk / "$RECYCLE.BIN").mkdir()
        browser.back()
        browser.trail = [disk]
        browser.draw([])
        self.assertIn("compress", frames[-1])
        self.assertIn("loose clip.mov", frames[-1])
        self.assertNotIn("RECYCLE", frames[-1])
        browser.handle("key", "c", [])  # the top row is the drive itself
        self.assertIn("highlight what to compress", browser.note)
        browser.handle("key", "DOWN", [])
        browser.handle("key", "C", [])
        browser.draw([])
        self.assertIn("Done. Compressed 1 folder", frames[-1])
        browser.handle("key", "DOWN", [])
        browser.handle("key", "\n", [])  # a file does not open
        self.assertEqual(browser.trail, [disk])
        browser.handle("key", "c", [])
        browser.draw([])
        self.assertIn("Done. Compressed 1 file", frames[-1])
        self.assertEqual(sorted(path.name for path in disk.glob("*.zip") if not path.name.startswith("._")), [f"{folder.name}.zip", "loose clip.mov.zip"])
        self.assertTrue(folder.is_dir() and (disk / "loose clip.mov").is_file())
        browser.trail, browser.cursor = [], 0
        browser.compress_highlighted()
        self.assertIn("Open a drive", browser.note)

    def test_the_naming_steps_are_explained_until_they_are_added(self):
        browser, frames = self.browser(), []
        browser.keyboard = mock.Mock()
        self.d.screen = lambda lines: frames.append(self.d.re.sub(r"\x1b\[[0-9;]*m", "", "\n".join(lines)))
        browser.draw([])
        self.assertIn("Using Drive Tunnel AI", frames[-1])
        self.assertNotIn("Add your naming steps", frames[-1])
        self.rules()
        browser.draw([])
        self.assertNotIn("Add your naming steps", frames[-1])
        self.assertIn("Which folder do you want to sort?", frames[-1])

    def test_s_organizes_the_highlighted_folder_and_everything_below(self):
        self.rules()
        disk = self.event()
        first = disk / "Northstar 2024 Baycity footage"
        (first / "day1 cameraone video").mkdir()
        (first / "day1 cameraone video" / "a.mov").write_bytes(b"a")
        second = disk / "Northstar 2023 Baycity footage"
        (second / "day1 video").mkdir(parents=True)
        (disk / "DiskSpeedTestTemp1").write_bytes(b"x")
        browser, frames = self.browser(), []
        browser.keyboard = mock.Mock()
        self.d.screen = lambda lines: frames.append("\n".join(lines))
        browser.trail = [disk]
        browser.draw([])
        plain = lambda: self.d.re.sub(r"\x1b\[[0-9;]*m", "", frames[-1])
        self.assertIn("S sort", plain())
        browser.cursor = [row[1] for row in browser.listing()].index(first)
        browser.draw([])
        self.assertIn("S sort", plain())
        browser.cursor = [row[1] for row in browser.listing()].index(disk / "DiskSpeedTestTemp1")
        browser.draw([])
        self.assertNotIn("S sort", plain())
        browser.cursor = [row[1] for row in browser.listing()].index(first)
        browser.handle("key", "S", [])
        browser.draw([])
        self.assertIn("and everything inside it", frames[-1])
        self.assertNotIn("2023", frames[-1])
        self.assertNotIn("SpeedTest", frames[-1])
        before = sorted(path.relative_to(disk) for path in disk.rglob("*"))
        browser.yes_no = lambda title, more=(), **_extra: False
        browser.organize_apply()
        self.assertEqual(sorted(path.relative_to(disk) for path in disk.rglob("*")), before)
        asked = []
        browser.yes_no = lambda title, more=(), **_extra: asked.append(" ".join([title, *more])) or True
        browser.uploads.items = [self.queued(second / "day1 video", status="paused")]  # beside it: not in the way
        browser.organize_apply()
        self.assertIn("in Northstar 2024 Baycity footage?", asked[-1])
        renamed = [path for path in disk.iterdir() if path.name.startswith("Northstar_2024_Baycity") and path.is_dir()]
        self.assertEqual(len(renamed), 1)
        self.assertTrue(any(path.name.startswith("Northstar_2024") for path in renamed[0].iterdir() if path.is_dir()))
        self.assertTrue(second.is_dir() and (second / "day1 video").is_dir() and not second.is_symlink())
        self.assertFalse(any("Drive_README" in path.name for path in disk.iterdir()), "only a whole drive gets a list")
        browser.draw([])
        self.assertIn("Done. Renamed", frames[-1])
        self.assertIn(f"Nothing to rename in {renamed[0].name}", frames[-1])
        browser.uploads.items = []
        browser.organize_undo()
        self.assertIn("the last round, 2 changes: ", asked[-1])
        self.assertIn("->  Northstar 2024 Baycity footage", asked[-1])
        self.assertEqual(sorted(path.relative_to(disk) for path in disk.rglob("*")), before)
        self.assertEqual(browser.only[0], first.name)
        browser.back()
        self.assertEqual((browser.only, browser.trail), ((), [disk]))

    def chosen(self, disk, name):
        browser = self.browser()
        browser.keyboard, browser.trail = mock.Mock(), [disk]
        browser.yes_no = lambda title, more=(), **_extra: True
        self.d.screen = lambda lines: None
        browser.draw([])
        browser.cursor = [row[1].name for row in browser.listing()].index(name)
        browser.handle("key", "s", [])
        return browser

    def test_s_stays_with_what_was_chosen(self):
        self.rules()
        disk = self.event()
        event = "Northstar 2024 Baycity footage"
        for name in ("logo", "Shared_MultiEvent_PromotionalAssets"):
            (disk / name).mkdir()
        (disk / "logo" / "a.mp4").write_bytes(b"a")
        (disk / "Shared_MultiEvent_PromotionalAssets" / "DiskSpeedTestTemp1").write_bytes(b"x")
        browser = self.chosen(disk, "logo")
        waiting = self.queued(disk / "Shared_MultiEvent_PromotionalAssets", status="paused")
        browser.uploads.items = [waiting]
        browser.organize_apply()  # it would add files to an upload that was already approved
        self.assertIn("not finished", browser.note)
        self.assertTrue((disk / "logo" / "a.mp4").is_file())
        browser.uploads.items = []
        browser.organize_apply()  # it moves away, so nothing is left to plan
        self.assertEqual((browser.plan["changes"], browser.only[0]), ([], "logo"))
        self.assertIn("Done.", browser.result[0])
        browser.draw([])
        browser.organize_undo()
        self.assertTrue((disk / "logo" / "a.mp4").is_file() and not (disk / "logo").is_symlink())
        self.assertEqual([item["path"] for item in browser.plan["changes"]], ["logo"])
        browser.organize_apply()
        self.assertTrue((disk / "Shared_MultiEvent_PromotionalAssets/Shared_PromotionalAssets_Logos/a.mp4").is_file())
        browser = self.chosen(disk, event)
        self.assertEqual(browser.zippable(), [disk / event])
        browser.import_rules_file(self.file("rules.json", self.d.json.dumps(self.d.load_organize_rules()).encode()))
        self.assertEqual(browser.only[0], event)
        (disk / event / "day1").mkdir()
        self.assertEqual(self.chosen(disk / event, "day1").zippable(), [], "part of an event is not the event")

    def test_s_minds_only_its_own_clips(self):
        self.rules()
        disk = self.event()
        event = "Northstar 2024 Baycity footage"
        browser = self.chosen(disk, event)
        self.file("SSD/still copying/new.mov", b"n")
        browser.organize_apply()
        self.assertIn("Done.", browser.result[0])
        browser.organize_undo()
        browser = self.chosen(disk, event)
        self.file(f"SSD/{event}/new.mov", b"n")
        browser.organize_apply()
        self.assertIn("count changed", browser.note)
        self.assertTrue((disk / event).is_dir() and not (disk / event).is_symlink())

    def test_s_before_the_word_list_keeps_the_choice(self):
        disk = self.event()
        (disk / "Northstar 2023 Baycity footage").mkdir()
        browser = self.chosen(disk, "Northstar 2024 Baycity footage")
        self.assertIsNone(browser.plan)
        self.rules()
        browser.import_rules_file(self.file("rules.json", self.d.json.dumps(self.d.load_organize_rules()).encode()))
        self.assertEqual({item["path"].split("/")[0] for item in browser.plan["changes"]}, {"Northstar 2024 Baycity footage"})

    def test_s_asks_the_ai_when_the_rules_rename_nothing(self):
        self.rules()
        disk = self.event()
        (disk / "Papers" / "old").mkdir(parents=True)
        for name, planned in (("Papers", False), ("Northstar 2024 Baycity footage", True)):
            browser = self.browser()
            browser.trail, asked = [disk], []
            browser.sort_with_ai = lambda: asked.append(name)
            browser.draw([])
            browser.cursor = next(n for n, row in enumerate(browser.places()) if row[1].name == name)
            browser.handle("key", "s", [])
            self.assertEqual((browser.plan is not None, asked), (planned, [] if planned else [name]))

    def test_the_rename_plan_asks_at_the_bottom_and_only_a_yes_after_that_counts(self):
        self.rules()
        for how in ("early", "key", "click", "no"):
            disk, frames = self.event(), []
            old = disk / "Northstar 2024 Baycity footage"
            self.d.screen = lambda lines: frames.append(lines)
            browser = self.browser()
            browser.keyboard = mock.Mock()
            browser.keyboard.idle.return_value = True
            browser.trail = [disk]
            browser.use_disk(disk, only=old)
            if how == "early":
                browser.handle("key", "y", [])  # typed before the plan was drawn
                self.assertFalse(old.is_symlink())
            else:
                browser.draw([])
                row = frames[-1].index(self.d.ANSWERS) + 1
                self.assertIn("Rename 1 folder", frames[-1][row - 2])
                self.assertIn("Nothing has changed yet.", " ".join(frames[-1]))
                browser.handle(*(("click", f"2;{row}") if how == "click" else ("key", "n" if how == "no" else "y")), [])
                self.assertEqual(old.is_symlink(), how != "no", how)
                self.assertEqual(browser.plan is None, how == "no")
            shutil.rmtree(disk)

    def test_the_rename_question_is_on_screen_or_says_to_make_room(self):
        self.rules()
        disk, frames = self.event(), []
        self.d.screen = lambda lines: frames.append(lines)
        browser = self.browser()
        browser.keyboard = mock.Mock()
        browser.trail = [disk]
        browser.use_disk(disk, only=disk / "Northstar 2024 Baycity footage")
        for height in range(6, 30):
            with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((80, height))):
                browser.draw([])
            row = frames[-1].index(self.d.ANSWERS) + 1
            self.assertLessEqual(row, height)
            self.assertEqual(browser.plan_shown, not any("taller" in line for line in frames[-1]), height)
            self.assertEqual(browser.clicks[row][1][0], "answer")
        self.assertTrue(browser.plan_shown)

    def test_opening_the_sort_row_is_the_same_as_s(self):
        disk = self.event()
        browser = self.browser()
        browser.trail, asked = [disk], []
        browser.sort_with_ai = lambda: asked.append(1)
        browser.draw([])
        browser.handle("key", "\n", [])  # the first row, "Sort the folders inside"
        self.assertEqual(asked, [1])

    def test_a_filter_ends_when_a_folder_or_another_tab_is_opened(self):
        disk, frames = self.event(), []
        self.d.screen = lambda lines: frames.append("\n".join(lines))
        browser = self.browser()
        browser.uploads_open, browser.trail, browser.keyboard = True, [disk], mock.Mock()
        for leave in ("open", "tab", "esc"):
            browser.organizing, browser.trail, browser.cursor = True, [disk], 0
            browser.draw([])
            for key in ("/", "n", "o", "r", "\n"):
                browser.handle("key", key, [])
            browser.draw([])
            self.assertIn("Showing only names with: nor", frames[-1])
            browser.handle("key", {"open": "\n", "tab": "\t", "esc": "ESC"}[leave], [])
            self.assertEqual((browser.search, browser.bar), ("", ""), leave)
            self.assertEqual(len(browser.trail), 2 if leave == "open" else 1)
            if leave == "open":
                browser.draw([])
                self.assertIn("clip.MOV", frames[-1])

    def test_typing_a_slash_lists_the_commands(self):
        frames = []
        self.d.screen = lambda lines: frames.append(lines)
        browser = self.browser()
        browser.keyboard = mock.Mock()
        with mock.patch.object(self.d.shutil, "get_terminal_size", return_value=os.terminal_size((100, 30))):
            for key, there in (("/", len(self.d.COMMANDS)), ("p", 1)):
                browser.handle("key", key, [])
                browser.draw([])
                self.assertEqual(sum("  /" in row for row in frames[-1]), there)

    def test_the_names_list_can_be_answered_with_a_click(self):
        frames = []
        self.d.screen = lambda lines: frames.append(lines)
        browser = self.browser()
        for column, answer in ((2, "y"), (15, "n")):
            browser.keyboard = mock.Mock()
            browser.keyboard.next_action.side_effect = lambda: ("click", f"{column};{frames[-1].index(self.d.ANSWERS) + 1}")
            self.assertEqual(browser.read_list(["one", "two"]), answer)

    def test_an_edit_project_is_warned_about_even_beside_a_shortcut(self):
        browser, root, _added, frames = self.sending("y", "y")
        browser.handle("key", "a", [])
        browser.sorted["result"]["shortcuts"] = {"x"}
        with mock.patch.object(self.d.tidy, "edit_projects", return_value=["film"]):
            browser.draw([])
        self.assertIn("There are edit projects here", frames[-1])
        self.assertNotIn("keep working", frames[-1])

    def test_s_leaves_the_folders_inside_a_template_alone(self):
        self.rules()
        disk = self.event()
        self.file("SSD/Title template/inside/DiskSpeedTestTemp1", b"x")
        browser = self.chosen(disk, "Title template")
        self.assertIsNone(browser.plan)  # the rules rename nothing here, so it is the AI's turn
        browser.organize_highlighted()
        self.assertFalse([item for item in browser.plan["changes"] if "inside" in item["path"]])

    def test_undo_names_cannot_move_the_yes(self):
        self.rules()
        disk = self.event()
        (disk / "Northstar 2024 Baycity footage").rename(disk / "Northstar 2024\nBaycity footage")
        browser = self.chosen(disk, "Northstar 2024\nBaycity footage")
        browser.organize_apply()
        asked = []
        browser.yes_no = lambda title, more=(), **_extra: asked.extend(more)
        browser.organize_undo()
        self.assertGreater(len(asked), 1)
        self.assertNotIn("\n", "".join(asked))

    def test_s_on_other_rows(self):
        self.rules()
        disk = self.event()
        (disk / "zz clip.mov").write_bytes(b"x")
        browser = self.browser()
        browser.keyboard = mock.Mock()
        self.d.screen = lambda lines: None
        browser.trail, browser.cursor = [disk], 0
        browser.handle("key", "s", [])  # the top row is all of them
        self.assertEqual((browser.disk, browser.only), (disk, ()))
        browser.back()
        browser.cursor = 2
        browser.handle("key", "s", [])
        self.assertIn("That is a file", browser.note)
        self.assertIsNone(browser.plan)

    def test_s_notices_a_clash_with_a_folder_beside_it(self):
        self.rules()
        disk = self.event()
        twin = disk / "Northstar-2024-Baycity-footage"
        twin.mkdir()
        (twin / "b.MOV").write_bytes(b"b")
        plan = self.d.organize.build_plan(disk, self.d.load_organize_rules(), twin.name)
        self.assertEqual([(item["path"], item["action"]) for item in plan["changes"]], [(twin.name, "needs-decision")])

    def listed(self):
        browser, disk, frames = self.zipping()
        browser.back()
        browser.trail = [disk]
        return browser, disk, frames

    def test_the_list_shows_sizes(self):
        browser, disk, frames = self.listed()
        (next(disk.iterdir()) / "more.MOV").write_bytes(b"x" * 3000)
        (disk / "loose clip.mov").write_bytes(b"x" * 2048)
        (disk / "$100 footage").mkdir()
        os.mkfifo(disk / "pipe")
        browser.draw([])
        browser.measuring.join()
        browser.draw([])
        rows = {self.d.SGR.sub("", line).rstrip(): line for line in frames[-1].splitlines()}
        self.assertTrue(any("Northstar" in row and "3.0 KB" in row for row in rows))
        self.assertTrue(any("loose clip.mov" in row and "2.0 KB" in row for row in rows))
        self.assertTrue(any("$100 footage/" in row and "0 B" in row for row in rows))
        self.assertNotIn("pipe", frames[-1])
        ends = {len(row) for row in rows if row.endswith(("KB", " B"))}  # sizes line up
        self.assertEqual(len(ends), 1)

    def test_c_acts_on_the_row_that_was_drawn(self):
        browser, disk, _frames = self.listed()
        shown = next(disk.iterdir())
        browser.draw([])
        browser.handle("key", "DOWN", [])
        (disk / "A new folder").mkdir()  # now sorts above it
        browser.handle("key", "c", [])
        self.assertEqual([path.name for path in disk.glob("*.zip") if not path.name.startswith("._")], [f"{shown.name}.zip"])
        browser.draw([])
        browser.cursor = 1
        (disk / "A new folder").rmdir()
        browser.handle("key", "c", [])
        self.assertIn("no longer there", browser.note)

    def test_only_an_event_folder_itself_gets_a_zip(self):
        browser, disk, _frames = self.zipping()
        event = next(path for path in disk.iterdir() if path.is_dir())
        (event / "Day1").mkdir()
        browser.use_disk(event)
        self.assertEqual(browser.zippable(), [event])
        browser.use_disk(event / "Day1")
        self.assertEqual(browser.zippable(), [])
        browser.use_disk(disk)
        self.assertEqual(browser.zippable(), [event])
        self.d.rules_path().write_text("broken")
        self.assertEqual(browser.zippable(), [])

    def test_esc_twice_stops_a_zip_and_no_leaves_nothing(self):
        browser, disk, _frames = self.zipping(idle=lambda self, seconds: False)
        browser.organize_apply()
        real = self.d.compress.zip_folder

        def slow(folder, report, stopping):
            while not stopping():
                time.sleep(0.01)
            return real(folder, report, stopping)

        self.d.compress.zip_folder = slow
        self.addCleanup(setattr, self.d.compress, "zip_folder", real)
        browser.organize_zip()
        self.assertIn("stopped", browser.result[1])
        self.assertEqual(list(disk.glob("*.zip*")), [])
        browser.yes_no = lambda title, more=(), **_extra: False
        browser.organize_zip()
        self.assertIn("Nothing was compressed", browser.note)

    def test_folders_are_chosen_with_the_arrow_keys(self):
        self.rules()
        disk = self.event()
        self.d.connected_disks = lambda: [disk]
        self.d.screen = lambda lines: None
        real = Path.home
        self.d.Path.home = staticmethod(lambda: self.tmp / "nobody")
        self.addCleanup(setattr, self.d.Path, "home", real)
        browser = self.browser()
        browser.handle("key", "\n", [])  # into the drive
        self.assertEqual((browser.trail, browser.plan), ([disk], None))
        browser.handle("key", "DOWN", [])
        browser.handle("key", "RIGHT", [])  # into the folder inside it
        self.assertEqual(browser.trail[-1].parent, disk)
        browser.handle("key", "LEFT", [])
        self.assertEqual((browser.trail, browser.cursor), ([disk], 1))
        browser.handle("key", "UP", [])
        browser.handle("key", "\n", [])  # organize this folder
        self.assertEqual(browser.disk, disk)
        browser.handle("key", "ESC", [])
        self.assertEqual((browser.disk, browser.trail), (None, [disk]))

    def test_it_says_when_it_is_working_and_when_it_is_done(self):
        self.rules()
        disk = self.event()
        self.d.connected_disks = lambda: []
        frames = []
        self.d.screen = lambda lines: frames.append("\n".join(lines))
        browser = self.browser()
        browser.keyboard = type("Keys", (), {"discard_keys": lambda self: None})()
        browser.yes_no = lambda title, more=(), **_extra: True
        browser.use_disk(disk)
        for act, during, after in ((browser.organize_apply, "Renaming 1 folder", "Done. Renamed 1 folder"),
                                   (browser.organize_undo, "Putting the old names back", "Done. The old names are back")):
            frames.clear()
            act()
            self.assertIn(during, frames[0])
            browser.handle("key", "DOWN", [])  # a later key press must not wipe the result
            browser.draw([])
            self.assertIn(after, frames[-1])
            self.assertNotIn("Word list", frames[-1])

    def test_a_spelling_fix_is_shown_and_undo_says_when_there_is_more(self):
        self.rules()
        disk = self.event()
        self.d.connected_disks = lambda: []
        frames = []
        self.d.screen = lambda lines: frames.append("\n".join(lines))
        browser = self.browser()
        browser.keyboard = type("Keys", (), {"discard_keys": lambda self: None})()
        browser.yes_no = lambda title, more=(), **_extra: True
        browser.use_disk(disk)
        browser.organize_apply()
        (disk / "Nortshtar 2024 Baycity").mkdir()
        browser.use_disk(disk)
        browser.draw([])
        self.assertIn("Spelling: Nortshtar becomes Northstar", frames[-1])
        browser.organize_apply()
        browser.organize_undo()
        self.assertTrue((disk / "Nortshtar 2024 Baycity").is_dir())
        self.assertIn("Press Z again", browser.note)
        browser.organize_undo()
        self.assertEqual(browser.note, "")
        self.assertFalse((disk / "Northstar 2024 Baycity footage").is_symlink())

    def test_tab_goes_round_all_three_screens(self):
        browser, seen = self.browser(), []
        browser.organizing, browser.uploads_open = False, True
        for _ in range(3):
            browser.handle("key", "\t", [])
            seen.append((browser.ready, browser.organizing))
        self.assertEqual(seen, [(True, False), (False, True), (False, False)])

    def test_a_folder_is_chosen_in_finder(self):
        self.rules()
        disk = self.event()
        self.d.choose_in_finder = lambda folder_to_organize=False: [disk]
        browser = self.browser()
        browser.keyboard = type("Keys", (), {"discard_keys": lambda self: None})()
        browser.handle("key", "o", [])
        self.assertEqual(browser.disk, disk)
        self.assertTrue(any(item["action"] == "rename" for item in browser.plan["changes"]))

    def test_only_a_click_on_the_word_yes_confirms(self):
        self.d.screen = lambda lines: None
        for click, expected in (("40;4", False), ("7;4", False), ("2;4", True), ("2;3", False), ("2;1", False)):
            browser = self.browser()
            browser.keyboard = type("Keys", (), {
                "discard_keys": lambda self: None, "next_action": lambda self, c=click: ("click", c)})()
            self.assertEqual(browser.yes_no("Rename?"), expected, click)

    def test_the_whole_home_folder_is_not_planned(self):
        self.rules()
        browser = self.browser()
        browser.use_disk(Path.home())
        self.assertIsNone(browser.plan)

    def test_a_long_new_name_is_shown_in_full(self):
        self.rules()
        disk = self.tmp / "SSD"
        folder = disk / ("Northstar 2024 Baycity footage " + "x" * 80)
        folder.mkdir(parents=True)
        (folder / "clip.MOV").write_bytes(b"frame")
        os.environ["COLUMNS"], os.environ["LINES"] = "60", "40"
        self.addCleanup(os.environ.pop, "COLUMNS", None)
        self.addCleanup(os.environ.pop, "LINES", None)
        self.d.connected_disks = lambda: [disk]
        frames = []
        self.d.screen = frames.append
        browser = self.browser()
        browser.keyboard = mock.Mock()
        browser.use_disk(disk)
        browser.draw_organize([], 59, 40)
        shown = "".join(line.strip().removeprefix("->").strip() for line in frames[-1])
        self.assertIn("Northstar_2024_Baycity_Video_RawFootage", shown.replace("rename  ", ""))

    def test_clicking_a_drive_plans_and_rename_is_a_click(self):
        self.rules()
        disk = self.event()
        self.d.connected_disks = lambda: [disk]
        frames = []
        self.d.screen = lambda lines: frames.append(lines)

        class Keys:
            def discard_keys(self):
                pass

            def idle(self, seconds):
                return True

            def next_action(self):
                return "click", f"4;{len(frames[-1])}"  # the answers are the last row

        browser = self.d.Browser(None, "not signed in", Keys(), self.d.Uploads(None))
        browser.organizing = True
        browser.uploads_open = False
        browser.draw([])
        for words in ("SSD", "Sort the folders inside"):
            row = next(number for number, line in enumerate(frames[-1], 1) if words in line)
            browser.handle("click", f"4;{row}", [])
            browser.handle("click", f"4;{row}", [])
            browser.draw([])
        self.assertTrue(any(item["action"] == "rename" for item in browser.plan["changes"]))
        browser.draw([])
        row = next(number for number, line in enumerate(frames[-1], 1) if "Rename these folders" in line)
        browser.handle("click", f"2;{row}", [])
        self.assertTrue((disk / "Northstar_2024_Baycity_Video_RawFootage").is_dir())
        self.assertTrue((disk / "Northstar 2024 Baycity footage").is_symlink())

    def test_a_dropped_text_file_becomes_the_word_list(self):
        browser = self.browser()
        path = self.file("steps.txt", b"")
        path.write_text("Event: Northstar.\nLocation: Baycity.\nContentType: Video.\n")
        browser.handle("drop", str(path), [])
        saved = self.d.load_organize_rules()
        self.assertEqual(saved["events"], ["Northstar"])
        self.assertEqual(saved["locations"], ["Baycity"])

    def test_q_quits_organize_after_a_search_or_a_partial_drop(self):
        browser = self.browser()
        browser.search = "nope"
        browser.handle("piece", "hello", [])
        self.assertEqual(browser.typed, "")
        browser.handle("piece", "/not/there/yet", [])
        self.assertEqual(browser.typed, "/not/there/yet")
        self.assertFalse(browser.handle("key", "q", []))

    def test_escape_clears_a_partial_drop(self):
        browser = self.browser()
        browser.handle("piece", "/not/there/yet", [])
        browser.handle("key", "ESC", [])
        self.assertEqual(browser.typed, "")

    def test_a_bad_rules_file_stays_on_screen(self):
        self.d.APP_DIR.mkdir(parents=True, exist_ok=True)
        (self.d.rules_path()).write_text("[]")
        frames = []
        self.d.screen = lambda lines: frames.append(lines)
        self.browser().draw([])
        self.assertTrue(any("JSON object" in line for line in frames[-1]))

    def test_a_drive_is_not_renamed_before_the_word_list(self):
        disk = self.event()
        browser = self.browser()
        browser.handle("drop", str(disk), [])
        self.assertIsNone(browser.plan)
        self.assertTrue((disk / "Northstar 2024 Baycity footage").is_dir())


if __name__ == "__main__":
    unittest.main()
