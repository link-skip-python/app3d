"""Sound maker editor: procedural SFX synth (left) + audio sequencer tracks (right)."""

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSplitter, QVBoxLayout,
    QWidget,
)

from ...audio.sequencer import Clip
from ...audio.synth import PRESETS, SfxSynth
from ...core import events
from .. import theme
from ..widgets import EditorHeader, FloatField

TRACK_H = 34
HEAD_W = 110


class WaveformView(QWidget):
    def __init__(self):
        super().__init__()
        self.samples = None
        self.setMinimumHeight(70)

    def set_samples(self, samples):
        self.samples = samples
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#1c1c1c"))
        mid = self.height() / 2
        p.setPen(QPen(QColor("#3a3a3a"), 1))
        p.drawLine(QPointF(0, mid), QPointF(self.width(), mid))
        if not self.samples:
            p.setPen(QColor(theme.TEXT_DIM))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Press Generate to make the sound")
            return
        p.setPen(QPen(QColor(theme.ACCENT), 1))
        n = len(self.samples)
        w = max(1, self.width())
        for x in range(w):
            s = self.samples[int(x / w * n)]
            p.drawLine(QPointF(x, mid - s * mid), QPointF(x, mid + s * mid))


class SequencerView(QWidget):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.setMinimumHeight(90)
        events.subscribe("frame", lambda *_: self.update())

    def _x(self, frame):
        s = self.ctx.scene
        span = max(1, s.frame_end - s.frame_start)
        return HEAD_W + (frame - s.frame_start) / span * (self.width() - HEAD_W - 10)

    def paintEvent(self, _):
        seq = self.ctx.scene.sequencer
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.PANEL_ALT))
        if seq is None:
            return
        font = QFont(self.font())
        font.setPointSizeF(9)
        p.setFont(font)
        for i, track in enumerate(seq.tracks):
            y = 6 + i * TRACK_H
            p.fillRect(QRectF(0, y, HEAD_W - 4, TRACK_H - 4), QColor(theme.HEADER))
            p.setPen(QColor(theme.TEXT))
            p.drawText(QRectF(8, y, HEAD_W - 12, TRACK_H - 4), Qt.AlignmentFlag.AlignVCenter, track.name)
            p.fillRect(QRectF(HEAD_W, y, self.width() - HEAD_W, TRACK_H - 4), QColor("#2f2f2f"))
            for clip in track.clips:
                x0, x1 = self._x(clip.start_frame), self._x(clip.start_frame + clip.length_frames)
                r = QRectF(x0, y + 2, max(6, x1 - x0), TRACK_H - 8)
                p.setPen(QPen(QColor("#111"), 1))
                p.setBrush(QColor("#2f7f6f"))
                p.drawRoundedRect(r, 4, 4)
                p.setPen(QColor("white"))
                p.drawText(r.adjusted(6, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, clip.name)
        x = self._x(self.ctx.scene.frame_current)
        p.setPen(QPen(QColor(theme.ACCENT), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, self.height()))


class SoundEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.synth = SfxSynth()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        h = EditorHeader()
        h.add(QLabel("Sound Maker"))
        h.add_stretch()
        for label, fn in (("+ Track", self._add_track), ("+ Clip at Playhead", self._add_clip),
                          ("Import Audio…", self._import), ("▶ Play Scene", self._play_scene),
                          ("■ Stop", self._stop), ("Mixdown…", self._mixdown)):
            b = QPushButton(label)
            b.clicked.connect(lambda _=False, f=fn: f())
            h.add(b)
        lay.addWidget(h)

        split = QSplitter(Qt.Orientation.Horizontal)
        # -- synth panel
        synth = QWidget()
        sl = QVBoxLayout(synth)
        sl.setContentsMargins(10, 8, 10, 8)
        form = QFormLayout()
        self.preset = QComboBox()
        self.preset.addItems(PRESETS.keys())
        self.preset.currentTextChanged.connect(self._load_preset)
        form.addRow("Preset", self.preset)
        self.params = {}
        for key in ("duration", "pitch", "noise", "punch", "decay", "reverb"):
            f = FloatField(0.0, 0.05, 2, 0, 10)
            self.params[key] = f
            form.addRow(key.title(), f)
        sl.addLayout(form)
        row = QHBoxLayout()
        gen = QPushButton("♪  Generate")
        gen.clicked.connect(self._generate)
        prev = QPushButton("▶  Preview")
        prev.clicked.connect(self._preview)
        exp = QPushButton("Export WAV…")
        exp.clicked.connect(self._export)
        row.addWidget(gen)
        row.addWidget(prev)
        row.addWidget(exp)
        sl.addLayout(row)
        self.wave = WaveformView()
        sl.addWidget(self.wave, 1)
        scroll = QScrollArea()
        scroll.setWidget(synth)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        split.addWidget(scroll)
        # -- sequencer
        self.seq_view = SequencerView(ctx)
        split.addWidget(self.seq_view)
        split.setSizes([380, 800])
        lay.addWidget(split, 1)
        self._load_preset(self.preset.currentText())

    def _load_preset(self, name):
        for k, v in PRESETS[name].items():
            if k in self.params:
                self.params[k].set_quiet(v)

    def _generate(self):
        params = {k: f.value() for k, f in self.params.items()}
        self.wave.set_samples(self.synth.generate(self.preset.currentText(), params))

    def _preview(self):
        if self.synth.last_samples is None:
            self._generate()
        self.synth.preview()

    def _save_path(self, title, name):
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getSaveFileName(self, title, name, "WAV audio (*.wav)")
        return path

    def _export(self):
        if self.synth.last_samples is None:
            self._generate()
        path = self._save_path("Export Sound Effect", f"{self.preset.currentText()}.wav")
        if path:
            self.synth.export_wav(path)

    def _mixdown(self):
        from ...core import operators
        path = self._save_path("Mixdown Scene Audio", "soundtrack.wav")
        if path:
            operators.call("sound.mixdown", filepath=path, overwrite=True)

    def _import(self):
        from PySide6.QtWidgets import QFileDialog
        from ...audio import synth
        path, _ = QFileDialog.getOpenFileName(self, "Import Audio", "", "WAV audio (*.wav)")
        if not path:
            return
        data, channels, rate, width, _ = synth.read_wav(path)
        s = self.ctx.scene
        seconds = len(data) / max(1, channels * width * rate)
        import os
        s.sequencer.add_clip(min(1, len(s.sequencer.tracks) - 1),
                             Clip(os.path.basename(path), s.frame_current, max(1, int(seconds * s.fps)), path))
        self.seq_view.update()

    def _play_scene(self):
        from ...audio.playback import ScenePlayer
        if getattr(self, "_player", None) is None:
            self._player = ScenePlayer()
        self._player.start(self.ctx.scene)

    def _stop(self):
        from ...audio import playback
        playback.stop()

    def _add_track(self):
        self.ctx.scene.sequencer.add_track()
        self.seq_view.update()

    def _add_clip(self):
        s = self.ctx.scene
        preset = self.preset.currentText()
        length = max(1, int(self.params["duration"].value() * s.fps))
        s.sequencer.add_clip(0, Clip(preset, s.frame_current, length, f"synth:{preset}"))
        self.seq_view.update()
