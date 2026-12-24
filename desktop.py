"""The Mac app's other half. The window is drawn by the app in `mac/`; everything it does happens here.

The app starts this file and they talk in lines of JSON: what the person did comes in, what to show goes out.
It runs the same `Browser` as the full-screen view, so the questions, the checks and the way back are the same code.
Only how a question is shown and answered is different: each one has a number, and only an answer with that number
counts. Nothing here writes a color. The app gets the themes from `themes.py`.
"""

import dataclasses
import json
import os
import queue
import re
import sys
import threading
import time
import webbrowser
from pathlib import Path

sys.dont_write_bytecode = True
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import arrange  # noqa: E402
import compress  # noqa: E402
import drive_tunnel as d  # noqa: E402
import organize  # noqa: E402
import sealed  # noqa: E402
import themes  # noqa: E402
import tidy  # noqa: E402

TROUBLE = (SystemExit, OSError, ValueError, KeyError, TypeError, AttributeError, tidy.Trouble, d.http.client.HTTPException)

# The terminal's messages name its keys. The app has buttons.
WORDS = (
    ("Press Z again to go back further.", "Choose Put back again to go back further."),
    ("Press Z to put everything back.", "Choose Put back to undo that."),
    (r"highlight (.+) and press Z\.", r"choose \1, then Put back."),
    (r" Press U to upload\.", ""),
    (r"The key is saved\. Press A to sort with AI\.", "The key is saved. Choose Sort again."),
    (r"Press A to ask again\.", "Choose Sort to ask again."),
    (r"Copy it again, then press A\.", "Then choose Sort again."),
    (r"Highlight a folder first\.", "Choose a folder first."),
    (r"Highlight a file or folder first\.", "Choose a file or folder first."),
    (r"That is a file\. Highlight a folder to sort it\.", "That is a file. Choose a folder to sort it."),
    (r"Open a drive or folder, then highlight what to compress and press C\.", "Open a drive or folder, then choose what to compress."),
    (r"Pause your uploads first: type /pause-all\.", "Pause your uploads first, on the UPLOADS tab."),
    (r"type /account\.", "click your email."),
    (r", then press Enter to try again\.", ", then try again."),
    (r" Press Enter, then choose your work account\.", " Try again and choose your work account."),
    (r" then drag it in here\.", " then add it again."),
    (r" Press Enter to (try again|sign in)\.", ""),
)


def words(text: str) -> str:
    for old, new in WORDS:
        text = re.sub(old, new, text)
    return text


class Keys:
    """Stands in for the keyboard. It only ever says "stop" or "open the browser again", and otherwise No."""

    def __init__(self):
        self.pending: list = []
        self.stop, self.again = threading.Event(), threading.Event()
        self.script: list = []  # the choice made in the app's own menu

    def fresh(self) -> None:
        self.stop.clear()
        self.again.clear()
        self.script = []

    def wait(self, _seconds: float) -> bool:
        return self.stop.is_set() or self.again.is_set()

    def idle(self, seconds: float) -> bool:
        return not self.stop.wait(seconds)

    def next(self) -> tuple:
        if self.again.is_set() and not self.stop.is_set():
            self.again.clear()
            return "key", "\n"
        return "key", "ESC"

    def next_action(self) -> tuple:
        return ("key", self.script.pop(0)) if self.script else ("key", "ESC")

    def discard_keys(self) -> None:
        pass


