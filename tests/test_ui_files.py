"""UI flows of Phase 3 on an offscreen Qt platform: undo of viewport transforms and panel edits,
Ctrl+Z, title, save / unsaved-changes prompt / Open Recent, crash recovery prompt, autosave cleanup."""

import json
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from PySide6.QtCore import QPointF, Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from easy3d.core import autosave, events, files, operators  # noqa: E402
from easy3d.core.undo import stack  # noqa: E402


@pytest.fixture(scope="module")
def _window():
    """One main window for the module, like the real app (editors subscribe to global events for
    the life of the process, so windows are never torn down and rebuilt)."""
    from easy3d.core.context import ctx as global_ctx
    from easy3d.core.startup import load_startup_scene
    from easy3d.ui.file_ui import UndoCheckpoints
    from easy3d.ui.main_window import MainWindow
    app = QApplication.instance() or QApplication([])
    load_startup_scene(global_ctx)
    w = MainWindow(global_ctx)
    w.resize(1200, 800)
    w.show()
    w.activateWindow()
    QTest.qWaitForWindowActive(w, 2000)
    f = UndoCheckpoints(app)
    app.installEventFilter(f)
    yield w
    app.removeEventFilter(f)
    files.ask_path = None


@pytest.fixture
def win(ctx, _window):
    _window.activateWindow()
    files.ask_path = None
    pump()
    return _window


def pump():
    for _ in range(3):
        QApplication.processEvents()


def test_modal_move_is_one_step(ctx, win):
    cube = operators.call("object.add", kind="CUBE")
    vp = win.viewport
    c = QPointF(vp.rect().center())
    vp._start_modal("MOVE", c)
    for dx in (10, 40, 80):                      # dragging records nothing
        vp.modal.update(QPointF(c.x() + dx, c.y()))
        pump()
    vp._finish_modal(True)
    assert [s.label for s in stack.steps[-2:]] == ["Add Object", "Move"]
    moved = tuple(cube.location)
    win.activateWindow()                         # the offscreen platform deactivates it while pumping
    QTest.qWaitForWindowActive(win, 2000)
    vp.setFocus()
    QTest.keyClick(vp, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    pump()
    assert tuple(cube.location) != moved


def test_panel_edit_becomes_step(ctx, win):
    from easy3d.ui.editors.properties import PropertiesEditor
    cube = operators.call("object.add", kind="CUBE")
    cube.location.z = 7.0
    QTest.keyRelease(win.findChild(PropertiesEditor), Qt.Key.Key_Tab)
    pump()
    assert stack.steps[-1].label == "Properties edit"


def test_save_title_and_recent(ctx, win, tmp_path, monkeypatch):
    operators.call("object.add", kind="CUBE")
    assert win.windowTitle().endswith("*")
    target = str(tmp_path / "shot.usdc")
    files.ask_path = lambda mode, title, flt: target
    operators.call("wm.save")
    assert os.path.exists(target) and win.windowTitle().endswith("shot.usdc")
    operators.call("object.add", kind="CONE")
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Discard)
    win._guarded("wm.new")
    assert [o.name for o in ctx.scene.objects] == ["Baseplate"]
    win._open_recent(target)
    assert [o.name for o in ctx.scene.objects] == ["Baseplate", "Cube"]


def test_cancel_keeps_scene(ctx, win, monkeypatch):
    operators.call("object.add", kind="CUBE")
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Cancel)
    win._guarded("wm.new")
    assert "Cube" in [o.name for o in ctx.scene.objects]


def test_recovery_prompt(ctx, win, monkeypatch):
    autosave.start(ctx)
    operators.call("object.add", kind="TORUS")
    autosave.tick(ctx)
    info, usd = autosave._paths()
    dinfo, dusd = autosave._paths(999996)
    os.replace(usd, dusd)
    d = json.load(open(info, encoding="utf-8"))
    d["pid"] = 999996
    json.dump(d, open(dinfo, "w", encoding="utf-8"))
    os.remove(info)
    from easy3d.core.startup import load_startup_scene
    load_startup_scene(ctx)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Yes)
    win.startup_checks()
    assert "Torus" in [o.name for o in ctx.scene.objects]
    assert win.windowTitle().endswith("*")
    win._autosave_tick()
    assert os.path.exists(autosave._paths()[1])
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.Discard)
    win.close()
    assert not os.path.exists(autosave._paths()[1])


def _edit_cube(ctx, win):
    from easy3d.core import editmesh as em
    cube = operators.call("object.add", kind="CUBE")
    operators.call("object.mode_set", mode="EDIT")
    vp = win.viewport
    vp.cam.set_view("TOP")
    vp.frame_objects([cube])
    vp.grab()                                         # paints (collects pick data) even when not exposed
    return cube, vp, em


def test_edit_mode_extrude_and_cancel(ctx, win):
    cube, vp, em = _edit_cube(ctx, win)
    try:
        operators.call("mesh.select_by_normal", direction=[0, 0, 1])
        c = QPointF(vp.rect().center())
        vp.run_action("extrude_move")
        assert vp.modal is not None and vp.modal.axis_vec is not None
        vp.modal.update(QPointF(c.x(), c.y() - 60))
        vp._finish_modal(False)                      # cancel: the extrusion is taken back
        assert len(cube.data.faces) == 6
        vp.run_action("extrude_move")
        vp.modal.update(QPointF(c.x() + 3, c.y() - 3))
        vp._finish_modal(True)
        assert len(cube.data.faces) == 10 and stack.steps[-1].label == "Extrude"
        assert em.manifold_report(cube.data)["boundary"] == 0
    finally:
        operators.call("object.mode_set", mode="OBJECT")


