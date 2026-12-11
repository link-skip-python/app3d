"""Light rigs around a subject (core/light_rigs.py, light.rig)."""

import math

import pytest

from easy3d.core import light_rigs, operators
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.startup import load_startup_scene


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def lights():
    return {o.name: o for o in ctx.scene.objects if o.type == "LIGHT"}


@pytest.fixture
def bob():
    load_startup_scene(ctx)
    bob = call("object.add", kind="HUMAN", name="Bob", location=[2.0, 1.0, 0.0])
    call("camera.frame", subjects=["Bob"], shot="MEDIUM", angle="FRONT")
    return bob


@pytest.mark.parametrize("style", sorted(light_rigs.STYLES))
def test_every_style_makes_its_lights(bob, style):
    out = call("light.rig", subjects=["Bob"], style=style)
    assert set(out["lights"]) == set(lights())
    for o in lights().values():
        assert o.props.get("track_to") == out["target"] and o.props["power"] > 0


def test_a_new_rig_replaces_the_last(bob):
    call("light.rig", subjects=["Bob"], style="THREE_POINT")
    out = call("light.rig", subjects=["Bob"], style="SPLIT")
    assert set(lights()) == {"Side Light"} and "Key Light" in out["replaced"]
    call("light.rig", clear=True)
    assert not lights() and not any(o.props.get("light_rig") for o in ctx.scene.objects)


def test_the_key_is_in_front_and_the_rim_behind(bob):
    call("light.rig", subjects=["Bob"], style="THREE_POINT")
    cam = ctx.scene.camera.location
    L = lights()
    # Bob faces -Y and the camera is in front of him
    assert L["Key Light"].location.y < 1.0 and L["Rim Light"].location.y > 1.0
    assert L["Key Light"].location.z > 1.6
    # the key is on the picture's left (Bob's right, -X) and side=-1 swaps it
    assert L["Key Light"].location.x < 2.0
    call("light.rig", subjects=["Bob"], style="THREE_POINT", side=-1)
    assert lights()["Key Light"].location.x > 2.0
    assert cam == ctx.scene.camera.location


def test_power_follows_the_subject_size(bob):
    call("light.rig", subjects=["Bob"], style="SPLIT")
    person = lights()["Side Light"].props["power"]
    call("object.add", kind="CUBE", name="Dice", location=[-3, 0, 0.05])
    call("object.transform_set", name="Dice", scale=[0.05, 0.05, 0.05])
    call("light.rig", subjects=["Dice"], style="SPLIT")
    dice = lights()["Side Light"]
    assert dice.props["power"] < person / 3
    assert math.dist(tuple(dice.location), (-3, 0, 0.05)) < 1.0


def test_world_is_kept_when_asked(bob):
    call("world.set", color=[0.3, 0.5, 0.9], strength=0.7)
    call("light.rig", subjects=["Bob"], style="RIM", world=False)
    assert ctx.scene.world.strength == pytest.approx(0.7)


def test_bad_style_and_subject(bob):
    with pytest.raises(ValueError):
        light_rigs.rig(ctx.scene, ["Bob"], "DISCO")
    with pytest.raises(ValueError):
        call("light.rig", subjects=["Nope"])
