"""Starts desktop.py the way the Mac app does, but against the pretend Drive and a settings folder of its own.

    python3 tests/desktop_child.py <address of the pretend Drive> <empty folder> [signed-in]
"""

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True
import desktop  # noqa: E402

d, base, tmp = desktop.d, sys.argv[1], Path(sys.argv[2]).resolve()
real = d.google_url
d.google_url = lambda url: url if url.startswith(base) else real(url)
d.API, d.UPLOAD = base + "/drive/v3", base + "/upload/drive/v3/files"
d.backoff = lambda _attempt: time.sleep(0.05)
d.APP_DIR = tmp / "app"
d.organize.UNDO_DIR = d.APP_DIR / "organize-undo"
desktop.arrange.RECORDS = d.APP_DIR / "moves"
d.tidy.SAVED = d.APP_DIR / "answers.json"
d.CONFIG_PATH, d.TOKEN_PATH, d.SESSION_PATH = (d.APP_DIR / name for name in ("config.json", "token.json", "sessions.json"))
d.keep_awake = lambda: None
d.auto_theme = lambda: "midnight"
d.connected_disks = lambda: [tmp / "SSD"]
d.my_folders = lambda: []
d.newer_version = lambda: ""
d.tidy.kept = lambda _name: ""  # never this Mac's own keychain
d.tidy.keep = lambda _name, _text: True
d.revoke = lambda _token: None
call = d.Auth.call
d.Auth.call = lambda self, url, *a, **k: (
    (200, {}, b'{"user":{"emailAddress":"t@example.com"}}') if "/about" in url else call(self, url, *a, **k))


def stand_in(text: str) -> tuple:
    """Answers like Drive Tunnel AI, and writes down what it was sent."""
    with (tmp / "sent.txt").open("a") as sent:
        sent.write(text + "\n")
    numbers = [line.split()[0] for line in text.splitlines() if line[:1].isdigit()]
    return "Papers: " + ", ".join(numbers), 100, 10


d.tidy.finish.__defaults__ = (stand_in, *d.tidy.finish.__defaults__[1:])
os.environ["AWS_BEARER_TOKEN_BEDROCK"] = "made-up-for-tests"
if "signed-in" in sys.argv:
    d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": False})
    d.save_json(d.TOKEN_PATH, {"refresh_token": "r", "access_token": "a", "expiry": time.time() + 9999})
if os.environ.get("RULES"):
    d.save_organize_rules(json.loads(os.environ["RULES"]))
desktop.main()
