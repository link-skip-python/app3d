"""Animating a person with a list of actions (core/actions.py, human.act)."""

import math

import pytest

from easy3d.core import anim, grip, operators, posing
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.startup import load_startup_scene


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def obj(name):
    return next(o for o in ctx.scene.objects if o.name == name)


@pytest.fixture
def room():
    load_startup_scene(ctx)
    call("object.add", kind="HUMAN", name="Bob")
    call("object.add", kind="CUBE", name="Table", location=[0, -3, 0.4])
    call("object.transform_set", name="Table", scale=[0.6, 0.4, 0.4])
    call("object.add", kind="GUN", name="Pistol")
    call("object.place", object="Pistol", relation="ON", reference="Table")
    return obj("Bob")


def at(frame):
    ctx.scene.set_frame(frame)
    anim.evaluate_scene(ctx.scene, frame)


def test_walk_to_stops_at_the_edge(room):
    out = call("human.act", object="Bob", start=1, steps=[{"walk_to": "Table"}])
    end = out["steps"][0]["to"]
    at(1)
    assert math.hypot(room.location.x, room.location.y) < 1e-3       # starts where he was
    at(int(end) + 1)
    assert -2.8 < room.location.y < -2.3                              # at the table's near edge, not in it
    assert "locomotion" in room.simulations
    # facing the table (-Y)
    f = room.matrix_world().transform_dir((0, -1, 0))
    assert f.y < -0.95


def test_pick_up_leaves_it_on_the_table_until_the_hand_gets_there(room):
    pistol = obj("Pistol")
    lying = tuple(pistol.location)
    out = call("human.act", object="Bob", start=1, steps=[{"walk_to": "Table"}, {"pick_up": "Pistol"},
                                                          {"wait": 10}])
    grab = out["steps"][1]
    at(int(grab["from"]) + 2)
    assert math.dist(tuple(pistol.location), lying) < 1e-4
    at(int(grab["to"]) + 5)
    assert math.dist(tuple(pistol.location), lying) > 0.1             # lifted
    assert call("human.grip_check", object="Bob", item="Pistol", side="R")["verdict"] == "holding"
    # matrix_at (renders, motion blur) agrees with the frame
    m = anim.matrix_at(pistol, int(grab["from"]))
    assert math.dist((m.m[3], m.m[7], m.m[11]), lying) < 1e-4


def test_pick_up_then_aim_puts_the_barrel_on_the_target(room):
    out = call("human.act", object="Bob", start=1, steps=[
        {"walk_to": "Table"}, {"pick_up": "Pistol"}, {"turn_to": [5, -3, 1.4]}, {"aim": [5, -3, 1.4], "support": True}])
    assert "note" not in out["steps"][-1]
    at(int(out["end"]) + 1)
    head = posing.joint_world(room, "hand.L")
    assert math.dist(head, tuple(obj("Pistol").location)) < 0.3      # both hands on it


def test_release_leaves_it_where_the_hand_let_go(room):
    out = call("human.act", object="Bob", start=1, steps=[{"walk_to": "Table"}, {"pick_up": "Pistol"},
                                                          {"release": "Pistol"}, {"pose": "STAND"}])
    let_go = out["steps"][2]["from"]
    at(int(let_go))
    there = tuple(obj("Pistol").location)
    at(int(out["end"]) + 5)
    assert math.dist(tuple(obj("Pistol").location), there) < 1e-4


def test_poses_and_hands_are_keyed_between_frames(room):
    out = call("human.act", object="Bob", start=10, steps=[{"pose": "HANDS_UP", "frames": 20}, {"hand": "FIST"}])
    at(10)
    assert "upper_arm.R" not in (room.props.get("pose") or {}) or abs(room.props["pose"]["upper_arm.R"][0]) < 1e-6
    at(30)
    assert abs(room.props["pose"]["upper_arm.R"][0]) > 30
    at(int(out["end"]))
    assert room.props["hands"]["R"]["index"] > 0.8


def test_the_frame_shown_stays_and_the_range_grows(room):
    ctx.scene.set_frame(5)
    ctx.scene.frame_end = 20
    out = call("human.act", object="Bob", steps=[{"wait": 50}, {"pose": "WAVE"}])
    assert out["start"] == 5 and ctx.scene.frame_current == 5
    assert ctx.scene.frame_end >= out["end"]


def test_bad_steps(room):
    for steps in ([{"dance": 1}], ["walk"], [{"pick_up": "Nope"}], [{"pose": "FLOSS"}], [{"wait": 5, "frames": -1}],
                  [{"release": "Pistol"}], [{"pick_up": "Pistol"}]):        # the last: too far away
        with pytest.raises(ValueError):
            call("human.act", object="Bob", steps=steps)
