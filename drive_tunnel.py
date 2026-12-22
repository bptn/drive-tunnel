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
import hashlib
import http.client
import json
import mimetypes
import os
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
import organize  # noqa: E402  the folder planner, used by the Organize screen


STATE_LOCK = threading.RLock()  # token.json and sessions.json
PRINT_LOCK = threading.Lock()
STOP = threading.Event()
LOCAL = threading.local()


def eprint(message: str = "", end: str = "\n") -> None:
    with PRINT_LOCK:
        print(message, file=sys.stderr, end=end, flush=True)


SINK = None  # the queue, while the full-screen view is open
SENT: dict = {"pending": 0, "saved": 0.0}


def say(message: str) -> None:
    """A whole line that does not collide with the progress line."""
    if SINK:
        SINK.message = message
        return
    eprint(("\r\033[K" if sys.stderr.isatty() else "") + message)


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
        return sum(usage_buckets().values()) + SENT["pending"]


def room_at(size: int) -> float:
    """When a file of this size fits under the daily limit. 0 means now."""
    buckets = usage_buckets()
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
    value = float(n)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{n:.0f} B"


def speed(rate: float) -> str:
    """Bytes per second in both units: MB/s for files, Mbps as internet plans and speed tests say."""
    mb = rate / 1e6
    places = 1 if mb < 10 else 0
    return f"{mb:.{places}f} MB/s ({mb * 8:.0f} Mbps)"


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
        raise SystemExit("Refusing a URL that is not Google's HTTPS API.")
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
        raise SystemExit(f"{APP_DIR} is readable by other users. Fix that before signing in.")


def client_from_file(path: Path) -> dict:
    raw = json.loads(path.read_text())
    block = raw.get("installed") or raw.get("web") or raw
    try:
        return {"client_id": block["client_id"], "client_secret": block["client_secret"]}
    except KeyError as exc:
        raise SystemExit("That JSON is not a Google Desktop client file.") from exc


def load_config() -> dict:
    return load_json(CONFIG_PATH, {})


def load_client() -> dict:
    config = load_config()
    if "client_id" in config and "client_secret" in config:
        return config
    raise SystemExit(
        "No Google client saved yet. On the work account, create a Desktop "
        "OAuth client, then run:\n"
        "  python3 drive_tunnel.py auth --client ~/Downloads/client_secret.json\n"
        "The steps are in docs/setup.md."
    )


def saved_destination() -> dict:
    dest = load_config().get("destination") or {}
    if not dest.get("folder_id") or not dest.get("drive_name"):
        raise SystemExit("No upload folder saved. Run: python3 drive_tunnel.py dest")
    return dest


def remember_destination(dest: dict) -> None:
    config = load_config()
    config["destination"] = dest
    # client_id and client_secret stay in the same file. Keep them.
    save_json(CONFIG_PATH, config)


def forget_work() -> None:
    """Remove the queue, saved folder and half-finished uploads. The daily count stays."""
    for path in (APP_DIR / "queue.json", SESSION_PATH):
        path.unlink(missing_ok=True)
    config = load_config()
    if config.pop("destination", None) is not None:
        save_json(CONFIG_PATH, config)


def printable(text: str) -> str:
    return "".join(char if char.isprintable() else "?" for char in text)


def connected_disks() -> list:
    """External volumes. The internal disk is not offered as a click."""
    volumes = Path("/Volumes")
    if not volumes.is_dir():
        return []
    found = []
    for path in sorted(volumes.iterdir()):
        if path.name.startswith(".") or path.name == "Macintosh HD":
            continue
        try:
            if path.is_dir() and not path.is_symlink():
                found.append(path)
        except OSError:
            continue
    return found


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
    config = load_config()
    config["account"] = email
    save_json(CONFIG_PATH, config)
    if not before and carried.exists():  # counted before accounts were tracked
        carried.replace(usage_path())


def signed_in_email(auth) -> str:
    status, _headers, payload = auth.call(f"{API}/about?fields=user")
    if status != 200:
        raise SystemExit(explain_google_error(status, payload))
    email = json.loads(payload.decode()).get("user", {}).get("emailAddress")
    if not email:
        raise SystemExit("Google did not say which account is signed in.")
    return email


class Auth:
    def __init__(self):
        secure_dir()
        self.client = load_client()
        self.token = load_json(TOKEN_PATH, {})

    def access_token(self) -> str:
        with STATE_LOCK:
            return self._access_token()

    def _access_token(self) -> str:
        expiry = self.token.get("expiry", 0)
        if self.token.get("access_token") and time.time() < expiry - 60:
            return self.token["access_token"]
        if not self.token.get("refresh_token"):
            raise SystemExit("Not signed in. Run: python3 drive_tunnel.py auth")
        status, _headers, payload = post_form(
            TOKEN_URL,
            {
                "client_id": self.client["client_id"],
                "client_secret": self.client["client_secret"],
                "refresh_token": self.token["refresh_token"],
                "grant_type": "refresh_token",
            },
        )
        data = json.loads(payload.decode() or "{}")
        if status != 200:
            raise SystemExit("Google refused to refresh the sign-in. Run: python3 drive_tunnel.py auth " + scrub(str(data)))
        self.token["access_token"] = data["access_token"]
        self.token["expiry"] = time.time() + int(data.get("expires_in", 3600))
        save_json(TOKEN_PATH, self.token)
        return self.token["access_token"]

    def call(
        self,
        url: str,
        method: str = "GET",
        body: dict | None = None,
        headers: dict | None = None,
        retry: bool | None = None,
    ):
        google_url(url)
        if retry is None:
            retry = method == "GET"
        attempt = 0
        refreshed = False
        while True:
            token = self.access_token()
            status, response_headers, payload = api_request(token, url, method, body, headers, retry)
            if status == 401 and not refreshed:
                refreshed = True
                with STATE_LOCK:
                    if self.token.get("access_token") == token:
                        self.token["expiry"] = 0
                continue
            transient = rate_limited(status, payload) or (retry and status in (500, 502, 503, 504))
            if transient and attempt < MAX_ATTEMPTS and not STOP.is_set():
                attempt += 1
                backoff(attempt)
                continue
            return status, response_headers, payload


def post_form(url: str, fields: dict):
    data = urllib.parse.urlencode(fields).encode()
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    try:
        return request(url, "POST", data, headers, retry=True)
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(f"Network error talking to Google: {exc}") from exc


def api_request(
    token: str,
    url: str,
    method: str = "GET",
    body: dict | None = None,
    headers: dict | None = None,
    retry: bool = False,
):
    data = None if body is None else json.dumps(body).encode()
    req_headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        req_headers["Content-Type"] = "application/json; charset=UTF-8"
    if headers:
        req_headers.update(headers)
    try:
        return request(url, method, data, req_headers, retry)
    except (OSError, http.client.HTTPException) as exc:
        raise SystemExit(f"Network error talking to Google: {exc}") from exc


def explain_google_error(status: int, payload: bytes) -> str:
    text = scrub(payload.decode(errors="replace"))
    try:
        message = json.loads(text)["error"]["message"]
    except (json.JSONDecodeError, KeyError, TypeError):
        message = text[:500]
    lower = message.lower()
    if rate_limited(status, payload) or ("750" in lower and "limit" in lower):
        return (
            f"Google is limiting this account ({message.strip().rstrip('.')}). It may have hit "
            "the 750 GB upload limit for the past 24 hours, which is per user across "
            "My Drive and every shared drive. Try again later."
        )
    if "storagequotaexceeded" in lower:
        return f"{message}\nThe shared drive's storage quota is full."
    return f"Google returned {status}: {message}"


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


