"""End to end against a fake Drive on this computer. No Google account or network.

Takes a few minutes and needs macOS or Linux (it drives the screen through a terminal):

    no_proxy='*' python3 tests/end_to_end.py
"""

import sys, os, json, re, hashlib, threading, tempfile, time, pty, urllib.parse
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.dont_write_bytecode = True
import drive_tunnel as d

FOLDER = d.FOLDER_MIME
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
orig = d.google_url
d.google_url = lambda u: u if u.startswith(base) else orig(u)
d.API, d.UPLOAD = base + "/drive/v3", base + "/upload/drive/v3/files"
d.backoff = lambda a: time.sleep(0.05)
_scratch = tempfile.TemporaryDirectory(prefix="drive-tunnel-test-")  # removed on exit, pass or fail
tmp = Path(_scratch.name).resolve()
os.environ.pop("NO_COLOR", None)  # the colors are checked below
d.APP_DIR = tmp / "app"; d.organize.UNDO_DIR = d.APP_DIR / "organize-undo"; d.CONFIG_PATH, d.TOKEN_PATH, d.SESSION_PATH = (d.APP_DIR / x for x in ("config.json", "token.json", "sessions.json"))
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True})
d.save_json(d.TOKEN_PATH, {"refresh_token": "r", "access_token": "a", "expiry": time.time() + 9999})
auth = d.Auth()

root = tmp / "src"; (root / "a/b").mkdir(parents=True)
for i in range(20): (root / "a" / f"f{i}.bin").write_bytes(os.urandom(200_000 + i))
(root / "a/b/big.bin").write_bytes(os.urandom(30_000_001)); (root / "empty.txt").write_bytes(b""); (root / "a/.DS_Store").write_bytes(b"x")

def check():
    def walk(pid, prefix):
        for f in list(files.values()) and [(i, f) for i, f in files.items() if f["parent"] == pid]:
            i, f = f
            if f["mime"] == FOLDER: yield from walk(i, prefix + f["name"] + "/")
            else: yield prefix + f["name"], f["data"]
    got = list(walk("root", ""))
    want = {str(p.relative_to(root)): p.read_bytes() for p in d.iter_local_files(root)}
    assert len(got) == len(want) and dict(got) == want, (len(got), len(want))

d.sync_tree(auth, root, list(d.iter_local_files(root)), "root", 4, True); check(); print("SYNC with faults OK", faults)
d.sync_tree(auth, root, list(d.iter_local_files(root)), "root", 4, True); check(); print("RERUN skips OK")

# changed file is replaced in place; resume from a half-sent saved session
big = root / "a/b/big.bin"; big.write_bytes(os.urandom(31_000_000))
parent = next(i for i, f in files.items() if f["name"] == "b")
old = next(i for i, f in files.items() if f["name"] == "big.bin")
uri = d.start_session(auth, big, parent, old); d.save_session(d.session_key(big, parent, old), uri)
sessions[uri.rsplit("/", 1)[-1]]["data"] += big.read_bytes()[:12_345_678]
try: d.upload_one(auth, big, parent, False, True); raise AssertionError("replaced without asking")
except d.Clash: pass
assert d.upload_one(auth, big, parent, False, True, conflict="replace") == "uploaded"; check(); print("RESUME + replace only when asked OK")
assert d.load_sessions() == {}

# picker in a real terminal: arrows, open a leaf folder, press u
pid, fd = pty.fork()
if pid == 0:
    d.run_picker(auth); print("SAVED", d.saved_destination()["folder_path"]); sys.stdout.flush(); os._exit(0)
out = b""
def drain(t=0.5):
    import select
    global out
    end = time.time() + t
    while time.time() < end:
        if select.select([fd], [], [], 0.05)[0]:
            try: out += os.read(fd, 65536)
            except OSError: return
for key in [b"\r", b"\r", b"\x1b[B", b"\x1b[A", b"\r", b"u"]:
    drain(); os.write(fd, key)
drain(1.5); os.waitpid(pid, 0)
print(out.decode(errors="replace").split("\x1b[2J\x1b[H")[-1].strip())


