"""Asset Browser: every preset, the Rocketbox people, the material library and the HDRI skies as
picture cards.

Pick a section on the left (or search everything from the box), then double-click a card (or press
Apply): a preset runs (one undo step), a library material goes on the active object, a sky becomes
the world. Preset pictures are path traced by a background process (presets/thumbnails.py) the
first time the browser is shown, and fill in as they finish; library materials and skies use the
renders that come with them.
"""

from __future__ import annotations

import os
import sys

from PySide6.QtCore import QAbstractListModel, QModelIndex, QProcess, QRect, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QLinearGradient, QPainter, QPen
from PySide6.QtWidgets import (QAbstractItemView, QLabel, QLineEdit, QListView, QListWidget,
                               QListWidgetItem, QPushButton, QSplitter, QStyle, QStyledItemDelegate, QVBoxLayout,
                               QWidget)

from ...core import busy, events, log
from .. import theme
from ..widgets import EditorHeader

CARD = 132          # picture size
LABEL_H = 34

# a colour per preset category: cards without a picture are painted in it
HUES = {"Scenes": 28, "Materials": 45, "Lighting": 50, "World": 205, "Camera": 190, "Animation": 285,
        "Modeling": 160, "Physics": 0, "VFX": 15, "Humans": 330, "Sound": 260, "Render": 120, "Editing": 230,
        "Material Library": 40, "HDRI Skies": 200, "Rocketbox People": 330}
GLYPHS = {"Sound": "♪", "Render": "◉", "Editing": "✎", "Animation": "↻", "Physics": "⚖", "Camera": "◫",
          "Humans": "☺", "Scenes": "★", "Modeling": "◆", "VFX": "✦", "Lighting": "☀", "World": "◍",
          "Materials": "●", "Rocketbox People": "☺"}


def _sections():
    from ... import presets
    return [("All Presets", None)] + [(c, c) for c in presets.CATEGORIES] + [
        ("Rocketbox People", "AVATARS"), ("Material Library", "LIBRARY"), ("HDRI Skies", "HDRI")]


class Asset:
    __slots__ = ("kind", "id", "name", "category", "description", "image", "needs", "tags")

    def __init__(self, kind, aid, name, category, description="", image="", needs=(), tags=()):
        self.kind, self.id, self.name, self.category = kind, aid, name, category
        self.description, self.image, self.needs, self.tags = description, image, list(needs), list(tags)

    def matches(self, words):
        hay = " ".join([self.id, self.name, self.category, self.description, *self.tags]).lower()
        return all(w in hay for w in words)


def preset_assets():
    from ... import presets
    from ...presets import thumbnails
    return [Asset("preset", p["id"], p["name"], p.get("category", "Scenes"), p.get("description", ""),
                  thumbnails.path_for(p["id"]) if thumbnails.wanted(p) else "", p.get("needs", []), p.get("tags", []))
            for p in presets.all_presets()]


def library_assets():
    from ...materials import library
    out = []
    for e in library.entries():
        if not os.path.isfile(os.path.join(library.ROOT, e["file"])):
            continue
        thumb = os.path.join(library.ROOT, e["thumbnail"]) if e.get("thumbnail") else ""
        out.append(Asset("material", e["id"], e.get("name", e["id"]), "Material Library",
                         f"{e.get('name', e['id'])}: a scanned texture set ({e.get('source', '')}, "
                         f"{e.get('license', '')}). Goes on the active object.", thumb, ["object"],
                         e.get("categories", [])))
    return out


def hdri_assets():
    from ...core import settings_ops
    out = []
    for e in settings_ops.hdris():
        thumb = os.path.join(settings_ops.HDRI_ROOT, e["thumbnail"]) if e.get("thumbnail") else ""
        out.append(Asset("hdri", e["id"], e.get("name", e["id"]), "HDRI Skies",
                         f"{e.get('name', e['id'])}: a photographed environment that lights the scene "
                         f"({', '.join(e.get('categories', [])[:4])}).", thumb, (), e.get("categories", [])))
    return out


