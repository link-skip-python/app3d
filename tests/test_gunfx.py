"""Gunshot effects (sim/gunfx.py): muzzle flash and light, sparks, debris, dust and bullet holes."""

import math

import pytest

from easy3d.core import operators
from easy3d.sim import gunfx, rigid

pytestmark = pytest.mark.skipif(not rigid.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=48):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    ctx.scene.time_scale = 1.0
    call("scene.frame_set", frame=1)


def _range(ctx, effects=True, fire_frame=5):
    """A gun at z = 1 shooting a wall 5 m away (face at x = 5) over a floor at z = 0."""
    call("object.add", kind="CUBE", name="Floor")
    call("object.transform_set", location=[0, 0, -0.05], scale=[20, 20, 0.05])
    call("object.add", kind="CUBE", name="Wall")
    call("object.transform_set", location=[5.1, 0, 1], scale=[0.1, 3, 3])
    call("object.add", kind="CUBE", name="Gun")
    call("object.transform_set", location=[0, 0, 1], scale=[0.1, 0.02, 0.02])
    return call("ballistics.add", fire_frame=fire_frame, effects=effects)


def _obj(ctx, name):
    return next(o for o in ctx.scene.objects if o.name == name)


def _fx(ctx):
    return gunfx.fx_objects(ctx.scene, _obj(ctx, "Gun"))


def test_add_makes_the_effect_objects_and_bullets_ignore_them(ctx):
    _scene(ctx)
    res = _range(ctx)
    assert sorted(res["effects"]) == sorted(f"Gun_{r}" for r in gunfx.ROLES)
    fx = _fx(ctx)
    assert fx["flash_light"].type == "LIGHT" and all(not o.visible for o in fx.values())
    (hit,) = call("ballistics.impacts")
    assert hit["object"] == "Wall"
    call("scene.frame_set", frame=20)   # effect meshes now fill the space in front of the wall ...
    assert fx["dust"].data.faces
    rigid.world(ctx.scene).sig = None   # ... and a fresh world still hits the wall, not them
    (again,) = call("ballistics.impacts")
    assert again["object"] == "Wall" and again["frame"] == pytest.approx(hit["frame"])


def test_muzzle_flash_and_light_last_two_frames_in_real_time(ctx):
    _scene(ctx)
    _range(ctx)
    fx = _fx(ctx)
    call("scene.frame_set", frame=4)
    assert not fx["flash"].visible and not fx["flash_light"].visible
    call("scene.frame_set", frame=5)
    assert fx["flash"].visible and fx["flash_light"].visible
    power5 = fx["flash_light"].props["power"]
    assert power5 > 1000
    xs = [v.x for v in fx["flash"].data.verts]
    assert 0.09 < min(xs) and max(xs) < 0.3   # petals start at the muzzle (x = 0.1) and reach forward
    call("scene.frame_set", frame=6)
    assert fx["flash_light"].visible and fx["flash_light"].props["power"] < power5
    call("scene.frame_set", frame=7)
    assert not fx["flash"].visible and not fx["flash_light"].visible
    assert fx["flash_light"].props["power"] == 0.0


def test_slow_motion_stretches_the_flash(ctx):
    _scene(ctx, end=60)
    _range(ctx)
    call("scene.physics_set", time_scale=0.001)   # 1.5 ms flash = 36 frames at 24 fps
    fx = _fx(ctx)
    lit = []
    for f in range(5, 50, 4):
        call("scene.frame_set", frame=f)
        lit.append(fx["flash"].visible)
    assert lit[:9] == [True] * 9 and not lit[-1]


def test_impact_sparks_debris_dust_and_a_hole(ctx):
    _scene(ctx)
    _range(ctx)
    (hit,) = call("ballistics.impacts")
    fx = _fx(ctx)
    call("scene.frame_set", frame=int(math.ceil(hit["frame"])))   # just after the hit
    for role in ("sparks", "debris", "dust", "holes"):
        assert fx[role].visible and fx[role].data.faces, role
    near = [v for v in fx["sparks"].data.verts if abs(v.x - 5.0) < 1.0 and abs(v.z - 1.0) < 1.0]
    assert near
    assert all(v.x < 5.01 for v in fx["debris"].data.verts)   # chips fly back off the wall
    hole = fx["holes"].data.verts
    assert all(abs(v.x - (5.0 - 0.0004)) < 1e-4 for v in hole)    # on the face, a hair in front
    assert all(math.hypot(v.y, v.z - hit["position"][2]) < 0.01 for v in hole)
    call("scene.frame_set", frame=40)   # 1.5 s later: sparks are out, chips lie on the floor
    assert not fx["sparks"].visible
    zs = [v.z for v in fx["debris"].data.verts]
    assert min(zs) > -0.002 and max(zs) < 0.03
    still = [c for v in fx["debris"].data.verts for c in v]
    call("scene.frame_set", frame=44)
    assert [c for v in fx["debris"].data.verts for c in v] == pytest.approx(still)
    assert fx["holes"].visible and len(fx["holes"].data.verts) == len(hole)