def test_edit_mode_face_click_and_knife(ctx, win):
    cube, vp, em = _edit_cube(ctx, win)
    try:
        ctx.edit_select_mode = "FACE"
        vp.grab()
        c = QPointF(vp.rect().center())
        vp._click_select(c, False)                   # top view: the top face's dot is in the middle
        top = em.selected_faces(cube.data)
        assert len(top) == 1 and em.face_normal(cube.data.verts, cube.data.faces[top[0]]).z > 0.9
        ctx.edit_select_mode = "VERT"
        before = len(cube.data.faces)
        vp.knife = [QPointF(c.x() - 400, c.y() + 5), QPointF(c.x() + 400, c.y() + 5)]
        vp._knife_cut()                              # straight across, through the top and the bottom
        assert len(cube.data.faces) > before
        assert em.manifold_report(cube.data)["boundary"] == 0
    finally:
        ctx.edit_select_mode = "VERT"
        operators.call("object.mode_set", mode="OBJECT")


def test_modifier_page(ctx, win):
    from easy3d.core import modifiers
    from easy3d.ui.editors.properties import PAGES, PropertiesEditor
    from easy3d.ui.widgets import IntField
    props = win.findChild(PropertiesEditor)
    cube = operators.call("object.add", kind="CUBE")
    props.tabs.setCurrentIndex([p[0] for p in PAGES].index("modifiers"))
    props._mod_op("object.modifier_add", cube, type="SUBSURF")
    pump()
    props.rebuild()
    levels = [f for f in props.pages["modifiers"].findChildren(IntField)]
    assert levels, "the Subdivision panel shows its level fields"
    levels[0].setValue(3)
    assert cube.modifiers[0]["levels"] == 3
    assert len(modifiers.evaluated(cube).faces) == 6 * 4 ** 3
    props._mod_op("object.modifier_apply", cube, modifier=0)
    assert cube.modifiers == [] and len(cube.data.faces) == 384


def test_node_editor_edits_geometry_nodes(ctx, win):
    from easy3d.core import editmesh as em
    from easy3d.core import modifiers
    from easy3d.ui.editors.node_editor import NodeEditor
    from easy3d.ui.widgets import Vec3Field
    ed = NodeEditor(ctx)
    cube = operators.call("object.add", kind="CUBE")
    operators.call("object.modifier_add", type="NODES")
    ed.type_combo.setCurrentIndex(ed.type_combo.findData("GEOMETRY"))
    ed.load()
    assert ed.tree is ctx.scene.node_trees["GEOMETRY"]
    tf = next(i for i in ed.items.values() if i.node.type.idname == "transform")
    tf.setSelected(True)
    scale = ed.side_fields["Scale"]
    assert isinstance(scale, Vec3Field)
    scale.fields[2].setValue(2.0)
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(16)
    ed._new_group()
    assert ed.tree.name.startswith("Geometry Nodes.") and ed.group_combo.isVisibleTo(ed)


def test_node_editor_sound_graphs(ctx, win):
    from easy3d.audio import playback, sound_graph
    from easy3d.ui.editors.node_editor import NodeEditor
    if not sound_graph.available():
        pytest.skip("native core missing")
    assert not playback.enabled()      # tests never reach the speakers
    ed = NodeEditor(ctx)
    ed.type_combo.setCurrentIndex(ed.type_combo.findData("SOUND"))
    ed.load()
    assert ed.tree is ctx.scene.node_trees["SOUND"] and ed.play_btn.isVisibleTo(ed)
    ed._new_sound("Bell")
    assert ed.tree.name == "Bell" and ed.group_combo.currentData() == "Bell"
    flt = next(i for i in ed.items.values() if i.node.type.idname == "filter")
    flt.setSelected(True)
    assert "Cutoff" in ed.side_fields and "type" in ed.side_fields
    ed.side_fields["type"].setCurrentText("LOWPASS")
    assert flt.node.values["type"] == "LOWPASS"
    ed._play_sound()     # renders; playback is off under pytest
    ed.type_combo.setCurrentIndex(ed.type_combo.findData("COMPOSITOR"))
    assert not ed.play_btn.isVisibleTo(ed)


def test_sculpt_and_paint_strokes_in_the_viewport(ctx, win):
    from easy3d.core import sculpt
    if not sculpt.available():
        pytest.skip("native core missing")
    cube = operators.call("object.add", kind="CUBE")
    operators.call("sculpt.remesh", object=cube.name, voxel_size=0.1)
    vp = win.viewport
    vp.cam.set_view("TOP")
    vp.frame_objects([cube])
    c = QPointF(vp.rect().center())
    try:
        operators.call("object.mode_set", mode="SCULPT")
        ctx.tool = "draw"
        top = max(v.z for v in cube.data.verts)
        assert vp._sculpt_begin(c, False, False)
        vp._sculpt_move(QPointF(c.x() + 30, c.y()))
        vp._sculpt = None
        assert max(v.z for v in cube.data.verts) > top
        operators.call("object.mode_set", mode="VERTEX_PAINT")
        ctx.tool = "draw"
        assert vp._sculpt_begin(c, False, False)
        vp._sculpt = None
        assert cube.data.colors_valid()
        operators.call("object.mode_set", mode="WEIGHT_PAINT")
        vp.grab()                                     # the heat map is uploaded / drawn
        assert cube.data.show_weights == ""
        assert vp._sculpt_begin(c, False, False)
        vp._sculpt = None
        assert cube.data.active_group == "Group" and max(cube.data.vertex_groups["Group"]) > 0.5
    finally:
        operators.call("object.mode_set", mode="OBJECT")



