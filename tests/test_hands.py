"""Fingers, gripping and holding (core/hands.py, core/grip.py, humans/hand_ops.py)."""

import math

import pytest

from easy3d.core import anim, grip, hands, humanoid as H, operators
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.mathutils import Vec3
from easy3d.core.startup import load_startup_scene


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def bob():
    load_startup_scene(ctx)
    call("object.add", kind="HUMAN", name="Bob")
    call("human.pose", object="Bob", pose={"upper_arm.R": [-70, 0, 0]})
    return next(o for o in ctx.scene.objects if o.name == "Bob")


def _finger_tip(obj, side, finger):
    hp = grip.HandPose(obj, side)
    vals = (obj.props.get("hands") or {}).get(side) or {}
    pts = hp.finger(finger, float(vals.get(finger, 0.0)), float(vals.get("spread", 0.0)))
    return max(pts, key=lambda p: math.dist(p, hp.palm()[0]))


def test_mannequin_has_five_fingers_per_hand(bob):
    r = H.rig_of(bob)
    rest = hands.rest_of(r)
    assert set(rest) == {"L", "R"}
    for side, hr in rest.items():
        assert set(hr.joints) == set(hands.FINGERS)
        # the palm faces the thigh: -X for the left hand, +X for the right
        assert hr.normal[0] * (-1 if side == "L" else 1) > 0.9
    tagged = sum(1 for sp in r.parts for c in (sp.finger_code or []) if c >= 0)
    assert tagged > 500


def test_a_fist_closes_the_fingers_towards_the_palm(bob):
    hp = grip.HandPose(bob, "L")
    palm, n = hp.palm()
    open_tip = _finger_tip(bob, "L", "middle")
    call("human.hand", object="Bob", side="L", preset="FIST")
    shut_tip = _finger_tip(bob, "L", "middle")
    assert math.dist(shut_tip, palm) < math.dist(open_tip, palm) - 0.03
    # it moved to the palm side
    d = [shut_tip[i] - open_tip[i] for i in range(3)]
    assert sum(d[i] * n[i] for i in range(3)) > 0.02


def test_the_fingers_change_the_shown_mesh_only_when_they_move(bob):
    before = [tuple(v) for part in H.display_parts(bob) for v in part.mesh.verts]
    call("human.hand", object="Bob", side="R", index=1.0)
    after = [tuple(v) for part in H.display_parts(bob) for v in part.mesh.verts]
    moved = sum(1 for a, b in zip(before, after) if math.dist(a, b) > 1e-4)
    assert 30 < moved < 600   # only the right index finger


def test_hand_channels_animate(bob):
    call("human.hand", object="Bob", side="R", index=0.0, keyframe=1)
    call("human.hand", object="Bob", side="R", index=1.0, keyframe=11)
    assert "hand.R.index" in anim.curves(bob)
    anim.evaluate_scene(ctx.scene, 6)
    assert 0.2 < hands.get(bob, "R", "index") < 0.8
    with pytest.raises(ValueError):
        anim.get_value(bob, "hand.X.index")


def test_hand_values_are_clamped_and_checked(bob):
    out = call("human.hand", object="Bob", side="L", thumb=5, spread=-9)
    assert out["hands"]["L"]["thumb"] == hands.CURL_MAX and out["hands"]["L"]["spread"] == hands.SPREAD_MIN
    with pytest.raises(ValueError):
        call("human.hand", object="Bob")


def _pistol_at_palm(bob, side="R", gap=0.08):
    hp = grip.HandPose(bob, side)
    palm, n = hp.palm()
    call("object.add", kind="GUN", name="Pistol", location=[palm[i] + n[i] * gap for i in range(3)])
    return next(o for o in ctx.scene.objects if o.name == "Pistol")


def test_hold_puts_the_object_in_the_hand_and_the_fingers_touch_it(bob):
    _pistol_at_palm(bob)
    out = call("human.hold", object="Bob", item="Pistol", side="R")
    assert out["verdict"] == "holding", out
    assert {"thumb", "index", "middle"} <= set(out["touching"])
    check = call("human.grip_check", object="Bob", item="Pistol", side="R")
    assert check["verdict"] == "holding" and not check["inside"]


