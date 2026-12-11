"""Bedside monitor: a fullscreen, big-text view of what Claude is working on in this repo.

Shows:
  * the phase, its checklist and a progress bar
  * the task and the current step (and how long it has been going), from .claude-status.json
  * the latest picture Claude rendered to check its work, with a caption
  * a timeline of recent steps, finished items and notes (.claude-status-history.jsonl)
  * the files changed most recently, the latest commits and how many files are uncommitted
  * a heartbeat dot: green and pulsing while files are changing, dim when quiet

Claude updates it with tools/status.py. Keys: Esc / F11 toggle fullscreen, + / - text size, Q quits.
Run:  .venv\\Scripts\\pythonw.exe tools\\bedside_monitor.py
"""

import json
import math
import os
import subprocess
import threading
import sys
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATUS = os.path.join(ROOT, ".claude-status.json")
HISTORY = os.path.join(ROOT, ".claude-status-history.jsonl")
WATCH = ("src", "cpp/src", "cpp/include", "cpp/shaders", "cpp/bindings", "cpp/tests", "tests", "tools",
         "ROADMAP.md", "CMakeLists.txt")
SKIP_DIRS = {"__pycache__", "third_party", ".git", "build", "build-tests"}

BG, PANEL, FG, DIM, ACCENT, GOOD, WARN = "#0b0f14", "#141b23", "#f2f2f2", "#9aa7b4", "#ffb340", "#5fd38d", "#ff6b6b"
ICONS = {"step": "▸", "done": "✔", "image": "▣", "note": "•"}


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min ago"


