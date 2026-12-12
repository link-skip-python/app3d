"""The Chat panel's engine: a Claude Code session running in the background.

Easy3D starts the user's own ``claude`` CLI in print mode with streaming JSON in and out,
so the chat uses their Claude Code login (no API key). The session gets only Easy3D's
MCP tools (``--tools ""`` turns off Claude Code's file and shell tools), through the same
bridge external agents use (agent/bridge.py), so everything the chat does runs through the
operator system: undo, the Info log and destructive-action approval all work as usual.

``parse(line)`` turns one line of Claude Code's output into simple chat events and has no
Qt types (tested on its own). ``ChatSession`` owns the process.
"""

import json
import os
import shutil
import sys
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from .. import APP_NAME

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Easy3D")
CHAT_DIR = os.path.join(STATE_DIR, "chat")           # the session's working folder (no project files)
MCP_FILE = os.path.join(STATE_DIR, "chat_mcp.json")
SERVER = "easy3d"

SYSTEM_PROMPT = (
    f"You are the assistant in {APP_NAME}'s Chat panel. The user sees the 3D viewport next to this chat "
    "and watches your changes happen live. Do what they ask with the easy3d tools (every operator is a tool; "
    "read_guide('getting_started') explains the basics). Check visual results with screenshot, render_views or "
    "render_preview (the scene camera's actual shot) "
    "before saying a task is done. Keep replies short and plain: say what you made or changed, not how the "
    "tools work. Destructive tools ask the user in the app; if they decline, do not retry. To put something "
    "in a human's hand use human_hold (it fits the fingers to the object); never just move an object next to a "
    "hand and assume it is held. If a tool result has a GRIP CHECK warning, fix it before going on. Pose humans by goal (human_pose_preset, "
    "human_reach, human_look_at, human_aim; animate them with human_act steps) rather than by bone angles, point cameras with camera_frame, light subjects with light_rig, and put things on or next to "
    "each other with object_place. Run scene_check before saying a "
    "scene is done, and fix what it finds. When a choice is really the user's (a style, which of several "
    "looks), ask with ask_user, which shows them a popup with options, instead of guessing."
)


# -- events -----------------------------------------------------------------------------
@dataclass
class Event:
    kind: str                     # session | text | text_done | tool | tool_result | done | error | status
    text: str = ""
    data: dict = field(default_factory=dict)


def _short_tool(name):
    prefix = f"mcp__{SERVER}__"
    return name[len(prefix):] if name.startswith(prefix) else name


def _result_text(content):
    if isinstance(content, str):
        return content
    parts = []
    for c in content or ():
        if c.get("type") == "text":
            parts.append(c.get("text", ""))
        elif c.get("type") == "image":
            parts.append("[image]")
    return "\n".join(parts)


def parse(line):
    """Chat events for one line of ``claude --output-format stream-json`` output."""
    line = line.strip()
    if not line:
        return []
    try:
        d = json.loads(line)
    except ValueError:
        return [Event("status", line[:300])]
    t = d.get("type")
    if t == "system" and d.get("subtype") == "init":
        tools = [_short_tool(n) for n in d.get("tools", []) if n.startswith(f"mcp__{SERVER}__")]
        servers = {s.get("name"): s.get("status") for s in d.get("mcp_servers", [])}
        return [Event("session", d.get("session_id", ""), {"model": d.get("model"), "tools": tools,
                                                           "mcp": servers.get(SERVER)})]
    if t == "stream_event":
        ev = d.get("event") or {}
        if ev.get("type") == "content_block_delta" and (ev.get("delta") or {}).get("type") == "text_delta":
            if d.get("parent_tool_use_id"):
                return []
            return [Event("text", ev["delta"].get("text", ""))]
        return []
    if t == "assistant":
        if d.get("parent_tool_use_id"):
            return []
        out = []
        for block in (d.get("message") or {}).get("content", []):
            if block.get("type") == "text":
                out.append(Event("text_done", block.get("text", "")))
            elif block.get("type") == "tool_use":
                out.append(Event("tool", _short_tool(block.get("name", "")),
                                 {"id": block.get("id"), "input": block.get("input") or {}}))
        return out
    if t == "user":
        out = []
        content = (d.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else ():
            if block.get("type") == "tool_result":
                out.append(Event("tool_result", _result_text(block.get("content")),
                                 {"id": block.get("tool_use_id"), "error": bool(block.get("is_error"))}))
        return out
    if t == "result":
        if d.get("is_error") or d.get("subtype") not in (None, "success"):
            msg = d.get("result") or d.get("subtype") or "The request failed."
            return [Event("error", str(msg), d)]
        return [Event("done", d.get("result") or "", {"turns": d.get("num_turns"), "ms": d.get("duration_ms")})]
    return []


def user_line(text):
    return json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n"


# -- finding and starting claude ------------------------------------------------------------
def find_claude():
    """The Claude Code executable, preferring the real binary over npm's .cmd wrapper
    (so stopping the chat stops Claude itself). ``EASY3D_CLAUDE`` overrides."""
    override = os.environ.get("EASY3D_CLAUDE")
    if override:
        return override if os.path.exists(override) else shutil.which(override)
    found = shutil.which("claude")
    if found and sys.platform == "win32" and not found.lower().endswith(".exe"):     # npm's claude.cmd
        exe = os.path.join(os.path.dirname(found), "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe")
        if os.path.exists(exe):
            return exe
    if found:
        return found
    for guess in (os.path.join(os.path.expanduser("~"), ".local", "bin", "claude.exe"),
                  os.path.join(os.path.expanduser("~"), ".local", "bin", "claude"),
                  os.path.join(os.path.expanduser("~"), ".claude", "local", "claude")):
        if os.path.exists(guess):
            return guess
    return None


def write_mcp_config(python=None):
    """The MCP config the chat session loads: just Easy3D's bridge."""
    os.makedirs(STATE_DIR, exist_ok=True)
    from .. import runtime
    cmd = runtime.bridge_command()
    if python and not runtime.FROZEN:
        cmd[0] = python
    cfg = {"mcpServers": {SERVER: {"type": "stdio", "command": cmd[0], "args": cmd[1:]}}}
    with open(MCP_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=1)
    return MCP_FILE


def claude_args(resume=None, model=None):
    args = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
            "--include-partial-messages", "--tools", "", "--strict-mcp-config", "--mcp-config", write_mcp_config(),
            "--allowedTools", f"mcp__{SERVER}", "--append-system-prompt", SYSTEM_PROMPT]
    if resume:
        args += ["--resume", resume]
    if model:
        args += ["--model", model]
    return args


