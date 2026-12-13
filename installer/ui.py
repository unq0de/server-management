"""Terminal interface of install.sh: asks for the settings, starts `install.sh --engine` and shows its progress.

This program changes nothing on the system itself. The engine runs in its own session and reports through files in
the run directory, so it finishes even when this terminal goes away (e.g. a lost SSH connection).

Exit codes: 0 done, 1 failed, 3 the interface could not start (install.sh then asks plain questions), 130 cancelled."""
import argparse
import fcntl
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from rich.text import Text
    from textual import on
    from textual.app import App
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical, VerticalScroll
    from textual.message import Message
    from textual.screen import Screen
    from textual.suggester import Suggester
    from textual.theme import Theme
    from textual.widgets import Button, Input, Static
except ImportError:
    sys.exit(3)
from checks import folder_problem, inside, ip_problem, password_problem

NAMES = {"shares": "Network shares", "drives": "External drives", "firewall": "Firewall", "vms": "Virtual machines", "tunnel": "VS Code Tunnel"}
# Steps of the engine in their order (`phase <id>` in install.sh); the third value is the feature a step belongs to
PHASES = [("packages", "Packages", None), ("system", "Service user and folders", None), ("python", "Python environment", None),
          ("files", "File permissions", None), ("home", "Home folder", None), ("helpers", "System helpers", None),
          ("shares", "Network shares", "shares"), ("tunnel", "VS Code Tunnel", "tunnel"),
          ("service", "Dashboard service", None), ("web", "Web server", None)]
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07|[\x00-\x08\x0b-\x1f\x7f]")
ACCENT, MUTED, OK, ERR, WARN = "#6ea8fe", "#8b929a", "#6cc08b", "#f2777a", "#e0b15e"


def duration(s):
    s = max(0, int(s))
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60:02d}s"


class Answers:
    def __init__(self, p):
        self.probe = p
        self.first = p["first_install"]
        self.features = {f["id"]: f["on"] for f in p["features"]}
        self.roots = list(p["roots"])
        self.home_access = p["home_access"]
        self.user = p["service_user"]
        self.ip = p["ip"]
        self.password = ""

    def home_covered(self):
        home = os.path.realpath(self.probe["home"])
        return any(inside(home, os.path.realpath(r)) for r in self.roots)

    def accounts(self):
        """Accounts the dashboard can run as: the separate user, the project owner, and another one chosen with SM_USER."""
        p = self.probe
        return [u for u in dict.fromkeys([p["service_default"], p["owner"], p["service_user"]]) if u]

    def runs_as_owner(self):
        return self.user == self.probe["owner"] and self.user != self.probe["service_default"]

    def packages(self):
        out = list(self.probe["base"])
        for f in self.probe["features"]:
            if self.features[f["id"]]:
                out += f["packages"]
        return list(dict.fromkeys(out))

    def downloads_code(self):
        return self.features.get("tunnel", False) and self.probe["code_missing"]

    def problem(self):
        if not self.roots:
            return 1, "Add at least one storage folder"
        for r in self.roots:
            if folder_problem(r):
                return 1, f"{r}: {folder_problem(r)}"
        if ip_problem(self.ip):
            return 2, ip_problem(self.ip)
        return None

    def env(self):
        return {"SM_FEATURES": ",".join(k for k, on_ in self.features.items() if on_), "FILES_ROOTS": ":".join(self.roots),
                "FILES_HOME_ACCESS": "1" if self.home_access else "0", "SM_IP": self.ip, "SM_USER": self.user}


