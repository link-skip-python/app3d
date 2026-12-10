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
        self.apply_fonts()
        self.root.bind("<Configure>", lambda e: self.wrap())
        self.refresh()
        self.pulse()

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
        c = self.bar
        c.delete("all")
        w = max(100, c.winfo_width())
        if not plan:
            return
        n = len(plan)
        gap = 6
        cell = (w - gap * (n - 1)) / n
        for i, item in enumerate(plan):
            x0 = i * (cell + gap)
            finished = item in done
            current = not finished and all(p in done for p in plan[:i])
            fill = GOOD if finished else (ACCENT if current else "#26303a")
            c.create_rectangle(x0, 4, x0 + cell, 22, fill=fill, outline="")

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
            self.root.destroy()
            os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)])

    def refresh(self):
        self.reload_if_changed()
        now = time.time()
        self.labels["clock"].configure(text=time.strftime("%H:%M") + "   •   Easy3D")
        try:
            with open(STATUS, encoding="utf-8") as f:
                st = json.load(f)
            changed = os.path.getmtime(STATUS)
        except (OSError, ValueError):
            st, changed = {}, None
        plan, done = st.get("plan") or [], st.get("done") or []
        phase = st.get("phase", "")
        if plan:
            phase += f"   {len([p for p in plan if p in done])} / {len(plan)} done"
        self.labels["phase"].configure(text=phase)
        self.draw_bar(plan, done)
        self.labels["task"].configure(text=st.get("task", "Waiting for Claude…"))
        self.labels["step"].configure(text=st.get("step", ""))
        since = st.get("step_since")
        if changed:
            stale = now - changed > 15 * 60
            text = f"on this step for {span(now - since)}   ·   updated {ago(now - changed)}" if since \
                else f"updated {ago(now - changed)}"
            self.labels["since"].configure(text=text + ("   (thinking / building)" if stale else ""),
                                           fg=WARN if stale else DIM)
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
        files = recent_files()
        if files:
            self.last_change = max(self.last_change, files[0][0])
        self.labels["files"].configure(
            text="Files just changed\n" + "\n".join(f"{ago(now - t):>12}   {name}" for t, name in files))
        log = git("log", "-3", "--format=%cr  ·  %<(48,trunc)%s")
        dirty = len([l for l in git("status", "--porcelain").splitlines() if l.strip()])
        self.labels["git"].configure(text=f"Uncommitted files: {dirty}\nLast commits:\n{log}")
        image = st.get("image")
        if image and os.path.exists(image):
            self.show_image(image)
            self.labels["caption"].configure(text=st.get("caption", ""))
            it = st.get("image_time")
            self.labels["image_time"].configure(text=f"rendered {ago(now - it)}" if it else "")
        self.root.after(3000, self.refresh)


if __name__ == "__main__":
    root = tk.Tk()
    Monitor(root)
    root.mainloop()
