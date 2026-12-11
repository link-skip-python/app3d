"""Posing by goals (core/posing.py, humans/pose_ops.py): reach, look at, aim, the pose library."""

import math

import pytest

from easy3d.core import grip, humanoid as H, operators, posing
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.startup import load_startup_scene


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def bob():
    load_startup_scene(ctx)
    call("object.add", kind="HUMAN", name="Bob", location=[1.0, 2.0, 0.0])
    return next(o for o in ctx.scene.objects if o.name == "Bob")


def test_reach_puts_the_hand_on_a_point(bob):
    target = (0.8, 1.68, 1.15)
    out = call("human.reach", object="Bob", limb="arm.R", point=list(target))
    assert out["reached"] and out["short_by_m"] < 0.01
    assert math.dist(posing.joint_world(bob, "hand.R"), target) < 0.01
    # the elbow bends: it is off the straight shoulder-hand line
    s = posing.joint_world(bob, "upper_arm.R")
    e = posing.joint_world(bob, "forearm.R")
    w = posing.joint_world(bob, "hand.R")
    sw = [w[i] - s[i] for i in range(3)]
    se = [e[i] - s[i] for i in range(3)]
    t = sum(sw[i] * se[i] for i in range(3)) / sum(c * c for c in sw)
    assert math.dist(e, [s[i] + sw[i] * t for i in range(3)]) > 0.03


def test_reach_says_how_far_short_it_fell(bob):
    out = call("human.reach", object="Bob", limb="arm.L", point=[1.0, -3.0, 1.4])
    assert not out["reached"] and out["short_by_m"] > 4.0


def test_reach_a_leg_keeps_the_foot_flat(bob):
    r = H.rig_of(bob)
    call("human.reach", object="Bob", limb="leg.L", point=[1.15, 1.6, 0.45])
    R, _ = H.forward(r, H.keyed_locals(bob))
    i = H.INDEX["foot.L"]
    # the foot's own axes are unchanged in the body
    for a in range(3):
        for b in range(3):
            assert abs(R[i][a][b] - (1.0 if a == b else 0.0)) < 1e-3


def test_unknown_limb_is_an_error(bob):
    with pytest.raises(ValueError):
        posing.reach(bob, "tail", (0, 0, 0))


def test_look_at_turns_the_head_left_and_is_limited(bob):
    out = call("human.look_at", object="Bob", point=[3.0, 2.0, 1.6])   # to Bob's left (+X)
    assert out["yaw"] > 60
    out = call("human.look_at", object="Bob", point=[1.0, 5.0, 1.6])   # straight behind
    assert abs(out["yaw"]) <= 80.0
    out = call("human.look_at", object="Bob", point=[1.0, -3.0, 1.62], amount=0.5)
    assert abs(out["yaw"]) < 5 and abs(out["pitch"]) < 10


def test_aim_with_no_gun_points_the_arm(bob):
    out = call("human.aim", object="Bob", side="R", point=[1.0, -4.0, 1.4])
    assert "note" in out
    s = posing.joint_world(bob, "upper_arm.R")
    w = posing.joint_world(bob, "hand.R")
    d = [w[i] - s[i] for i in range(3)]
    n = math.sqrt(sum(c * c for c in d))
    assert d[1] / n < -0.9   # forward, towards the target


def test_aim_puts_a_held_gun_barrel_on_the_target(bob):
    hp = grip.HandPose(bob, "R")
    palm, n = hp.palm()
    call("object.add", kind="GUN", name="Pistol", location=[palm[i] + n[i] * 0.08 for i in range(3)])
    call("human.hold", object="Bob", item="Pistol", side="R")
    out = call("human.aim", object="Bob", side="R", point=[0.6, -5.0, 1.5], support=True)
    assert out["miss_m"] < 0.15, out
    # the gun is still in the hand after aiming
    assert call("human.grip_check", object="Bob", item="Pistol", side="R")["verdict"] != "not touching"


def test_aiming_at_a_human_targets_the_chest(bob):
    call("object.add", kind="HUMAN", name="Ann", location=[1.0, -3.0, 0.0])
    call("human.aim", object="Bob", side="R", target="Ann")
    s = posing.joint_world(bob, "upper_arm.R")
    w = posing.joint_world(bob, "hand.R")
    d = [w[i] - s[i] for i in range(3)]
    # roughly level: Ann's chest is about shoulder height, not her feet
    assert abs(d[2] / math.sqrt(sum(c * c for c in d))) < 0.3


@pytest.mark.parametrize("name", sorted(posing.POSES))
def test_every_pose_applies(bob, name):
    out = call("human.pose_preset", object="Bob", pose=name)
    assert out["pose"] == name
    for bone, e in (bob.props.get("pose") or {}).items():
        assert bone in H.INDEX and len(e) == 3 and all(math.isfinite(c) for c in e)


def test_crouch_lowers_the_body_and_stand_brings_it_back(bob):
    z0 = bob.location.z
    call("human.pose_preset", object="Bob", pose="CROUCH")
    assert bob.location.z < z0 - 0.2
    # the feet stay on the floor
    low = min(posing.joint_world(bob, b, end)[2] for b in ("foot.L", "foot.R") for end in (False, True))
    assert abs(low) < 0.06
    call("human.pose_preset", object="Bob", pose="STAND")
    assert abs(bob.location.z - z0) < 1e-6
    assert "pose_drop" not in bob.props


def test_mirror_copies_the_left_arm_to_the_right(bob):
    call("human.reach", object="Bob", limb="arm.L", point=[1.4, 1.7, 1.5])
    call("human.pose_mirror", object="Bob", from_side="L")
    l = posing.joint_world(bob, "hand.L")
    r = posing.joint_world(bob, "hand.R")
    cx = bob.location.x
    assert abs((l[0] - cx) + (r[0] - cx)) < 0.01
    assert abs(l[1] - r[1]) < 0.01 and abs(l[2] - r[2]) < 0.01


def test_poses_can_be_keyed(bob):
    from easy3d.core import anim
    call("human.pose_preset", object="Bob", pose="WAVE", keyframe=12)
    assert "pose.upper_arm.R" in anim.curves(bob)