class Desktop(d.Browser):
    """The full-screen view without a screen."""

    def __init__(self, auth, account: str, send):
        self.send_line = send
        self.asking = threading.Condition()
        self.asked, self.answers, self.leaving = 0, {}, False
        self.picked: list = []  # what the next action is about, as a row of the organize list
        self.preview = 0  # the number of the preview or plan that is on screen
        self.offline = ""
        self.told: dict = {}
        self.seen_items: dict = {}
        super().__init__(auth, account, Keys(), d.Uploads(auth))
        self.uploads_open = bool(auth)

    # ----- what the app is told

    def send(self, kind: str, **more) -> None:
        self.send_line({"type": kind, **more})

    def tell_note(self) -> None:
        if self.note:
            self.send("note", text=words(str(self.note)), color=getattr(self.note, "color", "textSecondary"))
        self.note = ""

    def busy(self, lines: list) -> None:
        """What the terminal would be showing while something runs, as plain words."""
        said = [themes.strip_sgr(line).strip() for line in lines if not isinstance(line, d.Chrome)]
        can_stop = any(line.startswith(("Esc stop", "Press Esc again")) for line in said)
        said = [line for line in said if line and not line.startswith(("Esc ", "Press Esc", d.WAITING[1]))]
        if not said:
            return
        share = next((float(found.group(1)) / 100 for line in said[1:] if (found := re.match(r"(\d+)%", line))), None)
        self.send("busy", text=words(said[0].replace(" Please wait.", "")), detail=said[1] if len(said) > 1 else "", share=share,
                  canStop=can_stop or said[0] == d.WAITING[0], signIn=said[0] == d.WAITING[0])

    def snapshot(self) -> dict:
        config = d.load_config()
        signed_in = bool(self.auth) and self.account != "not signed in"  # asked once: signing in happens on another thread
        step = ("connect" if "client_id" not in config else "signin" if not signed_in
                else "ready" if config.get("destination") else "folder")
        uploads = self.uploads
        with uploads.lock:
            items = [self.item(item) for item in uploads.listed()]
            holding, trouble = uploads.holding, uploads.trouble or uploads.shared.trouble
        used = d.sent_last_day()
        dest = config.get("destination") or {}
        return {"step": step, "offline": self.offline, "account": self.account if signed_in else "", "uploads": items,
                "summary": uploads.summary(), "used": used / 1e9, "limit": d.DAILY_LIMIT / 1e9, "holding": holding, "trouble": trouble,
                "destination": [{"id": part["id"], "name": d.printable(part["name"])} for part in dest.get("stack") or []],
                "theme": themes.resolve_saved(config.get("theme")), "sharing": bool(config.get("share_list")),
                "update": self.update, "sealed": bool(sealed.bundle())}

    def item(self, item: dict) -> dict:
        """One upload, in the words of the uploads list. Called with uploads.lock held."""
        uploads = self.uploads
        running = item is uploads.current
        if "computer" in item:
            return {"id": f"{item['computer']}/{item['id']}", "name": item["path"], "size": d.human(item["size"]), "status": item["status"],
                    "color": uploads.color_of(item), "detail": item["detail"], "share": None, "computer": item["computer"],
                    "ask": False, "folder": item["path"].endswith("/"), "to": ""}
        key = (item["status"], item["detail"], item.get("ask"), item["size"])
        known = self.seen_items.get(item["id"])
        if running or not known or known[0] != key:
            path = Path(item["path"])
            text = uploads.line(item)
            folder = path.is_dir()
            start = len(d.printable(path.name)) + folder
            state = text[start:].strip()
            if not running:
                state = state.removeprefix(f"({d.human(item['size'])})").strip()
                state = state.replace(d.VIEW_OPTIONS, "").replace("[Enter: Retry / Copy]", "")
                state = re.sub(r"^(Needs attention · |Failed · |(done|paused|waiting): )", "", state).strip()
            if state == item["status"]:
                state = ""
            known = (key, {"id": item["id"], "name": d.printable(path.name), "size": d.human(item["size"]), "status": item["status"],
                           "color": uploads.color_of(item), "detail": words(state), "share": None, "computer": "",
                           "ask": d.needs_choice(item), "folder": folder, "to": d.printable(item["location"])})
            if running:
                found = re.match(r"(\d+(?:\.\d+)?)%", state)
                known[1]["share"] = float(found.group(1)) / 100 if found else None
                return known[1]
            self.seen_items[item["id"]] = known
        return known[1]

    def tell_state(self) -> None:
        try:
            now = self.snapshot()
        except (OSError, ValueError):  # the settings are being written, or the disk is full
            return
        if now != self.told:
            self.told = now
            self.send("state", state=now)

    def tell_organize(self) -> None:
        """The preview, the rename plan or the result, and where the person was."""
        preview = plan = None
        if self.sorted:
            now, seen = self.sorted, self.sorted["seen"]
            preview = {"id": self.preview, "name": d.printable(now["root"].name), "path": str(now["root"]),
                       "moves": len(now["moves"]) + bool(now.get("name")), "done": now["done"],
                       "before": [d.printable(line) for line in seen["before"]], "after": [d.printable(line) for line in seen["after"]],
                       "notes": [d.printable(line) for line in seen["notes"]], "files": seen["files"], "cost": seen["cost"],
                       "edits": tidy.edit_projects(now["result"]), "shortcuts": bool(now["result"].get("shortcuts"))}
        elif self.disk and self.plan is not None:
            changes = [item for item in self.plan["changes"] if item["action"] in ("rename", "needs-decision")]
            ready = [item for item in changes if item["action"] == "rename"]
            name = d.printable(self.organizing_what())
            plan = {"id": self.preview, "name": name, "ready": len(ready), "zips": len(self.zippable()),
                    "title": f"{organize.counted(ready, 'Rename', 'move').capitalize()} in {name}?" if ready else f"Nothing to rename in {name}.",
                    "rows": [{"kind": "skip" if item["action"] != "rename" else "move" if item.get("to") else "rename",
                              "old": d.printable(item["path"]),
                              "new": d.printable(item.get("to") or item.get("new_name") or "") if item["action"] == "rename" else "",
                              "spelling": [f"{wrong} becomes {right}" for wrong, right in item.get("spelling", [])]} for item in changes]}
        self.send("organize", trail=[str(path) for path in self.trail], preview=preview, plan=plan,
                  result=[d.printable(words(line)) for line in self.result])

    # ----- questions

    def question(self, title: str, lines=(), kind: str = "yesno", **more) -> str:
        """Show one question and wait for its own answer. Anything else, such as closing the app, is no answer."""
        with self.asking:
            self.asked += 1
            number = self.asked
        self.send("question", question={"id": number, "kind": kind, "title": d.printable(title),
                                        "lines": [d.printable(words(line)) for line in lines],
                                        "items": [], "choices": [], "to": "", "warning": "", "danger": False, "list": [], **more})
        with self.asking:
            while number not in self.answers and not self.leaving:
                self.asking.wait(1)
            answer = self.answers.pop(number, "")
            self.answers.clear()
        self.send("question", question=None)
        return answer

    def answer_question(self, number: int, answer: str) -> None:
        with self.asking:
            if number == self.asked and isinstance(answer, str):
                self.answers[number] = answer
                self.asking.notify_all()

    def choose(self, title: str, more: tuple = (), whole: bool = False) -> tuple:
        said = self.question(title, more)
        if not said:
            return "", ("key", "q")  # the app is closing: not a no to remember
        answer = "y" if said == "y" else "n"
        return answer, ("key", answer)

    def may_send(self, result: dict) -> bool:
        lines, private = len(result["rest"]), sum(len(item["names"]) for item in result["items"] if item["private"])
        about = ["Only file and folder names are sent, never their contents. Similar names are sent as one."]
        if private:
            about.append(f"{d.plural(private, 'name')} that look private stay on this Mac.")
        return self.question(f"Send {d.plural(lines, 'name')} to Drive Tunnel AI?", about,
                             list=[d.printable(line) for line in result["text"].splitlines()]) == "y"

    def ergo_ready(self, again: bool = False) -> bool:
        if not d.ergo_allowed():
            if not self.yes_no(*d.AI_QUESTION, whole=True):
                self.note = "Sorting with AI is off. Nothing was sent."
                return False
            d.set_ergo(True)
        try:
            if not again:
                tidy.read_key()
                return True
        except tidy.KeyTrouble:
            pass
        what = "unlock code" if sealed.bundle() else "Drive Tunnel AI key"
        typed = self.question(f"Enter your {what}", (
            f"Sorting with AI needs your {what}. If you don't have one, ask {d.contact()}.",
            "It's saved in this Mac's keychain."), kind="secret")
        if not typed:
            self.note = f"Sorting with AI needs your {what}. Nothing was sent."
            return False
        if sealed.bundle() and not tidy.looks_like_key(typed):
            problem = d.unlock(typed)
            if problem:
                raise tidy.Trouble(problem)
            self.use_new_client()
        else:
            tidy.save_key(typed)
        return True

    def change_unlock_code(self) -> None:
        if not sealed.bundle():
            self.note = d.Toned(f"This copy has no locked installer. Ask {d.contact()} for the one with your unlock code.", "attention")
            return
        typed = self.question("Enter or change unlock code", ("Each computer has its own code. A wrong one changes nothing.",), kind="secret")
        if typed:
            self.unlock(typed)

    def unlock(self, code: str) -> None:
        problem = d.unlock(code)
        if not problem:
            self.use_new_client()
        self.note = d.Toned(problem, "error") if problem else d.Toned("\u2713 This Mac is unlocked", "verified")

    def confirm(self, paths: list) -> bool:
        self.send("busy", text="Measuring\u2026", detail="", share=None, canStop=False, signIn=False)
        sizes = [d.tree_size(path) for path in paths]
        self.send("busy", text="")
        personal = bool(self.stack) and self.stack[0]["id"] == d.MY_DRIVE["id"]
        lines = ["New files here belong to you, not a team. Replaced files keep their owner."] if personal else []
        over = d.sent_last_day() + sum(size for _count, size in sizes) > d.DAILY_LIMIT
        return self.question(
            "Upload these?", lines, kind="upload", to=self.location(),
            warning="This goes over Google's 750 GB daily limit. Some files will have to wait." if over else "",
            items=[{"name": d.printable(path.name), "folder": path.is_dir(),
                    "about": f"{d.plural(count, 'file')}, {d.human(size)}" if path.is_dir() else d.human(size)}
                   for path, (count, size) in zip(paths, sizes)]) == "y"

    def ask(self, item: dict) -> None:
        """A name is taken in Drive. Nothing there changes unless the person says so."""
        others = self.uploads.same_question(item)
        lines = [d.clash_detail(item), f"If you keep both, yours will be saved as {d.numbered_copy(Path(item['path']))}."]
        if others:
            lines.append(f"Your choice also applies to {len(others)} more with the same problem.")
        choices = [{"id": "copy", "label": "Keep both", "danger": False}]
        if item["ask"] == "differs":
            choices.append({"id": "replace", "label": "Replace the version in Drive with yours", "danger": True})
        choice = self.question("What would you like to do?", lines, kind="choices", choices=choices)
        if choice not in [one["id"] for one in choices] or choice == "replace" and not self.sure_to_replace([item, *others]):
            return
        for each in [item, *others]:
            self.uploads.retry(each, choice)

    def sure_to_replace(self, items: list, came_from: int = 0) -> bool:
        return self.question(d.replace_question(items), danger=True) == "y"

    # ----- what the person does

    def listing(self) -> list:
        return self.picked

    def point_at(self, message: dict) -> Path:
        """Put the organize list where the app's list is, with one row: the thing that was chosen."""
        path = Path(message["path"])
        self.trail = [Path(one) for one in message.get("trail", [])]
        self.picked, self.cursor = [(path.name, path, bool(message.get("inside")))], 0
        self.disk, self.plan, self.only, self.sorted, self.result = None, None, (), {}, []
        return path

    def do_sort(self, message: dict) -> None:
        self.point_at(message)
        self.sort_unified()
        if self.plan is None and not self.sorted:
            self.disk = None
        self.preview += 1

    def do_accept(self, message: dict) -> None:
        if message.get("id") != self.preview:
            return  # a yes to a preview that is gone
        if self.sorted:
            self.sorted["shown"] = True
            self.sorted_move()
        elif self.plan is not None:
            self.organize_apply(confirmed=True)
        self.preview += 1

    def do_close_preview(self, _message: dict) -> None:
        self.sorted, self.disk, self.plan, self.only, self.result = {}, None, None, (), []

    def do_put_back(self, message: dict) -> None:
        self.point_at(message)
        self.put_back_highlighted()
        self.trail = [path for path in self.trail if path.is_dir()]

    def do_compress(self, message: dict) -> None:
        path = self.point_at(message)
        if path in (*d.connected_disks(), *d.my_folders(), Path.home()) or path.parent in (Path("/"), Path("/Volumes")):
            self.note = "Choose a folder or file inside it to compress."
            return
        self.compress_highlighted()

    def do_zip_events(self, message: dict) -> None:
        if message.get("id") == self.preview:
            self.organize_zip()

    def do_rules(self, message: dict) -> None:
        self.disk = None
        self.import_rules_file(Path(message["path"]))

    def do_upload(self, message: dict) -> None:
        paths = [Path(one) for one in message["paths"]]
        for path in paths:
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                self.note = f"{path.name} isn't there any more. Nothing was uploaded."
                return
            if path.resolve() in (Path(path.anchor), Path.home().resolve(), Path("/Volumes")):
                self.note = "That is too much at once. Choose a folder inside it."
                return
        self.stack = self.place(message)
        if not self.auth or not self.stack:
            self.note = d.Toned("Open a drive first.", "attention")
        elif self.confirm(paths):
            self.enqueue([path.resolve() for path in paths])
            self.send("show", tab="uploads")
        else:
            self.note = "Cancelled. Nothing was uploaded."

    def place(self, message: dict) -> list:
        return [{"id": str(part["id"]), "name": str(part["name"])} for part in message.get("stack", [])]

    def do_use_folder(self, message: dict) -> None:
        self.stack = self.place(message)
        if self.stack:
            self.use_this_folder()
            self.note = d.Toned("\u2713 You're all set. Drag files in to upload them.", "verified")
            self.send("show", tab="uploads")

    def do_new_folder(self, message: dict) -> None:
        self.stack, self.new_folder = self.place(message), str(message["name"])
        self.make_named_folder()
        self.send("refresh")

    def do_fix(self, message: dict) -> None:
        item = self.find_upload(message)
        if item and d.needs_choice(item):
            self.ask(item)
        elif item:
            self.uploads.retry(item)

    def do_remove(self, message: dict) -> None:
        item = self.find_upload(message)
        if item and (item is not self.uploads.current or self.yes_no(
                f"Stop uploading {Path(item['path']).name} and remove it from the list?", ("Your file is not deleted.",))):
            self.uploads.remove(item)

    def find_upload(self, message: dict):
        with self.uploads.lock:
            return next((item for item in self.uploads.items if item["id"] == message.get("id")), None)

    def do_connection(self, message: dict) -> None:
        d.connect(Path(message["path"]))
        self.note = d.Toned("\u2713 Connection file added", "verified")

    def do_code(self, message: dict) -> None:
        self.unlock(str(message["code"]))

    def do_sign_in(self, _message: dict) -> None:
        if self.auth:
            return
        self.busy([d.WAITING[0]])
        try:
            token = d.sign_in(d.load_client(), lambda: d.waiting_key(self.keyboard))
            if not token:
                self.note = d.CANCELLED
                return
            email = d.account_of(token)
            d.keep_sign_in(token, email)
        except SystemExit as exc:
            cancelled = str(exc) == d.CANCELLED
            self.note = d.Toned(d.try_again(str(exc)), "textMuted" if cancelled else "error")
            return
        self.signed_in(d.Auth(), email)

    def signed_in(self, auth, email: str) -> None:
        self.signed_out, self.offline = False, ""
        self.late_sign_in(auth, email)
        if not self.uploads.shared.thread.is_alive():
            self.uploads.shared.thread.start()
        self.uploads.wake.set()

    def do_connect(self, _message: dict) -> None:
        """At the start, and again after there was no internet."""
        if self.auth or not d.load_json(d.TOKEN_PATH, {}).get("refresh_token"):
            return
        self.send("busy", text="Connecting to Google\u2026", detail="", share=None, canStop=False, signIn=False)
        try:
            auth = d.Auth()
            account = d.signed_in_email(auth)
            d.use_account(account)
        except d.SignInEnded:
            self.offline = ""
            self.note = d.Toned("Google ended your last sign-in. Your uploads list is still here.", "attention")
            return
        except (SystemExit, OSError, d.http.client.HTTPException) as exc:
            self.offline = d.scrub(str(exc)) or d.OFFLINE
            return
        self.signed_in(auth, account)
        self.note = d.Toned("Some uploads are paused. Choose Resume all to carry on.", "attention") if self.uploads.paused else ""

    def do_share(self, _message: dict) -> None:
        self.ask_to_share()

    def do_account(self, message: dict) -> None:
        """The same menu as in Terminal, with the choice already made in the app."""
        choice = {"switch": "1", "out": "2", "share": "3", "code": "4"}.get(message.get("choice"))
        if not choice:
            return
        if choice in "12" and self.uploads.current:
            self.note = d.Toned("Pause your uploads first.", "attention")
            return
        if choice in "12" and not self.yes_no(
                "Switch to another Google account?" if choice == "1" else "Sign out of Drive Tunnel?",
                (d.leaving_warning(0, False),)):
            return
        self.keyboard.script = [choice]
        self.account_menu()
        if self.signed_out:
            self.note = d.Toned(f"You're signed out. {self.leftover}".strip(), "attention" if self.leftover else "verified")
            self.account, self.stack, self.cache, self.signed_out = "not signed in", [], {}, False

    def act(self, message: dict, over=lambda: None) -> None:
        """One thing at a time, whatever goes wrong with it. `over` lets the next one start."""
        name = message["do"]
        try:
            getattr(self, f"do_{name}")(message)
        except (Exception, SystemExit) as exc:  # the app must be able to go on after anything
            self.note = d.Toned(d.scrub(str(exc) or type(exc).__name__), "error")
        finally:
            self.keyboard.fresh()
            over()
        self.send("busy", text="")
        if name in ("sort", "accept", "put_back", "compress", "zip_events"):
            self.tell_organize()
            self.send("refresh")
        self.tell_note()
        self.tell_state()

    def quick(self, name: str, message: dict) -> None:
        """What only touches the uploads list or the colors, so it never waits for a long zip."""
        uploads = self.uploads
        if name == "pause_all":
            uploads.pause_all()
        elif name == "resume_all":
            uploads.resume_all()
        elif name == "clear_done":
            uploads.clear_done()
        elif name == "theme":
            if message.get("theme") in themes.PICKER_IDS:
                self.apply_theme(message["theme"])
        elif item := self.find_upload(message):
            if name == "toggle":
                uploads.toggle(item)
            elif name == "move":
                for _step in range(min(1000, abs(int(message["by"])))):
                    uploads.move(item, 1 if message["by"] > 0 else -1)
        self.tell_state()


