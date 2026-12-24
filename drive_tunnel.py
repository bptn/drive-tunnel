#!/usr/bin/env python3
"""Stream files from a disk straight into one chosen Google Drive folder.

Bytes are read from the path you give, including an external SSD, and streamed to
Google over one connection per file. The internal disk is not used as a staging
copy.
"""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import contextlib
import functools
import hashlib
import http.client
import json
import mimetypes
import os
import platform
import queue
import random
import re
import secrets
import select
import shlex
import shutil
import subprocess
import sys
import unicodedata
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from pathlib import Path

VERSION = "3.1.1"


def typed_command(link: str = "/usr/local/bin/drive-tunnel") -> str:
    """What to type in Terminal. Another program may already have had the short name, so then it is the full path."""
    if not os.environ.get("DRIVE_TUNNEL_APP"):
        return "python3 drive_tunnel.py"
    mine = os.path.join(os.path.dirname(os.path.realpath(__file__)), "drive-tunnel")
    return "drive-tunnel" if os.path.realpath(link) == mine else shlex.quote(mine)


COMMAND = typed_command()
RELEASES = "https://github.com/bptn/drive-tunnel/releases/latest"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
BLOCK = 4 * 1024 * 1024  # size of one disk read
READ_AHEAD = 4  # blocks buffered per upload, so the disk and the network overlap
DEFAULT_JOBS = 4  # files uploaded at once by sync
MAX_JOBS = 16
FOLDER_JOBS = 8  # folders looked up or created in Drive at once
MAX_ATTEMPTS = 8
FOLDER_MIME = "application/vnd.google-apps.folder"
DAILY_LIMIT = 750 * 10**9  # Google's upload cap per user per 24 hours
ALLOWED_HOSTS = {"accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"}

if sys.platform == "darwin":
    APP_DIR = Path.home() / "Library" / "Application Support" / "drive-tunnel"
else:
    APP_DIR = Path.home() / ".config" / "drive-tunnel"
CONFIG_PATH = APP_DIR / "config.json"
TOKEN_PATH = APP_DIR / "token.json"
SESSION_PATH = APP_DIR / "sessions.json"

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import arrange  # noqa: E402  moving files into the layout a preview showed, and back
import compress  # noqa: E402  one checked zip per event folder
import organize  # noqa: E402  the folder planner, used by the Organize screen
import sealed  # noqa: E402  the company's connection and key, locked inside a private installer
import themes  # noqa: E402  semantic theme registry and truecolor terminal rendering
import tidy  # noqa: E402  a clearer layout for any folder: Python first, then Amazon Ergo


STATE_LOCK = threading.RLock()  # token.json and sessions.json
PRINT_LOCK = threading.Lock()
STOP = threading.Event()
LOCAL = threading.local()


def eprint(message: str = "", end: str = "\n") -> None:
    with PRINT_LOCK:
        print(message, file=sys.stderr, end=end, flush=True)


SINK = None  # the queue, while the full-screen view is open
SENT: dict = {"pending": 0, "saved": 0.0}


COUNT_COLORS = {"uploading": "primary", "done": "verified", "failed": "error", "paused": "attention",
                "waiting": "textMuted", "to review": "attention"}

THEMES = themes.PICKER
THEME_NAMES = themes.PICKER_IDS
CLI_THEME: list = []  # what Auto means outside the full-screen view, asked once per command
CLI_THEME_LOCK = threading.Lock()


def auto_theme() -> str:
    return themes.auto_theme()


def active_theme_id() -> str:
    browser = getattr(LOCAL, "browser", None)
    if browser is not None:
        return browser.shown_theme()
    cfg = load_config()
    saved = themes.resolve_saved(cfg.get("theme"))
    if saved != "auto":
        return saved
    with CLI_THEME_LOCK:  # a command can print thousands of lines, from several threads
        if not CLI_THEME:
            CLI_THEME.append(auto_theme())
        return CLI_THEME[0]


themes.set_theme_resolver(active_theme_id)


def current_theme() -> themes.ThemeTokens:
    return themes.current_theme()


def paint(text: str, color: str, bg: str = "bg", *, bold: bool = False, underline: bool = False) -> str:
    """Color a piece of a line using the active theme tokens. No color when NO_COLOR is set."""
    if not color or not text or themes.no_color():
        return text
    return themes.style(text, color, bg, current_theme(), themes.is_truecolor(), bold=bold, underline=underline)


def badge(text: str, color: str, *, bold: bool = False, bg: str | None = None) -> str:
    """A word on a semantic badge background from the active theme."""
    return themes.badge(text, color, current_theme(), themes.is_truecolor(), bold=bold, bg_role=bg)


def tone(text: str, color: str, stream=None) -> str:
    """Color for typed commands: none when the output goes to a file or another program."""
    return paint(text, color) if (stream or sys.stderr).isatty() else text


class Toned(str):
    """A message that remembers its color until it is drawn."""

    def __new__(cls, text: str, color: str):
        message = super().__new__(cls, text)
        message.color = color
        return message


def painted(message: str, width: int) -> list:
    """Wrap a message and give every row its color."""
    return [paint(row, getattr(message, "color", "")) for row in wrap(message, max(20, width))]


def paint_counts(text: str) -> str:
    return re.sub(r"\d+ (uploading|waiting|paused|done|failed|to review)",
                  lambda found: paint(found.group(0), COUNT_COLORS[found.group(1)]), text)


def say(message: str, color: str = "") -> None:
    """A whole line that does not collide with the progress line."""
    if SINK:
        SINK.message = message
        return
    eprint(("\r\033[K" if sys.stderr.isatty() else "") + tone(message, color))


def show_progress(text: str) -> None:
    if SINK:
        SINK.progress = text
        return
    eprint(f"\r\033[K{text}", end="")


def usage_path() -> Path:
    """Google's daily limit is per user, so each account has its own count."""
    account = load_json(APP_DIR / "config.json", {}).get("account")
    name = f"usage-{hashlib.sha256(account.encode()).hexdigest()[:12]}.json" if account else "usage.json"
    return APP_DIR / name


def usage_buckets() -> dict:
    """Bytes this tool sent in the last 24 hours, by minute."""
    cutoff = time.time() - 86400
    saved = load_json(usage_path(), {})
    return {minute: sent for minute, sent in saved.items() if int(minute) * 60 > cutoff}


OTHER_SENT: dict = {}  # the same count from this account's other computers, as last seen


def all_buckets() -> dict:
    """Google's limit is for the account, whichever computer sent it."""
    cutoff = time.time() - 86400
    with STATE_LOCK:
        total = usage_buckets()
        for minute, sent in OTHER_SENT.items():
            if int(minute) * 60 > cutoff:
                total[minute] = total.get(minute, 0) + sent
    return total


