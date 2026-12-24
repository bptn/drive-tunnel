"""A small Google Drive on this computer, for the tests. It starts when it is imported."""

import hashlib
import json
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FOLDER = "application/vnd.google-apps.folder"
files, sessions, lock = {}, {}, threading.Lock()
lists = {}  # each computer's own file, kept apart from the uploads
faults = {"drop": 3, "rate": 2, "partial": 2}
n = [0]
def new_id():
    n[0] += 1; return f"id{n[0]}"

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def reply(self, code, obj=None, headers={}):
        body = b"" if obj is None else json.dumps(obj).encode()
        self.send_response(code)
        for k, v in headers.items(): self.send_header(k, v)
        self.send_header("Content-Length", str(len(body))); self.end_headers(); self.wfile.write(body)
    def meta(self, i):
        f = files[i]
        return {"id": i, "name": f["name"], "mimeType": f["mime"], "size": str(len(f["data"])), "md5Checksum": hashlib.md5(f["data"]).hexdigest()}
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); q = urllib.parse.parse_qs(u.query)
        if u.path == "/drive/v3/drives":
            return self.reply(200, {"drives": [{"id": "team", "name": "Team drive"}]})
        i = u.path.rsplit("/", 1)[-1]
        if "appProperties has" in q.get("q", [""])[0]:
            with lock:
                return self.reply(200, {"files": [{"id": k, "appProperties": f["appProperties"], "size": str(len(json.dumps(f["body"]))),
                    "md5Checksum": hashlib.md5(json.dumps(f["body"]).encode()).hexdigest()} for k, f in lists.items()]})
        if i in lists:
            return self.reply(200, lists[i]["body"] if "alt" in q else {"id": i})
        if u.path == "/drive/v3/files":
            parent = re.search(r"'([^']+)' in parents", q["q"][0]).group(1)
            only = "mimeType =" in q["q"][0]
            with lock:
                m = re.search(r"name = '((?:[^'\\]|\\.)*)'", q["q"][0])
                name = m and m.group(1).replace("\\'", "'")
                return self.reply(200, {"files": [self.meta(i) for i, f in files.items() if f["parent"] == parent and (not only or f["mime"] == FOLDER) and (name is None or f["name"] == name)]})
        with lock: return self.reply(200, self.meta(u.path.rsplit("/", 1)[-1]))
    def do_PATCH(self): self.do_POST(patch=True)
    def do_POST(self, patch=False):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        u = urllib.parse.urlparse(self.path)
        with lock:
            if "appProperties" in body:
                i = new_id(); lists[i] = {"appProperties": body["appProperties"], "body": {}}
                return self.reply(200, {"id": i})
            if u.path.rsplit("/", 1)[-1] in lists:
                lists[u.path.rsplit("/", 1)[-1]]["body"] = body
                return self.reply(200, {})
            if faults["rate"]:
                faults["rate"] -= 1
                return self.reply(403, {"error": {"message": "User rate limit exceeded.", "errors": [{"reason": "userRateLimitExceeded"}]}})
            if u.path.startswith("/upload"):
                sid = new_id()
                sessions[sid] = {"data": bytearray(), "total": int(self.headers["X-Upload-Content-Length"]), "name": body["name"],
                                 "parent": body.get("parents", [None])[0], "file": u.path.rsplit("/", 1)[-1] if patch else None}
                return self.reply(200, headers={"Location": f"{base}/s/{sid}"})
            i = new_id(); files[i] = {"name": body["name"], "parent": body["parents"][0], "mime": FOLDER, "data": b""}
            return self.reply(200, {"id": i})
    def do_PUT(self):
        s = sessions[self.path.rsplit("/", 1)[-1]]
        length = int(self.headers.get("Content-Length", 0)); rng = self.headers.get("Content-Range", "")
        if rng and not rng.startswith("bytes */"):
            assert int(rng.split()[1].split("-")[0]) == len(s["data"]), (rng, len(s["data"]))
            with lock:
                kind = next((k for k in ("drop", "partial") if faults[k] and length > 1000), None)
                if kind: faults[kind] -= 1
            if kind == "drop":
                s["data"] += self.rfile.read(length // 2); self.close_connection = True; return
            chunk = self.rfile.read(length)
            s["data"] += chunk[:length // 2] if kind == "partial" else chunk
        if len(s["data"]) == s["total"] and (s["total"] or not rng):
            with lock:
                if "done" not in s:
                    s["done"] = s["file"] or new_id()
                    parent = s["parent"] or files[s["done"]]["parent"]
                    files[s["done"]] = {"name": s["name"], "parent": parent, "mime": "application/octet-stream", "data": bytes(s["data"])}
            return self.reply(200, {"id": s["done"]})
        self.reply(308, headers={"Range": f"bytes=0-{len(s['data'])-1}"} if s["data"] else {})

class S(ThreadingHTTPServer):
    def handle_error(self, *a): pass
server = S(("127.0.0.1", 0), H); threading.Thread(target=server.serve_forever, daemon=True).start()
base = f"http://127.0.0.1:{server.server_address[1]}"