# full screen view driven through a real terminal
drop = tmp / "My Folder"; drop.mkdir(); (drop / "x y.bin").write_bytes(os.urandom(5000))
one = tmp / "solo file.bin"; one.write_bytes(os.urandom(4000))
d.keep_awake = lambda: None
d.auto_theme = lambda: "midnight"
os.environ.pop("COLORTERM", None)  # use a predictable palette for the checks below
_call = d.Auth.call
d.Auth.call = lambda self, url, *a, **k: (200, {}, b'{"user":{"emailAddress":"t@example.com"}}') if "/about" in url else _call(self, url, *a, **k)
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True})
import select
def session(steps):
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(LINES="30", COLUMNS="100")
        d.command_start(None); os._exit(0)
    out = b""
    for key in steps + [None]:
        end = time.time() + 0.8
        while time.time() < end:
            if select.select([fd], [], [], 0.05)[0]:
                try: out += os.read(fd, 65536)
                except OSError: break
        if key is not None:
            try: os.write(fd, key)
            except OSError: print("EXITED EARLY before", key, out.decode(errors="replace")[-1500:]); raise
    limit = time.time() + 30
    while True:  # keep reading, so a chatty screen cannot block the child
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
        if time.time() > limit:
            os.kill(pid, 9)
            raise AssertionError(f"window did not close after {steps}:\n" + out.decode(errors="replace")[-1500:])
        if select.select([fd], [], [], 0.05)[0]:
            try: out += os.read(fd, 65536)
            except OSError: time.sleep(0.05)
    assert status == 0, out.decode(errors="replace")[-2000:]
    os.close(fd)
    return out.decode(errors="replace")
paste = lambda p: b"\x1b[200~" + str(p).replace(" ", "\\ ").encode() + b" \x1b[201~"
# No folder is saved yet, so this opens on step 3. Enter inside a folder would choose it.
# Right opens the next folder: My Drive, then a, then b. Drop, cancel, drop both, confirm.
out = session([b"\r", b"\x1b[C", b"\x1b[C", paste(one), b"n", paste(drop) + b"", paste(one), b"y", b"", b"", b"q"])
b_id = next(i for i, f in files.items() if f["name"] == "b" and f["mime"] == FOLDER)
names = lambda pid: sorted(f["name"] for f in files.values() if f["parent"] == pid)
assert "solo file.bin" in names(b_id) and "My Folder" in names(b_id), names(b_id)
assert d.load_config()["destination"]["folder_path"] == "a/b"
assert "belong to you, not a team" in out
print("VIEW upload to My Drive OK", names(b_id))
# the shared drive is the second choice, and says nothing about ownership
saved = d.load_config()
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True})
(tmp / "for team.bin").write_bytes(b"team")
out = session([b"\x1b[B", b"\r", paste(tmp / "for team.bin"), b"y", b"", b"", b"q"])
assert "for team.bin" in names("team") and "for team.bin" not in names("root") and "belong to you, not a team" not in out
print("VIEW upload to shared drive OK")
d.save_json(d.CONFIG_PATH, saved)
# reopens in the same folder, takes an unbracketed drop, Left goes up
(tmp / "plain.bin").write_bytes(b"123")
out = session([b"\t", str(tmp / "plain.bin").encode(), b"y", b" ", b"\x1b[D", b"\x1b", b"q"])
assert "plain.bin" in names(b_id); print("VIEW reopen OK")
print(out.split("\x1b[H\x1b[2J")[-1])

# u -> drop screen -> quoted unbracketed drop (as VS Code sends it) -> y
(tmp / "vs code.zip").write_bytes(b"zipzip")
out = session([b"\t", b"u", ("'%s'" % (tmp / "vs code.zip")).encode(), b"y", b"", b"", b"q"])
assert "DRAG FILES" in out and "vs code.zip" in names(b_id); print("READY screen OK")
# dest picker: u goes straight to the drop screen
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True})
(tmp / "after dest.bin").write_bytes(b"abc")
import argparse
_start = d.command_start
pid, fd = pty.fork()
if pid == 0:
    os.environ.update(LINES="30", COLUMNS="100")
    d.command_dest(argparse.Namespace(show=None)); os._exit(0)
