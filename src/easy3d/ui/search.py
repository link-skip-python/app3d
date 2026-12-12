"""Search everything from the top bar: commands, "Add ..." for every kind of object, presets,
objects in the scene, editors, library materials, skies and the help guide's sections.

``results(ctx, text)`` ranks matches (name starts with the words > a word starts with them > they
appear anywhere) and returns ``Result``s; ``run(ctx, result)`` does what one stands for.
``TopSearch`` is the box in the menu bar (F3 or Ctrl+F focuses it) with its drop-down list.
"""

from __future__ import annotations

import os
import re

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import QFrame, QLabel, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from ..core import events, operators
from . import theme

EDITORS = {"TIMELINE": "Timeline", "ASSETS": "Asset Browser", "HUMAN": "Human Editor", "POSE": "Pose Editor", "HANDS": "Hand Editor", "ACTIONS": "Action Editor", "SHOT": "Shot Editor", "CHECK": "Scene Check", "GRAPH": "Graph Editor", "NODES": "Node Editor",
           "UV": "UV / Image Editor", "SOUND": "Sound Maker", "SIMS": "Simulations", "INFO": "Info Log"}
KIND_LABEL = {"command": "Command", "add": "Add", "preset": "Preset", "object": "Object", "editor": "Editor",
              "material": "Material", "hdri": "Sky", "help": "Help", "avatar": "Person"}
_SKIP_OPS = {"wm.search", "object.add", "preset.apply"}
_ADD_NAMES = {"UV_SPHERE": "UV Sphere", "ICO_SPHERE": "Ico Sphere", "LIGHT_POINT": "Point Light",
              "LIGHT_SUN": "Sun Light", "LIGHT_SPOT": "Spot Light", "LIGHT_AREA": "Area Light",
              "FORCE_FIELD": "Force Field", "FLUID_DOMAIN": "Fluid Domain"}


class Result:
    __slots__ = ("kind", "key", "title", "detail", "score")

    def __init__(self, kind, key, title, detail="", score=0.0):
        self.kind, self.key, self.title, self.detail, self.score = kind, key, title, detail, score

    def __repr__(self):
        return f"Result({self.kind}, {self.title!r})"


def _score(words, title, extra=""):
    """0 = no match; higher is better."""
    t = title.lower()
    hay = f"{t} {extra.lower()}"
    if not all(w in hay for w in words):
        return 0.0
    phrase = " ".join(words)
    s = 1.0
    if t.startswith(phrase):
        s += 6
    elif f" {phrase}" in f" {t}":
        s += 4
    s += sum(2 for w in words if re.search(rf"\b{re.escape(w)}", t))
    s += sum(1 for w in words if w in t)
    return s - len(t) * 0.01


GUIDE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "guides", "getting_started.md")


def help_sections():
    """(heading, text) of each section of the getting-started guide."""
    out = []
    path = GUIDE
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            text = f.read()
        for block in re.split(r"(?m)^## ", text)[1:]:
            head, _, body = block.partition("\n")
            out.append((head.strip(), body.strip()))
    return out


def results(ctx, text, limit=40):
    words = text.lower().split()
    if not words:
        return []
    out = []

    def add(kind, key, title, detail="", extra="", bonus=0.0):
        s = _score(words, title, f"{detail} {extra}")
        if s > 0:
            out.append(Result(kind, key, title, detail, s + bonus))

    from ..core.ops_builtin import ADD_KINDS
    for k in ADD_KINDS:
        name = _ADD_NAMES.get(k, k.replace("_", " ").title())
        add("add", k, f"Add {name}", "Add an object at the 3D cursor", f"new create {k.lower()}", 0.5)
    for op in operators.all_operators():
        if op.idname in _SKIP_OPS or (op.params or {}).get("required") or op.is_stub:
            continue
        add("command", op.idname, op.label, op.idname, (op.description or "")[:120])
    from .. import presets
    for p in presets.all_presets():
        add("preset", p["id"], p["name"], f"{p.get('category', '')} preset", " ".join(p.get("tags", [])), -0.5)
    for o in ctx.scene.objects:
        add("object", o.name, o.name, f"{o.type.title()} in the scene", "", 1.0)
    for key, label in EDITORS.items():
        add("editor", key, label, "Open the editor", "window panel tab")
    from ..humans import rocketbox
    for name in rocketbox.NAMES:
        i = rocketbox.info(name)
        add("avatar", name, name.replace("_", " "), f"Rocketbox person ({i['folder'].lower()})",
            f"person human people avatar {i['sex']} {i['age']} {i['profession'] or ''} {i['keywords']}", -0.8)
    for title, body in help_sections():
        add("help", title, f"Help: {title}", body[:100].replace("\n", " "), body[:600], -1.0)
    if len(" ".join(words)) >= 3:   # the big libraries only once there is something to go on
        from ..materials import library
        for e in library.search(" ".join(words), limit=12):
            add("material", e["id"], e.get("name", e["id"]), "Library material", " ".join(e.get("categories", [])),
                -1.5)
        from ..core import settings_ops
        for e in settings_ops.hdri_search(" ".join(words), limit=8):
            add("hdri", e["id"], e.get("name", e["id"]), "Sky (HDRI)", " ".join(e.get("categories", [])), -1.5)
    out.sort(key=lambda r: -r.score)
    return out[:limit]