def test_fly_with_right_mouse_and_wasd(ctx, win):
    """Hold the right mouse button: W flies forward, drag looks around in place, A alone does not select all."""
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtCore import QEvent
    vp = win.viewport
    vp.cam.set_view("FRONT")
    c = QPointF(vp.rect().center())

    def mouse(kind, btn):
        QApplication.sendEvent(vp, QMouseEvent(kind, c, vp.mapToGlobal(c), btn,
                                               btn if kind == QEvent.Type.MouseButtonPress else Qt.MouseButton.NoButton,
                                               Qt.KeyboardModifier.NoModifier))

    def key(kind, k):
        QApplication.sendEvent(vp, QKeyEvent(kind, k, Qt.KeyboardModifier.NoModifier))

    eye0 = vp.cam.eye()
    fwd = vp.cam.basis()[0]
    mouse(QEvent.Type.MouseButtonPress, Qt.MouseButton.RightButton)
    key(QEvent.Type.KeyPress, Qt.Key.Key_W)
    assert vp._fly_timer.isActive()
    vp._fly_last -= 0.05
    vp._fly_tick()
    moved = vp.cam.eye() - eye0
    assert moved.dot(fwd) > 0.1 and abs(moved.length() - moved.dot(fwd)) < 1e-6
    key(QEvent.Type.KeyRelease, Qt.Key.Key_W)
    eye1 = vp.cam.eye()
    vp._nav = "orbit"
    vp._last = c
    QApplication.sendEvent(vp, QMouseEvent(QEvent.Type.MouseMove, QPointF(c.x() + 40, c.y()), vp.mapToGlobal(c),
                                           Qt.MouseButton.NoButton, Qt.MouseButton.RightButton,
                                           Qt.KeyboardModifier.NoModifier))
    assert (vp.cam.eye() - eye1).length() < 1e-6          # looked around without moving
    mouse(QEvent.Type.MouseButtonRelease, Qt.MouseButton.RightButton)
    assert not vp._fly_timer.isActive() and not vp._fly_keys and not vp._fly_used
    # without the right button WASD keeps its normal meaning
    assert not vp._fly_key(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier), True)


def test_long_jobs_show_progress_and_cancel(ctx, win, monkeypatch):
    """A long job keeps the window alive: a progress window with Cancel, and playback waits."""
    from easy3d.core import busy
    from easy3d.ui import busy_ui
    ui = win._busy_ui
    monkeypatch.setattr(busy, "INTERVAL", 0.0)
    monkeypatch.setattr(busy_ui, "SHOW_AFTER", 0.0)
    timeline_frames = []
    with pytest.raises(busy.Cancelled):
        with busy.task("Bake Smoke"):
            busy.tick("Smoke: frame 1 of 10", 0.1)
            assert ui.dialog is not None and ui.dialog.isVisible()
            assert "Smoke: frame 1" in ui.dialog.labelText() and ui.dialog.value() == 100
            assert ui.dialog.isModal()
            ctx.scene.frame_current = 3
            from easy3d.ui.editors.timeline import TimelineEditor
            for tl in win.findChildren(TimelineEditor):
                tl._tick()                       # playback must not move the frame mid-job
            timeline_frames.append(ctx.scene.frame_current)
            ui.dialog.canceled.emit()
            busy.tick("Smoke: frame 2 of 10", 0.2)
    assert timeline_frames == [3]
    assert ui.dialog is None and not ui.cancelled and not busy.active()


def test_long_status_messages_do_not_widen_the_window(ctx, win):
    """A long log line (an agent's tool call with its arguments) used to force the window wider."""
    from easy3d.core import events, log
    app = QApplication.instance()
    w = win.width()
    log.info("Agent ▸ Place Object " + "{\"object\": \"A rather long object name\", \"relation\": \"ON\"} " * 12)
    events.emit("status", "Move  X 1.234 m  Y 5.678 m  Z 9.0 m " * 10)
    for _ in range(5):
        app.processEvents()
    assert win.width() == w and win.minimumSizeHint().width() < 1200
    assert win.statusBar().msg.text().startswith("Move")         # the full text is kept (tooltip)
    events.emit("status", "")


def test_side_panel_keeps_its_width(ctx, win):
    """Only dragging the handle changes the right column; anything else is put back."""
    left, right, main = win._splitters
    total = sum(main.sizes())
    main.setSizes([total - 380, 380])
    win._remember_right_width()                   # as if the user dragged it there
    main.setSizes([total - 520, 520])            # something else stretches it
    win._keep_right_width()
    assert abs(main.sizes()[1] - 380) <= 2, (main.sizes(), win._right_width, win.isMinimized(), main.isVisible(), win.windowState())


def test_widget_deleted_before_the_undo_checkpoint(ctx, win):
    """A click can rebuild the panel it was in (Bake in Physics), deleting the button before the
    deferred undo checkpoint runs; that used to raise 'Internal C++ object already deleted'."""
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QPushButton
    from easy3d.ui.editors.properties import PropertiesEditor
    from easy3d.ui.file_ui import UndoCheckpoints
    f = UndoCheckpoints()
    props = win.findChildren(PropertiesEditor)[0]
    button = QPushButton("Bake", props)
    release = QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(1, 1), QPointF(1, 1),
                          Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    f.eventFilter(button, release)
    shiboken = pytest.importorskip("shiboken6")
    shiboken.delete(button)
    f._flush()                                   # must not touch the deleted widget
    assert f._pending is None