class Choice(Static, can_focus=True):
    BINDINGS = [Binding("space", "pick", show=False)]

    class Picked(Message):
        def __init__(self, choice):
            super().__init__()
            self.choice = choice

        @property
        def control(self):
            return self.choice

    def __init__(self, label, detail="", on=False, group=None, value=None, **kw):
        super().__init__("", markup=False, **kw)
        self.label, self.detail, self.on, self.group, self.value = label, detail, on, group, value

    def on_mount(self):
        self.draw()

    def draw(self, focus=None):
        focus = self.has_focus if focus is None else focus
        mark = ("(•)" if self.on else "( )") if self.group else ("[x]" if self.on else "[ ]")
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append("› " if focus else "  ", ACCENT)
        t.append(mark + " ", ACCENT if self.on else MUTED)
        t.append(self.label.ljust(26) if self.detail else self.label, "bold" if focus else "")
        if self.detail:
            t.append("  " + self.detail, MUTED)
        self.update(t)

    def on_focus(self):
        self.draw(True)

    def on_blur(self):
        self.draw(False)

    def on_click(self):
        self.action_pick()

    def action_pick(self):
        if self.group:
            for c in self.screen.query(Choice):
                if c.group == self.group:
                    c.on = c is self
                    c.draw()
        else:
            self.on = not self.on
            self.draw()
        self.post_message(self.Picked(self))


class Folder(Static, can_focus=True):
    BINDINGS = [Binding("delete,backspace", "remove", show=False)]

    def __init__(self, path):
        super().__init__("", markup=False)
        self.path = path

    def on_mount(self):
        self.draw()

    def draw(self, focus=None):
        focus = self.has_focus if focus is None else focus
        t = Text(no_wrap=True, overflow="ellipsis")
        t.append("› " if focus else "  ", ACCENT)
        t.append(self.path, "bold" if focus else "")
        problem = folder_problem(self.path)
        if problem:
            t.append("  " + problem, ERR)
        elif focus:
            t.append("  Delete removes it", MUTED)
        self.update(t)

    def on_focus(self):
        self.draw(True)

    def on_blur(self):
        self.draw(False)

    def action_remove(self):
        self.screen.remove_folder(self)


class FolderSuggester(Suggester):
    def __init__(self):
        super().__init__(use_cache=False, case_sensitive=True)

    async def get_suggestion(self, value):
        head, _, tail = value.rpartition("/")
        if not value.startswith("/") or not tail:
            return None
        try:
            names = sorted(e.name for e in os.scandir(head or "/") if e.name.startswith(tail) and e.is_dir())
        except OSError:
            return None
        return f"{head}/{names[0]}" if names else None


class Page(Screen):
    BINDINGS = [Binding("down", "move(1)", show=False), Binding("up", "move(-1)", show=False),
                Binding("enter", "next", show=False), Binding("escape", "back", show=False)]
    keys = ""
    index = 0

    def compose(self):
        with Horizontal(id="top"):
            yield Static("Server Management", id="name")
            yield Static(self.where(), id="where")
        with VerticalScroll(id="body", can_focus=False):
            yield from self.content()
        yield Static("", id="error", markup=False)
        with Horizontal(id="buttons"):
            yield from self.buttons()
        yield Static(self.keys, id="keys", markup=False)

    @property
    def a(self):
        return self.app.answers

    def where(self):
        return f"{self.index + 1} of 4"

    def buttons(self):
        yield Button("Continue", id="next", compact=True)
        yield Button("Cancel" if self.index == 0 else "Back", id="back", compact=True)

    def error(self, text=""):
        self.query_one("#error", Static).update(Text(text, ERR))

    def action_move(self, step):
        self.focus_next() if step > 0 else self.focus_previous()

    def save(self):
        return True

    def action_next(self):
        if self.save():
            self.app.show_page(self.index + 1)

    def action_back(self):
        if self.index == 0:
            self.app.exit(130)
        else:
            self.app.show_page(self.index - 1)

    @on(Button.Pressed, "#next")
    def _next(self):
        self.action_next()

    def back_button(self):
        self.action_back()

    @on(Button.Pressed, "#back")
    def _back(self):
        self.back_button()