def run(ctx, r):
    """Do what a result stands for; returns the operator's result where there is one."""
    if r.kind == "add":
        return operators.call("object.add", kind=r.key)
    if r.kind == "command":
        return operators.call(r.key)
    if r.kind == "preset":
        return operators.call("preset.apply", preset=r.key)
    if r.kind == "object":
        return operators.call("object.select", name=r.key)
    if r.kind == "editor":
        events.emit("show_editor", r.key)
        return None
    if r.kind == "material":
        return operators.call("material.library_apply", asset=r.key)
    if r.kind == "hdri":
        return operators.call("world.set", hdri=r.key)
    if r.kind == "avatar":   # textures only if they are here already: no long download from the search box
        from ..humans import rocketbox
        return operators.call("human.avatar_add", name=r.key, textures=rocketbox.info(r.key)["textured"])
    if r.kind == "help":
        events.emit("show_help", r.key)
        return None
    return None


class _Popup(QFrame):
    def __init__(self, owner):
        super().__init__(owner.window(), Qt.WindowType.ToolTip | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("searchPopup")
        self.setStyleSheet(f"#searchPopup {{ background: {theme.PANEL}; border: 1px solid {theme.BORDER}; }}")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        self.list = QListWidget()
        self.list.setUniformItemSizes(True)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        lay.addWidget(self.list)
        self.hint = QLabel("↑↓ choose  ·  Enter do it  ·  Esc close")
        self.hint.setStyleSheet(f"color: {theme.TEXT_DIM}; padding: 2px 6px;")
        lay.addWidget(self.hint)


class TopSearch(QLineEdit):
    """The search box in the menu bar."""
    ran = Signal(object)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setPlaceholderText("⌕  Search commands, presets, objects, help…   (F3)")
        self.setClearButtonEnabled(True)
        self.setMinimumWidth(360)
        self.setMaximumWidth(460)
        self.popup = _Popup(self)
        self.popup.list.itemClicked.connect(lambda it: self._run(it))
        self.textChanged.connect(self._update)
        self.installEventFilter(self)
        self.results = []

    def focus(self):
        self.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.selectAll()
        self._update(self.text())

    def _update(self, text):
        self.results = results(self.ctx, text)
        lst = self.popup.list
        lst.clear()
        for r in self.results:
            it = QListWidgetItem(f"{r.title}")
            it.setToolTip(r.detail)
            it.setData(Qt.ItemDataRole.UserRole, r)
            it.setText(f"{r.title}    ·  {KIND_LABEL.get(r.kind, r.kind)}")
            if r.kind in ("help",):
                it.setForeground(QColor(theme.TEXT_DIM))
            lst.addItem(it)
        if self.results:
            lst.setCurrentRow(0)
        if not self.results or not self.hasFocus():
            self.popup.hide()
            return
        rows = min(12, len(self.results))
        h = rows * max(20, lst.sizeHintForRow(0)) + 34
        self.popup.resize(max(self.width(), 460), h)
        self.popup.move(self.mapToGlobal(QPoint(0, self.height() + 2)))
        self.popup.show()

    def _run(self, item=None):
        item = item or self.popup.list.currentItem()
        if item is None:
            return
        r = item.data(Qt.ItemDataRole.UserRole)
        self.popup.hide()
        self.clear()
        self.clearFocus()
        run(self.ctx, r)
        self.ran.emit(r)

    def eventFilter(self, obj, e):
        if obj is self and e.type() == QEvent.Type.KeyPress:
            lst = self.popup.list
            if e.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and lst.count():
                step = 1 if e.key() == Qt.Key.Key_Down else -1
                lst.setCurrentRow(max(0, min(lst.count() - 1, lst.currentRow() + step)))
                return True
            if e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self._run()
                return True
            if e.key() == Qt.Key.Key_Escape:
                self.popup.hide()
                self.clear()
                self.clearFocus()
                return True
        if obj is self and e.type() == QEvent.Type.FocusOut:
            # a click on the list takes the focus first: let it land before hiding
            QTimer.singleShot(200, lambda: None if self.hasFocus() else self.popup.hide())
        return super().eventFilter(obj, e)


def install(window, ctx):
    """The search box for a window's menu bar (the window places it); Ctrl+F focuses it (and F3, through
    wm.search)."""
    box = TopSearch(ctx, window)
    QShortcut(QKeySequence("Ctrl+F"), window, box.focus)
    return box