out = b""
for key in [b"\r", b"\r", b"\r", b"u", paste(tmp / "after dest.bin"), b"y", b"", b"", b"q", None]:
    end = time.time() + 0.8
    while time.time() < end:
        if select.select([fd], [], [], 0.05)[0]:
            try: out += os.read(fd, 65536)
            except OSError: break
    if key: os.write(fd, key)
assert os.waitpid(pid, 0)[1] == 0 and b"DRAG FILES" in out and "after dest.bin" in names(b_id); print("DEST to drop OK")

# review fixes
def fresh(name, data):
    p = tmp / name; p.write_bytes(data); return p
assert d.upload_one(auth, fresh("zero.bin", b""), b_id, False, True) == "uploaded"; print("FIX1 empty file OK")

p2 = fresh("resume.bin", os.urandom(50_000))
d.save_session(d.session_key(p2, b_id), d.start_session(auth, p2, b_id, None))
real, fails = d.query_session, [2]
def flaky(*a):
    if fails[0]: fails[0] -= 1; raise OSError("Google returned 429")
    return real(*a)
d.query_session = flaky
assert d.upload_one(auth, p2, b_id, False, True) == "uploaded" and not fails[0]; d.query_session = real; print("FIX2 retry OK")

stream = d.stream_file
for change, ok in ((False, True), (True, False)):
    p3 = fresh(f"touched{change}.bin", os.urandom(9000))
    def touch(*a, **k):
        r = stream(*a, **k)
        if change: p3.write_bytes(os.urandom(9000))
        os.utime(p3, ns=(1, 1)); return r
    d.stream_file = touch
    try:
        got = d.upload_one(auth, p3, b_id, False, True); print("case", change, got, flush=True); assert got == "uploaded" and ok
    except SystemExit as e: assert not ok and "may not match" in str(e), e
d.stream_file = stream; print("FIX3 changed file OK")

kb = d.Keyboard(os.open(os.devnull, os.O_RDONLY)); kb.pending = [("key", "y"), ("drop", "/x")]
kb.discard_keys(); assert kb.pending == [("drop", "/x")]
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True})
(tmp / "early.bin").write_bytes(b"early")
out = session([paste(tmp / "early.bin") + b"y", b"n", b"q"]) if False else None
one_read = paste(tmp / "early.bin") + b"y"
pid, fd = pty.fork()
if pid == 0:
    d.command_start(None); os._exit(0)
for key in [b"\r", one_read, b"n", b"q", None]:
    end = time.time() + 0.8
    while time.time() < end:
        if select.select([fd], [], [], 0.05)[0]:
            try: os.read(fd, 65536)
            except OSError: break
    if key: os.write(fd, key)
assert os.waitpid(pid, 0)[1] == 0 and not any(f["name"] == "early.bin" for f in files.values()); print("FIX4 early y ignored OK")

class Keys:
    def __init__(self, *v): self.v = list(v)
    def next(self): return "key", self.v.pop(0)
    next_action = next
    def wait(self, s): return True
_screen = d.screen; d.screen = lambda lines: None
for status, depth in ((404, 0), (500, 2)):
    br = d.Browser(auth, "t", Keys("q", "q"), d.Uploads(auth))
    br.stack = [{"id": "root", "name": "M"}, {"id": "gone", "name": "g"}]
    real_rows = br.rows
    def rows(br=br, status=status, real_rows=real_rows):
        if br.stack: raise d.GoogleError(status, b"{}")
        return real_rows()
    br.rows = rows; br.draw = lambda r: None
    br.run()
    assert len(br.stack) == depth, (status, br.stack)
print("FIX5 keeps place OK"); d.screen = _screen

# every way a terminal might deliver a drop
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True, "destination": {"drive_id": "root", "drive_name": "My Drive", "folder_id": b_id, "folder_path": "a/b", "stack": [{"id": "root", "name": "My Drive"}, {"id": b_id, "name": "b"}]}})
def view(chunks, gap):
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update(LINES="30", COLUMNS="100")
        d.command_start(None); os._exit(0)
    seen = b""
    def drain(t):
        nonlocal seen
        end = time.time() + t
        while time.time() < end:
            if select.select([fd], [], [], 0.02)[0]:
                try: seen += os.read(fd, 65536)
                except OSError: return
    drain(1)
    for c, g in chunks:
        try: os.write(fd, c)
        except OSError: print("EXITED", repr(c), seen.decode(errors="replace")[-1200:], flush=True); raise
        drain(g)
    drain(1); os.write(fd, b"y"); drain(2.5); os.write(fd, b"q"); drain(.8)
    assert os.waitpid(pid, 0)[1] == 0
