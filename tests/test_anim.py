"""Keyframe animation (core/anim.py), its operators, render.render_animation and motion blur."""

import os

import pytest

from easy3d.core import anim, files, operators
from easy3d.core.mathutils import Mat4, Vec3
from easy3d.render import pathtracer
from easy3d.render.ops import frame_path

rt = pytest.mark.skipif(not pathtracer.available(), reason="no GPU with hardware ray tracing")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def keys(*pairs, interp="BEZIER"):
    return [[float(f), float(v), interp] for f, v in pairs]


# -- curves --------------------------------------------------------------------------------------
def test_interpolation_modes():
    k = keys((1, 0), (11, 10), interp="LINEAR")
    assert anim.evaluate_keys(k, 6) == pytest.approx(5)
    assert anim.evaluate_keys(k, -5) == 0 and anim.evaluate_keys(k, 50) == 10   # held ends
    assert anim.evaluate_keys(keys((1, 0), (11, 10), interp="CONSTANT"), 10.9) == 0
    b = keys((1, 0), (11, 10))
    assert anim.evaluate_keys(b, 6) == pytest.approx(5)          # symmetric ease in / out
    assert anim.evaluate_keys(b, 2) < 0.5                         # flat start: eases in
    assert anim.evaluate_keys([], 3) is None


def test_bezier_passes_keys_and_never_overshoots():
    k = keys((0, 0), (10, 10), (12, 10.5), (30, -4), (31, -4), (40, 8))
    for f, v, _ in k:
        assert anim.evaluate_keys(k, f) == pytest.approx(v)
    for i in range(len(k) - 1):
        (f0, v0, _), (f1, v1, _) = k[i], k[i + 1]
        lo, hi = min(v0, v1), max(v0, v1)
        for s in range(1, 50):
            v = anim.evaluate_keys(k, f0 + (f1 - f0) * s / 50)
            assert lo - 1e-9 <= v <= hi + 1e-9
    # smooth through an interior key that is not an extreme: equal slopes either side
    e = 1e-4
    left = (anim.evaluate_keys(k, 10) - anim.evaluate_keys(k, 10 - e)) / e
    right = (anim.evaluate_keys(k, 10 + e) - anim.evaluate_keys(k, 10)) / e
    assert left == pytest.approx(right, rel=1e-2)


# -- operators -----------------------------------------------------------------------------------
def test_keyframe_insert_and_frame_changes(ctx):
    cube = call("object.add", kind="CUBE")
    call("scene.frame_set", frame=1)
    call("object.transform_set", location=[0, 0, 0])
    call("anim.keyframe_insert", channels=["LOCATION"])
    call("scene.frame_set", frame=25)
    call("object.transform_set", location=[4, 0, 2])
    call("anim.keyframe_insert", channels=["LOCATION"], interpolation="LINEAR")
    assert anim.frames(cube) == [1.0, 25.0]
    call("scene.frame_set", frame=13)
    assert tuple(cube.location) == pytest.approx((2, 0, 1))      # 1 -> 25 is BEZIER: halfway
    call("scene.frame_set", frame=40)
    assert tuple(cube.location) == pytest.approx((4, 0, 2))
    got = call("anim.keyframes_get")
    assert got["frames"] == [1.0, 25.0] and len(got["channels"]["location"]) == 3


def test_key_a_value_without_moving(ctx):
    light = call("object.add", kind="LIGHT_POINT")
    power = light.props["power"]
    call("anim.keyframe_insert", channels=["props.power"], frame=1)
    call("anim.keyframe_insert", channels=["props.power"], frame=11, value=0, interpolation="LINEAR")
    call("scene.frame_set", frame=6)
    assert light.props["power"] == pytest.approx(power / 2)
    call("anim.keyframe_insert", channels=["props.color"], frame=1, value=[1, 0, 0])
    assert light.props["color"] == pytest.approx((1, 0, 0))
    with pytest.raises(ValueError):
        call("anim.keyframe_insert", channels=["props.nope"])
    with pytest.raises(ValueError):
        call("anim.keyframe_insert", channels=["location", "rotation"], value=1)


def test_delete_clear_interpolation_jump_undo(ctx):
    cube = call("object.add", kind="CUBE")
    for f, x in ((1, 0), (10, 9), (20, 0)):
        call("anim.keyframe_insert", channels=["location"], frame=f, value=[x, 0, 0])
    call("scene.frame_set", frame=1)
    assert call("screen.keyframe_jump") == 10
    assert call("screen.keyframe_jump") == 20
    assert call("screen.keyframe_jump", next=False) == 10
    call("anim.interpolation_set", interpolation="CONSTANT")
    call("scene.frame_set", frame=19)
    assert cube.location.x == pytest.approx(9)
    assert call("anim.keyframe_delete", frame=10)["removed"] == 3
    assert anim.frames(cube) == [1.0, 20.0]
    call("ed.undo")
    assert anim.frames(cube) == [1.0, 10.0, 20.0]
    call("anim.clear")
    assert not anim.is_animated(cube)


