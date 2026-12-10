"""Cloth (sim/cloth.py on Jolt soft bodies in the rigid world) and the cloth.* / collision.* operators."""

import pytest

from easy3d.core import modifiers, operators
from easy3d.sim import rigid

pytestmark = pytest.mark.skipif(not rigid.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, frames=90):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, frames
    call("scene.frame_set", frame=1)


def _box(ctx, collision=False):
    call("object.add", kind="CUBE")
    box = ctx.scene.active
    half = max(v.z for v in box.data.verts)
    call("object.transform_set", location=[0, 0, 0.5], scale=[0.5 / half] * 3)   # 1 m, on the ground
    if collision:
        call("collision.add")
    else:
        call("rigidbody.add", type="PASSIVE", shape="BOX")
    return box


def _sheet(ctx, z=1.2, n=24, **cloth):
    call("object.add", kind="GRID", subdivisions=n, size=2.0)
    sheet = ctx.scene.active
    call("object.transform_set", location=[0, 0, z])
    res = call("cloth.add", **cloth)
    return sheet, res


def _world_verts(sheet, ctx):
    mesh = modifiers.evaluated(sheet, ctx.scene)
    m = sheet.matrix_world()
    return [m.transform3(v) for v in mesh.verts]


def test_cloth_drapes_over_a_box(ctx):
    _scene(ctx)
    _box(ctx)
    sheet, res = _sheet(ctx)
    assert res["settings"]["preset"] == "Cotton" and res["pinned"] == 0
    rest = [v.copy() for v in sheet.data.verts]
    assert modifiers.evaluated(sheet, ctx.scene) is sheet.data        # frame 1: the mesh as made
    call("scene.frame_set", frame=90)
    verts = _world_verts(sheet, ctx)
    middle = min(verts, key=lambda v: v.x * v.x + v.y * v.y)
    assert middle.z == pytest.approx(1.0, abs=0.04)                   # on top of the box
    k = min(range(len(rest)), key=lambda i: (rest[i].x + 1) ** 2 + rest[i].y ** 2)   # middle of the -x side
    edge = verts[k]
    assert edge.z < 0.7 and edge.x > -0.7                             # hangs down the side
    assert [tuple(v) for v in sheet.data.verts] == [tuple(v) for v in rest]   # rest shape kept
    call("scene.frame_set", frame=1)
    assert modifiers.evaluated(sheet, ctx.scene) is sheet.data


def test_pins_hold_and_follow_keyframes(ctx):
    _scene(ctx, frames=60)
    call("object.add", kind="GRID", subdivisions=10, size=1.0)
    sheet = ctx.scene.active
    call("object.transform_set", location=[0, 0, 2])
    corners = [0, 10]   # the two at y = -0.5
    res = call("cloth.add", pin_vertices=corners, air_damping=4.0)
    assert res["pinned"] == 2 and sheet.data.vertex_groups["Pin"][0] == 1.0
    call("anim.keyframe_insert", channels=["location"], frame=1)
    call("anim.keyframe_insert", channels=["location"], frame=60, value=[1.0, 0, 2])
    call("scene.frame_set", frame=30)
    verts = _world_verts(sheet, ctx)
    far = verts[120]
    assert far.z < 1.8                                                  # the free edge falls
    call("scene.frame_set", frame=60)
    verts = _world_verts(sheet, ctx)
    assert verts[0].x == pytest.approx(0.5, abs=0.02) and verts[0].z == pytest.approx(2.0, abs=0.02)
    assert verts[10].x == pytest.approx(1.5, abs=0.02)                  # dragged along by the keys


def test_collision_objects_catch_cloth_not_rigid_bodies(ctx):
    _scene(ctx, frames=60)
    _box(ctx, collision=True)
    call("object.add", kind="ICO_SPHERE", location=[3, 3, 2])
    ball = ctx.scene.active
    call("rigidbody.add", shape="SPHERE")
    sheet, _ = _sheet(ctx, n=16)
    call("scene.frame_set", frame=60)
    verts = _world_verts(sheet, ctx)
    middle = min(verts, key=lambda v: v.x * v.x + v.y * v.y)
    assert middle.z == pytest.approx(1.0, abs=0.05)
    assert ball.location[2] < 0                                         # nothing under it but a collider


def test_settings_change_resimulates_and_presets(ctx):
    _scene(ctx, frames=40)
    _box(ctx)
    sheet, _ = _sheet(ctx, n=16, preset="DENIM")
    st = sheet.simulations["cloth"].settings
    assert st["bending"] == 10.0 and st["preset"] == "Denim"
    call("scene.frame_set", frame=40)
    stiff = _world_verts(sheet, ctx)
    call("scene.frame_set", frame=1)
    st["bending"] = 0.05
    call("scene.frame_set", frame=40)
    floppy = _world_verts(sheet, ctx)
    corner = lambda vs: vs[0].z   # noqa: E731
    assert corner(floppy) < corner(stiff) - 0.05                       # silky cloth hangs lower
    with pytest.raises(Exception):
        call("cloth.add", preset="TWEED")


def test_modifiers_see_the_cloth_and_apply_keeps_it(ctx):
    _scene(ctx, frames=40)
    _box(ctx)
    sheet, _ = _sheet(ctx, n=12)
    call("object.modifier_add", type="SUBSURF", settings={"levels": 1})
    call("scene.frame_set", frame=40)
    smooth = modifiers.evaluated(sheet, ctx.scene)
    assert len(smooth.verts) > len(sheet.data.verts)
    assert min(v.z for v in smooth.verts) < -0.3                       # subdivided after the drape
    draped = [v.copy() for v in modifiers._deformed(sheet, ctx.scene)[1]]
    call("cloth.apply")
    assert "cloth" not in sheet.simulations
    assert [c for v in sheet.data.verts for c in v] == pytest.approx([c for v in draped for c in v])
    call("ed.undo")
    assert "cloth" in sheet.simulations and max(v.z for v in sheet.data.verts) == 0.0


def test_a_keyframed_collider_carries_the_cloth(ctx):
    _scene(ctx, frames=60)
    box = _box(ctx, collision=True)
    call("anim.keyframe_insert", names=[box.name], channels=["location"], frame=20)
    call("anim.keyframe_insert", names=[box.name], channels=["location"], frame=60, value=[1.0, 0, 0.5])
    sheet, _ = _sheet(ctx, n=16, friction=1.0)
    k = len(sheet.data.verts) // 2   # the middle vertex
    call("scene.frame_set", frame=20)
    before = _world_verts(sheet, ctx)[k]
    call("scene.frame_set", frame=60)
    after = _world_verts(sheet, ctx)[k]
    assert box.location[0] == pytest.approx(1.0)
    assert after.x - before.x > 0.5                                     # dragged along on top
    assert after.z == pytest.approx(1.0, abs=0.05)
