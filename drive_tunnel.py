#!/usr/bin/env python3
"""Stream files from a disk straight into one chosen Google Drive folder.

Bytes are read from the path you give, including an external SSD, and sent to
Google in chunks. The internal disk is not used as a staging copy.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import select
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

DRIVE_SCOPE = "https://www.googleapis.com/auth/drive"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
API = "https://www.googleapis.com/drive/v3"
UPLOAD = "https://www.googleapis.com/upload/drive/v3/files"
CHUNK = 32 * 1024 * 1024  # multiple of 256 KiB, required by Drive resumable uploads
ALLOWED_HOSTS = {"accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"}

if sys.platform == "darwin":
    APP_DIR = Path.home() / "Library" / "Application Support" / "drive-tunnel"
else:
    APP_DIR = Path.home() / ".config" / "drive-tunnel"
CONFIG_PATH = APP_DIR / "config.json"
TOKEN_PATH = APP_DIR / "token.json"
SESSION_PATH = APP_DIR / "sessions.json"


class NoRedirect(urllib.request.HTTPErrorProcessor):
    """Leave 308 and other statuses for the upload loop to read."""

    def http_response(self, request, response):
        return response

    https_response = http_response


OPENER = urllib.request.build_opener(NoRedirect)


def eprint(message: str = "", end: str = "\n") -> None:
    print(message, file=sys.stderr, end=end, flush=True)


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

    def call(self, url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
        google_url(url)
        status, response_headers, payload = api_request(self.access_token(), url, method, body, headers)
        if status == 401:
            self.token["expiry"] = 0
            status, response_headers, payload = api_request(self.access_token(), url, method, body, headers)
        return status, response_headers, payload


def post_form(url: str, fields: dict):
    google_url(url)
    data = urllib.parse.urlencode(fields).encode()
    request = urllib.request.Request(url, data=data, method="POST")
    try:
        with OPENER.open(request, timeout=120) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.URLError as exc:
        raise SystemExit(f"Network error talking to Google: {exc}") from exc


def api_request(token: str, url: str, method: str = "GET", body: dict | None = None, headers: dict | None = None):
    google_url(url)
    data = None if body is None else json.dumps(body).encode()
    req_headers = {"Authorization": f"Bearer {token}"}
    if body is not None:
        req_headers["Content-Type"] = "application/json; charset=UTF-8"
    if headers:
        req_headers.update(headers)
    request = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with OPENER.open(request, timeout=120) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.URLError as exc:
        raise SystemExit(f"Network error talking to Google: {exc}") from exc


def explain_google_error(status: int, payload: bytes) -> str:
    text = scrub(payload.decode(errors="replace"))
    try:
        message = json.loads(text)["error"]["message"]
    except (json.JSONDecodeError, KeyError, TypeError):
        message = text[:500]
    lower = message.lower()
    if "userratelimitexceeded" in lower or ("750" in lower and "limit" in lower):
        return (
            f"{message}\nThis Google account has hit the 750 GB upload limit for the "
            "past 24 hours. The limit is per user, across My Drive and every shared "
            "drive. Run the same command again after it resets."
        )
    if "storagequotaexceeded" in lower:
        return f"{message}\nThe shared drive's storage quota is full."
    return f"Google returned {status}: {message}"


def paged_files(auth: Auth, query: str, cap: int = 1000) -> list:
    files = []
    page = ""
    while len(files) < cap:
        params = {
            "q": query,
            "fields": "nextPageToken, files(id, name, size, mimeType, md5Checksum)",
            "pageSize": "200",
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
            raise SystemExit(explain_google_error(status, payload))
        data = json.loads(payload.decode() or "{}")
        files.extend(data.get("files", []))
        page = data.get("nextPageToken") or ""
        if not page:
            break
    return files[:cap]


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
    return paged_files(auth, query, cap=20)


def ensure_folder(auth: Auth, parent_id: str, name: str) -> str:
    matches = [
        item
        for item in find_child(auth, parent_id, name)
        if item.get("mimeType") == "application/vnd.google-apps.folder"
    ]
    if matches:
        return matches[0]["id"]
    status, _headers, payload = auth.call(
        f"{API}/files?supportsAllDrives=true",
        method="POST",
        body={
            "name": name,
            "mimeType": "application/vnd.google-apps.folder",
            "parents": [parent_id],
        },
    )
    data = json.loads(payload.decode() or "{}")
    if status not in (200, 201):
        raise SystemExit(explain_google_error(status, payload))
    eprint(f"Created folder {name}")
    return data["id"]


def session_key(path: Path, parent_id: str) -> str:
    stat = path.stat()
    return f"{path.resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{parent_id}"


def load_sessions() -> dict:
    return load_json(SESSION_PATH, {})


def save_session(key: str, uri: str) -> None:
    google_url(uri)
    sessions = load_sessions()
    sessions[key] = uri
    save_json(SESSION_PATH, sessions)


def drop_session(key: str) -> None:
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
    )
    if status not in (200, 201):
        raise SystemExit(explain_google_error(status, payload))
    location = headers.get("Location") or headers.get("location")
    if not location:
        raise SystemExit("Google did not return an upload session.")
    return google_url(location)


def received_bytes(session_uri: str, total: int) -> int | None:
    """How many bytes Google already stored. None means the session is dead."""
    google_url(session_uri)
    request = urllib.request.Request(
        session_uri,
        data=b"",
        method="PUT",
        headers={"Content-Range": f"bytes */{total}", "Content-Length": "0"},
    )
    try:
        with OPENER.open(request, timeout=120) as response:
            status = response.status
            headers = dict(response.headers)
            body = response.read()
    except urllib.error.URLError:
        return 0
    if status in (200, 201):
        return total
    if status == 308:
        rng = headers.get("Range") or headers.get("range") or ""
        if "-" not in rng:
            return 0
        return int(rng.split("-")[-1]) + 1
    if status == 404:
        return None
    eprint(explain_google_error(status, body))
    return 0


def send_chunk(session_uri: str, chunk: bytes, start: int, end: int, total: int):
    google_url(session_uri)
    request = urllib.request.Request(
        session_uri,
        data=chunk,
        method="PUT",
        headers={
            "Content-Length": str(len(chunk)),
            "Content-Range": f"bytes {start}-{end}/{total}",
        },
    )
    with OPENER.open(request, timeout=600) as response:
        return response.status, dict(response.headers), response.read()


class SessionExpired(Exception):
    pass


def stream_file(session_uri: str, path: Path, total: int, already: int) -> dict:
    google_url(session_uri)
    started = time.time()
    sent_at_start = already
    finished = {"id": "", "name": path.name}
    with path.open("rb") as handle:
        handle.seek(already)
        sent = already
        while sent < total:
            chunk = handle.read(min(CHUNK, total - sent))
            if not chunk:
                break
            start = sent
            end = sent + len(chunk) - 1
            attempt = 0
            while True:
                try:
                    status, headers, payload = send_chunk(session_uri, chunk, start, end, total)
                except urllib.error.URLError as exc:
                    attempt += 1
                    if attempt > 8:
                        raise SystemExit(
                            f"The network dropped and did not recover ({exc}). "
                            "Run the same command again. It continues this file."
                        ) from exc
                    time.sleep(min(60, 2**attempt))
                    continue
                if status in (200, 201):
                    try:
                        finished = json.loads(payload.decode() or "{}")
                    except json.JSONDecodeError:
                        finished = {"id": "", "name": path.name}
                    sent = total
                    break
                if status == 308:
                    rng = headers.get("Range") or headers.get("range") or ""
                    sent = int(rng.split("-")[-1]) + 1 if "-" in rng else end + 1
                    handle.seek(sent)
                    break
                if status in (500, 502, 503, 504):
                    attempt += 1
                    if attempt > 8:
                        raise SystemExit(explain_google_error(status, payload) + "\nRun the same command again.")
                    time.sleep(min(60, 2**attempt))
                    continue
                if status == 404:
                    raise SessionExpired()
                raise SystemExit(explain_google_error(status, payload))
            elapsed = time.time() - started
            moved = max(sent - sent_at_start, 0)
            rate = moved / elapsed if elapsed else 0
            remaining = (total - sent) / rate if rate else float("inf")
            percent = (100 * sent / total) if total else 100
            eprint(
                f"\r{path.name}  {human(sent)} / {human(total)}  {percent:.0f}%  {human(rate)}/s  ETA {eta(remaining)}    ",
                end="",
            )
    eprint("")
    return finished


def md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_remote(auth: Auth, file_id: str, path: Path, total: int) -> None:
    if not file_id:
        eprint("Upload finished, but Google did not return a file id to check. Do not delete the local file.")
        return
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
        eprint(f"Size matched for {path.name}. Drive did not return an MD5.")
        return
    eprint(f"Checking MD5 for {path.name}")
    local_md5 = md5_file(path)
    if local_md5 != remote_md5:
        raise SystemExit(
            f"MD5 mismatch for {path.name}. Drive has a different file. Do not delete the local copy."
        )
    eprint(f"Verified {path.name}: size and MD5 match.")


def upload_one(auth: Auth, path: Path, parent_id: str, dry_run: bool, verify: bool) -> str:
    if not path.is_file():
        raise SystemExit(f"Not a file: {path}")
    if path.name in {".DS_Store"} or path.name.startswith("._") or path.name.endswith(".zip.partial"):
        eprint(f"Skipped system file {path.name}")
        return "skipped"
    total = path.stat().st_size
    existing = find_child(auth, parent_id, path.name)
    current = next((item for item in existing if int(item.get("size", -1)) == total), None)
    if current:
        eprint(f"Already on Drive, same size, skipped: {path.name}")
        return "skipped"
    different = existing[0] if existing else None
    if dry_run:
        action = "replace" if different else "upload"
        eprint(f"Would {action} {path} ({human(total)})")
        return "dry-run"

    key = session_key(path, parent_id)
    session_uri = load_sessions().get(key)
    file_id = different["id"] if different else None
    already = 0
    if session_uri:
        try:
            google_url(session_uri)
            progress = received_bytes(session_uri, total)
        except SystemExit:
            progress = None
        if progress is None:
            session_uri = None
            drop_session(key)
        elif progress >= total:
            drop_session(key)
            eprint(f"Finished earlier, skipped: {path.name}")
            return "skipped"
        else:
            already = progress
            eprint(f"Continuing {path.name} at {human(already)}")

    if session_uri is None:
        session_uri = start_session(auth, path, parent_id, file_id)
        save_session(key, session_uri)

    try:
        finished = stream_file(session_uri, path, total, already)
    except SessionExpired:
        drop_session(key)
        eprint("Google expired the upload session. Starting it again.")
        session_uri = start_session(auth, path, parent_id, file_id)
        save_session(key, session_uri)
        finished = stream_file(session_uri, path, total, 0)
    drop_session(key)
    if verify:
        verify_remote(auth, finished.get("id", ""), path, total)
    else:
        eprint(f"Uploaded {path.name} without the MD5 check.")
    return "uploaded"


def iter_local_files(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [name for name in dirnames if name != ".DS_Store" and not name.startswith("._")]
        for name in filenames:
            if name == ".DS_Store" or name.startswith("._") or name.endswith(".zip.partial"):
                continue
            yield Path(dirpath) / name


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
    try:
        tty.setraw(fd)
        char = sys.stdin.read(1)
        if char != "\x1b":
            return char
        ready, _, _ = select.select([sys.stdin], [], [], 0.05)
        if not ready:
            return "ESC"
        follow = sys.stdin.read(1)
        if follow != "[":
            return "ESC"
        arrow = sys.stdin.read(1)
        return {"A": "UP", "B": "DOWN", "C": "RIGHT", "D": "LEFT"}.get(arrow, "ESC")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def draw_picker(title: str, rows: list[str], index: int, search: str, help_line: str) -> None:
    eprint("\033[2J\033[H", end="")
    eprint(title)
    eprint(f"Search: {search}" if search else "Search: (type to filter)")
    eprint("")
    if not rows:
        eprint("  (nothing here)")
    window = 16
    start = max(0, index - 4)
    start = min(start, max(0, len(rows) - window))
    for offset, row in enumerate(rows[start : start + window], start=start):
        mark = ">" if offset == index else " "
        eprint(f" {mark} {row}")
    eprint("")
    eprint(help_line)


def choose_row(title: str, rows: list[str]) -> int | None:
    """Return the chosen index, or None if the user pressed Escape."""
    if not rows:
        return None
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
            return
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
                    }
                )
                eprint("\033[2J\033[H", end="")
                eprint(f"Uploads will go to {drive['name']} / {folder_path or '(top of the shared drive)'}")
                return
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
    run_picker(Auth())


def command_put(args) -> None:
    auth = Auth()
    dest = saved_destination()
    path = Path(args.path).expanduser()
    confirm_upload(dest, f"File: {path} ({human(path.stat().st_size) if path.is_file() else 'missing'})", args.yes)
    upload_one(auth, path, dest["folder_id"], args.dry_run, verify=not args.no_verify)


def command_sync(args) -> None:
    auth = Auth()
    dest = saved_destination()
    root = Path(args.path).expanduser()
    if not root.is_dir():
        raise SystemExit(f"Not a folder: {root}")
    files = list(iter_local_files(root))
    confirm_upload(dest, f"Folder: {root} ({len(files)} files)", args.yes or args.dry_run)
    folder_ids = {Path("."): dest["folder_id"]}
    uploaded = skipped = 0
    for path in files:
        relative = path.relative_to(root)
        if args.dry_run:
            eprint(f"Would upload {relative} ({human(path.stat().st_size)})")
            continue
        relative_parent = path.parent.relative_to(root)
        cursor = Path(".")
        parent_id = dest["folder_id"]
        for part in relative_parent.parts:
            cursor = cursor / part
            if cursor not in folder_ids:
                folder_ids[cursor] = ensure_folder(auth, parent_id, part)
            parent_id = folder_ids[cursor]
        result = upload_one(auth, path, parent_id, False, verify=not args.no_verify)
        if result == "uploaded":
            uploaded += 1
        else:
            skipped += 1
    if args.dry_run:
        eprint("Dry run only. Nothing was uploaded, and nothing on Drive was deleted.")
    else:
        eprint(f"Done. Uploaded {uploaded}, skipped {skipped}. Files already on Drive were left in place.")


def command_selftest(_args) -> None:
    assert q_escape("A's") == "A\\'s"
    assert scrub("upload_id=abc.def&x=1") == "upload_id=REDACTED&x=1"
    try:
        google_url("http://googleapis.com/x")
        raise SystemExit("http should have been refused")
    except SystemExit as exc:
        assert "Refusing" in str(exc)
    try:
        google_url("https://evil.example/upload")
        raise SystemExit("foreign host should have been refused")
    except SystemExit as exc:
        assert "Refusing" in str(exc)
    google_url("https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable")
    verifier, challenge = pkce_pair()
    check = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    assert check == challenge

    sample = Path("/tmp/drive-tunnel-selftest.bin")
    sample.write_bytes(b"abcdefghijklmnopqrstuvwxyz")

    class Handler(BaseHTTPRequestHandler):
        received = b""

        def do_PUT(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length)
            content_range = self.headers.get("Content-Range", "")
            if content_range.startswith("bytes */"):
                self.send_response(308)
                if Handler.received:
                    self.send_header("Range", f"bytes=0-{len(Handler.received) - 1}")
                self.end_headers()
                return
            start = int(content_range.split(" ")[1].split("-")[0])
            if start != len(Handler.received):
                self.send_response(308)
                self.send_header("Range", f"bytes=0-{len(Handler.received) - 1}" if Handler.received else "bytes=0--1")
                self.end_headers()
                return
            Handler.received += body
            if len(Handler.received) >= 26:
                raw = json.dumps({"id": "ok", "name": sample.name}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            self.send_response(308)
            self.send_header("Range", f"bytes=0-{len(Handler.received) - 1}")
            self.end_headers()

        def log_message(self, fmt, *log_args):
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    import threading

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    uri = f"http://127.0.0.1:{server.server_address[1]}/session"
    global CHUNK
    # The selftest talks to localhost, not Google. Bypass the host check only here.
    original = google_url.__globals__["google_url"]

    def allow_local(url: str) -> str:
        if url.startswith("http://127.0.0.1:"):
            return url
        return original(url)

    google_url.__globals__["google_url"] = allow_local
    CHUNK = 10
    try:
        finished = stream_file(uri, sample, 26, 0)
    finally:
        CHUNK = 32 * 1024 * 1024
        google_url.__globals__["google_url"] = original
        server.shutdown()
    if Handler.received != sample.read_bytes() or finished.get("id") != "ok":
        raise SystemExit("selftest failed: streamed bytes did not match")
    sample.unlink()
    print("selftest ok")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Stream files from an SSD straight into one chosen Google Drive shared-drive folder."
    )
    sub = parser.add_subparsers(dest="command", required=True)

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
    sync.set_defaults(func=command_sync)

    test = sub.add_parser("selftest", help="Check the uploader locally, with no Google account")
    test.set_defaults(func=command_selftest)
    return parser


def main() -> None:
    args = build_parser().parse_args()
    try:
        args.func(args)
    except KeyboardInterrupt:
        raise SystemExit("\nStopped. Run the same command again to continue the file.")


if __name__ == "__main__":
    main()
