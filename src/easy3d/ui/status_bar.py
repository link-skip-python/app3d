"""Status bar: last log message / modal hints (left), scene statistics (right).

Stub notices appear here in orange (answer #30).
"""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QLabel, QSizePolicy, QStatusBar

from .. import APP_NAME, __version__
from ..core import events
from . import theme

LEVEL_COLORS = {"INFO": theme.TEXT, "WARNING": "#f0a840", "ERROR": "#ff5a5a"}


class ElidedLabel(QLabel):
    """A one-line label that never asks for more width than it has: long text ends in '…' (the
    whole text is the tooltip). A plain QLabel's minimum width is its text's width, so one long
    log line used to force the whole window wider."""

    def __init__(self, text=""):
        super().__init__()
        self._full = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        self.setText(text)

    def setText(self, text):
        self._full = text or ""
        self.setToolTip(self._full if len(self._full) > 60 else "")
        self._elide()

    def text(self):
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._elide()

    def _elide(self):
        line = " ".join(self._full.splitlines())
        super().setText(self.fontMetrics().elidedText(line, Qt.TextElideMode.ElideRight, max(10, self.width())))


class AppStatusBar(QStatusBar):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setSizeGripEnabled(False)
        self.msg = ElidedLabel("Ready")
        self.stats = QLabel()
        self.addWidget(self.msg, 1)
        self.addPermanentWidget(self.stats)
        self._clear = QTimer(self)
        self._clear.setSingleShot(True)
        self._clear.timeout.connect(lambda: self._show("", "INFO"))
        events.subscribe("log", self._on_log)
        events.subscribe("status", self._on_status)
        for topic in ("scene", "selection", "mode"):
            events.subscribe(topic, lambda *_: self._update_stats())
        self._update_stats()

    def _show(self, text, level):
        prefix = {"WARNING": "⚠  ", "ERROR": "✖  "}.get(level, "")
        self.msg.setText(prefix + text)
        self.msg.setStyleSheet(f"color: {LEVEL_COLORS.get(level, theme.TEXT)};")

    def _on_log(self, entry):
        self._show(entry.message, entry.level)
        self._clear.start(7000)

    def _on_status(self, text):
        self._show(text, "INFO")
        if not text:
            self._clear.stop()

    def _update_stats(self):
        s = self.ctx.scene.stats()
        mode = self.ctx.mode.title().replace("_", " ")
        self.stats.setText(
            f"{mode}  |  Objects {s['selected']}/{s['objects']}  |  Verts {s['verts']:,}  |  "
            f"Faces {s['faces']:,}  |  {APP_NAME} {__version__}")
