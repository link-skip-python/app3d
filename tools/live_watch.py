"""Feed the bedside monitor a LIVE line: what Claude is doing right now.

Reads the newest Claude Code session log for this project every few seconds and writes the latest
action (a command's description, the file being edited, a short line of what Claude said) to
.claude-live.json, which tools/bedside_monitor.py shows under the step. Only those short
descriptions are copied: no command text, file contents or tool output.

    python tools/live_watch.py            # runs until stopped
    python tools/live_watch.py --once     # one update (tests)
"""

import glob
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE = os.path.join(ROOT, ".claude-live.json")


def project_dir():
    slug = "".join(c if c.isalnum() else "-" for c in ROOT)
    base = os.path.join(os.path.expanduser("~"), ".claude", "projects")
    for cand in (slug, slug[0].lower() + slug[1:], slug[0].upper() + slug[1:]):
        p = os.path.join(base, cand)
        if os.path.isdir(p):
            return p
    return None


def newest_log():
    d = project_dir()
    logs = glob.glob(os.path.join(d, "*.jsonl")) if d else []
    return max(logs, key=os.path.getmtime) if logs else None


def _tail_lines(path, size=400_000):
    with open(path, "rb") as f:
        f.seek(0, 2)
        n = f.tell()
        f.seek(max(0, n - size))
        data = f.read().decode("utf-8", "replace")
    lines = data.splitlines()
    return lines[1:] if n > size else lines


def describe(block):
    """A short, safe line for one tool_use block."""
    name = block.get("name", "")
    inp = block.get("input") or {}
    base = lambda p: os.path.basename(str(p or "")) or "a file"   # noqa: E731
    if name in ("Bash", "PowerShell"):
        return "Running: " + (inp.get("description") or "a command")
    if name == "Edit":
        return "Editing " + base(inp.get("file_path"))
    if name == "Write":
        return "Writing " + base(inp.get("file_path"))
    if name == "Read":
        p = str(inp.get("file_path") or "")
        return ("Looking at a render: " if p.lower().endswith((".png", ".jpg")) else "Reading ") + base(p)
    if name in ("Grep", "Glob"):
        return "Searching the code"
    if name.startswith("mcp__"):
        return "Using " + name.split("__")[-1]
    return "Using " + name if name else ""


def latest(path):
    """(time, text, said) of the newest action in the log."""
    action, said, t = "", "", None
    for line in reversed(_tail_lines(path)):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        msg = e.get("message") or {}
        if e.get("type") != "assistant" or not isinstance(msg.get("content"), list):
            continue
        for block in reversed(msg["content"]):
            if block.get("type") == "tool_use" and not action:
                action = describe(block)
                t = e.get("timestamp")
            elif block.get("type") == "text" and not said and block.get("text", "").strip():
                said = block["text"].strip().splitlines()[0][:160]
        if action and said:
            break
    return t, action, said


def update():
    path = newest_log()
    if path is None:
        return None
    t, action, said = latest(path)
    out = {"t": time.time(), "action": action, "said": said, "log_time": os.path.getmtime(path)}
    tmp = LIVE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f)
    os.replace(tmp, LIVE)
    return out


def main():
    once = "--once" in sys.argv
    while True:
        try:
            update()
        except OSError:
            pass
        if once:
            return
        time.sleep(5)


if __name__ == "__main__":
    main()
