"""Chat panel: talk to Claude inside Easy3D.

Messages go to a Claude Code session running in the background (agent/chat.py), signed in
with the user's own Claude Code login, so there is no API key to set up. Claude works through
Easy3D's tools, and the user watches the scene change in the viewport while the reply streams in.
"""

import html
import json

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QLayout, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from ...agent.chat import ChatSession
from .. import theme
from ..widgets import EditorHeader

SUGGESTIONS = (
    "Make a city street with 10 people walking",
    "Make a quiet road at sunset with a few street lights",
    "Build a small room with a table, a lamp and soft light",
    "Make the selected object look like gold",
)

TOOL_WORDS = {"screenshot": "Looking at the viewport", "render_views": "Looking from several angles",
              "get_scene": "Reading the scene", "read_guide": "Reading a guide", "list_guides": "Checking the guides",
              "list_presets": "Looking through presets", "render_passes": "Measuring the scene"}


def _args_preview(args, limit=70):
    if not args:
        return ""
    parts = []
    for k, v in args.items():
        v = json.dumps(v) if not isinstance(v, str) else v
        parts.append(f"{k}={v}")
    s = ", ".join(parts)
    return s if len(s) <= limit else s[:limit - 1] + "…"


class _Bubble(QLabel):
    def __init__(self, text="", role="assistant"):
        super().__init__()
        self.setWordWrap(True)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                     | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.setOpenExternalLinks(True)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        if role == "user":
            self.setTextFormat(Qt.TextFormat.PlainText)
            self.setStyleSheet(f"background:{theme.WIDGET}; color:{theme.TEXT}; border-radius:9px; padding:7px 10px;")
        elif role == "error":
            self.setTextFormat(Qt.TextFormat.PlainText)
            self.setStyleSheet("color:#ff8a80; padding:4px 2px;")
        else:
            self.setTextFormat(Qt.TextFormat.MarkdownText)
            self.setStyleSheet(f"color:{theme.TEXT}; padding:2px 2px;")
        self.setText(text)


class _ToolRow(QLabel):
    """One tool call: '⚙ Adding object · kind=CUBE', then ✓ / ✗ when it finishes."""

    def __init__(self, name, args):
        super().__init__()
        self.name, self.args = name, args
        self.setTextFormat(Qt.TextFormat.RichText)
        self.setWordWrap(True)
        self.setStyleSheet(f"color:{theme.TEXT_DIM}; padding:1px 4px; font-size:11px;")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.setToolTip(f"{name}\n{json.dumps(args, indent=1)}" if args else name)
        self._render("…")

    def _render(self, mark, color=None):
        label = TOOL_WORDS.get(self.name, self.name.replace("_", " "))
        preview = _args_preview(self.args)
        tail = f' <span style="color:#777">· {html.escape(preview)}</span>' if preview else ""
        m = f'<span style="color:{color}">{mark}</span>' if color else mark
        self.setText(f"⚙ {html.escape(label)}{tail}  {m}")

    def finish(self, text, error):
        self._render("✗" if error else "✓", "#ff8a80" if error else "#8fd18f")
        tip = self.toolTip() + "\n\n" + (text[:1500] if text else "")
        self.setToolTip(tip.strip())


