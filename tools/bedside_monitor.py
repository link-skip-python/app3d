"""Bedside monitor: a fullscreen, big-text view of what Claude is working on in this repo.

Shows:
  * the task and the current step, from .claude-status.json (Claude writes it as it works)
  * the files changed most recently (with how long ago)
  * the latest commits and how many files are uncommitted

Keys: Esc / F11 toggle fullscreen, + / - text size, Q quits.
Run:  .venv\\Scripts\\pythonw.exe tools\\bedside_monitor.py
"""

import json
import os
import subprocess
import time
import tkinter as tk

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATUS = os.path.join(ROOT, ".claude-status.json")
WATCH = ("src", "cpp/src", "cpp/include", "cpp/shaders", "cpp/bindings", "cpp/tests", "tests", "tools",
         "ROADMAP.md", "CMakeLists.txt")
SKIP_DIRS = {"__pycache__", "third_party", ".git", "build", "build-tests"}

BG, FG, DIM, ACCENT, GOOD, WARN = "#0b0f14", "#f2f2f2", "#9aa7b4", "#ffb340", "#5fd38d", "#ff6b6b"


def ago(seconds):
    seconds = max(0, int(seconds))
    if seconds < 60:
        return f"{seconds} s ago"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min ago"


def recent_files(n=6):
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
        for key, color, size, weight in (
            ("clock", DIM, 26, "normal"),
            ("task", ACCENT, 46, "bold"),
            ("step", FG, 60, "bold"),
            ("since", DIM, 28, "normal"),
            ("files_title", GOOD, 34, "bold"),
            ("files", FG, 30, "normal"),
            ("git", DIM, 28, "normal"),
        ):
            lbl = tk.Label(root, bg=BG, fg=color, justify="left", anchor="w")
            lbl.base = (size, weight)
            lbl.pack(fill="x", padx=50, pady=(14, 0))
            self.labels[key] = lbl
        self.apply_fonts()
        self.root.bind("<Configure>", lambda e: self.wrap())
        self.refresh()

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
        width = max(300, self.root.winfo_width() - 100)
        for lbl in self.labels.values():
            lbl.configure(wraplength=width)

    def refresh(self):
        now = time.time()
        self.labels["clock"].configure(text=time.strftime("%H:%M") + "   •   Easy3D")
        try:
            with open(STATUS, encoding="utf-8") as f:
                st = json.load(f)
            changed = os.path.getmtime(STATUS)
        except (OSError, ValueError):
            st, changed = {}, None
        self.labels["task"].configure(text=st.get("task", "Waiting for Claude…"))
        self.labels["step"].configure(text=st.get("step", ""))
        if changed:
            stale = now - changed > 15 * 60
            self.labels["since"].configure(text=f"updated {ago(now - changed)}" + ("  (thinking / building)" if stale else ""),
                                           fg=WARN if stale else DIM)
        files = recent_files()
        self.labels["files_title"].configure(text="Files just changed")
        self.labels["files"].configure(text="\n".join(f"{ago(now - t):>12}   {name}" for t, name in files) or "—")
        log = git("log", "-3", "--format=%cr  ·  %s")
        dirty = len([l for l in git("status", "--porcelain").splitlines() if l.strip()])
        self.labels["git"].configure(text=f"Uncommitted files: {dirty}\nLast commits:\n{log}")
        self.root.after(3000, self.refresh)


if __name__ == "__main__":
    root = tk.Tk()
    Monitor(root)
    root.mainloop()