# -- the session (Qt) -------------------------------------------------------------------------
class ChatSession(QObject):
    """One background Claude Code process; messages go in on stdin, events come out."""

    event = Signal(object)          # Event
    busy_changed = Signal(bool)

    def __init__(self, parent=None, program=None):
        super().__init__(parent)
        self.program = program
        self.session_id = None
        self.proc = None
        self.busy = False
        self._buf = b""
        self._stopping = False

    # -- lifecycle ------------------------------------------------------------------
    def available(self):
        return bool(self.program or find_claude())

    def _start(self):
        program = self.program or find_claude()
        if not program:
            raise FileNotFoundError(
                "Claude Code was not found. Install it (https://claude.com/claude-code), sign in once by "
                "running 'claude' in a terminal, then try again.")
        os.makedirs(CHAT_DIR, exist_ok=True)
        p = QProcess(self)
        env = QProcessEnvironment.systemEnvironment()
        env.remove("PYTEST_CURRENT_TEST")
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(CHAT_DIR)
        p.setProgram(program)
        p.setArguments(claude_args(resume=self.session_id))
        p.readyReadStandardOutput.connect(self._on_stdout)
        p.readyReadStandardError.connect(self._on_stderr)
        p.finished.connect(self._on_finished)
        p.errorOccurred.connect(self._on_error)
        self._buf = b""
        self._stopping = False
        p.start()
        self.proc = p

    def send(self, text):
        """Send one user message (starts Claude Code on first use)."""
        text = text.strip()
        if not text:
            return
        if self.proc is None or self.proc.state() == QProcess.ProcessState.NotRunning:
            try:
                self._start()
            except FileNotFoundError as exc:
                self.event.emit(Event("error", str(exc)))
                return
        self.proc.write(user_line(text).encode("utf-8"))
        self._set_busy(True)

    def stop(self):
        """Stop the current reply. The conversation continues with the next message."""
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            self._stopping = True
            self.proc.kill()
            self.proc.waitForFinished(3000)
        self._set_busy(False)

    def reset(self):
        """Start a new conversation."""
        self.stop()
        self.session_id = None

    def close(self):
        if self.proc is not None and self.proc.state() != QProcess.ProcessState.NotRunning:
            self.proc.closeWriteChannel()
            if not self.proc.waitForFinished(2000):
                self.proc.kill()
                self.proc.waitForFinished(2000)

    # -- process output -----------------------------------------------------------------
    def _set_busy(self, busy):
        if busy != self.busy:
            self.busy = busy
            self.busy_changed.emit(busy)

    def _on_stdout(self):
        self._buf += bytes(self.proc.readAllStandardOutput())
        while b"\n" in self._buf:
            line, self._buf = self._buf.split(b"\n", 1)
            for ev in parse(line.decode("utf-8", "replace")):
                if ev.kind == "session" and ev.text:
                    self.session_id = ev.text
                if ev.kind in ("done", "error"):
                    self._set_busy(False)
                self.event.emit(ev)

    def _on_stderr(self):
        msg = bytes(self.proc.readAllStandardError()).decode("utf-8", "replace").strip()
        if msg:
            self.event.emit(Event("status", msg[-500:]))

    def _on_finished(self, code, _status):
        if self.busy and not self._stopping:
            self.event.emit(Event("error", f"Claude Code stopped unexpectedly (exit code {code})."))
        self._set_busy(False)

    def _on_error(self, err):
        if err == QProcess.ProcessError.FailedToStart:
            self.event.emit(Event("error", f"Could not start Claude Code ({self.proc.program()})."))
            self._set_busy(False)