def test_render_animation_window_keeps_the_app_responsive(ctx, win, tmp_path):
    """Render ▸ Render Animation returns at once and renders frame by frame from a timer (path-traced
    frames on the render thread), so Windows never sees the app stop responding."""
    import time
    r = ctx.scene.render
    r.engine, r.output_path = "RASTER", str(tmp_path) + os.sep
    r.resolution_x, r.resolution_y, r.resolution_percent = 64, 36, 100
    ctx.scene.frame_start, ctx.scene.frame_end = 1, 5
    operators.call("scene.frame_set", frame=2)
    t = time.perf_counter()
    w = operators.call("render.animation_window", raise_errors=True)
    assert time.perf_counter() - t < 1.0
    deadline = time.perf_counter() + 60
    while w.running and time.perf_counter() < deadline:
        QApplication.processEvents()
    assert not w.running
    assert sorted(f for f in os.listdir(tmp_path) if f.endswith(".png")) == [f"{i:04d}.png" for i in range(1, 6)]
    assert ctx.scene.frame_current == 2
    w.close()


def test_render_video_window_writes_a_video_with_sound(ctx, win, tmp_path):
    """Render ▸ Render Video: the same non-blocking window, writing one AVI with the soundtrack."""
    import time
    from easy3d.render import video
    from easy3d.ui.dialogs import VideoRenderWindow
    r = ctx.scene.render
    r.engine = "RASTER"
    r.resolution_x, r.resolution_y, r.resolution_percent = 64, 36, 100
    ctx.scene.frame_start, ctx.scene.frame_end = 1, 6
    operators.call("sound.speaker", sound="Footstep", frame=2, location=[1, 0, 0])
    path = str(tmp_path / "clip.avi")
    w = VideoRenderWindow(ctx, list(range(1, 7)), path, parent=win)
    w.show()
    deadline = time.perf_counter() + 60
    while w.running and time.perf_counter() < deadline:
        QApplication.processEvents()
    assert not w.running
    info = video.read_avi(path)
    from easy3d.audio import scene_audio
    sound = int(6 / 24 * 48000) * 4 if scene_audio.available() else 0   # no native core: no soundtrack
    assert info["frames"] == 6 and info["width"] == 64 and info["audio_bytes"] == sound
    w.close()