def span(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s"
    if seconds < 3600:
        return f"{seconds // 60} min"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def recent_files(n=5):
    found = []
    for entry in WATCH:
        path = os.path.join(ROOT, entry)
        if os.path.isfile(path):
            found.append((os.path.getmtime(path), entry))
            continue
        for dirpath, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
            for f in files:
                if f.endswith((".pyc", ".spv")):
                    continue
                full = os.path.join(dirpath, f)
                try:
                    found.append((os.path.getmtime(full), os.path.relpath(full, ROOT).replace("\\", "/")))
                except OSError:
                    pass
    found.sort(reverse=True)
    return found[:n]


def history(n=6):
    try:
        with open(HISTORY, encoding="utf-8") as f:
            lines = f.readlines()[-200:]
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out[-n:]


def ci_poll(monitor):
    """Background thread: the latest GitHub Actions run, every 45 s (gh CLI; nothing if missing)."""
    while True:
        try:
            out = subprocess.run(["gh", "run", "list", "--limit", "1", "--json",
                                  "status,conclusion,displayTitle,createdAt,updatedAt"],
                                 cwd=ROOT, capture_output=True, text=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            runs = json.loads(out.stdout or "[]")
            monitor.ci = runs[0] if runs else None
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        time.sleep(45)


def iso_time(text):
    try:
        import calendar
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        return None


def today_stats():
    """(commits, lines added, lines removed) since midnight."""
    out = git("log", "--since=midnight", "--shortstat", "--format=format:@")
    commits = out.count("@")
    plus = minus = 0
    for line in out.splitlines():
        for part in line.split(","):
            part = part.strip()
            if "insertion" in part:
                plus += int(part.split()[0])
            elif "deletion" in part:
                minus += int(part.split()[0])
    return commits, plus, minus


def git(*args):
    try:
        out = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return out.stdout.strip()
    except Exception:   # noqa: BLE001 - the display just leaves the line empty
        return ""


class Monitor:
    def __init__(self, root):
        self.root = root
        self.scale = 1.0
        self.image_path = None
        self.photo = None
        self.last_change = 0.0
        self.tick = 0
        self.st, self.status_time, self.files = {}, None, []
        self.bar_shown = 0.0       # animated progress (items done, fractional)
        self.dirty_shown = 0.0     # animated uncommitted-files count
        self.dirty, self.log = 0, ""
        self.ci = None             # latest CI run (ci_poll thread)
        self.today = (0, 0, 0)     # commits, +lines, -lines today
        self.today_shown = [0.0, 0.0, 0.0]
        self.code_time = os.path.getmtime(os.path.abspath(__file__))
        root.title("What Claude is doing")
        root.configure(bg=BG)
        root.attributes("-fullscreen", True)
        root.bind("<Escape>", lambda e: self.toggle())
        root.bind("<F11>", lambda e: self.toggle())
        root.bind("<plus>", lambda e: self.zoom(1.1))
        root.bind("<equal>", lambda e: self.zoom(1.1))
        root.bind("<minus>", lambda e: self.zoom(1 / 1.1))
        root.bind("q", lambda e: root.destroy())
        root.bind("Q", lambda e: root.destroy())
        self.labels = {}

        top = tk.Frame(root, bg=BG)
        top.pack(fill="x", padx=40, pady=(20, 0))
        self.beat = tk.Canvas(top, width=34, height=34, bg=BG, highlightthickness=0)
        self.beat.pack(side="left", padx=(0, 14))
        self._label(top, "clock", DIM, 24, "normal", side="left")
        self._label(top, "ci", DIM, 20, "bold", side="left", padx=(30, 0))
        self._label(top, "phase", ACCENT, 24, "bold", side="right")
        self.bar = tk.Canvas(root, height=26, bg=BG, highlightthickness=0)
        self.bar.pack(fill="x", padx=40, pady=(10, 0))

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=40, pady=14)
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        self.right = tk.Frame(body, bg=PANEL, width=560)
        self.right.pack(side="right", fill="y", padx=(24, 0))
        self.right.pack_propagate(False)

        for key, color, size, weight in (
            ("task", ACCENT, 28, "bold"),
            ("step", FG, 40, "bold"),
            ("since", DIM, 20, "normal"),
            ("live", GOOD, 22, "bold"),
            ("said", FG, 18, "normal"),
            ("plan", FG, 20, "normal"),
            ("timeline_title", GOOD, 22, "bold"),
            ("timeline", FG, 18, "normal"),
        ):
            self._label(left, key, color, size, weight, fill="x", pady=(8, 0))
        self.picture = tk.Label(self.right, bg=PANEL)
        self.picture.pack(padx=14, pady=(14, 6))
        self._label(self.right, "caption", FG, 20, "bold", fill="x", padx=14)
        self._label(self.right, "image_time", DIM, 16, "normal", fill="x", padx=14)
        self._label(self.right, "files", DIM, 15, "normal", fill="x", padx=14, pady=(18, 0))
        self._label(self.right, "git", DIM, 15, "normal", fill="x", padx=14, pady=(10, 0))
        self._label(self.right, "today", GOOD, 17, "bold", fill="x", padx=14, pady=(10, 0))
        self.apply_fonts()
        self.root.bind("<Configure>", lambda e: self.wrap())
        threading.Thread(target=ci_poll, args=(self,), daemon=True).start()
        self.refresh()
        self.pulse()
        self.animate()

    def set(self, key, **kw):
        """Configure a label only when something changed (the animation runs at 30 fps)."""
        lbl = self.labels[key]
        if any(str(lbl.cget(k)) != str(v) for k, v in kw.items()):
            lbl.configure(**kw)

    def _label(self, parent, key, color, size, weight, **pack):
        lbl = tk.Label(parent, bg=parent.cget("bg"), fg=color, justify="left", anchor="w")
        lbl.base = (size, weight)
        pack.setdefault("side", "top")
        lbl.pack(**pack)
        self.labels[key] = lbl
        return lbl

    def toggle(self):
        self.root.attributes("-fullscreen", not self.root.attributes("-fullscreen"))

    def zoom(self, f):
        self.scale = max(0.4, min(3.0, self.scale * f))
        self.apply_fonts()

    def apply_fonts(self):
        for lbl in self.labels.values():
            size, weight = lbl.base
            lbl.configure(font=("Segoe UI", int(size * self.scale), weight))

    def wrap(self):
        width = max(300, self.root.winfo_width() - 700)
        for key, lbl in self.labels.items():
            lbl.configure(wraplength=520 if key in ("caption", "image_time", "files", "git") else width)

    # -- pieces ----------------------------------------------------------------------------------
    def pulse(self):
        """Heartbeat: green and breathing while files are changing, dim grey when quiet."""
        self.tick += 1
        busy = time.time() - self.last_change < 90
        c = self.beat
        c.delete("all")
        if busy:
            r = 9 + 5 * (0.5 + 0.5 * math.sin(self.tick * 0.35))
            c.create_oval(17 - r - 4, 17 - r - 4, 17 + r + 4, 17 + r + 4, fill="#1d3b2a", outline="")
            c.create_oval(17 - r, 17 - r, 17 + r, 17 + r, fill=GOOD, outline="")
        else:
            c.create_oval(9, 9, 25, 25, fill="#3a4550", outline="")
        self.root.after(80, self.pulse)

    def draw_bar(self, plan, done):
        """Segments per item: finished ones fill in smoothly (bar_shown eases toward the count) and
        the one being worked on shimmers."""
        c = self.bar
        c.delete("all")
        w = max(100, c.winfo_width())
        if not plan:
            return
        n = len(plan)
        gap = 6
        cell = (w - gap * (n - 1)) / n
        count = len([p for p in plan if p in done])
        cur = next((i for i, p in enumerate(plan) if p not in done), None)
        for i, item in enumerate(plan):
            x0 = i * (cell + gap)
            c.create_rectangle(x0, 4, x0 + cell, 22, fill="#26303a", outline="")
            fill = max(0.0, min(1.0, self.bar_shown - i))
            if fill > 0:
                c.create_rectangle(x0, 4, x0 + cell * fill, 22, fill=GOOD, outline="")
            if i == cur and self.bar_shown >= count - 0.01:
                glow = 0.55 + 0.45 * math.sin(self.tick * 0.12)
                r, g, b = 0xff, int(0x80 + 0x33 * glow), int(0x20 + 0x20 * glow)
                c.create_rectangle(x0, 4, x0 + cell, 22, fill=f"#{r:02x}{g:02x}{b:02x}", outline="")
                sweep = (self.tick * 6) % (cell + 80) - 40   # a light sweeping across it
                c.create_rectangle(x0 + max(0, sweep), 4, x0 + min(cell, sweep + 40), 22, fill="#ffd38a", outline="")

    def animate(self):
        """30 fps: ease the bar and counters, tick every clock and 'ago' label each second."""
        now = time.time()
        st = self.st
        plan, done = st.get("plan") or [], st.get("done") or []
        target = len([p for p in plan if p in done])
        self.bar_shown += (target - self.bar_shown) * 0.08
        if abs(target - self.bar_shown) < 0.002:
            self.bar_shown = float(target)
        self.dirty_shown += (self.dirty - self.dirty_shown) * 0.15
        if abs(self.dirty - self.dirty_shown) < 0.05:
            self.dirty_shown = float(self.dirty)
        self.draw_bar(plan, done)
        phase = st.get("phase", "")
        if plan:
            phase += f"   {self.bar_shown:.0f} / {len(plan)} done   ({100 * self.bar_shown / len(plan):.0f}%)"
        self.set("phase", text=phase)
        self.set("clock", text=time.strftime("%H:%M:%S") + "   •   Easy3D")
        live = getattr(self, "live", None) or {}
        if live.get("action"):
            age = now - float(live.get("log_time", now))
            dot = "●" if int(now * 2) % 2 or age > 120 else "○"
            self.set("live", text=f"{dot} LIVE  {live['action']}   ·   {ago(age)}")
            self.set("said", text=("“" + live["said"] + "”") if live.get("said") else "")
        else:
            self.set("live", text="")
            self.set("said", text="")
        since = st.get("step_since")
        if self.status_time:
            stale = now - self.status_time > 15 * 60
            text = (f"on this step for {span(now - since)}   ·   updated {ago(now - self.status_time)}" if since
                    else f"updated {ago(now - self.status_time)}")
            self.set("since", text=text + ("   (thinking / building)" if stale else ""),
                                           fg=WARN if stale else DIM)
        it = st.get("image_time")
        self.set("image_time", text=f"rendered {ago(now - it)}" if it and st.get("image") else "")
        self.set("files", 
            text="Files just changed\n" + "\n".join(f"{ago(now - t):>12}   {name}" for t, name in self.files))
        self.set("git", text=f"Uncommitted files: {self.dirty_shown:.0f}\nLast commits:\n{self.log}")
        self.show_ci(now)
        for k in range(3):   # ease the day's counters toward their values
            self.today_shown[k] += (self.today[k] - self.today_shown[k]) * 0.06
            if abs(self.today[k] - self.today_shown[k]) < 0.5:
                self.today_shown[k] = float(self.today[k])
        c, a, r = self.today_shown
        self.set("today", text=f"Today:  {c:.0f} commits   +{a:,.0f}  −{r:,.0f} lines")
        self.root.after(33, self.animate)

    def show_ci(self, now):
        run = self.ci
        if not run:
            self.set("ci", text="")
            return
        title = run.get("displayTitle", "")[:38]
        start = iso_time(run.get("createdAt"))
        if run.get("status") != "completed":
            dots = "◐◓◑◒"[int(now * 4) % 4]
            took = f"  {span(now - start)}" if start else ""
            self.set("ci", text=f"{dots} CI building{took}  ·  {title}", fg=WARN)
        else:
            ok = run.get("conclusion") == "success"
            end = iso_time(run.get("updatedAt"))
            when = f"  {ago(now - end)}" if end else ""
            self.set("ci", text=f"{'✔ CI passed' if ok else '✘ CI ' + str(run.get('conclusion'))}{when}  ·  {title}",
                     fg=GOOD if ok else WARN)

    def show_image(self, path):
        if path == self.image_path:
            return
        self.image_path = path
        try:
            img = tk.PhotoImage(file=path)
        except (tk.TclError, OSError):
            self.picture.configure(image="", text="")
            self.photo = None
            return
        box_w, box_h = 530, max(240, self.root.winfo_height() - 560)
        f = max(1, math.ceil(max(img.width() / box_w, img.height() / box_h)))
        if f > 1:
            img = img.subsample(f, f)
        elif img.width() * 2 <= box_w and img.height() * 2 <= box_h:
            img = img.zoom(2, 2)
        self.photo = img
        self.picture.configure(image=img)

    def reload_if_changed(self):
        """Claude improves this monitor as it works: restart on a new version of this file."""
        try:
            t = os.path.getmtime(os.path.abspath(__file__))
        except OSError:
            return
        if t != self.code_time:
            try:
                compile(open(os.path.abspath(__file__), encoding="utf-8").read(), __file__, "exec")
            except SyntaxError:
                return   # half-written: try again next time
            # a new process (os.execv does not quote paths with spaces on Windows), then go
            subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=ROOT,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            self.root.destroy()
            sys.exit(0)

    def refresh(self):
        self.reload_if_changed()
        try:
            with open(STATUS, encoding="utf-8") as f:
                st = json.load(f)
            changed = os.path.getmtime(STATUS)
        except (OSError, ValueError):
            st, changed = {}, None
        self.st, self.status_time = st, changed
        try:
            with open(os.path.join(ROOT, ".claude-live.json"), encoding="utf-8") as f:
                self.live = json.load(f)
        except (OSError, ValueError):
            self.live = None
        plan, done = st.get("plan") or [], st.get("done") or []
        self.labels["task"].configure(text=st.get("task", "Waiting for Claude…"))
        self.labels["step"].configure(text=st.get("step", ""))
        if plan:
            rows = []
            for i, item in enumerate(plan):
                mark = "✔" if item in done else ("▶" if all(p in done for p in plan[:i]) else "○")
                rows.append(f"{mark}  {item}")
            self.labels["plan"].configure(text="\n".join(rows))
        else:
            self.labels["plan"].configure(text="")
        events = history()
        self.labels["timeline_title"].configure(text="Timeline" if events else "")
        self.labels["timeline"].configure(text="\n".join(
            f"{time.strftime('%H:%M', time.localtime(e['t']))}  {ICONS.get(e.get('kind'), '•')}  {e.get('text', '')}"
            for e in reversed(events)))
        self.files = recent_files()
        if self.files:
            self.last_change = max(self.last_change, self.files[0][0])
        self.log = git("log", "-3", "--format=%cr  ·  %<(48,trunc)%s")
        self.dirty = len([l for l in git("status", "--porcelain").splitlines() if l.strip()])
        self.refresh_n = getattr(self, "refresh_n", 0) + 1
        if self.refresh_n % 20 == 1:     # every ~30 s
            self.today = today_stats()
        image = st.get("image")
        if image and os.path.exists(image):
            self.show_image(image)
            self.labels["caption"].configure(text=st.get("caption", ""))
        self.root.after(1500, self.refresh)


if __name__ == "__main__":
    root = tk.Tk()
    Monitor(root)
    root.mainloop()
