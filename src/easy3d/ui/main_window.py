"""Main window: fixed layout (answer #13).

 +-------------------------------------------------------------+
 | File Edit Add Object Render Simulation Window Help          |
 +----+--------------------------------------+-----------------+
 |tool| viewport header                      | Outliner        |
 |bar |            3D Viewport               +-----------------+
 |    |                                      | Properties      |
 +----+--------------------------------------+                 |
 | Timeline | Nodes | UV/Image | Sound | Sims | Info           |
 +-------------------------------------------------------------+
 | status: messages                               scene stats  |
 +-------------------------------------------------------------+
"""

import os

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QDockWidget, QFrame, QHBoxLayout, QMainWindow, QMessageBox, QScrollArea, QSplitter,
                               QTabWidget, QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..core import autosave, busy, crash, events, files, log, operators
from ..core.undo import stack as undo_stack
from ..core.native import describe as native_describe
from ..core.startup import load_startup_scene
from ..core.mathutils import Mat4
from ..render import get_engine, pathtracer
from . import file_ui, menus
from .addon_api import AddonAPI
from .dialogs import AnimationRenderWindow, PreferencesDialog, RenderWindow
from .search import install as install_search
from .editors.asset_browser import AssetBrowser
from .editors.chat_panel import ChatPanel
from .editors.human_editor import HumanEditor
from .editors.hand_editor import HandEditor
from .editors.pose_editor import PoseEditor
from .editors.action_editor import ActionEditor
from .editors.scene_check_editor import SceneCheckEditor
from .editors.shot_editor import ShotEditor
from .editors.info_log import InfoLog
from .editors.node_editor import NodeEditor
from .editors.outliner import Outliner
from .editors.properties import PropertiesEditor
from .editors.sim_editor import SimulationEditor
from .editors.sound_editor import SoundEditor
from .editors.graph_editor import GraphEditor
from .editors.timeline import TimelineEditor
from .editors.uv_editor import UVImageEditor
from .status_bar import AppStatusBar
from .viewport.header import ViewportHeader
from .viewport.toolbar import ToolBar
from .viewport.viewport import Viewport


