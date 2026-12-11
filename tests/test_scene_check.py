"""Scene Check (core/scene_check.py, core/check_ops.py): floating, sunk, overlapping, sizes, camera."""

import pytest

from easy3d.core import grip, operators, scene_check
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.mathutils import Vec3
from easy3d.core.startup import load_startup_scene


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def obj(name):
    return next(o for o in ctx.scene.objects if o.name == name)


@pytest.fixture
def scene():
    load_startup_scene(ctx)
    return ctx.scene


def kinds(**kw):
    out = call("scene.check", camera=False, **kw)
    return {(i["kind"], i["object"]) for i in out["issues"]}


def test_an_empty_scene_has_no_problems(scene):
    out = call("scene.check")
    assert out["ok"] and out["report"] == "Scene check: no problems found."


def test_a_cube_resting_on_the_floor_is_fine(scene):
    call("object.add", kind="CUBE", name="Box", location=[0, 0, 1])
    assert kinds() == set()


def test_floating_and_sunk_objects_are_found_and_dropped(scene):
    call("object.add", kind="CUBE", name="Floaty", location=[3, 0, 1.6])
    call("object.add", kind="CUBE", name="Sunk", location=[-3, 0, 0.5])
    found = kinds()
    assert ("FLOATING", "Floaty") in found and ("SUNK", "Sunk") in found
    out = call("object.drop", objects=["Floaty", "Sunk"])
    assert out["moved_m"]["Floaty"] == pytest.approx(-0.6, abs=1e-3)
    assert out["moved_m"]["Sunk"] == pytest.approx(0.5, abs=1e-3)
    assert kinds() == set()


def test_an_object_drops_onto_the_one_under_it(scene):
    call("object.add", kind="CUBE", name="Table", location=[0, 0, 1])
    call("object.add", kind="CUBE", name="Crate", location=[0.2, 0.1, 4.5])
    call("object.transform_set", name="Crate", scale=[0.3, 0.3, 0.3])
    assert ("FLOATING", "Crate") in kinds()
    issue = next(i for i in call("scene.check", camera=False)["issues"] if i["object"] == "Crate")
    assert "above Table" in issue["message"]
    call("object.drop", objects=["Crate"])
    lo, _ = grip.bounds(obj("Crate"))
    assert lo[2] == pytest.approx(2.0, abs=1e-3)   # on the table top
    assert kinds() == set()


def test_two_objects_in_the_same_space_overlap(scene):
    call("object.add", kind="CUBE", name="A", location=[0, 0, 1])
    call("object.add", kind="CUBE", name="B", location=[0.5, 0, 1])
    assert any(k == "OVERLAP" for k, _ in kinds())


def test_touching_objects_do_not_overlap(scene):
    call("object.add", kind="CUBE", name="A", location=[0, 0, 1])
    call("object.add", kind="CUBE", name="B", location=[2, 0, 1])
    assert kinds() == set()


def test_humans_stand_on_the_floor_and_floating_humans_are_found(scene):
    call("object.add", kind="HUMAN", name="Bob")
    assert kinds() == set()
    call("object.add", kind="HUMAN", name="Ann", location=[2, 0, 0.4])
    assert ("FLOATING", "Ann") in kinds()
    call("object.drop", objects=["Ann"])
    assert obj("Ann").location.z == pytest.approx(0.0, abs=0.01)


def test_crouching_and_sitting_humans_are_not_floating(scene):
    call("object.add", kind="HUMAN", name="Bob")
    call("human.pose_preset", object="Bob", pose="CROUCH")
    call("object.add", kind="HUMAN", name="Kim", location=[2, 0, 0])
    call("human.pose_preset", object="Kim", pose="KNEEL")
    assert kinds() == set()


def test_held_objects_are_not_floating(scene):
    call("object.add", kind="HUMAN", name="Bob")
    call("human.pose", object="Bob", pose={"upper_arm.R": [-70, 0, 0]})
    hp = grip.HandPose(obj("Bob"), "R")
    palm, n = hp.palm()
    call("object.add", kind="GUN", name="Pistol", location=[palm[i] + n[i] * 0.08 for i in range(3)])
    call("human.hold", object="Bob", item="Pistol", side="R")
    assert kinds() == set()


def test_ignore_and_animated_objects(scene):
    call("object.add", kind="CUBE", name="Bird", location=[0, 0, 5])
    assert kinds(ignore=["Bird"]) == set()
    from easy3d.core import anim
    anim.insert(obj("Bird"), "location", 1.0)
    assert kinds() == set()


def test_scale_mistakes(scene):
    call("object.add", kind="CUBE", name="Cup", location=[0, 0, 0.001])
    call("object.transform_set", name="Cup", scale=[0.001, 0.001, 0.001])
    call("object.add", kind="HUMAN", name="Giant", location=[3, 0, 0])
    call("object.transform_set", name="Giant", scale=[3, 3, 3])
    found = kinds()
    assert ("SIZE", "Cup") in found and ("SIZE", "Giant") in found


def test_a_camera_that_sees_nothing(scene):
    call("object.add", kind="CUBE", name="Box", location=[0, 0, 1])
    call("object.add", kind="CAMERA", name="Cam", location=[0, -10, 1])
    cam = obj("Cam")
    cam.rotation = Vec3(90, 0, 180)          # looking away from the box (towards -Y)
    issues = call("scene.check")["issues"]
    assert any(i["kind"] == "CAMERA" for i in issues)
    cam.rotation = Vec3(90, 0, 0)            # looking along +Y at the box
    assert not any(i["kind"] == "CAMERA" for i in call("scene.check")["issues"])


def test_drop_needs_something_to_drop(scene):
    ctx.scene.selected.clear()
    ctx.scene.active = None
    with pytest.raises(ValueError):
        call("object.drop")
    with pytest.raises(ValueError):
        call("object.drop", objects=["Nope"])


def test_report_lists_fixes():
    text = scene_check.report([{"kind": "FLOATING", "object": "A", "message": "A floats.", "fix": "object_drop"}])
    assert "FLOATING: A floats. Fix: object_drop." in text
