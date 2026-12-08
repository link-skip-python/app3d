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

from easy3d.core import autosave, files, operators  # noqa: E402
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