def _fit(editor):
    """A bottom-area editor that scrolls sideways when the window is narrow, instead of
    forcing its full width on the whole layout (which squeezed the Chat panel off screen)."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidget(editor)
    area.editor = editor
    return area


class MainWindow(QMainWindow):
    def __init__(self, ctx):
        super().__init__()
        self.ctx = ctx
        self.menus = {}
        self.addon_api = AddonAPI(self)
        self._render_windows = []
        self.setWindowTitle(f"{APP_NAME} {__version__}  —  (unsaved)")
        self.resize(1600, 960)

        # -- viewport column ----------------------------------------------------
        self.viewport = Viewport(ctx)
        self.toolbar = ToolBar(ctx)
        self.viewport.toolbarToggleRequested.connect(lambda: self.toolbar.setVisible(not self.toolbar.isVisible()))
        vp_box = QWidget()
        vb = QVBoxLayout(vp_box)
        vb.setContentsMargins(0, 0, 0, 0)
        vb.setSpacing(0)
        vb.addWidget(ViewportHeader(ctx, self.viewport))
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        row.addWidget(self.toolbar)
        row.addWidget(self.viewport, 1)
        vb.addLayout(row, 1)

        # -- bottom tabbed area ---------------------------------------------------
        self.bottom = QTabWidget()
        self.bottom.setDocumentMode(True)
        self.timeline = TimelineEditor(ctx)
        self.node_editor = NodeEditor(ctx)
        self.editor_tabs = {
            "TIMELINE": self.bottom.addTab(_fit(self.timeline), "⏱  Timeline"),
            "ASSETS": self.bottom.addTab(_fit(AssetBrowser(ctx)), "❖  Assets"),
            "HUMAN": self.bottom.addTab(_fit(HumanEditor(ctx)), "☺  Human Editor"),
            "POSE": self.bottom.addTab(_fit(PoseEditor(ctx)), "🕺  Pose Editor"),
            "HANDS": self.bottom.addTab(_fit(HandEditor(ctx)), "✋  Hand Editor"),
            "ACTIONS": self.bottom.addTab(_fit(ActionEditor(ctx)), "🎭  Action Editor"),
            "SHOT": self.bottom.addTab(_fit(ShotEditor(ctx)), "🎬  Shot Editor"),
            "CHECK": self.bottom.addTab(_fit(SceneCheckEditor(ctx)), "🔍  Scene Check"),
            "GRAPH": self.bottom.addTab(_fit(GraphEditor(ctx)), "∿  Graph Editor"),
            "NODES": self.bottom.addTab(_fit(self.node_editor), "⬡  Node Editor"),
            "UV": self.bottom.addTab(_fit(UVImageEditor(ctx)), "▦  UV / Image"),
            "SOUND": self.bottom.addTab(_fit(SoundEditor(ctx)), "♪  Sound Maker"),
            "SIMS": self.bottom.addTab(_fit(SimulationEditor(ctx)), "≈  Simulations"),
            "INFO": self.bottom.addTab(_fit(InfoLog()), "ⓘ  Info"),
        }
        events.subscribe("show_editor", self._show_editor)

        left = QSplitter(Qt.Orientation.Vertical)
        left.addWidget(vp_box)
        left.addWidget(self.bottom)
        left.setStretchFactor(0, 1)
        left.setSizes([680, 250])

        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(Outliner(ctx))
        self.properties = PropertiesEditor(ctx)
        right.addWidget(self.properties)
        right.setSizes([260, 640])

        main = QSplitter(Qt.Orientation.Horizontal)
        main.addWidget(left)
        main.addWidget(right)
        main.setStretchFactor(0, 1)
        main.setSizes([1210, 390])
        for s in (left, right, main):
            s.setChildrenCollapsible(False)
        right.setMinimumWidth(330)
        self.bottom.setMinimumHeight(160)
        self._splitters = (left, right, main)
        self._sized = False
        # The right column (Outliner + Properties) keeps the width the user gave it: only dragging
        # the handle changes it. (Reported: after Alt+Tabbing, Properties suddenly stretched wide.)
        self._right_width = None
        main.splitterMoved.connect(lambda *_: self._remember_right_width())
        main.installEventFilter(self)
        self.setCentralWidget(main)

        # -- chat with Claude (right dock, hidden until asked for) ------------------------------
        self.chat = ChatPanel(ctx)
        self.chat_dock = QDockWidget("Chat", self)
        self.chat_dock.setObjectName("ChatDock")
        self.chat_dock.setWidget(self.chat)
        self.chat_dock.setFeatures(QDockWidget.DockWidgetFeature.DockWidgetClosable
                                   | QDockWidget.DockWidgetFeature.DockWidgetMovable
                                   | QDockWidget.DockWidgetFeature.DockWidgetFloatable)
        self.chat_dock.setMinimumWidth(260)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.chat_dock)
        self.chat_dock.hide()

        self.setStatusBar(AppStatusBar(ctx))
        self._register_ui_operators()
        self._build_menubar()
        self.top_search = install_search(self, ctx)
        self._install_modes()
        events.subscribe("show_help", self._show_help)
        self.viewport.setFocus()

        # -- files, undo, autosave ----------------------------------------------------------
        files.ask_path = file_ui.ask_path(self, ctx)
        undo_stack.limit = ctx.prefs.undo_steps
        events.subscribe("file", lambda *_: self._update_title())
        events.subscribe("undo", lambda *_: self._update_title())
        self._autosave = QTimer(self)
        self._autosave.timeout.connect(self._autosave_tick)
        from .busy_ui import BusyUI
        self._busy_ui = BusyUI(self)   # bakes and renders keep the window alive, with Cancel
        events.subscribe("prefs", lambda *_: self._restart_autosave())
        self._restart_autosave()
        self._update_title()

    def _update_title(self):
        name = os.path.basename(self.ctx.filepath) if self.ctx.filepath else "(unsaved)"
        steps = undo_stack.steps
        dirty = bool(steps) and undo_stack._saved is not steps[undo_stack.index]
        self.setWindowTitle(f"{APP_NAME} {__version__}  —  {name}{' *' if dirty else ''}")

    def _restart_autosave(self):
        minutes = self.ctx.prefs.autosave_minutes
        if minutes > 0:
            self._autosave.start(int(minutes * 60_000))
        else:
            self._autosave.stop()

    def _autosave_tick(self):
        if self.viewport.modal is None and not busy.active():
            autosave.tick(self.ctx)

    def startup_checks(self):
        file_ui.startup_checks(self, self.ctx)

    def closeEvent(self, e):
        if not file_ui.maybe_save(self, self.ctx):
            e.ignore()
            return
        autosave.shutdown()
        crash.shutdown()
        self.chat.shutdown()
        super().closeEvent(e)

    def _guarded(self, idname):
        """Menu entries that replace the scene ask to save unsaved changes first."""
        if file_ui.maybe_save(self, self.ctx):
            operators.call(idname)

    def showEvent(self, e):
        super().showEvent(e)
        if not self._sized:   # apply proportions once the real window size is known
            self._sized = True
            left, right, main = self._splitters
            w, h = max(1000, self.width()), max(700, self.height())
            main.setSizes([w - 400, 400])
            left.setSizes([int(h * 0.70), int(h * 0.30)])
            right.setSizes([int(h * 0.30), int(h * 0.70)])
            self._right_width = 400
        QTimer.singleShot(0, self._keep_right_width)

    def _remember_right_width(self):
        self._right_width = self._splitters[2].sizes()[1]

    def eventFilter(self, obj, e):
        if obj is self._splitters[2] and e.type() in (QEvent.Type.Resize, QEvent.Type.LayoutRequest):
            QTimer.singleShot(0, self._keep_right_width)
        return super().eventFilter(obj, e)

    def _keep_right_width(self):
        """Put the right column back to the user's width if something else changed it."""
        main = self._splitters[2]
        want = self._right_width
        if want is None or self.isMinimized():
            return
        sizes = main.sizes()
        if len(sizes) != 2 or abs(sizes[1] - want) <= 2:
            return
        total = sum(sizes)
        left_min = max(200, main.widget(0).minimumSizeHint().width())
        width = max(main.widget(1).minimumWidth(), min(want, total - left_min))
        if abs(width - sizes[1]) <= 2:
            return
        if abs(sizes[1] - want) > 60:
            log.info(f"Layout: the side panel was {sizes[1]} px wide (kept at {width}); window {self.width()} px")
        main.setSizes([total - width, width])

    # =====================================================================
    # Operators that need the UI
    # =====================================================================
    def _register_ui_operators(self):
        operators.register("render.render", "Render Image", lambda ctx: self.render_image(), shortcut="F12")
        operators.register("render.animation_window", "Render Animation",
                           lambda ctx: self.render_animation(), shortcut="Ctrl F12", undo=False,
                           description="Render every frame to the output folder in a window, keeping the app "
                                       "responsive (agents: render.render_animation).")
        operators.register("render.video_window", "Render Video",
                           lambda ctx: self.render_video(), shortcut="Ctrl Shift F12", undo=False,
                           description="Render the frame range into one video file (.mp4 / .avi ...) with the "
                                       "scene's sound, in a window (agents: render.video).")
        operators.register("wm.preferences", "Preferences", lambda ctx: PreferencesDialog(ctx, self.addon_api, self).exec(),
                           shortcut="Ctrl ,")
        operators.register("wm.search", "Search Operators", lambda ctx: self._search(), shortcut="F3")
        operators.register("wm.new", "New File", lambda ctx: load_startup_scene(ctx), shortcut="Ctrl N",
                           description="Discard the scene and start from the baseplate.", destructive=True,
                           undo=False)
        operators.register("screen.play", "Play Animation", lambda ctx: self.timeline.toggle_play(), shortcut="Space")
        operators.register("wm.fullscreen", "Toggle Fullscreen", lambda ctx: self._fullscreen(), shortcut="F11")
        operators.register("wm.about", "About", lambda ctx: self._about())
        operators.register("wm.chat", "Chat with Claude", lambda ctx: self.show_chat(toggle=True),
                           description="Show or hide the Chat panel: ask Claude to build or change the scene.",
                           shortcut="Ctrl Shift C", undo=False)

    def show_chat(self, prompt=None, toggle=False):
        """Open the Chat panel; ``prompt`` is sent as the first message."""
        if toggle and self.chat_dock.isVisible() and not prompt:
            self.chat_dock.hide()
            return
        first = not self.chat_dock.isVisible()
        self.chat_dock.show()
        self.chat_dock.raise_()
        if first and not self.chat_dock.isFloating():
            want = int(max(300, min(440, self.width() * 0.26)))
            self.resizeDocks([self.chat_dock], [want], Qt.Orientation.Horizontal)
        self.chat.input.setFocus()
        if prompt:
            self.chat.send(prompt)

    def ask_user(self, questions):
        """An agent's ask_user popup: {question: answer}, or None when the user let it decide."""
        from .ask_dialog import ask
        return ask(questions, self)

    def confirm_agent_action(self, op, args):
        """Decision #48: destructive operators requested by an AI agent need the user's OK."""
        import json

        self.raise_()
        self.activateWindow()
        detail = json.dumps(args, indent=1) if args else "(no arguments)"
        answer = QMessageBox.question(
            self, "AI agent request",
            f"An AI agent wants to run:\n\n    {op.label}  ({op.idname})\n\n{detail}\n\nAllow it?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def render_image(self):
        scene = self.ctx.scene
        r = scene.render
        w = max(4, r.resolution_x * r.resolution_percent // 100)
        h = max(4, r.resolution_y * r.resolution_percent // 100)
        engine = get_engine(r.engine)
        cam = pathtracer.scene_camera(scene)
        if cam is not None:
            V, P, aperture, focus = pathtracer.camera_view(cam, w, h)
            source = f"camera {cam.name}"
        else:
            V, P = self.viewport.view_matrices()
            cam_vp = self.viewport.cam
            if not cam_vp.ortho:   # the render's own aspect ratio, not the viewport's
                P = Mat4.perspective(cam_vp.fov, w / h, cam_vp.near, cam_vp.far)
            aperture, focus, source = 0.0, 10.0, "the viewport (add a camera to frame renders)"
        if getattr(engine, "traced", False) and not engine.available():
            log.warn(f"{engine.label} needs a GPU with hardware ray tracing; rendering with the Raster engine")
            engine = get_engine("RASTER")
        log.info(f"Rendering {w}×{h} with {engine.label} from {source}...")
        if hasattr(engine, "start"):
            try:
                job = engine.start(scene, V, P, w, h, aperture, focus)
            except RuntimeError as exc:
                log.error(f"Render failed: {exc}")
                return
            win = RenderWindow(parent=self, job=job)
        else:
            result = engine.render(scene, V, P, w, h)
            if result is None:
                return
            win = RenderWindow(result, self)
            log.info(f"Render finished in {result.time_ms:.1f} ms")
        self._render_windows.append(win)
        win.show()

    def render_animation(self):
        from ..render import ops as render_ops
        try:
            plan = render_ops.animation_plan(self.ctx)
        except ValueError as exc:
            if "exist" not in str(exc):
                log.error(f"Render Animation: {exc}")
                return
            answer = QMessageBox.question(self, "Render Animation", f"{exc.args[0].split(';')[0]}. Replace them?")
            if answer != QMessageBox.StandardButton.Yes:
                return
            plan = render_ops.animation_plan(self.ctx, overwrite=True)
        win = AnimationRenderWindow(self.ctx, *plan, parent=self)
        self._render_windows.append(win)
        win.show()
        return win

    def render_video(self):
        from PySide6.QtWidgets import QFileDialog
        from ..render import video
        from .dialogs import VideoRenderWindow
        kinds = "MP4 video (*.mp4);;AVI video (*.avi);;WebM video (*.webm);;QuickTime (*.mov)" if video.ffmpeg()             else "AVI video (*.avi)"
        path, _ = QFileDialog.getSaveFileName(self, "Render Video", "render.mp4" if video.ffmpeg() else "render.avi",
                                              kinds)
        if not path:
            return None
        s = self.ctx.scene
        try:
            win = VideoRenderWindow(self.ctx, list(range(s.frame_start, s.frame_end + 1)), path, parent=self)
        except (ValueError, RuntimeError, OSError) as exc:
            log.error(f"Render Video: {exc}")
            return None
        self._render_windows.append(win)
        win.show()
        return win

    def _show_editor(self, key):
        idx = self.editor_tabs[key]
        self.bottom.setTabVisible(idx, True)     # asked for by name: shown in Simple mode too
        self.bottom.setCurrentIndex(idx)

    def _install_modes(self):
        from PySide6.QtWidgets import QHBoxLayout, QWidget
        from . import modes
        try:
            self.ctx.prefs.load()
        except Exception:   # noqa: BLE001 - defaults are fine
            pass
        switch = modes.install(self)
        corner = self._menu_corner = QWidget(self.menuBar())   # owned by the menu bar, not by Python
        row = QHBoxLayout(corner)
        row.setContentsMargins(0, 0, 4, 0)
        row.setSpacing(4)
        row.addWidget(self.top_search)
        row.addWidget(switch)
        self.menuBar().setCornerWidget(corner)

    def _search(self):
        self.top_search.focus()

    def _show_help(self, heading):
        from PySide6.QtWidgets import QDialog, QTextBrowser, QVBoxLayout
        from .search import help_sections
        body = dict(help_sections()).get(heading)
        if body is None:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Help: {heading}")
        dlg.resize(640, 460)
        lay = QVBoxLayout(dlg)
        tb = QTextBrowser()
        tb.setOpenExternalLinks(True)
        tb.setMarkdown("## " + heading + 2 * chr(10) + body)
        lay.addWidget(tb)
        dlg.show()
        self._help_dialog = dlg

    def _fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def _about(self):
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<h3>{APP_NAME} {__version__}</h3>"
                          "<p>A Blender-like 3D creation suite - skeleton build.</p>"
                          f"<p>{native_describe()}</p>"
                          "<p>Menu entries marked • are placeholders.</p>")

    # =====================================================================
    # Menu bar
    # =====================================================================
    def _shortcut_action(self, menu, idname, label=None):
        """Operator action that also owns a real keyboard shortcut (modifier/F keys)."""
        op = operators.get(idname)
        act = QAction((label or op.label) + ("  •" if op.is_stub else ""), self)
        if op.shortcut:
            act.setShortcut(QKeySequence(op.shortcut.replace(" ", "+")))
            act.setShortcutContext(Qt.ShortcutContext.WindowShortcut)
        if idname in ("wm.new", "wm.open", "wm.revert", "wm.recover_autosave"):
            act.triggered.connect(lambda _=False: self._guarded(idname))
        else:
            act.triggered.connect(lambda _=False: operators.call(idname))
        menu.addAction(act)
        return act

    def _fill_recent(self, menu):
        menu.clear()
        paths = files.recent_files()
        if not paths:
            menu.addAction("(empty)").setEnabled(False)
            return
        for p in paths:
            act = menu.addAction(os.path.basename(p))
            act.setToolTip(p)
            act.setEnabled(os.path.exists(p))
            act.triggered.connect(lambda _=False, path=p: self._open_recent(path))

    def _open_recent(self, path):
        if file_ui.maybe_save(self, self.ctx):
            operators.call("wm.open", filepath=path)

    def _build_menubar(self):
        mb = self.menuBar()
        sa = self._shortcut_action

        m = self.menus["File"] = mb.addMenu("File")
        sa(m, "wm.new")
        sa(m, "wm.open")
        recent = m.addMenu("Open Recent")
        recent.aboutToShow.connect(lambda: self._fill_recent(recent))
        sa(m, "wm.revert")
        sa(m, "wm.recover_autosave")
        m.addSeparator()
        sa(m, "wm.save")
        sa(m, "wm.save_as")
        m.addSeparator()
        sa(m, "wm.link")
        imp = m.addMenu("Import")
        for op in ("wm.import_obj", "wm.import_gltf", "wm.import_usd", "wm.import_fbx", "wm.import_stl"):
            menus.op_action(imp, op)
        exp = m.addMenu("Export")
        for op in ("wm.export_obj", "wm.export_gltf", "wm.export_usd", "wm.export_fbx", "wm.export_stl"):
            menus.op_action(exp, op)
        m.addSeparator()
        quit_ = m.addAction("Quit")
        quit_.setShortcut(QKeySequence("Ctrl+Q"))
        quit_.triggered.connect(self.close)

        m = self.menus["Edit"] = mb.addMenu("Edit")
        sa(m, "ed.undo")
        sa(m, "ed.redo")
        m.addAction("Undo History...").triggered.connect(lambda: file_ui.UndoHistoryDialog(self).exec())
        m.addSeparator()
        sa(m, "wm.search", "Operator Search...")
        m.addSeparator()
        sa(m, "wm.preferences", "Preferences...")

        m = self.menus["Add"] = menus.build_add_menu(self)
        mb.addMenu(m)

        m = self.menus["Object"] = mb.addMenu("Object")
        for op in ("object.duplicate", "object.join", "object.parent_set", "object.transform_apply",
                   "object.origin_set", "object.convert", "object.shade_smooth", "object.shade_flat"):
            menus.op_action(m, op)
        m.addSeparator()
        menus.op_action(m, "anim.keyframe_insert")
        m.addSeparator()
        menus.op_action(m, "object.hide")
        menus.op_action(m, "object.reveal")
        menus.op_action(m, "object.delete")

        m = self.menus["Render"] = mb.addMenu("Render")
        sa(m, "render.render")
        sa(m, "render.animation_window")
        sa(m, "render.video_window")
        menus.op_action(m, "render.view_render")
        m.addSeparator()
        m.addAction("Render Settings...").triggered.connect(lambda: log.info("See Properties ▸ Render tab"))

        m = self.menus["Simulation"] = mb.addMenu("Simulation")
        menus.op_action(m, "sim.bake_all")
        menus.op_action(m, "sim.free_all")
        m.addSeparator()
        m.addAction("Show Simulations Editor").triggered.connect(lambda: events.emit("show_editor", "SIMS"))
        m.addAction("Show Sound Maker").triggered.connect(lambda: events.emit("show_editor", "SOUND"))

        m = self.menus["Window"] = mb.addMenu("Window")
        sa(m, "wm.chat")
        sa(m, "wm.fullscreen")
        sa(m, "screen.play")
        m.addSeparator()
        for key, label in (("TIMELINE", "Timeline"), ("NODES", "Node Editor"), ("UV", "UV / Image Editor"),
                           ("SOUND", "Sound Maker"), ("SIMS", "Simulations"), ("INFO", "Info Log")):
            m.addAction(label).triggered.connect(lambda _=False, k=key: events.emit("show_editor", k))

        m = self.menus["Help"] = mb.addMenu("Help")
        sa(m, "wm.manual")
        menus.op_action(m, "wm.report_bug")
        m.addSeparator()
        m.addAction("About").triggered.connect(self._about)
        m.addSeparator()
