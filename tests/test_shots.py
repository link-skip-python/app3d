"""Shots by name (core/shots.py, camera.frame): the camera frames what was asked."""

import math

import pytest

from easy3d.core import operators, posing, shots
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.startup import load_startup_scene
from easy3d.render.pathtracer import camera_view, scene_camera


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def bob():
    load_startup_scene(ctx)
    return call("object.add", kind="HUMAN", name="Bob", location=[1.0, 2.0, 0.0])


def _ndc(p):
    """Where a world point lands in the scene camera's picture (-1..1 both ways), or None if behind."""
    cam = scene_camera(ctx.scene)
    view, proj, *_ = camera_view(cam, ctx.scene.render.resolution_x, ctx.scene.render.resolution_y)
    v, P = view.m, proj.m
    cx = v[0] * p[0] + v[1] * p[1] + v[2] * p[2] + v[3]
    cy = v[4] * p[0] + v[5] * p[1] + v[6] * p[2] + v[7]
    cz = v[8] * p[0] + v[9] * p[1] + v[10] * p[2] + v[11]
    if cz >= 0:
        return None
    return ((P[0] * cx + P[1] * cy + P[2] * cz + P[3]) / -cz, (P[4] * cx + P[5] * cy + P[6] * cz + P[7]) / -cz)


def _in(p, margin=1.0):
    q = _ndc(p)
    return q is not None and abs(q[0]) <= margin and abs(q[1]) <= margin


def test_a_camera_is_made_when_there_is_none(bob):
    out = call("camera.frame", subjects=["Bob"], shot="FULL", angle="FRONT")
    assert out["created"] and scene_camera(ctx.scene).name == out["camera"]


def test_full_shot_shows_head_and_feet_filling_the_frame(bob):
    call("camera.frame", subjects=["Bob"], shot="FULL", angle="FRONT")
    head = posing.joint_world(bob, "head", True)
    foot = posing.joint_world(bob, "foot.L", True)
    assert _in(head) and _in((foot[0], foot[1], 0.0))
    top, bottom = _ndc(head)[1], _ndc((foot[0], foot[1], 0.0))[1]
    assert top - bottom > 1.5            # tall in the frame (of 2)
    # the camera is in front of Bob (he faces -Y)
    assert scene_camera(ctx.scene).location.y < 2.0 - 3.0


def test_close_up_shows_the_head_but_not_the_hips(bob):
    call("camera.frame", subjects=["Bob"], shot="CLOSE_UP")
    assert _in(posing.joint_world(bob, "head", True)) and _in(posing.joint_world(bob, "neck"))
    assert not _in(posing.joint_world(bob, "pelvis"))


def test_medium_cuts_at_the_waist(bob):
    call("camera.frame", subjects=["Bob"], shot="MEDIUM")
    assert _in(posing.joint_world(bob, "chest")) and _in(posing.joint_world(bob, "head", True))
    assert not _in(posing.joint_world(bob, "foot.L"))


def test_wide_is_further_than_full_and_a_longer_lens_goes_further(bob):
    full = call("camera.frame", subjects=["Bob"], shot="FULL")["distance_m"]
    wide = call("camera.frame", subjects=["Bob"], shot="WIDE")["distance_m"]
    tele = call("camera.frame", subjects=["Bob"], shot="FULL", lens=100)["distance_m"]
    assert wide > full * 1.5 and tele == pytest.approx(full * 2, rel=0.15)


def test_angles_go_round_the_subject(bob):
    side = call("camera.frame", subjects=["Bob"], shot="FULL", angle="SIDE")["location"]
    # SIDE from the subject's right: Bob's right is -X
    assert side[0] < 1.0 - 2.0 and abs(side[1] - 2.0) < 1.0
    left = call("camera.frame", subjects=["Bob"], shot="FULL", angle="SIDE", side=-1)["location"]
    assert left[0] > 1.0 + 2.0
    back = call("camera.frame", subjects=["Bob"], shot="FULL", angle="BACK")["location"]
    assert back[1] > 2.0 + 2.0
    high = call("camera.frame", subjects=["Bob"], shot="FULL", angle="HIGH")["location"]
    low = call("camera.frame", subjects=["Bob"], shot="FULL", angle="LOW")["location"]
    assert high[2] > 3.0 and low[2] < 1.0


def test_objects_and_groups_are_framed(bob):
    call("object.add", kind="CUBE", name="Box", location=[-2, 0, 1])
    call("camera.frame", subjects=["Box"], shot="FULL", angle="FRONT")
    for c in ((-3, -1, 0), (-1, 1, 2)):
        assert _in(c)
    call("camera.frame", subjects=["Box", "Bob"], shot="WIDE")
    assert _in((-2, 0, 1)) and _in(posing.joint_world(bob, "head", True))


def test_over_the_shoulder_looks_past_another_person(bob):
    call("object.add", kind="HUMAN", name="Ann", location=[1.0, 0.4, 0.0])
    call("object.transform_set", name="Ann", rotation=[0, 0, 180])
    out = call("camera.frame", subjects=["Bob"], shot="MEDIUM", angle="OVER_SHOULDER", over="Ann")
    ann = next(o for o in ctx.scene.objects if o.name == "Ann")
    assert math.dist(out["location"], posing.joint_world(ann, "head")) < 0.9
    assert _in(posing.joint_world(bob, "head", True))
    with pytest.raises(ValueError):
        call("camera.frame", subjects=["Bob"], angle="OVER_SHOULDER")


def test_something_in_the_way_moves_the_camera_round(bob):
    call("object.add", kind="CUBE", name="Wall", location=[1.0, -1.5, 1.0])
    call("object.transform_set", name="Wall", scale=[0.6, 0.1, 1.2])
    out = call("camera.frame", subjects=["Bob"], shot="FULL", angle="FRONT")
    assert out.get("moved_round_deg") and "blocked_by" not in out
    out = call("camera.frame", subjects=["Bob"], shot="FULL", angle="FRONT", avoid=False)
    assert out.get("blocked_by") == ["Wall"]


def test_bad_names(bob):
    with pytest.raises(ValueError):
        call("camera.frame", subjects=["Nope"])
    with pytest.raises(ValueError):
        shots.frame(ctx.scene, ["Bob"], shot="SELFIE")