def q(p): return str(p).replace(" ", "\\ ")
cases = {
  "keybykey": lambda s: [(bytes([c]), .01) for c in s.encode()],
  "split": lambda s: [(s[:9].encode(), .15), (s[9:].encode(), .1)],
  "leadingspace": lambda s: [((" " + s).encode(), .1)],
  "fileurl": None,
}
for how, make in cases.items():
    for on_list in (False, True):
        if on_list and how in ("leadingspace", "fileurl"): continue
        f = tmp / f"q quit {how} {on_list}.bin"; f.write_bytes(os.urandom(100 + len(files)))
        data = [("file://" + urllib.parse.quote(str(f))).encode()] if how == "fileurl" else None
        chunks = [(data[0], .1)] if data else make(q(f) + " ")
        view([(b"\t", .4)] + ([] if on_list else [(b"u", .5)]) + chunks, 0)
        ok = f.name in names(b_id) and not any(x["mime"] == FOLDER and x["name"] == tmp.name for x in files.values()); print("DRAG", how, "on list" if on_list else "on drop screen", "OK" if ok else "FAIL", flush=True); assert ok

# the queue itself
for p_ in (d.APP_DIR / "queue.json", d.APP_DIR / "usage.json"): p_.unlink(missing_ok=True)
def settle(u, cond, t=30):
    end = time.time() + t
    while time.time() < end:
        if cond(): return True
        time.sleep(.05)
    raise AssertionError([(i["status"], i["detail"]) for i in u.items])
def mk(n, size):
    p_ = tmp / n; p_.write_bytes(os.urandom(size)); return p_
u = d.Uploads(auth); d.SINK = u; u.thread.start()
a, b_, c = mk("qa.bin", 3000), mk("qb.bin", 3001), mk("qc.bin", 3002)
fold = tmp / "qfold"; fold.mkdir(); (fold / "in.bin").write_bytes(os.urandom(777))
assert u.add([a, b_, fold, tmp / "qa.bin"], b_id, "M / a / b") == 3
settle(u, lambda: [i["status"] for i in u.items] == ["done"] * 3); assert {"qa.bin", "qb.bin", "qfold"} <= set(names(b_id)); print("QUEUE in order OK")
assert d.sent_last_day() >= 6778; print("QUEUE usage counted", d.sent_last_day())
# missing file fails, the next one still goes, retry works
gone = mk("gone.bin", 100); data = gone.read_bytes()
with u.lock:
    u.add([gone, c], b_id, "x"); gone.unlink()
settle(u, lambda: [i["status"] for i in u.items[3:]] == ["failed", "done"]); gone.write_bytes(data); u.retry(u.items[3])
settle(u, lambda: u.items[3]["status"] == "done"); print("QUEUE failure and retry OK")
u.clear_done(); assert u.items == []
# pause mid-upload keeps the place; persisted; resumes
big = mk("qbig.bin", 40_000_003); send = d.send_rest; gate = threading.Event()
def slow(uri, path, start, total, hasher, progress):
    class P:
        def set(self, *x): progress.set(*x); time.sleep(.15)
    return send(uri, path, start, total, hasher, P())