def test_graph_editor_drags_keys_and_undoes(ctx, win):
    """The Graph Editor shows the active object's curves; dragging a key retimes it (whole frames)
    and changes its value, and Ctrl Z puts it back."""
    from PySide6.QtCore import QPoint
    from PySide6.QtTest import QTest
    from easy3d.core import anim
    from easy3d.ui.editors.graph_editor import GraphEditor
    operators.call("object.add", kind="CUBE", name="Animated", raise_errors=True)
    cube = ctx.scene.active
    for f, z in ((1, 0.0), (20, 2.0), (40, 0.0)):
        operators.call("anim.keyframe_insert", names=["Animated"], channels=["location"], frame=f,
                       value=[0, 0, z], raise_errors=True)
    stack.checkpoint("keys")
    win.bottom.setCurrentIndex(win.editor_tabs["GRAPH"])
    ed = win.bottom.currentWidget().editor
    assert isinstance(ed, GraphEditor)
    pump()
    view = ed.view
    view.frame_all()
    assert ed.list.count() == 3
    start = QPoint(int(view.x(20)), int(view.y(2.0)))
    assert view.key_at(start.toPointF()) is not None
    end = QPoint(int(view.x(25.2)), int(view.y(3.0)))
    QTest.mousePress(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    for k in range(1, 6):
        QTest.mouseMove(view, start + (end - start) * k / 5)
    QTest.mouseRelease(view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    pump()
    zkeys = anim.curves(cube)["location"][2]
    assert [k[0] for k in zkeys] == [1.0, 25.0, 40.0]
    assert zkeys[1][1] == pytest.approx(3.0, abs=0.15)
    operators.call("ed.undo")
    pump()
    assert [k[0] for k in anim.curves(ctx.scene.objects[-1])["location"][2]] == [1.0, 20.0, 40.0]


def test_asset_browser(ctx, win):
    from easy3d.ui.editors.asset_browser import AssetBrowser
    ab = AssetBrowser(ctx)
    assert ab.model.rowCount() >= 300                      # all presets
    ab.sections.setCurrentRow([ab.sections.item(i).text() for i in range(ab.sections.count())].index("Lighting"))
    assert {a.category for a in ab.model.items} == {"Lighting"}
    ab.sections.setCurrentRow(0)
    ab.search.setText("polished gold")
    assert [a.id for a in ab.model.items][:1] == ["mat_polished_gold"]
    cube = operators.call("object.add", kind="CUBE")
    ab.view.setCurrentIndex(ab.model.index(0))
    ab.apply_selected()
    assert cube.material().name == "Polished Gold"
    from easy3d.core.undo import stack
    stack.undo()
    assert cube.material() is None or cube.material().name != "Polished Gold"
    # cards without a picture paint as category cards; every card paints
    ab.resize(900, 400)
    ab.show()
    QApplication.processEvents()
    ab.view.grab()
    assert ab._proc is None                                # no preview rendering under tests
    ab.close()


def test_top_bar_search(ctx, win):
    from easy3d.ui import search
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    assert [(r.kind, r.title) for r in search.results(ctx, "cube")][0] == ("add", "Add Cube")
    assert search.results(ctx, "undo")[0].title == "Undo"
    assert search.results(ctx, "gold")[0].key == "mat_gold"
    assert any(r.kind == "help" for r in search.results(ctx, "cloth"))
    assert search.results(ctx, "   ") == []
    box = win.top_search
    win.show()
    box.focus()
    QTest.keyClicks(box, "add cube")
    assert box.results and box.results[0].title == "Add Cube"
    n = len(ctx.scene.objects)
    QTest.keyClick(box, Qt.Key.Key_Return)
    assert len(ctx.scene.objects) == n + 1 and ctx.scene.active.name.startswith("Cube")
    assert box.text() == ""
    # an editor result opens its tab
    search.run(ctx, next(r for r in search.results(ctx, "graph editor") if r.kind == "editor"))
    assert win.bottom.currentIndex() == win.editor_tabs["GRAPH"]
    search.run(ctx, next(r for r in search.results(ctx, "help rigid") if r.kind == "help"))
    assert win._help_dialog.windowTitle() == "Help: Rigid bodies"
    win._help_dialog.close()


def test_simple_and_pro_modes(ctx, win):
    from easy3d.ui import modes
    from easy3d.core.context import Preferences
    try:
        operators.call("wm.interface_mode", raise_errors=True, mode="SIMPLE")
        vis = {k for k, i in win.editor_tabs.items() if win.bottom.isTabVisible(i)}
        assert vis == modes.SIMPLE_EDITORS
        assert win.toolbar.labels and win.toolbar.width() == 150
        pages = [win.properties.tabs.isTabVisible(i) for i in range(win.properties.tabs.count())]
        assert sum(pages) == len(modes.SIMPLE_PAGES)
        assert Preferences().load().interface_mode == "SIMPLE"           # saved
        assert win.mode_switch.buttons["SIMPLE"].isChecked()
        events.emit("show_editor", "GRAPH")                               # asked for by name: shown
        assert win.bottom.isTabVisible(win.editor_tabs["GRAPH"])
        assert win.bottom.currentIndex() == win.editor_tabs["GRAPH"]
    finally:
        operators.call("wm.interface_mode", mode="PRO")
    assert all(win.bottom.isTabVisible(i) for i in win.editor_tabs.values())
    assert not win.toolbar.labels


def test_human_editor(ctx, win):
    from easy3d.core import humanoid
    from easy3d.core.undo import stack
    from easy3d.ui.editors.human_editor import HumanEditor
    assert "HUMAN" in win.editor_tabs
    he = HumanEditor(ctx)
    assert he.gallery.count() == 115
    he.search.setText("fire female")
    assert he.gallery.count() == 3
    he._new_human("male")
    obj = ctx.scene.active
    assert obj.type == "HUMAN" and obj.props["body"] == "blank" and obj.props["shape"]["base"] == "male"
    assert he.base_buttons["male"].isChecked()
    # a click on the slider track: one operator call, one undo step
    he.rows["weight"].slider.setValue(50)
    assert obj.props["shape"]["weight"] == 0.5
    # a drag: live while it moves, one undo step when let go
    he.rows["muscle"].slider.sliderPressed.emit()
    he.rows["muscle"].slider.setValue(80)
    he._apply_live()
    assert obj.props["shape"]["muscle"] == 0.8
    he.rows["muscle"].slider.sliderReleased.emit()
    assert obj.props["shape"]["muscle"] == 0.8 and humanoid.rig_of(obj).body.name == "blank"
    stack.undo()
    assert "muscle" not in obj.props["shape"] and obj.props["shape"]["weight"] == 0.5
    he._update_info()
    assert "Chest" in he.measure_label.text()
    assert any(b.isVisibleTo(he) for b in he.near_buttons)
    he.near_buttons[0].click()
    assert obj.props["shape"].get("average") == 1.0          # looks like a real avatar now
    he._expression("smile")
    assert obj.props["face"]["mouthSmileLeft"] == 1.0
    assert he.face_rows["Smile"][0].get() == 1.0
    he.face_rows["Jaw open"][0].slider.setValue(60)           # a click: one human.face call
    assert obj.props["face"]["jawOpen"] == 0.6
    he.resize(1400, 320)
    he.show()
    QApplication.processEvents()
    he.grab()
    assert he._preview_thread is None                         # no downloads under tests
    he.close()


def test_people_in_the_asset_browser_and_search(ctx, win):
    from easy3d.ui import search
    from easy3d.ui.editors.asset_browser import AssetBrowser
    ab = AssetBrowser(ctx)
    labels = [ab.sections.item(i).text() for i in range(ab.sections.count())]
    ab.sections.setCurrentRow(labels.index("Rocketbox People"))
    assert ab.model.rowCount() == 115 and {a.kind for a in ab.model.items} == {"avatar"}
    assert ab._avatar_thread is None                          # no downloads under tests
    ab.search.setText("firefighter female")
    assert [a.id for a in ab.model.items] == ["Fire_Female_01", "Fire_Female_02", "Fire_Female_03"]
    ab.search.setText("")
    ab.sections.setCurrentRow(labels.index("Rocketbox People"))
    ab.search.setText("sports female 01")
    res = ab.apply(ab.model.items[0])
    assert res["avatar"] == "Sports_Female_01" and ctx.scene.active.props["body"] == "rocketbox:Sports_Female_01"
    assert [r.kind for r in search.results(ctx, "doctor")][:1] == ["avatar"]
    ab.close()


def test_chat_panel_streams_a_reply_with_tool_rows(win):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QLabel

    from easy3d.agent.chat import Event
    from easy3d.ui.editors.chat_panel import ChatPanel, _ToolRow

    class FakeSession(QObject):
        event = Signal(object)
        busy_changed = Signal(bool)

        def __init__(self):
            super().__init__()
            self.busy, self.sent, self.stopped = False, [], 0

        def send(self, text):
            self.sent.append(text)
            self.busy = True
            self.busy_changed.emit(True)

        def stop(self):
            self.stopped += 1
            self.busy = False
            self.busy_changed.emit(False)

        def reset(self):
            self.stop()

        def close(self):
            pass

    s = FakeSession()
    panel = ChatPanel(session=s)
    panel.input.setPlainText("make a cube")
    panel.send()
    assert s.sent == ["make a cube"] and panel.send_btn.text() == "Stop" and panel._welcome_box is None
    for ev in (Event("text", "Adding "), Event("text", "a cube.")):
        s.event.emit(ev)
    labels = lambda: [w.text() for w in panel.findChildren(QLabel)]  # noqa: E731
    assert "Adding a cube." in labels()
    s.event.emit(Event("text_done", "Adding a cube."))
    s.event.emit(Event("tool", "object_add", {"id": "t1", "input": {"kind": "CUBE"}}))
    row = panel.findChildren(_ToolRow)[0]
    assert "object add" in row.text() and "kind=CUBE" in row.text() and "…" in row.text()
    s.event.emit(Event("tool_result", "Cube (MESH)", {"id": "t1", "error": False}))
    assert "✓" in row.text() and "Cube (MESH)" in row.toolTip()
    s.event.emit(Event("text_done", "Done."))
    s.event.emit(Event("done", "Done."))
    s.busy = False
    s.busy_changed.emit(False)
    assert panel.send_btn.text() == "Send" and "Done." in labels()

    panel.send("again")                        # Stop while busy
    panel._send_or_stop()
    assert s.stopped == 1 and "Stopped." in labels()
    panel.new_chat()
    assert panel.messages.count() == 2 and panel._welcome_box is not None       # welcome + stretch

    assert "wm.chat" in [a for a in __import__("easy3d.core.operators", fromlist=["x"])._registry]
    assert not win.chat_dock.isVisible()
    win.show_chat()
    assert win.chat_dock.isVisible()
    win.show_chat(toggle=True)
    assert not win.chat_dock.isVisible()


def test_agents_can_see_their_renders(ctx, win, tmp_path):
    """The Chat panel's agent cannot read files, so renders come back as images (complaint from
    the chat agent: it saved a render it could not look at, and no view showed the camera's shot)."""
    from easy3d.agent.tools import AgentTools

    tools = AgentTools(win)
    call = tools.call
    call("object_add", {"kind": "CUBE", "name": "Box"})
    call("object_add", {"kind": "CAMERA", "name": "Cam", "location": [6, -6, 4]})
    ctx.scene.render.resolution_x, ctx.scene.render.resolution_y = 320, 180

    prev = call("render_preview", {"width": 160, "samples": 4})
    assert not prev["isError"] and [c["type"] for c in prev["content"]] == ["text", "image"]
    assert "Cam" in prev["content"][0]["text"] and "160x90" in prev["content"][0]["text"]

    views = call("render_views", {"views": ["FRONT", "CAMERA"], "objects": ["Box"]})
    kinds = [c["type"] for c in views["content"]]
    assert kinds.count("image") == 2 and "CAMERA" in views["content"][2]["text"]
    bad = call("render_views", {"objects": ["Nope"]})
    assert bad["isError"] and "Nope" in bad["content"][0]["text"]

    out = call("render_write", {"filepath": str(tmp_path / "shot.png"), "samples": 4})
    assert not out["isError"] and out["content"][-1]["type"] == "image"
    assert any(t["name"] == "render_preview" for t in tools.list())


def test_chat_scrolls_to_the_newest_message_not_into_blank_space(win):
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QApplication, QLabel

    from easy3d.agent.chat import Event
    from easy3d.ui.editors.chat_panel import ChatPanel

    class S(QObject):
        event = Signal(object)
        busy_changed = Signal(bool)
        busy = False

        def send(self, t):
            pass

    s = S()
    p = ChatPanel(session=s)
    p.resize(380, 600)
    p.show()

    def pump():
        for _ in range(3):
            QApplication.processEvents()

    p.send("make a house")
    for i in range(25):
        s.event.emit(Event("text_done", f"Step {i}: placing the next wall of the house and a light."))
        s.event.emit(Event("tool", "object_transform", {"id": str(i), "input": {"object": f"Wall{i}",
                                                                              "location": [i, 0, 1.5]}}))
        pump()
    body, bar = p.scroll.widget(), p.scroll.verticalScrollBar()
    last = max(w.mapTo(body, w.rect().bottomLeft()).y() for w in body.findChildren(QLabel) if w.isVisible())
    assert body.height() - last < 40, (body.height(), last)          # no blank gap below the messages
    assert bar.value() == bar.maximum()
    bar.setValue(0)                                                  # reading back: new messages do not yank
    s.event.emit(Event("text_done", "One more step."))
    pump()
    assert bar.value() == 0
    p.deleteLater()


def test_hand_editor_shapes_fingers_and_holds_an_object(ctx, win):
    from easy3d.core import hands
    he = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "HandEditor")
    bob = operators.call("object.add", kind="HUMAN", name="Bob")
    operators.call("human.pose", object="Bob", pose={"upper_arm.R": [-70, 0, 0]})
    ctx.scene.active = bob
    events.emit("selection")
    pump()
    he._set_side("R")
    he._preset("FIST")
    assert hands.get(bob, "R", "index") == 1.0 and hands.get(bob, "L", "index") == 0.0
    assert he.sliders["index"].get() == 1.0
    n = len(stack.steps)
    # a slider drag is live, then one undo step on release
    he._drag_begin()
    he.sliders["middle"].slider.setValue(30)
    assert abs(hands.get(bob, "R", "middle") - 0.3) < 1e-6
    he._drag_end()
    assert abs(hands.get(bob, "R", "middle") - 0.3) < 1e-6
    assert len(stack.steps) == n + 1 and stack.steps[-1].label == "Hand Pose"
    he._mirror()
    assert abs(hands.get(bob, "L", "middle") - 0.3) < 1e-6
    # hold a pistol: the report says holding, finger by finger
    operators.call("object.add", kind="GUN", name="Pistol", location=[0, 0, 0])
    ctx.scene.active = bob
    events.emit("selection")
    pump()
    he.item.setCurrentText("Pistol")
    he._hold()
    assert "HOLDING" in he.report.text()
    assert he._verdict.get("index") == "touching"
    he._release()
    pistol = next(o for o in ctx.scene.objects if o.name == "Pistol")
    assert "held_by" not in pistol.props


def test_users_pick_low_or_high_resolution_and_agents_set_the_frame_rate(ctx, win):
    from PySide6.QtWidgets import QPushButton
    from easy3d.ui.editors.properties import PAGES, PropertiesEditor
    props = win.findChildren(PropertiesEditor)[0]
    ctx.scene.render.resolution_x, ctx.scene.render.resolution_y = 1920, 1080
    operators.call("render.settings", quality="LOW")
    props.tabs.setCurrentIndex([p[0] for p in PAGES].index("render"))
    props.rebuild()
    page = props.pages["render"].widget()
    buttons = {b.text(): b for b in page.findChildren(QPushButton) if "×" in b.text()}
    assert set(buttons) == {"Low  (960×540)", "High  (1920×1080)"}
    assert buttons["Low  (960×540)"].isChecked()
    # users see no frame rate or pixel fields
    from PySide6.QtWidgets import QLabel
    labels = [w.text() for w in page.findChildren(QLabel)]
    assert "Resolution" in labels and "Frame Rate" not in labels and "Resolution X" not in labels
    buttons["High  (1920×1080)"].click()
    pump()
    assert ctx.scene.render.resolution_percent == 100
    # agents: exact frame rate and size through render.settings
    out = operators.call("render.settings", fps=60, resolution_x=1280, resolution_y=720, quality="LOW")
    assert ctx.scene.fps == 60 and out["output_size"] == [640, 360] and out["quality"] == "LOW"


def test_pose_editor_poses_by_preset_bone_and_goal(ctx, win):
    pe = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "PoseEditor")
    bob = operators.call("object.add", kind="HUMAN", name="Bob")
    operators.call("object.add", kind="CUBE", name="Knob", location=[-0.35, -0.4, 1.05])
    ctx.scene.active = bob
    events.emit("selection")
    pump()
    pe._preset("HANDS_UP")
    assert "upper_arm.R" in bob.props["pose"]
    # bone sliders: a drag is live and one undo step
    pe.bones.setCurrentRow(pe.bones.count() - 1)   # a foot
    n = len(stack.steps)
    pe._drag_begin()
    pe.axis["X"][0].setValue(30)
    assert bob.props["pose"][pe.bone()][0] == 30
    pe._drag_end()
    assert len(stack.steps) == n + 1
    # goals
    pe.goal.setCurrentText("Knob")
    pe._reach("arm.R")
    assert "Reached" in pe.report.text()
    pe._look()
    assert "head" in bob.props["pose"]
    pe._mirror("R")
    assert bob.props["pose"]["upper_arm.L"][0] == bob.props["pose"]["upper_arm.R"][0]


