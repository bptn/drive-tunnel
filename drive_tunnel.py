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
ALLOWED_HOSTS = {"accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"}

if sys.platform == "darwin":
    APP_DIR = Path.home() / "Library" / "Application Support" / "drive-tunnel"
else:
    APP_DIR = Path.home() / ".config" / "drive-tunnel"
CONFIG_PATH = APP_DIR / "config.json"
TOKEN_PATH = APP_DIR / "token.json"
SESSION_PATH = APP_DIR / "sessions.json"


STATE_LOCK = threading.RLock()  # token.json and sessions.json
PRINT_LOCK = threading.Lock()
STOP = threading.Event()
LOCAL = threading.local()


def eprint(message: str = "", end: str = "\n") -> None:
    with PRINT_LOCK:
        print(message, file=sys.stderr, end=end, flush=True)


def say(message: str) -> None:
    """A whole line that does not collide with the progress line."""
    eprint(("\r\033[K" if sys.stderr.isatty() else "") + message)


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
            raise SystemExit("Not signed in. Run: python3 drive_tunnel.py auth --client client_secret.json")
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
            raise SystemExit("Google refused to refresh the sign-in. Run auth again. " + scrub(str(data)))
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
            f"{message}\nGoogle is still limiting this account after several retries. "
            "It may have hit the 750 GB upload limit for the past 24 hours, which is "
            "per user across My Drive and every shared drive. Run the same command "
            "again later."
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


def session_key(path: Path, parent_id: str) -> str:
    stat = path.stat()
    return f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{parent_id}"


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


def start_session(auth: Auth, path: Path, parent_id: str, file_id: str | None) -> str:
    total = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    if file_id:
        url = f"{UPLOAD}/{urllib.parse.quote(file_id)}?uploadType=resumable&supportsAllDrives=true"
        method = "PATCH"
        body = {"name": path.name}
    else:
        url = f"{UPLOAD}?uploadType=resumable&supportsAllDrives=true"
        method = "POST"
        body = {"name": path.name, "parents": [parent_id]}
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


def stored_bytes(headers: dict) -> int:
    """Read a 308 reply. No Range header means Google has nothing yet."""
    rng = headers.get("range", "")
    return int(rng.rsplit("-", 1)[-1]) + 1 if "-" in rng else 0


def finished_info(payload: bytes) -> dict:
    try:
        return json.loads(payload.decode() or "{}")
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {}


