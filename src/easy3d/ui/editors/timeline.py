"""Timeline: playback controls, frame range and a scrubbable frame ruler."""

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QLabel, QToolButton, QVBoxLayout, QWidget

from ...core import busy, events, operators
from .. import theme
from ..widgets import EditorHeader, IntField

MARGIN = 24


class TimelineRuler(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setMinimumHeight(70)
        events.subscribe("frame", lambda *_: self.update())

    def _x_for(self, frame):
        s = self.ctx.scene
        span = max(1, s.frame_end - s.frame_start)
        return MARGIN + (frame - s.frame_start) / span * (self.width() - 2 * MARGIN)

    def _frame_at(self, x):
        s = self.ctx.scene
        span = max(1, s.frame_end - s.frame_start)
        t = (x - MARGIN) / max(1, self.width() - 2 * MARGIN)
        return max(s.frame_start, min(s.frame_end, round(s.frame_start + t * span)))

    def paintEvent(self, _):
        s = self.ctx.scene
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.PANEL_ALT))
        p.fillRect(QRectF(0, 0, self.width(), 22), QColor("#262626"))
        span = max(1, s.frame_end - s.frame_start)
        px_per_frame = (self.width() - 2 * MARGIN) / span
        step = next(st for st in (1, 2, 5, 10, 20, 50, 100, 250, 500, 1000) if st * px_per_frame >= 40)
        font = QFont(self.font())
        font.setPointSizeF(8.5)
        p.setFont(font)
        first = s.frame_start - s.frame_start % step
        for f in range(first, s.frame_end + 1, step):
            if f < s.frame_start:
                continue
            x = self._x_for(f)
            p.setPen(QPen(QColor("#3a3a3a"), 1))
            p.drawLine(QPointF(x, 22), QPointF(x, self.height()))
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(QRectF(x - 25, 2, 50, 18), Qt.AlignmentFlag.AlignCenter, str(f))

        # keyframes of the selected objects (the active object's brighter)
        from ...core import anim
        shown = {}
        for obj in s.selected or ([s.active] if s.active else []):
            for kf in anim.frames(obj):
                shown[kf] = shown.get(kf, False) or obj is s.active
        for kf, active in shown.items():
            x = self._x_for(kf)
            p.setPen(QPen(QColor("#202020"), 1))
            p.setBrush(QColor("#f0b030" if active else "#c8c8c8"))
            p.drawPolygon(QPolygonF([QPointF(x, 38), QPointF(x + 6, 44), QPointF(x, 50), QPointF(x - 6, 44)]))

        # strips (titles, fades, images: core/edit.py) along the bottom, markers / shots above them
        colors = {"TITLE": "#4f9fd8", "FADE": "#777777", "IMAGE": "#9a6fd0"}
        lanes = []      # last frame used per lane: overlapping strips stack upward
        for st in getattr(s, "strips", []) or []:
            lane = next((k for k, end in enumerate(lanes) if end < st["frame_start"]), len(lanes))
            if lane == len(lanes):
                lanes.append(st["frame_end"])
            lanes[lane] = st["frame_end"]
            x0, x1 = self._x_for(st["frame_start"]), self._x_for(st["frame_end"])
            r = QRectF(x0, self.height() - 14 - 12 * lane, max(3, x1 - x0), 10)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(colors.get(st.get("type"), "#888")))
            p.drawRoundedRect(r, 3, 3)
            label = st.get("text") or (f"fade {st.get('mode', '').lower()}" if st.get("type") == "FADE" else "image")
            p.setPen(QColor("white"))
            small = QFont(font)
            small.setPointSizeF(7)
            p.setFont(small)
            first = str(label).splitlines()[0] if str(label) else ""
            p.drawText(r.adjusted(3, -2, -2, 2), Qt.AlignmentFlag.AlignVCenter, first)
            p.setFont(font)
        for m in getattr(s, "markers", []) or []:
            x = self._x_for(m["frame"])
            cam = bool(m.get("camera"))
            p.setPen(QPen(QColor("#d9d9d9" if not cam else "#7fd0ff"), 1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x, 22), QPointF(x, self.height() - 16))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor("#7fd0ff" if cam else "#d9d9d9"))
            p.drawPolygon(QPolygonF([QPointF(x, 30), QPointF(x + 5, 24), QPointF(x - 5, 24)]))
            p.setPen(QColor("#7fd0ff" if cam else theme.TEXT_DIM))
            p.drawText(QRectF(x + 6, 22, 140, 14), Qt.AlignmentFlag.AlignLeft,
                       ("🎥 " if cam else "") + str(m.get("name", "")))

        # playhead
        x = self._x_for(s.frame_current)
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.drawLine(QPointF(x, 20), QPointF(x, self.height()))
        r = QRectF(x - 20, 1, 40, 20)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(theme.ACCENT))
        p.drawRoundedRect(r, 5, 5)
        p.setPen(QColor("white"))
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, str(s.frame_current))
        p.end()

    def mousePressEvent(self, e):
        self.ctx.scene.set_frame(self._frame_at(e.position().x()))

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self.ctx.scene.set_frame(self._frame_at(e.position().x()))


class TimelineEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        h = EditorHeader()
        h.add(self._btn("◆", "Insert Keyframe  (I)", lambda: operators.call("anim.keyframe_insert")))
        h.add(QLabel("  "))
        h.add(self._btn("⏮", "Jump to Start", lambda: self._jump(ctx.scene.frame_start)))
        h.add(self._btn("◀◀", "Previous Keyframe", lambda: operators.call("screen.keyframe_jump", next=False)))
        self.play_btn = self._btn("▶", "Play / Pause  (Space)", self.toggle_play)
        h.add(self.play_btn)
        h.add(self._btn("▶▶", "Next Keyframe", lambda: operators.call("screen.keyframe_jump", next=True)))
        h.add(self._btn("⏭", "Jump to End", lambda: self._jump(ctx.scene.frame_end)))
        h.add_stretch()
        h.add(QLabel("Frame"))
        self.frame = IntField(ctx.scene.frame_current, -100000, 100000)
        self.frame.setFixedWidth(70)
        self.frame.valueChanged.connect(lambda v: ctx.scene.set_frame(v))
        h.add(self.frame)
        h.add(QLabel("Start"))
        self.start = IntField(ctx.scene.frame_start, 0, 100000)
        self.start.setFixedWidth(70)
        self.start.valueChanged.connect(self._range_changed)
        h.add(self.start)
        h.add(QLabel("End"))
        self.end = IntField(ctx.scene.frame_end, 0, 100000)
        self.end.setFixedWidth(70)
        self.end.valueChanged.connect(self._range_changed)
        h.add(self.end)
        lay.addWidget(h)

        self.ruler = TimelineRuler(ctx)
        lay.addWidget(self.ruler, 1)
        events.subscribe("frame", lambda *_: self._sync())
        events.subscribe("scene", lambda *_: self._sync())
        events.subscribe("selection", lambda *_: self.ruler.update())

    def _btn(self, text, tip, fn, checkable=False):
        b = QToolButton()
        b.setText(text)
        b.setToolTip(tip)
        b.setProperty("flat", True)
        b.setCheckable(checkable)
        b.clicked.connect(lambda _=False: fn())
        return b

    def _sync(self):
        s = self.ctx.scene
        for w, v in ((self.frame, s.frame_current), (self.start, s.frame_start), (self.end, s.frame_end)):
            w.blockSignals(True)
            w.setValue(v)
            w.blockSignals(False)
        self.ruler.update()

    def _range_changed(self, *_):
        s = self.ctx.scene
        s.frame_start, s.frame_end = self.start.value(), max(self.start.value() + 1, self.end.value())
        self.ruler.update()

    def _jump(self, frame):
        self.ctx.scene.set_frame(frame)

    def _step(self, delta):
        s = self.ctx.scene
        s.set_frame(max(s.frame_start, min(s.frame_end, s.frame_current + delta)))

    def toggle_play(self):
        if self.timer.isActive():
            self.timer.stop()
            self.play_btn.setText("▶")
            self._sound().stop()
        else:
            self.timer.start(int(1000 / max(1, self.ctx.scene.fps)))
            self.play_btn.setText("⏸")
            self._start_sound()

    def _sound(self):
        if getattr(self, "_player", None) is None:
            from ...audio.playback import ScenePlayer
            self._player = ScenePlayer()
        return self._player

    def _start_sound(self):
        """The soundtrack plays along from the playhead (mixed again when the scene changed)."""
        try:
            self._sound().start(self.ctx.scene)
        except Exception as exc:   # sound must never stop playback
            from ...core import log
            log.warn(f"Sound: {exc}")

    def _tick(self):
        if busy.active():   # a bake / render is pumping events: don't change the frame under it
            return
        s = self.ctx.scene
        nxt = s.frame_current + 1
        if nxt > s.frame_end:
            nxt = s.frame_start
        s.set_frame(nxt)
        if nxt == s.frame_start:
            self._start_sound()
        for obj in s.objects:
            for sim in obj.simulations.values():
                sim.step(s, nxt)   # TODO(impl): solvers advance here