def test_scene_check_editor_lists_problems_and_puts_things_down(ctx, win):
    sc = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "SceneCheckEditor")
    sc.camera_box.setChecked(False)
    operators.call("object.add", kind="CUBE", name="Floaty", location=[4, 4, 3])
    sc.run()
    pump()
    assert any(i["object"] == "Floaty" and i["kind"] == "FLOATING" for i in sc.issues)
    assert sc.fix_all_btn.isEnabled()
    sc._fix_all()
    pump()
    floaty = next(o for o in ctx.scene.objects if o.name == "Floaty")
    assert abs(floaty.location.z - 1.0) < 1e-3
    assert not any(i["object"] == "Floaty" for i in sc.issues)


def test_shot_editor_frames_the_subject(ctx, win):
    se = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "ShotEditor")
    operators.call("object.add", kind="HUMAN", name="Bob")
    events.emit("scene")
    pump()
    se.subject.setCurrentText("Bob")
    se._pick_shot("CLOSE_UP")
    cam = next(o for o in ctx.scene.objects if o.type == "CAMERA")
    near = cam.location.copy()
    se._pick_shot("WIDE")
    assert (cam.location - near).length() > 3
    assert "Wide" in se.report.text()
    se._pick_lens(85)
    assert cam.props["lens"] == 85