d.send_rest = slow
u.add([big], b_id, "x"); settle(u, lambda: u.current); time.sleep(.4); u.toggle(u.current)
settle(u, lambda: u.current is None); assert u.items[0]["status"] == "paused", u.items; u.close()
u2 = d.Uploads(auth); assert u2.paused and u2.items[0]["status"] == "paused"
d.send_rest = send; d.STOP.clear(); d.SINK = u2; u2.thread.start(); time.sleep(.5); assert u2.items[0]["status"] == "paused"
u2.toggle(u2.items[0]); settle(u2, lambda: u2.items[0]["status"] == "done"); assert "qbig.bin" in names(b_id); print("QUEUE pause, restart, resume OK")
# removing the running item stops it and moves on
u2.clear_done(); d.send_rest = slow; r1, r2 = mk("qr1.bin", 40_000_011), mk("qr2.bin", 500)
u2.add([r1, r2], b_id, "x"); settle(u2, lambda: u2.current); time.sleep(.4); u2.remove(u2.current)
settle(u2, lambda: [i["status"] for i in u2.items] == ["done"]); d.send_rest = send; assert "qr1.bin" not in names(b_id) and "qr2.bin" in names(b_id); print("QUEUE remove OK")
# daily limit holds the queue
u2.clear_done(); limit = d.DAILY_LIMIT; d.DAILY_LIMIT = d.sent_last_day() + 50
u2.add([mk("qlimit.bin", 5000)], b_id, "x"); settle(u2, lambda: u2.holding); assert u2.items[0]["status"] == "waiting"
d.DAILY_LIMIT = limit; u2.wake.set(); settle(u2, lambda: u2.items[0]["status"] == "done"); print("QUEUE daily limit OK"); u2.close(); d.SINK = None; d.STOP.clear()
# one window only
h = d.only_window()
try: d.only_window(); raise AssertionError("second window allowed")
except SystemExit: print("QUEUE single window OK")
h.close()
# in the real view: add while another is uploading, open the queue screen, quit
(d.APP_DIR / "queue.json").unlink()
one, two = mk("view1.bin", 30_000_001), mk("view2.bin", 900)
out = session([b"\t", b"u", paste(one), b"y", paste(two), b"y", b"\t", b"", b"", b"", b"\x1b", b"q"])
assert "view1.bin" in names(b_id) and "view2.bin" in names(b_id) and "add files" in out and "fix/retry" in out; print("QUEUE in the view OK")

# several files at once, and the new keys
d.save_json(d.APP_DIR / "queue.json", [])
many = [mk(f"multi {i}.bin", 100 + i) for i in range(3)]
assert d.dropped_paths(" ".join(q(p) for p in many) + " ") == many
assert d.dropped_paths("\n".join(map(str, many))) == many
assert d.dropped_paths(" ".join(f"'{p}'" for p in many)) == many
out = session([b"\t", b"u", b"\x1b[200~" + " ".join(q(p) for p in many).encode() + b"\x1b[201~", b"y", b"", b"q"])
assert all(p.name in names(b_id) for p in many); print("MULTI drop OK")
picked = [mk("picked1.bin", 201), mk("picked2.bin", 202)]
d.choose_in_finder = lambda: picked
d.sys.platform, real_platform = "darwin", d.sys.platform  # the Finder window is replaced anyway
d.save_json(d.APP_DIR / "queue.json", [])
out = session([b"\t", b"u", b"o", b"y", b"", b"q"])
assert all(p.name in names(b_id) for p in picked); print("MULTI Finder pick OK (window itself replaced)")
d.sys.platform = real_platform
def item(i, st): return {"id": i, "path": str(many[0]), "folder_id": b_id, "location": "x", "size": 1, "status": st, "detail": ""}
for key in (b"x", b"\x7f", b"\x1b[3~"):
    d.save_json(d.APP_DIR / "queue.json", [item("1", "failed"), item("2", "done")])
    session([b"\t\t", key, b"q"]); assert [i["id"] for i in d.load_json(d.APP_DIR / "queue.json", [])] == ["2"], key
d.save_json(d.APP_DIR / "queue.json", [item("1", "failed"), item("2", "done")])
session([b"\t\t", b"/", b"c", b"\r", b"q"]); assert [i["id"] for i in d.load_json(d.APP_DIR / "queue.json", [])] == ["1"]
print("KEYS x, Delete, /clear, Tab OK")