def create_folder(auth: Auth, parent_id: str, name: str) -> str:
    status, _headers, payload = auth.call(
        f"{API}/files?supportsAllDrives=true",
        method="POST",
        body={"name": name, "mimeType": FOLDER_MIME, "parents": [parent_id]},
    )
    if status not in (200, 201):
        raise SystemExit(explain_google_error(status, payload))
    say(f"Created folder {name}")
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
        raise SystemExit("Google did not return an upload session.")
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
        super().__init__("Waiting: the next file does not fit under the 750 GB daily limit yet.")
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
                    raise SystemExit(f"{self.path.name} shrank while it was being uploaded.")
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
                        raise OSError(f"{path.name} shrank while it was being uploaded")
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
                raise SystemExit(f"Could not read {path}: {item}")
            yield item
    finally:
        cancel.set()
        thread.join()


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
            if now - self.drawn < 0.5 or not sys.stderr.isatty():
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
                f"{human(done)} / {human(self.total)}  {percent:.0f}%  {speed(rate)}  ETA {eta(remaining)}"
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
                    raise OSError("Google has every byte but has not finished the file")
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
                problem = "Google stopped accepting bytes"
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
            problem = f"The connection dropped ({scrub(str(exc))})"
            ask_first = True
        if position > best:
            best, attempt = position, 0
        attempt += 1
        if attempt > MAX_ATTEMPTS:
            # The 750 GB case pauses the queue; other failures wait for r.
            key = "p" if "750 GB" in problem else "r"
            again = f"Press {key} to try again" if SINK else "Run the same command again"
            raise SystemExit(f"{problem.rstrip('.')}. {again}. It continues this file.")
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
            f"Google did not return a file id for {path.name}, so it was not checked. Do not delete the local file."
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
            f"Size mismatch for {path.name}: local {total}, Drive {remote_size}. Do not delete the local file."
        )
    remote_md5 = data.get("md5Checksum")
    if not remote_md5:
        say(f"Size matched for {path.name}. Drive did not return an MD5.")
        return
    if local_md5 != remote_md5:
        raise doubted(
            path,
            f"MD5 mismatch for {path.name}. Drive has a different file. Do not delete the local copy."
        )
    say(f"Verified {path.name}: size and MD5 match.")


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
                kind = "" if isinstance(exc, Refused) else "Network error talking to Google: "
                raise SystemExit(kind + scrub(str(exc))) from exc
            backoff(attempt)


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
        raise SystemExit(f"Not a file: {path}")
    if skipped_name(path.name):
        say(f"Skipped system file {path.name}")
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
    if existing and recheck:  # an earlier check failed, so the size alone is not enough
        local_md5 = md5_file(path)
        if any(item.get("md5Checksum") == local_md5 for item in same):
            if SINK:
                SINK.verified.add(str(path))
            say(f"Verified {path.name}: size and MD5 match.")
            progress.set(path, total)
            return "skipped"
    elif same:
        say(f"Already on Drive, same size, skipped: {path.name}")
        progress.set(path, total)
        return "skipped"
    if dry_run:
        action = "ask before touching" if existing else "upload"
        say(f"Would {action} {path} ({human(total)})")
        return "dry-run"

    name, replaced = path.name, None
    if existing:  # the name is taken by something that is not this file
        if conflict == "copy":
            name, there = copy_name(auth, path, parent_id, total, local_md5)
            if there:
                if SINK:
                    SINK.copied.append(name)
                say(f"Already on Drive as {name}, skipped: {path.name}")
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
            say(f"Left the one in Drive alone: {path.name}")
            progress.set(path, total)
            return "skipped"
        else:
            how = "Press r to choose." if SINK else "Run again with --different copy (or replace)."
            said = (
                f'The copy of "{path.name}" in Drive does not match yours. Keep your file.'
                if recheck else f'Drive already has a different file named "{path.name}". It was left unchanged.'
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
                say(f"Continuing {path.name} at {human(already)}")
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
                    raise SystemExit(f"Google expired the upload session for {path.name} twice.")
                progress.set(path, 0)  # all of it has to go again
                if reserve:
                    reserve(path, total, 0)
                elif SINK and sent_last_day() and sent_last_day() + total > DAILY_LIMIT:
                    raise NoRoom(total, path)
                say(f"Google expired the upload session for {path.name}. Starting it again.")
    progress.set(path, total)
    drop_session(key)
    after = path.stat()
    if after.st_size != total:
        raise SystemExit(f"{path.name} changed while it was being uploaded. Upload it again.")
    if after.st_mtime_ns != before.st_mtime_ns:
        # Only the date may have been touched. Reading the file again settles it.
        fresh = Hasher(path)
        if hasher:
            fresh.catch_up(total)
        if not hasher or fresh.digest.digest() != hasher.digest.digest():
            raise doubted(
                path,
                f"{path.name} may have changed while it was being uploaded, so the Drive copy may not match. "
                "Uploading again would skip it because the size is the same. "
                "Rename or remove the copy in Drive first. Do not delete the local file."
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
        say(f"Uploaded {path.name} without the MD5 check.")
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
                say(f"Skipped link or special file {path}")
                continue
            yield path


def confirm_upload(dest: dict, summary: str, assume_yes: bool) -> None:
    eprint(summary)
    eprint(f"To: {dest['drive_name']} / {dest.get('folder_path') or '(top of the drive)'}")
    if assume_yes:
        return
    if not sys.stdin.isatty():
        raise SystemExit("Refusing to upload with no keyboard. Re-run with --yes after you have checked the folder.")
    answer = input("Upload? [y/N] ")
    if answer.strip().lower() != "y":
        raise SystemExit("Cancelled. Nothing was uploaded.")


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
        eprint("  (nothing here)")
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
    eprint(f"\033[1mYou are in: {title}\033[0m")
    eprint(help_line)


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
            "Up/Down move    Enter open    Esc back    u use this folder    type to search",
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
        elif key == "u" and not search:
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
            eprint("\033[2J\033[HDestination unchanged.")
            return False
        if chosen == -1:
            eprint("Open a drive first.")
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
                eprint(f"Uploads will go to {drive['name']} / {folder_path or '(top of the drive)'}")
                return True
            stack.append({"id": folders[chosen]["id"], "name": folders[chosen]["name"]})


def run_picker_plain(auth: Auth) -> None:
    """Numbered prompts for a terminal without arrow keys, including Windows."""
    drives = places(auth)
    for number, item in enumerate(drives, start=1):
        print(f"{number}. {item['name']}")
    raw = input("Drive number (blank to cancel): ").strip()
    if not raw:
        raise SystemExit("Destination unchanged.")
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
        raw = input("Number, or b to go back: ").strip().lower()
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
            eprint(f"Uploads will go to {drive['name']} / {folder_path or '(top of the drive)'}")
            return
        item = folders[int(raw) - 1]
        stack.append({"id": item["id"], "name": item["name"]})
    raise SystemExit("Destination unchanged.")


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


def sign_in(client: dict, cancelled=lambda: False):
    """Sign in through the browser. Returns the new token, or None if cancelled. Saves nothing."""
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
            body = b"<html><body><p>Signed in. You can close this tab and return to the terminal.</p></body></html>"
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
        eprint("Opening the browser. Sign in with your work account.")
    webbrowser.open(url)
    server.oauth_code = server.oauth_error = None
    server.timeout = 1
    deadline = time.time() + 300
    # Browsers also ask for things like /favicon.ico. Wait for the sign-in reply.
    while not (server.oauth_code or server.oauth_error) and time.time() < deadline:
        if cancelled():
            server.server_close()
            return None
        server.handle_request()
    server.server_close()
    if getattr(server, "oauth_error", None):
        raise SystemExit("Google sign-in was cancelled.")
    if getattr(server, "oauth_state", None) != state:
        raise SystemExit("Sign-in state did not match. Nothing was saved. Sign in again.")
    code = getattr(server, "oauth_code", None)
    if not code:
        raise SystemExit("Google did not return a sign-in code.")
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
        raise SystemExit("Google refused the sign-in. Check that the client is a Desktop client and the consent screen is Internal.")
    return {
        "refresh_token": data["refresh_token"],
        "access_token": data["access_token"],
        "expiry": time.time() + int(data.get("expires_in", 3600)),
    }


def revoke(refresh: str) -> None:
    try:
        post_form(REVOKE_URL, {"token": refresh})
    except SystemExit as exc:
        say(f"Google revoke did not complete ({exc}). The local token will still be removed.")


def account_of(token: dict) -> str:
    auth = Auth()
    auth.token = token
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


def sign_out() -> None:
    refresh = load_json(TOKEN_PATH, {}).get("refresh_token")
    if refresh:
        revoke(refresh)
    TOKEN_PATH.unlink(missing_ok=True)
    forget_work()


def command_auth(args) -> None:
    secure_dir()
    lock = only_window()  # not while a queue is running as someone else
    if args.client:
        client = client_from_file(Path(args.client).expanduser())
        config = load_config()
        config["client_id"] = client["client_id"]
        config["client_secret"] = client["client_secret"]
        save_json(CONFIG_PATH, config)
    token = sign_in(load_client())
    email = account_of(token)
    keep_sign_in(token, email)
    lock.close()
    eprint(f"Signed in as {email}. The refresh token stays on this computer, readable only by your user.")
    eprint("Next: python3 drive_tunnel.py")


def command_logout(_args) -> None:
    lock = only_window()  # an open window would write the queue back
    sign_out()
    lock.close()
    eprint("Signed out. The queue and saved folder are removed. Also remove Drive Tunnel at https://myaccount.google.com/permissions if this computer is being handed on.")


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
    try:
        yield
    finally:
        record_sent(0, flush=True)
        lock.close()


def command_put(args) -> None:
    with uploading():
        put(args)


def put(args) -> None:
    auth = Auth()
    dest = saved_destination()
    path = Path(args.path).expanduser()
    if not path.is_file():
        raise SystemExit(f"Not a file: {path}")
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
            answer = input(f'Drive has a different "{path.name}". [c]opy, [r]eplace, or Enter to leave it: ')
            conflict = {"c": "copy", "r": "replace"}.get(answer.strip().lower(), "skip")


def sync_tree(
    auth: Auth, root: Path, files: list, parent_id: str, jobs: int, verify: bool,
    recheck: frozenset = frozenset(), conflict: str = "", approved: frozenset | None = None,
) -> dict:
    # Folders first, one at a time, so two workers never create the same one.
    folder_ids = {Path("."): parent_id}
    listings = {parent_id: index_children(auth, parent_id)}
    for path in files:
        cursor = Path(".")
        for part in path.parent.relative_to(root).parts:
            above = folder_ids[cursor]
            cursor = cursor / part
            if cursor in folder_ids:
                continue
            if STOP.is_set():
                raise KeyboardInterrupt
            found = [item for item in listings[above].get(part, []) if item.get("mimeType") == FOLDER_MIME]
            if found:
                folder_ids[cursor] = found[0]["id"]
                listings[found[0]["id"]] = index_children(auth, found[0]["id"])
            else:
                folder_ids[cursor] = create_folder(auth, above, part)
                listings[folder_ids[cursor]] = {}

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
                say(f"FAILED {pending[future].relative_to(root)}: {scrub(str(exc))}")
    except BaseException:
        STOP.set()
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    pool.shutdown()
    say(
        f"Done. Uploaded {counts['uploaded']}, skipped {counts['skipped']}, failed {len(failures)}. "
        "Files already on Drive were left in place."
    )
    if limit and not (broken and isinstance(limit, NoRoom)):
        raise limit
    if broken:
        raise FolderFailed(f"{len(failures)} files did not upload. First: {broken}")
    if clashes:
        failed_check = any(clash.failed_check for clash in clashes)
        targets = [target for clash in clashes for target in clash.targets]
        if len(clashes) == 1:
            raise Clash(str(clashes[0]), failed_check, targets)
        how = "Press r to choose." if SINK else "Run again with --different copy (or replace)."
        said = f"Drive already has different files with {len(clashes)} of these names. Those files were left unchanged."
        raise Clash(f"{said} {how}", failed_check, targets)
    if failures:
        raise SystemExit(f"{len(failures)} files did not upload.")
    return counts


def command_sync(args) -> None:
    with uploading():
        sync(args)


def sync(args) -> None:
    auth = Auth()
    dest = saved_destination()
    root = Path(args.path).expanduser()
    if not root.is_dir():
        raise SystemExit(f"Not a folder: {root}")
    files = list(iter_local_files(root))
    confirm_upload(dest, f"Folder: {root} ({len(files)} files)", args.yes or args.dry_run)
    if args.dry_run:
        for path in files:
            say(f"Would upload {path.relative_to(root)} ({human(path.stat().st_size)})")
        say("Dry run only. Nothing was uploaded, and nothing on Drive was deleted.")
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
            say("Could not stop the computer from sleeping. Keep it awake yourself.")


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

    def wait(self, seconds: float) -> bool:
        """True when there is something to read."""
        return bool(self.pending) or bool(select.select([self.fd], [], [], seconds)[0])

    def idle(self, seconds: float) -> bool:
        """True when nothing more is on its way."""
        return not self.pending and not select.select([self.fd], [], [], seconds)[0]

    def discard_keys(self) -> None:
        """Forget keys typed before now. Dropped files are kept."""
        self.pending = [event for event in self.pending if event[0] in ("drop", "piece")]
        try:
            import termios

            termios.tcflush(self.fd, termios.TCIFLUSH)
        except (ImportError, OSError, termios.error):
            pass

    def next(self) -> tuple[str, str]:
        while not self.pending:
            data = os.read(self.fd, 65536)
            if not data:
                return "key", "QUIT"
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
        return self.pending.pop(0)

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
panel.message = 'Choose files and folders to upload. Cmd-click or Shift-click selects several.';
panel.prompt = 'Choose';
panel.directoryURL = $.NSURL.fileURLWithPath('/Volumes');
app.activateIgnoringOtherApps(true);
var chosen = [];
if (panel.runModal == $.NSModalResponseOK) {
  for (var i = 0; i < panel.URLs.count; i++) chosen.push(ObjC.unwrap(panel.URLs.objectAtIndex(i).path));
}
chosen.join('\\n');
"""


def choose_in_finder() -> list:
    """Open the Mac file window. Returns the files and folders picked, or [] on cancel."""
    result = subprocess.run(["osascript", "-l", "JavaScript", "-e", PICKER], capture_output=True, text=True)
    if result.returncode != 0:
        raise OSError("The Finder window could not be opened. Drag the files in instead.")
    return [Path(line) for line in result.stdout.splitlines() if line and Path(line).exists()]


def columns(text: str) -> int:
    """How wide text is on screen. Some characters take two columns."""
    return sum(
        0 if unicodedata.combining(char) else 2 if unicodedata.east_asian_width(char) in "WF" else 1
        for char in text
    )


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


def screen(lines: list) -> None:
    # Clicks are matched by row, so a frame must never scroll. Wrapping is switched off in the view.
    lines = lines[: shutil.get_terminal_size().lines]
    frame = "\033[H" + "\033[K\n".join(lines) + "\033[K\033[J"
    if frame != getattr(LOCAL, "frame", None):
        LOCAL.frame = frame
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


VIEW_OPTIONS = "Click to view options"


class Uploads:
    """Files waiting to go up. One item at a time, on its own thread, saved between runs."""

    def __init__(self, auth: Auth):
        self.auth = auth
        self.path = APP_DIR / "queue.json"
        self.items = load_json(self.path, [])
        # Anything left from last time waits for a key press.
        for item in self.items:
            if item["status"] in ("waiting", "uploading"):
                item["status"] = "paused"
            if item.get("recheck") is True:  # from an unreleased version: no file names to go on
                del item["recheck"]
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.current = None
        self.closing = False
        self.frozen = False  # nothing new starts while the account is changing
        self.progress = self.message = self.holding = self.trouble = ""
        self.doubted: set = set()  # files of the current item that failed their check
        self.verified: set = set()  # files of the current item that passed a second check
        self.copied: list = []  # names used in Drive for numbered copies
        self.replaced: list = []  # files of the current item that replaced one in Drive
        self.warning = ""
        self.held = None  # (item id, when to look again) while the daily limit is full
        self.changed: list = []  # Drive folders that gained files
        self.thread = threading.Thread(target=self.work, daemon=True)

    def save(self) -> None:
        with STATE_LOCK:
            save_json(self.path, self.items)
            self.trouble = ""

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
        if self.closing or self.frozen:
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
                self.holding = f"Daily 750 GB limit: the next item starts about {clock}."
                self.held = (item["id"], min(later, time.time() + 300))
                return None
            self.holding, self.held = "", None
            STOP.clear()
            self.current = item
            self.progress = self.message = ""
            self.doubted, self.verified, self.warning = set(), set(), ""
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
                self.trouble = f"Could not save the queue: {exc}"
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
                    raise SystemExit("Not found. Plug the drive in, then retry.")
                item["size"] = tree_size(path)[1]
                recheck = frozenset(item.get("recheck") or ())
                conflict = item.get("conflict", "")
                approved = frozenset(item.get("approved", ()))  # in the queue, only what was shown
                if upload_dropped(self.auth, item["folder_id"], path, recheck, conflict, approved) == "skipped":
                    detail = "already in Drive, not re-checked"
                    if self.verified:
                        rest = ", the rest not re-checked" if path.is_dir() else ""
                        detail = f"already in Drive, {len(self.verified)} checked by MD5{rest}"
                item.pop("recheck", None)
                detail = self.outcome() or detail  # what it ended up as in Drive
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
                self.trouble = f"Could not save the daily count: {exc}"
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
                    self.trouble = f"Could not save the queue: {exc}"

    def outcome(self) -> str:
        """What happened in Drive beyond a plain upload, in the words shown on the line."""
        parts = []
        if len(self.copied) == 1:
            parts.append(f'saved in Drive as "{self.copied[0]}"')
        elif self.copied:
            parts.append(f"{len(self.copied)} saved in Drive as numbered copies")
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

    def toggle_all(self) -> None:
        with self.lock:
            if self.paused:
                for item in self.items:
                    if item["status"] == "paused":
                        item["status"] = "waiting"
                        item.pop("need", None), item.pop("need_file", None)
            else:
                self.hold_all()
                if self.current:
                    self.current["status"] = "paused"
                    STOP.set()
            self.save()
        self.wake.set()

    def move(self, item: dict, step: int) -> int:
        """Change the order. Returns where the item ends up."""
        with self.lock:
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

    def clear_done(self) -> None:
        with self.lock:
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

    def summary(self) -> str:
        count = {status: sum(item["status"] == status for item in self.items)
                 for status in ("uploading", "waiting", "paused", "done", "failed")}
        text = ", ".join(f"{number} {status}" for status, number in count.items() if number) or "empty"
        return f"Queue: {text}    Sent in 24h: {sent_last_day() / 1e9:.0f} of {DAILY_LIMIT / 1e9:.0f} GB"

    def line(self, item: dict) -> str:
        name = Path(item["path"]).name + ("/" if Path(item["path"]).is_dir() else "")
        state = item["status"]
        if item is self.current:
            state = self.progress or self.message or "starting"
        elif item.get("ask") and item["status"] == "failed":
            folder = item["location"].split(" / ")[-1]
            if item["ask"] == "check":
                why = f'the copy in "{folder}" does not match yours. Keep your file.'
            elif Path(item["path"]).is_dir():
                why = f'"{folder}" already has files with some of these names.'
            else:
                why = f'"{folder}" already has a file with this name.'
            state = f"needs attention | {why} {VIEW_OPTIONS}"
        elif item["detail"]:
            state = f"{state}: {item['detail']}"
        return f"{name}  ({human(item['size'])})  {state}"

    def rows_for(self, item: dict, width: int) -> list:
        """The item as screen rows. One that needs a choice wraps, so what to do is never cut off."""
        text = self.line(item)
        if not (item.get("ask") and item["status"] == "failed") or item is self.current:
            return [text[:width]]
        # Non-breaking spaces keep the words to click together on one row.
        whole = text.replace(VIEW_OPTIONS, VIEW_OPTIONS.replace(" ", "\xa0"))
        return [underline(part.replace("\xa0", " "), VIEW_OPTIONS) for part in wrap(whole, max(24, width))]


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
        raise SystemExit("Drive Tunnel is already running in another window. Close it or let it finish first.") from None
    return handle


class Browser:
    """One screen: move through your drives, drop files into the folder you are in."""

    def __init__(self, auth: Auth, account: str, keyboard: Keyboard, uploads: Uploads):
        self.auth = auth
        self.uploads = uploads
        self.chosen = 0  # selected queue item on the upload screen
        self.quit_asked = False
        self.signed_out = False
        self.clicks: dict = {}  # screen row -> what a click there does
        self.remove_asked = None
        self.account = account
        self.keyboard = keyboard
        dest = load_config().get("destination") or {}
        self.stack = [dict(part) for part in dest.get("stack", [])]  # [] is the list of drives
        if not self.stack and dest.get("folder_id"):  # saved by put/sync setup without a stack
            self.stack = [{"id": dest["drive_id"], "name": dest["drive_name"]}]
            if dest["folder_id"] != dest["drive_id"]:
                self.stack.append({"id": dest["folder_id"], "name": dest.get("folder_path") or "folder"})
        self.ready = False  # True shows the upload screen: drop area and queue
        self.organizing = False  # True shows the disk organizer: click or drop a drive
        self.uploads_open = True  # False until this computer has a Google sign-in
        self.disk = None
        self.plan = None
        self.plan_index = 0
        self.tab_spans: list = []
        self.typed = ""  # a dropped path that is arriving in pieces
        self.index = 0
        self.search = ""
        self.note = ""
        self.cache: dict = {}

    def location(self) -> str:
        return " / ".join(part["name"] for part in self.stack) or "Drives"

    def rows(self) -> list:
        key = self.stack[-1]["id"] if self.stack else ""
        if key not in self.cache:
            screen([self.location(), "", "Loading..."])
            if not key:
                self.cache[key] = [dict(item, mimeType=FOLDER_MIME) for item in places(self.auth)]
            else:
                items = paged_files(self.auth, f"'{key}' in parents and trashed = false")
                self.cache[key] = sorted(items, key=lambda item: item.get("mimeType") != FOLDER_MIME)
        return [item for item in self.cache[key] if self.search.lower() in item["name"].lower()]

    def draw(self, rows: list) -> None:
        width, height = shutil.get_terminal_size()
        who = f"Signed in as {self.account}"[: max(0, width - 15)]
        gap = " " * max(2, width - 1 - len("DRIVE TUNNEL") - len(who))
        head = [f"\033[1mDRIVE TUNNEL\033[0m{gap}\033[36m{who}\033[0m"]
        self.clicks = {}
        head.append(self.tab_bar())
        if self.organizing:
            self.draw_organize(head, width, height)
        elif self.ready:
            self.draw_upload(head, width, height)
        else:
            self.draw_folders(head, rows, width, height)

    def show_tab(self, which: str) -> None:
        if which != "organize" and not self.uploads_open:
            self.organizing, self.ready = True, False
            self.note = "Uploads need a sign-in. You can organize a disk on this screen."
            return
        self.organizing = which == "organize"
        self.ready = which == "queue"
        self.typed = ""

    def tab_bar(self) -> str:
        """The screens by name, with the one you are on highlighted. Clicks use visible columns."""
        with self.uploads.lock:
            count = len(self.uploads.items)
            failed = sum(item["status"] == "failed" for item in self.uploads.items)
        queue_name = f"QUEUE ({count}, {failed} failed)" if failed else f"QUEUE ({count})"
        specs = [
            ("folders", "FOLDERS", not self.ready and not self.organizing),
            ("queue", queue_name, self.ready),
            ("organize", "ORGANIZE", self.organizing),
        ]
        visible = "Tabs:  "
        rendered = visible
        self.tab_spans = []
        for key, name, here in specs:
            if self.tab_spans:
                visible += "  "
                rendered += "  "
            label = f" {name} "
            start = len(visible) + 1
            visible += label
            self.tab_spans.append((start, len(visible), key))
            rendered += f"\033[1;7m{label}\033[0m" if here else f"\033[2m{label}\033[0m"
        return rendered

    def draw_upload(self, head: list, width: int, height: int) -> None:
        uploads = self.uploads
        lines = head + [""]
        if self.stack:
            lines += ["New files go to:", f"  \033[1;36m{self.location()}\033[0m"]
            lines += ["\033[1;7m  DRAG FILES OR FOLDERS HERE, OR PRESS o TO CHOOSE SEVERAL  \033[0m"[: width + 11]]
            lines.append("Nothing is sent until you press y.")
        else:
            lines.append("Press Esc and open a drive to add files.")
        if os.environ.get("TERM_PROGRAM") == "vscode":
            lines.append("Dragging from the VS Code file list? Hold Shift as you drop.")
        if self.typed:
            lines += [f"Received: {self.typed[-width:]}", "Press Enter to use it, Esc to clear."]
        lines += ["", uploads.summary()[:width]]
        with uploads.lock:
            items = list(uploads.items)
            self.chosen = max(0, min(self.chosen, len(items) - 1))
            window = max(3, height - len(lines) - 11)
            start = max(0, min(self.chosen - window // 2, len(items) - window))
            for number, item in enumerate(items[start : start + window], start=start):
                asking = item.get("ask") and item["status"] == "failed"
                color = status_color(item["status"])
                for label in uploads.rows_for(item, width - 4):
                    self.clicks[len(lines) + 1] = ("ask" if asking else "select", item)
                    if number == self.chosen:
                        lines.append(f" \033[7{';' + color if color else ''}m {label} \033[0m")
                    else:
                        lines.append(f"  \033[{color}m{label}\033[0m" if color else f"  {label}")
        if not items:
            lines.append("  Nothing queued yet.")
        lines.append("")
        for message in (uploads.trouble, uploads.holding,
                        items[self.chosen]["detail"] if items and not items[self.chosen].get("ask") else "",
                        self.note):
            if message:
                lines += wrap(message, max(20, width - 1))
        if items:
            lines.append(f"Selected goes to: {items[self.chosen]['location']}"[:width])
        one = "resume" if items and items[self.chosen]["status"] == "paused" else "pause"
        every = "resume all" if uploads.paused else "pause all"
        lines += legend(
            [("\u2191\u2193", "select"), ("Space", f"{one} selected"), ("p", every), ("u/d", "move up/down"),
             ("x", "remove"), ("r", "retry failed"), ("c", "clear finished"), ("o", "choose files"),
             ("s", "switch account / sign out"), ("Esc", "folders"), ("q", "quit")],
            width,
        )
        screen(lines)

    def draw_organize(self, head: list, width: int, height: int) -> None:
        """Click a plugged-in drive, or drop one. Rename only after a click on Yes."""
        lines = head + [""]
        try:
            rules = load_organize_rules()
        except SystemExit as exc:
            rules = None
            self.note = str(exc)
        if rules is None:
            lines.append("Drop your naming-steps text file here once. It stays on this computer.")
        else:
            lines.append("Word list is saved on this computer.")
        lines.append("Drop a drive or a folder, or click one.")
        for path in connected_disks():
            label = printable(path.name)[: max(1, width - 4)]
            self.clicks[len(lines) + 1] = ("organize", ("disk", path))
            if self.disk and Path(self.disk) == path:
                lines.append(f" \033[7m {label} \033[0m")
            else:
                lines.append(f"  {label}")
        if len(lines) == len(head) + 3:
            lines.append("  No external drive is plugged in. You can still drop a folder.")
        lines.append("")
        changes = [item for item in (self.plan or {}).get("changes", []) if item["action"] in {"rename", "needs-decision"}]
        if self.disk and self.plan is not None:
            ready = sum(item["action"] == "rename" for item in changes)
            lines.append(f"Plan for {Path(self.disk).name}: {ready} folders can be renamed."[:width])
            window = max(3, height - len(lines) - 8)
            start = max(0, min(self.plan_index, max(0, len(changes) - window)))
            self.plan_index = start
            for item in changes[start : start + window]:
                if item["action"] == "rename":
                    text = f"rename  {item['path']}  ->  {item['new_name']}"
                else:
                    text = f"skip    {item['path']}"
                lines.append(("  " + printable(text))[:width])
            if not changes:
                lines.append("  Nothing to rename.")
        if self.typed:
            lines.append(f"Received: {self.typed}"[:width])
        if self.disk and self.plan is not None and any(item["action"] == "rename" for item in changes):
            self.clicks[len(lines) + 1] = ("organize", ("rename",))
            lines.append("\033[4mRename these folders\033[24m")
        if self.disk and (Path(self.disk) / organize.UNDO_NAME).is_file():
            self.clicks[len(lines) + 1] = ("organize", ("undo",))
            lines.append("\033[4mPut the old names back\033[24m")
        if self.note:
            lines.append(self.note[:width])
        lines.append("Zip is not on this screen yet. Open Queue and drop a folder to upload it.")
        screen(lines)

    def use_disk(self, path: Path, keep_note: bool = False) -> None:
        path = Path(path)
        if path.is_symlink() or not path.is_dir():
            self.note = "Drop a folder, or click a drive."
            return
        try:
            rules = load_organize_rules()
        except SystemExit as exc:
            self.note = str(exc)
            return
        if rules is None:
            self.disk, self.plan = path, None
            self.note = "Drop the naming-steps text file first. Then drop the drive again."
            return
        try:
            self.plan = organize.build_plan(path, rules)
        except (SystemExit, OSError) as exc:
            self.note = str(exc)[:180]
            return
        self.disk = path
        self.plan_index = 0
        if not keep_note:
            ready = sum(item["action"] == "rename" for item in self.plan["changes"])
            self.note = f"{ready} folders can be renamed. Nothing changes until you click Rename, then Yes."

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
            self.note = "That file has no event list."
            return
        save_organize_rules(rules)
        self.note = "Word list saved on this computer."
        if self.disk:
            self.use_disk(self.disk)

    def organize_receive(self, kind: str, value: str) -> bool:
        whole = kind == "drop" and value
        paths = dropped_paths(value) if whole else dropped_paths(self.typed + value)
        if not paths:
            if whole:
                self.typed = ""
                self.note = f"Could not find: {value.strip()[-60:]}"
            else:
                self.typed += value
                # A drag arrives as a real path. Anything else must not stick and block quit.
                if not self.typed.lstrip().startswith(("/", "~", "'", '"')):
                    self.typed = ""
                    self.note = "Drop a folder, or the naming-steps text file."
            return True
        self.typed = ""
        texts = [path for path in paths if path.is_file() and path.suffix.lower() in {".txt", ".json"}]
        folders = [path for path in paths if path.is_dir() and not path.is_symlink()]
        for path in texts:
            self.import_rules_file(path)
        if folders:
            self.use_disk(folders[0])
        elif not texts:
            self.note = "Drop a folder, or the naming-steps text file."
        return True

    def yes_no(self, title: str) -> bool:
        width = max(20, shutil.get_terminal_size().columns - 1)
        lines = [printable(title)[:width], "", "y  Yes", "n  No"]
        screen(lines)
        self.keyboard.discard_keys()
        kind, value = self.keyboard.next_action()
        clicked = kind == "click"
        if clicked:
            try:
                row = int(value.split(";")[1])
            except (IndexError, ValueError):
                return False
            value = {3: "y", 4: "n"}.get(row, "")
            kind = "key"
        return kind == "key" and value in ("y", "Y") and (clicked or self.keyboard.idle(0.1))

    def organize_apply(self) -> None:
        if not self.disk or not self.plan:
            self.note = "Drop a drive first."
            return
        ready = sum(item["action"] == "rename" for item in self.plan["changes"])
        if ready == 0:
            self.note = "Nothing is ready to rename."
            return
        if not self.yes_no(f"Rename {ready} folders on {Path(self.disk).name}? Files are not deleted."):
            self.note = "Cancelled. No folders were renamed."
            return
        if not self.hold_uploads():
            return
        try:
            organize.apply_plan(Path(self.disk), self.plan)
        except (SystemExit, OSError) as exc:
            self.note = str(exc)[:180]
            return
        finally:
            self.release_uploads()
        self.note = "Renamed. The old names are hidden shortcuts. Open Queue and drop a folder to upload."
        self.use_disk(self.disk, keep_note=True)

    def organize_undo(self) -> None:
        if not self.disk:
            return
        undo_path = Path(self.disk) / organize.UNDO_NAME
        if not undo_path.is_file():
            self.note = "This disk has no organizer undo record."
            return
        if not self.yes_no(f"Put the renamed folders on {Path(self.disk).name} back?"):
            self.note = "Cancelled. Names were left as they are."
            return
        if not self.hold_uploads():
            return
        try:
            blocked = organize.undo(Path(self.disk))
        except (SystemExit, OSError) as exc:
            self.note = str(exc)[:180]
            return
        finally:
            self.release_uploads()
        note = organize.blocked_message(blocked) if blocked else "Folders restored."
        self.use_disk(self.disk, keep_note=True)
        self.note = note

    def hold_uploads(self) -> bool:
        """Folders must not move while one of them is being read for an upload."""
        with self.uploads.lock:
            if self.uploads.current:
                self.note = "An upload is running. Pause it in Queue first."
                return False
            disk = Path(self.disk).resolve()
            for item in self.uploads.items:  # paused or failed ones would resume on the old names
                source = Path(item["path"]).resolve()
                if item["status"] != "done" and (source == disk or disk in source.parents or source in disk.parents):
                    self.note = "Queue has unfinished uploads from this disk. Finish or remove them first."
                    return False
            self.uploads.frozen = True
        return True

    def release_uploads(self) -> None:
        self.uploads.frozen = False
        self.uploads.wake.set()

    def organize_click(self, item: tuple) -> None:
        kind = item[0]
        if kind == "disk":
            self.use_disk(item[1])
        elif kind == "rename":
            self.organize_apply()
        elif kind == "undo":
            self.organize_undo()

    def draw_folders(self, head: list, rows: list, width: int, height: int) -> None:
        uploads = self.uploads
        below = ["", uploads.summary()[:width]]
        asking_rows: dict = {}
        with uploads.lock:  # what is running and how the latest ones went, without leaving this screen
            running = [item for item in uploads.items if item["status"] == "uploading"]
            ended = sorted(  # newest last, wherever it sits in the queue
                (item for item in uploads.items if item["status"] in ("done", "failed")),
                key=lambda item: item.get("ended_at", 0),
            )
            for item in running + ended[-4:]:
                color = status_color(item["status"])
                for label in uploads.rows_for(item, width - 2):
                    if item.get("ask") and item["status"] == "failed":
                        asking_rows[len(below)] = item
                    below.append(f"  \033[{color}m{label}\033[0m" if color else f"  {label}")
        if uploads.holding:
            below.append(uploads.holding[:width])
        below.append("")
        if self.note:
            below.append(self.note[:width])
        keys = [("\u2191\u2193", "move"), ("\u2192/Enter", "open"), ("\u2190/Esc", "back"), ("type", "search")]
        if self.stack:
            below.append("\033[1mPress u to upload here, or drag files in.\033[0m")
            keys.append(("u", "upload here"))
        else:
            below.append("Open a drive, then drag files into it.")
        below += legend(keys + [("Tab", "queue & account"), ("q", "quit")], width)

        window = max(3, height - len(below) - len(head) - 2)
        start = max(0, min(self.index - window // 2, len(rows) - window))
        lines = head + [f"\033[1;36m{self.location()}\033[0m"]
        lines.append(f"Search: {self.search}" if self.search else "")
        for number, item in enumerate(rows[start : start + window], start=start):
            folder = item.get("mimeType") == FOLDER_MIME
            label = item["name"] + ("/" if folder else "")
            if not folder and item.get("size"):
                label += f"  ({human(int(item['size']))})"
            label = label[: width - 4]
            if number == self.index:
                lines.append(f" \033[7m {label} \033[0m")
            else:
                lines.append(f"  {label}" if folder else f"  \033[2m{label}\033[0m")
        if not rows:
            lines.append("  (empty)")
        for offset, item in asking_rows.items():
            self.clicks[len(lines) + offset + 1] = ("ask", item)
        screen(lines + below)

    def queue_key(self, value: str) -> None:
        """Keys that act on the queue, on the upload screen."""
        uploads = self.uploads
        with uploads.lock:
            item = uploads.items[self.chosen] if self.chosen < len(uploads.items) else None
        asked, self.remove_asked = self.remove_asked, None
        if value == "UP":
            self.chosen = max(0, self.chosen - 1)
        elif value == "DOWN":
            self.chosen += 1
        elif not self.keyboard.idle(0.05):
            return  # part of pasted text, not a key press
        elif value == " " and item:
            uploads.toggle(item)
        elif value in ("MOVE_UP", "u") and item:
            self.chosen = uploads.move(item, -1)
        elif value in ("MOVE_DOWN", "d") and item:
            self.chosen = uploads.move(item, 1)
        elif value == "p":
            uploads.toggle_all()
        elif value == "r" and item:
            if item["status"] == "failed" and item.get("ask"):
                self.ask(item)
            else:
                uploads.retry(item)
        elif value in ("x", "\x7f", "\b", "DELETE") and item:
            if item is uploads.current and asked != item["id"]:
                self.remove_asked = item["id"]
                self.note = "This one is uploading. Press x again to stop and remove it."
            else:
                uploads.remove(item)
        elif value == "c":
            uploads.clear_done()
        elif value == "o":
            self.pick()
        elif value == "s":
            self.account_menu()

    def pick(self) -> None:
        if not self.stack:
            self.note = "Press Esc and open a drive first."
            return
        if sys.platform != "darwin":
            self.note = "The file window needs a Mac. Drag the files in instead."
            return
        screen(["Choose your files in the Finder window that just opened.", "", "Uploads keep going meanwhile."])
        paths = choose_in_finder()
        self.keyboard.discard_keys()
        if paths and self.confirm(paths):
            self.enqueue(paths)

    def ask(self, item: dict) -> None:
        """A name is taken in Drive. Nothing there changes unless the person says so."""
        uploads = self.uploads
        differs = item["ask"] == "differs"
        with uploads.lock:  # one answer covers every item with the same plain question
            others = [
                other for other in uploads.items
                if differs and other is not item and other["status"] == "failed" and other.get("ask") == "differs"
            ]
        path = Path(item["path"])
        copy = "new copies marked (2)" if path.is_dir() else f'"{path.stem} (2){path.suffix}"'
        choices = [("y", "Keep both. Yours is saved as a numbered copy.")]
        if differs:
            choices.append(("r", "Replace what is in Drive with yours."))
        choices.append(("n", "Do nothing for now."))
        scope = f"Your answer also covers {len(others)} more like this." if others else ""
        lines = ["What do you want to do? Click a choice, or press its letter.", scope]
        rows = {}
        for letter, text in choices:
            rows[len(lines) + 1] = letter
            lines.append(f"{letter}  \033[4m{text}\033[24m")
        width = max(20, shutil.get_terminal_size().columns - 1)
        lines.append("")
        lines += wrap(item["detail"].replace(" Press r to choose.", ""), width)
        lines += wrap(f"A copy would be named {copy}.", width)
        screen(lines)
        while not self.keyboard.idle(0.3):  # a held or pasted key must not answer
            self.keyboard.next()
        kind, value = self.keyboard.next_action()
        clicked = kind == "click"
        if clicked:
            kind, value = "key", rows.get(int(value.split(";")[1]), "n")
        choice = {"y": "copy", "r": "replace" if differs else ""}.get(value, "") if kind == "key" else ""
        if choice and (clicked or self.keyboard.idle(0.1)):
            for each in [item, *others]:
                uploads.retry(each, choice)

    def account_menu(self) -> None:
        """Switch to another account, or sign out. Anything but s or o changes nothing."""
        uploads = self.uploads
        with uploads.lock:
            if uploads.current:
                self.note = "An upload is running. Press p to pause, then s."
                return
            uploads.frozen = True
            unfinished = sum(item["status"] != "done" for item in uploads.items)
        try:
            screen(
                [f"Signed in as \033[1;36m{self.account}\033[0m", "",
                 "s  switch to another account", "o  sign out and close", "n  stay as you are", "",
                 *wrap(
                     f"Signing out, or switching to someone else, removes the queue ({unfinished} unfinished), "
                     "the saved folder and half-finished uploads from this computer. "
                     "Files already in Drive are not touched.",
                     max(20, shutil.get_terminal_size().columns - 1),
                 )]
            )
            self.keyboard.discard_keys()
            kind, value = self.keyboard.next_action()
            if kind != "key" or value not in ("s", "o") or not self.keyboard.idle(0.1):
                return
            if value == "o":
                sign_out()
                uploads.items = []
                self.signed_out = True
                return
            self.switch_account()
        finally:
            uploads.frozen = False
            uploads.wake.set()

    def switch_account(self) -> None:
        screen(["Choose the account in your browser.", "", "Esc cancels."])
        self.keyboard.discard_keys()

        def cancelled() -> bool:
            return self.keyboard.wait(0) and self.keyboard.next()[1] in ("ESC", "q", "QUIT")

        try:
            token = sign_in(load_client(), cancelled)
            if not token:
                self.note = f"Cancelled. Still signed in as {self.account}."
                return
            email = account_of(token)
        except SystemExit as exc:
            self.note = f"{exc} Still signed in as {self.account}."
            return
        with self.uploads.lock:
            keep_sign_in(token, email)
            self.auth.token = token  # the queue uses the same sign-in
            if email == self.account:
                self.note = f"Still {email}. Nothing was removed."
                return
            self.uploads.items, self.uploads.holding, self.uploads.changed = [], "", []
        self.account, self.stack, self.cache = email, [], {}
        self.index, self.search, self.typed, self.ready = 0, "", "", False
        self.note = f"Signed in as {email}. Open a drive."

    def confirm(self, paths: list) -> bool:
        """Show what will be sent. More drops add to the list."""
        while True:
            width = max(20, shutil.get_terminal_size().columns - 1)
            sizes = [tree_size(path) for path in paths]
            lines = ["\033[1mAdd these to the queue?\033[0m    y upload    n cancel", ""]
            into = wrap(self.location(), width - 6)
            lines.append(f"Into: \033[1;36m{into[0]}\033[0m")
            lines += [f"      \033[1;36m{part}\033[0m" for part in into[1:]]
            if self.stack and self.stack[0]["id"] == MY_DRIVE["id"]:
                lines += wrap("My Drive: new files belong to your account, not to a team. "
                              "A replaced file keeps its owner.", width)
            if sent_last_day() + sum(size for _count, size in sizes) > DAILY_LIMIT:
                lines.append("This passes today's 750 GB limit. Some items will wait.")
            lines.append("")
            for path, (count, size) in list(zip(paths, sizes))[:12]:
                if path.is_dir():
                    lines.append(f"  {path.name}/  ({count} files, {human(size)})")
                else:
                    lines.append(f"  {path.name}  ({human(size)})")
            if len(paths) > 12:
                lines.append(f"  and {len(paths) - 12} more")
            screen(lines)
            self.keyboard.discard_keys()
            kind, value = self.keyboard.next()
            if kind in ("drop", "piece"):
                paths += [path for path in dropped_paths(value) if path not in paths]
            elif value in ("y", "Y") and self.keyboard.idle(0.1):
                return True
            elif value in ("n", "N", "ESC", "q", "QUIT"):
                return False

    def enqueue(self, paths: list) -> None:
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
        added = self.uploads.add(paths, folder["id"], self.location())
        self.note = f"Added {added}. You can keep adding." if added else "Already in the queue."

    def click(self, value: str) -> None:
        column, row = (int(part) for part in value.split(";"))
        if row == 2:  # the tab bar
            self.tab_bar()
            for start, end, key in self.tab_spans:
                if start <= column <= end:
                    self.show_tab(key)
                    return
            return
        action, item = self.clicks.get(row, ("", None))
        if action == "organize":
            self.organize_click(item)
            return
        with self.uploads.lock:
            if item not in self.uploads.items:
                return
            self.chosen = self.uploads.items.index(item)
        if action == "ask" and item.get("ask") and item["status"] == "failed":
            self.ask(item)

    def handle(self, kind: str, value: str, rows: list) -> bool:
        """Act on one event. False means quit."""
        if kind == "none":
            return True
        if kind == "click":
            self.note = ""
            self.click(value)
            return True
        if kind in ("drop", "piece"):
            if self.organizing:
                return self.organize_receive(kind, value)
            whole = kind == "drop" and value  # a marked paste arrives complete
            paths = dropped_paths(value) if whole else dropped_paths(self.typed + value)
            if not paths and whole:
                self.typed = ""
                self.note = f"Could not find: {value.strip()[-60:]}"
                return True
            if not paths:
                # Possibly only the first piece. Keep it and show it.
                self.typed += value
                self.ready = bool(self.stack)
                self.note = "" if self.stack else "Open a drive first, then drop the file."
                return True
            self.typed = ""
            if not self.stack:
                self.note = "Open a drive first, then drop the file."
            elif self.confirm(paths):
                self.enqueue(paths)
            return True
        self.note = ""
        # On Organize, q quits even after a folder search or a half-received drop.
        if value == "QUIT" or (
            value == "q" and (self.organizing or not self.typed) and (self.ready or self.organizing or not self.search)
        ):
            if self.uploads.current and not self.quit_asked and value == "q":
                self.quit_asked = True
                self.note = "An upload is running. Press q again to quit. It continues next time."
                return True
            return False
        self.quit_asked = False
        if self.organizing:
            if value == "\t":
                self.show_tab("queue")
            elif value == "UP":
                self.plan_index = max(0, self.plan_index - 1)
            elif value == "DOWN":
                self.plan_index += 1
            elif value in ("LEFT", "ESC"):
                self.typed = ""
                self.disk, self.plan = None, None
                self.note = "Drop a drive, or click its name."
            return True
        if value == "\t":
            self.ready, self.typed = not self.ready, ""
            return True
        if self.ready and self.typed:
            return self.collect(value, rows)
        if self.ready:
            if value in ("ESC", "LEFT"):
                self.ready = False
            elif value in ("/", "'", '"', "~", "f"):  # a path arriving key by key
                return self.collect(value, rows)
            else:
                self.queue_key(value)
            return not self.signed_out
        if value in ("/", "'") and not self.search and self.stack:  # dropped on the folder list
            self.ready = True
            return self.collect(value, rows)
        if value == "u" and not self.search and self.stack:
            self.ready = True
            return True
        if value == "UP":
            self.index = max(0, self.index - 1)
        elif value == "DOWN":
            self.index = min(max(0, len(rows) - 1), self.index + 1)
        elif value in ("RIGHT", "\n", "\r"):
            if rows and rows[self.index].get("mimeType") == FOLDER_MIME:
                item = rows[self.index]
                self.stack.append({"id": item["id"], "name": item["name"]})
                self.index, self.search = 0, ""
        elif value in ("LEFT", "ESC"):
            if self.search:
                self.search, self.index = "", 0
            elif self.stack:
                left = self.stack.pop()
                ids = [item["id"] for item in self.rows()]
                self.index = ids.index(left["id"]) if left["id"] in ids else 0
        elif value in ("\x7f", "\b"):
            self.search, self.index = self.search[:-1], 0
        elif len(value) == 1 and value.isprintable():
            self.search, self.index = self.search + value, 0
        return True

    def collect(self, value: str, rows: list) -> bool:
        """Build up a path from single keys, and use it once it names something real."""
        finished = value in ("\n", "\r")
        if value == "ESC":
            self.typed = ""
        elif value in ("\x7f", "\b"):
            self.typed = self.typed[:-1]
        elif len(value) == 1 and value.isprintable():
            self.typed += value
        if not self.typed or not (finished or self.keyboard.idle(0.4)):
            return True
        paths = dropped_paths(self.typed)
        # Without Enter, ignore short matches such as "/" while someone is still typing.
        if paths and (finished or all(len(path.parts) > 2 for path in paths)):
            return self.handle("drop", "", rows)
        if finished:
            self.note = "Could not find that file. Press Esc and drag it again."
        return True

    def run(self) -> None:
        while True:
            try:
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
                message = wrap(scrub(str(exc)), max(20, shutil.get_terminal_size().columns - 1))
                screen([*message, "", "Press any key to try again, Left to go up, q to quit."])
                _kind, value = self.keyboard.next_action()
                if value in ("q", "QUIT"):
                    return
                if value in ("LEFT", "ESC") and self.stack:
                    self.stack.pop()
                    self.index, self.ready = 0, False


def underline(label: str, words: str) -> str:
    """Mark what to do. Underlining works with or without color."""
    return label.replace(words, f"\033[4m{words}\033[24m", 1) if words else label


def status_color(status: str) -> str:
    """Red for failed, green for done. The word is always there too."""
    if os.environ.get("NO_COLOR"):
        return ""
    return {"failed": "31", "done": "32"}.get(status, "")


def legend(keys: list, width: int) -> list:
    """The key list at the bottom, wrapped so none of it is cut off."""
    lines, used = [""], 0
    for key, action in keys:
        length = len(key) + len(action) + 4
        if used and used + length > width:
            lines.append("")
            used = 0
        lines[-1] += f"\033[1m{key}\033[0m {action}   "
        used += length
    return lines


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
        say(f"Nothing to upload in {path.name}.")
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


def command_start(_args, ready: bool = False) -> None:
    """The full-screen view: no commands to remember."""
    try:
        import termios
        import tty
    except ImportError:
        raise SystemExit("The full-screen view needs macOS or Linux. Use put or sync instead.") from None
    if not sys.stdin.isatty():
        raise SystemExit("The full-screen view needs a terminal. Use put or sync instead.")
    lock = only_window()
    organizing = False
    if not load_json(TOKEN_PATH, {}).get("refresh_token"):
        if "client_id" not in load_config():
            # Organizing a disk does not need Google. Uploads stay closed until sign-in.
            auth, account, organizing = None, "not signed in", True
        else:
            input("You are signed out. Press Enter to sign in with your browser, or Ctrl-C to leave. ")
            token = sign_in(load_client())
            keep_sign_in(token, account_of(token))
            auth = Auth()
            account = signed_in_email(auth)
            use_account(account)
    else:
        auth = Auth()
        account = signed_in_email(auth)
        use_account(account)
    keep_awake()

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)

    global SINK
    uploads = Uploads(auth)
    browser = Browser(auth, account, Keyboard(fd), uploads)
    browser.ready = ready and not organizing
    browser.organizing = organizing
    browser.uploads_open = not organizing
    if organizing:
        browser.note = "Drop a drive, or click its name. Uploads need a sign-in."
    elif uploads.paused:
        browser.note = "Paused from last time. Press Tab, then Space for one file or p for all."
    # own screen, bracketed paste, no cursor, clicks reported
    eprint("\033[?1049h\033[?2004h\033[?25l\033[?1000h\033[?1006h\033[?7l", end="")
    try:
        tty.setcbreak(fd)
        SINK = uploads
        uploads.thread.start()
        browser.run()
    finally:
        STOP.set()
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)
        eprint("\033[?7h\033[?1006l\033[?1000l\033[?25h\033[?2004l\033[?1049l", end="")
        if uploads.current:
            eprint("Stopping the upload safely...")
        uploads.close()
        SINK = None
        lock.close()
    if browser.signed_out:
        eprint("Signed out. Open Drive Tunnel again to sign in.")


def command_selftest(_args) -> None:
    assert q_escape("A's") == "A\\'s"
    assert scrub("upload_id=abc.def&x=1") == "upload_id=REDACTED&x=1"
    for bad in ("http://googleapis.com/x", "https://evil.example/upload"):
        try:
            google_url(bad)
        except SystemExit as exc:
            assert "Refusing" in str(exc)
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
    real_dir = APP_DIR
    try:
        with tempfile.TemporaryDirectory() as folder:
            globals()["APP_DIR"] = Path(folder) / "app"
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
        globals()["APP_DIR"] = real_dir
        globals()["google_url"] = original
        drop_connections()
        server.shutdown()
        server.server_close()
    print("selftest ok")


def job_count(value: str) -> int:
    number = int(value)
    if not 1 <= number <= MAX_JOBS:
        raise argparse.ArgumentTypeError(f"choose 1 to {MAX_JOBS}")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stream files from an SSD straight into one chosen Google Drive folder."
    )
    parser.set_defaults(func=command_start)
    sub = parser.add_subparsers(dest="command")

    auth = sub.add_parser("auth", help="Sign in, or switch account, through the browser")
    auth.add_argument("--client", help="client_secret JSON from Google Cloud (first time only)")
    auth.set_defaults(func=command_auth)

    logout = sub.add_parser("logout", help="Revoke the sign-in and delete the local token")
    logout.set_defaults(func=command_logout)

    drives = sub.add_parser("drives", help="List shared drives this account can open")
    drives.set_defaults(func=command_drives)

    who = sub.add_parser("whoami", help="Show the signed-in Google account")
    who.set_defaults(func=command_whoami)

    dest = sub.add_parser("dest", help="Choose the Drive folder uploads go to")
    dest.add_argument("show", nargs="?", choices=["show"], help="Print the saved folder and exit")
    dest.set_defaults(func=command_dest)

    put = sub.add_parser("put", help="Upload one file into the saved folder")
    put.add_argument("path")
    put.add_argument(
        "--different", choices=["skip", "copy", "replace"],
        help="What to do when Drive has a different file with the same name",
    )
    put.add_argument("--yes", action="store_true", help="Upload without the confirmation prompt")
    put.add_argument("--dry-run", action="store_true")
    put.add_argument("--no-verify", action="store_true", help="Skip the MD5 comparison after upload")
    put.set_defaults(func=command_put)

    sync = sub.add_parser("sync", help="Upload a folder tree into the saved folder. Deletes nothing.")
    sync.add_argument("path")
    sync.add_argument(
        "--different", choices=["skip", "copy", "replace"],
        help="What to do when Drive has a different file with the same name",
    )
    sync.add_argument("--yes", action="store_true")
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--no-verify", action="store_true")
    sync.add_argument(
        "--jobs", type=job_count, default=DEFAULT_JOBS, help=f"Files uploaded at once (default {DEFAULT_JOBS})"
    )
    sync.set_defaults(func=command_sync)

    test = sub.add_parser("selftest", help="Check the uploader locally, with no Google account")
    test.set_defaults(func=command_selftest)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        args.func(args)
    except KeyboardInterrupt:
        STOP.set()
        raise SystemExit("\nStopped. Run the same command again to continue the file.")


if __name__ == "__main__":
    main()