def record_sent(count: int, flush: bool = False) -> None:
    with STATE_LOCK:
        SENT["pending"] += count
        if not SENT["pending"] or not (flush or time.time() - SENT["saved"] > 5):
            return
        buckets = usage_buckets()
        minute = str(int(time.time() // 60))
        buckets[minute] = buckets.get(minute, 0) + SENT["pending"]
        save_json(usage_path(), buckets)
        SENT["pending"], SENT["saved"] = 0, time.time()


def sent_last_day() -> int:
    with STATE_LOCK:
        return sum(all_buckets().values()) + SENT["pending"]


def room_at(size: int) -> float:
    """When a file of this size fits under the daily limit. 0 means now."""
    buckets = all_buckets()
    used = sum(buckets.values()) + SENT["pending"]
    freed_at = 0.0
    # Google lets one oversized file through when nothing else has been sent.
    for minute in sorted(buckets, key=int):
        if used + size <= DAILY_LIMIT or used == 0:
            break
        used -= buckets[minute]
        freed_at = int(minute) * 60 + 86400
    return freed_at


def connection(url: str, timeout: int) -> tuple[http.client.HTTPConnection, str]:
    """One kept-alive connection per thread and host."""
    parts = urllib.parse.urlsplit(google_url(url))
    pool = getattr(LOCAL, "pool", None)
    if pool is None:
        pool = LOCAL.pool = {}
    key = (parts.scheme, parts.netloc)
    conn = pool.get(key)
    if conn is None:
        # google_url only lets https through. Plain http exists for the selftest.
        cls = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        proxy = urllib.request.getproxies().get(parts.scheme)
        if proxy and not urllib.request.proxy_bypass(parts.hostname):
            via = urllib.parse.urlsplit(proxy if "//" in proxy else f"//{proxy}")
            conn = cls(via.hostname, via.port, timeout=timeout)
            auth = {}
            if via.username:
                pair = f"{urllib.parse.unquote(via.username)}:{urllib.parse.unquote(via.password or '')}"
                auth["Proxy-Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
            conn.set_tunnel(parts.hostname, parts.port, headers=auth)
        else:
            conn = cls(parts.netloc, timeout=timeout)
        pool[key] = conn
    conn.timeout = timeout
    if conn.sock:
        conn.sock.settimeout(timeout)
    target = parts.path or "/"
    return conn, f"{target}?{parts.query}" if parts.query else target


def drop_connections() -> None:
    for conn in getattr(LOCAL, "pool", {}).values():
        conn.close()


def read_response(response) -> tuple[int, dict, bytes]:
    headers = {key.lower(): value for key, value in response.getheaders()}
    return response.status, headers, response.read()


def request(url: str, method: str, data: bytes | None, headers: dict, retry: bool, timeout: int = 120):
    """One HTTP exchange. Redirects are not followed, so 308 reaches the caller."""
    attempts = 4 if retry else 1
    for attempt in range(1, attempts + 1):
        conn, target = connection(url, timeout)
        if not retry:
            conn.close()  # never send a one-shot request down a stale socket
        try:
            conn.request(method, target, body=data, headers=headers)
            return read_response(conn.getresponse())
        except (OSError, http.client.HTTPException):
            conn.close()
            if attempt == attempts:
                raise
            time.sleep(2 ** (attempt - 1))


def rate_limited(status: int, payload: bytes) -> bool:
    return status == 429 or (status == 403 and b"ratelimitexceeded" in payload.lower())


def backoff(attempt: int) -> None:
    STOP.wait(min(60, 2**attempt) + random.random())


def human(n: float) -> str:
    """Sizes the way Finder and Google Drive show them: 1 KB is 1,000 bytes."""
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1000 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1000
    return f"{n:.0f} B"


def speed(rate: float) -> str:
    """Bytes per second as MB/s, the unit on the upload row."""
    mb = rate / 1e6
    places = 1 if mb < 10 else 0
    return f"{mb:.{places}f} MB/s"


def eta(seconds: float) -> str:
    if seconds < 0 or seconds == float("inf"):
        return "unknown"
    seconds = int(seconds)
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def q_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def scrub(text: str) -> str:
    return re.sub(r"upload_id=[^&\s\"']+", "upload_id=REDACTED", text)


def google_url(url: str) -> str:
    parts = urllib.parse.urlparse(url)
    host = (parts.hostname or "").lower()
    allowed = host in ALLOWED_HOSTS or host.endswith(".googleapis.com")
    if parts.scheme != "https" or not allowed:
        raise SystemExit("Stopped for your safety: this isn't a secure Google address.")
    return url


def load_json(path: Path, default):
    try:
        with path.open() as handle:
            return json.load(handle)
    except FileNotFoundError:
        return default


def save_json(path: Path, data) -> None:
    secure_dir()
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w") as handle:
        json.dump(data, handle, indent=2)
        handle.write("\n")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


def secure_dir() -> None:
    APP_DIR.mkdir(parents=True, exist_ok=True)
    os.chmod(APP_DIR, 0o700)
    for path in (CONFIG_PATH, TOKEN_PATH, SESSION_PATH):
        if path.exists():
            os.chmod(path, 0o600)
    mode = APP_DIR.stat().st_mode & 0o777
    if mode & 0o077:
        raise SystemExit(f"Other people who use this computer can open {APP_DIR}. Make that folder private before you sign in.")


NOT_THE_FILE = 'That isn\'t the connection file. Look for a name that starts with "client_secret", then drag it in.'


def contact() -> str:
    """Who to ask for help. The installer can carry a name; this public code does not."""
    try:
        text = Path(__file__).with_name("contact.txt").read_text().strip()
    except (OSError, UnicodeError):
        text = ""
    return printable(text)[:120] or "the person who manages Drive Tunnel"


def client_from_file(path: Path) -> dict:
    try:
        if not path.is_file() or path.stat().st_size > 100_000:  # a video dropped by mistake
            raise ValueError
        raw = json.loads(path.read_text())
        block = raw.get("installed") or raw  # a "web" client can't sign in from a computer
        client = {key: block[key] for key in ("client_id", "client_secret")}
        if not all(isinstance(value, str) and value.strip() for value in client.values()):
            raise ValueError
        return client
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise SystemExit(NOT_THE_FILE) from exc


def connect(path: Path) -> None:
    """Remember the company's connection file. The file itself is not needed again."""
    client = client_from_file(path)
    with STATE_LOCK:
        save_json(CONFIG_PATH, {**load_config(), **client})


CODE_NAME = "Drive Tunnel unlock code"  # in the Mac's keychain, so an update can open what it brings
WRONG_CODE = "That code doesn't open Drive Tunnel. Check it and try again. It has four groups of five."


def unlock(code: str) -> str:
    """Open what came locked inside the installer, and keep it on this Mac. Returns what is wrong, or ""."""
    text = sealed.bundle()
    try:
        details = sealed.open_with(text, code)
        client = {key: details[key] for key in ("client_id", "client_secret")}
        mine = load_config().get("sealed")
        if isinstance(mine, int) and sealed.made(text) < mine:  # its keys may have been replaced since
            return f"This Mac already has newer keys than this installer. Ask {contact()} for the newest one."
        if not tidy.keep(CODE_NAME, sealed.plain_code(code)):  # first: without it, updates could not renew anything
            return "The code could not be saved in this Mac's keychain. Try again."
        tidy.save_key(details["ergo_key"])
    except (sealed.WrongCode, KeyError):
        return WRONG_CODE
    except tidy.Trouble as trouble:
        return str(trouble)
    with STATE_LOCK:
        save_json(CONFIG_PATH, {**load_config(), **client, "sealed": sealed.made(text)})
    return ""


def renew() -> None:
    """After an update: open a newer locked file with the code this Mac was given, without asking."""
    text, mine = sealed.bundle(), load_config().get("sealed")
    if not text or not isinstance(mine, int) or sealed.made(text) <= mine:  # an older installer brings back no old keys
        return
    code = tidy.kept(CODE_NAME)
    if not code:
        return
    try:
        lock = only_window()
    except SystemExit:  # open in another window, which is using the settings: next time
        return
    try:
        unlock(code)  # a code that was stopped changes nothing here
    finally:
        lock.close()


def sharing() -> bool | None:
    """Whether this person said yes to keeping their uploads list in their My Drive. None: not asked yet."""
    return load_config().get("share_list")


def set_sharing(yes: bool) -> None:
    with STATE_LOCK:
        save_json(CONFIG_PATH, {**load_config(), "share_list": yes})


AI_QUESTION = ("Sort folders with Drive Tunnel AI on this Mac?", (
    "Drive Tunnel AI (powered by Amazon) suggests a clear layout. It gets file and folder names, "
    "and nothing that is inside your files. Names that look private stay on this Mac, but some may be "
    "missed, so you can check the list each time.", "",
    "Amazon says it doesn't keep the names or train on them.", "",
    "Only turn this on if your company allows it."))


def ergo_allowed() -> bool:
    """Whether someone turned on sorting with Ergo on this Mac. File and folder names go to Amazon only after that."""
    return load_config().get("ergo") is True


def set_ergo(yes: bool) -> None:
    with STATE_LOCK:
        save_json(CONFIG_PATH, {**load_config(), "ergo": yes})


def load_config() -> dict:
    return load_json(CONFIG_PATH, {})


def load_client() -> dict:
    config = load_config()
    if "client_id" in config and "client_secret" in config:
        return config
    raise SystemExit(
        f"Drive Tunnel isn't connected to Google yet. In your work account, create a Desktop OAuth client, then run:\n  {COMMAND} auth --client ~/Downloads/client_secret.json\nFor step-by-step help, see docs/setup.md."
    )


def saved_destination() -> dict:
    dest = load_config().get("destination") or {}
    if not dest.get("folder_id") or not dest.get("drive_name"):
        raise SystemExit(f"You haven't chosen an upload folder yet. To choose one, run: {COMMAND} dest")
    return dest


def remember_destination(dest: dict) -> None:
    with STATE_LOCK:  # client_id and client_secret stay in the same file. Keep them.
        save_json(CONFIG_PATH, {**load_config(), "destination": dest})


def forget_work() -> None:
    """Remove the queue, saved folder and half-finished uploads. The daily count stays."""
    for path in (APP_DIR / "queue.json", APP_DIR / "cleared.json", SESSION_PATH):
        path.unlink(missing_ok=True)
    with STATE_LOCK:
        config = load_config()
        kept = {key: value for key, value in config.items() if key not in ("destination", "share_list")}
        if kept != config:
            save_json(CONFIG_PATH, kept)


@functools.lru_cache(maxsize=1)
def system_disks(_volumes: tuple) -> set:
    """Disks macOS keeps out of the Finder, such as Recovery. Looked up again when a disk comes or goes."""
    if sys.platform != "darwin":
        return set()
    try:
        listed = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    return {found.group(1) for line in listed.splitlines()
            if (found := re.match(r".+? on (/Volumes/.+) \(([^()]*)\)$", line)) and "nobrowse" in found.group(2).split(", ")}


def connected_disks() -> list:
    """External volumes. The internal disk is not offered as a click."""
    volumes = Path("/Volumes")
    if not volumes.is_dir():
        return []
    found, names = [], sorted(volumes.iterdir())
    hidden = system_disks(tuple(map(str, names)))
    for path in names:
        if path.name.startswith(".") or path.name == "Macintosh HD" or str(path) in hidden:
            continue
        try:
            if path.is_dir() and not path.is_symlink():
                found.append(path)
        except OSError:
            continue
    return found


def my_folders() -> list:
    return [path for name in ("Desktop", "Documents", "Downloads") if (path := Path.home() / name).is_dir()]


def inside(here: Path) -> tuple:
    """(folders, files) to show for a folder on this Mac. Raises OSError when it can't be opened."""
    seen = sorted((path for path in here.iterdir()
                   if not path.name.startswith(".") and path.name.lower() not in organize.SYSTEM_DIRS
                   and not path.is_symlink()), key=lambda path: path.name.casefold())
    return [path for path in seen if path.is_dir()], [path for path in seen if path.is_file()]


def rules_path() -> Path:
    return APP_DIR / "organize_rules.json"


def load_organize_rules():
    path = rules_path()
    if not path.is_file():
        return None
    return organize.load_rules(path)


def save_organize_rules(rules: dict) -> None:
    APP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = rules_path()
    path.write_text(json.dumps(rules, indent=2) + "\n")
    os.chmod(path, 0o600)


def use_account(email: str) -> None:
    """Note who is signed in. A different person starts with nothing from the last one."""
    before = load_config().get("account")
    if before == email:
        return
    carried = usage_path()
    if before:
        forget_work()
    with STATE_LOCK:
        save_json(CONFIG_PATH, {**load_config(), "account": email})
    if not before and carried.exists():  # counted before accounts were tracked
        carried.replace(usage_path())


def signed_in_email(auth) -> str:
    status, _headers, payload = auth.call(f"{API}/about?fields=user")
    if status != 200:
        raise SystemExit(explain_google_error(status, payload))
    email = json.loads(payload.decode()).get("user", {}).get("emailAddress")
    if not email:
        raise SystemExit("Couldn't tell which Google account you're using. Try signing in again.")
    return email


class SignInEnded(SystemExit):
    """Google no longer accepts the saved sign-in. Only signing in again helps."""


class Auth:
    def __init__(self):
        secure_dir()
        self.client = load_client()
        self.token = load_json(TOKEN_PATH, {})
        self.trial = False  # True while finding out whose sign-in this is: it is not this computer's yet
        self.renewing = threading.Lock()  # not STATE_LOCK: the screen must not wait for Google

    def access_token(self, timeout: int = 120, patient: bool = True) -> str:
        token = self.token
        if token.get("access_token") and time.time() < token.get("expiry", 0) - 60:
            return token["access_token"]
        if not self.renewing.acquire(timeout=-1 if patient else timeout):
            raise SystemExit("Still renewing your sign-in. Try again in a moment.")
        try:
            return self._access_token(timeout, patient)
        finally:
            self.renewing.release()

    def _access_token(self, timeout: int, patient: bool) -> str:
        token = self.token  # signing in as someone else replaces it
        if token.get("access_token") and time.time() < token.get("expiry", 0) - 60:
            return token["access_token"]
        if not token.get("refresh_token"):
            raise SystemExit(f"You're not signed in. To sign in, run: {COMMAND} auth")
        status, _headers, payload = post_form(
            TOKEN_URL,
            {
                "client_id": self.client["client_id"],
                "client_secret": self.client["client_secret"],
                "refresh_token": token["refresh_token"],
                "grant_type": "refresh_token",
            },
            patient,
            timeout,
        )
        data = json.loads(payload.decode() or "{}")
        if status in (400, 401):
            raise SignInEnded("Google ended your sign-in. Close Drive Tunnel and open it again to sign back in.")
        if status != 200:
            raise SystemExit(f"Google couldn't renew your sign-in just now ({status}). Try again in a few minutes.")
        with STATE_LOCK:
            token["access_token"] = data["access_token"]
            token["expiry"] = time.time() + int(data.get("expires_in", 3600))
            if token is self.token and not self.trial:
                save_json(TOKEN_PATH, token)
        return token["access_token"]

    def call(
        self,
        url: str,
        method: str = "GET",
        body: dict | None = None,
        headers: dict | None = None,
        retry: bool | None = None,
        timeout: int = 120,
        patient: bool = True,
    ):
        """`patient=False` is one try: for work that can wait until next time."""
        google_url(url)
        if retry is None:
            retry = method == "GET"
        attempt = 0
        refreshed = False
        while True:
            token = self.access_token(timeout, patient)
            status, response_headers, payload = api_request(token, url, method, body, headers, retry, timeout)
            if status == 401 and not refreshed:
                refreshed = True
                with STATE_LOCK:
                    if self.token.get("access_token") == token:
                        self.token["expiry"] = 0
                continue
            transient = rate_limited(status, payload) or (retry and status in (500, 502, 503, 504))
            if transient and patient and attempt < MAX_ATTEMPTS and not STOP.is_set():
                attempt += 1
                backoff(attempt)
                if not STOP.is_set():
                    continue
            return status, response_headers, payload


def post_form(url: str, fields: dict, retry: bool = True, timeout: int = 120):
    data = urllib.parse.urlencode(fields).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        return request(url, "POST", data, headers, retry, timeout)
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(f"Can't reach Google. Check your internet connection. Details: {exc}") from exc


def api_request(
    token: str,
    url: str,
    method: str = "GET",
    body: dict | None = None,
    headers: dict | None = None,
    retry: bool = False,
    timeout: int = 120,
):
    data = None if body is None else json.dumps(body).encode()
    req_headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        req_headers["Content-Type"] = "application/json; charset=UTF-8"
    if headers:
        req_headers.update(headers)
    try:
        return request(url, method, data, req_headers, retry, timeout)
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(f"Can't reach Google. Check your internet connection. Details: {exc}") from exc


def explain_google_error(status: int, payload: bytes) -> str:
    text = scrub(payload.decode(errors="replace"))
    try:
        message = json.loads(text)["error"]["message"]
    except (json.JSONDecodeError, KeyError, TypeError):
        message = text[:500]
    lower = message.lower()
    if rate_limited(status, payload) or ("750" in lower and "limit" in lower):
        return (
            f"Google is limiting this account ({message.strip().rstrip('.')}). You may have uploaded 750 GB in the past 24 hours, the most Google allows across all your drives. Try again later."
        )
    if "storagequotaexceeded" in lower:
        return f"{message}\nThis shared drive is full. Free up some space in it, then try again."
    return f"Google reported a problem ({status}): {message}"


def paged_files(auth: Auth, query: str) -> list:
    files = []
    page = ""
    while True:
        params = {
            "q": query,
            "fields": "nextPageToken, files(id, name, size, mimeType, md5Checksum)",
            "pageSize": "1000",
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
            "corpora": "allDrives",
            "spaces": "drive",
            "orderBy": "name",
        }
        if page:
            params["pageToken"] = page
        url = f"{API}/files?{urllib.parse.urlencode(params)}"
        status, _headers, payload = auth.call(url)
        if status != 200:
            raise GoogleError(status, payload)
        data = json.loads(payload.decode() or "{}")
        files.extend(data.get("files", []))
        page = data.get("nextPageToken") or ""
        if not page:
            return files


def list_drives(auth: Auth) -> list:
    drives = []
    page = ""
    while True:
        params = {"pageSize": "100"}
        if page:
            params["pageToken"] = page
        url = f"{API}/drives?{urllib.parse.urlencode(params)}"
        status, _headers, payload = auth.call(url)
        if status != 200:
            raise SystemExit(explain_google_error(status, payload))
        data = json.loads(payload.decode() or "{}")
        drives.extend(data.get("drives", []))
        page = data.get("nextPageToken") or ""
        if not page:
            return drives


# Drive's own name for the top of the signed-in person's My Drive.
MY_DRIVE = {"id": "root", "name": "My Drive"}


def places(auth: Auth) -> list:
    """Everywhere you can upload to: your own My Drive first, then the shared drives."""
    shared = list_drives(auth)
    for drive in shared:  # a team can give a shared drive the same name
        if drive["name"].strip().casefold() == MY_DRIVE["name"].casefold():
            drive["name"] += " (shared drive)"
    return [dict(MY_DRIVE), *shared]


def list_folders(auth: Auth, parent_id: str) -> list:
    query = (
        f"'{parent_id}' in parents and trashed = false and "
        "mimeType = 'application/vnd.google-apps.folder'"
    )
    return paged_files(auth, query)


def find_child(auth: Auth, parent_id: str, name: str) -> list:
    query = f"'{parent_id}' in parents and name = '{q_escape(name)}' and trashed = false"
    return paged_files(auth, query)


def index_children(auth: Auth, parent_id: str) -> dict:
    """Everything in one Drive folder, by name. One listing instead of one query per file."""
    index: dict = {}
    for item in paged_files(auth, f"'{parent_id}' in parents and trashed = false"):
        index.setdefault(item["name"], []).append(item)
    return index


def create_folder(auth: Auth, parent_id: str, name: str, quiet: bool = False) -> str:
    status, _headers, payload = auth.call(
        f"{API}/files?supportsAllDrives=true",
        method="POST",
        body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]},
    )
    if status not in (200, 201):
        raise SystemExit(explain_google_error(status, payload))
    if not quiet:
        say(f"Created folder {name}", "verified")
    return json.loads(payload.decode())["id"]


def session_key(path: Path, parent_id: str, kind: str = "new") -> str:
    """kind: "new", the name of a numbered copy, or the id of the Drive file being replaced."""
    stat = path.stat()
    return f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{parent_id}|{kind}"


def load_sessions() -> dict:
    return load_json(SESSION_PATH, {})


def save_session(key: str, uri: str) -> None:
    google_url(uri)
    with STATE_LOCK:
        sessions = load_sessions()
        sessions[key] = uri
        save_json(SESSION_PATH, sessions)


def drop_session(key: str) -> None:
    with STATE_LOCK:
        sessions = load_sessions()
        if key in sessions:
            del sessions[key]
            save_json(SESSION_PATH, sessions)


def start_session(auth: Auth, path: Path, parent_id: str, file_id: str | None, name: str = "") -> str:
    total = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if file_id:
        url = f"{UPLOAD}/{urllib.parse.quote(file_id)}?uploadType=resumable&supportsAllDrives=true"
        method = "PATCH"
        body = {"name": name or path.name}
    else:
        url = f"{UPLOAD}?uploadType=resumable&supportsAllDrives=true"
        method = "POST"
        body = {"name": name or path.name, "parents": [parent_id]}
    status, headers, payload = auth.call(
        url,
        method=method,
        body=body,
        headers={
            "X-Upload-Content-Type": mime,
            "X-Upload-Content-Length": str(total),
        },
        retry=True,  # a spare session is harmless
    )
    if status not in (200, 201):
        raise SystemExit(explain_google_error(status, payload))
    location = headers.get("location")
    if not location:
        raise SystemExit("Google didn't start the upload. Try again.")
    return google_url(location)


class GoogleError(SystemExit):
    def __init__(self, status: int, payload: bytes):
        super().__init__(explain_google_error(status, payload))
        self.status = status


class SessionExpired(Exception):
    pass


class NoRoom(SystemExit):
    """The rest of a file does not fit under today's limit."""

    def __init__(self, needed: int, path: Path):
        super().__init__("Waiting: the next file would go over Google's 750 GB daily limit.")
        self.needed, self.path = needed, path


class Mismatch(SystemExit):
    """The copy in Drive may not be the file on this computer."""


class Clash(SystemExit):
    """Drive has a different file with this name. Only the person can say what to do."""

    def __init__(self, message: str, failed_check: bool = False, targets: tuple = ()):
        super().__init__(message)
        self.targets = list(targets)  # what "replace" would overwrite, as approval() writes it
        self.failed_check = failed_check  # replacing is not offered after a failed check


class FolderFailed(SystemExit):
    """Some files in a folder failed. The message names one; it is not a limit refusal."""


def approval(path: Path, parent_id: str, file_id: str) -> str:
    """One yes to replacing: this local file, over that Drive file, in that folder. Nothing wider."""
    return f"{path}|{parent_id}|{file_id}"


class Refused(OSError):
    """Google answered, but will not take more for now. Worth another try."""


def stored_bytes(headers: dict) -> int:
    """Read a 308 reply. No Range header means Google has nothing yet."""
    rng = headers.get("range", "")
    return int(rng.rsplit("-", 1)[-1]) + 1 if "-" in rng else 0


def finished_info(payload: bytes) -> dict:
    try:
        return json.loads(payload.decode() or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


def query_session(session_uri: str, total: int, quick: bool = False):
    """Ask how far an upload got. Returns (stored_bytes, finished_file_or_None)."""
    status, headers, payload = request(
        session_uri, "PUT", None, {"Content-Range": f"bytes */{total}", "Content-Length": "0"},
        retry=not quick, timeout=10 if quick else 120,
    )
    if status in (200, 201):
        return total, finished_info(payload)
    if status == 308:
        return stored_bytes(headers), None
    if status in (404, 410):
        raise SessionExpired()
    if status in (429, 500, 502, 503, 504) or rate_limited(status, payload):
        raise Refused(explain_google_error(status, payload))
    raise SystemExit(explain_google_error(status, payload))


class Hasher:
    """MD5 of the file, fed by the bytes as they are sent so the disk is read once."""

    def __init__(self, path: Path):
        self.path = path
        self.digest = hashlib.md5()
        self.upto = 0

    def catch_up(self, offset: int) -> None:
        """Hash the part that was sent by an earlier run."""
        if offset <= self.upto:
            return
        with self.path.open("rb") as handle:
            handle.seek(self.upto)
            while self.upto < offset:
                if STOP.is_set():
                    raise KeyboardInterrupt
                block = handle.read(min(BLOCK, offset - self.upto))
                if not block:
                    raise SystemExit(f"{self.path.name} got smaller while it was uploading. Upload it again.")
                self.feed(self.upto, block)

    def feed(self, offset: int, block: bytes) -> None:
        end = offset + len(block)
        if end > self.upto:
            self.digest.update(memoryview(block)[self.upto - offset :])
            self.upto = end


def read_ahead(path: Path, start: int, total: int, hasher: Hasher | None):
    """Yield blocks read on a second thread, so disk reads and sends overlap."""
    blocks: queue.Queue = queue.Queue(maxsize=READ_AHEAD)
    cancel = threading.Event()

    def put(item) -> None:
        while not cancel.is_set():
            try:
                blocks.put(item, timeout=0.2)
                return
            except queue.Full:
                continue

    def reader() -> None:
        try:
            with path.open("rb") as handle:
                handle.seek(start)
                offset = start
                while offset < total and not cancel.is_set():
                    block = handle.read(min(BLOCK, total - offset))
                    if not block:
                        raise OSError(f"{path.name} got smaller while it was uploading")
                    if hasher:
                        hasher.feed(offset, block)
                    put(block)
                    offset += len(block)
            put(None)
        except OSError as exc:
            put(exc)

    thread = threading.Thread(target=reader, daemon=True)
    thread.start()
    try:
        while True:
            item = blocks.get()
            if item is None:
                return
            if isinstance(item, OSError):
                raise SystemExit(f"Can't read {path}: {item}")
            yield item
    finally:
        cancel.set()
        thread.join()


def time_left(seconds: float) -> str:
    left = eta(seconds)
    return "time left unknown" if left == "unknown" else f"{left} left"


class Progress:
    """One status line for the whole run, across every file in flight."""

    def __init__(self, total: int):
        self.total = total
        self.positions: dict = {}
        self.moved = 0
        self.recent = [(time.time(), 0)]  # (when, bytes moved) over the last half minute
        self.drawn = 0.0
        self.lock = threading.Lock()

    def set(self, path: Path, position: int, sent: int = 0) -> None:
        """position: bytes of this file done. sent: bytes that just crossed the network."""
        if sent:
            record_sent(sent)
        with self.lock:
            self.positions[path] = position
            self.moved += sent
            now = time.time()
            if now - self.drawn < 0.5 or (not SINK and not sys.stderr.isatty()):
                return
            self.drawn = now
            done = sum(self.positions.values())
            # Speed now, not since the start: one long stall would hide the recovery.
            self.recent.append((now, self.moved))
            while len(self.recent) > 2 and now - self.recent[1][0] > 30:
                self.recent.pop(0)
            since, moved = self.recent[0]
            rate = (self.moved - moved) / max(now - since, 0.001)
            remaining = (self.total - done) / rate if rate else float("inf")
            percent = 100 * done / self.total if self.total else 100
            show_progress(
                f"{percent:.0f}%  ·  {human(done)} of {human(self.total)}  ·  {speed(rate)}  ·  {time_left(remaining)}"
            )


def send_rest(session_uri: str, path: Path, start: int, total: int, hasher, progress):
    """Stream everything from start to the end of the file in a single request."""
    conn, target = connection(session_uri, 120)
    try:
        conn.putrequest("PUT", target, skip_accept_encoding=True)
        conn.putheader("Content-Length", str(total - start))
        if total:  # an empty file has no valid range to name
            conn.putheader("Content-Range", f"bytes {start}-{total - 1}/{total}")
        conn.endheaders()
        sent = start
        for block in read_ahead(path, start, total, hasher):
            if STOP.is_set():
                raise KeyboardInterrupt
            conn.send(block)
            sent += len(block)
            progress.set(path, sent, len(block))
        return read_response(conn.getresponse())
    except BaseException:
        conn.close()  # a half-sent request cannot be reused
        raise


def stream_file(session_uri: str, path: Path, total: int, already: int, hasher=None, progress=None) -> dict:
    progress = progress or Progress(total)
    position = already
    best = already
    attempt = 0
    ask_first = False
    while True:
        if STOP.is_set():
            raise KeyboardInterrupt
        try:
            if ask_first or (total and position >= total):
                position, finished = query_session(session_uri, total)
                ask_first = False
                if finished is not None:
                    progress.set(path, total)
                    return finished
                if total and position >= total:
                    raise OSError("Google has the whole file but hasn't finished saving it")
                continue
            if hasher:
                hasher.catch_up(position)
            status, headers, payload = send_rest(session_uri, path, position, total, hasher, progress)
            if status in (200, 201):
                progress.set(path, total)
                return finished_info(payload)
            if status == 308:
                position = stored_bytes(headers)
                if position > best:
                    best, attempt = position, 0
                    continue
                problem = "Google stopped accepting the upload"
            elif status in (404, 410):
                raise SessionExpired()
            elif status in (500, 502, 503, 504) or rate_limited(status, payload):
                problem = explain_google_error(status, payload)
                ask_first = True
            else:
                raise SystemExit(explain_google_error(status, payload))
        except Refused as exc:
            problem = str(exc)
            ask_first = True
        except (OSError, http.client.HTTPException) as exc:
            problem = f"Lost the connection to Google ({scrub(str(exc))})"
            ask_first = True
        if position > best:
            best, attempt = position, 0
        attempt += 1
        if attempt > MAX_ATTEMPTS:
            # The 750 GB case pauses the queue; other failures wait for r.
            key = "P" if "750 GB" in problem else "R"
            again = f"Press {key} to try again" if SINK else "Run the same command again"
            raise SystemExit(f"{problem.rstrip('.')}. {again} and it will pick up where it left off.")
        backoff(attempt)


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            if STOP.is_set():
                raise KeyboardInterrupt
            digest.update(block)
    return digest.hexdigest()


def doubted(path: Path, message: str) -> "Mismatch":
    """Note a file whose Drive copy cannot be trusted, so the queue checks it again."""
    if SINK:
        SINK.doubted.add(str(path))
        SINK.warning = message
    return Mismatch(message)


def verify_remote(auth: Auth, file_id: str, path: Path, total: int, local_md5: str) -> None:
    if not file_id:
        raise SystemExit(
            f"Keep your original. The copy of {path.name} in Drive couldn't be checked."
        )
    url = (
        f"{API}/files/{urllib.parse.quote(file_id)}"
        "?fields=id,name,size,md5Checksum&supportsAllDrives=true"
    )
    status, _headers, payload = auth.call(url)
    if status != 200:
        raise SystemExit(explain_google_error(status, payload))
    data = json.loads(payload.decode() or "{}")
    remote_size = int(data.get("size", -1))
    if remote_size != total:
        raise doubted(
            path,
            f"Keep your original. {path.name} didn't upload correctly (yours is {total}, Drive's is {remote_size})."
        )
    remote_md5 = data.get("md5Checksum")
    if not remote_md5:
        if SINK:
            SINK.warning = f"{path.name} uploaded and the size matches, but its contents couldn't be checked."
        say(f"{path.name} uploaded and the size matches, but its contents couldn't be checked.", "attention")
        return
    if local_md5 != remote_md5:
        raise doubted(
            path,
            f"Keep your original. The copy of {path.name} in Drive doesn't match it."
        )
    say(f"Checked {path.name}: the copy in Drive matches your original.", "verified")


def skipped_name(name: str) -> bool:
    if name in (organize.PLAN_NAME, organize.UNDO_NAME):  # the organizer's own notes stay on the disk
        return True
    return name == ".DS_Store" or name.startswith("._") or name.endswith(".zip.partial")


def check_session(session_uri: str, total: int):
    """query_session, waiting out rate limits, server errors and dropped connections."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return query_session(session_uri, total)
        except (OSError, http.client.HTTPException) as exc:
            if attempt == MAX_ATTEMPTS or STOP.is_set():
                kind = "" if isinstance(exc, Refused) else "Can't reach Google. Check your internet connection. Details: "
                raise SystemExit(kind + scrub(str(exc))) from exc
            backoff(attempt)


def file_state(stat) -> tuple:
    """Which file this is and what it holds, as far as the disk can tell without reading it."""
    # st_ctime also moves when a program rewrites a file and then puts its old date back.
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns


def copy_name(auth: Auth, path: Path, parent_id: str, total: int, local_md5: str) -> tuple[str, bool]:
    """'name (2).ext', or the next free number. True if that copy of this file is already there."""
    number = 2
    while True:
        name = f"{path.stem} ({number}){path.suffix}"
        number += 1
        if (path.parent / name).exists():
            continue  # a local file that has its own claim on the name
        found = find_child(auth, parent_id, name)
        if not found:
            return name, False
        for item in found:
            if int(item.get("size", -1)) == total:
                local_md5 = local_md5 or md5_file(path)
                if item.get("md5Checksum") == local_md5:
                    return name, True


def upload_one(
    auth: Auth,
    path: Path,
    parent_id: str,
    dry_run: bool,
    verify: bool,
    existing: list | None = None,
    progress: Progress | None = None,
    recheck: bool = False,
    reserve=None,
    conflict: str = "",
    approved: frozenset | None = None,
) -> str:
    if not path.is_file():
        raise SystemExit(f"No file found at {path}")
    if skipped_name(path.name):
        say(f"Skipped {path.name}: system file", "textMuted")
        return "skipped"
    before = path.stat()
    total = before.st_size
    progress = progress or Progress(total)
    if existing is None:
        existing = find_child(auth, parent_id, path.name)
    # Folders and Google Docs cannot be overwritten with file bytes.
    existing = [
        item for item in existing if not item.get("mimeType", "").startswith("application/vnd.google-apps.")
    ]
    same = [item for item in existing if int(item.get("size", -1)) == total]
    local_md5 = ""
    # The size alone never proves two files are the same. After a failed check, nothing
    # short of a matching fingerprint will do.
    comparable = [item for item in same if item.get("md5Checksum")] if verify or recheck else []
    if comparable:
        if SINK:
            SINK.progress = "checking"
        local_md5 = md5_file(path)
        if SINK:
            SINK.progress = ""
        if any(item["md5Checksum"] == local_md5 for item in comparable):
            now = path.stat()  # edited while it was being read: the match says nothing about it now
            if file_state(now) != file_state(before):
                raise SystemExit(f"{path.name} changed while it was being checked. Upload it again.")
            if SINK:
                SINK.verified.add(str(path))
            say(f"Checked {path.name}: the copy in Drive matches your original.", "verified")
            progress.set(path, total)
            return "skipped"
    if same and not recheck and not comparable:  # a known difference is never passed over
        if SINK:
            SINK.unchecked.add(str(path))
        say(f"Skipped {path.name}: already in Drive, same name and size (contents not checked)", "textMuted")
        progress.set(path, total)
        return "skipped"
    if dry_run:
        action = "ask before touching" if existing else "upload"
        say(f"Would {action} {path} ({human(total)})", "textMuted")
        return "dry-run"

    name, replaced = path.name, None
    if existing:  # the name is taken by something that is not this file
        if conflict == "copy":
            name, there = copy_name(auth, path, parent_id, total, local_md5)
            if there:
                now = path.stat()
                if file_state(now) != file_state(before):
                    raise SystemExit(f"{path.name} changed while it was being checked. Upload it again.")
                if SINK:
                    SINK.copied.append(name)
                say(f"Skipped {path.name}: already in Drive as {name}", "textMuted")
                progress.set(path, total)
                return "skipped"
        elif conflict == "replace" and not recheck and (
            # None: --different replace on the command line, which covers any file
            allowed := [
                item["id"] for item in existing
                if approved is None or approval(path, parent_id, item["id"]) in approved
            ]
        ):
            replaced = allowed[0]
        elif conflict == "skip":
            say(f"Kept the existing file in Drive: {path.name}", "textMuted")
            progress.set(path, total)
            return "skipped"
        else:
            how = "Press R to choose." if SINK else "To keep both, run this again with --different copy. To replace, use --different replace."
            said = (
                f"Keep your original. The copy of \"{path.name}\" in Drive doesn't match it."
                if recheck else f"Drive already has a different file named \"{path.name}\". It hasn't been changed."
            )
            raise Clash(f"{said} {how}", recheck, (approval(path, parent_id, existing[0]["id"]),))

    key = session_key(path, parent_id, replaced or (name if name != path.name else "new"))
    session_uri = load_sessions().get(key)
    file_id = replaced
    hasher = Hasher(path) if verify else None
    already = 0
    finished = None
    if session_uri:
        try:
            already, finished = check_session(google_url(session_uri), total)
            if finished is None:
                say(f"Resuming {path.name} from {human(already)}", "primary")
        except SessionExpired:
            session_uri = None
            drop_session(key)

    if finished is None:
        if reserve:
            reserve(path, total, already)  # raises if the day's limit has no room for the rest
        for restart in (False, True):
            if session_uri is None:
                session_uri = start_session(auth, path, parent_id, file_id, name)
                save_session(key, session_uri)
                already = 0
            try:
                finished = stream_file(session_uri, path, total, already, hasher, progress)
                break
            except SessionExpired:
                drop_session(key)
                session_uri = None
                if restart:
                    raise SystemExit(f"Google timed out the upload of {path.name} twice. Try again later.")
                progress.set(path, 0)  # all of it has to go again
                if reserve:
                    reserve(path, total, 0)
                elif SINK and sent_last_day() and sent_last_day() + total > DAILY_LIMIT:
                    raise NoRoom(total, path)
                say(f"Google timed out the upload of {path.name}. Starting again from the beginning.", "primary")
    progress.set(path, total)
    drop_session(key)
    after = path.stat()
    if after.st_size != total:
        raise SystemExit(f"{path.name} changed while it was uploading. Upload it again.")
    moved = file_state(after) != file_state(before)
    if not hasher:  # --no-verify claims no match, so a change of permissions alone is not a failure
        moved = file_state(after)[:4] != file_state(before)[:4]
    if moved:
        # Only the date may have been touched. Reading the file again settles it.
        fresh = Hasher(path)
        if hasher:
            fresh.catch_up(total)
        if not hasher or fresh.digest.digest() != hasher.digest.digest():
            raise doubted(
                path,
                f"Keep your original. {path.name} may have changed while it was uploading, so the copy in Drive "
                "may not match. Upload it again. If the copies differ, you can keep both."
            )
    if hasher:
        try:
            hasher.catch_up(total)
            verify_remote(auth, finished.get("id", ""), path, total, hasher.digest.hexdigest())
        except BaseException:
            if SINK:
                SINK.doubted.add(str(path))  # sent but not proven: do not skip it by size later
            raise
    else:
        say(f"Uploaded {path.name} without checking the copy in Drive.", "attention")
    if SINK and name != path.name:
        SINK.copied.append(name)
    if SINK and replaced:
        SINK.replaced.append(path.name)
    return "uploaded"


def iter_local_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(name for name in dirnames if not skipped_name(name))
        for name in sorted(filenames):
            if skipped_name(name):
                continue
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                say(f"Skipped {path}: links and special files can't be uploaded", "textMuted")
                continue
            yield path


def confirm_upload(dest: dict, summary: str, assume_yes: bool) -> None:
    eprint(summary)
    eprint(f"To: {dest['drive_name']} / {dest.get('folder_path') or '(top of the drive)'}")
    if assume_yes:
        return
    if not sys.stdin.isatty():
        raise SystemExit("Can't ask you to confirm, because there's no keyboard input. Check the folder, then run this again with --yes.")
    answer = input("Upload? [y/N] ")
    if answer.strip().lower() != "y":
        eprint(tone("Cancelled. Nothing was uploaded.", "textMuted"))
        raise SystemExit(1)


def read_key() -> str:
    import termios
    import tty

    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)

    # Read the descriptor directly. sys.stdin buffers, which hides the rest of an
    # arrow key from select() and turns it into Escape.
    def next_byte() -> bytes:
        return os.read(fd, 1)

    try:
        tty.setraw(fd, termios.TCSADRAIN)
        first = next_byte()
        if first == b"\x03":
            raise KeyboardInterrupt
        if first != b"\x1b":
            lead = first[0] if first else 0
            extra = 3 if lead >= 0xF0 else 2 if lead >= 0xE0 else 1 if lead >= 0xC0 else 0
            for _ in range(extra):
                first += next_byte()
            return first.decode(errors="ignore")
        if not select.select([fd], [], [], 0.05)[0]:
            return "ESC"
        if next_byte() not in (b"[", b"O"):
            return "ESC"
        return {b"A": "UP", b"B": "DOWN", b"C": "RIGHT", b"D": "LEFT"}.get(next_byte(), "ESC")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def draw_picker(title: str, rows: list[str], index: int, search: str, help_line: str) -> None:
    eprint("\033[2J\033[H", end="")
    eprint(title)
    eprint(f"Search: {search}" if search else "Search: (type to filter)")
    eprint("")
    if not rows:
        eprint(tone("  (this folder is empty)", "textMuted"))
    try:
        height = os.get_terminal_size(sys.stderr.fileno()).lines
    except OSError:
        height = 24
    # Leave room for the lines around the list, so the top never scrolls away.
    window = max(3, min(16, height - 9))
    start = max(0, index - min(4, window - 1))
    start = min(start, max(0, len(rows) - window))
    for offset, row in enumerate(rows[start : start + window], start=start):
        mark = ">" if offset == index else " "
        eprint(f" {mark} {row}")
    eprint(f"   {index + 1 if rows else 0} of {len(rows)}")
    eprint(f"\033[1mYou're in: {title}\033[0m")
    eprint(tone(help_line, "textMuted"))


def choose_row(title: str, rows: list[str]) -> int | None:
    """Return the chosen index, -1 for "use this folder", or None for Escape."""
    index = 0
    search = ""
    filtered = list(enumerate(rows))
    while True:
        visible = [label for _, label in filtered]
        if index >= len(visible):
            index = max(0, len(visible) - 1)
        draw_picker(
            title,
            visible,
            index,
            search,
            "Up/Down move    Enter open    Esc back    U use this folder    type to search",
        )
        key = read_key()
        if key == "UP":
            index = max(0, index - 1)
        elif key == "DOWN":
            index = min(len(visible) - 1, index + 1) if visible else 0
        elif key == "ESC":
            return None
        elif key in {"\r", "\n"}:
            if not filtered:
                continue
            return filtered[index][0]
        elif key in ("u", "U") and not search:
            return -1
        elif key in {"\x7f", "\b"}:
            search = search[:-1]
            filtered = [(i, label) for i, label in enumerate(rows) if search.lower() in label.lower()]
            index = 0
        elif key.isprintable():
            search += key
            filtered = [(i, label) for i, label in enumerate(rows) if search.lower() in label.lower()]
            index = 0


def run_picker(auth: Auth) -> None:
    try:
        import termios  # noqa: F401
    except ImportError:
        run_picker_plain(auth)
        return
    if not sys.stdin.isatty():
        run_picker_plain(auth)
        return
    drives = places(auth)
    while True:
        names = [item["name"] for item in drives]
        chosen = choose_row("Drives", names)
        if chosen is None:
            eprint("\033[2J\033[H" + tone("Upload folder not changed.", "textMuted"))
            return False
        if chosen == -1:
            eprint(tone("Open a drive first.", "attention"))
            continue
        drive = drives[chosen]
        stack = [{"id": drive["id"], "name": ""}]
        while stack:
            current = stack[-1]
            folders = list_folders(auth, current["id"])
            folder_names = [item["name"] for item in folders]
            path = "/".join(part["name"] for part in stack if part["name"]) or "(top of the drive)"
            chosen = choose_row(f"{drive['name']} / {path}", folder_names)
            if chosen is None:
                stack.pop()
                break
            if chosen == -1:
                folder_path = "/".join(part["name"] for part in stack if part["name"])
                remember_destination(
                    {
                        "drive_id": drive["id"],
                        "drive_name": drive["name"],
                        "folder_id": current["id"],
                        "folder_path": folder_path,
                        "stack": [{"id": drive["id"], "name": drive["name"]}] + stack[1:],
                    }
                )
                eprint("\033[2J\033[H", end="")
                eprint(tone(f"Files will upload to {drive['name']} / {folder_path or '(top of the drive)'}", "verified"))
                return True
            stack.append({"id": folders[chosen]["id"], "name": folders[chosen]["name"]})


def run_picker_plain(auth: Auth) -> None:
    """Numbered prompts for a terminal without arrow keys, including Windows."""
    drives = places(auth)
    for number, item in enumerate(drives, start=1):
        print(f"{number}. {item['name']}")
    raw = input("Drive number (leave blank to cancel): ").strip()
    if not raw:
        raise SystemExit("Upload folder not changed.")
    drive = drives[int(raw) - 1]
    stack = [{"id": drive["id"], "name": ""}]
    while stack:
        current = stack[-1]
        folders = list_folders(auth, current["id"])
        path = "/".join(part["name"] for part in stack if part["name"]) or "(top)"
        print(f"\n{drive['name']} / {path}")
        print("0. Use this folder")
        for number, item in enumerate(folders, start=1):
            print(f"{number}. {item['name']}")
        raw = input("Enter a number, or B to go back: ").strip().lower()
        if raw == "b":
            stack.pop()
            continue
        if raw == "0":
            folder_path = "/".join(part["name"] for part in stack if part["name"])
            remember_destination(
                {
                    "drive_id": drive["id"],
                    "drive_name": drive["name"],
                    "folder_id": current["id"],
                    "folder_path": folder_path,
                }
            )
            eprint(tone(f"Files will upload to {drive['name']} / {folder_path or '(top of the drive)'}", "verified"))
            return
        item = folders[int(raw) - 1]
        stack.append({"id": item["id"], "name": item["name"]})
    raise SystemExit("Upload folder not changed.")


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


OFFLINE = "Can't reach Google. Check your internet connection"
CANCELLED = "Sign-in was cancelled."
REFUSED = "That account can't use Drive Tunnel."
WAITING = ("Finish signing in with your browser, then come back here.",
           "Browser didn't open? Press Enter to try again. Press Esc to cancel.")


def sign_in(client: dict, pressed=None):
    """Sign in through the browser. Returns the new token, or None if cancelled. Saves nothing.

    `pressed` says what the person did while waiting: "again" opens the browser once more, "cancel" stops.
    """
    try:  # without internet the browser would show an error and never come back
        conn, _target = connection(TOKEN_URL, 10)
        conn.close()
        conn.connect()
        conn.close()
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(f"{OFFLINE}.") from exc
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(24)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            query = urllib.parse.parse_qs(parsed.query)
            if "code" not in query and "error" not in query:
                self.send_error(404)
                return
            self.server.oauth_code = query.get("code", [None])[0]
            self.server.oauth_state = query.get("state", [None])[0]
            self.server.oauth_error = query.get("error", [None])[0]
            body = b"<html><body><h1>You're signed in</h1><p>You can close this tab and go back to Drive Tunnel.</p></body></html>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *log_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    redirect = f"http://127.0.0.1:{port}/"
    params = {
        "client_id": client["client_id"],
        "redirect_uri": redirect,
        "response_type": "code",
        "scope": DRIVE_SCOPE,
        "access_type": "offline",
        "prompt": "select_account consent",  # always ask which account
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    if not SINK:
        if not pressed:  # otherwise the caller has said it, with the keys
            eprint(tone(WAITING[0], "primary"))
    webbrowser.open(url)
    server.oauth_code = server.oauth_error = None
    server.timeout = 1
    deadline = time.time() + 300
    # Browsers also ask for things like /favicon.ico. Wait for the sign-in reply.
    while not (server.oauth_code or server.oauth_error) and time.time() < deadline:
        action = pressed() if pressed else ""
        if action == "cancel":
            server.server_close()
            return None
        if action == "again":
            webbrowser.open(url)
            deadline = time.time() + 300
        server.handle_request()
    server.server_close()
    if server.oauth_error:
        raise SystemExit(CANCELLED if server.oauth_error == "access_denied" else REFUSED)
    if getattr(server, "oauth_state", None) != state:
        raise SystemExit("Your sign-in couldn't be verified, so nothing was saved. Try signing in again.")
    code = getattr(server, "oauth_code", None)
    if not code:
        raise SystemExit("Google didn't finish the sign-in. Try signing in again.")
    status, _headers, payload = post_form(
        TOKEN_URL,
        {
            "code": code,
            "client_id": client["client_id"],
            "client_secret": client["client_secret"],
            "redirect_uri": redirect,
            "grant_type": "authorization_code",
            "code_verifier": verifier,
        },
    )
    data = json.loads(payload.decode() or "{}")
    if status != 200 or "refresh_token" not in data:
        raise SystemExit("Google refused the sign-in. Ask the person who set up Drive Tunnel to check that the OAuth client type is Desktop and the consent screen is Internal.")
    return {
        "refresh_token": data["refresh_token"],
        "access_token": data["access_token"],
        "expiry": time.time() + int(data.get("expires_in", 3600)),
    }


def revoke(refresh: str) -> None:
    try:
        post_form(REVOKE_URL, {"token": refresh})
    except SystemExit as exc:
        say(f"Google couldn't confirm the sign-out ({exc}). You'll still be signed out on this computer.", "attention")


def account_of(token: dict) -> str:
    auth = Auth()
    auth.token, auth.trial = token, True
    return signed_in_email(auth)


def keep_sign_in(token: dict, email: str) -> None:
    """Make this the signed-in account. Another person's sign-in and work are removed."""
    previous = load_json(TOKEN_PATH, {})
    old = previous.get("refresh_token")
    before = load_config().get("account")
    if old and not before:  # set up before accounts were recorded: ask whose work this is
        try:
            use_account(account_of(previous))
        except SystemExit:
            forget_work()  # no way to tell, so nobody inherits it
        before = load_config().get("account")
    if old and before and before != email:
        revoke(old)
    record_sent(0, flush=True)  # anything not yet counted belongs to the last account
    use_account(email)
    save_json(TOKEN_PATH, token)


def share_once(leaving: bool = False) -> None:
    """Update this computer's shared list from the command line. Nothing here may stop the command itself."""
    if not sharing() or not load_json(TOKEN_PATH, {}).get("refresh_token"):
        return
    try:
        shared = Uploads(Auth()).shared
        shared.closing = True
        shared.sync(leaving)
    except (SystemExit, OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # the next full-screen visit does it


def sign_out() -> str:
    """Forget this account. Returns what could not be cleared, or "". The sign-in itself always goes first."""
    refresh = load_json(TOKEN_PATH, {}).get("refresh_token")
    if refresh:
        revoke(refresh)
    with contextlib.suppress(OSError):  # a full disk must not keep anyone signed in
        record_sent(0, flush=True)  # the count belongs to this account, by a code that does not name it
    TOKEN_PATH.unlink(missing_ok=True)
    try:
        forget_work()
        with STATE_LOCK:
            save_json(CONFIG_PATH, {key: value for key, value in load_config().items() if key != "account"})
    except OSError:  # cleared when the next person signs in, before they see anything
        return "Some settings couldn't be cleared. Free up some space on this Mac, then open Drive Tunnel again."
    return ""


def command_unlock(_args) -> None:
    if not sealed.bundle():
        raise SystemExit("This copy of Drive Tunnel has nothing to unlock. Use the installer from the person who manages it.")
    lock = only_window()  # an open window would write the settings back
    eprint("Type or paste this computer's unlock code, then press Enter.")
    problem = unlock(Latest().ask())  # which also takes the code off the screen
    lock.close()
    if problem:
        raise SystemExit(problem)
    eprint(tone("\u2713 This Mac is unlocked", "verified"))


def command_auth(args) -> None:
    secure_dir()
    lock = only_window()  # not while a queue is running as someone else
    if args.client:
        connect(Path(args.client).expanduser())
    token = sign_in(load_client())
    email = account_of(token)
    if load_config().get("account") != email:
        share_once(leaving=True)
    keep_sign_in(token, email)
    lock.close()
    eprint(tone(f"You're signed in as {email}. Your sign-in is saved on this computer, and other users can't read it.", "verified"))
    eprint(f"To get started, run: {COMMAND}")


def command_logout(_args) -> None:
    lock = only_window()  # an open window would write the queue back
    share_once(leaving=True)  # its other computers should not go on showing uploads this one forgets
    problem = sign_out()
    lock.close()
    if problem:
        eprint(tone(f"You're signed out. {problem}", "attention"))
        return
    eprint(tone("You're signed out. Your uploads list and upload folder choice are cleared. Giving this computer to someone else? Also remove Drive Tunnel at https://myaccount.google.com/permissions", "verified"))


def command_drives(_args) -> None:
    auth = Auth()
    for item in list_drives(auth):
        print(f"{item['name']}\t{item['id']}")


def command_whoami(_args) -> None:
    auth = Auth()
    status, _headers, payload = auth.call(f"{API}/about?fields=user")
    data = json.loads(payload.decode() or "{}")
    if status != 200:
        raise SystemExit(explain_google_error(status, payload))
    user = data.get("user", {})
    print(f"{user.get('displayName', '')}  {user.get('emailAddress', '')}")


def command_dest(args) -> None:
    if args.show:
        dest = saved_destination()
        print(f"{dest['drive_name']} / {dest.get('folder_path') or '(top of the drive)'}")
        return
    if run_picker(Auth()) and sys.stdin.isatty():
        command_start(args, ready=True)


@contextlib.contextmanager
def uploading():
    """One uploader at a time, so the account cannot change underneath it. Saves the count."""
    lock = only_window()
    before = usage_buckets()
    try:
        yield
    finally:
        record_sent(0, flush=True)
        if usage_buckets().items() - before.items():  # the account's other computers count this too
            share_once()
        lock.close()


def command_put(args) -> None:
    with uploading():
        put(args)


def put(args) -> None:
    auth = Auth()
    dest = saved_destination()
    path = Path(args.path).expanduser()
    if not path.is_file():
        raise SystemExit(f"No file found at {path}")
    confirm_upload(dest, f"File: {path} ({human(path.stat().st_size)})", args.yes or args.dry_run)
    conflict = args.different or ""
    while True:
        try:
            upload_one(
                auth, path, dest["folder_id"], args.dry_run, verify=not args.no_verify, conflict=conflict
            )
            return
        except Clash:
            if args.yes or conflict or not sys.stdin.isatty():
                raise
            answer = input(tone(f'Drive already has a different "{path.name}". Type C to keep both, R to replace it, or press Enter to skip: ', "attention", sys.stdout))
            conflict = {"c": "copy", "r": "replace"}.get(answer.strip().lower(), "skip")


def make_folders(auth: Auth, wanted: set, parent_id: str) -> tuple:
    """(Drive id, what is in it) for each folder, made where it is missing.

    Several at once, one level at a time: a folder is there before what goes in it, and none is made twice.
    """
    folder_ids = {Path("."): parent_id}
    listings = {parent_id: index_children(auth, parent_id)}
    levels: dict = {}
    for folder in {above for path in wanted for above in (path, *path.parents)} - {Path(".")}:
        levels.setdefault(len(folder.parts), []).append(folder)
    total, ready = sum(map(len, levels.values())), 0

    def one(folder: Path) -> tuple:
        if STOP.is_set():
            raise KeyboardInterrupt
        above = folder_ids[folder.parent]
        found = [item for item in listings[above].get(folder.name, []) if item.get("mimeType") == FOLDER_MIME]
        try:
            if found:
                return folder, found[0]["id"], index_children(auth, found[0]["id"])
            return folder, create_folder(auth, above, folder.name, quiet=True), {}
        except SystemExit:
            if STOP.is_set():  # paused while waiting to try again: not something Drive refused
                raise KeyboardInterrupt from None
            raise

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=FOLDER_JOBS)
    try:
        for _depth, folders in sorted(levels.items()):
            for done in concurrent.futures.as_completed([pool.submit(one, folder) for folder in sorted(folders)]):
                folder, folder_id, inside = done.result()
                folder_ids[folder], listings[folder_id] = folder_id, inside
                ready += 1
                told = f"Getting folders ready in Drive: {ready} of {total}"
                if SINK:
                    SINK.message = told
                elif sys.stderr.isatty():
                    show_progress(told)
    except BaseException as exc:
        if isinstance(exc, KeyboardInterrupt):
            STOP.set()  # before waiting, so nothing is still trying again
        pool.shutdown(cancel_futures=True)  # the ones not started are left out
        raise
    pool.shutdown()
    if total and not SINK:
        say(f"{plural(total, 'folder')} ready in Drive", "verified")
    return folder_ids, listings


def sync_tree(
    auth: Auth, root: Path, files: list, parent_id: str, jobs: int, verify: bool,
    recheck: frozenset = frozenset(), conflict: str = "", approved: frozenset | None = None,
) -> dict:
    folder_ids, listings = make_folders(auth, {path.parent.relative_to(root) for path in files}, parent_id)

    progress = Progress(sum(path.stat().st_size for path in files))
    counts = {"uploaded": 0, "skipped": 0}
    failures = []

    claimed: dict = {}  # path: (size, where this run started)
    budget = threading.Lock()
    limit = None
    broken = ""  # the first failure that waiting and answering will not fix
    clashes: list = []

    def reserve(path: Path, size: int, start: int) -> None:
        with budget:
            claimed.pop(path, None)
            unsent = sum(
                max(0, total - max(begun, progress.positions.get(other, 0)))
                for other, (total, begun) in claimed.items()
            )
            used = sent_last_day() + unsent
            if used and used + size - start > DAILY_LIMIT:
                raise NoRoom(size - start, path)
            claimed[path] = (size, start)

    def work(path: Path) -> str:
        target = folder_ids[path.parent.relative_to(root)]
        try:
            return upload_one(
                auth, path, target, False, verify, existing=listings[target].get(path.name, []),
                progress=progress, recheck=str(path) in recheck, reserve=reserve if SINK else None, conflict=conflict,
                approved=approved,
            )
        finally:
            with budget:
                claimed.pop(path, None)

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    try:
        pending = {pool.submit(work, path): path for path in files}
        for future in concurrent.futures.as_completed(pending):
            if future.cancelled():
                continue
            try:
                counts[future.result()] += 1
            except (SystemExit, Exception) as exc:
                failures.append(pending[future])
                if "750 GB" in str(exc) and not isinstance(exc, (Mismatch, Clash)):
                    ours = isinstance(exc, NoRoom)
                    if limit is None or (isinstance(limit, NoRoom) and (not ours or exc.needed < limit.needed)):
                        limit = exc  # a refusal from Google outranks our own estimate
                    for other in pending:
                        other.cancel()
                elif isinstance(exc, Clash):
                    clashes.append(exc)
                else:
                    broken = broken or f"{pending[future].relative_to(root)}: {scrub(str(exc))}"
                say(f"Failed: {pending[future].relative_to(root)}: {scrub(str(exc))}", "error")
    except BaseException:
        STOP.set()
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown()
    color = (lambda text, _color: text) if SINK else tone  # the queue saves this; keep it plain
    say(
        f"Done. {color(str(counts['uploaded']) + ' uploaded', 'verified')}, "
        f"{color(str(counts['skipped']) + ' skipped', 'textMuted')}, "
        f"{color(str(len(failures)) + ' failed', 'error' if failures else 'textMuted')}. Nothing in Drive was deleted."
    )
    if limit and not (broken and isinstance(limit, NoRoom)):
        raise limit
    if broken:
        raise FolderFailed(f"{plural(len(failures), 'file')} didn't upload. The first problem: {broken}")
    if clashes:
        failed_check = any(clash.failed_check for clash in clashes)
        targets = [target for clash in clashes for target in clash.targets]
        if len(clashes) == 1:
            raise Clash(str(clashes[0]), failed_check, targets)
        how = "Press R to choose." if SINK else "To keep both, run this again with --different copy. To replace, use --different replace."
        said = f"Drive already has different files with {len(clashes)} of these names. They haven't been changed."
        raise Clash(f"{said} {how}", failed_check, targets)
    if failures:
        raise SystemExit(f"{plural(len(failures), 'file')} didn't upload.")
    return counts


def command_sync(args) -> None:
    with uploading():
        sync(args)


def sync(args) -> None:
    auth = Auth()
    dest = saved_destination()
    root = Path(args.path).expanduser()
    if not root.is_dir():
        raise SystemExit(f"No folder found at {root}")
    files = list(iter_local_files(root))
    confirm_upload(dest, f"Folder: {root} ({plural(len(files), 'file')})", args.yes or args.dry_run)
    if args.dry_run:
        for path in files:
            say(f"Would upload {path.relative_to(root)} ({human(path.stat().st_size)})", "textMuted")
        say("This was a test run. Nothing was uploaded or deleted.", "textMuted")
        return
    sync_tree(
        auth, root, files, dest["folder_id"], args.jobs, verify=not args.no_verify, conflict=args.different or ""
    )


def keep_awake() -> None:
    """Stop a Mac from sleeping for as long as this program is open."""
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["caffeinate", "-ims", "-w", str(os.getpid())])
        except OSError:
            say("Couldn't keep your computer awake. Make sure it doesn't go to sleep while uploading.", "attention")


def dropped_paths(text: str) -> list:
    """Turn what the terminal pastes for a drag-and-drop into real paths."""
    text = text.strip()
    if not text:
        return []
    if text.startswith("file://"):
        text = " ".join(
            shlex.quote(urllib.parse.unquote(urllib.parse.urlsplit(part).path)) for part in text.split()
        )
    whole = Path(text).expanduser()
    if whole.exists():
        return [whole.resolve()]
    # "Copy as Pathname" on several files gives one plain path per line.
    lines = [Path(line.strip()).expanduser() for line in text.splitlines() if line.strip()]
    if len(lines) > 1 and all(path.is_absolute() and path.exists() for path in lines):
        return [path.resolve() for path in lines]
    try:
        # Terminal escapes or quotes spaces, and several files arrive on one line.
        parts = shlex.split(text)
    except ValueError:
        return []
    paths = [Path(part).expanduser() for part in parts]
    return [path.resolve() for path in paths] if all(path.exists() for path in paths) else []


def split_input(data: bytes) -> tuple[list, bytes]:
    """Cut raw terminal input into (kind, value) events. Returns any unfinished tail."""
    events = []
    keys = {b"A": "UP", b"B": "DOWN", b"C": "RIGHT", b"D": "LEFT"}
    while data:
        if data.startswith(b"\x1b[200~"):  # start of a paste or a drop
            end = data.find(b"\x1b[201~")
            if end < 0:
                break
            events.append(("drop", data[6:end].decode(errors="replace")))
            data = data[end + 6 :]
        elif re.fullmatch(rb"\x1b\[<[0-9;]*", data):
            break  # the rest of this mouse report has not arrived yet
        elif mouse := re.match(rb"\x1b\[<(\d+);(\d+);(\d+)([Mm])", data):
            button, column, row = (int(part) for part in mouse.groups()[:3])
            if button == 0 and mouse.group(4) == b"M":
                events.append(("click", f"{column};{row}"))
            elif button in (64, 65):  # the wheel moves the highlight
                events.append(("key", "UP" if button == 64 else "DOWN"))
            else:  # still an event, so that reading it never waits for another
                events.append(("none", ""))
            data = data[mouse.end() :]
        elif data.startswith(b"\x1b"):
            match = re.match(rb"\x1b[\[O][0-9;]*[A-Za-z~]", data)
            if match:
                shifted = {b"\x1b[1;2A": "MOVE_UP", b"\x1b[1;2B": "MOVE_DOWN"}.get(match.group())
                key = "DELETE" if match.group() == b"\x1b[3~" else shifted or keys.get(match.group()[-1:], "")
                events.append(("key", key))
                data = data[match.end() :]
            else:
                events.append(("key", "ESC"))
                data = data[1:]
        else:
            end = data.find(b"\x1b")
            run = data if end < 0 else data[:end]
            data = data[len(run) :]
            text = run.decode(errors="replace")
            # A terminal without bracketed paste delivers a dropped path in one burst.
            if len(text) > 1 and text[0] in "/~'\"":
                events.append(("piece", text))  # may be only part of a path
            else:
                events.extend(("key", char) for char in text)
    return events, data


class Keyboard:
    def __init__(self, fd: int):
        self.fd = fd
        self.pending: list = []
        self.tail = b""
        self.frame = None
        self.tapped = float("-inf")  # when a key at the bottom was last clicked
        self.by_tap = False  # whether the last event was such a click

    def wait(self, seconds: float) -> bool:
        """True when there is something to read."""
        return bool(self.pending) or bool(select.select([self.fd], [], [], seconds)[0])

    def idle(self, seconds: float) -> bool:
        """True when nothing more is on its way. The mouse button coming up after a clicked key is nothing."""
        if self.by_tap:
            if not self.pending and select.select([self.fd], [], [], seconds)[0]:
                self.read()
            if self.pending and self.pending[0][0] == "none":
                self.pending.pop(0)
                self.by_tap = False
        return not self.pending and not select.select([self.fd], [], [], 0 if self.by_tap else seconds)[0]

    def discard_keys(self) -> None:
        """Forget keys typed before now. Dropped files are kept."""
        self.pending = [event for event in self.pending if event[0] in ("drop", "piece")]
        try:
            import termios

            termios.tcflush(self.fd, termios.TCIFLUSH)
        except (ImportError, OSError, termios.error):
            pass

    def read(self) -> None:
        """Turn what has been typed or clicked into events."""
        data = os.read(self.fd, 65536)
        if not data:
            self.pending = [("key", "QUIT")]
            return
        data = self.tail + data
        # A drop without paste markers can arrive in pieces. A piece may name a
        # parent folder, so wait until it goes quiet before looking at it.
        if len(data) > 1 and data.lstrip()[:1] in (b"/", b"~", b"'", b'"'):
            while select.select([self.fd], [], [], 0.4)[0]:
                more = os.read(self.fd, 65536)
                if not more:
                    break
                data += more
        # Give the rest of an escape sequence a moment to arrive.
        while data.rfind(b"\x1b") >= len(data) - 5 and b"\x1b" in data and select.select([self.fd], [], [], 0.05)[0]:
            data += os.read(self.fd, 65536)
        self.pending, self.tail = split_input(data)
        self.frame = getattr(LOCAL, "size", None)  # the window size of the frame these clicks were made on
        self.pending = [("press", value) if kind == "click" else (kind, value) for kind, value in self.pending]

    def next(self) -> tuple[str, str]:
        self.by_tap = False
        while not self.pending:
            self.read()
        kind, value = self.pending.pop(0)
        if kind != "press":
            return kind, value
        size, (side, edge) = shutil.get_terminal_size(), margins()
        if self.frame not in (None, size):
            return "key", "RESIZED"  # that frame is gone: draw it again, and act on nothing
        column, row = (int(part) for part in value.split(";"))
        if time.monotonic() - self.tapped < TAP_WAIT:
            return "none", ""  # the rest of a double click on a key: whatever that key opened may be here now, even a Yes
        if key := self.keycap(column, row):
            self.by_tap = self.takes_tap(key)
            return ("key", key) if self.by_tap else ("none", "")
        if side < column <= size.columns - side and edge < row <= size.lines - edge:
            return "click", f"{column - side};{row - edge}"  # screens count from inside their margins
        return "none", ""

    def keycap(self, column: int, row: int) -> str:
        """The key drawn at this place in the window, or ""."""
        return next((key for start, end, key in getattr(LOCAL, "keycaps", {}).get(row, ()) if start <= column <= end), "")

    def takes_tap(self, key: str) -> bool:
        """Whether a click on a key counts as pressing it."""
        now = time.monotonic()
        if now - getattr(LOCAL, "keycaps_since", 0) < TAP_WAIT:  # these keys were not there when the click began
            return False
        if key not in ("UP", "DOWN"):
            self.tapped = now
        browser = getattr(LOCAL, "browser", None)
        typing = browser and (browser.bar or browser.searching or browser.typed or browser.new_folder is not None)
        return not (typing and key.isprintable() and len(key) == 1)  # it would be typed as a letter

    def next_action(self) -> tuple[str, str]:
        """The next thing the person did, passing over mouse releases."""
        while True:
            event = self.next()
            if event[0] != "none":
                return event


PICKER = """
ObjC.import('AppKit');
var app = $.NSApplication.sharedApplication;
app.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
var panel = $.NSOpenPanel.openPanel;
panel.canChooseFiles = true;
panel.canChooseDirectories = true;
panel.allowsMultipleSelection = true;
panel.message = 'Choose files or folders to upload. Hold Command or Shift to select more than one.';
panel.prompt = 'Choose';
panel.directoryURL = $.NSURL.fileURLWithPath('/Volumes');
app.activateIgnoringOtherApps(true);
var chosen = [];
if (panel.runModal == $.NSModalResponseOK) {
  for (var i = 0; i < panel.URLs.count; i++) chosen.push(ObjC.unwrap(panel.URLs.objectAtIndex(i).path));
}
chosen.join('\\n');
"""


def choose_in_finder(folder_to_organize: bool = False) -> list:
    """Open the Mac file window. Returns the files and folders picked, or [] on cancel."""
    script = PICKER
    if folder_to_organize:  # one folder, starting from the person's own files
        for old, new in (("canChooseFiles = true", "canChooseFiles = false"),
                         ("allowsMultipleSelection = true", "allowsMultipleSelection = false"),
                         ("Choose files or folders to upload. Hold Command or Shift to select more than one.",
                          "Choose the folder to organize."),
                         ("fileURLWithPath('/Volumes')", "fileURLWithPath($.NSHomeDirectory())")):
            script = script.replace(old, new)
    result = subprocess.run(["osascript", "-l", "JavaScript", "-e", script], capture_output=True, text=True)
    if result.returncode != 0:
        raise OSError("Couldn't open the Finder window. Drag your files in instead.")
    return [Path(line) for line in result.stdout.splitlines() if line and Path(line).exists()]


def columns(text: str) -> int:
    """How wide text is on screen. Some characters take two columns."""
    return sum(
        0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1
        for char in text
    )


def clip(text: str, width: int) -> str:
    """As much of the text as fits in this many columns."""
    used = 0
    for index, char in enumerate(text):
        used += columns(char)
        if used > width:
            return text[:index]
    return text


def wrap(text: str, width: int) -> list:
    """Break text into rows no wider than the window. Breaks at spaces, or inside a very long word."""
    rows = [""]
    for word in text.split(" "):
        joined = f"{rows[-1]} {word}" if rows[-1] else word
        if columns(joined) <= width:
            rows[-1] = joined
            continue
        if rows[-1]:
            rows.append("")
        for char in word:
            if columns(rows[-1] + char) > width:
                rows.append("")
            rows[-1] += char
    return rows


def whole_line(text: str, width: int) -> list:
    """An indented line, with nothing cut off: what does not fit goes on the next row, a little further in."""
    if columns(text) <= width:
        return [text]
    indent = min(len(text) - len(text.lstrip()), width // 2)
    first, *more = wrap(text.strip(), max(1, width - indent - 2))
    return [" " * indent + first, *(" " * (indent + 2) + row for row in more)]


def margins() -> tuple:
    """(columns at each side, rows above and below) that the full-screen view keeps free. Small windows need every cell."""
    size = shutil.get_terminal_size()
    themed = getattr(LOCAL, "browser", None) and not os.environ.get("NO_COLOR")
    return (2, 1) if themed and size.columns >= 80 and size.lines >= 26 else (0, 0)


def edge_room() -> str:
    """A free column for the bright edge of a highlighted row. A window with margins has it there."""
    return "" if margins()[0] else " "


def view_size() -> os.terminal_size:
    """The room a screen has, inside its margins. `screen` adds them, and `Keyboard` takes them off a click."""
    size, (side, edge) = shutil.get_terminal_size(), margins()
    return os.terminal_size((size.columns - 2 * side, size.lines - 2 * edge))


class Chrome(str):
    """A header or footer row."""


class Keys(Chrome):
    """The keys at the bottom. Each one is drawn as a key cap, and a click on it presses it."""

    spans: tuple = ()  # (first column, last column, key)


TAP_WAIT = 0.5  # seconds in which a second click is a double click, as in Browser.twice


class Rule(Chrome):
    """A line between the header or the keys and the rest."""


class Selected(str):
    """A selection whose background runs to the edge of the window."""


class Attention(str):
    """An unselected row that needs attention, filled with attentionBg."""


SGR = themes.SGR


def themed_row(line: str, theme: themes.ThemeTokens, truecolor: bool, width: int, side: int = 0, down: float = 0.0,
               footer: bool = False) -> str:
    """One row painted to the edge of the window. `down` is how far down it is, for themes with a gradient."""
    if isinstance(line, Rule):
        return themes.accent_rule(theme, truecolor, width, footer)
    kind = ("selected" if isinstance(line, Selected)
            else "attention" if isinstance(line, Attention)
            else "footer" if isinstance(line, Keys) or footer
            else "chrome" if isinstance(line, Chrome)
            else "canvas")
    text = themes.answers_line(theme, truecolor) if line == ANSWERS else line
    base_sgr, left_edge, rendered = themes.row_style(text, theme, truecolor, kind, side)
    room = " " * max(0, width - 2 * side - columns(SGR.sub("", line)))
    right_edge = (base_sgr + " " * side) if side else ""
    row = "\033[0m" + base_sgr + "\033[K" + base_sgr + left_edge + base_sgr + rendered + "\033[0m" + base_sgr + room + right_edge
    return themes.with_gradient(row, theme, truecolor, width, kind, down, columns)


def keycaps_at(lines: list, side: int) -> None:
    """Note where each key is drawn, so that `Keyboard` can turn a click on it into the key."""
    found = {row: tuple((start + side, end + side, key) for start, end, key in line.spans)
             for row, line in enumerate(lines, start=1) if isinstance(line, Keys) and line.spans}
    if found != getattr(LOCAL, "keycaps", None):
        LOCAL.keycaps, LOCAL.keycaps_since = found, time.monotonic()


def screen(lines: list) -> None:
    # Clicks are matched by row, so a frame must never scroll. Wrapping is switched off in the view.
    size = shutil.get_terminal_size()
    side, edge = margins()
    lines = lines[:size.lines - 2 * edge]
    browser = getattr(LOCAL, "browser", None)
    LOCAL.size = size if browser else None
    if browser and not themes.no_color():
        truecolor = themes.is_truecolor()
        theme = browser.current_theme()
        if edge:  # the keys go to the bottom of the window, under a line
            split = len(lines)
            while split and isinstance(lines[split - 1], Keys):
                split -= 1
            body, keys = lines[:split], lines[split:]
            room = size.lines - 2 * edge - len(lines)
            if keys and room:
                keys, room = [Rule(), *keys], room - 1
            lines = [Chrome() if body and isinstance(body[0], Chrome) else "", *body, *[""] * room, *keys, Chrome() if keys else ""]
            if len(lines) > 3 and isinstance(lines[2], Chrome) and not isinstance(lines[2], Rule) and not lines[3]:
                lines[3] = Rule()  # under a header of two rows
        lines = [*lines, *[""] * (size.lines - len(lines))]
        keycaps_at(lines, side)
        ends = next((at for at, line in enumerate(lines) if isinstance(line, Keys)), len(lines))
        rows = [themed_row(line, theme, truecolor, size.columns, side, at / max(1, size.lines - 1),
                           footer=at >= ends - 1 and isinstance(line, Chrome)) for at, line in enumerate(lines)]
        frame = "\033[H" + "\n".join(rows)
    else:
        keycaps_at(lines if browser else [], 0)
        if browser:  # NO_COLOR keeps bold, underlining and selection, in the terminal's own colors.
            plain_lines = []
            for line in lines:
                def uncolored(match: re.Match) -> str:
                    codes = [code for code in match[1].split(";") if code in ("0", "1", "4", "7", "22", "24")]
                    return "\033[" + ";".join(codes) + "m" if codes else ""

                cleaned = SGR.sub(uncolored, line)
                if isinstance(line, Selected) and "\033[7m" not in cleaned:
                    cleaned = f"\033[7m{cleaned}\033[0m"
                plain_lines.append(cleaned)
            lines = plain_lines
        frame = ("\033[0m" if browser else "") + "\033[H" + "\033[K\n".join(lines) + "\033[K\033[J"
    if (size, frame) != getattr(LOCAL, "frame", None):
        LOCAL.frame = (size, frame)
        eprint(frame, end="")


def drive_has(path: Path, item: dict, size: int) -> int:
    """Bytes Drive confirms it holds for this queued file. 0 when unsure.

    A copy or a replacement picks its session only once it sees what is in Drive, so it counts as 0.
    """
    if item.get("conflict"):
        return 0
    uri = load_sessions().get(session_key(path, item["folder_id"]))
    if not uri:
        return 0
    try:
        return query_session(google_url(uri), size, quick=True)[0]
    except (SystemExit, SessionExpired, OSError, http.client.HTTPException):
        return 0


VIEW_OPTIONS = "Enter to fix"


class Uploads:
    """Files waiting to go up. One item at a time, on its own thread, saved between runs."""

    def __init__(self, auth: Auth):
        self.auth = auth
        self.path = APP_DIR / "queue.json"
        self.items = self.saved()
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.current = None
        self.closing = False
        self.frozen = False  # nothing new starts while the account is changing
        self.progress = self.message = self.holding = self.trouble = ""
        self.doubted: set = set()  # files of the current item that failed their check
        self.verified: set = set()  # files of the current item found in Drive with the same contents
        self.unchecked: set = set()  # files of the current item skipped without comparing
        self.copied: list = []  # names used in Drive for numbered copies
        self.replaced: list = []  # files of the current item that replaced one in Drive
        self.warning = ""
        self.held = None  # (item id, when to look again) while the daily limit is full
        self.changed: list = []  # Drive folders that gained files
        self.shared = SharedList(self)
        self.thread = threading.Thread(target=self.work, daemon=True)

    def saved(self) -> list:
        items = load_json(self.path, [])
        # Anything left from last time waits for a key press.
        for item in items:
            if item["status"] in ("waiting", "uploading"):
                item["status"] = "paused"
            if item.get("recheck") is True:  # from an unreleased version: no file names to go on
                del item["recheck"]
        return items

    def reload(self) -> None:
        """After a late sign-in: only what the sign-in left on disk, never what was in memory before it."""
        with self.lock:
            self.clear()
            self.items = self.saved()
            self.shared.forget(fresh=not self.path.exists())

    def listed(self) -> list:
        """This computer's uploads, then the ones on the account's other computers."""
        return self.items + self.shared.items

    def clear(self) -> None:
        """Forget everything that belonged to the account that just left."""
        with self.lock:
            self.items, self.changed, self.held, self.current = [], [], None, None
            self.progress = self.message = self.holding = self.trouble = self.warning = ""
            self.doubted, self.verified, self.unchecked = set(), set(), set()
            self.copied, self.replaced = [], []
            self.shared.forget()

    def save(self) -> None:
        with STATE_LOCK:
            save_json(self.path, self.items)
            self.trouble = ""
        self.shared.wake.set()

    def add(self, paths: list, folder_id: str, location: str) -> int:
        added = 0
        with self.lock:
            for path in paths:
                queued = any(
                    item["path"] == str(path) and item["folder_id"] == folder_id
                    and item["status"] in ("waiting", "uploading", "paused")
                    for item in self.items
                )
                if queued:
                    continue
                size = tree_size(path)[1]
                earlier = sorted({
                    name
                    for item in self.items
                    if item["path"] == str(path) and item["folder_id"] == folder_id
                    for name in item.get("recheck") or ()
                })
                self.items.append(
                    {"recheck": earlier,
                     "id": secrets.token_hex(6), "path": str(path), "folder_id": folder_id,
                     "location": location, "size": size, "status": "waiting", "detail": ""}
                )
                added += 1
            self.save()
        self.wake.set()
        return added

    def next_waiting(self):
        if self.closing or self.frozen or not self.shared.counted():
            return None
        return next((item for item in self.items if item["status"] == "waiting"), None)

    def when_it_fits(self, item: dict) -> float:
        """0 to start now. Called without the lock: it may read the disk or ask Drive."""
        path = Path(item["path"])
        try:
            if path.is_dir():
                need = item.get("need", 1)  # each file is budgeted as the folder uploads
                name = item.get("need_file")  # read once: resuming clears it from another thread
                if name:
                    blocked = Path(name)
                    need = min(need, blocked.stat().st_size) if blocked.is_file() else 1
                return room_at(need)
            size = path.stat().st_size
        except OSError:
            return 0  # unplugged: the upload itself reports it
        later = room_at(size)
        if later <= time.time():
            return later
        return room_at(size - drive_has(path, item, size))

    def take(self):
        with self.lock:
            item = self.next_waiting()
            if not item:
                self.holding, self.held = "", None
                return None
            if self.held and self.held[0] == item["id"] and time.time() < self.held[1]:
                return None
        later = self.when_it_fits(item)
        with self.lock:
            if item is not self.next_waiting():
                return None  # paused, moved or removed meanwhile
            if later > time.time():
                clock = time.strftime("%a %H:%M", time.localtime(later))
                self.holding = f"Google's 750 GB daily limit reached. Next upload starts around {clock}."
                self.held = (item["id"], min(later, time.time() + 300))
                return None
            self.holding, self.held = "", None
            STOP.clear()
            self.current = item
            self.progress = self.message = ""
            self.doubted, self.verified, self.unchecked, self.warning = set(), set(), set(), ""
            self.copied, self.replaced = [], []
            item["status"], item["detail"] = "uploading", ""
            self.save()
            return item

    def work(self) -> None:
        while not self.closing:
            try:
                item = self.take()
            except OSError as exc:
                with self.lock:
                    if self.current:
                        self.current["status"], self.current = "waiting", None
                self.trouble = f"Couldn't save your uploads list: {exc}"
                item = None
            if not item:
                with self.lock:
                    if self.trouble and not (self.frozen or self.closing):
                        try:
                            self.save()
                        except OSError:
                            pass  # still broken; the warning stays up
                if self.wake.wait(1):
                    self.held = None  # something changed: look again
                self.wake.clear()
                continue
            status, detail = "done", ""
            try:
                path = Path(item["path"])
                if not path.exists():
                    raise SystemExit("Not found. Reconnect its drive and retry, or add it again if it moved.")
                item["size"] = tree_size(path)[1]
                recheck = frozenset(item.get("recheck") or ())
                conflict = item.get("conflict", "")
                approved = frozenset(item.get("approved", ()))  # in the queue, only what was shown
                if upload_dropped(self.auth, item["folder_id"], path, recheck, conflict, approved) == "skipped":
                    detail = self.already_there(path.is_dir())
                elif self.unchecked:
                    detail = f"{plural(len(self.unchecked), 'file')} already in Drive, contents not checked"
                item["unchecked"] = bool(self.unchecked)
                item.pop("recheck", None)
                ended = self.outcome()  # what it ended up as in Drive
                if ended:
                    detail = f"{ended}; {detail}" if self.unchecked else ended
            except KeyboardInterrupt:
                status = "waiting"
                detail = " ".join(self.progress.split("  ")[:2])  # how far it got
            except Clash as exc:
                status, detail = "failed", str(exc)
                item["ask"] = "check" if exc.failed_check else "differs"
                item["targets"] = exc.targets
            except NoRoom as exc:
                status, detail = "waiting", str(exc)
                item["need"], item["need_file"] = exc.needed, str(exc.path)
            except (SystemExit, Exception) as exc:
                status, detail = "failed", " ".join(scrub(str(exc) or type(exc).__name__).split())
                if path.is_dir() and self.message:
                    detail = f"{detail} {self.message}"
                if "750 GB" in detail and not isinstance(exc, (Mismatch, FolderFailed)):
                    status = "paused"
                    self.hold_all()
            try:
                record_sent(0, flush=True)
            except OSError as exc:
                self.trouble = f"Couldn't save your 24-hour upload total: {exc}"
            with self.lock:
                if status == "waiting" and item["status"] == "paused":
                    status = "paused"  # interrupted because the user paused it
                if self.warning:
                    detail = " ".join(f"{self.warning} {detail}".split())
                item["status"], item["detail"] = status, detail
                item["ended_at"] = time.time()
                if self.doubted:
                    item["recheck"] = sorted(self.doubted | set(item.get("recheck") or ()))
                self.current = None
                self.changed.append(item["folder_id"])
                STOP.clear()
                try:
                    self.save()
                except OSError as exc:
                    self.trouble = f"Couldn't save your uploads list: {exc}"

    def already_there(self, folder: bool) -> str:
        """What can honestly be said when nothing needed sending."""
        if self.unchecked:
            if self.verified:
                return f"already in Drive, {len(self.verified)} checked and matching, the rest not checked"
            return "already in Drive, contents not checked"
        if self.verified:
            return "already in Drive and matches your original"
        return "already in Drive"

    def outcome(self) -> str:
        """What happened in Drive beyond a plain upload, in the words shown on the line."""
        parts = []
        if len(self.copied) == 1:
            parts.append(f'saved in Drive as "{self.copied[0]}"')
        elif self.copied:
            parts.append(f"{len(self.copied)} files saved in Drive as numbered copies")
        if self.replaced:
            count = len(self.replaced)
            parts.append("replaced the file in Drive" if count == 1 else f"{count} files replaced in Drive")
        return ", ".join(parts)

    @property
    def paused(self) -> bool:
        """True when everything left is paused."""
        statuses = {item["status"] for item in self.items}
        return "paused" in statuses and not statuses & {"waiting", "uploading"}

    def toggle(self, item: dict) -> None:
        """Pause or resume one item. The next one takes over while it is paused."""
        with self.lock:
            if item["status"] == "paused":
                item["status"] = "waiting"
                item.pop("need", None), item.pop("need_file", None)
            elif item["status"] in ("waiting", "uploading"):
                item["status"] = "paused"
                if item is self.current:
                    STOP.set()  # it keeps its place and continues later
            self.save()
        self.wake.set()

    def hold_all(self) -> None:
        with self.lock:
            for item in self.items:
                if item["status"] == "waiting":
                    item["status"] = "paused"

    def resume_all(self) -> int:
        """Everything paused waits its turn again. Returns how many."""
        with self.lock:
            held = [item for item in self.items if item["status"] == "paused"]
            for item in held:
                item["status"] = "waiting"
                item.pop("need", None), item.pop("need_file", None)
            self.save()
        self.wake.set()
        return len(held)

    def toggle_all(self) -> None:
        with self.lock:
            self.resume_all() if self.paused else self.pause_all()

    def pause_all(self) -> None:
        with self.lock:
            self.hold_all()
            if self.current:
                self.current["status"] = "paused"
                STOP.set()
            self.save()
        self.wake.set()

    def move(self, item: dict, step: int) -> int:
        """Change the order. Returns where the item ends up."""
        with self.lock:
            if item not in self.items:  # cleared on another computer a moment ago
                return 0
            here = self.items.index(item)
            there = max(0, min(len(self.items) - 1, here + step))
            self.items[here], self.items[there] = self.items[there], self.items[here]
            self.save()
            return there

    def remove(self, item: dict) -> None:
        with self.lock:
            if item is self.current:
                STOP.set()
            if item in self.items:
                self.items.remove(item)
            self.save()

    def retry(self, item: dict, conflict: str = "") -> None:
        with self.lock:
            if item["status"] == "failed":
                if conflict:
                    item["conflict"] = conflict
                if conflict == "replace":
                    item["approved"] = sorted(set(item.get("approved", ())) | set(item.get("targets", ())))
                item.pop("ask", None)
                item["status"], item["detail"] = "waiting", ""
                item.pop("need", None), item.pop("need_file", None)
                self.save()
        self.wake.set()

    def same_question(self, item: dict) -> list:
        """The other uploads that one answer covers: those stopped on the same plain question."""
        with self.lock:
            return [other for other in self.items if item.get("ask") == "differs" and other is not item
                    and other["status"] == "failed" and other.get("ask") == "differs"]

    def clear_done(self) -> None:
        with self.lock:
            self.shared.clear_done()
            self.items = [item for item in self.items if item["status"] != "done"]
            self.save()

    def close(self) -> None:
        with self.lock:
            self.closing = True
            if self.current:
                STOP.set()
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join()  # the window lock is held until nothing can send or save
        self.shared.close()

    def summary(self) -> str:
        with self.lock:  # both counts from the same moment
            count = {status: sum(item["status"] == status for item in self.listed())
                     for status in ("uploading", "waiting", "paused", "done", "failed")}
            review = sum(needs_choice(item) for item in self.items)
        count["failed"] -= review
        count["to review"] = review
        text = ", ".join(f"{number} {status}" for status, number in count.items() if number) or "none yet"
        return text

    def line(self, item: dict) -> str:
        if "computer" in item:  # already printable
            state = f"{item['status']} on {item['computer']}" + (f": {item['detail']}" if item["detail"] else "")
            return f"{item['path']}  ({human(item['size'])})  {state}"
        name = printable(Path(item["path"]).name) + ("/" if Path(item["path"]).is_dir() else "")
        state = item["status"]
        if item is self.current:
            state = self.progress or self.message or "starting"
            return f"{name}  {state}"
        elif needs_choice(item):
            folder = item["location"].split(" / ")[-1]
            if item["ask"] == "check":
                why = f'Keep your original. The copy in "{folder}" doesn\'t match it.'
            elif Path(item["path"]).is_dir():
                why = f'"{folder}" already has files with some of these names.'
            else:
                why = f'"{folder}" already has a file with this name.'
            state = f"Needs attention · {why} {VIEW_OPTIONS}"
        elif item["detail"]:
            if state == "done" and item.get("unchecked"):
                state = "done (not checked)"  # said first, so a narrow window cannot cut it off
            state = f"Failed · {item['detail']} [Enter: Retry / Copy]" if state == "failed" else f"{state}: {item['detail']}"
        return f"{name}  ({human(item['size'])})  {state}"

    def color_of(self, item: dict) -> str:
        if item is self.current:
            return "primary"
        if needs_choice(item):
            return "attention"
        if item["status"] == "done" and item.get("unchecked"):
            return "textMuted"
        return {"done": "verified", "failed": "error", "paused": "attention", "waiting": "textMuted", "uploading": "primary"}.get(item["status"], "")

    def mark_of(self, item: dict) -> str:
        """One sign for how it is going, so the color is not the only thing that says it."""
        if item is self.current:
            return "\u2191"
        return "!" if needs_choice(item) else {"done": "\u2713", "failed": "\u2715"}.get(item["status"], " ")

    def rows_for(self, item: dict, width: int, short: bool = False, bg: str = "bg") -> list:
        """The item as screen rows. One that needs a choice or failed wraps, so what to do is never cut off."""
        whole_story = needs_choice(item) or (item["status"] == "failed" and not short)
        text, color = self.line(item), self.color_of(item)
        current = item is self.current and "computer" not in item
        marker = "  " if current else f"  ({human(item['size'])})  "
        if current:
            state = self.progress or self.message or "starting"
            if text.endswith(marker + state):
                name = text[: -(len(marker) + len(state))]
            else:
                name, _, state = text.partition(marker)
        else:
            name, _, state = text.partition(marker)
        if not whole_story and columns(text) > width and len(name) > 12:
            # Shorten the file name before the message: the message is what matters.
            keep = max(11, width - columns(marker + state) - 1)
            name = f"{clip(name, keep)}…"
            text = f"{name}{marker}{state}"
        elif whole_story and not needs_choice(item) and columns(name) > max(24, width // 2):
            name = f"{clip(name, max(24, width // 2) - 1)}\u2026"
            text = f"{name}{marker}{state}"  # the reason needs the room
        start = len(name) + len(marker)
        if not whole_story or item is self.current:
            text = clip(text, width)
            rows = [text[:start] + paint(text[start:], color, bg=bg)]
            if current and not short:
                matched = re.match(r"(\d+(?:\.\d+)?)%", state)
                if matched:
                    bar_width = max(10, min(60, width - 2))
                    rows.append(themes.progress_bar(float(matched.group(1)) / 100.0, bar_width, current_theme(), themes.is_truecolor()))
            return rows
        # Non-breaking spaces keep the words to click together on one row.
        whole = text.replace(VIEW_OPTIONS, VIEW_OPTIONS.replace(" ", "\xa0"))
        parts = [part.replace("\xa0", " ") for part in wrap(whole, max(24, width))]
        if start < len(parts[0]):
            parts = [parts[0][:start] + paint(parts[0][start:], color, bg=bg), *(paint(part, color, bg=bg) for part in parts[1:])]
        else:
            parts = [parts[0], *(paint(part, color, bg=bg) for part in parts[1:])]
        return [underline(part, VIEW_OPTIONS) for part in parts]


class SharedList:
    """The uploads list and daily count, kept the same on every computer signed in to one account.

    Each computer writes only its own small file in the account's My Drive and reads the others'.
    Only what the list shows is written. Uploading never waits for this, and never depends on it.
    """

    EVERY = 60  # seconds between looks at the other computers
    MARK = "driveTunnel"  # a private label on the files; other apps cannot see it

    def __init__(self, uploads):
        self.uploads = uploads
        self.items: list = []  # what the other computers list, and finished ones from before a sign-out
        self.trouble = ""
        self.wake = threading.Event()
        self.busy = threading.Lock()  # held for a whole pass, and while the account changes
        self.closing = False
        self.deadline = 0.0
        self.forget(fresh=not uploads.path.exists())
        self.thread = threading.Thread(target=self.work, daemon=True)

    def forget(self, fresh: bool = True) -> None:
        """Start again, for another account."""
        self.items, self.trouble = [], ""
        self.fresh = fresh  # this computer's list was emptied by signing out, not by the person
        self.kept: list = []  # finished uploads from this computer's own file that its queue no longer has
        # Finished uploads of other computers that were cleared here, until they agree. Gone with the account.
        self.cleared = set(load_json(self.uploads.path.with_name("cleared.json"), []))
        self.gone: set = set()  # and everything any computer cleared
        self.started = time.monotonic()
        self.file_id = ""
        self.own: set = set()  # what this computer's file lists
        self.read_own = False
        self.seen: dict = {}  # file id: (md5, contents)
        self.written, self.written_sent, self.written_at = None, {}, 0.0
        with STATE_LOCK:
            OTHER_SENT.clear()

    def counted(self) -> bool:
        """Whether the other computers' share of the daily limit is known, or not coming soon."""
        waiting = self.thread.is_alive() and sharing() and not (self.read_own or self.trouble)
        return not waiting or time.monotonic() - self.started > 20

    def work(self) -> None:
        while not self.closing:
            with self.busy:
                if not self.uploads.frozen:
                    self.sync()
            if self.wake.wait(self.EVERY) and not self.closing:
                time.sleep(1)  # several changes in a row are one write
            self.wake.clear()

    def sync(self, leaving: bool = False) -> None:
        if not self.uploads.auth or not sharing():  # signed out, or not wanted
            return
        self.deadline = time.monotonic() + (10 if leaving or self.closing else 60)
        try:
            self.read()
            self.write(leaving)
            self.trouble = ""
        except (SystemExit, OSError, http.client.HTTPException, ValueError, KeyError, TypeError,
                AttributeError):
            self.trouble = "Can't update the list from your other computers right now. Uploads still work."

    def close(self) -> None:
        self.closing = True
        self.wake.set()
        if self.thread.is_alive():
            self.thread.join(5)
            if not self.thread.is_alive():
                last = threading.Thread(target=self.sync, daemon=True)
                last.start()
                last.join(5)  # no internet: the others find out next time

    def ask(self, url: str, method: str = "GET", body: dict | None = None, missing: bool = False):
        """One exchange with Drive, as JSON. None if the file is gone and that is allowed."""
        if time.monotonic() > self.deadline:
            raise OSError("out of time")
        status, _headers, payload = self.uploads.auth.call(url, method, body, retry=False, timeout=10, patient=False)
        if missing and status == 404:
            return None
        if status not in (200, 201):
            raise GoogleError(status, payload)
        return json.loads(payload.decode() or "{}")

    def read(self) -> None:
        me, records, page = computer_id(), [], ""
        while True:
            params = {
                "q": f"appProperties has {{ key='{self.MARK}' and value='uploads' }} and 'me' in owners and trashed = false",
                "fields": "nextPageToken, files(id, md5Checksum, size, shared, appProperties)", "pageSize": "100", "spaces": "drive",
            }
            if page:
                params["pageToken"] = page
            reply = self.ask(f"{API}/files?{urllib.parse.urlencode(params)}")
            records += reply.get("files", [])
            page = reply.get("nextPageToken")
            if not page:
                break
        others, seen, private = {}, {}, {file["id"] for file in records if not file.get("shared")}
        for file in records:
            mine = file["appProperties"].get("computer") == me
            if mine:
                if not file.get("shared"):
                    self.file_id = self.file_id or file["id"]
                if self.read_own or file["id"] != self.file_id:
                    continue
            elif file.get("shared"):  # that computer has started a private one
                continue
            if int(file.get("size", 0)) > 5_000_000:
                continue
            known = self.seen.get(file["id"])
            if known and known[0] == file.get("md5Checksum"):
                record = known[1]
            else:
                try:
                    record = shared_record(self.ask(f"{API}/files/{file['id']}?alt=media"))
                except (ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError):  # changed by hand, or half written
                    record = shared_record({})
            if mine:
                self.kept = [item for item in record["items"] if item["status"] == "done" and (self.fresh or item["kept"])]
                self.own = {item["id"] for item in record["items"]}
                self.cleared |= record["cleared"]
            else:
                seen[file["id"]] = (file.get("md5Checksum"), record)
                computer = file["appProperties"].get("computer", file["id"])
                if computer not in others or others[computer]["updated"] < record["updated"]:
                    others[computer] = record
        if self.file_id not in private:  # deleted or shared since: write() looks again and starts another
            self.written = None
        self.seen = seen
        self.show(list(others.values()))
        self.read_own = True  # last: from here on uploads may start, with the others' bytes counted

    def discard(self) -> tuple:
        """Move this computer's own file to the Drive trash: (how many were moved, how many older ones stay).

        One that the person has shared is no longer the list in use, and stays.
        """
        found, page = [], ""
        self.deadline = time.monotonic() + 30
        params = {
            "q": f"appProperties has {{ key='{self.MARK}' and value='uploads' }} and "
                 f"appProperties has {{ key='computer' and value='{computer_id()}' }} and 'me' in owners and trashed = false",
            "fields": "nextPageToken, files(id, shared, appProperties)", "spaces": "drive"}
        while True:
            reply = self.ask(f"{API}/files?{urllib.parse.urlencode({**params, **({'pageToken': page} if page else {})})}")
            found += [file["id"] for file in reply.get("files", [])
                      if file["appProperties"].get("computer") == computer_id() and not file.get("shared")]
            page = reply.get("nextPageToken")
            if not page:
                break
        if not found:
            return 0, 0
        file_id = self.file_id if self.file_id in found else found[0]  # the one in use, and only that one
        self.ask(f"{API}/files/{file_id}?fields=id", "PATCH", {"trashed": True})
        return 1, len(found) - 1

    def show(self, others: list) -> None:
        now, sent, listed = time.time(), {}, []
        with self.uploads.lock:
            self.gone = self.cleared.union(*(record["cleared"] for record in others))
            for record in others:
                for minute, count in record["sent"].items():
                    sent[minute] = sent.get(minute, 0) + count
                quiet = now - record["updated"]
                for item in record["items"]:
                    if item["status"] in ("uploading", "waiting") and quiet > 600:
                        item = {**item, "status": "paused"}  # that computer was closed or lost its connection
                    if item["status"] == "done" or quiet < 30 * 86400:
                        listed.append({**item, "computer": record["name"]})
            mine = {item["id"] for item in self.uploads.items}
            self.kept = [item for item in self.kept if item["id"] not in mine and item["id"] not in self.gone]
            listed += [{**item, "computer": "this computer"} for item in self.kept]
            listed = [item for item in listed if item["status"] != "done" or item["id"] not in self.gone]
            self.items = sorted(listed, key=lambda item: (item["status"] == "done", item["ended_at"]))
            left = [item for item in self.uploads.items if item["status"] != "done" or item["id"] not in self.gone]
            if len(left) < len(self.uploads.items):
                self.uploads.items = left
                self.uploads.save()
            # Once no computer lists it any more, there is nothing left to remember.
            self.remember(self.cleared & self.own.union(*({item["id"] for item in record["items"]} for record in others)))
        with STATE_LOCK:
            OTHER_SENT.clear()
            OTHER_SENT.update(sent)

    def clear_done(self) -> None:
        """Finished uploads on the list now go from it everywhere. Saved, in case Drive can't be reached yet."""
        done = {item["id"] for item in self.items if item["status"] == "done"}
        self.kept = []
        self.items = [item for item in self.items if item["status"] != "done"]
        self.remember(self.cleared | done)

    def remember(self, cleared: set) -> None:
        if cleared != self.cleared:
            self.cleared = cleared
            with STATE_LOCK:
                save_json(self.uploads.path.with_name("cleared.json"), sorted(cleared))

    def write(self, leaving: bool) -> None:
        """Say what this computer lists. `leaving`: its unfinished uploads are about to be forgotten."""
        with self.uploads.lock:
            items = [self.entry(item) for item in self.uploads.items]
            if leaving:
                items = [{**item, "kept": True} for item in items if item["status"] == "done"]
            items = [{**item, "kept": True} for item in self.kept] + items
            cleared = sorted(self.cleared)
        done = [item for item in items if item["status"] == "done"]
        items = [item for item in items if item["status"] != "done"][:300] + done[-300:]  # well under the size read() accepts
        steady = [[item for key, item in entry.items() if key != "progress"] for entry in items], cleared
        with STATE_LOCK:
            sent = usage_buckets()
        # Waiting counts too: without a sign of life the others would show this computer as closed.
        alive = any(item["status"] in ("uploading", "waiting") for item in items)
        more = any(count > self.written_sent.get(minute, 0) for minute, count in sent.items())
        due = leaving or self.closing or time.time() - self.written_at > 120
        if steady == self.written and not (due and more) and not (due and alive):
            return
        name = computer_name()
        if self.file_id:
            there = self.ask(f"{API}/files/{self.file_id}?fields=id,trashed,shared", missing=True)
            if not there or there.get("trashed") or there.get("shared"):  # never write where others can read
                self.file_id = ""
        if not self.file_id:
            self.file_id = self.ask(f"{API}/files?fields=id", "POST", {
                "name": f"Drive Tunnel uploads - {name}.json", "mimeType": "application/json",
                "description": "Drive Tunnel keeps your uploads list the same on all your computers with this file.",
                "appProperties": {self.MARK: "uploads", "computer": computer_id()},
            })["id"]
        self.ask(f"{UPLOAD}/{self.file_id}?uploadType=media&fields=id", "PATCH",
                 {"name": name, "updated": time.time(), "cleared": cleared, "items": items, "sent": sent})
        self.written, self.written_sent, self.written_at = steady, sent, time.time()
        self.own = {item["id"] for item in items}

    def entry(self, item: dict) -> dict:
        status, detail, progress = item["status"], item["detail"], ""
        if self.closing and status in ("uploading", "waiting"):
            status = "paused"
        if item is self.uploads.current:
            progress = " ".join(self.uploads.progress.split("  ")[:2])
        if needs_choice(item):
            detail = "needs an answer there"
        path = Path(item["path"])
        return {"id": item["id"], "path": path.name + ("/" if path.is_dir() else ""), "size": item["size"],
                "location": item["location"][:300], "status": status, "detail": detail[:300], "progress": progress,
                "ended_at": item.get("ended_at", 0), "unchecked": bool(item.get("unchecked")), "kept": False}


def shared_record(data: dict) -> dict:
    """Another computer's file, with nothing in it taken on trust."""
    now = time.time()
    items = []
    for item in data.get("items", []):
        if item["status"] not in ("uploading", "waiting", "paused", "done", "failed"):
            continue
        items.append({
            **{key: printable(str(item.get(key, "")))[:2000] for key in ("id", "path", "location", "status")},
            "detail": printable(str(item.get("progress") or item.get("detail") or ""))[:2000],
            "size": min(10**15, max(0, int(item["size"]))), "ended_at": min(now, float(item.get("ended_at", 0))),
            "unchecked": bool(item.get("unchecked")), "kept": bool(item.get("kept")),
        })
    return {
        "name": printable(str(data.get("name") or "another computer"))[:40],
        "updated": min(now, float(data.get("updated", 0))), "cleared": {str(one) for one in data.get("cleared", [])},
        "items": items,
        "sent": {str(int(minute)): min(10**13, max(0, int(count))) for minute, count in data.get("sent", {}).items()
                 if int(minute) * 60 <= now + 60},
    }


def computer_id() -> str:
    """A random label for this computer, made once. It says nothing about it."""
    with STATE_LOCK:
        config = load_config()
        if not config.get("computer_id"):
            config["computer_id"] = secrets.token_hex(8)
            save_json(CONFIG_PATH, config)
        return config["computer_id"]


def computer_name() -> str:
    """The name in System Settings, such as "Office Mac mini"."""
    name = ""
    if sys.platform == "darwin":
        try:
            name = subprocess.run(["scutil", "--get", "ComputerName"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            pass
    return name.strip() or platform.node() or "another computer"


def printable(text: str) -> str:
    """A name on one screen row: a line break or control code in it must not move the rows."""
    return "".join(char if char.isprintable() else "?" for char in text)


def needs_choice(item: dict) -> bool:
    """Stopped on a question for the person, which is not the same as having failed."""
    return bool(item["status"] == "failed" and item.get("ask"))


def numbered_copy(path: Path) -> str:
    return "new copies marked (2)" if path.is_dir() else f'"{path.stem} (2){path.suffix}"'


def clash_detail(item: dict) -> str:
    return printable(item["detail"].replace(" Press R to choose.", "").replace(" Press r to choose.", ""))


def replace_question(items: list) -> str:
    targets = [target for each in items for target in each.get("targets") or ()]
    if len(targets) == 1:
        name = printable(Path(targets[0].rsplit("|", 2)[0]).name)  # a file name may hold "|"
        return f'Are you sure you want to replace "{name}" in Drive with yours?'
    return f"Are you sure you want to replace {len(targets)} files in Drive with yours?"


def leaving_warning(unfinished: int, shared: bool) -> str:
    """Said above the account choices, before anyone acts."""
    return ("Signing out or switching accounts clears your uploads list on this Mac. "
            "Your files on this Mac and in Google Drive are never deleted.")


def today_quota() -> tuple[str, str]:
    """(line, color). Amber only after half of Google's daily upload limit."""
    used = sent_last_day()
    line = f"Today: {used / 1e9:.0f} / {DAILY_LIMIT / 1e9:.0f} GB"
    return line, ("attention" if used > DAILY_LIMIT / 2 else "textMuted")


COMMANDS = (
    ("/account", "Open Account and shared uploads settings"),
    ("/clear", "Clear finished uploads from the list (files are never deleted)"),
    ("/pause-all", "Pause the entire upload queue"),
    ("/resume-all", "Resume the entire upload queue"),
    ("/rules", "View or replace the naming rules file"),
    ("/themes", "Choose a color theme for this Mac"),
    ("/undo", "Put back the last sort of the highlighted folder"),
    ("/help", "Open the keyboard and mouse reference"),
)


def plural(number: int, word: str) -> str:
    return f"{number} {word}" if number == 1 else f"{number} {word}s"


def tree_size(path: Path) -> tuple[int, int]:
    """(number of files, bytes) that would be sent for a file or folder."""
    if not path.is_dir():
        return 1, path.stat().st_size
    sizes = [item.stat().st_size for item in iter_local_files(path)]
    return len(sizes), sum(sizes)


def only_window():
    """Two windows working one queue would send everything twice."""
    secure_dir()
    handle = (APP_DIR / "view.lock").open("w")
    try:
        import fcntl
    except ImportError:  # no full-screen view on this system either
        return handle
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("Drive Tunnel is already open in another window. Use that window, or close it and try again.") from None
    return handle


ACTS_ON_ONE = (" ", "\n", "\r", "MOVE_UP", "MOVE_DOWN", "[", "]", "u", "d", "r", "x", "\x7f", "\b", "DELETE")  # keys for the selected upload


OPENS = "\u25b8 "  # before a name that opens
ANSWERS = "Y  Yes       N  No"  # columns 1 to 6 and 14 to 18
CLICK_WAIT = 0.4  # seconds before a click on a new question counts


def question(title: str, told: list, width: int) -> tuple:
    """(lines, the rows that answer): what is going on first, then the question, then Y and N on the last row."""
    head = [f"\033[1m{row}\033[0m" for row in wrap(title, width)]
    height = view_size().lines
    if len(head) > max(1, height - 2):
        head = head[:max(1, height - 3)] + ([paint("\u2026", "textMuted")] if height > 3 else [])
    room = height - len(head) - 3  # the answers are always on screen
    if len(told) > room:
        told = told[:max(0, room - 1)] + ([paint("\u2026", "textMuted")] if room > 0 else [])
    lines = [*told, *([""] if told else []), *head, ANSWERS]
    return lines, len(lines)


def clicked(answers: int, value: str) -> str:
    """The answer under a click, when the answers are on that row. The space around the words is not one."""
    try:
        column, row = (int(part) for part in value.split(";"))
    except ValueError:
        return ""
    if row != answers:
        return ""
    return "y" if 1 <= column <= 6 else "n" if 14 <= column <= 18 else ""


class Browser:
    """One screen: move through your drives, drop files into the folder you are in."""

    def __init__(self, auth: Auth, account: str, keyboard: Keyboard, uploads: Uploads):
        self.auth = auth
        self.uploads = uploads
        self.chosen = 0  # selected queue item on the upload screen
        self.drawn: tuple = ()  # (its row, its id, whose it is) as last shown: another computer can change the list meanwhile
        self.following = True  # the selection stays on what is uploading until the person moves it
        self.quit_asked = False
        self.signed_out = False
        self.leftover = ""  # what signing out could not clear
        self.setup = False  # True on step 3 of the first start: choosing the upload folder
        self.welcome = False  # True once that is done, until the first upload is added
        self.update = ""  # a newer version, once GitHub has answered
        self.clicks: dict = {}  # screen row -> what a click there does
        self.searching = False  # True: every letter typed goes to the search
        self.keyboard_closed = False
        self.remove_asked = None
        self.account = account
        self.keyboard = keyboard
        cfg = load_config()
        self.theme = themes.resolve_saved(cfg.get("theme"))
        self.mac_theme = auto_theme()
        self.mac_theme_checked = time.monotonic()
        self.theme_preview = ""
        self.open_saved_folder()
        self.ready = False  # True shows the upload screen: drop area and queue
        self.organizing = False  # True shows the disk organizer: click or drop a drive
        self.result: list = []  # what the last rename or undo did; stays until another folder is chosen
        self.trail: list = []  # folders opened on the organize screen, while choosing one
        self.cursor = 0
        self.listed: tuple = ()  # the open folder and its rows, as last drawn
        self.sizes: dict = {}  # folder on that list: its size, or None if it can't be measured
        self.measuring: threading.Thread | None = None
        self.finish_setup = lambda browser: False  # asks for the steps that were skipped; True once signed in
        self.uploads_open = True  # False until this computer has a Google sign-in
        self.no_rules = False  # True until the naming steps file is added
        self.disk = None
        self.plan = None
        self.only: tuple = ()  # (name, identity) when one folder in `disk` was chosen, not all of them
        self.plan_index = 0
        self.plan_shown = False  # True once the plan and its question were on screen
        self.stack_before: list = []  # the open folder before that choice; cancelling returns to it
        self.sending: Path | None = None  # chosen on the ORGANIZE tab, waiting for its place in Drive
        self.sorted: dict = {}  # the preview from Ergo that is on screen: root, result, moves, seen, done
        self.sorted_top = 0  # the first line of it on screen
        self.sorted_before = False  # True shows how the folder is now
        self.sorted_page = 1
        self.tab_spans: list = []
        self.tabs_row = 2  # 1 when the window is wide enough for the title, tabs and account together
        self.picking = False  # the theme picker is open, so no tab is
        self.typed = ""  # a dropped path that is arriving in pieces
        self.index = 0
        self.search = ""
        self.note = ""
        self.cache: dict = {}
        self.account_span: tuple = ()
        self.theme_span: tuple = ()
        self.last_click: tuple = ()
        self.bar = ""  # the / search and command line, empty when it is closed
        self.new_folder = None  # a name being typed for a new Drive folder

    def refresh_mac_theme(self, force: bool = False) -> None:
        if (self.theme_preview or self.theme) != "auto":
            return
        now = time.monotonic()
        if not force and now - self.mac_theme_checked < 2.0:
            return
        self.mac_theme = auto_theme()
        self.mac_theme_checked = now

    def current_theme(self) -> themes.ThemeTokens:
        return themes.THEMES.get(self.shown_theme(), themes.THEMES["midnight"])

    def header_lines(self) -> list:
        """The title, theme, account and tabs, including on a question."""
        width, _height = view_size()
        width = max(0, width - 1)
        theme = self.current_theme()
        tc = themes.is_truecolor()
        wordmark = "DRIVE TUNNEL"
        title = wordmark if width >= len(wordmark) else clip(wordmark, width)
        title_role = "primary" if (theme.neonOutline or theme.pack == "collector") else "textPrimary"
        styled_title = paint(title, title_role, bg="surface", bold=True) if not themes.no_color() else f"\033[1m{title}\033[0m"
        self.tabs_row, tabs = 2, self.tab_bar()
        if margins()[0]:  # one row for all of it, when it fits
            tabs = self.tab_bar(title + "   ", styled_title + paint("   ", "textPrimary", bg="surface"))
            who = printable(self.account) if self.uploads_open else "Not signed in"
            if self.tab_spans[-1][1] + 2 + len("[Theme]") + 2 + columns(who) <= width:
                self.tabs_row, title = 1, SGR.sub("", tabs)
            else:
                tabs = self.tab_bar()
        button = "[Theme]" if width >= len(title) + 1 + len("[Theme]") else ""
        email = self.account if self.uploads_open and self.account and "@" in self.account else ""
        who = printable(email or ("Not signed in" if not self.uploads_open else self.account))
        space = min(2, max(0, width - len(title) - len(button)))
        room = width - len(title) - space - len(button)
        who = clip(who, max(0, room - bool(button)))
        if button and who:
            button += "  " if self.tabs_row == 1 else " "
        room = width - len(title) - space - len(button) - columns(who)
        where = f"ask {contact()} for it" if sealed.bundle() else RELEASES.removeprefix("https://")
        news = f"  Version {self.update} is out: {where}" if self.update else ""
        if columns(news) > room:
            news = f"  Version {self.update} is out"
            news = news if columns(news) <= room else ""
        gap = " " * (room + space - columns(news))
        start = columns(title) + columns(news) + len(gap) + 1
        self.theme_span = (start, start + len(button.rstrip()) - 1) if button else ()
        self.account_span = (start + len(button), width) if email and who else ()
        theme_btn = (themes.theme_button(theme, tc, active=self.picking)
                     + paint(button[len(button.rstrip()):], "textPrimary", bg="surface")) if button else ""
        if email:
            account = paint(underline(who, who), "textSecondary", bg="surface") if not themes.no_color() else underline(who, who)
        else:
            account = paint(who, "textSecondary", bg="surface", bold=True) if not themes.no_color() else f"\033[1m{who}\033[0m"
        news_part = paint(news, "attention", bg="surface") if news else ""
        gap_part = paint(gap, "textPrimary", bg="surface") if gap else ""
        right = f"{news_part}{gap_part}{theme_btn}{account}"
        if self.tabs_row == 1:
            return [Chrome(tabs + right), Rule()]
        return [Chrome(f"{styled_title}{right}"), Chrome(tabs)]

    def shown_theme(self) -> str:
        theme = self.theme_preview or self.theme
        if theme == "auto":
            self.refresh_mac_theme()
            return self.mac_theme
        return theme

    def apply_theme(self, name: str) -> bool:
        try:
            with STATE_LOCK:
                save_json(CONFIG_PATH, {**load_config(), "theme": name})
        except (OSError, ValueError, TypeError, SystemExit):
            self.note = Toned("Couldn't save the theme on this Mac.", "error")
            return False
        self.theme = name
        if name == "auto":
            self.refresh_mac_theme(force=True)
        return True

    def theme_menu(self) -> None:
        """Preview with the arrows. Only choosing a row writes the setting."""
        entries, keys = THEMES, THEME_NAMES
        index = keys.index(self.theme) if self.theme in keys else 0
        problem = ""
        instructions = "Click an option or press 1\u20135. Changes apply immediately and stay saved on this Mac."
        self.picking = True
        self.refresh_mac_theme(force=True)
        try:
            while True:
                width, height = view_size()
                width = max(1, width - 1)
                roomy = height >= 16 and width >= 72
                space = [""] if roomy else []
                title, hint = clip("Choose a theme", width), "Opened via [Theme] or /themes"
                said = instructions if roomy else "\u2191\u2193 and Enter choose. You can also click, or press 1\u20135."
                foot = painted(problem, width) if problem else [paint(row, "textMuted") for row in wrap(said, width)]
                if roomy and len(entries) + 1 > height - 8 - len(foot):  # the list is cut: say so
                    hint = f"{index + 1} of {len(entries)}   \u2191\u2193 for more"
                hint = paint(hint.rjust(width - columns(title)), "textMuted") if roomy else ""
                lines = [*self.header_lines(), *space, f"\033[1m{title}\033[0m{hint}", *space]
                if not roomy and height - len(lines) - len(foot) < 5:
                    foot = foot[:1] if problem and height > 4 else []
                footer_reserve = len(foot) + 3 * roomy
                room = max(1, height - len(lines) - footer_reserve)
                display = [(n, entries[n]) for n in range(len(themes.CORE_PICKER))]
                display.append((None, "COLLECTOR"))
                display.extend((n, entries[n]) for n in range(len(themes.CORE_PICKER), len(entries)))
                selected_pos = next(pos for pos, (num, _item) in enumerate(display) if num == index)
                start = max(0, min(selected_pos - room + 1, len(display) - room))
                choices = {}
                for num, entry in display[start:start + room]:
                    if num is None:
                        lines.append(paint(f" {entry}", "textMuted", bold=True))
                        continue
                    key, name, description = entry
                    is_selected = (index == num)
                    row_bg = "surfaceHover" if is_selected else "bg"
                    is_active = (key == self.theme)
                    active_text = "   Active" if is_active else ""
                    num_label = str(num + 1) if num < 5 else " "
                    if roomy:  # names, descriptions and the mark in columns
                        num_part = paint(num_label, "primary" if is_selected else "textMuted", bg=row_bg)
                        name_part = paint(f"{name:<23}", "primary" if is_selected else "textPrimary", bg=row_bg, bold=True)
                        desc_part = paint(description, "textSecondary", bg=row_bg)
                        mark = paint("\u203a", "primary", bg=row_bg, bold=True) if is_selected else " "
                        shown = f"{mark} {num_part}  {name_part}{desc_part}"
                        pill = paint(" Active ", "verified", bg=row_bg, bold=True) if is_active else ""
                        pad_cols = max(1, width - 9 - columns(SGR.sub("", shown)))
                        label = shown + (" " * pad_cols + pill if pill else "")
                    else:
                        prefix = f"{num_label}  {name}" if num < 5 else f"   {name}"
                        prefix = clip(prefix, max(1, width - len(active_text)))
                        extra = clip(f"  {description}", max(0, width - len(prefix) - len(active_text)))
                        plain_label = clip(prefix + extra.rstrip(), max(1, width - len(active_text)))
                        pill = paint(active_text, "verified", bg=row_bg, bold=True) if is_active else ""
                        label = plain_label + pill
                    if len(lines) < height:
                        choices[len(lines) + 1] = num
                    lines.append(Selected(label) if is_selected else label)
                lines += [*space, *foot]
                if roomy:
                    lines += ["", *legend([("1-5", "Select theme"), ("\u2191\u2193", "Preview"), ("Enter", "Apply"), ("Esc", "Back")], width)]
                screen(lines)
                kind, value = self.keyboard.next_action()
                if kind == "click":
                    column, row = (int(part) for part in value.split(";"))
                    choice = choices.get(row) if 1 <= column <= width + 1 else None
                elif kind == "key":
                    if value in ("ESC", "QUIT"):
                        return
                    if value in ("UP", "DOWN"):
                        index = max(0, min(len(entries) - 1, index + (1 if value == "DOWN" else -1)))
                        self.theme_preview = keys[index]
                        continue
                    choice = index if value in ("\r", "\n") else int(value) - 1 if value in ("1", "2", "3", "4", "5") else None
                else:
                    continue
                if choice is not None:
                    if self.apply_theme(keys[choice]):
                        return
                    problem = self.note
        finally:
            self.theme_preview, self.picking = "", False
            self.keyboard.discard_keys()

    def on_theme_button(self, column: int, row: int) -> bool:
        return row == 1 and bool(self.theme_span) and self.theme_span[0] <= column <= self.theme_span[1]

    def theme_click(self, kind: str, value: str) -> bool:
        if kind != "click" or not self.on_theme_button(*(int(part) for part in value.split(";"))):
            return False
        # Like the account click, this is a header action. A modal question redraws
        # after the picker and waits for a fresh answer. The click itself answers nothing.
        self.theme_menu()
        return True

    def with_header(self, lines: list, answers: int) -> tuple:
        """Keep the title bar above a question, and move the answer row down with it."""
        head, height = self.header_lines(), view_size().lines
        if margins()[1] and lines[0] and len(head) + len(lines) + 1 < height:
            lines, answers = ["", *lines], answers + 1
        lines, answers = head + lines, answers + len(head)
        if len(lines) >= height:
            keep = max(len(head) + 2, height - 1)
            lines = head + lines[len(head):][-(keep - len(head)):]  # the question and its answers are last
            answers = len(lines)
        return lines, answers

    def open_saved_folder(self) -> None:
        dest = load_config().get("destination") or {}
        self.stack = [dict(part) for part in dest.get("stack", [])]  # [] is the list of drives
        if not self.stack and dest.get("folder_id"):  # saved by put/sync setup without a stack
            self.stack = [{"id": dest["drive_id"], "name": dest["drive_name"]}]
            if dest["folder_id"] != dest["drive_id"]:
                self.stack.append({"id": dest["folder_id"], "name": dest.get("folder_path") or "folder"})

    def late_sign_in(self, auth: Auth, account: str) -> None:
        """Skipped steps are done. Whoever this is, start from what belongs to them on disk."""
        self.uploads.reload()
        self.uploads.auth = self.auth = auth
        self.uploads.shared.started = time.monotonic()
        self.open_saved_folder()
        self.cache, self.search, self.index, self.chosen, self.drawn = {}, "", 0, 0, ()
        self.account, self.uploads_open, self.organizing = account, True, False
        self.setup = not load_config().get("destination")
        self.note = Toned("\u2713 Signed in.", "verified")

    def location(self) -> str:
        return printable(" / ".join(part["name"] for part in self.stack)) or "Drives"

    def drive_label(self, text: str) -> str:
        color = "personal" if self.stack and self.stack[0]["id"] == MY_DRIVE["id"] else "primary"
        return paint(text, color, bold=True) if not themes.no_color() else f"\033[1m{text}\033[22m"

    def rows(self) -> list:
        key = self.stack[-1]["id"] if self.stack else ""
        if key not in self.cache:
            screen([*self.header_lines(), "", self.location(), "", paint("Loading...", "primary")])
            if not key:
                self.cache[key] = [dict(item, mimeType=FOLDER_MIME) for item in places(self.auth)]
            else:
                items = paged_files(self.auth, f"'{key}' in parents and trashed = false")
                self.cache[key] = sorted(items, key=lambda item: item.get("mimeType") != FOLDER_MIME)
        return [item for item in self.cache[key] if self.search.lower() in item["name"].lower()]

    def draw(self, rows: list) -> None:
        width, height = view_size()
        self.clicks = {}
        head = self.header_lines()
        if self.organizing:
            self.draw_organize(head, width, height)
        elif self.ready:
            self.draw_upload(head, width, height)
        else:
            self.draw_folders(head, rows, width, height)

    def show_tab(self, which: str) -> None:
        self.close_bar()
        if which != "organize" and not self.uploads_open:
            self.organizing, self.ready, self.typed = True, False, ""
            if not self.finish_setup(self) or self.setup:  # skipped again, or the upload folder comes next
                return
        if self.sending:  # a place they looked at but did not choose
            self.stack, self.index = self.stack_before, 0
        self.sending = None
        self.organizing = which == "organize"
        self.ready = which == "queue"
        self.following = True
        self.typed = ""

    def tab_bar(self, visible: str = "Tabs:  ", rendered: str = "") -> str:
        """The screens by name, with the one you are on highlighted. Clicks use visible columns."""
        with self.uploads.lock:
            count = len(self.uploads.listed())
            review = sum(needs_choice(item) for item in self.uploads.items)
            failed = sum(item["status"] == "failed" for item in self.uploads.items) - review
        extra, color = ((f"{failed} failed", "error") if failed else
                        (f"{review} to review", "attention") if review else ("", ""))
        queue_name = f"UPLOADS ({count}, {extra})" if extra else f"UPLOADS ({count})"
        specs = [
            ("organize", "ORGANIZE", self.organizing),  # in the order the work is done
            ("folders", "GOOGLE DRIVE", not self.ready and not self.organizing),
            ("queue", queue_name, self.ready),
        ]
        width = view_size().columns - 1
        rendered = rendered or paint(clip(visible, width), "textMuted", bg="surface")
        self.tab_spans = []
        for key, name, here in specs:
            here = here and not self.picking
            gap = "  " if self.tab_spans else ""
            label = clip(f" {name} ", max(0, width - len(visible) - len(gap)))
            if not label:
                break
            visible += gap
            rendered += paint(gap, "textSecondary", bg="surface") if gap else ""
            start = len(visible) + 1
            visible += label
            self.tab_spans.append((start, len(visible), key))
            if here:
                rendered += paint(label, "primary", bg="primaryBg", bold=True) if not themes.no_color() else f"\033[1;7m{label}\033[0m"
            elif key == "queue" and extra and extra in label and not themes.no_color():
                before, after = label.split(extra, 1)
                rendered += (paint(before, "textSecondary", bg="surface")
                             + paint(extra, color, bg="surface")
                             + paint(after, "textSecondary", bg="surface"))
            else:
                rendered += paint(label, "textSecondary", bg="surface") if not themes.no_color() else label
        return rendered

    def find_drawn(self, items: list) -> bool:
        """Point at the upload the person sees selected, wherever it is now. False if it has gone."""
        if not self.drawn or self.drawn[0] != self.chosen:
            return True
        found = next((n for n, item in enumerate(items) if (item["id"], item.get("computer")) == self.drawn[1:]), None)
        self.chosen = self.chosen if found is None else found
        return found is not None

    def upload_items(self, items: list | None = None) -> list:
        """Uploads shown on the UPLOADS tab, after any search filter. Call with uploads.lock held."""
        items = self.uploads.listed() if items is None else items
        if not self.search:
            return items
        needle = self.search.lower()
        return [item for item in items if needle in Path(item.get("path", "")).name.lower()]

    def draw_upload(self, head: list, width: int, height: int) -> None:
        uploads = self.uploads
        with uploads.lock:
            items = self.upload_items()
            if self.following:
                self.chosen = next((n for n, item in enumerate(items) if item is uploads.current), None)
                if self.chosen is None:
                    self.chosen = next((n for n, item in enumerate(items) if "computer" not in item and item["status"] != "done"), 0)
            else:
                self.find_drawn(items)
            self.chosen = max(0, min(self.chosen, len(items) - 1))
            chosen = dict(items[self.chosen]) if items else {}
            self.drawn = (self.chosen, chosen["id"], chosen.get("computer")) if items else ()
        below = [""]
        # A failed row says all of it already.
        detail = Toned(chosen["detail"], uploads.color_of(chosen)) if chosen and chosen["status"] != "failed" else ""
        for message in (Toned(uploads.trouble, "error"), Toned(uploads.holding, "attention"), detail,
                        Toned(uploads.shared.trouble, "textMuted"), self.note):
            if message:
                below += painted(message, width - 1)
        said = below[1:2]
        if chosen and not (self.stack and chosen["location"] == self.location()):
            below.append(f"Selected item goes to: {printable(chosen['location'])}"[:width])
        one = "resume" if chosen.get("status") == "paused" else "pause"
        remove = "cancel" if chosen.get("status") == "waiting" else "remove from list"
        below += painted(Toned("Removing or clearing items only updates this list. Your files are never deleted.", "textMuted"), width - 1)
        below += legend(
            [("Space", one), ("Enter", "fix/retry"), ("O", "add files"), ("X", remove),
             ("/", "search"), ("Q", "quit")],
            width,
        )
        typed = [f"Received: {self.typed[-width:]}", "Press Enter to continue, or Esc to clear."] if self.typed else []
        vscode = os.environ.get("TERM_PROGRAM") == "vscode"
        lines = head + [""]
        if self.stack and self.welcome:
            lines += ["\033[1mYou're all set\033[0m", *wrap(
                "Drag files or folders into this window to upload them. You'll confirm before anything uploads.",
                min(79, width - 1)), ""]
        if self.stack:
            lines += ["Files will upload to:", f"  {self.drive_label(self.location())}"]
            prompt = clip("  DRAG FILES OR FOLDERS HERE, OR PRESS O TO BROWSE  ", width)
            lines += [paint(prompt, "personal", bg="personalBg", bold=True) if not themes.no_color() else f"\033[1;7m{prompt}\033[0m"]
            if not self.welcome:
                lines.append(paint("You'll confirm before anything uploads.", "textMuted"))
        else:
            lines.append("To add files, press Esc and open a drive.")
        if vscode:
            lines.append(paint("Dragging from VS Code? Hold Shift when you drop. For several items, press O instead."[:width], "textMuted"))
        lines += [*typed, ""]
        lines += self.bar_lines(width, height)
        if height - len(lines) - 1 - len(below) < min(len(items), 8):
            # A short window: the list matters more than how to add to it.
            lines = head + ([f"To: {self.drive_label(clip(self.location(), width - 4))}"] if self.stack else []) + typed + self.bar_lines(width, 0)
            if height - len(lines) - 1 - len(below) < 3:
                below = said + legend([("X", "remove from list"), ("Enter", "fix/retry"), ("Q", "quit")], width)[:2]
        room = max(1, height - len(lines) - 1 - len(below))
        with uploads.lock:
            shown = self.queue_rows(items, width, room)
        quota, quota_color = today_quota()
        first, last = (shown[0][0] + 1, shown[-1][0] + 1) if shown else (0, 0)
        if last - first + 1 < len(items):
            quota = f"{first}-{last} of {len(items)}.  {quota}"
        lines.append(paint(quota[:width], quota_color) + paint("   Reorder: Shift+\u2191\u2193 or [ ]", "textMuted"))
        above_it = None
        for number, label in shown:
            item = items[number]
            self.clicks[len(lines) + 1] = ("ask" if needs_choice(item) else "select", item)
            row_kind, row_bg = ((Selected, "surfaceHover") if number == self.chosen else
                                (Attention, "attentionBg") if needs_choice(item) else (str, "bg"))
            mark = uploads.mark_of(item) if number != above_it else " "  # once for each item
            lines.append(row_kind(edge_room() + paint(mark, uploads.color_of(item), bg=row_bg, bold=True) + f" {label}"))
            above_it = number
        if not items:
            lines.append(paint("  No uploads yet.", "textMuted"))
        screen(lines + below)

    def queue_rows(self, items: list, width: int, room: int) -> list:
        """(item number, row) for the selected upload and as many around it as fit, what comes next first."""
        if not items:
            return []

        def rows(number: int) -> list:
            item = items[number]
            row_bg = "surfaceHover" if number == self.chosen else ("attentionBg" if needs_choice(item) else "bg")
            return [(number, label) for label in self.uploads.rows_for(item, width - 4, bg=row_bg)]

        shown = rows(self.chosen)[:room]
        before, after = self.chosen - 1, self.chosen + 1
        if before >= 0 and after < len(items) and room >= 4:  # one above, to show there is more
            above = rows(before)
            if len(shown) + len(above) <= room:
                shown, before = above + shown, before - 1
        while after < len(items) and len(more := rows(after)) + len(shown) <= room:
            shown, after = shown + more, after + 1
        while before >= 0 and len(more := rows(before)) + len(shown) <= room:
            shown, before = more + shown, before - 1
        return shown

    def draw_organize(self, head: list, width: int, height: int) -> None:
        """Click a plugged-in drive, or drop one. Rename only after a click on Yes."""
        lines = head + [""]
        if self.bar and (self.sorted or self.plan is not None):
            self.plan_shown = False  # Y answers it again once it is back on screen
            screen([*lines, *self.bar_lines(width, 99), "", paint("Enter run   Esc back to the preview", "textMuted")])
            return
        if self.sorted:
            self.draw_sorted(lines, width, height)
            return
        try:
            rules = load_organize_rules()
        except SystemExit as exc:
            rules = None
            self.note = str(exc)
        self.no_rules = rules is None
        if not (self.disk and self.plan is not None):
            self.draw_places(lines, width, height)
            return
        self.clicks[len(lines) + 1] = ("organize", ("back",))
        lines.append(paint("\u2190 Choose another folder (Esc)", "textMuted"))
        lines.append("")
        changes = [item for item in (self.plan or {}).get("changes", []) if item["action"] in {"rename", "needs-decision"}]
        if self.result:
            shown = max(1, height - len(lines) - 9)
            lines.append(paint(clip(printable(self.result[0]), width), "verified"))
            lines.extend(clip(printable(f"  {line}"), width) for line in self.result[1 : shown + 1])
            if len(self.result) > shown + 1:
                lines.append(paint(f"  and {len(self.result) - shown - 1} more", "textMuted"))
            lines.append("")
        if self.disk and self.plan is not None:
            ready = [item for item in changes if item["action"] == "rename"]
            name = self.organizing_what()
            if ready:
                where = f"in {name} and everything inside it" if self.only else f"inside {name}"
                head_line = f"Ready {where}: {organize.counted(ready, 'rename', 'move')}. Nothing has changed yet."
            else:
                head_line = f"Nothing to rename in {name}." + (" Left as they are:" if changes else "")
            lines += wrap(printable(head_line), width - 1)
            if self.plan.get("inside_event") and not self.only:
                lines.append(paint(clip(printable(f"To rename {name} itself, organize the folder it is in."), width), "textMuted"))
            room = max(3, height - len(lines) - 11)
            start = max(0, min(self.plan_index, len(changes) - 1))
            self.plan_index = start
            used = 0
            for item in changes[start:]:
                if item["action"] == "rename":
                    old, new = printable(item["path"]), printable(item.get("to") or item["new_name"])
                    verb = "move  " if item.get("to") else "rename"
                    text = [f"  {verb}  {old}  ->  {new}"]
                    if columns(text[0]) > width:  # never cut off the name about to be approved
                        text = [f"  {verb}  {row}" for row in wrap(old, width - 10)]
                        text += [f"      ->  {row}" for row in wrap(new, width - 10)]
                    text += [paint(clip(printable(f"          Spelling: {wrong} becomes {right}"), width), "attention")
                             for wrong, right in item.get("spelling", [])]
                else:
                    text = [clip(printable(f"  skip    {item['path']}"), width)]
                if used and used + len(text) > room:
                    break
                lines.extend(text)
                used += len(text)
        if self.typed:
            lines.append(printable(f"Received: {self.typed}")[:width])
        if self.disk and self.plan is not None and any(item["action"] == "rename" for item in changes):
            self.clicks[len(lines) + 1] = ("organize", ("rename",))
            moving = any(item.get("to") for item in changes)
            lines.append("\033[4m" + ("Rename and move these" if moving else "Rename these folders") + "\033[24m")
        if self.zippable():
            self.clicks[len(lines) + 1] = ("organize", ("zip",))
            lines.append("\033[4mCompress into zip files\033[24m")
        sorted_last = self.sorted_last()
        if not sorted_last and organize.find_undo(Path(self.disk))[1]:
            self.clicks[len(lines) + 1] = ("organize", ("undo",))
            lines.append("\033[4mPut the old names back\033[24m")
        if self.note:
            lines.append(printable(self.note)[:width])
        lines.append("")
        ready, answers = [item for item in changes if item["action"] == "rename"], 0
        if ready:
            lines += [f"\033[1m{row}\033[0m" for row in wrap(printable(
                f"{organize.counted(ready, 'Rename', 'move').capitalize()} in {self.organizing_what()}? No files are deleted."), width - 1)]
            lines.append(ANSWERS)
            answers = len(lines)
            self.clicks[answers] = ("organize", ("answer", answers))
            lines.append("")
        lines += legend([*([] if ready else [("A", "sort with AI")]), ("C", "compress"),
                         ("U", "upload"), ("Z", "put back"), ("Esc", "choose another"),
                         ("Q", "quit")], width)
        if answers > height:  # No stays on screen. Yes waits until the plan has been.
            lines = [*head, *wrap("Make this window taller to see the plan first.", width - 1), ANSWERS]
            self.clicks, self.plan_shown = {len(lines): ("organize", ("answer", len(lines)))}, False
        screen(lines)
        if ready and not self.plan_shown and answers <= height:
            self.keyboard.discard_keys()  # a Y from before the plan was on screen renames nothing
            self.plan_shown = True

    def places(self) -> list:
        """(label, folder, plan_it) rows: where to start, or what is inside the open folder."""
        if not self.trail:
            return [(path.name, path, False) for path in [*connected_disks(), *my_folders()]]
        here = self.trail[-1]
        try:
            folders, files = inside(here)
        except OSError:
            folders, files = [], []
            self.note = "That folder can't be opened."
        return [(f"Sort the folders inside {here.name}", here, True),
                *((f"{path.name}/", path, False) for path in folders),
                *((path.name, path, False) for path in files)]

    def listing(self) -> list:
        """The rows on screen, so a key always acts on what is highlighted, not on what has just arrived."""
        return self.listed[1] if self.listed and self.listed[0] == self.trail else self.places()

    def measure_folders(self, folders: list) -> None:
        """Work out folder sizes in the background. A slow disk must not hold up the keys."""
        if self.measuring and self.measuring.is_alive():
            return
        missing, sizes = [path for path in folders if path not in self.sizes], self.sizes

        def work() -> None:
            for path in missing:
                size = compress.folder_size(path, lambda: self.sizes is not sizes)
                if self.sizes is not sizes:  # another folder was opened
                    return
                sizes[path] = size

        if missing:
            self.measuring = threading.Thread(target=work, daemon=True)
            self.measuring.start()

    def size_label(self, path: Path, folder: bool) -> str:
        if folder:
            size = self.sizes.get(path, "")
            return "\u2026" if size == "" else "" if size is None else human(size)
        try:
            return human(path.stat().st_size)
        except OSError:
            return ""

    def draw_places(self, lines: list, width: int, height: int) -> None:
        rows = self.places()
        if self.search:
            rows = [row for row in rows if self.search.lower() in row[0].lower()]
        if not self.listed or self.listed[0] != self.trail:
            self.sizes = {}
        elif not self.trail and self.search == self.listed[2] and 0 <= self.cursor < len(self.listed[1]):
            # A disk that comes or goes must not move the highlight to another folder.
            here = self.listed[1][self.cursor][1]
            self.cursor = next((at for at, row in enumerate(rows) if row[1] == here), self.cursor)
        self.listed = (list(self.trail), rows, self.search)
        if self.trail:
            self.measure_folders([path for label, path, _plan_it in rows if label.endswith("/")])
        lines.append(paint(clip(printable(" / ".join(path.name for path in self.trail)), width), "primary", bold=True)
                     if self.trail else "\033[1mWhich folder do you want to sort?\033[0m")
        lines += self.bar_lines(width, height)
        below = []
        if self.result:
            below = ["", paint(clip(printable(self.result[0]), width), "verified" if self.result[0].startswith("Done") else "attention")]
            below += [clip(printable(f"  {line}"), width) for line in self.result[1:4]]
        if self.typed:
            below.append(printable(f"Received: {self.typed}")[:width])
        if self.note:
            below += ["", *painted(self.note, width - 1)]
        below.append("")
        self.cursor = max(0, min(self.cursor, len(rows) - 1))
        keys = []
        if rows:
            label, chosen, plan_it = rows[self.cursor]
            if plan_it or not self.trail or label.endswith("/") or chosen.is_dir():
                keys.append(("S", "sort"))
            if not plan_it and chosen.is_file():
                below.append(paint("Press C to compress or U to upload.", "textMuted"))
            if (plan_it or chosen.is_dir()) and arrange.find(chosen)[1]:
                keys.append(("Z", "put back"))
        if not self.trail:
            below.append(paint("Using Drive Tunnel AI. Drag a naming rules file here anytime to customize.", "textMuted"))
        below += legend([*keys, ("U", "upload"), ("C", "compress"), ("O", "Finder"),
                         ("/", "search"), ("Q", "quit")], width)
        room = max(3, height - len(lines) - len(below))
        start = max(0, min(self.cursor - room // 2, len(rows) - room))
        most = max((columns(printable(label)) for label, _path, plan_it in rows if not plan_it), default=0)
        name_width = max(1, min(most, width - 16))  # sizes line up beside the names
        for index, (label, path, plan_it) in enumerate(rows[start : start + room], start=start):
            is_selected = (index == self.cursor)
            row_bg = "surfaceHover" if is_selected else "bg"
            text = clip(printable(label), max(1, width - 4))
            if self.trail and not plan_it:
                text = clip(text, name_width)
                is_folder = label.endswith("/")
                name_shown = text if (is_folder or is_selected or themes.no_color()) else paint(text, "textSecondary", bg=row_bg)
                size_shown = paint(f"{self.size_label(path, is_folder):>9}", "textSecondary", bg=row_bg)
                text = name_shown + " " * (name_width - columns(text)) + "  " + size_shown
            elif plan_it:
                text = paint(text, "ai", bg=row_bg)
            self.clicks[len(lines) + 1] = ("organize", ("place", index))
            opens = not plan_it and (label.endswith("/") or not self.trail)
            if not self.trail and path.parent != Path.home():
                at = max(name_width + 4, (width - 4) // 2)
                if columns(text) < at and at + len("External disk") + 3 <= width:
                    text += " " * (at - columns(text)) + paint("External disk", "personal", bg=row_bg, bold=True)
            row = f"{edge_room()}{OPENS if opens else '  '}{text}"
            lines.append(Selected(row) if is_selected else row)
        screen(lines + below)

    def compress_highlighted(self) -> None:
        """C on the folder list: one zip beside the highlighted folder or file."""
        rows = self.listing()
        self.result = []
        _label, path, plan_it = rows[max(0, min(self.cursor, len(rows) - 1))] if rows else ("", None, True)
        if plan_it or not self.trail:  # never a whole drive, or all of Documents, by accident
            self.note = "Open a drive or folder, then highlight what to compress and press C."
            return
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            self.note = f"{path.name} is no longer there."
            return
        self.compress_these([path])
        self.sizes = {}  # a zip may have been made inside one of these

    def open_place(self) -> None:
        rows = self.listing()
        if not rows:
            return
        _label, path, plan_it = rows[max(0, min(self.cursor, len(rows) - 1))]
        if plan_it:
            self.sort_unified()
        elif not path.is_dir():
            self.note = "That is a file. Press C to compress it." if path.is_file() else f"{path.name} is no longer there."
        else:
            self.result = []
            self.trail.append(path)
            self.close_bar()
            self.cursor, self.note = 0, ""

    def back(self) -> None:
        """From a plan to the folder list it came from, then up a folder at a time."""
        self.typed, self.note = "", ""
        if self.search and not self.sorted and self.plan is None:
            self.close_bar()
        elif self.sorted:
            self.sorted = {}
        elif self.disk:
            self.disk, self.plan, self.result, self.only = None, None, [], ()
        elif self.trail:
            self.result = []
            left = self.trail.pop()
            self.cursor = next((n for n, row in enumerate(self.places()) if row[1] == left), 0)

    def working(self, text: str) -> None:
        """Say what is happening before something that takes a while."""
        screen([*self.header_lines(), "", paint(text, "primary")])

    def organize_highlighted(self) -> None:
        """S on the folder list: this folder, its own name included, and everything below it."""
        rows = self.listing()
        self.result = []
        if not rows:
            return
        _label, path, plan_it = rows[max(0, min(self.cursor, len(rows) - 1))]
        if path.is_file():
            self.note = "That is a file. Highlight a folder to sort it."
        elif not path.is_dir() or path.is_symlink():
            self.note = f"{path.name} is no longer there."
        elif plan_it or not self.trail:  # a drive, or Documents: what is inside it
            self.use_disk(path)
        else:
            self.use_disk(path.parent, only=path)

    def wait_for(self, text: str, work):
        """Run something slow while saying so. None if Esc stopped the wait."""
        state: dict = {"text": text}
        stopped = threading.Event()

        def tell(more: str) -> None:
            if stopped.is_set():  # the work ends here, before its next step
                raise SystemExit("Stopped.")
            state["text"] = more

        def run() -> None:
            try:
                state["value"] = work(tell)
            except BaseException as exc:  # shown by the screen, not lost in the background
                state["error"] = exc

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        started = time.time()
        while worker.is_alive():
            seconds = int(time.time() - started)
            screen([*self.header_lines(), "", paint(printable(state["text"]), "ai"),
                    f"{seconds} seconds" if seconds > 2 else "", "", paint("Esc stop", "textMuted")])
            if self.keyboard.idle(0.2):
                continue
            kind, value = self.keyboard.next()
            if self.theme_click(kind, value):
                continue
            if value == "QUIT" or (kind == "key" and value == "ESC"):
                stopped.set()
                return None
        if "error" in state:
            raise state["error"]
        return state["value"]

    def ergo_ready(self, again: bool = False) -> bool:
        """Turned on for this Mac, with a key. Asks for what is missing."""
        if not ergo_allowed():
            if not self.yes_no(*AI_QUESTION, whole=True):
                self.note = "Sorting with AI is off. Nothing was sent."
                return False
            set_ergo(True)
        try:
            if not again:
                tidy.read_key()
                return True
        except tidy.KeyTrouble:
            pass
        what = "unlock code" if sealed.bundle() else "Drive Tunnel AI key"
        if not self.yes_no(f"Have you copied your {what}?", (
                f"Sorting with AI needs your {what}.", "",
                f"Copy the {what.split()[-1]} from the person who looks after Drive Tunnel, then come back here and press Y.",
                "It's saved in this Mac's keychain, and it isn't shown on screen.")):
            self.note = f"Sorting with AI needs your {what}. Nothing was sent."
            return False
        copied = subprocess.run(["pbpaste"], capture_output=True, text=True).stdout
        if sealed.bundle() and not tidy.looks_like_key(copied):
            problem = unlock(copied)
            if problem:
                raise tidy.Trouble(problem)
            self.use_new_client()
        else:
            tidy.save_key(copied)
        subprocess.run(["pbcopy"], input="", text=True)
        return True

    def use_new_client(self) -> None:
        """After a new unlock code: a new secret works at once, and uploads carry on."""
        client = load_client() if self.auth else {}
        if client and self.auth.client["client_id"] == client["client_id"]:
            self.auth.client = client  # another connection needs a new sign-in, at the next start

    def may_send(self, result: dict) -> bool:
        """Y sends the list. Ten names or fewer are shown here. L opens a longer list, where Y and N still answer."""
        lines, private = len(result["rest"]), sum(len(item["names"]) for item in result["items"] if item["private"])
        shown = result["text"].splitlines()
        title = f"Send {plural(lines, 'name')} to Drive Tunnel AI?"
        about = ("Only file and folder names are sent, never their contents. Similar names are sent as one.",
                 *([f"{plural(private, 'name')} that look private stay on this Mac."] if private else []))
        while True:
            more = (*about, "", *shown)
            if lines > 10 or not self.fitted(title, more, True)[2]:
                more = (*about, "Press L to read the list. Y and N work on that list too.")
            answer, event = self.choose(title, more, whole=True)
            if answer:
                return answer == "y"
            if event[1] in ("l", "L"):
                listed = self.read_list(shown)
                if listed in ("y", "n"):
                    return listed == "y"
            elif event[1] in ("q", "Q", "QUIT"):
                return False

    def read_list(self, text: list) -> None:
        top, rows, fitted, seen = 0, [], 0, False
        while True:
            columns_, height = view_size()
            page = max(1, height - 10)
            if columns_ != fitted:  # a long list takes a moment, so only when the window changes
                rows, fitted = [row for line in text for row in whole_line(printable(line), columns_ - 1)], columns_
            top = max(0, min(top, len(rows) - page))
            answers, fits = 5 + min(page, len(rows) - top) + 2, height >= 8
            if fits:
                screen([*self.header_lines(), "",
                    "\033[1mThis is everything that would be sent\033[0m", "",
                    *rows[top:top + page], "",
                    ANSWERS, "",
                    *legend([("\u2191\u2193", "scroll"), ("Space", "next page"), ("Y", "send"), ("N", "don't send"), ("Esc", "back")], columns_ - 1)])
            else:
                small = [*wrap("Make this window taller to read the list first.", columns_ - 1), ANSWERS]
                small, answers = self.with_header(small, len(small))
                screen(small)
            if fits and not seen:
                self.keyboard.discard_keys()  # a Y from before the list was on screen sends nothing
            seen = fits
            kind, value = self.keyboard.next_action()
            if self.theme_click(kind, value):
                self.keyboard.discard_keys()
                continue
            if kind == "click":
                answer = clicked(answers, value)
                if answer == "n" or answer and fits:
                    return answer
                continue
            if value in ("y", "Y"):
                if fits and self.keyboard.idle(0.1):
                    return "y"
                continue
            if value in ("n", "N", "ESC", "LEFT", "QUIT", "q", "Q"):
                return "n" if value in ("n", "N") else ""
            top += {"UP": -1, "DOWN": 1, " ": page}.get(value, 0) if kind == "key" else 0

    def highlighted_folder(self) -> Path | None:
        if self.disk and self.plan is not None:  # its rename plan is on screen, and not the list
            path = Path(self.disk) / self.only[0] if self.only else Path(self.disk)
            return path.resolve() if path.is_dir() and not path.is_symlink() else None
        rows = self.listing()
        path = rows[max(0, min(self.cursor, len(rows) - 1))][1] if rows else None
        if path is None or path.is_symlink() or not path.is_dir():
            self.note = "Highlight a folder first."
            return None
        return path.resolve()

    def sort_unified(self) -> None:
        """S: the naming rules when they would rename something, and Drive Tunnel AI otherwise."""
        try:
            rules = load_organize_rules()
        except SystemExit as exc:
            self.note = str(exc)
            return
        self.organize_highlighted()
        if self.plan is None and self.note:
            return
        if not rules:
            if self.disk:
                self.sort_with_ai()
            return
        if any(item["action"] == "rename" for item in (self.plan or {}).get("changes") or []):
            return  # a plan that only skips folders would be a dead end
        self.disk, self.plan, self.only = None, None, ()
        self.sort_with_ai()

    def sort_with_ai(self) -> None:
        """A on the folder list: a clearer layout for what is inside this folder. Nothing moves yet."""
        root = self.highlighted_folder()
        self.result = []
        if not root:
            return
        if root in (Path(root.anchor), Path.home().resolve(), Path("/Volumes")):
            self.note = "That is too much at once. Choose a folder inside it."
            return
        try:
            result = self.wait_for(f"Looking through {root.name}\u2026", lambda tell: tidy.prepare(root))
            if result is None:
                self.note = "Stopped. Nothing was sent."
                return
            send = False
            if result["rest"] and not tidy.answered(result):
                send = self.ergo_ready() and self.may_send(result)
                if not send:
                    self.note = self.note or "Nothing was sent."
                    return
            total = len(result["rest"])
            finished = self.wait_for("Drive Tunnel AI is thinking\u2026 This can take a minute.", lambda tell: tidy.finish(
                result, send=send, tell=lambda done, _all: tell(
                    f"Drive Tunnel AI is thinking\u2026 {done} of {total} names sorted." if done
                    else "Drive Tunnel AI is thinking\u2026 This can take a minute.")))
            if finished is None:
                self.note = "Stopped. Nothing was moved."
                return
        except tidy.KeyTrouble as trouble:
            self.note = f"{trouble} Nothing was moved."
            if os.environ.get("AWS_BEARER_TOKEN_BEDROCK"):  # it comes before the keychain, so a new key there would not be used
                self.note += " The key in use is set in AWS_BEARER_TOKEN_BEDROCK. Change or remove it there."
                return
            try:
                if self.ergo_ready(again=True):
                    self.note = Toned("The key is saved. Press A to sort with AI.", "verified")
            except tidy.Trouble as again:
                self.note = f"{again} Copy it again, then press A."
            return
        except tidy.Trouble as trouble:
            self.note = str(trouble)
            return
        planned = self.wait_for("Working out the new layout\u2026", lambda tell: arrange.plan_moves(root, finished))
        if planned is None:
            self.note = "Stopped. Nothing was moved."
            return
        moves, stays = planned
        self.sorted = {"root": root, "result": finished, "moves": moves, "seen": tidy.sections(finished, stays, moves), "done": 0,
                       "name": finished["new_name"]}
        self.sorted_top, self.sorted_before = 0, False

    def draw_sorted(self, lines: list, width: int, height: int) -> None:
        now, seen = self.sorted, self.sorted["seen"]
        name, moves = printable(now["root"].name), len(now["moves"]) + bool(now.get("name"))
        self.clicks[len(lines) + 1] = ("organize", ("back",))
        lines.append(paint("\u2190 Choose another folder (Esc)", "textMuted"))
        if now["done"]:
            lines.append(paint(clip(f"Done. Moved {plural(now['done'], 'item')} in {name}. Press Z to put them back.", width), "verified"))
        elif moves:
            lines.append(clip(f"A clearer layout for {name}.", width))
        else:
            lines.append(clip(f"{name} is fine as it is. Nothing needs to move.", width))
        lines.append(badge("BEFORE" if self.sorted_before else "AFTER", "ai", bold=True))
        side = "before" if self.sorted_before else "after"
        if now.get("fitted", ("", 0))[:2] != (side, width):
            now["fitted"] = (side, width, [row for line in seen[side] for row in whole_line(line, width)])
        body = list(now["fitted"][2])
        if seen["notes"]:
            body += ["", "\033[1mNotes\033[0m"]
            body += [paint(row, "textMuted") for line in seen["notes"] for row in wrap(f"  {printable(line)}", width)]
        below, answers = [""], 0
        if self.note:
            below += painted(self.note, width)
        if moves and not now["done"]:  # after everything there is to read
            if tidy.edit_projects(now["result"]):  # said first: a shortcut elsewhere does not protect a project
                below += [paint(row, "attention") for row in wrap(
                    "There are edit projects here. If footage they use moves, they may ask you to find it again.", width)]
            elif now["result"].get("shortcuts"):
                below.append(paint("Old folder links will keep working.", "verified"))
            below.append(paint("Nothing has moved yet.", "attention"))
            below += [f"\033[1m{row}\033[0m" for row in wrap(f"Sort it this way? {plural(moves, 'item')} will move. You can put them back.", width)]
            answers = len(below)
            below += [ANSWERS, ""]
        actions = [("U", "upload"), ("Z", "put back")] if now["done"] else [] if moves else [("U", "upload")]
        below += legend([*actions, ("\u2191\u2193", "scroll"), ("B", "before" if not self.sorted_before else "after"),
                         ("Esc", "back"), ("Q", "quit")], width)
        if answers and height - len(lines) - len(below) < 3:
            below = below[:answers + 1]  # the answers matter more than the list of keys
        fits = height - len(lines) - len(below) >= 3
        if answers and not fits:
            # N stays on screen. Y does not sort until the layout itself has been shown.
            below = [*wrap("Make this window taller to see the layout first.", width), ANSWERS]
            answers, now["shown"], body = len(below) - 1, False, []
        self.sorted_page = page = max(3, height - len(lines) - len(below))
        self.sorted_top = max(0, min(self.sorted_top, len(body) - page))
        seen_rows = body[self.sorted_top:self.sorted_top + page]
        if answers:
            row = len(lines) + len(seen_rows) + answers + 1
            self.clicks[row] = ("organize", ("answer", row))
        screen(lines + seen_rows + below)
        if not now.get("shown") and not self.sorted_before and fits:
            # A Y or a click from before the preview was on screen accepts nothing.
            self.keyboard.discard_keys()
            now["shown"] = True

    def sorted_key(self, value: str) -> None:
        value = value.lower() if len(value) == 1 else value
        if value in ("UP", "DOWN", " "):
            self.sorted_top += {"UP": -1, "DOWN": 1, " ": self.sorted_page}[value]
        elif value == "b":
            self.sorted_before, self.sorted_top = not self.sorted_before, 0
        elif value == "y":  # the preview is the question, so nothing else is asked
            self.sorted_move()
        elif value == "z":
            self.sorted_undo(self.sorted["root"])
        elif value == "u":
            if self.sorted["done"] or not (self.sorted["moves"] or self.sorted["name"]):
                self.send_to_drive(self.sorted["root"])
            else:
                self.note = "Press Y to sort it first. To upload it as it is, press N, then U."
        elif value in ("LEFT", "ESC", "n"):
            self.back()

    def send_to_drive(self, path: Path | None) -> None:
        """U on the ORGANIZE tab: choose a place in Drive for this file or folder, then the usual question."""
        if path is None or path.is_symlink() or not (path.is_dir() or path.is_file()):
            self.note = "Highlight a file or folder first."
            return
        if path.resolve() in (Path(path.anchor), Path.home().resolve(), Path("/Volumes")):
            self.note = "That is too much at once. Choose a folder inside it."
            return
        self.show_tab("folders")
        if self.organizing:  # the sign-in was skipped again
            return
        self.stack_before = list(self.stack)
        if not self.setup:
            self.open_saved_folder()
        self.sending, self.index, self.search, self.searching = path.resolve(), 0, "", False

    def send_here(self) -> None:
        path = self.sending
        if not path.exists():
            self.stop_sending(f"{path.name} isn't there any more. Nothing was uploaded.")
        elif self.confirm(paths := [path]):  # files dropped on the question join the list
            self.sending = None
            self.enqueue(paths)
            self.ready = True
        else:
            self.stop_sending()

    def stop_sending(self, why: str = "Cancelled. Nothing was uploaded.") -> None:
        self.show_tab("organize")
        self.note = why

    def sorted_move(self) -> None:
        now = self.sorted
        root, moves = now["root"], now["moves"]
        if not now.get("shown"):
            self.note = "Make this window taller to see the layout first."
            return
        if now["done"] or not (moves or now["name"]):
            self.note = "There is nothing to move."
            return
        if not self.hold_uploads([root]):
            return
        shown = [0.0]

        def tell(done: int, total: int) -> None:
            if time.time() - shown[0] > 0.2:
                shown[0] = time.time()
                self.working(f"Moving {done} of {total}\u2026 Please wait.")

        try:
            self.working("Moving\u2026 Please wait.")
            now["done"] = arrange.apply(root, moves, now["result"]["root_mark"], tell, now["name"], now["result"]["inside"])
            now["root"] = arrange.new_place(root, now["name"])
            self.trail = [now["root"] if path == root else path for path in self.trail]
            self.sorted_top, self.sorted_before, self.sizes = 0, False, {}
            self.disk, self.plan, self.only = None, None, ()  # a rename plan made before this is out of date
        except (SystemExit, OSError) as exc:
            self.note = str(exc)
        finally:
            self.release_uploads()

    def put_back_highlighted(self) -> None:
        """Z on the folder list: the last thing done to this folder, sorting or new names."""
        root = self.highlighted_folder()
        if not root:
            return
        disk, path, first = organize.last_round(root)
        moved = arrange.find(root)[1]
        if not disk or moved and moved["when"] >= path.stat().st_mtime:
            self.sorted_undo(root)
            return
        if first:
            self.note = f"Put back the newer name first: highlight {printable(first['actions'][-1]['new'])} and press Z."
            return
        trail = list(self.trail)
        self.disk, self.only = disk, ()
        self.organize_undo()
        self.disk, self.plan, self.only, self.sizes = None, None, (), {}  # back to the list, not to a new plan
        while trail and not trail[-1].is_dir():  # it was open under the name that is gone
            trail.pop()
            self.cursor = 0
        self.trail = trail

    def sorted_undo(self, root: Path) -> None:
        record = arrange.find(root)[1]
        if not record:
            self.note = "There is nothing to put back in this folder."
            return
        moves = [printable(f"{one['to']}  ->  {one.get('at', one['from'])}") for one in record["moves"]]
        old = arrange.old_place(root, record)
        if old != root:
            moves.insert(0, printable(f"{root.name}  ->  {old.name}"))
        rest = [f"and {len(moves) - 8} more"] if len(moves) > 8 else []
        if not self.yes_no(f"Put {plural(len(moves), 'item')} back where they were in {root.name}?", (*moves[:8], *rest)):
            self.note = "Cancelled. Nothing was moved."
            return
        if not self.hold_uploads([root]):
            return
        try:
            self.working("Putting things back\u2026 Please wait.")
            blocked = arrange.undo(root)
            if not root.exists():
                self.trail = [old if path == root else path for path in self.trail]
            self.sorted, self.sizes = {}, {}
            self.disk, self.plan, self.only = None, None, ()  # a rename plan made before this is out of date
            self.note = arrange.blocked_message(blocked) if blocked else Toned("Done. Everything is back where it was.", "verified")
        except (SystemExit, OSError) as exc:
            self.note = str(exc)
        finally:
            self.release_uploads()

    def sorted_last(self) -> Path | None:
        """The folder in this plan, if sorting it with AI is the last thing that was done here."""
        root = self.highlighted_folder() if self.disk and self.plan is not None else None
        record = arrange.find(root)[1] if root else None
        if not record:
            return None
        renamed = organize.find_undo(Path(self.disk))[0]
        return root if not renamed or record["when"] >= renamed.stat().st_mtime else None

    def organizing_what(self) -> str:
        return self.only[0] if self.only else Path(self.disk).name

    def use_disk(self, path: Path, keep_note: bool = False, only: Path | None = None) -> None:
        path = Path(path)
        if path.is_symlink() or not path.is_dir():
            self.note = "Drop a folder, or click a drive."
            return
        if path == Path(path.anchor) or path == Path.home():
            self.note = "That is too much at once. Choose a folder inside it."
            return
        try:
            rules = load_organize_rules()
        except SystemExit as exc:
            self.note = str(exc)
            return
        if rules is None:
            self.disk, self.plan = path, None
            self.plan_shown = False
            self.only = (only.name, organize.identity(only)) if only else ()
            if not only:  # open it, so the keys act on the folder that was dropped in
                self.trail, self.cursor = self.trail if self.trail[-1:] == [path] else [path], 0
            self.note = ""
            return
        if not keep_note:
            self.result = []
        try:
            if only:
                chosen = (only.name, organize.identity(only))
            elif keep_note and self.only:  # it may have a new name now
                chosen = next(((one.name, self.only[1]) for one in path.iterdir() if one.is_dir() and not one.is_symlink()
                               and organize.identity(one) == self.only[1]), self.only)
                # If it moved to the shared folder, nothing is left to plan here, and undo still works.
            else:
                chosen = ()
            self.working(f"Reading {printable(chosen[0] if chosen else path.name)}\u2026")
            self.plan, self.plan_shown = organize.build_plan(path, rules, chosen[0] if chosen else ""), False
        except (SystemExit, OSError) as exc:
            self.note = str(exc)[:180]
            return
        self.disk, self.only = path, chosen
        self.plan_index = 0
        if not keep_note:
            self.note = ""  # the plan itself says what can be renamed

    def import_rules_file(self, path: Path) -> None:
        try:
            if path.suffix.lower() == ".json":
                rules = organize.load_rules(path)
            else:
                rules = organize.lists_from_text(path.read_text())
        except (OSError, UnicodeError, json.JSONDecodeError, SystemExit) as exc:
            self.note = str(exc)[:180]
            return
        if not rules.get("events"):
            self.note = Toned("That isn't a naming rules file: it has no list of events.", "error")
            return
        save_organize_rules(rules)
        self.note = Toned("\u2713 Naming rules added", "verified")
        if self.disk:
            self.use_disk(self.disk, only=Path(self.disk) / self.only[0] if self.only else None)

    def organize_receive(self, kind: str, value: str) -> bool:
        whole = kind == "drop" and value
        paths = dropped_paths(value) if whole else dropped_paths(self.typed + value)
        if not paths:
            if whole:
                self.typed = ""
                self.note = f"Could not find: {value.strip()[-60:]}"
            else:
                self.close_bar()  # the rest of the path is no search
                self.typed += value
                # A drag arrives as a real path. Anything else must not stick and block quit.
                if not self.typed.lstrip().startswith(("/", "~", "'", '"')):
                    self.typed = ""
                    self.note = "Drag in a folder, or your naming rules file."
            return True
        self.typed = ""
        texts = [path for path in paths if path.is_file() and path.suffix.lower() in {".txt", ".json"}]
        folders = [path for path in paths if path.is_dir() and not path.is_symlink()]
        for path in texts:
            self.import_rules_file(path)
        if folders:
            self.close_bar()
            self.sorted = {}
            self.use_disk(folders[0])
        elif not texts:
            self.note = "Drag in a folder, or your naming rules file."
        return True

    def ask_to_share(self) -> None:
        """Once for each account: nothing about their uploads goes to Drive before a yes."""
        question = ("Use Drive Tunnel on more than one Mac?", (
            "You can see the same uploads list on all of them. Drive Tunnel will save it in a small file in your "
            "own Google Drive.", "",
            "The file has your file and folder names, sizes, upload results, daily total and this Mac's name. "
            "Drive Tunnel won't share it with anyone.", "",
            "You'll need to turn this on for each Mac. To change it later, type /account."), True)
        answer = ""
        while not answer:
            answer, event = self.choose(*question)
            if not answer and (event[0] in ("drop", "piece") or event[1] in ("q", "Q", "QUIT")):
                self.keyboard.pending.insert(0, event)  # not about this question: act on it, and ask again later
                return
        yes = answer == "y"
        set_sharing(yes)
        self.uploads.shared.started = time.monotonic()  # the wait for the others' counts starts now
        self.uploads.shared.wake.set()
        self.note = (Toned("\u2713 On for this Mac. On your other Macs, type /account.", "verified") if yes else
                     Toned("OK, your uploads list stays on this Mac only.", "textMuted"))

    def stop_sharing(self) -> None:
        set_sharing(False)
        delete = self.yes_no("Off for this Mac. Delete its saved file too?", (
            "The file in your Google Drive holds this Mac's uploads list. Deleting it moves it to your Drive trash. "
            "Your uploaded files stay where they are.",))
        self.note = Toned("Off for this Mac. The saved file is still in your Google Drive.", "verified")
        if delete:
            try:
                moved, older = self.uploads.shared.discard()
                text = "The saved file is in your Google Drive trash." if moved else "There was no saved file to delete."
                if older:
                    text += ' An older one is still there. To find it, search your Drive for "Drive Tunnel uploads".'
                self.note = Toned(f"Off for this Mac. {text}", "verified")
            except (SystemExit, OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
                self.note = Toned('Off for this Mac, but the file couldn\'t be deleted. Look for "Drive Tunnel uploads" in your Google Drive.', "error")

    def yes_no(self, title: str, more: tuple = (), whole: bool = False) -> bool:
        return self.choose(title, more, whole)[0] == "y"

    def fitted(self, title: str, more: tuple, whole: bool) -> tuple:
        """(lines, the row that answers, whether what a yes agrees to is on screen)."""
        width = max(20, min(80, view_size().columns) - 1)
        told = [row for text in more for row in (wrap(printable(text), width) or [""])]
        lines, answers = self.with_header(*question(printable(title), told, width))
        asked = [f"\033[1m{row}\033[0m" for row in wrap(printable(title), width)]
        fits = view_size().columns > width  # rows never wrap, so a narrower window would cut them off
        return lines, answers, fits and all(row in lines for row in asked + (told if whole else []))

    def choose(self, title: str, more: tuple = (), whole: bool = False) -> tuple:
        """("y" or "n", the event), or "" when the event answers nothing.

        A yes counts only when the whole question is on screen. With whole, so must the text above it be."""
        while True:
            lines, answers, fits = self.fitted(title, more, whole)
            if not fits:
                width = max(20, min(80, view_size().columns) - 1)
                lines = [*wrap("Make this window larger to read the question first.", width), ANSWERS]
                lines, answers = self.with_header(lines, len(lines))
            screen(lines)
            self.keyboard.discard_keys()
            asked = time.monotonic()
            event = kind, value = self.keyboard.next_action()
            while (kind == "click" and time.monotonic() - asked < CLICK_WAIT
                   and not self.on_theme_button(*(int(part) for part in value.split(";")))):
                event = kind, value = self.keyboard.next_action()
            if not self.theme_click(kind, value) and value != "RESIZED":
                break
        if kind == "click":
            answer = clicked(answers, value)
            return answer if fits or answer == "n" else "", event
        if kind != "key" or value not in ("y", "Y", "n", "N", "ESC"):
            return "", event
        if value in ("y", "Y"):
            return ("y" if fits and self.keyboard.idle(0.1) else ""), event
        return "n", event

    def organize_apply(self, confirmed: bool = False) -> None:
        if not self.disk or not self.plan:
            self.note = "Drop a drive first."
            return
        ready = [item for item in self.plan["changes"] if item["action"] == "rename"]
        if not ready:
            self.note = "Nothing is ready to rename."
            return
        if not confirmed and not self.yes_no(f"{organize.counted(ready, 'Rename', 'move').capitalize()} in {self.organizing_what()}? No files are deleted."):
            self.note = "Cancelled. Nothing was changed."
            return
        touched = [Path(self.disk)]
        if self.only:  # and wherever parts of it move to: an upload waiting there would send them too
            homes = {Path(item["to"]).parts[0] for item in ready if item.get("to")}
            touched = [Path(self.disk) / name for name in (self.only[0], *homes)]
        if not self.hold_uploads(touched):
            return
        try:
            name = self.organizing_what()
            self.result = []
            self.working(f"{organize.counted(ready, 'Renaming', 'moving').capitalize()} in {printable(name)}\u2026 Please wait.")
            done = organize.apply_plan(Path(self.disk), self.plan)
        except (SystemExit, OSError) as exc:
            self.note = str(exc)[:180]
            return
        finally:
            self.release_uploads()
        self.result = [f"Done. {organize.counted(done, 'Renamed', 'moved').capitalize()} in {name}.",
                       *(f"{entry['old']}  ->  {entry.get('to') or entry['new']}" for entry in reversed(done))]
        self.note = "Old folder links will keep working. Press U to upload."
        self.use_disk(self.disk, keep_note=True)

    def organize_undo(self) -> None:
        if not self.disk:
            return
        if not organize.find_undo(Path(self.disk))[1]:
            self.note = "This computer has no undo record for this disk."
            return
        try:
            record = organize.read_undo(Path(self.disk))[1]
        except SystemExit as exc:
            self.note = str(exc)
            return
        names = [printable(f"{one['new']}  ->  {one['old']}") for one in record["actions"]]  # it may be more than the folder chosen
        rest = [f"and {len(names) - 8} more"] if len(names) > 8 else []
        if not self.yes_no(f"Put the old folder names back in {Path(self.disk).name}?",
                           (f"This undoes the last round, {plural(len(names), 'change')}:", *names[:8], *rest)):
            self.note = "Cancelled. Names were left as they are."
            return
        if not self.hold_uploads([Path(self.disk)]):
            return
        try:
            name = Path(self.disk).name
            self.result = []
            self.working(f"Putting the old names back in {printable(name)}\u2026 Please wait.")
            blocked = organize.undo(Path(self.disk))
        except (SystemExit, OSError) as exc:
            self.note = str(exc)[:180]
            return
        finally:
            self.release_uploads()
        self.result = [] if blocked else [f"Done. The old names are back in {name}."]
        self.use_disk(self.disk, keep_note=True)
        self.note = organize.blocked_message(blocked) if blocked else ""
        if not blocked and organize.find_undo(Path(self.disk))[1]:
            self.note = "An earlier rename is still in place. Press Z again to go back further."

    def zippable(self) -> list:
        """The event folders that would each get a zip: the chosen one, or those directly inside it."""
        if not self.disk or self.plan is None:
            return []
        try:
            rules = load_organize_rules()
        except SystemExit:
            rules = None  # the screen already says the word list can't be read
        if not rules:
            return []
        disk = Path(self.disk)
        if self.only:
            whole = not self.plan.get("inside_event") and organize.is_event_folder(self.only[0], rules)
            return [disk / self.only[0]] if whole and (disk / self.only[0]).is_dir() else []
        if disk.parent != Path("/Volumes") and organize.is_event_folder(disk.name, rules):
            return [disk]
        if self.plan.get("inside_event"):
            return []
        return [disk / item["path"] for item in self.plan["changes"]
                if "/" not in item["path"] and organize.is_event_folder(item["path"], rules)]

    def organize_zip(self) -> None:
        """One zip beside each event folder, checked byte for byte. The folders stay."""
        folders = self.zippable()
        if not folders:
            self.note = "There are no event folders to compress here."
            return
        if any(item["action"] == "rename" for item in self.plan["changes"]):
            self.note = "Rename the folders first, so the zips and what is inside them get the right names."
            return
        self.compress_these(folders)

    def compress_these(self, folders: list) -> None:
        """Ask, then make a checked zip beside each folder or file."""
        self.working("Measuring\u2026")
        ready, skipped, size = [], [], 0
        for folder in folders:
            reason, bytes_in = compress.measure(folder)
            if reason:
                skipped.append(f"{folder.name}: skipped, it {reason}.")
            else:
                ready.append(folder)
                size += bytes_in
        if not ready:
            self.result = ["Nothing was compressed.", *skipped]
            return
        what = f"{ready[0].name} ({human(size)})" if len(ready) == 1 else f"{len(ready)} folders ({human(size)})"
        if not self.yes_no(f"Compress {what}? A zip takes about the same space. {'The original stays' if len(ready) == 1 else 'The folders stay'}."):
            self.note = "Cancelled. Nothing was compressed."
            return
        done, lines = 0, []
        for number, folder in enumerate(ready, start=1):
            outcome = self.zip_one(folder, f"{number} of {len(ready)}")
            lines.append(f"{folder.name}: {outcome}")
            done += outcome.startswith("zipped")
            if self.zip_stopped:  # even if this one had just finished
                break
        what = "file" if ready[0].is_file() else "folder"  # a file is only ever compressed on its own
        first = (f"Done. Compressed {plural(done, what)}." if done == len(ready)
                 else f"Compressed {done} of {plural(len(ready), what)}.")
        self.result = [first, *lines, *skipped]
        self.note = "Nothing was deleted. Press U to upload." if done else ""

    def zip_one(self, folder: Path, which: str) -> str:
        """Zip in the background while showing how far it is. Esc, twice, stops it."""
        state = {"phase": "Zipping", "done": 0, "total": 0, "outcome": ""}
        stop = threading.Event()
        self.zip_stopped = False

        def report(phase: str, done: int, total: int) -> None:
            state.update(phase=phase, done=done, total=total)

        def work() -> None:
            try:
                count = compress.zip_folder(folder, report, stop.is_set)
                state["outcome"] = f"zipped and checked. Every byte of {plural(count, 'file')} matches."
            except compress.Stopped:
                state["outcome"] = "stopped. The unfinished zip was removed."
            except Exception as exc:  # whatever went wrong, say so on screen
                state["outcome"] = f"not zipped: {exc}."

        worker = threading.Thread(target=work)
        worker.start()
        started, phase, asked = time.time(), "", False
        try:
            while worker.is_alive():
                if state["phase"] != phase:
                    phase, started = state["phase"], time.time()
                done, total = state["done"], state["total"]
                share = done / total if total else 0
                left = time_left((time.time() - started) * (1 - share) / share) if share > 0.01 else ""
                verb = "Zipping" if phase == "Zipping" else "Checking every byte of"
                screen([*self.header_lines(), "",
                        paint(printable(f"{verb} {folder.name} ({which})"), "primary"),
                        f"{share:.0%}  {human(done)} of {human(total)}  {left}",
                        themes.progress_bar(share, max(10, min(40, view_size().columns - 4)), self.current_theme(), themes.is_truecolor()), "",
                        paint("Press Esc again to stop. The unfinished zip will be removed.", "attention") if asked
                        else paint("Esc stop", "textMuted")])
                if self.keyboard.idle(0.3):
                    continue
                kind, value = self.keyboard.next()
                if self.theme_click(kind, value):
                    continue
                if value == "QUIT" or (kind == "key" and value == "ESC" and asked):
                    stop.set()
                    self.zip_stopped = True
                    break
                if kind == "key":
                    asked = value == "ESC"
        except BaseException:  # Ctrl-C: never leave half a zip behind
            stop.set()
            raise
        finally:
            worker.join()
        return state["outcome"]

    def hold_uploads(self, folders: list) -> bool:
        """Folders must not move while one of them is being read for an upload."""
        with self.uploads.lock:
            places = set()
            for folder in folders:
                places.add(Path(os.path.abspath(str(folder))))
                places.add(folder.resolve())

            def overlaps(path_text: str) -> bool:
                # Check both lexical and resolved paths so symlinks inside a folder are caught.
                sources = {Path(os.path.abspath(path_text)), Path(path_text).resolve()}
                return any(
                    source == place or place in source.parents or source in place.parents
                    for source in sources
                    for place in places
                )

            if self.uploads.current is not None:
                current_path = self.uploads.current.get("path")
                if not current_path or overlaps(current_path):
                    self.note = "An upload is running from this folder. Pause it on the Uploads tab first."
                    return False
            for item in self.uploads.items:  # paused or failed ones would resume on the old names
                if item["status"] != "done" and overlaps(item["path"]):
                    self.note = "Uploads from this folder are not finished. Finish or remove them first."
                    return False
            self.uploads.frozen = True
        return True

    def release_uploads(self) -> None:
        self.uploads.frozen = False
        self.uploads.wake.set()

    def organize_choose(self) -> None:
        try:
            chosen = choose_in_finder(folder_to_organize=True)
        except OSError:
            self.note = "Couldn't open the Finder window. Drag the folder in instead."
            return
        self.keyboard.discard_keys()  # keys typed behind the Finder window answer nothing
        if chosen:
            self.sorted = {}
            self.use_disk(chosen[0])

    def organize_click(self, item: tuple) -> None:
        kind = item[0]
        if kind == "place":
            self.cursor = item[1]
            self.open_place()
        elif kind == "back":
            self.back()
        elif kind == "zip":
            self.organize_zip()
        elif kind == "accept":
            if self.sorted:
                self.sorted_move()
            elif self.plan_shown:
                self.organize_apply(confirmed=True)
        elif kind == "decline":
            self.back()
        elif kind == "rename":
            if self.plan_shown:
                self.organize_apply()
        elif kind == "undo":
            self.organize_undo()

    def draw_folders(self, head: list, rows: list, width: int, height: int) -> None:
        uploads = self.uploads
        if self.setup and not self.sending:
            head = head + [*(painted(self.note, width - 1) if self.note else [""]), "",
                           "\033[1mStep 3 of 3: Choose your upload folder\033[0m",
                           *wrap("Where in Google Drive should your files go? You can change this any time.", min(79, width - 1)),
                           paint("Team projects usually belong in a Shared drive.", "textMuted")]
            use = [("Space", "use this folder")] if self.stack else []
            on_folder = bool(rows) and rows[min(self.index, len(rows) - 1)].get("mimeType") == FOLDER_MIME
            opens = [("Enter", "open")] if on_folder else []  # with nothing to open, Enter does what Space does
            back = [("\u2190", "back")] if self.stack else []
            chosen = ["", "\033[4mUse this folder\033[24m"] if self.stack else []
            below = [*chosen, "", *legend([("\u2191\u2193", "move"), *use, *opens, *back, ("Q", "quit")], width)]
            self.draw_drive_rows(head, rows, below, {}, width, height, use=1 if self.stack else 0)
            return
        below = ["", paint_counts(f"Uploads: {uploads.summary()}"[:width])]
        asking_rows: dict = {}
        with uploads.lock:  # what is running and how the latest ones went, without leaving this screen
            running = [item for item in uploads.items if item["status"] == "uploading"]
            ended = sorted(  # newest last, wherever it sits in the queue
                (item for item in uploads.items if item["status"] in ("done", "failed")),
                key=lambda item: item.get("ended_at", 0),
            )
            for item in running + ended[-4:]:
                for label in uploads.rows_for(item, width - 2, short=height < 36):
                    if needs_choice(item):
                        asking_rows[len(below)] = item
                    below.append(f"  {label}")
        if uploads.holding:
            below += painted(Toned(uploads.holding, "attention"), width - 1)
        below.append("")
        if self.note:
            below += painted(self.note, width - 1)
        keys = [("Enter", "open"), *([("U", "upload here")] if self.stack else [])]
        if self.sending:
            name = printable(self.sending.name)
            head = head + ["", f"\033[1mWhere should {name} go?\033[0m",
                           self.drive_label(f"Uploading into: {self.location()}")]
            here = [("U", "upload here"), ("N", "new folder")] if self.stack else []
            below += legend([*here, ("Enter", "open"), ("Esc", "cancel"), ("Tab", "switch"), ("Q", "quit")], width)
            self.draw_drive_rows(head, rows, below, asking_rows, width, height)
            return
        if self.stack:
            here = named(printable(self.stack[-1]["name"]))
            below.append(f"\033[1mDrag files in to upload them to {here}, or press U.\033[0m")
            keys.append(("N", "new folder"))
        else:
            below.append("Open a drive, then drag your files in.")
        below += legend(keys + [("/", "search"), ("Q", "quit")], width)
        self.draw_drive_rows(head, rows, below, asking_rows, width, height)

    def draw_drive_rows(self, head: list, rows: list, below: list, asking_rows: dict, width: int, height: int, use: int = 0) -> None:
        self.drive_rows = rows
        head = head + [""] if margins()[1] and len(head) == 2 else head
        bar = [f"New folder: {self.new_folder}_"] if self.new_folder is not None else self.bar_lines(width, height) or [""]
        hint = not self.stack and not self.search and not self.setup
        roomy = bool(margins()[1])
        shared = not self.stack and any(item.get("id") != MY_DRIVE["id"] for item in rows)
        above = 1 + len(bar) + hint + shared + (shared and roomy)
        window = max(3, height - len(below) - len(head) - above)
        start = max(0, min(self.index - window // 2, len(rows) - window))
        lines = head + [self.drive_label(self.location())]
        lines += bar
        if hint:
            lines.append(paint(clip("Team projects usually belong in a Shared drive.", width - 1), "textMuted"))
        shared_started = False
        longest = 0 if self.stack else max((columns(printable(item["name"])) + 1 for item in rows), default=0)
        badges = min(width - 14, max(longest + 4, width // 2))  # the badges stand in one column
        for number, item in enumerate(rows[start : start + window], start=start):
            folder = item.get("mimeType") == FOLDER_MIME
            label = printable(item["name"]) + ("/" if folder else "")
            if not folder and item.get("size"):
                label += f"  ({human(int(item['size']))})"
            mark = ""
            if not self.stack and item.get("id") == MY_DRIVE["id"]:
                mark = badge("Personal", "personal")
            elif not self.stack:
                if not shared_started:
                    if roomy and any(item.get("id") == MY_DRIVE["id"] for item in rows):
                        lines.append(paint("\u2500" * (width - 1), "hairline"))
                    lines.append(paint("Shared drives", "textMuted"))
                    shared_started = True
                mark = badge("Team", "primary")
            label = clip(label, max(1, badges - 3 if mark else width - 4))
            is_selected = (number == self.index)
            row_bg = "surfaceHover" if is_selected else "bg"
            if mark:  # a whole drive: its color says whose it is
                name_shown = paint(label, "personal" if item.get("id") == MY_DRIVE["id"] else "primary", bg=row_bg, bold=True)
                name_shown += " " * (badges - columns(label) - 2)
            else:
                name_shown = label if (folder or is_selected) else paint(label, "textSecondary", bg=row_bg)
            self.clicks[len(lines) + 1] = ("drive", number)
            row = f"{edge_room()}{OPENS if folder else '  '}{name_shown}{mark}"
            lines.append(Selected(row) if is_selected else row)
        if not rows:
            lines.append(paint("  (no matches)" if self.search else "  (this folder is empty)", "textMuted"))
        for offset, item in asking_rows.items():
            self.clicks[len(lines) + offset + 1] = ("ask", item)
        if use:
            self.clicks[len(lines) + use + 1] = ("use", None)
        screen(lines + below)

    def queue_key(self, value: str) -> None:
        """Keys that act on the queue, on the upload screen."""
        uploads = self.uploads
        with uploads.lock:
            all_items = uploads.listed()
            listed = self.upload_items(all_items)
            there = self.find_drawn(listed)
            item = listed[self.chosen] if there and self.chosen < len(listed) else None
            filtered_out = not there and bool(self.search) and bool(self.drawn) and any(
                (one["id"], one.get("computer")) == self.drawn[1:] for one in all_items
            )
        asked, self.remove_asked = self.remove_asked, None
        value = value.lower() if len(value) == 1 else value  # Shift or Caps Lock changes nothing
        if value != "o":  # adding files is not about the selected item
            self.following = False
        if value == "UP":
            self.chosen = max(0, self.chosen - 1)
        elif value == "DOWN":
            self.chosen += 1
        elif not self.keyboard.idle(0.05):
            return  # part of pasted text, not a key press
        elif not there and not filtered_out and value in ACTS_ON_ONE:
            self.note = Toned("That upload was just cleared on another computer. Nothing was changed.", "attention")
        elif item and "computer" in item and value in ACTS_ON_ONE:
            self.note = Toned(
                "This one is finished. Type /clear to clear finished uploads." if item["status"] == "done"
                else f"This upload is on {item['computer']}. Open Drive Tunnel there to change it.", "attention")
        elif value == " ":
            if item:
                uploads.toggle(item)
        elif value in ("\n", "\r"):
            if item:
                if needs_choice(item):
                    self.ask(item)
                elif item["status"] == "failed":
                    self.failed_actions(item)
        elif value in ("MOVE_UP", "["):
            if item:
                self.move_chosen(item, -1)
        elif value in ("MOVE_DOWN", "]"):
            if item:
                self.move_chosen(item, 1)
        elif value == "r":
            if item:
                if needs_choice(item):
                    self.ask(item)
                elif item["status"] == "failed":
                    self.failed_actions(item)
                else:
                    uploads.retry(item)
        elif value in ("x", "\x7f", "\b", "DELETE"):
            if item:
                if item is uploads.current and asked != item["id"]:
                    self.remove_asked = item["id"]
                    self.note = Toned("This is still uploading. Press X again to stop and remove it.", "attention")
                else:
                    uploads.remove(item)
        elif value == "o":
            self.pick()
        elif len(value) == 1 and value.isprintable():
            self.bar = value
            self.search = value

    def move_chosen(self, item: dict, step: int) -> None:
        """Change the order, and keep the same upload highlighted, also when a search hides some."""
        with self.uploads.lock:
            self.uploads.move(item, step)
            self.chosen = next((n for n, one in enumerate(self.upload_items()) if one is item), 0)

    def pick(self) -> None:
        if not self.stack:
            self.note = Toned("To choose files, press Esc and open a drive first.", "attention")
            return
        if sys.platform != "darwin":
            self.note = Toned("Browsing for files only works on a Mac. Drag your files in instead.", "attention")
            return
        screen([*self.header_lines(), "", "Choose your files in the Finder window that just opened.", "",
                paint("Your uploads will keep going.", "textMuted")])
        paths = choose_in_finder()
        self.keyboard.discard_keys()
        if paths and self.confirm(paths):
            self.enqueue(paths)

    def failed_actions(self, item: dict) -> None:
        """Enter on a failed upload: retry it, or copy the error, without learning a terminal shortcut."""
        detail = printable(item.get("detail") or "The upload failed.")
        width = max(20, view_size().columns - 1)
        told, room = wrap(detail, width), max(1, view_size().lines - 8)  # the choices stay on screen
        if len(told) > room:
            told = [*told[:room - 1], paint("\u2026", "textMuted")]
        lines = [*self.header_lines(), "", *told, "",
                 "\033[4m1  Retry\033[24m", *(["\033[4m2  Copy error\033[24m"] if shutil.which("pbcopy") else []), "", "Esc  back"]
        options = {}
        for index, row in enumerate(lines, start=1):
            if row.startswith("\033[4m1"):
                options[index] = "1"
            elif row.startswith("\033[4m2"):
                options[index] = "2"
        kind, value, _clicked = self.answer(
            lines, lambda column, row: options.get(row, "") if column < 24 else "")
        if value == "1":
            self.uploads.retry(item)
        elif value == "2" and shutil.which("pbcopy"):
            copied = subprocess.run(["pbcopy"], input=item.get("detail") or "", text=True).returncode == 0
            self.note = (Toned("Error copied. Your files were not changed.", "verified") if copied
                         else Toned("The error couldn't be copied.", "error"))

    def ask(self, item: dict) -> None:
        """A name is taken in Drive. Nothing there changes unless the person says so."""
        uploads = self.uploads
        differs = item["ask"] == "differs"
        others = uploads.same_question(item)
        copy = numbered_copy(Path(item["path"]))
        choices = [("copy", "Keep both. Yours will be saved as a numbered copy.")]
        if differs:
            choices.append(("replace", "Replace the version in Drive with yours."))
        choices.append(("", "Decide later."))
        width = max(20, view_size().columns - 1)
        told = wrap(clash_detail(item), width)
        told += wrap(printable(f"If you keep both, yours will be saved as {copy}."), width)
        scope = wrap(f"Your choice also applies to {len(others)} more with the same problem.", width) if others else []
        head = [f"\033[1m{row}\033[0m" for row in wrap("What would you like to do?", width)]
        header = self.header_lines() if view_size().lines >= 10 else [self.header_lines()[0]] if view_size().lines >= 6 else []
        room = max(1, view_size().lines - 1 - len(header) - len(choices))  # every choice stays on screen
        extra = wrap("Click an option or press its number.", width)
        if len(scope) + len(head) + len(extra) + 2 > room:
            extra = []
        if len(scope) + len(head) > room:
            scope = [clip(f"For all {len(others) + 1} like this:", width)] if others else []
            head = head[:max(0, room - len(scope))]  # how many files it covers matters more than the question
        body = [*scope, *([""] if extra else []), *head, *extra][-room:]
        body = told[:room - len(body)] + body
        lines = [*header, *body]
        rows, replace_row = {}, 0
        for number, (action, text) in enumerate(choices, start=1):
            rows[len(lines) + 1] = str(number)
            replace_row = len(lines) + 1 if action == "replace" else replace_row
            shown = f"\033[4m{text}\033[24m"
            lines.append(f"{number}  {paint(shown, 'error') if action == 'replace' else shown}")
        while True:
            kind, value, clicked = self.answer(lines, lambda _column, row: rows.get(row, ""))
            actions = {str(number): action for number, (action, _text) in enumerate(choices, start=1)}
            choice = actions.get(value, "") if kind == "key" else ""
            if not choice or not (clicked or self.keyboard.idle(0.1)):
                return
            if choice == "copy" or self.sure_to_replace([item, *others], replace_row):
                break
            if self.keyboard_closed:
                return
        for each in [item, *others]:
            uploads.retry(each, choice)

    def answer(self, lines: list, clicked_key) -> tuple:
        """Show a question and wait for one fresh key or click."""
        while True:
            screen(lines)
            while not self.keyboard.idle(0.3):  # a held or pasted key must not answer
                if self.keyboard.next()[1] == "QUIT":
                    return "key", "QUIT", False
            kind, value = self.keyboard.next_action()
            if not isinstance(lines[0], Chrome) or not self.theme_click(kind, value):
                break
            head_count = sum(1 for row in lines[:2] if isinstance(row, Chrome))
            lines[:head_count] = self.header_lines()[:head_count]
        if kind == "click":
            column, row = (int(part) for part in value.split(";"))
            return "key", clicked_key(column, row), True
        return kind, value, False

    def sure_to_replace(self, items: list, came_from: int = 0) -> bool:
        """Only Y replaces. N or Esc goes back. Every other key does nothing."""
        question = replace_question(items)
        while True:
            size = shutil.get_terminal_size()  # laid out again after every key, in case the window has changed
            width = max(24, view_size().columns - 1)
            lines = wrap(question, width)
            height = view_size().lines
            head = self.header_lines() if height >= 8 else [self.header_lines()[0]]  # keep title + [Theme] and both answers on screen
            fits = len(lines) <= height - len(head) - 3 and view_size().columns > width
            if not fits:
                lines = wrap("Make this window larger to read the question first.", width)[:max(1, height - len(head) - 3)]
            # The answers have a row to themselves: how wide a terminal draws a file name is not
            # certain, and it must never move "Yes" under a click meant for something else.
            lines = [*head, *lines, *([""] if height > 4 else [])]
            if len(lines) + 1 == came_from:  # "Replace" was clicked on that row: a double click must not land on Yes
                lines.append("")
            answers = len(lines) + 1
            lines.append(ANSWERS)

            def clicked_key(column: int, at: int) -> str:
                return clicked(answers, f"{column};{at}")

            kind, value, by_click = self.answer(lines, clicked_key)
            if size != shutil.get_terminal_size():
                continue  # what was answered is no longer what is on screen
            if value == "QUIT":
                self.keyboard_closed = True
                return False
            if kind != "key" or not (by_click or self.keyboard.idle(0.1)):
                continue
            if value in ("y", "Y") and fits:
                return True
            if value in ("n", "N", "ESC"):
                return False

    def change_unlock_code(self) -> None:
        """Option 4. The code is not shown, and a wrong one changes nothing."""
        if not sealed.bundle():
            self.note = Toned(f"This copy has no locked installer. Ask {contact()} for the one with your unlock code.", "attention")
            return
        code = ""
        while True:
            screen([*self.header_lines(), "", "Enter or change unlock code",
                    "Type or paste it, then press Enter. Esc cancels.", "", "•" * min(len(code), 16)])
            kind, value = self.keyboard.next_action()
            if self.theme_click(kind, value):
                continue
            if kind == "key" and value in ("ESC", "QUIT"):
                return
            if kind in ("drop", "piece"):
                code += "".join(char for char in value if char.isprintable())
                if "\n" not in value and "\r" not in value:
                    continue
                kind, value = "key", "\n"
            if value in ("\n", "\r") and kind == "key":
                problem = unlock(code)
                if not problem:
                    self.use_new_client()
                self.note = Toned(problem, "error") if problem else Toned("This Mac is unlocked.", "verified")
                return
            if kind == "key" and value in ("\x7f", "\b") and code:
                code = code[:-1]
            elif kind == "key" and len(value) == 1 and value.isprintable():
                code += value

    def run_command(self, name: str) -> None:
        """A / command. These are the actions that used to hide behind a letter."""
        command, _space, argument = name.partition(" ")
        if command == "/themes":
            theme = argument.strip().lower()
            allowed = THEME_NAMES
            if not theme:
                self.theme_menu()
            elif theme in allowed:
                self.apply_theme(theme)
            else:
                self.note = Toned("Choose a theme: " + ", ".join(allowed) + ".", "attention")
        elif name == "/account":
            self.account_menu()
        elif name in ("/clear", "/pause-all", "/resume-all") and not self.uploads_open:
            self.note = "Open GOOGLE DRIVE and sign in first."
        elif name == "/clear":
            self.following = True
            self.uploads.clear_done()
            self.note = Toned("Finished uploads were cleared from this list. Your files were not deleted.", "verified")
        elif name == "/pause-all":
            self.uploads.pause_all()
        elif name == "/resume-all":
            count = self.uploads.resume_all()
            self.note = f"Resumed {plural(count, 'upload')}." if count else "Nothing is paused."
        elif name == "/rules":
            path = rules_path()
            self.note = (f"Naming rules: {path}" if path.exists()
                         else "No naming rules file yet. Drag one onto ORGANIZE.")
        elif name == "/undo":
            if self.organizing:
                self.handle("key", "z", [])  # the same folder and the same order as Z
            else:
                self.note = "Open ORGANIZE and highlight the folder first."
        elif name == "/help":
            self.show_help()

    def bar_key(self, value: str) -> bool:
        if value in ("ESC", "QUIT"):
            self.bar = self.search = ""
            self.searching = False
            return value != "QUIT"
        if value in ("\n", "\r"):
            names = [name for name, _what in COMMANDS if name.startswith(self.bar)]
            if self.bar.startswith("/themes ") or self.bar in names:
                chosen = self.bar
            else:
                chosen = names[0] if len(names) == 1 else ""
            if chosen:
                self.bar = ""
                self.searching = False
                self.run_command(chosen)
            elif not names:
                self.search, self.bar, self.searching = self.bar_query(), "", False
            return not self.signed_out
        if value in ("\x7f", "\b"):
            self.bar = self.bar[:-1]
            self.search = self.bar_query()
            if not self.bar:
                self.searching = False
            return True
        if len(value) == 1 and value.isprintable():
            self.bar += value
            self.search = self.bar_query()
        return True

    def close_bar(self) -> None:
        self.bar = self.search = ""
        self.searching, self.new_folder = False, None

    def bar_lines(self, width: int, height: int) -> list:
        """The open bar, with the commands that match, or the filter that is still on."""
        if self.bar:
            typed = paint(clip(f"{self.bar}_", width - 1), "primary", bold=True)
            if height < 22:
                return [typed]
            if self.bar.startswith("/themes "):
                wanted = self.bar[len("/themes "):].strip().lower()
                names = "  ".join(name for name in THEME_NAMES if name.startswith(wanted))
                return [typed, *(paint(f"  {row}", "textMuted") for row in wrap(names, width - 3))]
            return [typed, *(paint(f"  {name:<12} ", "primary") + paint(clip(what, max(0, width - 16)), "textSecondary")
                             for name, what in COMMANDS if name.startswith(self.bar))]
        if self.search:
            return [paint(clip(f"Showing only names with: {self.search}   Esc shows all", width - 1), "attention")]
        return []

    def bar_query(self) -> str:
        """What the list is filtered by. A command being typed filters nothing."""
        if not self.bar.startswith("/"):
            return self.bar
        if self.bar.startswith("/themes ") or any(name.startswith(self.bar) for name, _what in COMMANDS):
            return ""
        return self.bar[1:]

    def folder_name_key(self, value: str) -> bool:
        if value in ("ESC", "QUIT"):
            self.new_folder = None
            return value != "QUIT"
        if value in ("\n", "\r"):
            self.make_named_folder()
            return True
        if value in ("\x7f", "\b"):
            self.new_folder = self.new_folder[:-1]
            return True
        if len(value) == 1 and value.isprintable():
            self.new_folder += value
        return True

    def show_help(self) -> None:
        while True:
            width = max(1, view_size().columns - 1)
            lines = [*self.header_lines(), "", "Keys stay the same on every tab.", "",
                     "ORGANIZE   S sort   U upload   C compress   O Finder   Z put back   B before",
                     "GOOGLE DRIVE   Enter open   U upload here   N new folder",
                     "UPLOADS   Space pause   Enter fix or retry   X remove from list   [ ] reorder",
                     "Everywhere   Tab next tab   Esc back   / search or a command   Q quit", "",
                     *wrap("Commands: " + "  ".join(name for name, _what in COMMANDS), width),
                     *wrap("/themes " + "  ".join(THEME_NAMES), width), "", "Esc back"]
            screen(lines)
            if not self.theme_click(*self.keyboard.next_action()):
                return

    def make_named_folder(self) -> None:
        name = (self.new_folder or "").strip()
        self.new_folder = None
        if not name or not self.stack or not self.auth:
            self.note = "Open a drive first." if not self.stack else "Type a folder name first."
            return
        if not self.yes_no(f"Create the folder {name}?", (f"In: {self.location()}",), whole=True):
            self.note = "Cancelled. No folder was created."
            return
        try:
            create_folder(self.auth, self.stack[-1]["id"], name, quiet=True)
        except (SystemExit, OSError) as exc:
            self.note = Toned(f"The folder wasn't created. {exc}", "error")
            return
        self.cache.pop(self.stack[-1]["id"], None)
        self.note = Toned(f"Created folder {name}.", "verified")

    def open_drive_row(self, number: int, rows: list) -> None:
        if not rows or not (0 <= number < len(rows)):
            return
        item = rows[number]
        if item.get("mimeType") != FOLDER_MIME:
            return
        self.stack.append({"id": item["id"], "name": item["name"]})
        self.index, self.search, self.searching, self.bar = 0, "", False, ""

    def account_menu(self) -> None:
        """Switch to another account, or sign out. Anything but s or o changes nothing."""
        uploads = self.uploads
        if not uploads.shared.busy.acquire(timeout=10):  # it must not write one account's list to another
            self.note = Toned("Still updating your uploads list. Try again in a moment.", "attention")
            return
        try:
            self.change_account()
        finally:
            uploads.shared.busy.release()

    def change_account(self) -> None:
        uploads = self.uploads
        with uploads.lock:
            if uploads.current:
                self.note = Toned("Pause your uploads first: type /pause-all.", "attention")
                return
            uploads.frozen = True
            unfinished = sum(item["status"] != "done" for item in uploads.items)
        try:
            lines = [*self.header_lines(), "",
                     f"Account · {self.account}", "",
                     *painted(Toned(leaving_warning(unfinished, bool(sharing())), "attention"),
                              view_size().columns - 1),
                     "",
                     "\033[4m1  Switch Google account\033[24m",
                     "\033[4m2  Sign out\033[24m",
                     f"\033[4m3  One list on all your Macs\033[24m  {'on' if sharing() else 'off'}",
                     "If you use Drive Tunnel on more than one Mac, you can see the same uploads list on all of them.",
                     "\033[4m4  Enter or change unlock code\033[24m",
                     "", "Esc  back"]
            options = {index + 1: str(number) for number, index in enumerate(
                (n for n, row in enumerate(lines) if row.startswith("\033[4m")), start=1)}
            while True:
                screen(lines)
                self.keyboard.discard_keys()
                kind, value = self.keyboard.next_action()
                if not self.theme_click(kind, value):
                    break
                lines[:2] = self.header_lines()
            value = value.lower() if len(value) == 1 else value
            if kind == "click":
                column, row = (int(part) for part in value.split(";"))
                label = lines[row - 1].split("\033[24m")[0] if row in options else ""  # the words, not the space after them
                value = options[row] if 1 <= column <= columns(SGR.sub("", label)) else ""
            if value not in ("1", "2", "3", "4") or not (kind == "click" or kind == "key" and self.keyboard.idle(0.1)):
                return
            if value == "4":
                self.change_unlock_code()
                return
            if value == "3":
                if sharing():
                    self.stop_sharing()
                else:
                    self.ask_to_share()
                uploads.shared.forget(fresh=uploads.shared.fresh)
                uploads.shared.wake.set()
                return
            if value == "2":
                screen([*self.header_lines(), "", paint("Signing out...", "primary")])
                uploads.shared.sync(leaving=True)
                try:
                    self.leftover = sign_out()
                finally:  # whatever happens, this window is signed out too
                    if not TOKEN_PATH.exists():
                        uploads.auth, self.auth, self.signed_out = None, None, True
                        uploads.clear()
                return
            if value == "1":
                self.switch_account()
        finally:
            uploads.frozen = False
            uploads.wake.set()

    def switch_account(self) -> None:
        if not self.auth:
            self.note = Toned("You're not signed in. Open GOOGLE DRIVE to sign in.", "attention")
            return
        screen([*self.header_lines(), "", WAITING[0], "", paint(WAITING[1], "textMuted")])
        self.keyboard.discard_keys()
        try:
            client = load_client()  # an unlock code may have brought another one
            token = sign_in(client, lambda: waiting_key(self.keyboard))
            if not token:
                self.note = Toned(f"Cancelled. You're still signed in as {self.account}.", "textMuted")
                return
            email = account_of(token)
        except SystemExit as exc:
            self.note = Toned(f"{exc} You're still signed in.", "error")
            return
        if email != self.account:
            self.uploads.shared.sync(leaving=True)
        with self.uploads.lock:
            keep_sign_in(token, email)
            self.auth.client, self.auth.token = client, token  # the queue uses the same sign-in
            if email == self.account:
                self.note = Toned("You're still signed in. Nothing changed.", "verified")
                return
            self.uploads.clear()
        self.sending, self.stack_before = None, []  # the last account's folders are not this one's
        self.close_bar()
        self.account, self.stack, self.cache = email, [], {}
        self.index, self.search, self.typed, self.ready = 0, "", "", False
        self.searching = self.quit_asked = False
        self.chosen, self.clicks, self.remove_asked = 0, {}, None
        self.keyboard.discard_keys()
        self.keyboard.pending = []  # a file dropped while switching must be dropped again
        self.note = Toned("Signed in. Open a drive to get started.", "verified")

    def confirm(self, paths: list) -> bool:
        """Show what will be sent, then ask. More drops add to the list."""
        while True:
            window = view_size()
            width = max(20, window.columns - 1)
            sizes = [tree_size(path) for path in paths]
            into = wrap(printable(self.location()), width - 6)
            most = max(1, window.lines - 10)  # the place, one file and the question always fit
            fits = window.lines >= 11 and len(into) <= most
            lines = [f"To: {self.drive_label(into[0])}"]
            lines += [f"    {self.drive_label(part)}" for part in into[1:]]
            told = []
            if self.stack and self.stack[0]["id"] == MY_DRIVE["id"]:
                told += wrap("New files here belong to you, not a team. Replaced files keep their owner.", width)
            if sent_last_day() + sum(size for _count, size in sizes) > DAILY_LIMIT:
                told += painted(Toned("This goes over Google's 750 GB daily limit. Some files will have to wait.", "attention"), width)
            lines.append("")
            room = max(1, min(12, window.lines - len(lines) - 9 - len(told)))
            for path, (count, size) in list(zip(paths, sizes))[:room]:
                about = f"({plural(count, 'file')}, {human(size)})" if path.is_dir() else f"({human(size)})"
                name = clip(printable(path.name) + ("/" if path.is_dir() else ""), max(8, width - 4 - len(about)))
                lines.append(f"  {name}  {about}")
            if len(paths) > room:
                lines.append(paint(f"  and {len(paths) - room} more", "textMuted"))
            if told and len(lines) + 1 + len(told) <= window.lines - 7:
                lines += ["", *told]
            if not fits:
                lines = ["Make this window taller.", f"\033[1mUpload these?\033[0m", ANSWERS]
                shown, answers = self.with_header(lines, len(lines))
            else:
                shown, answers = self.with_header(*question("Upload these?", lines, width))
            screen(shown)
            self.keyboard.discard_keys()
            asked = time.monotonic()
            kind, value = self.keyboard.next()
            if self.theme_click(kind, value):
                continue
            answer = clicked(answers, value) if kind == "click" and time.monotonic() - asked >= CLICK_WAIT else ""
            if kind in ("drop", "piece"):
                paths += [path for path in dropped_paths(value) if path not in paths]
            elif answer or kind == "click":
                if answer and (fits or answer == "n"):
                    return answer == "y"
            elif value in ("y", "Y"):
                if fits and self.keyboard.idle(0.1):
                    return True
            elif value in ("n", "N", "ESC", "q", "Q", "QUIT"):
                return False

    def use_this_folder(self) -> None:
        folder = self.stack[-1]
        # Saved so put and sync use the same folder, and the next launch opens here.
        remember_destination(
            {
                "drive_id": self.stack[0]["id"],
                "drive_name": self.stack[0]["name"],
                "folder_id": folder["id"],
                "folder_path": "/".join(part["name"] for part in self.stack[1:]),
                "stack": self.stack,
            }
        )
        self.setup = self.welcome = False

    def enqueue(self, paths: list) -> None:
        self.use_this_folder()
        added = self.uploads.add(paths, self.stack[-1]["id"], self.location())
        self.note = (Toned(f"Added {added} to your uploads. You can keep adding more.", "verified") if added
                     else Toned("Already in your uploads.", "textMuted"))

    def finish_choosing(self) -> None:
        """The last step of the first start: the open folder is where uploads go."""
        self.ready = True
        self.use_this_folder()
        self.welcome = True

    def twice(self, key: tuple) -> bool:
        """True when this is the second click on the same thing, soon enough to count as a double click."""
        now = time.monotonic()
        last, self.last_click = self.last_click, (now, key)
        double = bool(last) and last[1] == key and now - last[0] <= 0.5
        if double:
            self.last_click = ()  # a third click starts again
        return double

    def click(self, value: str) -> None:
        column, row = (int(part) for part in value.split(";"))
        if self.on_theme_button(column, row):
            self.theme_menu()
            return
        if row == 1 and self.account_span and self.account_span[0] <= column <= self.account_span[1]:
            self.account_menu()
            return
        if not self.tab_spans:
            self.header_lines()
        if row == self.tabs_row:  # as they were drawn, whatever has changed since
            for start, end, key in self.tab_spans:
                if start <= column <= end:
                    self.show_tab(key)
                    return
            return
        action, item = self.clicks.get(row, ("", None))
        if action == "use":
            if column <= len("Use this folder"):
                self.finish_choosing()
            return
        if action == "drive":
            self.index = item
            rows = getattr(self, "drive_rows", None) or []
            if item < len(rows) and self.twice(("drive", rows[item]["id"])):
                self.open_drive_row(item, self.drive_rows)
            return
        if action == "organize":
            if item[0] == "answer":
                item = ({"y": "accept", "n": "decline"}.get(clicked(item[1], value), ""),)
            elif item[0] == "place":
                self.cursor = item[1]
                rows = self.listing()
                if item[1] >= len(rows) or not self.twice(("place", rows[item[1]][1], rows[item[1]][2])):
                    return
            self.organize_click(item)
            return
        with self.uploads.lock:
            listed = self.upload_items() if self.ready else self.uploads.listed()  # a folder search hides no uploads
            if item not in listed:
                return
            self.chosen, self.following = listed.index(item), False
        if action == "ask" and item.get("ask") and item["status"] == "failed":
            self.ask(item)

    def handle(self, kind: str, value: str, rows: list) -> bool:
        """Act on one event. False means quit."""
        if kind == "none":
            return True
        if kind == "click":
            self.note = ""
            self.click(value)
            return not self.signed_out
        if kind in ("drop", "piece") and self.new_folder is not None and not self.organizing:
            self.note, self.new_folder = "", self.new_folder + "".join(filter(str.isprintable, value))
            return True
        # Typed quickly, "'s" arrives in one read like a dropped path. While searching it is one
        # only if a path follows the quote.
        if (kind == "piece" and self.searching and not self.ready and value[0] in "'\"~"
                and not re.match(r"[/~]|[A-Za-z]:", value[1:]) and not dropped_paths(value)):
            text = "".join(filter(str.isprintable, value))
            self.note, self.index = "", 0
            if self.bar:  # Enter reads the bar again
                self.bar += text
                self.search = self.bar_query()
            else:
                self.search += text
            return True
        if kind in ("drop", "piece"):
            if self.organizing:
                return self.organize_receive(kind, value)
            whole = kind == "drop" and value  # a marked paste arrives complete
            paths = dropped_paths(value) if whole else dropped_paths(self.typed + value)
            if not paths and whole:
                self.typed = ""
                self.note = Toned(f"Can't find {value.strip()[-60:]}", "error")
                return True
            if not paths:
                # Possibly only the first piece. Keep it and show it. The rest is no search.
                self.close_bar()
                self.typed += value
                self.ready = bool(self.stack)
                self.note = "" if self.stack else Toned("Open a drive first, then drag it in again.", "attention")
                return True
            self.typed, self.sending = "", None  # what is dropped now is what they mean
            if not self.stack:
                self.note = Toned("Open a drive first, then drag it in again.", "attention")
            elif self.confirm(paths):
                self.enqueue(paths)
            return True
        self.note = ""
        # On Organize, q quits even after a folder search or a half-received drop.
        if not self.bar and (self.new_folder is None or self.organizing) and (value == "QUIT" or (
            value in ("q", "Q") and (self.organizing or not self.typed)
            and (self.ready or self.organizing or not self.searching)
        )):
            if self.uploads.current and not self.quit_asked and value in ("q", "Q"):
                self.quit_asked = True
                self.note = Toned("Still uploading. Press Q again to quit. You can finish next time.", "attention")
                return True
            return False
        self.quit_asked = False
        if self.bar and value == "\t":
            self.close_bar()
        if self.bar:
            going = self.bar_key(value)
            if not self.bar and self.organizing and (self.sorted or self.plan is not None):
                self.search = ""  # a preview has no list to search
            return going
        if self.new_folder is not None and not self.organizing:
            return self.folder_name_key(value)
        if self.organizing:
            if self.typed and len(value) == 1 and value.isprintable():  # the rest of a dropped path
                return self.organize_receive("piece", value)
            if value == "\t":
                self.show_tab("folders")
            elif value == "/" and not self.text_follows():
                self.bar, self.search, self.searching = "/", "", True
            elif self.sorted:
                self.sorted_key(value)
            elif value in ("a", "A"):
                self.sort_with_ai()
            elif value in ("u", "U"):
                listed = self.listing() if self.plan is None else []
                self.send_to_drive(self.highlighted_folder() if self.plan is not None else
                                   listed[max(0, min(self.cursor, len(listed) - 1))][1] if listed else None)
            elif value in ("z", "Z") and self.plan is None:
                self.put_back_highlighted()
            elif value in ("o", "O"):
                self.organize_choose()
            elif value in ("c", "C"):
                if self.plan is None:
                    self.compress_highlighted()
                else:
                    self.organize_zip()
            elif value in ("s", "S") and self.plan is None:
                self.sort_unified()
            elif value in ("y", "Y") and self.plan is not None:
                if self.plan_shown and self.keyboard.idle(0.1):
                    self.organize_apply(confirmed=True)
            elif value in ("n", "N") and self.plan is not None:
                self.back()
            elif value in ("r", "R") and self.plan is not None:
                if self.plan_shown:
                    self.organize_apply()
            elif value in ("z", "Z"):
                root = self.sorted_last()
                if root:
                    self.sorted_undo(root)
                else:
                    self.organize_undo()
            elif value in ("UP", "DOWN"):
                step = -1 if value == "UP" else 1
                if self.plan is not None:
                    self.plan_index = max(0, self.plan_index + step)
                else:
                    self.cursor += step
            elif value in ("RIGHT", "\n", "\r") and self.plan is None:
                self.open_place()
            elif value in ("LEFT", "ESC"):
                self.back()
            elif (self.plan is None and not self.sorted and len(value) == 1
                  and value.isprintable() and not value.isspace()):
                self.bar, self.search = value, value
            return True
        if value == "\t":  # Folders, Uploads, Organize, and round again
            if self.sending:
                self.stop_sending()
            else:
                self.show_tab("organize" if self.ready else "queue")
            return True
        if self.ready and self.typed:
            return self.collect(value, rows)
        if self.ready:
            if value in ("ESC", "LEFT"):
                if self.search:
                    self.close_bar()
                else:
                    self.ready = False
            elif value == "/" and not self.text_follows():
                self.bar, self.search, self.searching = "/", "", True
            elif value in ("/", "'", '"', "~", "f"):  # a path arriving key by key
                return self.collect(value, rows)
            else:
                self.queue_key(value)
            return not self.signed_out
        inside = bool(rows) and rows[min(self.index, len(rows) - 1)].get("mimeType") == FOLDER_MIME
        if self.setup and not self.sending and self.stack and (value == " " or value in ("\n", "\r") and not inside):
            self.finish_choosing()  # Enter opens the highlighted folder, as everywhere, when there is one
            return True
        if value in ("n", "N") and not self.searching and self.stack and (self.sending or not self.setup):
            self.new_folder = ""
            return True
        if value in ("/", "'"):  # a drop brings the rest at once
            # While searching, an apostrophe is part of a name unless a path starts right after it.
            if self.text_follows("/" if value == "'" and self.searching else ""):
                if self.stack:  # a file dropped on the folder list
                    self.ready, self.search, self.searching, self.index = True, "", False, 0
                    return self.collect(value, rows)
                if not self.searching:
                    return True
            elif not self.searching:
                if value == "/":
                    self.bar, self.search, self.searching = "/", "", True
                elif self.stack:
                    self.ready = True
                    return self.collect(value, rows)
                return True
        if value in ("u", "U") and not self.searching:
            if not self.stack:
                self.note = Toned("Open a drive first.", "attention")
                return True
            if self.sending:
                self.send_here()  # the folder is saved only after a yes
                return True
            self.ready = True
            if self.setup:
                self.use_this_folder()
                self.welcome = True  # that screen says where files will go
            return True
        if value == "UP":
            self.index = max(0, self.index - 1)
        elif value == "DOWN":
            self.index = min(max(0, len(rows) - 1), self.index + 1)
        elif value in ("RIGHT", "\n", "\r"):
            if rows and rows[self.index].get("mimeType") == FOLDER_MIME:
                item = rows[self.index]
                self.stack.append({"id": item["id"], "name": item["name"]})
                self.index, self.search, self.searching = 0, "", False
        elif value in ("LEFT", "ESC"):
            if self.searching or self.search:
                self.close_bar()
                self.index = 0
            elif self.sending and value == "ESC":
                self.stop_sending()
            elif self.stack:
                left = self.stack.pop()
                ids = [item["id"] for item in self.rows()]
                self.index = ids.index(left["id"]) if left["id"] in ids else 0
            elif self.sending:
                self.stop_sending()
        elif value in ("\x7f", "\b"):
            self.search, self.index = self.search[:-1], 0
        elif self.searching and len(value) == 1 and value.isprintable():
            self.search, self.index = self.search + value, 0
        elif not self.bar and len(value) == 1 and value.isprintable() and not value.isspace():
            self.bar, self.search = value, value
        return True

    def text_follows(self, first: str = "") -> bool:
        """Whether more text is arriving. Arrow keys and mouse reports do not count."""
        if self.keyboard.idle(0.05):
            return False
        kind, value = event = self.keyboard.next()
        self.keyboard.pending.insert(0, event)  # looked at, not used up
        if first:
            return kind in ("drop", "piece", "key") and value.startswith(first)
        return kind in ("drop", "piece") or (kind == "key" and len(value) == 1 and value.isprintable())

    def collect(self, value: str, rows: list) -> bool:
        """Build up a path from single keys, and use it once it names something real."""
        finished = value in ("\n", "\r")
        if value == "ESC":
            self.typed = ""
        elif value in ("\x7f", "\b"):
            self.typed = self.typed[:-1]
        elif len(value) == 1 and value.isprintable():
            self.typed += value
        if not self.typed and self.sending:  # that was no file: back to choosing a place
            self.ready = False
        if not self.typed or not (finished or self.keyboard.idle(0.4)):
            return True
        paths = dropped_paths(self.typed)
        # Without Enter, ignore short matches such as "/" while someone is still typing.
        if paths and (finished or all(len(path.parts) > 2 for path in paths)):
            return self.handle("drop", "", rows)
        if finished:
            self.note = Toned("Can't find that file. Press Esc, then drag it in again.", "error")
        return True

    def run(self) -> None:
        while True:
            try:
                self.refresh_mac_theme()
                if self.uploads.auth and sharing() is None and not (self.typed or self.searching) and self.keyboard.idle(0):
                    with self.uploads.lock:  # asked once there is something to show, not during setup
                        first_done = any(item["status"] == "done" for item in self.uploads.items)
                    if first_done:
                        self.ask_to_share()
                while self.uploads.changed:  # show what has just arrived in Drive
                    self.cache.pop(self.uploads.changed.pop(), None)
                rows = [] if self.ready or self.organizing else self.rows()
                if not self.ready:
                    self.index = min(self.index, max(0, len(rows) - 1))
                self.draw(rows)
                if not self.keyboard.wait(0.5):
                    continue
                if not self.handle(*self.keyboard.next(), rows):
                    return
            except (SystemExit, OSError) as exc:
                if isinstance(exc, GoogleError) and exc.status == 404 and self.stack:
                    # The saved folder was moved or deleted since last time.
                    self.stack, self.index, self.note, self.ready = [], 0, scrub(str(exc)), False
                    continue
                problem = scrub(str(exc))
                if isinstance(exc, FileNotFoundError) and exc.filename:  # deleted, or its drive was unplugged
                    problem = f"Can't find {printable(Path(str(exc.filename)).name)}. Reconnect its drive, then drag it in again."
                message = painted(Toned(problem, "error"), view_size().columns - 1)
                screen([*self.header_lines(), "", *message, "", paint("Press any key to try again, ← to go back, or Q to quit.", "error")])
                _kind, value = self.keyboard.next_action()
                if value in ("q", "Q", "QUIT"):
                    return
                if value in ("LEFT", "ESC") and self.stack:
                    self.stack.pop()
                    self.index, self.ready = 0, False


def underline(label: str, words: str) -> str:
    """Mark what to do. Underlining works with or without color."""
    return label.replace(words, f"\033[4m{words}\033[24m", 1) if words else label


def named(name: str) -> str:
    """A folder's name in quotes, short enough for the key list."""
    name = printable(name)
    return f'"{name}"' if columns(name) <= 24 else f'"{clip(name, 23)}\u2026"'


KEYCAPS = {"Enter": "\r", "Esc": "ESC", "Tab": "\t", "Space": " ", "\u2190": "LEFT"}  # the others are the letter itself


def legend(keys: list, width: int) -> list:
    """The key list at the bottom, wrapped so none of it is cut off."""
    theme, tc = current_theme(), themes.is_truecolor()
    plain = themes.no_color()
    lines, spans, used = [""], [[]], 0
    for key, action in keys:
        if plain:
            item_w = columns(key) + 1 + columns(action) + 3
        else:
            item_w = columns(key) + 2 + columns(action) + 2
        if used and used + item_w > width:
            lines.append("")
            spans.append([])
            used = 0
        cap = used + columns(key) + 2 * (not plain)  # a key cap has a space at each side
        if key == "\u2191\u2193":
            half = used + (cap - used) // 2
            spans[-1] += [(used + 1, half, "UP"), (half + 1, cap, "DOWN")]
        elif key in KEYCAPS or len(key) == 1 and key != "Y":  # a yes is only ever the answer row
            spans[-1].append((used + 1, cap + plain + columns(action), KEYCAPS.get(key, key.lower())))
        if plain:
            lines[-1] += f"\033[1m{key}\033[22m {action}   "
        else:
            chip = themes.key_chip(key, theme, tc)
            rest = paint(f"{action}  ", "textSecondary", bg="surface")
            lines[-1] += chip + rest
        used += item_w
    rows = [Keys(line) for line in lines]
    for row, places in zip(rows, spans):
        row.spans = tuple(places)
    return rows


def upload_dropped(
    auth: Auth, parent_id: str, path: Path, recheck: frozenset = frozenset(), conflict: str = "",
    approved: frozenset | None = None,
) -> str:
    """A file goes into the folder. A folder arrives as a folder of the same name."""
    if path.is_file():
        return upload_one(
            auth, path, parent_id, False, verify=True, recheck=str(path) in recheck, conflict=conflict,
            approved=approved,
        )
    files = list(iter_local_files(path))
    if not files:
        say(f"Nothing to upload in {path.name}.", "textMuted")
        return "skipped"
    found = [item for item in find_child(auth, parent_id, path.name) if item.get("mimeType") == FOLDER_MIME]
    if STOP.is_set():
        raise KeyboardInterrupt
    target = found[0]["id"] if found else create_folder(auth, parent_id, path.name)
    counts = sync_tree(
        auth, path, files, target, DEFAULT_JOBS, verify=True, recheck=recheck, conflict=conflict,
        approved=approved,
    )
    return "uploaded" if counts["uploaded"] else "skipped"


def say_wrapped(text: str, color: str = "") -> int:
    """For the plain window before the full-screen view. A terminal would cut a word in two. Returns the rows used."""
    rows = wrap(text, max(20, min(79, view_size().columns - 1)))
    for row in rows:
        eprint(tone(row, color) if color else row)
    return len(rows)


class Latest:
    """The bottom of a setup step: only the latest message, then what the person types."""

    def __init__(self):
        self.rows = 0

    def say(self, text: str, color: str) -> None:
        self.rows += say_wrapped(text, color)

    def ask(self) -> str:
        text = input("> ")
        self.rows += 1 + max(0, columns(text) + 1) // max(1, view_size().columns)
        self.clear()
        return text.strip()

    def clear(self) -> None:
        if self.rows and sys.stderr.isatty():
            eprint(f"\033[{self.rows}A\r\033[J", end="")
        self.rows = 0


def first_time() -> bool:
    """Step 1: ask for the connection file, so a new computer needs no commands. False if skipped."""
    eprint("\033[1mLet's get you set up\033[0m\nThere are three short steps.\n")
    if sealed.bundle():
        return enter_code()
    eprint("\033[1mStep 1 of 3: Add your connection file\033[0m")
    say_wrapped("This file links Drive Tunnel to your company's Google Drive. You only need to add it once.")
    eprint("\nDrag the file into this window, then press Enter.\n")
    say_wrapped("It's probably in your Downloads folder, and its name usually starts with "
                f'"client_secret". Keep it private. If you don\'t have it, ask {contact()}.')
    eprint("\nOnly organizing folders today? Type \033[1mskip\033[0m, then press Enter.\n")
    latest = Latest()
    while True:
        text = latest.ask()
        if text.lower() == "skip":
            return False
        if not text:  # people press Enter before dragging: that is not a choice to skip
            latest.say("Drag your connection file into this window first, or type skip.", "attention")
        elif problem := dropped_connection(text):
            latest.say(problem, "error")
        else:
            eprint(tone("\u2713 Connection file added\n", "verified"))
            return True


def enter_code() -> bool:
    """Step 1 with an installer that has everything locked inside: one code. False if skipped."""
    eprint("\033[1mStep 1 of 3: Enter your unlock code\033[0m")
    say_wrapped("It links this Mac to your company's Google Drive and turns on the AI key. You only need to enter it once.")
    say_wrapped(f"Each computer has its own code. If you don't have one, ask {contact()}.")
    eprint("\nType or paste the code, then press Enter.")
    eprint("\nOnly organizing folders today? Type \033[1mskip\033[0m, then press Enter.\n")
    latest = Latest()
    while True:
        text = latest.ask()
        if text.lower() == "skip":
            return False
        if not text:
            latest.say("Enter your unlock code first, or type skip.", "attention")
        elif problem := unlock(text) if sealed.plain_code(text) else dropped_connection(text) and WRONG_CODE:
            latest.say(problem, "error")
        else:
            eprint(tone("\u2713 This Mac is unlocked\n", "verified"))
            return True


def dropped_connection(text: str) -> str:
    """Save a connection file dragged into the window. Returns what is wrong with it, or ""."""
    try:
        paths = dropped_paths(text)
    except (OSError, ValueError, RuntimeError):  # typed text that can't be a path
        paths = []
    if len(paths) != 1:
        return NOT_THE_FILE
    try:
        connect(paths[0])
    except SystemExit as exc:
        return str(exc)
    return ""


def sign_in_step(numbered: bool) -> str:
    """Step 2: sign in, as many tries as it takes. Returns the account, or "" if skipped."""
    eprint(f"\033[1m{'Step 2 of 3: ' if numbered else ''}Sign in\033[0m")
    eprint("Press Enter to open your browser, then choose your \033[1mwork\033[0m account.")
    eprint("\nOnly organizing folders today? Type \033[1mskip\033[0m, then press Enter.\n")
    latest = Latest()
    while True:
        text = latest.ask()
        if text.lower() == "skip":
            return ""
        if text:  # a new connection file, when Google refuses the old one
            problem = dropped_connection(text)
            latest.say(problem or "\u2713 Connection file added. Press Enter to sign in.", "error" if problem else "verified")
            continue
        try:
            token = sign_in_with_keys(latest)
            email = account_of(token) if token else ""
            latest.clear()  # first, so that a warning from the next step stays on screen
            if token:
                keep_sign_in(token, email)
        except SystemExit as exc:
            latest.clear()
            cancelled = str(exc) == CANCELLED  # the person's own choice: nothing went wrong
            latest.say(try_again(str(exc)), "textMuted" if cancelled else "error")
            continue
        latest.clear()
        if token:
            eprint(tone(f"\u2713 Signed in as {email}", "verified"))
            return email
        latest.say(try_again(CANCELLED), "textMuted")


def try_again(problem: str) -> str:
    """What went wrong, and that Enter tries again."""
    if problem.startswith(OFFLINE):
        return f"{OFFLINE}, then press Enter to try again."
    if problem == REFUSED:
        return f"{REFUSED} Press Enter, then choose your work account."
    if problem.startswith("Google refused the sign-in."):
        return ("Google refused the sign-in. Press Enter to try again. "
                f"If it keeps happening, ask {contact()} for a new connection file, then drag it in here.")
    return f"{problem.replace(' Try signing in again.', '')} Press Enter to try again."


def sign_in_with_keys(latest: Latest):
    """Sign in from the plain window, where Enter opens the browser again and Esc cancels."""
    import termios
    import tty
    fd = sys.stdin.fileno()
    keyboard, saved = Keyboard(fd), termios.tcgetattr(fd)
    started, told = time.monotonic(), False
    for line in WAITING:
        latest.say(line, "primary")

    def pressed() -> str:
        nonlocal told
        if not told and time.monotonic() - started > 30:
            told = True  # Google shows a blocked account in the browser and never tells Drive Tunnel
            latest.say("Still signing in? Take your time.", "attention")
            latest.say("If Google says your account is blocked, press Enter and choose your work account.", "attention")
        return waiting_key(keyboard)

    try:
        tty.setcbreak(fd)
        return sign_in(load_client(), pressed)
    finally:
        termios.tcsetattr(fd, termios.TCSAFLUSH, saved)  # keys pressed meanwhile answer nothing later


def waiting_key(keyboard) -> str:
    if not keyboard.wait(0):
        return ""
    value = keyboard.next()[1]
    return "again" if value in ("\n", "\r") else "cancel" if value in ("ESC", "q", "Q", "QUIT") else ""


def set_up() -> tuple:
    """Steps 1 and 2, from the first unfinished one: (sign-in, account, ""), or (None, ..., what skipping means)."""
    numbered = not load_config().get("destination")  # someone signing back in is not setting up
    skipped = "Skipped for now. You can sort folders. To upload, open the GOOGLE DRIVE tab and "
    if "client_id" not in load_config() and not first_time():
        again = "enter your unlock code." if sealed.bundle() else "add your connection file."
        return None, "not signed in", skipped + again
    account = sign_in_step(numbered)
    if not account:
        return None, "not signed in", skipped + "sign in."
    return Auth(), account, ""


def newer_version() -> str:
    """The latest release on GitHub if it is newer than this one, or "". Sends nothing about you."""
    url = "https://api.github.com/repos/bptn/drive-tunnel/releases/latest"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "drive-tunnel"}), timeout=10) as reply:
            latest = json.load(reply)["tag_name"].removeprefix("v")
        numbers = [tuple(int(part) for part in version.split(".")) for version in (latest, VERSION)]
    except (OSError, http.client.HTTPException, ValueError, KeyError, TypeError, AttributeError):
        return ""  # offline, or no release yet: not worth interrupting anyone
    return ".".join(map(str, numbers[0])) if numbers[0] > numbers[1] else ""


def command_start(_args, ready: bool = False) -> None:
    """The full-screen view: no commands to remember."""
    try:
        import termios
        import tty
    except ImportError:
        raise SystemExit("The full-screen view only works on macOS and Linux. Use the put or sync command instead.") from None
    if not sys.stdin.isatty():
        raise SystemExit("The full-screen view needs a terminal window. Use the put or sync command instead.")
    lock = only_window()
    auth, account = None, "not signed in"
    if load_json(TOKEN_PATH, {}).get("refresh_token"):
        try:
            auth = Auth()
            account = signed_in_email(auth)
            use_account(account)
        except SignInEnded:
            auth = None
            eprint(tone("Google ended your last sign-in. Your uploads list is still here.\n", "attention"))
    skipped = ""
    if not auth:
        auth, account, skipped = set_up()
    organizing = bool(skipped)  # organizing a disk does not need Google; uploads stay closed
    keep_awake()

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)

    global SINK
    uploads = Uploads(auth)
    browser = Browser(auth, account, Keyboard(fd), uploads)
    attention = False
    if auth and load_config().get("destination"):
        with uploads.lock:
            attention = bool(uploads.paused or any(needs_choice(item) for item in uploads.items))
    browser.ready = (ready and not organizing) or (attention and not organizing)
    browser.organizing = organizing or (bool(auth) and not browser.ready and not organizing and bool(load_config().get("destination")))
    browser.uploads_open = not organizing
    if os.environ.get("DRIVE_TUNNEL_APP"):  # the installed app; a git copy is updated with git
        threading.Thread(target=lambda: setattr(browser, "update", newer_version()), daemon=True).start()
    if organizing:
        browser.note = Toned(skipped, "attention")
    elif not load_config().get("destination"):
        browser.setup, browser.note = True, Toned("\u2713 Signed in.", "verified")
    elif uploads.paused:
        browser.note = Toned("Some uploads are paused. Press Space for one, or type /resume-all.", "attention")
    # own screen, bracketed paste, no cursor, clicks reported
    view_on, view_off = ("\033[?1049h\033[?2004h\033[?25l\033[?1000h\033[?1006h\033[?7l",
                         "\033[0m\033[?7h\033[?1006l\033[?1000l\033[?25h\033[?2004l\033[?1049l")

    def finish_setup(browser) -> bool:
        """The steps that were skipped, in the plain window, and back to the view."""
        global SINK
        termios.tcsetattr(fd, termios.TCSAFLUSH, saved)
        eprint(view_off + "\033[H\033[J", end="")
        SINK = LOCAL.browser = None
        try:
            signed_in, name, skipped = set_up()
        finally:
            SINK, LOCAL.browser, LOCAL.frame = uploads, browser, None
            tty.setcbreak(fd)
            eprint(view_on, end="")
        if not signed_in:
            browser.note = Toned(skipped, "attention")
            return False
        browser.late_sign_in(signed_in, name)
        uploads.shared.thread.start()
        uploads.wake.set()
        return True

    browser.finish_setup = finish_setup
    try:
        LOCAL.browser, LOCAL.frame = browser, None
        eprint(view_on, end="")
        tty.setcbreak(fd)
        SINK = uploads
        uploads.thread.start()
        if auth:
            uploads.shared.thread.start()
        browser.run()
    finally:
        STOP.set()
        LOCAL.browser, LOCAL.frame = None, None
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        finally:
            eprint(view_off, end="")
        if uploads.current:
            eprint("Stopping the upload safely...")
        uploads.close()
        SINK = None
        lock.close()
    if browser.signed_out:
        eprint(f"You're signed out. {browser.leftover or 'Open Drive Tunnel again to sign back in.'}")


def command_selftest(_args) -> None:
    assert q_escape("A's") == "A\\'s"
    assert scrub("upload_id=abc.def&x=1") == "upload_id=REDACTED&x=1"
    for bad in ("http://googleapis.com/x", "https://evil.example/upload"):
        try:
            google_url(bad)
        except SystemExit as exc:
            assert "safety" in str(exc)
        else:
            raise SystemExit(f"{bad} should have been refused")
    google_url("https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable")
    verifier, challenge = pkce_pair()
    check = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert check == challenge

    data = os.urandom(10 * 1024 * 1024 + 7)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        received = bytearray()
        total = 0
        drop = True

        def reply(self, status: int, headers: dict, body: bytes = b"") -> None:
            self.send_response(status)
            for key, value in headers.items():
                self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_PUT(self):
            length = int(self.headers.get("Content-Length", "0"))
            content_range = self.headers.get("Content-Range", "")
            if content_range and not content_range.startswith("bytes */"):
                assert int(content_range.split(" ")[1].split("-")[0]) == len(Handler.received)
                if Handler.drop:  # cut the line part way through the first send
                    Handler.drop = False
                    Handler.received += self.rfile.read(length // 3)
                    self.close_connection = True
                    return
                Handler.received += self.rfile.read(length)
            if len(Handler.received) == Handler.total and (Handler.total or not content_range):
                self.reply(200, {"Content-Type": "application/json"}, b'{"id": "ok"}')
            elif Handler.received:
                self.reply(308, {"Range": f"bytes=0-{len(Handler.received) - 1}"})
            else:
                self.reply(308, {})

        def log_message(self, fmt, *log_args):
            return

    class Server(ThreadingHTTPServer):
        def handle_error(self, request, client_address):
            return

    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    uri = f"http://127.0.0.1:{server.server_address[1]}/session"
    # The selftest talks to localhost, not Google. Bypass the host check only here.
    original = google_url

    def allow_local(url: str) -> str:
        return url if url.startswith("http://127.0.0.1:") else original(url)

    globals()["google_url"] = allow_local
    real_paths = {key: globals()[key] for key in ("APP_DIR", "CONFIG_PATH", "TOKEN_PATH", "SESSION_PATH")}
    try:
        with tempfile.TemporaryDirectory() as folder:
            app = Path(folder) / "app"
            globals().update(APP_DIR=app, CONFIG_PATH=app / "config.json",
                             TOKEN_PATH=app / "token.json", SESSION_PATH=app / "sessions.json")
            sample = Path(folder) / "sample.bin"
            for body in (data, b""):
                sample.write_bytes(body)
                Handler.received, Handler.total, Handler.drop = bytearray(), len(body), bool(body)
                hasher = Hasher(sample)
                finished = stream_file(uri, sample, len(body), 0, hasher)
                if bytes(Handler.received) != body or finished.get("id") != "ok":
                    raise SystemExit("selftest failed: streamed bytes did not match")
                if hasher.digest.hexdigest() != hashlib.md5(body).hexdigest():
                    raise SystemExit("selftest failed: checksum did not match")
    finally:
        SENT["pending"] = 0
        globals().update(real_paths)
        globals()["google_url"] = original
        drop_connections()
        server.shutdown()
        server.server_close()
    print("selftest ok")


def job_count(value: str) -> int:
    number = int(value)
    if not 1 <= number <= MAX_JOBS:
        raise argparse.ArgumentTypeError(f"choose a number from 1 to {MAX_JOBS}")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="drive-tunnel" if os.environ.get("DRIVE_TUNNEL_APP") else None,
        description="Upload files and folders from your computer or an external drive to Google Drive."
    )
    parser.set_defaults(func=command_start)
    sub = parser.add_subparsers(dest="command")

    auth = sub.add_parser("auth", help="Sign in or switch accounts in your browser")
    auth.add_argument("--client", help="The client_secret JSON file from Google Cloud (first-time setup only)")
    auth.set_defaults(func=command_auth)

    code = sub.add_parser("unlock", help="Enter this computer's unlock code")
    code.set_defaults(func=command_unlock)

    logout = sub.add_parser("logout", help="Sign out and clear your uploads list and upload folder choice")
    logout.set_defaults(func=command_logout)

    drives = sub.add_parser("drives", help="List the shared drives you can open")
    drives.set_defaults(func=command_drives)

    who = sub.add_parser("whoami", help="Show which Google account you're signed in to")
    who.set_defaults(func=command_whoami)

    dest = sub.add_parser("dest", help="Choose your upload folder in Google Drive")
    dest.add_argument("show", nargs="?", choices=["show"], help="Show your current upload folder")
    dest.set_defaults(func=command_dest)

    put = sub.add_parser("put", help="Upload one file to your upload folder")
    put.add_argument("path")
    put.add_argument(
        "--different", choices=["skip", "copy", "replace"],
        help="What to do if Drive has a different file with the same name",
    )
    put.add_argument("--yes", action="store_true", help="Upload without asking you to confirm")
    put.add_argument("--dry-run", action="store_true")
    put.add_argument("--no-verify", action="store_true", help="Don't check that the copy in Drive matches your original")
    put.set_defaults(func=command_put)

    sync = sub.add_parser("sync", help="Upload a folder and everything in it. Deletes nothing.")
    sync.add_argument("path")
    sync.add_argument(
        "--different", choices=["skip", "copy", "replace"],
        help="What to do if Drive has a different file with the same name",
    )
    sync.add_argument("--yes", action="store_true")
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--no-verify", action="store_true")
    sync.add_argument(
        "--jobs", type=job_count, default=DEFAULT_JOBS, help=f"How many files to upload at once (default {DEFAULT_JOBS})"
    )
    sync.set_defaults(func=command_sync)

    test = sub.add_parser("selftest", help="Test Drive Tunnel on this computer, without a Google account")
    test.set_defaults(func=command_selftest)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        if args.func is not command_selftest:  # it runs while an installer is being built
            renew()
        args.func(args)
    except (KeyboardInterrupt, EOFError):
        STOP.set()
        eprint(tone("\nStopped. Run the same command again to pick up where you left off.", "attention"))
        raise SystemExit(1) from None
    except SystemExit as exc:
        if not isinstance(exc.code, str):
            raise
        eprint(tone(exc.code, "error"))
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
