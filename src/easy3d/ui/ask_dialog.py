"""The ask_user popup: an AI agent asks the user 1-4 multiple-choice questions.

Each question has a short header chip, the question, 2-4 options (a label, a description and an
optional preview: text, or the path of an image such as a render the agent made) and an "Other"
box for a typed answer. multiSelect questions use check boxes. The agent gets back
{question: answer}; several picks are joined with ", ".
"""

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QRadioButton, QScrollArea, QVBoxLayout, QWidget,
)

from . import theme

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".bmp", ".webp")


def _is_image(preview):
    return bool(preview) and preview.lower().endswith(IMAGE_EXTS) and os.path.isfile(preview)


class _Question(QFrame):
    def __init__(self, q, on_change):
        super().__init__()
        self.q = q
        self.setObjectName("askQuestion")
        self.setStyleSheet(f"#askQuestion {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER};"
                           f" border-radius: 8px; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        head = QHBoxLayout()
        chip = QLabel(q.get("header", "")[:12])
        chip.setStyleSheet(f"background: {theme.ACCENT}; color: white; border-radius: 9px; padding: 2px 9px;"
                           " font-weight: 600;")
        chip.setVisible(bool(q.get("header")))
        head.addWidget(chip)
        head.addStretch(1)
        if q.get("multiSelect"):
            hint = QLabel("pick any")
            hint.setProperty("dim", True)
            head.addWidget(hint)
        lay.addLayout(head)
        text = QLabel(q["question"])
        text.setWordWrap(True)
        text.setStyleSheet("font-size: 14px; font-weight: 600;")
        lay.addWidget(text)

        body = QHBoxLayout()
        col = QVBoxLayout()
        col.setSpacing(4)
        body.addLayout(col, 3)
        self.multi = bool(q.get("multiSelect"))
        self.group = QButtonGroup(self)
        self.group.setExclusive(not self.multi)
        self.buttons = []
        has_preview = any(o.get("preview") for o in q["options"])
        for i, opt in enumerate(q["options"]):
            b = (QCheckBox if self.multi else QRadioButton)(opt["label"])
            b.setStyleSheet("font-weight: 600;")
            self.group.addButton(b, i)
            col.addWidget(b)
            if opt.get("description"):
                d = QLabel(opt["description"])
                d.setWordWrap(True)
                d.setProperty("dim", True)
                d.setContentsMargins(24, 0, 0, 4)
                col.addWidget(d)
            self.buttons.append(b)
        self.other_btn = (QCheckBox if self.multi else QRadioButton)("Other")
        self.group.addButton(self.other_btn, len(self.buttons))
        col.addWidget(self.other_btn)
        self.other = QLineEdit()
        self.other.setPlaceholderText("Type your own answer…")
        self.other.textEdited.connect(lambda t: self.other_btn.setChecked(bool(t)) if t else None)
        self.other.textChanged.connect(lambda *_: on_change())
        col.addWidget(self.other)
        col.addStretch(1)

        self.preview = None
        if has_preview:
            self.preview = QLabel()
            self.preview.setMinimumWidth(260)
            self.preview.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            self.preview.setWordWrap(False)
            self.preview.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self.preview.setStyleSheet(f"background: {theme.FIELD}; border-radius: 6px; padding: 8px;"
                                       " font-family: Consolas, 'Courier New', monospace;")
            body.addWidget(self.preview, 2)
            for i, b in enumerate(self.buttons):
                b.toggled.connect(lambda on, i=i: on and self._show_preview(i))
            self._show_preview(0)
        lay.addLayout(body)
        self.group.buttonToggled.connect(lambda *_: on_change())

    def _show_preview(self, i):
        p = self.q["options"][i].get("preview") or ""
        if _is_image(p):
            pix = QPixmap(p)
            self.preview.setPixmap(pix.scaledToWidth(320, Qt.TransformationMode.SmoothTransformation))
        else:
            self.preview.setText(p)

    def answer(self):
        """The answer text, or None when nothing is chosen."""
        picks = [self.q["options"][i]["label"] for i, b in enumerate(self.buttons) if b.isChecked()]
        if self.other_btn.isChecked() and self.other.text().strip():
            picks.append(self.other.text().strip())
        return ", ".join(picks) if picks else None


class AskDialog(QDialog):
    def __init__(self, questions, parent=None):
        super().__init__(parent)
        self.setWindowTitle("An AI agent has a question")
        self.setMinimumWidth(620)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 16, 16, 12)
        title = QLabel("🤖  The agent would like you to decide")
        title.setStyleSheet("font-size: 16px; font-weight: 700;")
        outer.addWidget(title)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        col = QVBoxLayout(inner)
        col.setContentsMargins(0, 6, 0, 6)
        col.setSpacing(10)
        self.items = [_Question(q, self._update) for q in questions]
        for item in self.items:
            col.addWidget(item)
        col.addStretch(1)
        scroll.setWidget(inner)
        outer.addWidget(scroll, 1)
        row = QHBoxLayout()
        skip = QPushButton("Let the agent decide")
        skip.clicked.connect(self.reject)
        self.submit = QPushButton("Answer")
        self.submit.setDefault(True)
        self.submit.setStyleSheet(f"QPushButton {{ background: {theme.ACCENT}; color: white; font-weight: 700;"
                                  f" padding: 6px 18px; border-radius: 5px; }}"
                                  f" QPushButton:disabled {{ background: {theme.WIDGET}; color: {theme.TEXT_DIM}; }}")
        self.submit.clicked.connect(self.accept)
        row.addWidget(skip)
        row.addStretch(1)
        row.addWidget(self.submit)
        outer.addLayout(row)
        self.resize(680, min(820, 220 + 230 * len(questions)))
        self._update()

    def _update(self):
        self.submit.setEnabled(all(item.answer() for item in self.items))

    def answers(self):
        return {item.q["question"]: item.answer() for item in self.items}


def check(questions):
    """Validate the agent's questions; raises ValueError with a message the agent can act on."""
    if not isinstance(questions, list) or not 1 <= len(questions) <= 4:
        raise ValueError("questions: give 1 to 4 questions")
    seen = set()
    for n, q in enumerate(questions, 1):
        if not isinstance(q, dict) or not str(q.get("question", "")).strip():
            raise ValueError(f"question {n}: needs a 'question' text")
        if q["question"] in seen:
            raise ValueError(f"question {n}: two questions have the same text")
        seen.add(q["question"])
        opts = q.get("options")
        if not isinstance(opts, list) or not 2 <= len(opts) <= 4:
            raise ValueError(f"question {n}: give 2 to 4 options (an 'Other' box is added for you)")
        labels = [str(o.get("label", "")).strip() if isinstance(o, dict) else "" for o in opts]
        if not all(labels):
            raise ValueError(f"question {n}: every option needs a 'label'")
        if len(set(labels)) != len(labels):
            raise ValueError(f"question {n}: option labels must differ")


def ask(questions, parent=None):
    """Show the popup; {question: answer}, or None when the user let the agent decide."""
    dlg = AskDialog(questions, parent)
    if parent is not None:
        parent.raise_()
        parent.activateWindow()
    return dlg.answers() if dlg.exec() == QDialog.DialogCode.Accepted else None
