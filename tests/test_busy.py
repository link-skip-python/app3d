"""Long jobs keep the app alive (core/busy.py): ticks reach the UI hook, Cancel stops a bake cleanly,
and timers that would change the scene wait while a job runs."""

import pytest

from easy3d.core import busy, operators
from easy3d.sim import rigid


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def hook(monkeypatch):
    """A recording hook; set ``cancel_at`` to raise Cancelled on that call."""
    calls = []
    state = {"cancel_at": None, "done": 0}

    def fn(label, message, fraction, started):
        if label is None:
            state["done"] += 1
            return
        calls.append((label, message, fraction))
        if state["cancel_at"] is not None and len(calls) >= state["cancel_at"]:
            raise busy.Cancelled(f"{label} was cancelled")

    monkeypatch.setattr(busy, "INTERVAL", 0.0)
    monkeypatch.setattr(busy, "_hook", fn)
    return calls, state


def test_tick_outside_a_task_does_nothing(hook):
    calls, _ = hook
    busy.tick("hello", 0.5)
    assert calls == [] and not busy.active()


def test_tasks_nest_and_the_outer_label_wins(hook):
    calls, state = hook
    with busy.task("Bake Smoke"):
        with busy.task("Simulating to frame 5"):
            assert busy.active() and busy.label() == "Bake Smoke"
            busy.tick("frame 3", 0.5)
        assert state["done"] == 0            # the window stays up until the outer job ends
    assert calls == [("Bake Smoke", "frame 3", 0.5)]
    assert state["done"] == 1 and not busy.active()


def test_a_broken_hook_does_not_break_the_work(monkeypatch):
    def bad(*_):
        raise RuntimeError("Qt went away")
    monkeypatch.setattr(busy, "INTERVAL", 0.0)
    monkeypatch.setattr(busy, "_hook", bad)
    with busy.task("Job"):
        busy.tick()                           # swallowed


def _drop_scene(ctx, end=80):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    call("scene.frame_set", frame=1)
    call("object.add", kind="PLANE")
    call("object.transform_set", scale=[10, 10, 1])
    call("rigidbody.add", type="PASSIVE", shape="BOX")
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[0, 0, 4])
    call("rigidbody.add", shape="BOX")
    return ctx.scene.active


@pytest.mark.skipif(not rigid.available(), reason="no native core")
def test_bake_reports_progress_and_cancel_leaves_a_usable_cache(ctx, hook):
    calls, state = hook
    cube = _drop_scene(ctx)
    state["cancel_at"] = 20
    with pytest.raises(ValueError, match="cancelled"):
        call("rigidbody.bake")
    assert not busy.active()
    assert calls[0][0] == "Bake Rigid Bodies" and "Physics: frame" in calls[-1][1]
    fractions = [f for _, _, f in calls if f is not None]
    assert fractions == sorted(fractions) and fractions[-1] < 1.0
    w = rigid.world(ctx.scene)
    stopped = w.last
    assert 1 < stopped < 80
    # baking again carries on from where it stopped and reaches the end
    state["cancel_at"] = None
    calls.clear()
    out = call("rigidbody.bake")
    assert w.last == 80 and out["frames_simulated"] > 0
    call("scene.frame_set", frame=80)
    assert cube.location[2] < 1.0                 # it fell and landed


@pytest.mark.skipif(not rigid.available(), reason="no native core")
def test_scrubbing_to_an_unsimulated_frame_reports_progress(ctx, hook):
    calls, _ = hook
    _drop_scene(ctx)
    call("scene.frame_set", frame=60)
    assert calls and calls[0][0] == "Set Frame"
    assert any("Physics" in (m or "") for _, m, _ in calls)
