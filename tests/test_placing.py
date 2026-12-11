"""Placing objects relative to others (core/placing.py, object.place)."""

import pytest

from easy3d.core import grip, operators, scene_check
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
    call("object.add", kind="CUBE", name="Table", location=[1, 1, 0.5])
    call("object.transform_set", name="Table", scale=[0.8, 0.5, 0.5])      # 1.6 x 1.0, top at 1.0
    call("object.add", kind="CUBE", name="Cup", location=[5, 5, 3])
    call("object.transform_set", name="Cup", scale=[0.05, 0.05, 0.06])


def test_on_rests_on_the_top(room):
    out = call("object.place", object="Cup", relation="ON", reference="Table")
    lo, hi = grip.bounds(obj("Cup"))
    assert lo[2] == pytest.approx(1.0, abs=1e-3)
    assert (lo[0] + hi[0]) / 2 == pytest.approx(1.0, abs=1e-3) and (lo[1] + hi[1]) / 2 == pytest.approx(1.0, abs=1e-3)
    assert out["resting_on"] == "Table"
    assert scene_check.check(ctx.scene, camera=False) == []


def test_sides_follow_the_reference_front(room):
    call("object.place", object="Cup", relation="IN_FRONT_OF", reference="Table", gap=0.1)
    lo, hi = grip.bounds(obj("Cup"))
    assert hi[1] == pytest.approx(1.0 - 0.5 - 0.1, abs=1e-3)      # the table's front is -Y
    assert lo[2] == pytest.approx(0.0, abs=1e-3)                    # on the floor
    call("object.place", object="Cup", relation="LEFT_OF", reference="Table", gap=0.1)
    lo, _ = grip.bounds(obj("Cup"))
    assert lo[0] == pytest.approx(1.0 + 0.8 + 0.1, abs=1e-3)       # its left is +X
    # turn the table round: its front is now +Y
    call("object.transform_set", name="Table", rotation=[0, 0, 180])
    call("object.place", object="Cup", relation="IN_FRONT_OF", reference="Table", gap=0.1)
    lo, _ = grip.bounds(obj("Cup"))
    assert lo[1] == pytest.approx(1.0 + 0.5 + 0.1, abs=1e-3)


def test_behind_and_facing(room):
    call("object.add", kind="HUMAN", name="Bob", location=[-3, -3, 0])
    out = call("object.place", object="Bob", relation="BEHIND", reference="Table", face="Table")
    bob = obj("Bob")
    assert bob.location.y > 1.5 and abs(bob.location.z) < 0.01
    # facing the table: his front (-Y) points back towards it
    f = bob.matrix_world().transform_dir((0, -1, 0))
    assert f.y < -0.9
    assert out["resting_on"] == "the floor"


def test_errors(room):
    with pytest.raises(ValueError):
        call("object.place", object="Cup", relation="ON", reference="Cup")
    with pytest.raises(ValueError):
        call("object.place", object="Nope", relation="ON", reference="Table")