def avatar_assets():
    from ...humans import rocketbox
    out = []
    for name in rocketbox.NAMES:
        i = rocketbox.info(name)
        label = name.replace("_", " ")
        tags = [i["folder"], i["sex"], i["age"], "person", "human", *i["keywords"].split()]
        if i["profession"]:
            tags.append(i["profession"])
        out.append(Asset("avatar", name, label, "Rocketbox People",
                         f"{label}: a real, textured Rocketbox person (MIT) who walks, plays motion capture and "
                         f"ragdolls. Adds a human wearing it{'' if i['downloaded'] else ' (downloads it first)'}.",
                         rocketbox.preview_path(name), (), tags))
    return out


class AssetModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.items: list[Asset] = []
        self._images: dict[str, QImage] = {}

    def set_items(self, items):
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        a = self.items[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return a.name
        if role == Qt.ItemDataRole.ToolTipRole:
            need = {"object": "Works on the active object.", "camera": "Works on the scene camera.",
                    "native": "Needs the compiled core."}
            extra = " ".join(need[n] for n in a.needs if n in need)
            return f"<b>{a.name}</b><br>{a.description}<br><i>{a.category}</i> {extra}<br>" \
                   f"<small>Double-click to apply</small>"
        if role == Qt.ItemDataRole.UserRole:
            return a
        return None

    def image(self, a):
        """The card's picture (cached), or None until it exists."""
        if not a.image:
            return None
        img = self._images.get(a.image)
        if img is None:
            if not os.path.isfile(a.image):
                return None
            img = QImage(a.image)
            if img.isNull():
                return None
            if a.kind == "avatar":   # portrait pictures: centred on a white square, not cropped
                side = max(img.width(), img.height())
                square = QImage(side, side, QImage.Format.Format_RGB32)
                square.fill(QColor(255, 255, 255))
                p = QPainter(square)
                p.drawImage((side - img.width()) // 2, (side - img.height()) // 2, img)
                p.end()
                img = square
            img = img.scaled(CARD * 2, CARD * 2, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                             Qt.TransformationMode.SmoothTransformation)
            if len(self._images) > 600:
                self._images.clear()
            self._images[a.image] = img
        return img

    def refresh(self, aid):
        for row, a in enumerate(self.items):
            if a.id == aid:
                self._images.pop(a.image, None)
                i = self.index(row)
                self.dataChanged.emit(i, i)


class CardDelegate(QStyledItemDelegate):
    def __init__(self, model, parent=None):
        super().__init__(parent)
        self.model = model

    def sizeHint(self, option, index):
        return QSize(CARD + 12, CARD + LABEL_H + 10)

    def paint(self, p, option, index):
        a = index.data(Qt.ItemDataRole.UserRole)
        r = option.rect.adjusted(6, 5, -6, -5)
        pic = QRect(r.x(), r.y(), CARD, CARD)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hover = bool(option.state & QStyle.StateFlag.State_MouseOver)
        img = self.model.image(a)
        p.setPen(Qt.PenStyle.NoPen)
        if img is not None:
            # the middle of the picture, cropped square
            src = QRect((img.width() - img.height()) // 2 if img.width() > img.height() else 0,
                        (img.height() - img.width()) // 2 if img.height() > img.width() else 0,
                        min(img.width(), img.height()), min(img.width(), img.height()))
            p.drawImage(pic, img, src)
        else:
            hue = HUES.get(a.category, 0)
            g = QLinearGradient(pic.topLeft(), pic.bottomRight())
            g.setColorAt(0, QColor.fromHsv(hue, 120, 92))
            g.setColorAt(1, QColor.fromHsv((hue + 25) % 360, 160, 46))
            p.setBrush(g)
            p.drawRoundedRect(pic, 6, 6)
            p.setPen(QColor(255, 255, 255, 70))
            f = QFont(p.font())
            f.setPointSizeF(34)
            p.setFont(f)
            p.drawText(pic.adjusted(0, -14, 0, -14), Qt.AlignmentFlag.AlignCenter, GLYPHS.get(a.category, "•"))
            f.setPointSizeF(8.5)
            p.setFont(f)
            p.setPen(QColor(255, 255, 255, 190))
            p.drawText(pic.adjusted(8, 0, -8, -8), Qt.AlignmentFlag.AlignBottom | Qt.AlignmentFlag.AlignHCenter
                       | Qt.TextFlag.TextWordWrap, a.category)
        if selected or hover:
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(theme.ACCENT if selected else theme.WIDGET_HOVER), 2.5 if selected else 1.5))
            p.drawRoundedRect(pic.adjusted(1, 1, -1, -1), 6, 6)
        p.setPen(QColor(theme.TEXT if selected else theme.TEXT_DIM))
        f = QFont(p.font())
        f.setPointSizeF(8.5)
        p.setFont(f)
        p.drawText(QRect(r.x(), pic.bottom() + 3, CARD, LABEL_H - 2),
                   Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, a.name)
        p.restore()