# per-item pause, order, and the keys
(d.APP_DIR / "queue.json").unlink(missing_ok=True); d.STOP.clear()
u = d.Uploads(auth); d.SINK = u; d.send_rest = slow; u.thread.start()
first, second, third = mk("p1.bin", 40_000_021), mk("p2.bin", 700), mk("p3.bin", 701)
u.add([first, second, third], b_id, "x"); settle(u, lambda: u.current); time.sleep(.4)
u.toggle(u.items[0]); settle(u, lambda: [i["status"] for i in u.items] == ["paused", "done", "done"]); print("ITEM pause lets the next ones run OK", u.items[0]["detail"] or "")
assert "p1.bin" not in names(b_id); d.send_rest = send; u.toggle(u.items[0]); settle(u, lambda: u.items[0]["status"] == "done"); assert "p1.bin" in names(b_id); print("ITEM resume OK")
u.close(); d.SINK = None; d.STOP.clear()
def state(): return [(i["id"], i["status"]) for i in d.load_json(d.APP_DIR / "queue.json", [])]
def three(): d.save_json(d.APP_DIR / "queue.json", [dict(item(n, "paused")) for n in "123"])
for down, up in ((b"]", b"["), (b"\x1b[1;2B", b"\x1b[1;2A")):
    # Everything is paused, so the window opens on UPLOADS.
    three(); session([down, down, b"q"]); assert [i for i, _ in state()] == ["2", "3", "1"], state()
    three(); session([b"\x1b[B", b"\x1b[B", up, b"q"]); assert [i for i, _ in state()] == ["1", "3", "2"], state()
print("ITEM reorder OK")
d.save_json(d.APP_DIR / "queue.json", [item(n, "done") for n in "12"] + [item("3", "failed")])
session([b"\t\t", b" ", b"/", b"p", b"\r", b"q"]); assert len(state()) == 3; print("ITEM space and /pause-all leave finished alone OK")
d.save_json(d.APP_DIR / "queue.json", [item("1", "done")])
# Letters in the middle of one burst are not keys. The last letter opens the filter, so Esc closes it before quit.
session([b"\t\t", b"some x c text", b"\x1b", b"q"]); assert len(state()) == 1; print("ITEM pasted text does not act as keys OK")