QUICK = ("pause_all", "resume_all", "clear_done", "toggle", "move", "theme")


class Lists:
    """What is in a folder, on this Mac or in Google Drive. Each has its own thread, and only the newest request matters."""

    def __init__(self, desktop: Desktop):
        self.desktop = desktop
        kinds = ("folder", "drive", "folder list", "drive list")  # the lists at the side never cancel the open folder
        self.wanted = dict.fromkeys(kinds, 0)
        self.locks = {kind: threading.Lock() for kind in kinds}

    def ask(self, kind: str, message: dict) -> None:
        which = kind if message.get("path") or message.get("id") else f"{kind} list"
        if message.get("leave"):
            self.wanted[kind] += 1  # nothing is open now: stop measuring, so the disk can be ejected
        self.wanted[which] += 1
        threading.Thread(target=self.work, args=(kind, which, message, self.wanted[which]), daemon=True).start()

    def work(self, kind: str, which: str, message: dict, number: int) -> None:
        with self.locks[which]:
            if number != self.wanted[which]:
                return
            try:
                getattr(self, kind)(message, number)
            except TROUBLE as exc:
                text = "That folder can't be opened." if kind == "folder" else words(d.scrub(str(exc) or type(exc).__name__))
                self.desktop.send(kind, id=message.get("id") or message.get("path") or "", rows=[], error=text)

    def folder(self, message: dict, number: int) -> None:
        send, here = self.desktop.send, message.get("path") or ""
        if not here:
            rows = [{"name": path.name, "path": str(path), "folder": True, "disk": disk, "size": ""}
                    for disk, paths in ((True, d.connected_disks()), (False, d.my_folders())) for path in paths]
            send("folder", id="", rows=rows, error="")
            return
        folders, files = d.inside(Path(here))
        send("folder", id=here, error="", rows=[
            *({"name": d.printable(path.name), "path": str(path), "folder": True, "disk": False, "size": "\u2026"} for path in folders),
            *({"name": d.printable(path.name), "path": str(path), "folder": False, "disk": False, "size": d.human(path.stat().st_size)}
              for path in files)])
        gone = lambda: number != self.wanted["folder"]  # noqa: E731  another folder was opened
        back = []
        for path in [Path(here), *folders]:
            if gone():
                return
            if arrange.find(path)[1] or organize.last_round(path)[0]:
                back.append(str(path))
        send("back", id=here, paths=back)
        sizes, told = {}, [0.0]  # several at once, for a folder of thousands, but none waits behind a slow one

        def tell(now: bool = False) -> bool:
            if sizes and (now or time.monotonic() - told[0] > 0.25):
                send("sizes", id=here, sizes=sizes)
                sizes.clear()
                told[0] = time.monotonic()
            return gone()

        for path in folders:
            size = compress.folder_size(path, tell)
            if tell():
                return
            sizes[str(path)] = "" if size is None else d.human(size)
        tell(now=True)

    def drive(self, message: dict, _number: int) -> None:
        auth, here = self.desktop.auth, message.get("id") or ""
        if not auth:
            raise SystemExit("Sign in first.")
        if not here:
            rows = [{"id": item["id"], "name": d.printable(item["name"]), "folder": True, "size": "", "mine": item["id"] == d.MY_DRIVE["id"]}
                    for item in d.places(auth)]
        else:
            found = d.paged_files(auth, f"'{d.q_escape(here)}' in parents and trashed = false")
            rows = [{"id": item["id"], "name": d.printable(item["name"]), "folder": item.get("mimeType") == d.FOLDER_MIME,
                     "size": d.human(int(item["size"])) if item.get("size") else "", "mine": False}
                    for item in sorted(found, key=lambda item: item.get("mimeType") != d.FOLDER_MIME)]
        self.desktop.send("drive", id=here, rows=rows, error="")


