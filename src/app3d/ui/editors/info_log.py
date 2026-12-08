"""Info editor: the application log (every stub notice shows up here)."""

import html
import time

from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QVBoxLayout, QWidget

from ...core import events, log
from ..widgets import EditorHeader

COLORS = {"INFO": "#c8c8c8", "WARNING": "#f0a840", "ERROR": "#ff5a5a"}


class InfoLog(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        h.add_stretch()
        clear = QPushButton("Clear")
        h.add(clear)
        lay.addWidget(h)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        lay.addWidget(self.text, 1)
        clear.clicked.connect(self.text.clear)
        for entry in log.history:
            self._append(entry)
        events.subscribe("log", self._append)

    def _append(self, entry):
        stamp = time.strftime("%H:%M:%S", time.localtime(entry.time))
        color = COLORS.get(entry.level, "#c8c8c8")
        self.text.appendHtml(
            f'<span style="color:#777">{stamp}</span>&nbsp;&nbsp;'
            f'<span style="color:{color}">{html.escape(entry.message)}</span>')