def test_effects_are_the_same_every_time_a_frame_is_shown(ctx):
    _scene(ctx)
    _range(ctx)
    fx = _fx(ctx)
    call("scene.frame_set", frame=12)
    first = {r: [tuple(v) for v in fx[r].data.verts] for r in ("sparks", "debris", "dust")}
    call("scene.frame_set", frame=30)
    call("scene.frame_set", frame=12)
    assert {r: [tuple(v) for v in fx[r].data.verts] for r in first} == first


def test_holes_ride_along_on_a_rigid_body(ctx):
    _scene(ctx, end=40)
    call("object.add", kind="CUBE", name="Box")
    call("object.transform_set", location=[3, 0, 1], scale=[0.2, 0.2, 0.2])
    call("rigidbody.add", object="Box", type="Active", mass=0.05)
    call("object.add", kind="CUBE", name="Gun")
    call("object.transform_set", location=[0, 0, 1.05], scale=[0.1, 0.02, 0.02])
    call("ballistics.add", fire_frame=3, impulse_scale=20)
    (hit,) = [h for h in call("ballistics.impacts") if h["object"] == "Box"]
    box, holes = _obj(ctx, "Box"), _fx(ctx)["holes"]

    def offset():
        c = [sum(v[i] for v in holes.data.verts) / len(holes.data.verts) for i in range(3)]
        return math.dist(c, tuple(box.location))

    call("scene.frame_set", frame=int(math.ceil(hit["frame"])) + 1)
    d0, at0 = offset(), tuple(box.location)
    call("scene.frame_set", frame=30)
    assert math.dist(tuple(box.location), at0) > 0.2   # the box was knocked away ...
    assert offset() == pytest.approx(d0, abs=1e-4)      # ... with its hole


def test_effects_operator_switches_parts_off(ctx):
    _scene(ctx)
    _range(ctx)
    res = call("ballistics.effects", object="Gun", muzzle_flash=False, debris_count=3, debris_color=[0.6, 0.2, 0.1])
    names = set(res["effects"])
    assert "Gun_flash" not in names and "Gun_flash_light" not in names and "Gun_debris" in names
    assert "muzzle_flash" not in _obj(ctx, "Gun").simulations
    assert _obj(ctx, "Gun_debris").materials[0].base_color == (0.6, 0.2, 0.1)
    assert res["impact_effects"]["debris_count"] == 3
    res = call("ballistics.effects", object="Gun", muzzle_flash=False, impacts=False)
    assert res["effects"] == []


def test_dust_and_smoke_are_grid_volumes_around_their_puffs(ctx):
    from easy3d.materials import compiler
    from easy3d.render import volumes
    _scene(ctx)
    _range(ctx)
    (hit,) = call("ballistics.impacts")
    call("scene.frame_set", frame=12)
    fx = _fx(ctx)
    for role, near in (("dust", hit["position"]), ("smoke", (0.5, 0.0, 1.0))):   # smoke drifts out of the muzzle
        o = fx[role]
        assert o.visible and o.props.get("render_only")   # the viewport skips the box
        node = next(n for n in o.materials[0].node_tree.nodes if n.type.idname == "principled_volume")
        data = volumes.procedural(node.values["density_grid"])
        assert data is not None and data["max_value"] > 1.0
        m = o.matrix_world()
        lo, hi = m.transform3(o.data.verts[0]), m.transform3(o.data.verts[-1])   # opposite corners
        middle = [(a + b) / 2 for a, b in zip(lo, hi)]
        assert math.dist(middle, near) < 0.45, (role, middle)
        vol = compiler.volume_of(o.materials[0])
        assert vol is not None and vol[7] == 3.0        # a volume with no surface
    ref = fx["dust"].materials[0].node_tree.nodes[-1].values.get("density_grid")
    call("scene.frame_set", frame=13)                  # a new grid each frame; the old one is gone
    assert volumes.procedural(ref) is None


def test_a_round_through_a_plank_leaves_a_hole_on_each_side_and_spalls_out_the_back(ctx):
    _scene(ctx)
    call("object.add", kind="CUBE", name="Plank")
    call("object.transform_set", location=[2.05, 0, 1], scale=[0.05, 1, 1])     # 10 cm, faces at 2.0 and 2.1
    call("ballistics.material_set", object="Plank", material="Wood")
    call("object.add", kind="CUBE", name="Gun")
    call("object.transform_set", location=[0, 0, 1], scale=[0.1, 0.02, 0.02])
    call("ballistics.add", fire_frame=2)
    entry, out = call("ballistics.impacts")[:2]
    assert out["exit"]
    call("scene.frame_set", frame=int(math.ceil(out["frame"])) + 1)
    fx = _fx(ctx)
    xs = [v.x for v in fx["holes"].data.verts]
    assert any(abs(x - 1.9996) < 1e-3 for x in xs) and any(abs(x - 2.1004) < 1e-3 for x in xs)
    behind = [v for v in fx["debris"].data.verts if v.x > 2.11]
    assert behind                                     # splinters thrown out of the back