def query_session(session_uri: str, total: int):
    """Ask how far an upload got. Returns (stored_bytes, finished_file_or_None)."""
    status, headers, payload = request(
        session_uri, "PUT", None, {"Content-Range": f"bytes */{total}", "Content-Length": "0"}, retry=True
    )
    if status in (200, 201):
        return total, finished_info(payload)
    if status == 308:
        return stored_bytes(headers), None
    if status in (404, 410):
        raise SessionExpired()
    if status in (429, 500, 502, 503, 504) or rate_limited(status, payload):
        raise OSError(f"Google returned {status}")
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
            while self.upto < offset and not STOP.is_set():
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
        self.started = time.time()
        self.drawn = 0.0
        self.lock = threading.Lock()

    def set(self, path: Path, position: int, sent: int = 0) -> None:
        """position: bytes of this file done. sent: bytes that just crossed the network."""
        with self.lock:
            self.positions[path] = position
            self.moved += sent
            now = time.time()
            if now - self.drawn < 0.5 or not sys.stderr.isatty():
                return
            self.drawn = now
            done = sum(self.positions.values())
            rate = self.moved / max(now - self.started, 0.001)
            remaining = (self.total - done) / rate if rate else float("inf")
            percent = 100 * done / self.total if self.total else 100
            eprint(
                f"\r\033[K{human(done)} / {human(self.total)}  {percent:.0f}%  "
                f"{human(rate)}/s  ETA {eta(remaining)}",
                end="",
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
        except (OSError, http.client.HTTPException) as exc:
            problem = f"The connection dropped ({scrub(str(exc))})"
            ask_first = True
        if position > best:
            best, attempt = position, 0
        attempt += 1
        if attempt > MAX_ATTEMPTS:
            raise SystemExit(f"{problem}. Run the same command again. It continues this file.")
        backoff(attempt)


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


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
        raise SystemExit(
            f"Size mismatch for {path.name}: local {total}, Drive {remote_size}. Do not delete the local file."
        )
    remote_md5 = data.get("md5Checksum")
    if not remote_md5:
        say(f"Size matched for {path.name}. Drive did not return an MD5.")
        return
    if local_md5 != remote_md5:
        raise SystemExit(
            f"MD5 mismatch for {path.name}. Drive has a different file. Do not delete the local copy."
        )
    say(f"Verified {path.name}: size and MD5 match.")


def skipped_name(name: str) -> bool:
    return name == ".DS_Store" or name.startswith("._") or name.endswith(".zip.partial")


def check_session(session_uri: str, total: int):
    """query_session, waiting out rate limits, server errors and dropped connections."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            return query_session(session_uri, total)
        except (OSError, http.client.HTTPException) as exc:
            if attempt == MAX_ATTEMPTS or STOP.is_set():
                raise SystemExit(f"Network error talking to Google: {scrub(str(exc))}") from exc
            backoff(attempt)


def upload_one(
    auth: Auth,
    path: Path,
    parent_id: str,
    dry_run: bool,
    verify: bool,
    existing: list | None = None,
    progress: Progress | None = None,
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
    if any(int(item.get("size", -1)) == total for item in existing):
        say(f"Already on Drive, same size, skipped: {path.name}")
        progress.set(path, total)
        return "skipped"
    different = existing[0] if existing else None
    if dry_run:
        action = "replace" if different else "upload"
        say(f"Would {action} {path} ({human(total)})")
        return "dry-run"

    key = session_key(path, parent_id)
    session_uri = load_sessions().get(key)
    file_id = different["id"] if different else None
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
        for restart in (False, True):
            if session_uri is None:
                session_uri = start_session(auth, path, parent_id, file_id)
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
            raise SystemExit(
                f"{path.name} may have changed while it was being uploaded, so the Drive copy may not match. "
                "Uploading again would skip it because the size is the same. "
                "Rename or remove the copy in Drive first. Do not delete the local file."
            )
    if hasher:
        hasher.catch_up(total)
        verify_remote(auth, finished.get("id", ""), path, total, hasher.digest.hexdigest())
    else:
        say(f"Uploaded {path.name} without the MD5 check.")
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
    eprint(f"To: {dest['drive_name']} / {dest.get('folder_path') or '(top of the shared drive)'}")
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
    drives = list_drives(auth)
    if not drives:
        raise SystemExit("This account cannot see any shared drives.")
    while True:
        names = [item["name"] for item in drives]
        chosen = choose_row("Shared drives", names)
        if chosen is None:
            eprint("\033[2J\033[HDestination unchanged.")
            return False
        if chosen == -1:
            eprint("Open a shared drive first.")
            continue
        drive = drives[chosen]
        stack = [{"id": drive["id"], "name": ""}]
        while stack:
            current = stack[-1]
            folders = list_folders(auth, current["id"])
            folder_names = [item["name"] for item in folders]
            path = "/".join(part["name"] for part in stack if part["name"]) or "(top of the shared drive)"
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
                eprint(f"Uploads will go to {drive['name']} / {folder_path or '(top of the shared drive)'}")
                return True
            stack.append({"id": folders[chosen]["id"], "name": folders[chosen]["name"]})


def run_picker_plain(auth: Auth) -> None:
    """Numbered prompts for a terminal without arrow keys, including Windows."""
    drives = list_drives(auth)
    if not drives:
        raise SystemExit("This account cannot see any shared drives.")
    for number, item in enumerate(drives, start=1):
        print(f"{number}. {item['name']}")
    raw = input("Shared drive number (blank to cancel): ").strip()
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
            eprint(f"Uploads will go to {drive['name']} / {folder_path or '(top of the shared drive)'}")
            return
        item = folders[int(raw) - 1]
        stack.append({"id": item["id"], "name": item["name"]})
    raise SystemExit("Destination unchanged.")


def pkce_pair() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    return verifier, challenge


def command_auth(args) -> None:
    secure_dir()
    client = client_from_file(Path(args.client).expanduser())
    config = load_config()
    config["client_id"] = client["client_id"]
    config["client_secret"] = client["client_secret"]
    save_json(CONFIG_PATH, config)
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
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": state,
    }
    url = f"{AUTH_URL}?{urllib.parse.urlencode(params)}"
    eprint("Opening the browser. Sign in with the work account that can write to the shared drive.")
    webbrowser.open(url)
    server.oauth_code = server.oauth_error = None
    server.timeout = 1
    deadline = time.time() + 300
    # Browsers also ask for things like /favicon.ico. Wait for the sign-in reply.
    while not (server.oauth_code or server.oauth_error) and time.time() < deadline:
        server.handle_request()
    server.server_close()
    if getattr(server, "oauth_error", None):
        raise SystemExit("Google sign-in was cancelled.")
    if getattr(server, "oauth_state", None) != state:
        raise SystemExit("Sign-in state did not match. Nothing was saved. Run auth again.")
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
    save_json(
        TOKEN_PATH,
        {
            "refresh_token": data["refresh_token"],
            "access_token": data["access_token"],
            "expiry": time.time() + int(data.get("expires_in", 3600)),
        },
    )
    eprint("Signed in. The refresh token stays on this computer, readable only by your user.")
    eprint("Next: python3 drive_tunnel.py whoami")
    eprint("Then: python3 drive_tunnel.py dest")


def command_logout(_args) -> None:
    token = load_json(TOKEN_PATH, {})
    refresh = token.get("refresh_token")
    if refresh:
        try:
            post_form(REVOKE_URL, {"token": refresh})
        except SystemExit as exc:
            eprint(f"Google revoke did not complete ({exc}). The local token will still be deleted.")
    for path in (TOKEN_PATH, SESSION_PATH):
        if path.exists():
            path.unlink()
    eprint("Local sign-in deleted. Also remove Drive Tunnel at https://myaccount.google.com/permissions if this computer is being handed on.")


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
        print(f"{dest['drive_name']} / {dest.get('folder_path') or '(top of the shared drive)'}")
        return
    if run_picker(Auth()) and sys.stdin.isatty():
        command_start(args, ready=True)


def command_put(args) -> None:
    auth = Auth()
    dest = saved_destination()
    path = Path(args.path).expanduser()
    if not path.is_file():
        raise SystemExit(f"Not a file: {path}")
    confirm_upload(dest, f"File: {path} ({human(path.stat().st_size)})", args.yes or args.dry_run)
    upload_one(auth, path, dest["folder_id"], args.dry_run, verify=not args.no_verify)


def sync_tree(auth: Auth, root: Path, files: list, parent_id: str, jobs: int, verify: bool) -> None:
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

    def work(path: Path) -> str:
        target = folder_ids[path.parent.relative_to(root)]
        return upload_one(
            auth, path, target, False, verify, existing=listings[target].get(path.name, []), progress=progress
        )

    STOP.clear()
    pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
    try:
        pending = {pool.submit(work, path): path for path in files}
        for future in concurrent.futures.as_completed(pending):
            try:
                counts[future.result()] += 1
            except (SystemExit, Exception) as exc:
                failures.append(pending[future])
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
    if failures:
        raise SystemExit("Some files did not upload. Run the same command again.")


def command_sync(args) -> None:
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
    sync_tree(auth, root, files, dest["folder_id"], args.jobs, verify=not args.no_verify)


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
        elif data.startswith(b"\x1b"):
            match = re.match(rb"\x1b[\[O][0-9;]*[A-Za-z~]", data)
            if match:
                events.append(("key", keys.get(match.group()[-1:], "")))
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
                events.append(("drop", text))
            else:
                events.extend(("key", char) for char in text)
    return events, data


class Keyboard:
    def __init__(self, fd: int):
        self.fd = fd
        self.pending: list = []
        self.tail = b""

    def idle(self, seconds: float) -> bool:
        """True when nothing more is on its way."""
        return not self.pending and not select.select([self.fd], [], [], seconds)[0]

    def discard_keys(self) -> None:
        """Forget keys typed before now. Dropped files are kept."""
        self.pending = [event for event in self.pending if event[0] == "drop"]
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


def screen(lines: list) -> None:
    eprint("\033[H\033[2J" + "\n".join(lines), end="")


class Browser:
    """One screen: move through the shared drives, drop files into the folder you are in."""

    def __init__(self, auth: Auth, account: str, keyboard: Keyboard):
        self.auth = auth
        self.account = account
        self.keyboard = keyboard
        dest = load_config().get("destination") or {}
        self.stack = [dict(part) for part in dest.get("stack", [])]  # [] is the list of drives
        if not self.stack and dest.get("folder_id"):  # saved by put/sync setup without a stack
            self.stack = [{"id": dest["drive_id"], "name": dest["drive_name"]}]
            if dest["folder_id"] != dest["drive_id"]:
                self.stack.append({"id": dest["folder_id"], "name": dest.get("folder_path") or "folder"})
        self.ready = False  # True shows only the drop screen
        self.typed = ""  # a dropped path that is arriving in pieces
        self.index = 0
        self.search = ""
        self.note = ""
        self.cache: dict = {}

    def location(self) -> str:
        return " / ".join(part["name"] for part in self.stack) or "Shared drives"

    def rows(self) -> list:
        key = self.stack[-1]["id"] if self.stack else ""
        if key not in self.cache:
            screen([self.location(), "", "Loading..."])
            if not key:
                self.cache[key] = [dict(item, mimeType=FOLDER_MIME) for item in list_drives(self.auth)]
            else:
                items = paged_files(self.auth, f"'{key}' in parents and trashed = false")
                self.cache[key] = sorted(items, key=lambda item: item.get("mimeType") != FOLDER_MIME)
        return [item for item in self.cache[key] if self.search.lower() in item["name"].lower()]

    def draw(self, rows: list) -> None:
        if self.ready:
            lines = [f"\033[1mDRIVE TUNNEL\033[0m  {self.account}", ""]
            lines += ["Uploading to:", f"  \033[1;36m{self.location()}\033[0m", ""]
            lines += ["\033[1;7m  DRAG A FILE OR FOLDER FROM FINDER ONTO THIS WINDOW  \033[0m", ""]
            lines.append("Nothing is sent until you press y.")
            if os.environ.get("TERM_PROGRAM") == "vscode":
                lines.append("Dragging from the VS Code file list? Hold Shift as you drop.")
            lines.append("")
            if self.typed:
                lines += [f"Received: {self.typed[-2 * shutil.get_terminal_size().columns:]}", "Press Enter to use it, Esc to clear.", ""]
            if self.note:
                lines += [self.note, ""]
            lines.append("Esc change folder    q quit")
            screen(lines)
            return
        width, height = shutil.get_terminal_size()
        window = max(3, height - 10)
        start = max(0, min(self.index - window // 2, len(rows) - window))
        lines = [f"\033[1mDRIVE TUNNEL\033[0m  {self.account}", f"\033[1;36m{self.location()}\033[0m"]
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
        lines.append("")
        if self.note:
            lines.append(self.note[: width * 2])
        if self.stack:
            lines.append("\033[1mPress u to upload here, or drag a file in.\033[0m")
        else:
            lines.append("Open a shared drive, then drag files into it.")
        lines.append("Up/Down move   Right/Enter open   Left/Esc back   type to search   q quit")
        screen(lines)

    def confirm(self, paths: list) -> bool:
        """Show what will be sent. More drops add to the list."""
        while True:
            lines = ["\033[1mUpload these?\033[0m", ""]
            for path in paths[:12]:
                if path.is_dir():
                    files = list(iter_local_files(path))
                    size = sum(item.stat().st_size for item in files)
                    lines.append(f"  {path.name}/  ({len(files)} files, {human(size)})")
                else:
                    lines.append(f"  {path.name}  ({human(path.stat().st_size)})")
            if len(paths) > 12:
                lines.append(f"  and {len(paths) - 12} more")
            lines += ["", f"Into: \033[1;36m{self.location()}\033[0m", "", "y upload    n cancel"]
            screen(lines)
            self.keyboard.discard_keys()
            kind, value = self.keyboard.next()
            if kind == "drop":
                paths += [path for path in dropped_paths(value) if path not in paths]
            elif value in ("y", "Y") and self.keyboard.idle(0.1):
                return True
            elif value in ("n", "N", "ESC", "q", "QUIT"):
                return False

    def upload(self, paths: list, cooked) -> None:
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
        screen([f"Uploading into {self.location()}", "Ctrl+C stops and returns here.", "", ""])
        STOP.clear()
        cooked()
        failed = 0
        try:
            for path in paths:
                try:
                    upload_dropped(self.auth, folder["id"], path)
                except (SystemExit, OSError) as exc:
                    failed += 1
                    say(f"FAILED {path.name}: {scrub(str(exc))}")
            self.note = f"{failed} of {len(paths)} failed." if failed else "Upload finished."
        except KeyboardInterrupt:
            STOP.set()
            self.note = "Stopped. Drop the same file here again to continue it."
        self.cache.pop(folder["id"], None)
        say("\nPress any key to go back.")

    def handle(self, kind: str, value: str, rows: list, cooked, raw) -> bool:
        """Act on one event. False means quit."""
        if kind == "drop":
            paths = dropped_paths(self.typed + value)
            if not paths:
                # Possibly only the first piece. Keep it and show it.
                self.typed += value
                self.ready = bool(self.stack)
                self.note = "" if self.stack else "Open a shared drive first, then drop the file."
                return True
            self.typed = ""
            if not self.stack:
                self.note = "Open a shared drive first, then drop the file."
            elif self.confirm(paths):
                self.upload(paths, cooked)
                raw()
                self.keyboard.next()
                self.note = ""
            return True
        self.note = ""
        if self.ready and self.typed:
            return self.collect(value, cooked, raw)
        if self.ready:
            if value in ("ESC", "LEFT"):
                self.ready = False
            elif value in ("/", "'", '"', "~", "f", " "):  # a path arriving key by key
                return self.collect(value, cooked, raw)
            return value not in ("q", "QUIT")
        if value in ("/", "'") and not self.search and self.stack:  # dropped on the folder list
            self.ready = True
            return self.collect(value, cooked, raw)
        if value == "u" and not self.search and self.stack:
            self.ready = True
            return True
        if value == "QUIT" or (value == "q" and not self.search):
            return False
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

    def collect(self, value: str, cooked, raw) -> bool:
        """Build up a path from single keys, and use it once it names something real."""
        finished = value in ("\n", "\r")
        if value == "QUIT":
            return False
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
            return self.handle("drop", "", [], cooked, raw)
        if finished:
            self.note = "Could not find that file. Press Esc and drag it again."
        return True

    def run(self, cooked, raw) -> None:
        while True:
            try:
                rows = self.rows()
                self.index = min(self.index, max(0, len(rows) - 1))
                self.draw(rows)
                if not self.handle(*self.keyboard.next(), rows, cooked, raw):
                    return
            except (SystemExit, OSError) as exc:
                if isinstance(exc, GoogleError) and exc.status == 404 and self.stack:
                    # The saved folder was moved or deleted since last time.
                    self.stack, self.index, self.note, self.ready = [], 0, scrub(str(exc)), False
                    continue
                screen([scrub(str(exc)), "", "Press any key to try again, Left to go up, q to quit."])
                _kind, value = self.keyboard.next()
                if value in ("q", "QUIT"):
                    return
                if value in ("LEFT", "ESC") and self.stack:
                    self.stack.pop()
                    self.index, self.ready = 0, False


def upload_dropped(auth: Auth, parent_id: str, path: Path) -> None:
    """A file goes into the folder. A folder arrives as a folder of the same name."""
    if path.is_file():
        upload_one(auth, path, parent_id, False, verify=True)
        return
    files = list(iter_local_files(path))
    if not files:
        say(f"Nothing to upload in {path.name}.")
        return
    found = [item for item in find_child(auth, parent_id, path.name) if item.get("mimeType") == FOLDER_MIME]
    target = found[0]["id"] if found else create_folder(auth, parent_id, path.name)
    sync_tree(auth, path, files, target, DEFAULT_JOBS, verify=True)


def command_start(_args, ready: bool = False) -> None:
    """The full-screen view: no commands to remember."""
    try:
        import termios
        import tty
    except ImportError:
        raise SystemExit("The full-screen view needs macOS or Linux. Use put or sync instead.") from None
    if not sys.stdin.isatty():
        raise SystemExit("The full-screen view needs a terminal. Use put or sync instead.")
    if not load_json(TOKEN_PATH, {}).get("refresh_token"):
        raise SystemExit("This computer is not signed in yet. Follow docs/setup.md once, then open this again.")
    auth = Auth()
    status, _headers, payload = auth.call(f"{API}/about?fields=user")
    if status != 200:
        raise SystemExit(explain_google_error(status, payload))
    account = json.loads(payload.decode()).get("user", {}).get("emailAddress", "unknown account")
    keep_awake()

    fd = sys.stdin.fileno()
    saved = termios.tcgetattr(fd)

    def cooked() -> None:
        termios.tcsetattr(fd, termios.TCSADRAIN, saved)

    def raw() -> None:
        termios.tcflush(fd, termios.TCIFLUSH)  # ignore keys pressed during an upload
        tty.setcbreak(fd)

    browser = Browser(auth, account, Keyboard(fd))
    browser.ready = ready
    eprint("\033[?1049h\033[?2004h\033[?25l", end="")  # own screen, bracketed paste, no cursor
    try:
        tty.setcbreak(fd)
        browser.run(cooked, raw)
    finally:
        cooked()
        eprint("\033[?25h\033[?2004l\033[?1049l", end="")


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
    try:
        with tempfile.TemporaryDirectory() as folder:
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
        description="Stream files from an SSD straight into one chosen Google Drive shared-drive folder."
    )
    parser.set_defaults(func=command_start)
    sub = parser.add_subparsers(dest="command")

    auth = sub.add_parser("auth", help="Sign in once with a Desktop OAuth client JSON file")
    auth.add_argument("--client", required=True, help="Path to the client_secret JSON from Google Cloud")
    auth.set_defaults(func=command_auth)

    logout = sub.add_parser("logout", help="Revoke the sign-in and delete the local token")
    logout.set_defaults(func=command_logout)

    drives = sub.add_parser("drives", help="List shared drives this account can open")
    drives.set_defaults(func=command_drives)

    who = sub.add_parser("whoami", help="Show the signed-in Google account")
    who.set_defaults(func=command_whoami)

    dest = sub.add_parser("dest", help="Choose the shared-drive folder uploads go to")
    dest.add_argument("show", nargs="?", choices=["show"], help="Print the saved folder and exit")
    dest.set_defaults(func=command_dest)

    put = sub.add_parser("put", help="Upload one file into the saved folder")
    put.add_argument("path")
    put.add_argument("--yes", action="store_true", help="Upload without the confirmation prompt")
    put.add_argument("--dry-run", action="store_true")
    put.add_argument("--no-verify", action="store_true", help="Skip the MD5 comparison after upload")
    put.set_defaults(func=command_put)

    sync = sub.add_parser("sync", help="Upload a folder tree into the saved folder. Deletes nothing.")
    sync.add_argument("path")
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
