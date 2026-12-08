import json
import os
import sys

from easy3d.core import autosave, crash, operators
from easy3d.core.undo import stack


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def test_autosave_only_when_dirty(ctx):
    autosave.start(ctx)
    assert autosave.tick(ctx) is None              # nothing changed
    call("object.add", kind="CUBE")
    path = autosave.tick(ctx)
    assert path and os.path.exists(path)
    mtime = os.path.getmtime(path)
    assert autosave.tick(ctx) is None              # no change since the last autosave
    assert os.path.getmtime(path) == mtime
    autosave.shutdown()
    assert not os.path.exists(path)


def test_recover_crashed_session(ctx, tmp_path):
    autosave.start(ctx)
    call("object.add", kind="TORUS")
    autosave.tick(ctx)
    # pretend this session belonged to a process that died: rename its files to a dead pid
    info_path, usd = autosave._paths()
    dead = 999999
    d_info, d_usd = autosave._paths(dead)
    os.replace(usd, d_usd)
    with open(info_path, encoding="utf-8") as f:
        info = json.load(f)
    info["pid"], info["filepath"] = dead, str(tmp_path / "work.usdc")
    with open(d_info, "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.remove(info_path)

    sessions = autosave.recoverable()
    assert [s["pid"] for s in sessions] == [dead]
    from easy3d.core.startup import load_startup_scene
    load_startup_scene(ctx)
    call("wm.recover_autosave")
    assert any(o.name == "Torus" for o in ctx.scene.objects)
    assert ctx.filepath == str(tmp_path / "work.usdc")   # Save goes back to the original file
    assert stack.dirty                                    # ... and it is unsaved work
    assert autosave.recoverable() == []


def test_live_session_is_not_recoverable(ctx):
    autosave.start(ctx)
    call("object.add", kind="CUBE")
    autosave.tick(ctx)
    assert autosave.recoverable() == []                   # our own pid is alive
    autosave.shutdown()


def test_report_is_redacted(ctx):
    home = os.path.expanduser("~")
    try:
        raise RuntimeError(f"failed to open {os.path.join(home, 'secret', 'x.usdc')}")
    except RuntimeError:
        crash._report_exception(*sys.exc_info())
    path = crash._reports_written[-1]
    text = open(path, encoding="utf-8").read()
    assert "RuntimeError" in text and "Easy3D" in text
    assert home.lower() not in text.lower()
    user = os.environ.get("USERNAME") or os.environ.get("USER")
    if user and len(user) > 2:
        assert user.lower() not in text.lower()


def test_native_log_becomes_report(ctx):
    folder = crash.folder()
    p = os.path.join(folder, "native_999998.log")
    with open(p, "w", encoding="utf-8") as f:
        f.write("Windows fatal exception: access violation\n\nCurrent thread:\n  File x.py, line 1\n")
    reports = crash.collect_native_crashes()
    assert len(reports) == 1 and not os.path.exists(p)
    assert "access violation" in open(reports[0], encoding="utf-8").read()