class Features(Page):
    index = 0
    keys = "↑↓ move   space select   enter continue   esc cancel"

    def content(self):
        yield Static("What should be set up?", classes="title")
        p = self.a.probe
        for f in p["features"]:
            n, note = f["packages"], ""
            if f["id"] == "tunnel" and p["code_missing"]:
                note = "downloads the VS Code CLI from Microsoft"
            elif n:
                note = "installs " + (", ".join(n) if len(n) < 4 else f"{len(n)} packages")
            if f["id"] == "vms" and p["kvm_missing"]:
                note = "slow here: no CPU virtualization"
            yield Choice(NAMES.get(f["id"], f["label"]), note, self.a.features[f["id"]], value=f["id"])

    @on(Choice.Picked)
    def picked(self, m):
        self.a.features[m.choice.value] = m.choice.on


class Files(Page):
    index = 1
    keys = "↑↓ move   space select   enter continue   esc back"

    def content(self):
        yield Static("Folders in the file browser", classes="title")
        with Vertical(id="folders"):
            for r in self.a.roots:
                yield Folder(r)
        yield Input(placeholder="Add a folder, e.g. /mnt/media", suggester=FolderSuggester(), id="add", compact=True)
        yield Static("Home folder", classes="title later")
        yield Choice(f"Open {self.a.probe['home']} in the dashboard", on=self.a.home_access, id="home")
        yield Static("", id="homenote", classes="note", markup=False)
        yield Static("Account that runs the dashboard", classes="title later")
        for u in self.a.accounts():
            own = u != self.a.probe["service_default"]
            yield Choice(f"Account {u}" if own else f"Separate user {u}", "no extra user" if own else "recommended", u == self.a.user, group="user", value=u)
        yield Static("", id="usernote", classes="note", markup=False)

    def on_mount(self):
        self.query_one("#add").focus()
        self.refresh_home()

    def refresh_home(self):
        covered = self.a.home_covered()
        owner = self.a.runs_as_owner()
        self.query_one("#home").display = not covered and not owner
        self.query_one("#usernote", Static).update(
            "A bug in the website can't directly reach your own files." if self.a.user == self.a.probe["service_default"]
            else f"The website can then reach everything {self.a.user} can, and every program run by {self.a.user} can use the dashboard's "
                 "root helpers without a password.")
        self.query_one("#homenote", Static).update(
            f"{self.a.probe['home']} is already part of the folders above." if covered
            else f"Admins can open {self.a.probe['home']}, because the dashboard runs as {self.a.user}." if owner
            else "Admins only. Passwords and keys (.ssh, .gnupg, browser profiles …) stay locked.")

    def remove_folder(self, w):
        self.a.roots.remove(w.path)
        self.query_one("#add").focus()
        w.remove()
        self.refresh_home()

    def add_folder(self):
        box = self.query_one("#add", Input)
        path = box.value.strip()
        if not path:
            return True
        problem = folder_problem(path)
        real = os.path.realpath(path)
        if not problem and real in self.a.roots:
            problem = "This folder is already in the list"
        if problem:
            self.error(problem)
            box.focus()
            return False
        self.a.roots.append(real)
        self.query_one("#folders").mount(Folder(real))
        box.value = ""
        self.error()
        self.refresh_home()
        return True

    @on(Input.Submitted, "#add")
    def submitted(self, m):
        if m.value.strip():
            self.add_folder()
        else:
            self.action_next()

    @on(Input.Changed, "#add")
    def changed(self):
        self.error()

    @on(Choice.Picked, "#home")
    def home(self, m):
        self.a.home_access = m.choice.on

    @on(Choice.Picked)
    def account(self, m):
        if m.choice.group == "user":
            self.a.user = m.choice.value
            self.refresh_home()

    def save(self):
        if not self.add_folder():
            return False
        found = self.a.problem()
        if found and found[0] == 1:
            self.error(found[1])
            return False
        return True


