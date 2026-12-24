import contextlib
import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import drive_tunnel as d  # noqa: E402
import sealed  # noqa: E402

SPEC = importlib.util.spec_from_file_location("master", Path(__file__).resolve().parents[1] / "installer/master.py")
master = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(master)

DETAILS = {"client_id": "made-up-id", "client_secret": "made-up-secret", "ergo_key": "ABSK" + "x" * 60}


class Sealed(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.keychain, self.said = {}, []
        self.codes = [sealed.new_code() for _ in range(3)]
        for what, name, value in (
                (sealed, "ROUNDS", 10), (sealed, "FILE", self.tmp / "sealed.json"), (d, "APP_DIR", self.tmp / "app"),
                (d, "CONFIG_PATH", self.tmp / "app/config.json"), (d, "TOKEN_PATH", self.tmp / "app/token.json"),
                (d, "SESSION_PATH", self.tmp / "app/sessions.json"), (master, "CODES", self.tmp / "codes.txt"),
                (d.tidy, "kept", lambda name: self.keychain.get(name, "")),
                (d.tidy, "keep", lambda name, value: self.keychain.update({name: value}) or True),
                (d, "eprint", lambda text="", end="": self.said.append(text))):
            patch = mock.patch.object(what, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("AWS_BEARER_TOKEN_BEDROCK", None)

    def install(self, details=None, codes=None):
        sealed.FILE.write_text(sealed.seal(details or DETAILS, codes or self.codes))

    def test_each_code_opens_it_however_it_is_typed(self):
        text = sealed.seal(DETAILS, self.codes)
        for code in self.codes:
            for typed in (code, code.lower(), code.replace("-", ""), f"  {code.replace('-', ' ')}\n",
                          code.replace("0", "O").replace("1", "l")):
                self.assertEqual(sealed.open_with(text, typed), DETAILS)

    def test_nothing_in_the_file_can_be_read_without_a_code(self):
        text = sealed.seal(DETAILS, self.codes)
        for value in (*DETAILS, *DETAILS.values(), *self.codes):
            self.assertNotIn(value, text)
        self.assertNotEqual(text, sealed.seal(DETAILS, self.codes))

    def test_wrong_codes_and_changed_files_open_nothing(self):
        text = sealed.seal(DETAILS, self.codes)
        changed = json.loads(text)
        changed["details"] = ("0" if changed["details"][0] != "0" else "1") + changed["details"][1:]
        for bundle, code in ((text, sealed.new_code()), (text, ""), (text, "hello"), (text, self.codes[0][:-1]),
                             (json.dumps(changed), self.codes[0]), ("", self.codes[0]), ("[]", self.codes[0]), ("{}", self.codes[0])):
            with self.assertRaises(sealed.WrongCode):
                sealed.open_with(bundle, code)

    def test_step_one_takes_the_code_and_saves_everything(self):
        self.install()
        d.save_json(d.CONFIG_PATH, {"account": "a@x.test"})
        with mock.patch("builtins.input", side_effect=["", "hello", sealed.new_code(), self.codes[1].lower()]):
            self.assertTrue(d.first_time())
        said = " ".join(self.said)
        self.assertEqual(said.count("doesn't open Drive Tunnel"), 2)
        self.assertIn("This Mac is unlocked", said)
        config = d.load_config()
        self.assertEqual((config["account"], config["client_id"], config["client_secret"]), ("a@x.test", "made-up-id", "made-up-secret"))
        self.assertEqual(d.tidy.read_key(), DETAILS["ergo_key"])
        self.assertNotIn(DETAILS["ergo_key"], d.CONFIG_PATH.read_text())
        self.assertNotIn(self.codes[1], d.CONFIG_PATH.read_text() + said)

    def test_the_code_can_be_skipped_and_a_connection_file_still_works(self):
        self.install()
        with mock.patch("builtins.input", side_effect=["skip"]):
            self.assertFalse(d.first_time())
        path = self.tmp / "client.json"
        path.write_text('{"installed": {"client_id": "c", "client_secret": "s"}}')
        with mock.patch("builtins.input", side_effect=[str(path)]):
            self.assertTrue(d.first_time())
        self.assertEqual(d.load_config()["client_id"], "c")

    def test_an_update_brings_new_keys_without_asking(self):
        self.install()
        self.assertEqual(d.unlock(self.codes[0]), "")
        d.save_json(d.CONFIG_PATH, {**d.load_config(), "account": "a@x.test"})
        newer = {"client_id": "id-2", "client_secret": "secret-2", "ergo_key": "ABSK" + "y" * 60}
        self.install(newer)
        d.renew()
        self.assertEqual((d.load_config()["client_id"], d.load_config()["account"]), ("id-2", "a@x.test"))
        self.assertEqual(d.tidy.read_key(), newer["ergo_key"])
        with mock.patch.object(d, "unlock", side_effect=AssertionError("opened again for nothing")):
            d.renew()

    def test_a_stopped_code_gets_nothing_new_and_loses_nothing(self):
        self.install()
        d.unlock(self.codes[0])
        before, keys = d.load_config(), dict(self.keychain)
        self.install({**DETAILS, "client_id": "id-2"}, self.codes[1:])
        d.renew()
        self.assertEqual((d.load_config(), self.keychain), (before, keys))

    def test_a_mac_set_up_by_hand_is_left_alone(self):
        d.save_json(d.CONFIG_PATH, {"client_id": "mine", "client_secret": "mine"})
        self.install()
        self.keychain[d.CODE_NAME] = self.codes[0]
        d.renew()
        self.assertEqual(d.load_config(), {"client_id": "mine", "client_secret": "mine"})

    def test_a_key_that_cannot_be_kept_changes_nothing(self):
        self.install()
        d.save_json(d.CONFIG_PATH, {"client_id": "mine", "client_secret": "mine"})
        with mock.patch.object(d.tidy, "keep", lambda name, value: False):
            self.assertIn("could not be saved", d.unlock(self.codes[0]))
        self.assertEqual(d.load_config()["client_id"], "mine")

    def test_the_master_mac_makes_ten_codes_once_and_locks_its_own_keys(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            master.make_codes()
            made = master.CODES.read_text()
            with self.assertRaises(SystemExit):
                master.make_codes()
            self.assertEqual(master.CODES.read_text(), made)
            d.save_json(d.CONFIG_PATH, {"client_id": "made-up-id", "client_secret": "made-up-secret"})
            self.keychain["bedrock-trial"] = DETAILS["ergo_key"]
            master.seal(sealed.FILE)
        codes = master.read_codes()
        self.assertEqual((len(codes), len(set(codes))), (10, 10))
        self.assertEqual(master.CODES.stat().st_mode & 0o777, 0o600)
        self.assertEqual(sealed.open_with(sealed.bundle(), codes[9]), DETAILS)
        for secret in (*codes, *DETAILS.values()):
            self.assertNotIn(secret, out.getvalue())

    def test_a_damaged_codes_list_is_not_used(self):
        good = self.codes[0]
        for text in ("", "nothing here", f"{good}\n{good}"):
            master.CODES.write_text(text)
            with self.assertRaises(SystemExit):
                master.read_codes()


if __name__ == "__main__":
    unittest.main()
