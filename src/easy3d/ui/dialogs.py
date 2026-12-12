"""Dialogs: render result window, preferences, F3 operator search."""

import os
import time

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QProgressBar, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget,
)

from .. import APP_NAME, __version__, addons
from ..core import busy, events, keymap, log, operators
from ..core.undo import stack as undo_stack
from ..core.native import describe as native_describe
from ..core.stub import not_implemented
from .widgets import FloatField, IntField


# =========================================================================
# Render window
# =========================================================================
class RenderWindow(QDialog):
    """Shows a render result, or a progressive render job (path tracer) refining live."""

    def __init__(self, result=None, parent=None, job=None):
        super().__init__(parent)
        self.job, self.result = job, result
        self.image = None
        w, h = (job.width, job.height) if job else (result.width, result.height)
        self.setWindowTitle(f"{APP_NAME} Render")
        self.resize(min(1280, w + 40), min(860, h + 110))
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.info = QLabel()
        top.addWidget(self.info)
        top.addStretch(1)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self._stop)
        self.stop.setVisible(job is not None)
        top.addWidget(self.stop)
        save = QPushButton("Save Image…")
        save.clicked.connect(self._save)
        top.addWidget(save)
        lay.addLayout(top)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.label)
        scroll.setWidgetResizable(True)
        lay.addWidget(scroll, 1)
        if job is None:
            self._show(result.rgba, result.width, result.height,
                       f"{result.engine}  •  {result.width}×{result.height}  •  {result.time_ms:.1f} ms"
                       + (f"  •  {result.message}" if result.message else ""),
                       overlay=f"{result.engine}\n{result.message}" if result.placeholder else None)
        else:   # the job renders on a worker thread; the window polls it
            job.start_thread()
            self.timer = QTimer(self)
            self.timer.timeout.connect(self._tick)
            self.timer.start(50)
            self._shown = None

    def _show(self, rgba, w, h, text, overlay=None):
        img = QImage(rgba, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        if overlay:   # placeholder engines label their stub output
            p = QPainter(img)
            p.setPen(QColor(255, 255, 255, 200))
            f = QFont()
            f.setPointSize(max(10, h // 40))
            p.setFont(f)
            p.drawText(img.rect(), Qt.AlignmentFlag.AlignCenter, overlay)
            p.end()
        self.image = img
        self.label.setPixmap(QPixmap.fromImage(img))
        self.info.setText(text)

    def _tick(self):
        if busy.active():   # another job is pumping events: wait for it
            return
        job = self.job
        if job.error is not None and job.done and self.timer.isActive():
            log.error(f"Render failed: {job.error}")
        rgba = job.rgba
        if rgba is not None and (rgba is not self._shown or job.done):
            self._shown = rgba
            state = "done" if job.done and not job.cancelled else ("stopped" if job.cancelled else "rendering")
            self._show(rgba, job.width, job.height,
                       f"{getattr(job, 'label', 'Ray Tracing')}  •  {job.width}×{job.height}  •  {job.samples}/{job.target} samples  •  "
                       f"{job.elapsed_ms / 1000:.1f} s  •  {state}" + ("  •  denoised" if job.denoised else ""))
        if job.done:
            self.timer.stop()
            self.stop.setVisible(False)
            log.info(f"Render finished: {job.samples} samples in {job.elapsed_ms / 1000:.1f} s")

    def _stop(self):
        if self.job and not self.job.done:
            self.job.cancel()
            self.job.wait(30)   # the worker finishes the current chunk and denoises
            self._tick()

    def closeEvent(self, ev):
        self._stop()
        super().closeEvent(ev)

    def reject(self):
        self._stop()
        super().reject()

    def _save(self):
        if self.image is None:
            return
        if self.job is not None and not self.job.done:
            log.warn("The render is still running: Stop it or wait, then save")
            return
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Render", "render.png",
            "PNG (*.png);;JPEG (*.jpg *.jpeg);;TIFF (*.tif *.tiff);;OpenEXR, linear + passes (*.exr)")
        if not path:
            return
        from ..render import output
        result = self.job.result() if self.job is not None else self.result
        try:
            output.save(result, path)
        except (OSError, ValueError) as exc:
            log.error(f"Could not save {path}: {exc}")


class AnimationRenderWindow(QDialog):
    """Renders an animation frame by frame without freezing the app: each path-traced frame runs on
    the render worker thread while this window polls it, shows it refining and saves it when done.
    Modal, so the scene is not edited mid-render; Stop (or closing) ends after the current chunk."""

    def __init__(self, ctx, frames, paths, file_format, parent=None):
        super().__init__(parent)
        self.ctx, self.frames, self.paths, self.file_format = ctx, frames, paths, file_format
        self.index, self.job, self.finished_at = 0, None, None
        self.was = ctx.scene.frame_current
        self.started = time.perf_counter()
        self.setWindowTitle(f"{APP_NAME} Render Animation")
        self.setModal(True)
        from ..render import ops as render_ops
        self.size = render_ops.render_size(ctx.scene)
        w, h = self.size
        self.resize(min(1280, w + 40), min(860, h + 140))
        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        self.info = QLabel()
        top.addWidget(self.info, 1)
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(self._stop)
        top.addWidget(self.stop)
        lay.addLayout(top)
        self.bar = QProgressBar()
        self.bar.setRange(0, len(frames))
        lay.addWidget(self.bar)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        scroll = QScrollArea()
        scroll.setWidget(self.label)
        scroll.setWidgetResizable(True)
        lay.addWidget(scroll, 1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(30)

    @property
    def running(self):
        return self.timer.isActive()

    def _preview(self, rgba, w, h):
        if rgba is not None and len(rgba) >= w * h * 4:
            img = QImage(rgba, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
            self.label.setPixmap(QPixmap.fromImage(img).scaled(
                self.label.width(), self.label.height(), Qt.AspectRatioMode.KeepAspectRatio,
                Qt.TransformationMode.SmoothTransformation))

    def _status(self, extra=""):
        n = len(self.frames)
        frame = self.frames[min(self.index, n - 1)]
        elapsed = time.perf_counter() - self.started
        self.info.setText(f"Frame {frame}  •  {min(self.index + 1, n)} of {n}  •  {elapsed:.0f} s" + extra)
        self.bar.setValue(self.index)

    def _start_frame(self):
        from ..render import ops as render_ops
        scene = self.ctx.scene
        scene.set_frame(self.frames[self.index])
        w, h = self.size
        view, proj, aperture, focus = render_ops.render_view(scene, w, h)
        engine = render_ops.render_engine(scene)
        if hasattr(engine, "start"):
            self.job = engine.start(scene, view, proj, w, h, aperture, focus)
            self.job.start_thread()
        else:   # raster: quick, render it here
            self._save(engine.render(scene, view, proj, w, h))

    def _save(self, result):
        from ..render import output
        if result is None:
            raise RuntimeError("the render engine produced no image")
        from ..core import edit
        edit.finish(self.ctx.scene, self.frames[self.index], result)
        self._preview(result.rgba, result.width, result.height)
        path = self.paths[self.index]
        output.save(result, path, self.file_format)
        log.info(f"Render Animation: frame {self.frames[self.index]} ({self.index + 1}/{len(self.frames)}) -> {path}")
        self.index += 1

    def _tick(self):
        if busy.active():   # another job is pumping events: wait for it
            return
        try:
            if self.job is None:
                if self.index >= len(self.frames):
                    self._end(f"Rendered {len(self.frames)} frames to {os.path.dirname(self.paths[0])}")
                    return
                self._status()
                self._start_frame()
                return
            job = self.job
            self._preview(job.rgba, job.width, job.height)
            self._status(f"  •  {job.samples}/{job.target} samples")
            if not job.done:
                return
            self.job = None
            if job.error is not None:
                raise RuntimeError(str(job.error))
            if job.cancelled:
                self._end(f"Stopped after {self.index} of {len(self.frames)} frames")
                return
            self._save(job.result())
        except (RuntimeError, OSError, ValueError) as exc:
            self.job = None
            log.error(f"Render Animation failed at frame {self.frames[min(self.index, len(self.frames) - 1)]}: {exc}")
            self._end(f"Failed: {exc}")

    def _end(self, text):
        self.timer.stop()
        self.stop.setText("Close")
        self.stop.clicked.disconnect()
        self.stop.clicked.connect(self.close)
        self.ctx.scene.set_frame(self.was)
        self.bar.setValue(self.index)
        self.info.setText(f"{text}  •  {time.perf_counter() - self.started:.0f} s")
        log.info(f"Render Animation: {text}")

    def _stop(self):
        if self.job is not None and not self.job.done:
            self.job.cancel()
            self.job.wait(30)   # the worker finishes its chunk
        if self.running:
            self.job = None
            self._end(f"Stopped after {self.index} of {len(self.frames)} frames")


class VideoRenderWindow(AnimationRenderWindow):
    """The animation render window writing one video file with the scene's soundtrack
    (render/video.py) instead of numbered images."""

    def __init__(self, ctx, frames, path, parent=None):
        super().__init__(ctx, frames, [path] * len(frames), None, parent)
        from ..render import video
        self.setWindowTitle(f"{APP_NAME} Render Video")
        self.video_path = path
        scene = ctx.scene
        audio, rate = None, 48000
        try:
            from ..audio import scene_audio
            if scene_audio.available():
                pcm, rate = scene_audio.render_pcm(scene)
                a = int((frames[0] - scene.frame_start) / scene.fps * rate) * 4
                audio = pcm[a:a + int(len(frames) / scene.fps * rate) * 4]
        except (RuntimeError, ValueError, OSError) as exc:
            log.warn(f"Render Video: no sound ({exc})")
        w, h = self.size
        self.writer = video.open_writer(path, w, h, scene.fps, audio, rate)

    def _save(self, result):
        from ..render import video
        if result is None:
            raise RuntimeError("the render engine produced no image")
        from ..core import edit
        edit.finish(self.ctx.scene, self.frames[self.index], result)
        self._preview(result.rgba, result.width, result.height)
        video.add_frame(self.writer, result.rgba, result.width, result.height)
        self.index += 1

    def _end(self, text):
        if self.writer is not None:
            try:
                self.writer.close()
            except (RuntimeError, OSError) as exc:
                text = f"Failed: {exc}"
            self.writer = None
        if text.startswith("Rendered"):
            text = f"Rendered {len(self.frames)} frames to {self.video_path}"
        super()._end(text)

    def closeEvent(self, ev):
        self._stop()
        super().closeEvent(ev)

    def reject(self):
        self._stop()
        super().reject()


# =========================================================================
# Preferences
# =========================================================================
class PreferencesDialog(QDialog):
    def __init__(self, ctx, addon_api, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.api = addon_api
        prefs = ctx.prefs
        self.setWindowTitle(f"{APP_NAME} Preferences")
        self.resize(820, 600)
        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)

        # Interface
        w = QWidget()
        f = QFormLayout(w)
        scale = FloatField(prefs.ui_scale, 0.05, 2, 0.5, 3)
        scale.valueChanged.connect(lambda v: (setattr(prefs, "ui_scale", v), not_implemented("Live UI scale")))
        f.addRow("Resolution Scale", scale)
        theme_c = QComboBox()
        theme_c.addItems(["Dark Grey", "Light  (placeholder)"])
        theme_c.currentIndexChanged.connect(lambda i: i and not_implemented("Light theme"))
        f.addRow("Theme", theme_c)
        f.addRow("Splash Screen", QCheckBox())
        tabs.addTab(w, "Interface")

        # Navigation
        w = QWidget()
        f = QFormLayout(w)
        for attr, label in (("orbit_with_rmb", "Orbit with Right Mouse (hold)"),
                            ("orbit_with_mmb", "Orbit with Middle Mouse"),
                            ("invert_zoom", "Invert Zoom Direction")):
            cb = QCheckBox()
            cb.setChecked(getattr(prefs, attr))
            cb.toggled.connect(lambda v, a=attr: setattr(prefs, a, v))
            f.addRow(label, cb)
        orbit_sel = QCheckBox()
        orbit_sel.toggled.connect(lambda v: v and not_implemented("Orbit around selection"))
        f.addRow("Orbit Around Selection", orbit_sel)
        tabs.addTab(w, "Navigation")

        # Keymap
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Key", "Action", "Context"])
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rows = keymap.all_rows()
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            for c, v in enumerate(row):
                table.setItem(r, c, QTableWidgetItem(v))
        km = QWidget()
        kl = QVBoxLayout(km)
        kl.addWidget(QLabel("Blender-like keymap (left click select). Editing keys is TODO(impl)."))
        kl.addWidget(table)
        tabs.addTab(km, "Keymap")

        # Add-ons
        aw = QWidget()
        al = QVBoxLayout(aw)
        self.addon_list = QListWidget()
        for rec in addons.all_addons():
            info = rec.info or {"name": rec.module_name}
            item = QListWidgetItem(f"{info.get('category', 'Misc')}: {info.get('name')}   —  {info.get('description', '')}")
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if rec.enabled else Qt.CheckState.Unchecked)
            item.setData(Qt.ItemDataRole.UserRole, rec.module_name)
            self.addon_list.addItem(item)
        self.addon_list.itemChanged.connect(self._addon_toggled)
        al.addWidget(QLabel(f"User add-ons folder: {addons.USER_DIR}"))
        al.addWidget(self.addon_list)
        install = QPushButton("Install from File  •")
        install.clicked.connect(lambda: not_implemented("Install add-on from .zip"))
        al.addWidget(install)
        tabs.addTab(aw, "Add-ons")

        # System
        w = QWidget()
        f = QFormLayout(w)
        dev = QComboBox()
        dev.addItems(["CPU", "GPU (CUDA)  •", "GPU (Vulkan)  •"])
        dev.currentIndexChanged.connect(lambda i: i and not_implemented("GPU render devices"))
        f.addRow("Render Device", dev)
        undo = IntField(prefs.undo_steps, 1, 256)
        undo.valueChanged.connect(lambda v: (setattr(prefs, "undo_steps", v), setattr(undo_stack, "limit", v)))
        f.addRow("Undo Steps", undo)
        autosave_min = IntField(prefs.autosave_minutes, 0, 60)
        autosave_min.setToolTip("Minutes between autosaves of unsaved work (0 = off). Used for crash recovery.")
        autosave_min.valueChanged.connect(lambda v: (setattr(prefs, "autosave_minutes", v), events.emit("prefs")))
        f.addRow("Autosave (minutes)", autosave_min)
        f.addRow("Native Core", QLabel(native_describe()))
        f.addRow("Version", QLabel(f"{APP_NAME} {__version__}"))
        tabs.addTab(w, "System")

        bottom = QHBoxLayout()
        bottom.addStretch(1)
        save = QPushButton("Save Preferences  •")
        save.clicked.connect(lambda: not_implemented("Save preferences to disk"))
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        bottom.addWidget(save)
        bottom.addWidget(close)
        lay.addLayout(bottom)

    def _addon_toggled(self, item):
        name = item.data(Qt.ItemDataRole.UserRole)
        if item.checkState() == Qt.CheckState.Checked:
            addons.enable(name, self.api)
        else:
            addons.disable(name, self.api)


# =========================================================================
# F3 operator search
# =========================================================================
class OperatorSearch(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.resize(520, 420)
        lay = QVBoxLayout(self)
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("⌕  Search operators...")
        self.list = QListWidget()
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self.edit.textChanged.connect(self._filter)
        self.edit.returnPressed.connect(self._run_current)
        self.list.itemActivated.connect(lambda *_: self._run_current())
        self._filter("")

    def _filter(self, text):
        self.list.clear()
        text = text.lower()
        for op in operators.all_operators():
            if text in op.label.lower() or text in op.idname:
                stub = "  •" if op.is_stub else ""
                item = QListWidgetItem(f"{op.label}{stub}      {op.idname}")
                item.setData(Qt.ItemDataRole.UserRole, op.idname)
                self.list.addItem(item)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run_current(self):
        item = self.list.currentItem()
        if item is not None:
            idname = item.data(Qt.ItemDataRole.UserRole)
            self.close()
            if idname not in ("object.add", "object.mode_set", "scene.frame_set"):
                operators.call(idname)