class Access(Page):
    index = 2
    keys = "↑↓ move   space select   enter continue   esc back"

    def content(self):
        yield Static("Address of the dashboard", classes="title")
        known = [x["ip"] for x in self.a.probe["addresses"]]
        for x in self.a.probe["addresses"]:
            yield Choice(x["ip"], x["dev"], x["ip"] == self.a.ip, group="ip", value=x["ip"])
        other = self.a.ip not in known
        yield Choice("Other address", on=other, group="ip", value="", id="other")
        yield Input(self.a.ip if other else "", placeholder="192.168.1.10", id="ip", compact=True, classes="" if other else "hide")
        if self.a.first:
            own = bool(self.a.password)
            yield Static("Password for the first login (user admin)", classes="title later")
            yield Choice("Create one and show it at the end", on=not own, group="pw", value="auto")
            yield Choice("Choose my own", on=own, group="pw", value="own", id="own")
            cls = "" if own else "hide"
            yield Input(self.a.password, placeholder="At least 10 characters", password=True, id="pw1", compact=True, classes=cls)
            yield Input(self.a.password, placeholder="Repeat", password=True, id="pw2", compact=True, classes=cls)

    def on_mount(self):
        next(c for c in self.query(Choice) if c.on).focus()

    @on(Choice.Picked)
    def picked(self, m):
        self.error()
        c = m.choice
        if c.group == "ip" and c.value:
            self.a.ip = c.value
        for group, trigger, boxes in (("ip", "other", ("#ip",)), ("pw", "own", ("#pw1", "#pw2"))):
            if c.group == group:
                for b in boxes:
                    self.query_one(b).set_class(c.id != trigger, "hide")
                if c.id == trigger:
                    self.query_one(boxes[0]).focus()

    @on(Input.Changed)
    def changed(self):
        self.error()

    @on(Input.Submitted)
    def submitted(self, m):
        if m.input.id == "pw1":
            self.query_one("#pw2").focus()
        else:
            self.action_next()

    def save(self):
        ip = next(c.value for c in self.query(Choice) if c.group == "ip" and c.on) or self.query_one("#ip", Input).value.strip()
        problem = ip_problem(ip)
        if problem:
            self.error(problem)
            self.query_one("#ip").focus()
            return False
        self.a.ip, pw = ip, ""
        if self.a.first and self.query_one("#own", Choice).on:
            pw = self.query_one("#pw1", Input).value
            problem = password_problem(pw, self.query_one("#pw2", Input).value)
            if problem:
                self.error(problem)
                self.query_one("#pw2" if "match" in problem else "#pw1").focus()
                return False
        self.a.password = pw
        return True


class Review(Page):
    index = 3
    BINDINGS = [Binding("left", "move(-1)", show=False), Binding("right", "move(1)", show=False),
                Binding("down", "scroll(1)", show=False), Binding("up", "scroll(-1)", show=False)]

    @property
    def keys(self):
        return "←→ choose   enter confirm   esc " + ("cancel" if self.where() == "Update" else "back")

    def action_scroll(self, step):
        self.query_one("#body").scroll_relative(y=step, animate=False)

    def where(self):
        return "4 of 4" if self.a.first or self.app.visited else "Update"

    def content(self):
        a, p = self.a, self.a.probe
        self.todo = a.problem()
        rows = [("Features", ", ".join(NAMES.get(k, k) for k, v in a.features.items() if v) or "none"), ("Folders", "\n".join(a.roots) or "none")]
        rows.append(("Home folder", "part of the folders above" if a.home_covered() else f"{p['home']} open to admins" if a.home_access or a.runs_as_owner() else "not accessible"))
        rows.append(("Runs as", a.user if a.user != p["service_default"] else f"separate user {a.user}"))
        rows.append(("Address", a.ip or "none"))
        if a.first:
            rows.append(("Password", "your own" if a.password else "created and shown at the end"))
        pk = a.packages()
        if p["compose_missing"] and "docker.io" not in pk:
            pk.append("docker-compose")
        rows.append(("New packages", ", ".join(pk) or "none"))
        if a.downloads_code():
            rows.append(("Download", "VS Code CLI from code.visualstudio.com"))
        for k, v in rows:
            with Horizontal(classes="row"):
                yield Static(k, classes="k")
                yield Static(v, classes="v", markup=False)

    def buttons(self):
        yield Button("Install" if self.a.first else "Update", id="go", compact=True)
        yield Button("Change settings" if self.where() == "Update" else "Back", id="back", compact=True)
        yield Button("Cancel", id="cancel", compact=True)

    def on_mount(self):
        self.query_one("#go").focus()
        if self.todo:
            self.error(self.todo[1])

    def action_next(self):
        if self.todo:
            self.app.show_page(self.todo[0])
        else:
            self.app.start_engine()

    def action_back(self):
        self.app.exit(130) if self.where() == "Update" else self.app.show_page(2)

    def back_button(self):
        self.app.show_page(2 if self.where() != "Update" else 0)

    @on(Button.Pressed, "#go")
    def go(self):
        self.action_next()

    @on(Button.Pressed, "#cancel")
    def cancel(self):
        self.app.exit(130)


