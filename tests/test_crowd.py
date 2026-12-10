"""Crowds (sim/crowd.py: ORCA agents driving humans) and procedural walking (core/gait.py)."""

import math

import pytest

from easy3d.core import gait, humanoid, operators
from easy3d.core.native import core
from easy3d.sim import crowd as C

native = pytest.mark.skipif(core is None or not hasattr(core, "Crowd"), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=120):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    call("scene.frame_set", frame=1)


def _foot_world(h, side):
    m = h.matrix_world()
    return m.transform3(humanoid.joints(h)[f"foot.{side}"][0])


def test_gait_cycle_shapes():
    still, root = gait.pose(0.3, 0.0)
    assert still == {} and root == (0.0, 0.0, 0.0)
    a, _ = gait.pose(0.25, 1.4)
    b, _ = gait.pose(0.75, 1.4)
    # half a cycle apart the legs swap: the left thigh forward where the right was, and back
    assert a["thigh.L"][0] == pytest.approx(b["thigh.R"][0], abs=1e-6)
    assert a["thigh.L"][0] < -10 and a["thigh.R"][0] > 10
    # the arms swing against the legs; running swings harder than walking
    assert a["upper_arm.R"][0] < 0 < a["upper_arm.L"][0]
    run, _ = gait.pose(0.25, 3.5, "Run")
    assert abs(run["thigh.L"][0]) > abs(a["thigh.L"][0])
    assert max(gait.pose(p / 20, 3.5, "Run")[0]["shin.L"][0] for p in range(20)) > \
        max(gait.pose(p / 20, 1.4)[0]["shin.L"][0] for p in range(20))
    # the phase follows the distance: two strides per cycle
    assert gait.advance(0.0, gait.stride(1.8), gait.stride(1.8)) == pytest.approx(0.5)


@native
def test_crowd_agents_avoid_each_other(ctx):
    _scene(ctx, 200)
    call("object.add", kind="CROWD", name="Crowd", location=[0, 0, 0])
    out = call("crowd.set", object="Crowd", agent_count=12, spawn_radius=3.0, behavior="WANDER", seed=3)
    assert len(out["agents"]) == 12
    start = {o.name: (o.location.x, o.location.y) for o in C.agents(ctx.scene, ctx.scene.active)}
    worst = 9.0
    for f in range(2, 200, 6):
        call("scene.frame_set", frame=f)
        st = call("crowd.state", object="Crowd")
        worst = min(worst, st["closest"])
    assert worst > 2 * 0.35 * 0.85             # nobody walks through anybody
    moved = [math.dist(start[a["name"]], a["xy"]) for a in st["agents"]]
    assert sum(m > 1.0 for m in moved) >= 9    # they wander off
    # the agents face the way they walk and swing their legs
    h = next(o for o in ctx.scene.objects if o.name == st["agents"][0]["name"])
    assert humanoid.gait_at(h, ctx.scene.frame_current) is not None


@native
def test_crowd_goal_gathers_and_routes_round_walls(ctx):
    _scene(ctx, 360)
    call("object.add", kind="EMPTY", name="Goal", location=[12, 0, 0])
    call("object.add", kind="CUBE", name="Wall", location=[6, 0, 1])
    call("object.transform_set", name="Wall", scale=[0.3, 3, 1])
    call("object.add", kind="CROWD", name="Crowd", location=[0, 0, 0])
    call("crowd.set", object="Crowd", agent_count=6, spawn_radius=1.5, behavior="GO_TO_GOAL", goal="Goal", seed=1)
    wall = (6 - 0.3, 6 + 0.3, -3, 3)
    for f in range(2, 361, 4):
        call("scene.frame_set", frame=f)
        for a in call("crowd.state", object="Crowd")["agents"]:
            x, y = a["xy"]
            assert not (wall[0] + 0.05 < x < wall[1] - 0.05 and wall[2] + 0.05 < y < wall[3] - 0.05), (f, a)
    st = call("crowd.state", object="Crowd")
    assert st["obstacles"] == 1
    near = [math.dist(a["xy"], (12, 0)) for a in st["agents"]]
    assert max(near) < 2.5, near
    assert all(a["speed"] < 0.3 for a in st["agents"])       # arrived and standing


@native
def test_crowd_flee_and_path(ctx):
    _scene(ctx, 400)
    call("object.add", kind="CROWD", name="Crowd", location=[0, 0, 0])
    call("crowd.set", object="Crowd", agent_count=8, spawn_radius=2.0, behavior="FLEE", seed=2)
    call("scene.frame_set", frame=90)
    st = call("crowd.state", object="Crowd")
    assert min(math.dist(a["xy"], (0, 0)) for a in st["agents"]) > 4.0
    for k, xy in enumerate([(5, 0), (5, 5), (0, 5)]):
        call("object.add", kind="EMPTY", name=f"P{k}", location=[*xy, 0])
    call("crowd.set", object="Crowd", agent_count=1, behavior="FOLLOW_PATH", path="P0, P1, P2")
    seen = set()
    for f in range(2, 401, 3):
        call("scene.frame_set", frame=f)
        xy = call("crowd.state", object="Crowd")["agents"][0]["xy"]
        seen |= {k for k, p in enumerate([(5, 0), (5, 5), (0, 5)]) if math.dist(p, xy) < 0.9}
    assert len(seen) >= 2, seen


def test_walk_follows_keyed_motion(ctx):
    _scene(ctx, 60)
    call("object.add", kind="HUMAN", name="Walker", location=[0, 0, 0])
    h = ctx.scene.active
    h.simulations.pop("ragdoll", None)
    call("human.walk", object="Walker", gait="WALK")
    call("anim.keyframe_insert", names=["Walker"], channels=["location"], interpolation="LINEAR", frame=1, value=[0, 0, 0])
    call("anim.keyframe_insert", names=["Walker"], channels=["location"], interpolation="LINEAR", frame=30, value=[0, -1.4 * 29 / 24, 0])
    call("anim.keyframe_insert", names=["Walker"], channels=["location"], interpolation="LINEAR", frame=60, value=[0, -1.4 * 29 / 24, 0])
    feet = []
    for f in range(8, 24):
        call("scene.frame_set", frame=f)
        feet.append(_foot_world(h, "L").y - _foot_world(h, "R").y)
    assert max(feet) - min(feet) > 0.3          # the feet pass each other
    call("scene.frame_set", frame=58)
    assert humanoid.gait_at(h, 58) is None or humanoid.gait_at(h, 58)[0] == {}   # stood still