def hello() -> dict:
    return {"type": "hello", "version": d.VERSION, "contact": d.contact(),
            "themes": [dataclasses.asdict(theme) for theme in themes.THEMES.values()],
            "picker": [{"id": key, "name": name, "about": about} for key, name, about in themes.PICKER]}


def run(lines, send) -> None:
    """Read what the person does until the app closes, then stop safely."""
    global LIVE, WORKER
    try:
        d.renew()
        lock = d.only_window()
    except TROUBLE as exc:
        send({"type": "fatal", "text": words(str(exc))})
        return
    d.screen = lambda shown: LIVE.busy(shown) if LIVE and threading.current_thread() is WORKER else None
    webbrowser.open = lambda url, *_more: send({"type": "open", "url": url}) or True  # the app opens it
    send(hello())
    desktop = LIVE = Desktop(None, "not signed in", send)
    d.SINK = desktop.uploads
    lists, todo, doing = Lists(desktop), queue.Queue(), threading.Event()
    starting = threading.Lock()
    shared_asked = []

    def work() -> None:
        while (message := todo.get()) is not None:
            desktop.act(message, doing.clear)

    def tick() -> None:
        uploads = desktop.uploads
        while not desktop.leaving:
            desktop.tell_state()
            while uploads.changed:
                uploads.changed.pop()
                send({"type": "refresh"})
            if (desktop.auth and d.sharing() is None and not shared_asked and not doing.is_set()
                    and any(item["status"] == "done" for item in list(uploads.items))):
                if start({"do": "share"}, quiet=True):
                    shared_asked.append(True)
            time.sleep(0.4)

    def start(message: dict, quiet: bool = False) -> bool:
        with starting:
            if not doing.is_set():
                doing.set()
                desktop.keyboard.fresh()
                todo.put(message)
                return True
        if not quiet:
            send({"type": "note", "text": "Finish what is open first.", "color": "attention"})
        return False

    WORKER = threading.Thread(target=work, daemon=True)
    WORKER.start()
    if os.environ.get("DRIVE_TUNNEL_APP"):
        threading.Thread(target=lambda: setattr(desktop, "update", d.newer_version()), daemon=True).start()
    d.keep_awake()
    desktop.uploads.thread.start()
    start({"do": "connect"})
    threading.Thread(target=tick, daemon=True).start()
    try:
        for line in lines:
            try:
                message = json.loads(line)
                name = message["do"]
            except (ValueError, KeyError, TypeError):
                continue
            if name == "quit":
                break
            if name == "answer":
                desktop.answer_question(message.get("id"), message.get("answer"))
            elif name == "stop":
                desktop.keyboard.stop.set()
            elif name == "browser":
                desktop.keyboard.again.set()
            elif name in ("folder", "drive"):
                lists.ask(name, message)
            elif name in QUICK:
                try:
                    desktop.quick(name, message)
                except TROUBLE as exc:
                    send({"type": "note", "text": words(d.scrub(str(exc))), "color": "error"})
            elif hasattr(desktop, f"do_{name}"):
                start(message)
    finally:
        with desktop.asking:
            desktop.leaving = True  # an open question gets no answer, which is No
            desktop.asking.notify_all()
        desktop.keyboard.stop.set()
        todo.put(None)
        WORKER.join()  # a move or a zip ends properly first
        d.STOP.set()
        desktop.uploads.close()
        d.SINK = None
        lock.close()


LIVE = WORKER = None


def main() -> None:
    os.environ["NO_COLOR"] = "1"  # words only: the app has its own colors
    os.environ["COLUMNS"], os.environ["LINES"] = "400", "200"  # nothing is ever cut to fit a terminal
    out = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    sys.stdout = sys.stderr  # a stray print must not look like a message
    writing = threading.Lock()

    def send(message: dict) -> None:
        with writing:
            try:
                out.write(json.dumps(message) + "\n")
                out.flush()
            except (OSError, ValueError):
                pass  # the app is gone: the end of its messages stops everything

    run(iter(sys.stdin.readline, ""), send)


if __name__ == "__main__":
    main()