class AssetBrowser(QWidget):
    applied = Signal(str)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._all = {"preset": None, "material": None, "hdri": None, "avatar": None}
        self._avatar_thread = None
        self._proc = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search presets, materials, skies…  (e.g. gold, sunset, crowd, bounce)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda *_: self.fill())
        h.add(self.search, 1)
        self.count = QLabel()
        self.count.setStyleSheet(f"color: {theme.TEXT_DIM}")
        h.add(self.count)
        self.progress = QLabel()
        self.progress.setStyleSheet(f"color: {theme.TEXT_DIM}")
        h.add(self.progress)
        self.apply_btn = QPushButton("Apply")
        self.apply_btn.setToolTip("Apply the selected card (or double-click it)")
        self.apply_btn.clicked.connect(self.apply_selected)
        h.add(self.apply_btn)
        lay.addWidget(h)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.sections = QListWidget()
        for label, key in _sections():
            it = QListWidgetItem(label)
            it.setData(Qt.ItemDataRole.UserRole, key)
            self.sections.addItem(it)
        self.sections.setCurrentRow(0)
        self.sections.currentRowChanged.connect(lambda *_: self.fill())
        self.sections.setMaximumWidth(170)
        split.addWidget(self.sections)
        self.model = AssetModel()
        self.view = QListView()
        self.view.setModel(self.model)
        self.view.setItemDelegate(CardDelegate(self.model, self.view))
        self.view.setViewMode(QListView.ViewMode.IconMode)
        self.view.setResizeMode(QListView.ResizeMode.Adjust)
        self.view.setMovement(QListView.Movement.Static)
        self.view.setUniformItemSizes(True)
        self.view.setSpacing(2)
        self.view.setMouseTracking(True)
        self.view.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.view.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.view.doubleClicked.connect(lambda i: self.apply(i.data(Qt.ItemDataRole.UserRole)))
        split.addWidget(self.view)
        split.setStretchFactor(1, 1)
        split.setSizes([150, 1000])
        lay.addWidget(split, 1)
        self.fill()

    # -- contents --------------------------------------------------------------------------------
    def _items(self, kind):
        if self._all[kind] is None:
            try:
                self._all[kind] = {"preset": preset_assets, "material": library_assets, "hdri": hdri_assets,
                                   "avatar": avatar_assets}[kind]()
            except Exception as e:   # a broken manifest must not break the browser
                log.warning(f"Asset Browser: {kind}: {e}")
                self._all[kind] = []
        return self._all[kind]

    def fill(self):
        it = self.sections.currentItem()
        key = it.data(Qt.ItemDataRole.UserRole) if it else None
        words = self.search.text().lower().split()
        if words and key is None:      # searching from "All Presets" looks everywhere
            items = self._items("preset") + self._items("avatar") + self._items("material") + self._items("hdri")
        elif key == "AVATARS":
            items = self._items("avatar")
            self._fetch_avatar_pictures()
        elif key == "LIBRARY":
            items = self._items("material")
        elif key == "HDRI":
            items = self._items("hdri")
        else:
            items = [a for a in self._items("preset") if key is None or a.category == key]
        shown = [a for a in items if a.matches(words)] if words else list(items)
        self.model.set_items(shown)
        self.count.setText(f"{len(shown)} item{'s' if len(shown) != 1 else ''}")

    # -- applying ----------------------------------------------------------------------------------
    def apply_selected(self):
        i = self.view.currentIndex()
        if i.isValid():
            self.apply(i.data(Qt.ItemDataRole.UserRole))

    def apply(self, a):
        from ...core import operators
        if a is None:
            return None
        if a.kind == "preset":
            res = operators.call("preset.apply", preset=a.id)
        elif a.kind == "material":
            res = operators.call("material.library_apply", asset=a.id)
        elif a.kind == "avatar":
            return self._add_avatar(a)
        else:
            res = operators.call("world.set", hdri=a.id)
        log.info(f"Asset Browser: {a.name}")
        self.applied.emit(a.id)
        events.emit("redraw")
        return res

    def _add_avatar(self, a):
        """Add a human wearing a Rocketbox avatar; one not downloaded yet downloads on a thread first."""
        import threading
        from PySide6.QtCore import QTimer
        from ...core import operators
        from ...humans import rocketbox
        if rocketbox.info(a.id)["textured"] or os.environ.get("PYTEST_CURRENT_TEST"):
            res = operators.call("human.avatar_add", name=a.id, textures=False)
            self.applied.emit(a.id)
            events.emit("redraw")
            return res
        log.info(f"Asset Browser: downloading {a.name}…")
        state = {}

        def work():
            try:
                rocketbox.fetch(a.id)
            except OSError as e:
                state["error"] = str(e)
            state["done"] = True
        threading.Thread(target=work, daemon=True).start()
        timer = QTimer(self)

        def poll():
            if not state.get("done") or busy.active():
                return
            timer.stop()
            timer.deleteLater()
            if state.get("error"):
                log.warn(f"Asset Browser: {a.name}: {state['error']}")
                return
            operators.call("human.avatar_add", name=a.id, textures=False)
            self.applied.emit(a.id)
            events.emit("redraw")
        timer.timeout.connect(poll)
        timer.start(150)
        return None

    def _fetch_avatar_pictures(self):
        """Download the avatars' pictures on a thread, refreshing cards as they land (never under tests)."""
        import threading
        from PySide6.QtCore import QTimer
        if self._avatar_thread is not None or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        from ...humans import rocketbox
        todo = [n for n in rocketbox.NAMES if not os.path.isfile(rocketbox.preview_path(n))]
        if not todo:
            return
        landed = []

        def work():
            for n in todo:
                try:
                    if rocketbox.preview(n):
                        landed.append(n)
                except Exception:   # offline: the category cards stay
                    pass
            landed.append(None)
        self._avatar_thread = threading.Thread(target=work, daemon=True)
        self._avatar_thread.start()
        timer = QTimer(self)

        def poll():
            while landed:
                n = landed.pop(0)
                if n is None:
                    timer.stop()
                    return
                self.model.refresh(n)
        timer.timeout.connect(poll)
        timer.start(300)

    # -- preset pictures -----------------------------------------------------------------------------
    def showEvent(self, e):
        super().showEvent(e)
        self.render_thumbnails()

    def render_thumbnails(self):
        """Path trace missing preset pictures in a background process (once; never under tests)."""
        if self._proc is not None or "PYTEST_CURRENT_TEST" in os.environ:
            return
        from ...presets import thumbnails
        from ... import presets
        missing = [p for p in presets.all_presets() if thumbnails.wanted(p)
                   and not os.path.isfile(thumbnails.path_for(p["id"])) and not presets.missing(p)]
        if not missing:
            return
        self._todo = len(missing)
        self._done = 0
        self._proc = QProcess(self)
        self._proc.setProcessChannelMode(QProcess.ProcessChannelMode.MergedChannels)
        self._proc.readyReadStandardOutput.connect(self._thumb_output)
        self._proc.finished.connect(lambda *_: self.progress.setText(""))
        from ... import runtime
        cmd = runtime.module_command("easy3d.presets.thumbnails")
        self._proc.start(cmd[0], cmd[1:])
        from PySide6.QtWidgets import QApplication
        QApplication.instance().aboutToQuit.connect(self.stop_thumbnails)
        self.progress.setText(f"Rendering previews 0 / {self._todo}")

    def _thumb_output(self):
        while self._proc is not None and self._proc.canReadLine():
            line = bytes(self._proc.readLine()).decode(errors="replace").strip()
            if line.startswith("thumb "):
                self._done += 1
                self.model.refresh(line[6:])
                self.progress.setText(f"Rendering previews {self._done} / {self._todo}")

    def stop_thumbnails(self):
        if self._proc is not None and self._proc.state() != QProcess.ProcessState.NotRunning:
            self._proc.kill()
            self._proc.waitForFinished(2000)

    def closeEvent(self, e):
        self.stop_thumbnails()
        super().closeEvent(e)
