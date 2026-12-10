"""Ragdolls (sim/ragdoll.py) in the rigid world: activation, falling, hits, bullets."""

import pytest

from easy3d.core import humanoid, operators
from easy3d.core.mathutils import Vec3
from easy3d.sim import rigid

pytestmark = pytest.mark.skipif(not rigid.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=60):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    ctx.scene.time_scale = 1.0
    call("scene.frame_set", frame=1)
    call("object.add", kind="PLANE", name="Ground")
    call("object.transform_set", scale=[10, 10, 1])


def _human(ctx, **kw):
    call("object.add", kind="HUMAN", name="Human")
    h = ctx.scene.active
    call("human.ragdoll", **kw)
    return h


def _goto(ctx, frame):
    call("scene.frame_set", frame=frame)


def _world_joints(h):
    m = h.matrix_world()
    return {k: (m.transform3(a), m.transform3(b)) for k, (a, b) in humanoid.joints(h).items()}


def test_limp_from_the_start_falls_onto_a_plain_mesh(ctx):
    _scene(ctx)
    h = _human(ctx, activate_on="START", stiffness=0.0)
    h.location = Vec3(0, 0, 0.3)
    _goto(ctx, 2)
    _goto(ctx, 60)
    st = call("human.ragdoll_state", object="Human")
    assert st["active"] and st["activated_frame"] == 1
    assert st["pelvis"][2] < 0.35 and st["head"][2] < 0.4        # lying down
    lowest = min(min(a.z, b.z) for a, b in _world_joints(h).values())
    assert lowest > -0.05                                          # on the ground, not through it
    # bones stay joined: every child's joint stays at its parent's end
    j = _world_joints(h)
    for child, parent in (("forearm.L", "upper_arm.L"), ("shin.R", "thigh.R"), ("spine", "pelvis")):
        assert (j[child][0] - j[parent][1]).length() < 0.06
    _goto(ctx, 1)   # the first frame is where the animation puts it
    assert call("human.ragdoll_state", object="Human")["pelvis"][2] == pytest.approx(0.3 + 0.93, abs=1e-3)


def test_frame_activation_follows_the_animation_until_then(ctx):
    _scene(ctx)
    h = _human(ctx, activate_on="FRAME", activate_frame=20, stiffness=0.0)
    h.location = Vec3(0, 0, 0.5)   # floating: it stands in the air until frame 20
    _goto(ctx, 15)
    assert not call("human.ragdoll_state", object="Human")["active"]
    assert call("human.ragdoll_state", object="Human")["pelvis"][2] == pytest.approx(0.5 + 0.93, abs=1e-3)
    _goto(ctx, 50)
    st = call("human.ragdoll_state", object="Human")
    assert st["active"] and st["activated_frame"] == 20 and st["pelvis"][2] < 0.4


def test_impact_by_a_thrown_ball_and_stiffness(ctx):
    _scene(ctx)
    _human(ctx, stiffness=0.0)
    _goto(ctx, 40)
    assert not call("human.ragdoll_state", object="Human")["active"]               # nothing hits it: it keeps standing
    call("object.add", kind="UV_SPHERE", name="Ball")
    call("object.transform_set", location=[3.0, 0.0, 1.3], scale=[0.18, 0.18, 0.18])
    call("rigidbody.add", object="Ball", mass=8.0, initial_velocity=[-12.0, 0.0, 1.5])
    _goto(ctx, 1)
    _goto(ctx, 60)
    st = call("human.ragdoll_state", object="Human")
    assert st["active"] and 4 <= st["activated_frame"] <= 12
    assert st["pelvis"][0] < -0.2                                  # knocked away from the ball
    assert st["head"][2] < 0.6
    # a stiff body keeps more of its standing shape than a limp one does
    limp_head = st["head"][2]
    call("human.ragdoll", object="Human", stiffness=1.0)
    _goto(ctx, 1)
    _goto(ctx, 20)
    assert call("human.ragdoll_state", object="Human")["head"][2] > min(limp_head, 0.6)


def test_bullet_activates_and_pushes(ctx):
    _scene(ctx)
    h = _human(ctx, stiffness=0.0)
    call("object.add", kind="CUBE", name="Gun")
    call("object.transform_set", location=[-3, 0, 1.2], scale=[0.1, 0.02, 0.02])
    call("ballistics.add", object="Gun", fire_frame=5)
    _goto(ctx, 2)
    _goto(ctx, 40)
    hits = call("ballistics.impacts")
    assert hits and hits[0]["object"] == "Human" and hits[0]["material"] == "Flesh"
    st = call("human.ragdoll_state", object="Human")
    assert st["active"] and st["activated_frame"] in (5, 6)
    call("human.ragdoll_remove", object="Human")
    _goto(ctx, 41)
    assert getattr(h, "_ragdoll_pose", None) is None
