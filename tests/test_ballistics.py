"""Ballistics (sim/ballistics.py): rounds flown through the rigid body world, slow motion, impacts."""

import math

import pytest

from easy3d.core import operators
from easy3d.sim import ballistics, rigid

pytestmark = pytest.mark.skipif(not rigid.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=48):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    ctx.scene.time_scale = 1.0
    call("scene.frame_set", frame=1)


def _gun(at=(0, 0, 1), **kw):
    call("object.add", kind="CUBE")
    call("object.transform_set", location=list(at), scale=[0.1, 0.02, 0.02])   # muzzle at +0.1 m along X
    return call("ballistics.add", **kw)


def _obj(ctx, name):
    return next(o for o in ctx.scene.objects if o.name == name)


def test_round_drops_and_slows_like_a_pistol_bullet(ctx):
    _scene(ctx)
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[50.1, 0, 1], scale=[0.1, 5, 5])   # face at x = 50
    _gun(fire_frame=5)
    (hit,) = call("ballistics.impacts")
    assert hit["object"] == "Cube" and not hit["ricochet"]
    assert hit["normal"] == pytest.approx((-1, 0, 0), abs=1e-3)
    # 49.9 m at ~360 m/s: ~0.14 s = 3.3 frames after frame 5; drag takes off tens of m/s, gravity ~9 cm
    assert 8.0 < hit["frame"] < 8.8
    assert 300 < hit["speed"] < 345
    drop = 1.0 - hit["position"][2]
    assert 0.07 < drop < 0.12
    assert hit["energy"] == pytest.approx(0.5 * 0.008 * hit["speed"] ** 2, rel=1e-3)


def test_aim_and_slow_motion(ctx):
    _scene(ctx)
    res = _gun(aim_at=[10, 3, 4], fire_frame=2)
    gun = _obj(ctx, res["gun"])
    m = gun.matrix_world()
    muzzle = m.transform3(ballistics.muzzle_local(gun, ctx.scene))
    d = m.transform_dir(type(muzzle)(1, 0, 0)).normalized()
    to = (type(muzzle)(10, 3, 4) - muzzle).normalized()
    assert d.dot(to) > 0.99999                      # the barrel line passes through the target
    call("scene.physics_set", time_scale=0.001)
    bullet = _obj(ctx, res["bullets"][0])
    call("scene.frame_set", frame=1)
    assert not bullet.visible                       # not fired yet
    call("scene.frame_set", frame=10)
    p10 = bullet.location.copy()
    call("scene.frame_set", frame=20)
    assert bullet.visible
    step = (bullet.location - p10).length() / 10    # metres per frame
    assert step == pytest.approx(370 * 0.001 / 24, rel=0.05)
    dirn = bullet.location - p10
    assert dirn.normalized().dot(to) > 0.999        # flying along the aim, nose first
    assert ballistics.rotation_along(tuple(to))[2] == pytest.approx(bullet.rotation[2], abs=0.5)


def test_rounds_push_rigid_bodies_and_stay_embedded(ctx):
    _scene(ctx)
    call("object.add", kind="PLANE")
    call("object.transform_set", scale=[20, 20, 1])
    call("rigidbody.add", type="PASSIVE", shape="BOX")
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[5, 0, 0.25], scale=[0.25, 0.25, 0.25])
    box = ctx.scene.active
    call("rigidbody.add", shape="BOX", mass=0.5, friction=0.2)
    res = _gun(at=(0, 0, 0.25), fire_frame=2, impulse_scale=5)
    (hit,) = call("ballistics.impacts")
    assert hit["object"] == box.name
    call("scene.frame_set", frame=30)
    assert box.location[0] > 6.0                    # knocked away down range
    bullet = _obj(ctx, res["bullets"][0])
    assert bullet.visible
    assert (bullet.location - box.location).length() < 0.4   # rides along inside the box


def test_shallow_hit_ricochets(ctx):
    _scene(ctx)
    call("object.add", kind="PLANE")
    call("object.transform_set", scale=[50, 50, 1])
    _gun(at=(0, 0, 1), aim_at=[20, 0, 0], fire_frame=2, ricochet_angle=15)   # ~3 degrees down
    hits = call("ballistics.impacts")
    assert hits[0]["ricochet"] and hits[0]["normal"][2] == pytest.approx(1, abs=1e-3)
    assert 18 < hits[0]["position"][0] < 21
    if len(hits) > 1:                               # it may land again further on
        assert hits[1]["position"][0] > hits[0]["position"][0]
        assert hits[1]["speed"] < hits[0]["speed"] * 0.61


def test_round_shatters_a_fractured_wall(ctx):
    _scene(ctx)
    call("object.add", kind="PLANE")
    call("object.transform_set", scale=[20, 20, 1])
    call("rigidbody.add", type="PASSIVE", shape="BOX")
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[6, 0, 1], scale=[0.15, 1, 1])
    pieces = call("rigidbody.fracture", pieces=30, seed=1, impact=[5.85, 0, 1.2], spread=0.3)["pieces"]
    _gun(at=(0, 0, 1.2), fire_frame=3, impulse_scale=40)
    hits = call("ballistics.impacts")
    assert hits and hits[0]["object"] in pieces
    call("scene.frame_set", frame=1)
    start = {n: _obj(ctx, n).location.copy() for n in pieces}
    call("scene.frame_set", frame=40)
    moved = [n for n in pieces if (_obj(ctx, n).location - start[n]).length() > 0.05]
    assert hits[0]["object"] in moved and len(moved) < len(pieces)   # the hit piece and its neighbours


def test_rounds_spread_and_fire_rate(ctx):
    _scene(ctx)
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[30.1, 0, 1], scale=[0.1, 10, 10])
    _gun(fire_frame=2, rounds=5, fire_rate=600, spread_deg=2)
    hits = call("ballistics.impacts")
    assert len(hits) == 5
    frames = [h["frame"] for h in hits]
    gaps = [b - a for a, b in zip(frames, frames[1:])]
    assert all(g == pytest.approx(0.1 * 24, abs=0.15) for g in gaps)   # 600 rpm = one every 0.1 s
    first = hits[0]["position"]
    assert abs(first[1]) < 1e-3 and 0.0 < 1 - first[2] < 0.06       # straight on, only gravity drop
    off = [math.hypot(h["position"][1] - first[1], h["position"][2] - first[2]) for h in hits[1:]]
    assert max(off) > 0.1 and max(off) < 30 * math.tan(math.radians(2.2))


def test_builtin_pistol_fires_from_its_bore(ctx):
    _scene(ctx)
    call("object.add", kind="GUN")
    gun = ctx.scene.active
    gun.location = type(gun.location)(0, 0, 1)
    res = call("ballistics.add", fire_frame=2)
    call("scene.physics_set", time_scale=0.001)
    bullet = _obj(ctx, res["bullets"][0])
    call("scene.frame_set", frame=3)
    assert bullet.visible
    assert bullet.location[1] == pytest.approx(0, abs=1e-6)
    assert bullet.location[2] == pytest.approx(1.096, abs=2e-3)     # on the bore axis
    assert 0.165 < bullet.location[0] < 0.2                         # just out of the barrel