# switching accounts
def ids(): return d.load_json(d.APP_DIR / "queue.json", [])
d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True, "destination": {"folder_id": "f", "drive_name": "M"}})
d.save_json(d.APP_DIR / "usage.json", {str(int(time.time()//60)): 5000})
d.save_json(d.APP_DIR / "queue.json", [item("1", "paused")])
d.SENT["pending"] = 0
d.use_account("a@example.com")
assert ids() and d.load_config()["destination"] and d.sent_last_day() == 5000; print("ACCT first record keeps work and count OK")
d.use_account("a@example.com"); assert ids(); 
d.use_account("b@example.com")
assert not ids() and "destination" not in d.load_config() and d.sent_last_day() == 0; print("ACCT other person starts clean OK")
d.use_account("a@example.com"); assert d.sent_last_day() == 5000; print("ACCT count returns with its account OK")
d.save_json(d.APP_DIR / "queue.json", [item("1", "paused")]); d.save_json(d.SESSION_PATH, {"k": "v"})
d.save_json(d.CONFIG_PATH, dict(d.load_config(), destination={"folder_id": "f"}))
d.post_form = lambda *a: (200, {}, b"")
h = d.only_window()
try: d.command_logout(None); raise AssertionError("logout while open")
except SystemExit: assert ids()
h.close(); d.command_logout(None)
assert not ids() and not d.TOKEN_PATH.exists() and not d.SESSION_PATH.exists() and "destination" not in d.load_config(); print("ACCT logout clears, refused while open OK")

# a name that is taken: ask, then copy or replace from the screen
def answer(*keys):
    # The logout test above signed out; sign back in.
    d.save_json(d.TOKEN_PATH, {"refresh_token": "r", "access_token": "a", "expiry": time.time() + 9999})
    d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True, "destination": {
        "drive_id": "root", "drive_name": "My Drive", "folder_id": b_id, "folder_path": "a/b",
        "stack": [{"id": "root", "name": "My Drive"}, {"id": b_id, "name": "b"}]}})
    (d.APP_DIR / "queue.json").unlink(missing_ok=True); lists.clear()
    local = fresh("taken.bin", os.urandom(1234))
    for i in [i for i, f in files.items() if f["name"].startswith("taken") and f["parent"] == b_id]: del files[i]
    files["clash"] = {"name": "taken.bin", "parent": b_id, "mime": "application/octet-stream", "data": b"someone else"}
    out = session([b"\t", b"u", paste(local), b"y", b"", b"", *keys, b"", b"", b"q"])
    return local, out
local, out = answer()
theme = d.themes.THEMES["midnight"]
def shows_state(out, role, text):
    return any(d.themes.style("|", role, bg, theme, False).split("|")[0] + text in out for bg in ("bg", "surfaceHover", "attentionBg"))
assert files["clash"]["data"] == b"someone else" and shows_state(out, "attention", "Needs attention"); print("CLASH nothing replaced, needs attention OK")
local, out = answer(b"r", b"1")
assert files["clash"]["data"] == b"someone else" and any(f["name"] == "taken (2).bin" and f["data"] == local.read_bytes() for f in files.values()) and shows_state(out, "verified", "done"); print("CLASH copy OK")
assert 'saved in Drive as "taken (2).bin"' in out; print("CLASH copy name shown OK")
local, out = answer(b"r", b"2", b"2", b"2", b"n", b"3")
assert files["clash"]["data"] == b"someone else"; print("CLASH 2 alone never replaces OK")
local, out = answer(b"R", b"2", b"Y")
assert files["clash"]["data"] == local.read_bytes(); print("CLASH replace when confirmed OK")
# same name and size, different contents: not skipped
same = b"z" * 1234
def twin():
    d.save_json(d.APP_DIR / "queue.json", [])
    files["twin"] = {"name": "twin.bin", "parent": b_id, "mime": "application/octet-stream", "data": same}
    return session([b"\t", b"u", paste(fresh("twin.bin", bytes(reversed(range(256))) * 4 + b"q" * 210)), b"y", b"", b"", b"q"])
out = twin()
assert files["twin"]["data"] == same and "Needs attention" in out and "1 to review" in out; print("SAME SIZE different contents is asked about OK")
# On Google Drive, letters after / are only text, so u does not open the drop screen and q does not quit.
d.save_json(d.APP_DIR / "queue.json", [])
out = session([b"\t", b"/", b"u", b"q", b"\x1b", b"q"])
assert "/uq" in out and "DRAG FILES" not in out.split("/uq")[0]; print("SEARCH with u and q OK")
local, out = answer(b"r", b"3")
assert files["clash"]["data"] == b"someone else" and "taken (2).bin" not in names(b_id); print("CLASH leave it OK")
# a second computer, signed in to the same account, shows what the first one uploaded and what it sent
def sign_in_on(computer):
    d.APP_DIR = tmp / computer; d.CONFIG_PATH, d.TOKEN_PATH, d.SESSION_PATH = (d.APP_DIR / x for x in ("config.json", "token.json", "sessions.json"))
    if not d.CONFIG_PATH.exists():
        d.save_json(d.TOKEN_PATH, {"refresh_token": "r", "access_token": "a", "expiry": time.time() + 9999})
        d.save_json(d.CONFIG_PATH, {"client_id": "x", "client_secret": "y", "share_list": True, "destination": {
            "drive_id": "root", "drive_name": "My Drive", "folder_id": b_id, "folder_path": "a/b",
            "stack": [{"id": "root", "name": "My Drive"}, {"id": b_id, "name": "b"}]}})
    d.computer_name = lambda: computer
lists.clear()
sign_in_on("Laptop"); session([b"\t", b"u", paste(fresh("both.bin", os.urandom(4321))), b"y", b"", b"", b"q"])
assert "both.bin" in names(b_id)
sign_in_on("Mini"); d.forget_work(); d.remember_destination(json.loads((tmp / "Laptop/config.json").read_text())["destination"])
# forget_work turns the shared list off. 3 answers yes to turn it on. Wait for the other Mac, then /clear.
out = session([b"\t\t", b"/", b"a", b"\r", b"3", b"y", b"", b"", b"", b"/", b"c", b"\r", b"", b"", b"q"])
assert "both.bin  (4.3 KB)  done on Laptop" in d.SGR.sub("", out) and shows_state(out, "verified", "done on Laptop") and "UPLOADS (1)" in out
print("SHARED list on a second computer OK")
sign_in_on("Laptop"); out = session([b"\t\t", b"", b"", b"", b"q"])
assert out.rstrip().rfind("No uploads yet") > out.rfind("both.bin"); print("SHARED clearing reaches the first computer OK")
assert len(lists) == 2 and sum(sum(l["body"]["sent"].values()) for l in lists.values()) == 4321; print("SHARED daily count OK")
