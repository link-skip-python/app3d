"""Rigid bodies (sim/rigid.py on the native Jolt PhysicsWorld) and the rigidbody.* operators."""

import pytest

from easy3d.core import operators
from easy3d.sim import rigid

pytestmark = pytest.mark.skipif(not rigid.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _clear(ctx):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)


def _floor_and_cube(ctx, height=3.0, **cube):
    _clear(ctx)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, 60
    call("scene.frame_set", frame=1)
    call("object.add", kind="PLANE")
    call("object.transform_set", scale=[10, 10, 1])
    call("rigidbody.add", type="PASSIVE", shape="BOX")
    floor = ctx.scene.active
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[0, 0, height])
    call("rigidbody.add", shape=cube.pop("shape", "BOX"), **cube)
    return floor, ctx.scene.active


def test_cube_falls_and_rests_on_floor(ctx):
    floor, cube = _floor_and_cube(ctx)
    half = (max(v[2] for v in cube.data.verts) - min(v[2] for v in cube.data.verts)) / 2
    call("scene.frame_set", frame=10)
    mid = cube.location[2]
    assert half < mid < 3.0                      # falling
    call("scene.frame_set", frame=60)
    assert cube.location[2] == pytest.approx(half, abs=0.03)    # resting on the floor
    assert floor.location[2] == pytest.approx(0)               # passive never moves


def test_first_frame_is_rest_and_scrubbing_uses_cache(ctx):
    _, cube = _floor_and_cube(ctx)
    call("scene.frame_set", frame=40)
    z40 = cube.location[2]
    call("scene.frame_set", frame=1)
    assert cube.location[2] == pytest.approx(3.0)
    w = rigid.world(ctx.scene)
    sims = len(w.cache)
    call("scene.frame_set", frame=40)
    assert cube.location[2] == pytest.approx(z40)
    assert len(w.cache) == sims                  # replayed, not simulated again


def test_editing_at_first_frame_invalidates(ctx):
    _, cube = _floor_and_cube(ctx)
    call("scene.frame_set", frame=20)
    call("scene.frame_set", frame=1)
    call("object.transform_set", location=[2, 0, 5])
    call("scene.frame_set", frame=10)
    assert cube.location[0] == pytest.approx(2, abs=1e-3)
    assert cube.location[2] > 3.0                # started higher: hasn't reached the old height


def test_bounce_and_initial_velocity(ctx):
    _, cube = _floor_and_cube(ctx, shape="SPHERE", bounciness=0.9, initial_velocity=[3, 0, 0])
    res = call("rigidbody.bake")
    assert res["bodies"] == 2 and res["frames_simulated"] >= 59
    call("scene.frame_set", frame=12)
    assert cube.location[0] > 1.0                # thrown sideways
    zs = []
    for f in range(1, 61):
        call("scene.frame_set", frame=f)
        zs.append(cube.location[2])
    lows = [i for i in range(1, 59) if zs[i] < zs[i - 1] and zs[i] < zs[i + 1]]
    assert len(lows) >= 2                        # bounced at least twice


def test_apply_and_remove(ctx):
    _, cube = _floor_and_cube(ctx)
    call("scene.frame_set", frame=60)
    rested = cube.location[2]
    call("rigidbody.apply")
    call("scene.frame_set", frame=1)
    assert cube.location[2] == pytest.approx(rested, abs=1e-4)   # new starting place
    call("rigidbody.remove")
    assert "rigid_body" not in cube.simulations
    with pytest.raises(ValueError):
        call("rigidbody.add", object="nope")