class _Suggestion(QLabel):
    """A clickable example prompt that wraps on a narrow panel (a button would not)."""
    clicked = Signal()

    def __init__(self, text):
        super().__init__(text)
        self.setWordWrap(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        self.setStyleSheet(f"QLabel {{ background:{theme.WIDGET}; color:{theme.TEXT}; border-radius:4px; "
                           f"padding:5px 8px; }} QLabel:hover {{ background:{theme.WIDGET_HOVER}; }}")

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton and self.rect().contains(e.position().toPoint()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class _Body(QWidget):
    """The message column. Its height is the wrapped height at the current width; the default
    minimum (every label wrapped as narrow as it can go) left a big blank gap at the bottom that
    the auto-scroll jumped into."""

    def minimumSizeHint(self):
        return QSize(0, 0)


class _Input(QPlainTextEdit):
    submit = Signal()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (e.modifiers() & Qt.KeyboardModifier.ShiftModifier):
            self.submit.emit()
            return
        super().keyPressEvent(e)


class ChatPanel(QWidget):
    def __init__(self, ctx=None, session=None, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.session = session or ChatSession(self)
        self.session.event.connect(self._on_event)
        self.session.busy_changed.connect(self._on_busy)
        self._reply = None          # the assistant bubble being streamed
        self._reply_text = ""
        self._tools = {}            # tool_use id -> _ToolRow

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        h = EditorHeader()
        title = QLabel("✦  Chat with Claude")
        title.setStyleSheet("font-weight:600;")
        h.add(title)
        h.add_stretch()
        self.new_btn = QPushButton("New chat")
        self.new_btn.setToolTip("Start a fresh conversation")
        self.new_btn.clicked.connect(self.new_chat)
        h.add(self.new_btn)
        lay.addWidget(h)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = _Body()
        self.messages = QVBoxLayout(body)
        self.messages.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.messages.setContentsMargins(10, 10, 10, 10)
        self.messages.setSpacing(8)
        self.messages.addStretch(1)
        self.scroll.setWidget(body)
        self._follow = True        # keep the newest message in view, unless the user scrolled up to read
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(self._stick_to_bottom)
        bar.valueChanged.connect(lambda v: setattr(self, "_follow", v >= bar.maximum() - 24))
        lay.addWidget(self.scroll, 1)

        self.status = QLabel("")
        self.status.setStyleSheet(f"color:{theme.TEXT_DIM}; padding:2px 10px; font-size:11px;")
        lay.addWidget(self.status)

        box = QWidget()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(8, 6, 8, 8)
        bl.setSpacing(6)
        self.input = _Input()
        self.input.setPlaceholderText("Ask Claude to build, change or explain something…  (Enter to send)")
        self.input.setFixedHeight(64)
        self.input.submit.connect(self.send)
        bl.addWidget(self.input, 1)
        self.send_btn = QPushButton("Send")
        self.send_btn.setMinimumWidth(64)
        self.send_btn.clicked.connect(self._send_or_stop)
        bl.addWidget(self.send_btn, 0, Qt.AlignmentFlag.AlignBottom)
        lay.addWidget(box)

        self._dots = 0
        self._spinner = QTimer(self)
        self._spinner.timeout.connect(self._tick)
        self._welcome()

    # -- conversation ------------------------------------------------------------------------
    def _welcome(self):
        self._welcome_box = QWidget()
        wl = QVBoxLayout(self._welcome_box)
        wl.setContentsMargins(0, 0, 0, 0)
        hint = QLabel("Ask for anything you would do by hand. Claude uses Easy3D's tools, so you can watch it "
                      "work in the viewport and undo anything it does.\n\nIt runs on your Claude Code sign-in "
                      "(no API key).")
        hint.setWordWrap(True)
        hint.setStyleSheet(f"color:{theme.TEXT_DIM};")
        wl.addWidget(hint)
        for s in SUGGESTIONS:
            b = _Suggestion(s)
            b.clicked.connect(lambda _=False, t=s: self.send(t))
            wl.addWidget(b)
        self._add(self._welcome_box)

    def _add(self, w, align=None):
        if align is not None:
            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            if align == "right":
                row.addStretch(1)
            row.addWidget(w, 6)
            if align == "left":
                row.addStretch(1)
            holder = QWidget()
            holder.setLayout(row)
            w = holder
        self.messages.insertWidget(self.messages.count() - 1, w)
        return w

    def send(self, text=None):
        text = (text if isinstance(text, str) else self.input.toPlainText()).strip()
        if not text or self.session.busy:
            return
        if self._welcome_box is not None:
            self._welcome_box.hide()
            self._welcome_box.deleteLater()
            self._welcome_box = None
        self.input.clear()
        self._add(_Bubble(text, "user"), "right")
        self._follow = True
        self._reply, self._reply_text = None, ""
        self.session.send(text)

    def _send_or_stop(self):
        if self.session.busy:
            self.session.stop()
            self._add(_Bubble("Stopped.", "error"))
        else:
            self.send()

    def new_chat(self):
        self.session.reset()
        while self.messages.count() > 1:
            item = self.messages.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._reply, self._reply_text, self._tools = None, "", {}
        self.status.setText("")
        self._welcome()

    def shutdown(self):
        self.session.close()

    # -- events from Claude --------------------------------------------------------------------
    def _on_event(self, ev):
        if ev.kind == "session":
            mcp = ev.data.get("mcp")
            if mcp and mcp != "connected":
                self._add(_Bubble(f"Easy3D's tools did not connect ({mcp}).", "error"))
        elif ev.kind == "text":
            if self._reply is None:
                self._reply = _Bubble("", "assistant")
                self._add(self._reply)
            self._reply_text += ev.text
            self._reply.setText(self._reply_text)
        elif ev.kind == "text_done":
            if self._reply is None:
                self._reply = _Bubble("", "assistant")
                self._add(self._reply)
            self._reply.setText(ev.text)
            self._reply, self._reply_text = None, ""
        elif ev.kind == "tool":
            self._reply, self._reply_text = None, ""
            row = _ToolRow(ev.text, ev.data.get("input") or {})
            self._tools[ev.data.get("id")] = row
            self._add(row)
        elif ev.kind == "tool_result":
            row = self._tools.get(ev.data.get("id"))
            if row is not None:
                row.finish(ev.text, ev.data.get("error"))
        elif ev.kind == "error":
            self._add(_Bubble(ev.text, "error"))
        elif ev.kind == "done":
            self._reply, self._reply_text = None, ""

    def _on_busy(self, busy):
        self.send_btn.setText("Stop" if busy else "Send")
        self.send_btn.setToolTip("Stop Claude's reply" if busy else "Send (Enter)")
        self.new_btn.setEnabled(not busy)
        if busy:
            self._dots = 0
            self._spinner.start(400)
            self._tick()
        else:
            self._spinner.stop()
            self.status.setText("")

    def _tick(self):
        self._dots = (self._dots + 1) % 4
        self.status.setText("Claude is working" + "." * self._dots)

    def _stick_to_bottom(self, _lo, hi):
        if self._follow:
            self.scroll.verticalScrollBar().setValue(hi)