class Progress(Screen):
    BINDINGS = [Binding("l", "log", show=False), Binding("s,ctrl+c,ctrl+q", "stop", show=False)]
    SPIN = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self):
        super().__init__()
        self.started, self.order, self.warnings, self.frame, self.stopping, self.seen = {}, [], [], 0, False, 0

    def compose(self):
        with Horizontal(id="top"):
            yield Static("Server Management", id="name")
            yield Static("Installing" if self.app.answers and self.app.answers.first else "Updating", id="where")
        yield Static("", id="steps", markup=False)
        yield Static("", id="log", markup=False)
        yield Static("", id="keys", markup=False)

    def on_mount(self):
        self.show_log = False
        self.set_interval(0.1, self.tick)
        self.tick()

    def phases(self):
        a = self.app.answers
        return [(i, t) for i, t, f in PHASES if f is None or i in self.started or a is None or a.features.get(f)]

    def read_events(self):
        try:
            lines = (self.app.run_dir / "events").read_text(errors="replace").split("\n")[:-1]
        except OSError:
            return
        for line in lines[self.seen:]:
            ts, kind, text = (line.split("\t", 2) + ["", ""])[:3]
            if kind == "start":
                self.started[text] = int(ts)
                self.order.append(text)
            elif kind == "warn":
                self.warnings.append(text)
            elif kind in ("end", "fail", "stopped"):
                self.app.finish(kind, text, self)
        self.seen = len(lines)

    def tick(self):
        self.frame += 1
        self.read_events()
        if self.app.outcome is None and self.frame % 5 == 0 and not self.app.engine_alive():
            self.read_events()   # it may have reported the end just before it exited
            if self.app.outcome is None:
                self.app.finish("fail", "", self)
        self.draw()

    def draw(self):
        width = min(self.size.width - 4, 76)
        t = Text(no_wrap=True, overflow="ellipsis")
        for i, title in self.phases():
            if i in self.started:
                n = self.order.index(i)
                done = n + 1 < len(self.order)
                took = duration((self.started[self.order[n + 1]] if done else time.time()) - self.started[i])
                t.append("✓ " if done else self.SPIN[self.frame % len(self.SPIN)] + " ", OK if done else ACCENT)
                t.append(title, "" if done else "bold")
                t.append(took.rjust(max(1, width - len(title) - 2)) + "\n", MUTED)
            else:
                t.append("  " + title + "\n", MUTED)
        for w in self.warnings:
            t.append("! " + w + "\n", WARN)
        self.query_one("#steps", Static).update(t)
        room = max(3, self.size.height - 8 - len(self.phases()) - len(self.warnings))
        lines = self.app.log_tail(room if self.show_log else 1)
        self.query_one("#log", Static).update(Text("\n".join(lines), MUTED, no_wrap=True, overflow="ellipsis"))
        self.query_one("#keys", Static).update("Stopping after this step" if self.stopping else f"l {'hide' if self.show_log else 'show'} log   s stop after this step")

    def action_log(self):
        self.show_log = not self.show_log
        self.draw()

    def action_stop(self):
        self.stopping = True
        (self.app.run_dir / "stop").touch()
        self.draw()


