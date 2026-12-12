"""Human Editor: make people like in MakeHuman, from the Rocketbox avatars.

Left, the blank body's sliders (humans/shape.py) in sections: drag one and the human in the
viewport reshapes live; letting go makes it one undo step. The header picks the base (female, male,
girl, boy), the height and the human being edited (the active one; "New Human" adds one). Middle,
the human's tape measurements against the Rocketbox average and the real avatars it is closest to
("Look like" copies an avatar's measured shape). Right, all 115 Rocketbox avatars with their
pictures: wear one, add one to the scene, or shape the blank body after it.
"""

from __future__ import annotations

import queue
import threading

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QPushButton, QScrollArea,
                               QSlider, QSplitter, QVBoxLayout, QWidget)

from ...core import busy, events, log, operators
from .. import theme
from ..widgets import EditorHeader

STEPS = 100   # slider ticks per unit


class _SliderRow:
    def __init__(self, key, label, lo, hi, tip):
        self.key, self.lo, self.hi = key, lo, hi
        self.label = QLabel(label)
        self.label.setToolTip(tip)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(int(lo * STEPS), int(hi * STEPS))
        self.slider.setToolTip(tip)
        self.slider.setMinimumWidth(64)
        self.value = QLabel("0")
        self.value.setFixedWidth(36)
        self.value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.value.setStyleSheet(f"color: {theme.TEXT_DIM};")

    def set(self, v):
        self.slider.blockSignals(True)
        self.slider.setValue(int(round(v * STEPS)))
        self.slider.blockSignals(False)
        self.show(v)

    def show(self, v):
        self.value.setText(f"{v:+.2f}" if self.lo < 0 else f"{v:.2f}")
        self.value.setStyleSheet(f"color: {theme.ACCENT if abs(v) > 1e-6 else theme.TEXT_DIM};")

    def get(self):
        return self.slider.value() / STEPS


class HumanEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        from ...humans import shape
        self.ctx = ctx
        self._target_name = None
        self._drag_start = None      # the shape before a slider drag
        self._jobs = queue.Queue()   # (callable on the UI thread) from worker threads
        self._previews = {}
        self._pending = []           # avatars whose pictures are still to download
        self._preview_thread = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = EditorHeader()
        title = QLabel("☺  Human Editor")
        title.setStyleSheet("font-weight: 600;")
        head.add(title)
        self.target_label = head.add(QLabel(""))
        self.target_label.setStyleSheet(f"color: {theme.TEXT_DIM};")
        head.add_stretch()
        self.base_group = QButtonGroup(self)
        self.base_buttons = {}
        for key, text in (("female", "♀ Female"), ("male", "♂ Male"), ("girl", "Girl"), ("boy", "Boy")):
            b = QPushButton(text)
            b.setCheckable(True)
            b.setToolTip(f"Start from the {key} base body (Rocketbox {shape.BASES[key]})")
            self.base_group.addButton(b)
            b.clicked.connect(lambda _=False, k=key: self._set_base(k))
            head.add(b)
            self.base_buttons[key] = b
        head.add(QLabel("Height"))
        self.height = QDoubleSpinBox()
        self.height.setRange(50.0, 250.0)
        self.height.setSuffix(" cm")
        self.height.setDecimals(1)
        self.height.setKeyboardTracking(False)
        self.height.valueChanged.connect(self._set_height)
        head.add(self.height)
        reset = head.add(QPushButton("Reset"))
        reset.setToolTip("Every slider back to the plain base body")
        reset.clicked.connect(self._reset)
        new = head.add(QPushButton("＋ New Human"))
        new.setToolTip("Add a human wearing the blank body and edit it")
        new.clicked.connect(self._new_human)
        lay.addWidget(head)

        split = QSplitter(Qt.Orientation.Horizontal)
        lay.addWidget(split, 1)

        # sliders, in columns of sections
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        grid = QHBoxLayout(holder)
        grid.setContentsMargins(8, 6, 8, 6)
        grid.setSpacing(14)
        self.rows = {}
        columns = [("Body", "Torso"), ("Head", "Arms"), ("Legs", "Data")]
        for sections in columns:
            col = QGridLayout()
            col.setHorizontalSpacing(6)
            col.setVerticalSpacing(3)
            r = 0
            for sec in sections:
                hdr = QLabel(sec.upper())
                hdr.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px; padding-top: 4px;")
                col.addWidget(hdr, r, 0, 1, 3)
                r += 1
                for key, label, s, lo, hi, tip in shape.SLIDERS:
                    if s != sec:
                        continue
                    row = _SliderRow(key, label, lo, hi, tip)
                    row.slider.valueChanged.connect(lambda _v, k=key: self._slider_moved(k))
                    row.slider.sliderPressed.connect(self._drag_begin)
                    row.slider.sliderReleased.connect(self._drag_end)
                    col.addWidget(row.label, r, 0)
                    col.addWidget(row.slider, r, 1)
                    col.addWidget(row.value, r, 2)
                    self.rows[key] = row
                    r += 1
            col.setRowStretch(r, 1)
            box = QWidget()
            box.setLayout(col)
            grid.addWidget(box, 1)
        grid.addWidget(self._face_column(), 1)
        scroll.setWidget(holder)
        split.addWidget(scroll)

        # measurements + closest avatars
        mid = QWidget()
        ml = QVBoxLayout(mid)
        ml.setContentsMargins(8, 6, 8, 6)
        self.measure_label = QLabel()
        self.measure_label.setTextFormat(Qt.TextFormat.RichText)
        self.measure_label.setAlignment(Qt.AlignmentFlag.AlignTop)
        ml.addWidget(self.measure_label)
        near = QLabel("CLOSEST REAL AVATARS")
        near.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px;")
        ml.addWidget(near)
        self.near_buttons = []
        for _ in range(3):
            b = QPushButton("")
            b.setToolTip("Shape this human after the avatar (its measured shape)")
            b.clicked.connect(lambda _=False, btn=b: self._look_like(btn.property("avatar")))
            ml.addWidget(b)
            self.near_buttons.append(b)
        ml.addStretch(1)
        split.addWidget(mid)

        # the Rocketbox gallery
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(6, 6, 6, 6)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search 115 Rocketbox avatars (police, female, child...)")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._fill_gallery)
        rl.addWidget(self.search)
        self.gallery = QListWidget()
        self.gallery.setViewMode(QListView.ViewMode.IconMode)
        self.gallery.setIconSize(QSize(60, 108))
        self.gallery.setGridSize(QSize(96, 152))
        self.gallery.setResizeMode(QListView.ResizeMode.Adjust)
        self.gallery.setMovement(QListView.Movement.Static)
        self.gallery.setWordWrap(True)
        self.gallery.setStyleSheet("QListWidget::item { height: 148px; }")   # the theme's rows are one line
        self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.gallery.itemDoubleClicked.connect(lambda *_: self._wear())
        rl.addWidget(self.gallery, 1)
        buttons = QHBoxLayout()
        for text, fn, tip in (("Wear", self._wear, "Put the avatar on the human being edited (downloads it first)"),
                              ("Add", self._add, "Add a new human wearing the avatar"),
                              ("Reshape", self._reshape,
                               "Wear the avatar and shape it with the sliders, clothes and all"),
                              ("Look like", lambda: self._look_like(self._picked()),
                               "Shape the blank body after the avatar")):
            b = QPushButton(text)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            buttons.addWidget(b)
        rl.addLayout(buttons)
        self.gallery_status = QLabel("")
        self.gallery_status.setStyleSheet(f"color: {theme.TEXT_DIM};")
        rl.addWidget(self.gallery_status)
        split.addWidget(right)
        split.setSizes([900, 230, 300])
        split.setStretchFactor(0, 3)

        self._live = QTimer(self)        # throttles live redraws while dragging
        self._live.setSingleShot(True)
        self._live.setInterval(30)
        self._live.timeout.connect(self._apply_live)
        self._info = QTimer(self)        # measurements / closest avatars after changes settle
        self._info.setSingleShot(True)
        self._info.setInterval(150)
        self._info.timeout.connect(self._update_info)
        self._pump = QTimer(self)
        self._pump.setInterval(100)
        self._pump.timeout.connect(self._run_jobs)
        self._pump.start()
        for topic in ("selection", "scene", "undo", "object"):
            events.subscribe(topic, lambda *_: self.sync())
        self._fill_gallery()
        self.sync()

    # -- the face ---------------------------------------------------------------------------------------
    # slider -> the facial shapes it drives (left and right together)
    FACE_SLIDERS = (("Smile", ("mouthSmileLeft", "mouthSmileRight")), ("Jaw open", ("jawOpen",)),
                    ("Blink", ("eyeBlinkLeft", "eyeBlinkRight")), ("Brows up", ("browInnerUp", "browOuterUpLeft",
                                                                                 "browOuterUpRight")),
                    ("Frown", ("mouthFrownLeft", "mouthFrownRight")), ("Pucker", ("mouthPucker",)),
                    ("Cheeks puff", ("cheekPuff",)), ("Sneer", ("noseSneerLeft", "noseSneerRight")))

    def _face_column(self):
        from ...humans import face
        box = QWidget()
        col = QGridLayout(box)
        col.setHorizontalSpacing(6)
        col.setVerticalSpacing(3)
        hdr = QLabel("FACE")
        hdr.setStyleSheet(f"color: {theme.TEXT_DIM}; font-size: 10px; letter-spacing: 1px; padding-top: 4px;")
        col.addWidget(hdr, 0, 0, 1, 3)
        buttons = QGridLayout()
        buttons.setSpacing(3)
        names = [e for e in face.EXPRESSIONS if e != "tongue"]
        for i, e in enumerate(names):
            b = QPushButton(e.title())
            b.setToolTip(f"Make the face {e} (a mix of the ARKit facial shapes)")
            b.setStyleSheet("padding: 2px 4px;")
            b.clicked.connect(lambda _=False, ex=e: self._expression(ex))
            buttons.addWidget(b, i // 3, i % 3)
        holder = QWidget()
        holder.setLayout(buttons)
        col.addWidget(holder, 1, 0, 1, 3)
        self.face_rows = {}
        for r, (label, shapes) in enumerate(self.FACE_SLIDERS, 2):
            row = _SliderRow(label, label, 0.0, 1.0, "Facial shapes: " + ", ".join(shapes))
            row.slider.valueChanged.connect(lambda _v, k=label: self._face_moved(k))
            row.slider.sliderPressed.connect(self._face_drag_begin)
            row.slider.sliderReleased.connect(lambda k=label: self._face_commit(k))
            col.addWidget(row.label, r, 0)
            col.addWidget(row.slider, r, 1)
            col.addWidget(row.value, r, 2)
            self.face_rows[label] = (row, shapes)
        col.setRowStretch(len(self.FACE_SLIDERS) + 2, 1)
        return box

    def _expression(self, name):
        obj = self.target()
        if obj is None:
            return
        operators.call("human.face", object=obj.name, expression=name)
        self.sync()

    def _face_moved(self, label):
        row, shapes = self.face_rows[label]
        row.show(row.get())
        obj = self.target()
        if obj is None:
            return
        if row.slider.isSliderDown():   # live while dragging; the release makes the undo step
            face = dict(obj.props.get("face") or {})
            face.update({s: row.get() for s in shapes})
            obj.props["face"] = {k: v for k, v in face.items() if v > 0}
            events.emit("redraw")
        else:
            self._face_commit(label)

    def _face_drag_begin(self):
        obj = self.target()
        self._face_start = dict(obj.props.get("face") or {}) if obj is not None else None

    def _face_commit(self, label):
        row, shapes = self.face_rows[label]
        obj = self.target()
        if obj is None:
            return
        start, self._face_start = getattr(self, "_face_start", None), None
        if start is not None:   # back to before the drag: the operator call is the undo step
            obj.props["face"] = start
        operators.call("human.face", object=obj.name, values={s: row.get() for s in shapes})
        self.sync()

    # -- the human being edited -------------------------------------------------------------------------
    def target(self):
        scene = self.ctx.scene
        act = scene.active
        if act is not None and act.type == "HUMAN" and act in scene.objects:
            self._target_name = act.name
            return act
        return next((o for o in scene.objects if o.name == self._target_name and o.type == "HUMAN"), None)

    def _shape(self, obj):
        from ...humans import shape
        if obj is None or obj.props.get("body") != "blank":
            return shape.clean({})
        return shape.clean(obj.props.get("shape"))

    def sync(self):
        """Show the target human's values."""
        if self._drag_start is not None:
            return
        obj = self.target()
        sh = self._shape(obj)
        if obj is None:
            self.target_label.setText("  no human: ＋ New Human adds one")
        else:
            body = obj.props.get("body") or "mannequin"
            if body == "blank":
                body = f"shaped from {sh['base'].replace('_', ' ')}"
            self.target_label.setText(f"  editing {obj.name}  ·  {body}")
        for key, row in self.rows.items():
            row.set(sh.get(key, 0.0))
            row.slider.setEnabled(obj is not None)
        for k, b in self.base_buttons.items():
            b.setChecked(obj is not None and obj.props.get("body") == "blank" and sh["base"] == k)
        face = (obj.props.get("face") or {}) if obj is not None else {}
        real = obj is not None and bool(obj.props.get("body"))
        for row, shapes in self.face_rows.values():
            row.set(sum(float(face.get(k, 0.0)) for k in shapes) / len(shapes))
            row.slider.setEnabled(real)
        self.height.blockSignals(True)
        self.height.setValue(float(obj.props.get("height", 1.8)) * 100 if obj is not None else 180.0)
        self.height.setEnabled(obj is not None)
        self.height.blockSignals(False)
        self._info.start()

    # -- sliders ----------------------------------------------------------------------------------------
    def _values(self):
        return {k: row.get() for k, row in self.rows.items()}

    def _drag_begin(self):
        obj = self.target()
        if obj is not None:
            self._drag_start = (dict(obj.props.get("shape") or {}), obj.props.get("body"),
                                obj.props.get("height"))

    def _slider_moved(self, key):
        row = self.rows[key]
        row.show(row.get())
        if self._drag_start is not None:
            self._live.start()
        else:
            self._commit({key: row.get()})

    def _apply_live(self):
        """While dragging: reshape the human directly (no undo step yet)."""
        if busy.active():
            self._live.start()
            return
        from ...humans import shape
        obj = self.target()
        if obj is None or self._drag_start is None:
            return
        start_shape, start_body, start_height = self._drag_start
        old = shape.clean(start_shape if start_body == "blank" else {"base": self._base_now()})
        new = shape.clean(dict(old, **self._values(), base=old["base"]))
        before = shape.natural_height(old)
        after = shape.natural_height(new)
        h = float(start_height or before) if start_body == "blank" else before
        obj.props["body"] = "blank"
        obj.props["shape"] = new
        obj.props["height"] = round(h * after / before, 4)
        events.emit("redraw")
        self._info.start()

    def _drag_end(self):
        obj = self.target()
        start = self._drag_start
        self._drag_start = None
        if obj is None or start is None:
            return
        values = self._values()
        # back to where the drag began, then one operator call: one undo step
        start_shape, start_body, start_height = start
        obj.props["shape"] = start_shape
        if start_body is None:
            obj.props.pop("body", None)
        else:
            obj.props["body"] = start_body
        if start_height is None:
            obj.props.pop("height", None)
        else:
            obj.props["height"] = start_height
        self._commit(values)

    def _base_now(self):
        b = self.base_group.checkedButton()
        return next((k for k, v in self.base_buttons.items() if v is b), "female")

    def _commit(self, values, **kw):
        obj = self.target()
        if obj is None:
            return
        res = operators.call("human.shape", object=obj.name, values=values, **kw)
        if isinstance(res, dict) and res.get("error"):
            log.warn(res["error"])
        events.emit("redraw")
        self.sync()

    def _set_base(self, key):
        obj = self.target()
        if obj is None:
            self._new_human(key)
            return
        self._commit({}, base=key)

    def _reset(self):
        obj = self.target()
        if obj is not None:
            self._commit({}, base=self._shape(obj)["base"], reset=True)

    def _set_height(self, cm):
        obj = self.target()
        if obj is not None and abs(float(obj.props.get("height", 1.8)) * 100 - cm) > 0.05:
            operators.call("human.set", object=obj.name, height=cm / 100.0)
            events.emit("redraw")
            self._info.start()

    def _new_human(self, base=None):
        base = base if isinstance(base, str) else "female"
        obj = operators.call("object.add", kind="HUMAN", name="Person")
        if obj is None or isinstance(obj, dict):
            return
        self._target_name = obj.name
        operators.call("human.shape", object=obj.name, base=base, reset=True)
        events.emit("redraw")
        self.sync()

    # -- measurements -----------------------------------------------------------------------------------
    def _update_info(self):
        if busy.active():
            self._info.start()
            return
        from ...humans import measure, ops as hops, shape
        obj = self.target()
        if obj is None:
            self.measure_label.setText(f"<span style='color:{theme.TEXT_DIM}'>Select a human to see its "
                                       "measurements.</span>")
            for b in self.near_buttons:
                b.hide()
            return
        try:
            m = hops._scaled_measurements(obj)
        except Exception as e:   # a missing base body must not break the editor
            m = None
            log.warn(f"Human Editor: {e}")
        if m is None:
            self.measure_label.setText(f"<span style='color:{theme.TEXT_DIM}'>{obj.name} is the mannequin. Move a "
                                       "slider or pick a base to give it a real body.</span>")
            for b in self.near_buttons:
                b.hide()
            return
        from ...core import humanoid
        body = humanoid.rig_of(obj).body
        st = measure.stats()
        group = "child" if body.age == "child" else body.sex
        avg = st["groups"].get(group, {}).get("measurements", {}) if st else {}
        names = (("height", "Height"), ("chest", "Chest"), ("waist", "Waist"), ("hips", "Hips"), ("neck", "Neck"),
                 ("shoulders", "Shoulders"), ("upper_arm", "Upper arm"), ("thigh", "Thigh"), ("calf", "Calf"),
                 ("leg", "Leg"), ("arm", "Arm"))
        rows = []
        for k, label in names:
            a = avg.get(k)
            cmp = ""
            if a:
                diff = m[k] - a["mean"]
                color = theme.TEXT_DIM if abs(diff) < max(a["sd"], 1.0) else theme.ACCENT
                cmp = f"<td style='color:{color}; padding-left:8px'>{diff:+.0f}</td>"
            rows.append(f"<tr><td style='color:{theme.TEXT_DIM}'>{label}</td>"
                        f"<td align='right' style='padding-left:10px'><b>{m[k]:.0f}</b> cm</td>{cmp}</tr>")
        who = {"female": "female", "male": "male", "child": "child"}.get(group, "")
        self.measure_label.setText(
            f"<div style='color:{theme.TEXT_DIM}; font-size:10px; letter-spacing:1px'>MEASUREMENTS"
            f" &nbsp;·&nbsp; vs {len(st['groups'][group]['members']) if st and group in st['groups'] else 0} "
            f"{who} avatars</div><table cellspacing='0' cellpadding='1'>{''.join(rows)}</table>")
        near = shape.closest(self._shape(obj)) if obj.props.get("body") == "blank" else []
        for b, item in zip(self.near_buttons, near + [None] * 3):
            if item is None:
                b.hide()
                continue
            n, d = item
            b.setText(f"Look like {n.replace('_', ' ')}  ·  {d:.1f}")
            b.setProperty("avatar", n)
            b.show()

    def _look_like(self, name):
        if not name:
            return
        obj = self.target()
        if obj is None:
            self._new_human()
            obj = self.target()
        if obj is not None:
            self._commit({}, like=name)

    # -- the gallery ------------------------------------------------------------------------------------
    def _fill_gallery(self, *_):
        from ...humans import rocketbox
        words = self.search.text().lower().replace("_", " ").split()
        self.gallery.clear()
        shown = 0
        for name in rocketbox.NAMES:
            label = name.replace("_", " ")
            if words and not all(w in label.lower() for w in words):
                continue
            item = QListWidgetItem(self._icon(name), label)
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(f"{label} ({rocketbox.FOLDER[name]}): double-click to wear")
            self.gallery.addItem(item)
            shown += 1
        self.gallery_status.setText(f"{shown} avatars · Microsoft Rocketbox (MIT)")

    def _icon(self, name):
        from ...humans import rocketbox
        import os
        p = rocketbox.preview_path(name)
        if os.path.isfile(p):
            img = QImage(p)
            if not img.isNull():
                return QIcon(QPixmap.fromImage(img))
        if name not in self._previews:
            self._previews[name] = None
            self._pending.append(name)
        return QIcon(self._placeholder())

    def showEvent(self, e):
        super().showEvent(e)
        self._start_previews()

    def _start_previews(self):
        """Download the avatars' pictures one after another (once shown; never under tests)."""
        import os
        if self._preview_thread or not self._pending or os.environ.get("PYTEST_CURRENT_TEST"):
            return
        from ...humans import rocketbox

        def run():
            while self._pending:
                name = self._pending.pop(0)
                try:
                    ok = rocketbox.preview(name)
                except Exception:   # offline: placeholders stay
                    ok = None
                if ok:
                    self._jobs.put(lambda n=name: self._set_icon(n))
            self._preview_thread = None
        self._preview_thread = threading.Thread(target=run, daemon=True)
        self._preview_thread.start()

    def _placeholder(self):
        pm = QPixmap(60, 108)
        pm.fill(QColor(theme.PANEL_ALT))
        p = QPainter(pm)
        p.setPen(QColor(theme.TEXT_DIM))
        p.drawText(pm.rect(), Qt.AlignmentFlag.AlignCenter, "☺")
        p.end()
        return pm

    def _set_icon(self, name):
        for i in range(self.gallery.count()):
            it = self.gallery.item(i)
            if it.data(Qt.ItemDataRole.UserRole) == name:
                it.setIcon(self._icon(name))

    def _background(self, work, done):
        """Run work() on a thread, then done(result) on the UI thread."""
        def run():
            try:
                res = work()
            except Exception as e:   # network trouble: report, keep going
                res = None
                log.warn(f"Human Editor: {e}")
            self._jobs.put(lambda: done(res))
        threading.Thread(target=run, daemon=True).start()

    def _run_jobs(self):
        if busy.active():
            return
        while True:
            try:
                job = self._jobs.get_nowait()
            except queue.Empty:
                return
            job()

    def _picked(self):
        it = self.gallery.currentItem()
        return it.data(Qt.ItemDataRole.UserRole) if it is not None else None

    def _download_then(self, name, then):
        from ...humans import rocketbox
        self.gallery_status.setText(f"Downloading {name.replace('_', ' ')}…")
        self._background(lambda: rocketbox.fetch(name), lambda _r: (then(), self._fill_status()))

    def _fill_status(self):
        self.gallery_status.setText(f"{self.gallery.count()} avatars · Microsoft Rocketbox (MIT)")

    def _wear(self):
        name = self._picked()
        obj = self.target()
        if not name:
            return
        if obj is None:
            self._add()
            return
        target = obj.name
        self._download_then(name, lambda: (operators.call("human.wear", object=target, body=name),
                                           events.emit("redraw"), self.sync()))

    def _reshape(self):
        """The sliders, on the picked avatar itself (humans/shape.py: any avatar can be a base)."""
        name = self._picked()
        if not name:
            return
        if self.target() is None:
            self._new_human()
        target = self.target().name
        self._download_then(name, lambda: (operators.call("human.shape", object=target, base=name, reset=True),
                                           events.emit("redraw"), self.sync()))

    def _add(self):
        name = self._picked()
        if not name:
            return

        def then():
            res = operators.call("human.avatar_add", name=name)
            if isinstance(res, dict) and res.get("object"):
                self._target_name = res["object"]
            events.emit("redraw")
            self.sync()
        self._download_then(name, then)