def test_visibility_is_stepped(ctx):
    cube = call("object.add", kind="CUBE")
    call("anim.keyframe_insert", channels=["visible"], frame=1, value=1)
    call("anim.keyframe_insert", channels=["visible"], frame=10, value=0)
    call("scene.frame_set", frame=9)
    assert cube.visible
    call("scene.frame_set", frame=10)
    assert not cube.visible


def test_copies_do_not_share_animation(ctx):
    cube = call("object.add", kind="CUBE")
    call("anim.keyframe_insert", frame=1)
    twin = cube.copy("Twin")
    anim.insert(twin, "location", 30, [5, 5, 5])
    assert anim.frames(cube) == [1.0] and anim.frames(twin) == [1.0, 30.0]


def test_animation_survives_save_and_open(ctx, tmp_path):
    cube = call("object.add", kind="CUBE")
    call("anim.keyframe_insert", channels=["location"], frame=1, value=[0, 0, 0])
    call("anim.keyframe_insert", channels=["location"], frame=9, value=[8, 0, 0], interpolation="LINEAR")
    path = str(tmp_path / "anim.usda")
    files.save_file(ctx, path)
    files.open_file(ctx, path, remember=False)
    cube = next(o for o in ctx.scene.objects if o.name == "Cube")
    assert anim.frames(cube) == [1.0, 9.0]
    ctx.scene.set_frame(5)
    assert cube.location.x == pytest.approx(4)


def test_matrix_at_subframes_and_snapshot(ctx):
    cube = call("object.add", kind="CUBE")
    anim.insert(cube, "location", 0, [0, 0, 0], "LINEAR")
    anim.insert(cube, "location", 10, [10, 0, 0])
    assert anim.matrix_at(cube, 2.5).m[3] == pytest.approx(2.5)
    cube.location = Vec3(7, 7, 7)                         # an edit that is not keyed yet
    snap = anim.snapshot(ctx.scene)
    anim.evaluate_scene(ctx.scene, 4.0)
    assert cube.location.x == pytest.approx(4)
    anim.restore(snap)
    assert tuple(cube.location) == (7, 7, 7)


# -- render animation / motion blur ------------------------------------------------------------
def test_frame_paths():
    assert frame_path(os.path.join("out", "shot_###.png"), 7) == os.path.join("out", "shot_007.png")
    assert frame_path(os.path.join("out", "shot.exr"), 12) == os.path.join("out", "shot0012.exr")


def test_shutter_order_covers_every_time():
    for n in (1, 2, 5, 8, 32):
        order = pathtracer._shutter_order(n)
        assert sorted(order) == list(range(n))
    assert pathtracer._shutter_order(8)[:2] == [0, 4]   # the halves first


def _streak_scene(ctx, blur):
    s = ctx.scene
    for o in list(s.objects):
        s.unlink(o)
    s.world.color = (0, 0, 0)
    ball = call("object.add", kind="UV_SPHERE")
    call("object.transform_set", scale=[0.3, 0.3, 0.3])
    call("material.set_surface", base_color=[0, 0, 0], emission=[1, 1, 1], emission_strength=8.0)
    anim.insert(ball, "location", 0.5, [-2, 0, 0], "LINEAR")   # the shutter around frame 1
    anim.insert(ball, "location", 1.5, [2, 0, 0])
    s.frame_current = 1
    anim.evaluate_scene(s, 1)                            # x = 0
    r = s.render
    r.use_motion_blur, r.motion_blur_shutter = blur, 1.0
    r.samples, r.use_denoising, r.view_transform = 64, False, "Standard"
    view = Mat4.look_at(Vec3(0, -8, 0), Vec3(0, 0, 0), Vec3(0, 0, 1))
    proj = Mat4.perspective(40, 2.0, 0.1, 100)
    return pathtracer.PathTracerEngine().render(s, view, proj, 96, 48)


