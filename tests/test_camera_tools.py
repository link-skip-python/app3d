"""Camera tools (core/camera_tools.py): track to, shake, orbit, dolly (zoom) and focus pulls."""

import math

import pytest

from easy3d.core import anim, camera_tools, operators
from easy3d.core.mathutils import Mat4


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=48):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    call("scene.frame_set", frame=1)


def _view_dir(obj, rot=None):
    m = Mat4.rotation_euler(*(rot if rot is not None else obj.rotation))
    return m.transform_dir((0, 0, -1)), m.transform_dir((0, 1, 0))


def _angle(a, b):
    na, nb = math.sqrt(sum(c * c for c in a)), math.sqrt(sum(c * c for c in b))
    return math.degrees(math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(a, b)) / (na * nb)))))


@pytest.mark.parametrize("eye,target", [((5, -4, 3), (0, 0, 0)), ((0, 0, 10), (1, 0, 0)), ((-3, 2, -1), (2, 2, 4))])
def test_aim_points_the_view_axis_at_the_target(eye, target):
    rot = camera_tools.aim(eye, target)
    fwd, up = _view_dir(None, rot)
    d = [t - e for t, e in zip(target, eye)]
    assert _angle(fwd, d) < 0.01
    assert abs(up[2]) > 0 or abs(d[0]) + abs(d[1]) < 1e-9          # upright: no roll
    rolled = camera_tools.aim(eye, target, roll=30)
    f2, u2 = _view_dir(None, rolled)
    assert _angle(f2, d) < 0.01 and _angle(u2, up) == pytest.approx(30, abs=0.05)


def test_track_to_follows_a_moving_target(ctx):
    _scene(ctx)
    call("object.add", kind="CAMERA", name="Cam", location=[0, -10, 2])
    call("object.add", kind="CUBE", name="Car", location=[-5, 0, 0])
    call("anim.keyframe_insert", names=["Car"], channels=["location"], frame=1, value=[-5, 0, 0])
    call("anim.keyframe_insert", names=["Car"], channels=["location"], frame=48, value=[5, 0, 0])
    call("camera.track_to", object="Cam", target="Car")
    cam = next(o for o in ctx.scene.objects if o.name == "Cam")
    for f in (1, 24, 48):
        call("scene.frame_set", frame=f)
        car = next(o for o in ctx.scene.objects if o.name == "Car")
        fwd, _ = _view_dir(cam)
        assert _angle(fwd, [a - b for a, b in zip(car.location, cam.location)]) < 0.05
        m = anim.matrix_at(cam, f)                                         # sub-frames / listener agree
        assert _angle(m.transform_dir((0, 0, -1)), [a - b for a, b in zip(car.location, cam.location)]) < 0.05
    assert anim.moves(cam)
    # shake rides on top of the aim
    call("camera.shake", object="Cam", preset="RUN")
    call("scene.frame_set", frame=30)
    fwd, _ = _view_dir(cam)
    car = next(o for o in ctx.scene.objects if o.name == "Car")
    off = _angle(fwd, [a - b for a, b in zip(car.location, cam.location)])
    assert 0.01 < off < 6
    call("camera.track_to", object="Cam", clear=True)
    assert "track_to" not in cam.props


def test_shake_presets_and_range(ctx):
    _scene(ctx, 100)
    call("object.add", kind="CAMERA", name="Cam", location=[0, -10, 2])
    cam = ctx.scene.active
    cam.rotation.x = 80
    call("camera.shake", object="Cam", preset="EXPLOSION", frame_start=40, frame_end=60)
    rot = [anim.evaluate_path(cam, "rotation", f)[0] for f in range(1, 101)]
    assert all(r == pytest.approx(80) for r in rot[:39]) and all(r == pytest.approx(80) for r in rot[60:])
    assert max(abs(r - 80) for r in rot[42:58]) > 1.0
    call("camera.shake", object="Cam", preset="HANDHELD")            # replaces it
    assert len(anim.modifiers(cam, "rotation")) == 1
    gentle = max(abs(anim.evaluate_path(cam, "rotation", f)[0] - 80) for f in range(1, 101))
    assert 0.02 < gentle < 0.4
    assert call("camera.shake", object="Cam", clear=True)["removed"] == 2


def test_orbit_keeps_its_radius_and_looks_in(ctx):
    _scene(ctx, 96)
    call("object.add", kind="CAMERA", name="Cam", location=[6, 0, 2])
    call("object.add", kind="CUBE", name="Statue", location=[0, 0, 1])
    out = call("camera.orbit", object="Cam", target="Statue", height=1.0, degrees=360)
    assert out["radius"] == pytest.approx(6) and out["tracking"] == "Statue"
    cam = next(o for o in ctx.scene.objects if o.name == "Cam")
    angles = []
    for f in range(1, 97, 5):
        m = anim.matrix_at(cam, f)
        x, y, z = m.m[3], m.m[7], m.m[11]
        assert math.hypot(x, y) == pytest.approx(6, rel=0.03) and z == pytest.approx(2.0)
        angles.append(math.degrees(math.atan2(y, x)) % 360)
        assert _angle(m.transform_dir((0, 0, -1)), (-x, -y, 1 - z)) < 0.1
    assert max(angles) - min(angles) > 300                              # all the way round
    # a bare point makes an Empty to look at
    out = call("camera.orbit", object="Cam", point=[10, 0, 0], radius=3, degrees=-90, frame_start=1, frame_end=24)
    assert out["tracking"] == "Orbit Target"


def test_dolly_zoom_keeps_the_subject_size(ctx):
    _scene(ctx, 48)
    call("object.add", kind="CAMERA", name="Cam", location=[0, -10, 1])
    cam = ctx.scene.active
    cam.props["lens"] = 35.0
    call("object.add", kind="EMPTY", name="Hero", location=[0, 0, 1])
    out = call("camera.dolly", object="Cam", target="Hero", distance_end=4, zoom=True)
    assert out["from"] == pytest.approx([0, -10, 1]) and out["to"] == pytest.approx([0, -4, 1])
    for f in (1, 12, 30, 48):
        loc = anim.evaluate_path(cam, "location", f)
        lens = anim.evaluate_path(cam, "props.lens", f)[0]
        dist = math.dist(loc, (0, 0, 1))
        assert lens / dist == pytest.approx(35.0 / 10.0, rel=0.08)      # image size ~ lens / distance


def test_focus_follows_the_target(ctx):
    _scene(ctx, 24)
    call("object.add", kind="CAMERA", name="Cam", location=[0, -10, 0])
    call("object.add", kind="CUBE", name="Runner", location=[0, -2, 0])
    call("anim.keyframe_insert", names=["Runner"], channels=["location"], frame=24, value=[0, 20, 0])
    call("anim.keyframe_insert", names=["Runner"], channels=["location"], frame=1, value=[0, -2, 0])
    out = call("camera.focus", object="Cam", target="Runner", fstop=1.4)
    cam = next(o for o in ctx.scene.objects if o.name == "Cam")
    assert out["focus_distance"] == pytest.approx(8) and cam.props["dof"]
    call("scene.frame_set", frame=24)
    assert cam.props["focus_distance"] == pytest.approx(30)