class Installer(App):
    CSS_PATH = "style.tcss"
    TITLE = "Server Management"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [Binding("ctrl+c,ctrl+q", "cancel", show=False, priority=False)]

    def __init__(self, run_dir, log, lock, engine, attach=False, probe=None):
        super().__init__()
        self.run_dir, self.log_path, self.lock, self.engine = Path(run_dir), Path(log), Path(lock), engine
        self.attach = attach
        self.answers = None if attach else Answers(probe)
        self.proc = None
        self.outcome = None
        self.visited = False

    def on_mount(self):
        self.register_theme(Theme(name="sm", primary=ACCENT, foreground="#dfe3e8", background="#111417", surface="#111417",
                                  panel="#1b2025", error=ERR, success=OK, warning=WARN, dark=True))
        self.theme = "sm"
        if self.attach:
            self.push_screen(Progress())
        else:
            self.push_screen(Features() if self.answers.first else Review())

    def show_page(self, i):
        if i < 3:
            self.visited = True
        self.switch_screen([Features, Files, Access, Review][i]())

    def action_cancel(self):
        self.exit(130)

    def start_engine(self):
        a = self.answers
        for name in ("events", "stop", "result", "password"):
            (self.run_dir / name).unlink(missing_ok=True)
        if a.password:
            fd = os.open(self.run_dir / "password", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(a.password)
        self.log_path.unlink(missing_ok=True)
        fd = os.open(self.log_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_APPEND, 0o600)
        with os.fdopen(fd, "w") as log:
            self.proc = subprocess.Popen(["bash", str(self.engine), "--engine"], stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                         env={**os.environ, **a.env()}, start_new_session=True)
        self.switch_screen(Progress())

    def engine_alive(self):
        if self.proc:
            return self.proc.poll() is None
        try:
            with open(self.lock) as f:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            return True
        except OSError:
            return False

    def log_tail(self, n):
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 16384))
                raw = f.read().decode(errors="replace")
        except OSError:
            return []
        lines = [ANSI.sub("", x.rsplit("\r", 1)[-1]).rstrip() for x in raw.replace("\r\n", "\n").split("\n")]
        return [x for x in lines if x][-n:]

    def finish(self, kind, text, screen):
        if self.outcome is None:
            last = screen.order[-1] if screen.order else ""
            title = next((t for i, t, _ in PHASES if i == last), "")
            self.outcome = (kind, title or text or "Start", screen.warnings)
            self.exit({"end": 0, "fail": 1, "stopped": 130}[kind])


def report(app):
    if app.outcome is None:
        print("Cancelled.")
        return 130
    kind, title, warnings = app.outcome
    if kind == "stopped":
        print("Stopped. Run sudo ./install.sh again to finish.")
        return 130
    if kind == "fail":
        print(f"Failed: {title}\n")
        print("\n".join("  " + x for x in app.log_tail(15)))
        print(f"\nFull log: {app.log_path}\nFix the problem and run sudo ./install.sh again.")
        return 1
    for w in warnings:
        print("Warning: " + w)
    result = app.run_dir / "result"
    try:
        print(result.read_text().rstrip())
        result.unlink()
    except OSError:
        print("Done.")
    return 0


def main():
    ap = argparse.ArgumentParser()
    for o in ("--run-dir", "--log", "--lock", "--engine"):
        ap.add_argument(o, required=True)
    ap.add_argument("--attach", action="store_true")
    o = ap.parse_args()
    probe = None
    if not o.attach:
        try:
            probe = json.loads((Path(o.run_dir) / "probe.json").read_text())
        except (OSError, ValueError):
            sys.exit(3)
    app = Installer(o.run_dir, o.log, o.lock, o.engine, o.attach, probe)
    app.run()
    if app.outcome is None and app.proc:
        print(f"The installation is still running. Show it again: sudo ./install.sh   Log: {app.log_path}")
        sys.exit(1)
    sys.exit(report(app))


if __name__ == "__main__":
    main()