def test_shot_editor_lights_the_subject(ctx, win):
    se = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "ShotEditor")
    operators.call("object.add", kind="HUMAN", name="Bob")
    events.emit("scene")
    pump()
    se.subject.setCurrentText("Bob")
    se._light("REMBRANDT")
    assert {o.name for o in ctx.scene.objects if o.type == "LIGHT"} >= {"Key Light", "Bounce Light"}
    assert "Rembrandt" in se.report.text()


def test_scene_check_editor_places_one_object_on_another(ctx, win):
    sc = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "SceneCheckEditor")
    operators.call("object.add", kind="CUBE", name="Table", location=[0, 0, 1])
    operators.call("object.add", kind="CUBE", name="Crate", location=[5, 5, 5])
    events.emit("scene")
    pump()
    sc.put_what.setCurrentText("Crate")
    sc.put_ref.setCurrentText("Table")
    sc.put_rel.setCurrentIndex(sc.put_rel.findData("ON"))
    out = sc.place()
    assert out["resting_on"] == "Table"
    crate = next(o for o in ctx.scene.objects if o.name == "Crate")
    assert abs(crate.location.z - 3.0) < 1e-3
    assert "on Table" in sc.put_report.text()


def test_action_editor_lists_steps_and_animates(ctx, win):
    ae = next(win.bottom.widget(i).editor for i in range(win.bottom.count())
              if type(win.bottom.widget(i).editor).__name__ == "ActionEditor")
    operators.call("object.add", kind="HUMAN", name="Bob")
    operators.call("object.add", kind="CUBE", name="Box", location=[0, -4, 0.5])
    events.emit("scene")
    pump()
    ae.who.setCurrentText("Bob")
    ae.action.setCurrentIndex(ae.action.findData("walk_to"))
    ae.what.setCurrentText("Box")
    ae.add_step()
    ae.action.setCurrentIndex(ae.action.findData("pose"))
    ae.what.setCurrentText("WAVE")
    ae.add_step()
    ae.action.setCurrentIndex(ae.action.findData("wait"))
    ae.add_step()
    assert ae.list.count() == 3 and "Walk to Box" in ae.list.item(0).text()
    ae.list.setCurrentRow(2)
    ae._move(-1)
    assert "Wait" in ae.list.item(1).text()
    out = ae.animate()
    assert out is not None and len(out["steps"]) == 3
    assert "Animated Bob" in ae.report.text()