@rt
def test_motion_blur_smears_a_moving_ball(ctx):
    def lit_columns(res):
        cols = set()
        for i in range(0, len(res.rgba), 4):
            if res.rgba[i] > 20:
                cols.add((i // 4) % res.width)
        return cols
    sharp = lit_columns(_streak_scene(ctx, False))
    blurred = lit_columns(_streak_scene(ctx, True))
    assert len(blurred) > 2.5 * len(sharp)               # the ball sweeps x = -2 .. 2 while open
    assert min(blurred) < min(sharp) and max(blurred) > max(sharp)


@rt
def test_render_animation_writes_numbered_frames(ctx, tmp_path):
    cube = call("object.add", kind="CUBE")
    anim.insert(cube, "location", 1, [0, 0, 0])
    anim.insert(cube, "location", 3, [0, 0, 2])
    out = call("render.render_animation", filepath=str(tmp_path) + os.sep, frame_start=1, frame_end=3,
               samples=2, width=32, height=24, denoise=False)
    assert out["frames"] == 3
    assert sorted(os.listdir(tmp_path)) == ["0001.png", "0002.png", "0003.png"]
    assert ctx.scene.frame_current == 1
    with pytest.raises(ValueError):
        call("render.render_animation", filepath=str(tmp_path) + os.sep, frame_start=1, frame_end=1)


def test_easings_start_and_land_on_their_keys(ctx):
    for interp in ("EASE_IN", "EASE_OUT", "EASE_IN_OUT", "BACK", "BOUNCE", "ELASTIC"):
        keys = [[1.0, 0.0, interp], [11.0, 10.0, "LINEAR"]]
        assert anim.evaluate_keys(keys, 1.0) == pytest.approx(0.0)
        assert anim.evaluate_keys(keys, 11.0) == pytest.approx(10.0)
        assert anim.evaluate_keys(keys, 10.999) == pytest.approx(10.0, abs=0.05), interp
    ease_in = [[1.0, 0.0, "EASE_IN"], [11.0, 10.0, "LINEAR"]]
    ease_out = [[1.0, 0.0, "EASE_OUT"], [11.0, 10.0, "LINEAR"]]
    assert anim.evaluate_keys(ease_in, 4.0) < 3.0 < anim.evaluate_keys(ease_out, 4.0)
    back = [[1.0, 0.0, "BACK"], [11.0, 10.0, "LINEAR"]]
    assert max(anim.evaluate_keys(back, 1 + f / 10) for f in range(100)) > 10.0     # overshoots
    bounce = [[1.0, 0.0, "BOUNCE"], [11.0, 10.0, "LINEAR"]]
    vals = [anim.evaluate_keys(bounce, 1 + f / 10) for f in range(101)]
    assert max(vals) <= 10.0 + 1e-9 and sum(1 for a, b in zip(vals, vals[1:]) if b < a) > 3   # it falls back


def test_noise_and_cycles_modifiers(ctx):
    cube = call("object.add", kind="CUBE")
    call("anim.keyframe_insert", names=[cube.name], channels=["rotation"], frame=1, value=[0, 0, 0])
    out = call("anim.modifier_add", name=cube.name, channel="rotation", type="NOISE", strength=2.0, scale=6,
               frame_start=10, frame_end=50)
    assert out["modifiers"][0]["type"] == "NOISE"
    vals = [anim.evaluate_path(cube, "rotation", f)[0] for f in range(1, 61)]
    assert all(v == 0.0 for v in vals[:9]) and all(v == 0.0 for v in vals[50:])     # only inside its range
    inside = vals[15:45]
    assert max(abs(v) for v in inside) <= 2.0 + 1e-9 and max(inside) - min(inside) > 0.5
    assert vals == [anim.evaluate_path(cube, "rotation", f)[0] for f in range(1, 61)]   # deterministic
    xs = [anim.evaluate_path(cube, "rotation", f) for f in (20, 30)]
    assert xs[0][0] != xs[0][1]                                    # each component its own wobble
    m = anim.matrix_at(cube, 30)                                    # motion blur / sound see it too
    assert m.m != anim.matrix_at(cube, 1).m
    call("anim.modifier_remove", name=cube.name)
    assert anim.evaluate_path(cube, "rotation", 30) == [0.0, 0.0, 0.0]
    # cycles: a 1..11 ramp repeats
    call("anim.keyframe_insert", names=[cube.name], channels=["location"], frame=1, value=[0, 0, 0],
         interpolation="LINEAR")
    call("anim.keyframe_insert", names=[cube.name], channels=["location"], frame=11, value=[5, 0, 0],
         interpolation="LINEAR")
    call("anim.modifier_add", name=cube.name, channel="location", type="CYCLES")
    assert anim.evaluate_path(cube, "location", 16)[0] == pytest.approx(2.5)
    assert anim.evaluate_path(cube, "location", 26)[0] == pytest.approx(2.5)


def test_moving_and_editing_keys(ctx):
    cube = call("object.add", kind="CUBE")
    for f, x in ((1, 0), (10, 2), (20, 4)):
        call("anim.keyframe_insert", names=[cube.name], channels=["location"], frame=f, value=[x, 0, 0])
    moved = anim.move_keys(cube, [("location", 0, 10.0)], dframe=4.6, dvalue=1.0)
    assert moved == [("location", 0, 15.0)]
    assert [k[:2] for k in anim.curves(cube)["location"][0]] == [[1.0, 0.0], [15.0, 3.0], [20.0, 4.0]]
    anim.move_keys(cube, [("location", 0, 15.0)], dframe=5)       # onto frame 20: replaces that key
    assert [k[:2] for k in anim.curves(cube)["location"][0]] == [[1.0, 0.0], [20.0, 3.0]]
    out = call("anim.key_set", name=cube.name, channel="location", component=0, frame=20, new_frame=30,
               value=7, interpolation="EASE_OUT")
    assert out["key"] == [30.0, 7.0, "EASE_OUT"]
    call("anim.keys_move", names=[cube.name], frames=[1, 30], offset=10)
    assert anim.frames(cube) == [10.0, 11.0, 20.0, 40.0]           # y and z keys at 10 / 20 stay
