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


# -- fracture ------------------------------------------------------------------------------------
from easy3d.sim import fracture  # noqa: E402


def _wall(ctx, pieces=24):
    _clear(ctx)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, 60
    call("scene.frame_set", frame=1)
    call("object.add", kind="PLANE")
    call("object.transform_set", scale=[10, 10, 1])
    call("rigidbody.add", type="PASSIVE", shape="BOX")
    call("object.add", kind="CUBE")
    call("object.transform_set", location=[0, 0, 1])
    wall = ctx.scene.active
    res = call("rigidbody.fracture", pieces=pieces, seed=3, impact=[-1, 0, 1.2], spread=0.6)
    return wall, [o for o in ctx.scene.objects if o.name in res["pieces"]]


@pytest.mark.skipif(not fracture.available(), reason="no native fracture")
def test_fracture_pieces_fill_the_object(ctx):
    wall, pieces = _wall(ctx)
    assert not wall.visible and "rigid_body" not in wall.simulations
    assert 20 <= len(pieces) <= 24
    mass = sum(p.simulations["rigid_body"].settings["mass"] for p in pieces)
    assert mass == pytest.approx(8000.0, rel=1e-3)          # 2 m cube at 1000 kg/m^3, split by volume
    for p in pieces:
        assert p.props["fracture_interior_faces"]           # every piece has cut faces
        assert all(len(f) >= 3 for f in p.data.faces)
        assert p.simulations["rigid_body"].settings["start_deactivated"]
    near = [p for p in pieces if p.location[0] < -0.4]
    far = [p for p in pieces if p.location[0] > 0.4]
    assert len(near) > len(far)                             # crowded around the impact side


@pytest.mark.skipif(not fracture.available(), reason="no native fracture")
def test_fractured_wall_stands_until_hit(ctx):
    _, pieces = _wall(ctx)
    start = {p.name: p.location.copy() for p in pieces}
    call("scene.frame_set", frame=40)
    moved = max((p.location - start[p.name]).length() for p in pieces)
    assert moved < 0.01                                     # asleep: stands without a hit
    call("scene.frame_set", frame=1)
    call("object.add", kind="UV_SPHERE")
    call("object.transform_set", location=[-4, 0, 1.2], scale=[0.3, 0.3, 0.3])
    call("rigidbody.add", shape="SPHERE", mass=200, initial_velocity=[25, 0, 0])
    call("scene.frame_set", frame=40)
    moved = sorted((p.location - start[p.name]).length() for p in pieces)
    assert moved[-1] > 0.5                                  # shattered


# -- glue -----------------------------------------------------------------------------------------------
def test_pieces_know_their_neighbours_and_the_area_they_share(ctx):
    _clear(ctx)
    call("object.add", kind="CUBE")                       # 2 m cube
    names = call("rigidbody.fracture", pieces=2, seed=4, rigid=False)["pieces"]
    a, b = (next(o for o in ctx.scene.objects if o.name == n) for n in names)
    assert set(a.props["fracture_glue"]) == {b.name} and set(b.props["fracture_glue"]) == {a.name}
    area = a.props["fracture_glue"][b.name]
    assert area == b.props["fracture_glue"][a.name]
    cut = 0.0                                             # two pieces: all of a's cut faces are shared
    for fi in a.props["fracture_interior_faces"]:
        vs = [a.data.verts[v] for v in a.data.faces[fi]]
        n = sum((p.cross(q) for p, q in zip(vs, vs[1:] + vs[:1])), type(vs[0])())
        cut += n.length() / 2
    assert area == pytest.approx(cut, rel=1e-6) and 0.5 < area <= 4.0 * 3 ** 0.5
    names = call("rigidbody.fracture", object="Cube", pieces=12, seed=2, rigid=False, hide_original=False)["pieces"]
    pieces = [o for o in ctx.scene.objects if o.name in names]
    assert all(p.props.get("fracture_glue") for p in pieces)
    for p in pieces:                                      # symmetric
        for other, area in p.props["fracture_glue"].items():
            q = next(o for o in pieces if o.name == other)
            assert q.props["fracture_glue"][p.name] == pytest.approx(area)


def _bridge(ctx, glue):
    """A 4 m slab resting only on two posts at its ends, fractured; pieces awake."""
    _clear(ctx)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, 60
    for x in (-1.8, 1.8):
        call("object.add", kind="CUBE", name="Post")
        call("object.transform_set", location=[x, 0, 0.5], scale=[0.2, 0.5, 0.5])
        call("rigidbody.add", type="PASSIVE", shape="BOX")
    call("object.add", kind="CUBE", name="Slab")
    call("object.transform_set", location=[0, 0, 1.15], scale=[2.0, 0.5, 0.15])
    names = call("rigidbody.fracture", object="Slab", pieces=10, seed=1, glue=glue)["pieces"]
    pieces = [o for o in ctx.scene.objects if o.name in names]
    for p in pieces:
        p.simulations["rigid_body"].settings["start_deactivated"] = False
    call("scene.frame_set", frame=1)
    return pieces


def test_glue_holds_a_bridge_that_falls_apart_without_it(ctx):
    lowest = {}
    for glue in (0.0, 200.0):
        pieces = _bridge(ctx, glue)
        call("scene.frame_set", frame=48)
        lowest[glue] = min(p.location.z for p in pieces)
        if glue:
            status = call("rigidbody.glue_status")
            assert status["joints"] >= 9 and status["broken"] == 0
    assert lowest[0.0] < 0.6                    # the middle dropped through the gap
    assert lowest[200.0] > 1.05                 # held (sagging a little at most)


def test_a_heavy_hit_breaks_the_glue_where_it_lands(ctx):
    _bridge(ctx, 200.0)
    call("object.add", kind="UV_SPHERE", name="Ball")
    call("object.transform_set", location=[0, 0, 4], scale=[0.3, 0.3, 0.3])
    call("rigidbody.add", shape="SPHERE", mass=400, initial_velocity=[0, 0, -15])
    call("scene.frame_set", frame=1)
    status = call("rigidbody.glue_status", frame=40)
    assert status["broken"] > 0 and status["broken"] < status["joints"] + 1