def test_agents_can_ask_the_user(ctx, win, monkeypatch, tmp_path):
    """ask_user: a popup with the agent's questions; the answers (or 'let the agent decide') go back."""
    from PySide6.QtGui import QImage

    from easy3d.agent.tools import AgentTools
    from easy3d.ui import ask_dialog

    img = tmp_path / "look.png"
    QImage(32, 32, QImage.Format.Format_RGB32).save(str(img))
    qs = [{"question": "Which lighting?", "header": "Lighting",
           "options": [{"label": "Warm (Recommended)", "description": "Sunset", "preview": str(img)},
                       {"label": "Cold", "description": "Moonlight", "preview": "blue key light"}]},
          {"question": "Add what?", "header": "Props", "multiSelect": True,
           "options": [{"label": "Chair"}, {"label": "Lamp"}, {"label": "Rug"}]}]

    dlg = ask_dialog.AskDialog(qs, win)
    assert not dlg.submit.isEnabled()                       # every question needs an answer
    first, second = dlg.items
    assert first.preview.pixmap() is not None and not first.preview.pixmap().isNull()   # image preview
    first.buttons[1].setChecked(True)
    assert first.preview.text() == "blue key light"
    second.buttons[0].setChecked(True)
    second.buttons[2].setChecked(True)
    second.other_btn.setChecked(True)
    second.other.setText("a plant")
    assert dlg.submit.isEnabled()
    assert dlg.answers() == {"Which lighting?": "Cold", "Add what?": "Chair, Rug, a plant"}
    dlg.deleteLater()

    tools = AgentTools(win)
    seen = []
    monkeypatch.setattr(win, "ask_user", lambda q: seen.append(q) or {"Which lighting?": "Warm (Recommended)",
                                                                      "Add what?": "Lamp"})
    out = tools.call("ask_user", {"questions": qs})
    assert not out["isError"] and '"Add what?": "Lamp"' in out["content"][0]["text"] and seen == [qs]
    monkeypatch.setattr(win, "ask_user", lambda q: None)
    out = tools.call("ask_user", {"questions": qs[:1]})
    assert not out["isError"] and "decide" in out["content"][0]["text"]
    bad = tools.call("ask_user", {"questions": [{"question": "Q?", "options": [{"label": "only one"}]}]})
    assert bad["isError"]
    bad = tools.call("ask_user", {"questions": [{"question": "Q?", "options": [{"label": "A"}, {"label": "A"}]}]})
    assert bad["isError"] and "differ" in bad["content"][0]["text"]
    assert any(t["name"] == "ask_user" for t in tools.list())
    # the real popup: "Let the agent decide" gives None
    monkeypatch.undo()
    from PySide6.QtCore import QTimer
    QTimer.singleShot(50, lambda: [w.reject() for w in QApplication.topLevelWidgets()
                                   if isinstance(w, ask_dialog.AskDialog) and w.isVisible()])
    assert win.ask_user(qs) is None