def test_a_held_object_follows_the_hand(bob):
    pistol = _pistol_at_palm(bob)
    call("human.hold", object="Bob", item="Pistol", side="R")
    before = tuple(pistol.location)
    call("human.pose", object="Bob", pose={"upper_arm.R": [-20, 0, 0]})   # arm down: follows at once
    assert math.dist(before, tuple(pistol.location)) > 0.2
    assert call("human.grip_check", object="Bob", item="Pistol", side="R")["verdict"] == "holding"
    # and per frame (motion blur / renders read matrix_at)
    call("human.pose", object="Bob", pose={"upper_arm.R": [-70, 0, 0]}, keyframe=1)
    call("human.pose", object="Bob", pose={"upper_arm.R": [-10, 0, 0]}, keyframe=20)
    m1, m20 = anim.matrix_at(pistol, 1), anim.matrix_at(pistol, 20)
    assert math.dist((m1.m[3], m1.m[7], m1.m[11]), (m20.m[3], m20.m[7], m20.m[11])) > 0.3
    call("human.release", item="Pistol")
    assert "held_by" not in pistol.props


def test_moving_a_held_object_by_hand_moves_it_in_the_hand(bob):
    pistol = _pistol_at_palm(bob)
    call("human.hold", object="Bob", item="Pistol", side="R")
    pistol.location = Vec3(pistol.location.x, pistol.location.y, pistol.location.z + 0.05)
    grip.follow_all()
    z = pistol.location.z
    call("human.pose", object="Bob", pose={"head": [0, 0, 10]})   # an unrelated change
    assert abs(pistol.location.z - z) < 1e-6


def test_an_object_beside_the_hand_is_reported_as_not_held(bob):
    from easy3d.agent.tools import grip_alerts
    hp = grip.HandPose(bob, "R")
    palm, n = hp.palm()
    # 3 cm off the palm, fingers straight: an agent would think it is held
    call("object.add", kind="CUBE", name="Phone", location=[palm[i] + n[i] * 0.03 for i in range(3)])
    phone = next(o for o in ctx.scene.objects if o.name == "Phone")
    phone.scale = Vec3(0.012, 0.035, 0.07)
    msgs = grip_alerts("object.add")
    assert msgs and "GRIP CHECK" in msgs[0] and "Phone" in msgs[0] and "NOT held" in msgs[0]
    assert grip_alerts("human.grip_check") == []   # the reporting tools do not warn about themselves
    # fingers through it
    phone.location = Vec3(*palm)
    phone.scale = Vec3(0.05, 0.05, 0.05)
    call("human.hand", object="Bob", side="R", preset="FIST")
    c = grip.check(bob, phone, "R")
    assert c["verdict"] == "fingers inside" and c["inside"]
    # gripped right: no warning
    phone.scale = Vec3(0.012, 0.035, 0.07)
    call("human.hold", object="Bob", item="Phone", side="R")
    assert grip.check(bob, phone, "R")["verdict"] == "holding"
    assert grip_alerts("human.hold") == []


def test_furniture_and_far_objects_are_not_held(bob):
    hp = grip.HandPose(bob, "R")
    palm, _ = hp.palm()
    call("object.add", kind="CUBE", name="Table", location=[palm[0], palm[1] - 0.6, palm[2] - 0.45])
    table = next(o for o in ctx.scene.objects if o.name == "Table")
    table.scale = Vec3(0.8, 0.5, 0.4)
    call("object.add", kind="CUBE", name="Far", location=[5, 5, 1])
    assert [i.name for _, _, i in grip.held_candidates(ctx.scene)] == []


def test_grip_refuses_an_object_out_of_reach(bob):
    call("object.add", kind="CUBE", name="Box", location=[3, 3, 1])
    with pytest.raises(ValueError, match="palm"):
        call("human.grip", object="Bob", item="Box", side="R")


def test_rocketbox_bodies_have_finger_joints():
    from easy3d.humans import rocketbox
    b = rocketbox.load("Sports_Female_01")
    if b is None:
        pytest.skip("base bodies not shipped")
    assert set(b.fingers) == {"L", "R"}
    assert sum(1 for c in b.finger_code if c >= 0) > 300
    r = H.rig(b.height, 1.0, b)
    hr = hands.rest_of(r)["L"]
    assert hr.normal[0] < -0.8   # same palm direction as the mannequin
    # a blank (shaped) body keeps them
    from easy3d.humans import shape
    sb = shape.build({"base": "female", "hand_size": 0.5})
    assert set(sb.fingers) == {"L", "R"} and sb.finger_code is not None


def test_biped_finger_names():
    assert hands.biped_finger("Bip01 L Finger21") == ("L", 2, 1)
    assert hands.biped_finger("Bip02 R Finger0") == ("R", 0, 0)
    assert hands.biped_finger("Bip01 L Finger4Nub") is None
    assert hands.biped_finger("Bip01 L Hand") is None
