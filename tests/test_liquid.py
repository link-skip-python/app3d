"""Liquids (sim/liquid.py on core.FlipSim) and the liquid.* operators."""

import pytest

from easy3d.core import operators
from easy3d.sim import liquid

pytestmark = pytest.mark.skipif(not liquid.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _tank(ctx, frames=24, resolution=24):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, frames
    call("scene.frame_set", frame=1)
    call("object.add", kind="CUBE", name="Tank")
    tank = ctx.scene.active
    call("object.transform_set", location=[0, 0, 0.5], scale=[1.0, 0.3, 0.5])   # 2 x 0.6 x 1 m
    call("liquid.domain_add", resolution=resolution)
    call("object.add", kind="CUBE", name="Water")
    water = ctx.scene.active
    call("object.transform_set", location=[-0.75, 0, 0.35], scale=[0.25, 0.3, 0.35])   # a column at one end
    call("liquid.add", behavior="GEOMETRY")
    return tank, water


def test_dam_break_runs_along_the_tank(ctx):
    tank, water = _tank(ctx)
    assert tank.props["display"] == "BOUNDS" and not water.visible
    call("scene.frame_set", frame=2)
    first = call("liquid.stats")
    assert first["particles"] > 1000 and first["surface_triangles"] > 0
    surf = liquid.liquid_object(ctx.scene, tank)
    assert surf.visible and surf.materials[0].transmission == 1.0
    call("scene.frame_set", frame=24)
    late = call("liquid.stats")
    hi0, hi1 = first["bounds"][1], late["bounds"][1]
    assert hi1[0] > hi0[0] + 0.4                       # it ran along the floor
    c0, c1 = first["center"], late["center"]
    assert c1[0] > c0[0] + 0.3 and c1[2] < c0[2] - 0.05   # the whole of it moved over and down
    assert len(surf.data.faces) == late["surface_triangles"]
    c = liquid.cache_of(tank)
    call("scene.frame_set", frame=5)                   # scrubbing back reads the cache
    assert c.last == 24 and len(surf.data.faces) == len(c.surface(5)[1])


def test_obstacles_inflow_and_edits(ctx):
    tank, water = _tank(ctx, frames=16)
    call("scene.frame_set", frame=16)
    before = call("liquid.stats")["particles"]
    call("object.add", kind="CUBE", name="Spout")
    call("object.transform_set", location=[0.6, 0, 0.85], scale=[0.08, 0.08, 0.05])
    call("liquid.add", behavior="INFLOW", velocity=[0, 0, -1])
    call("scene.frame_set", frame=1)
    call("scene.frame_set", frame=16)                  # an edit: simulated again, with the spout
    assert call("liquid.stats")["particles"] > before
    with pytest.raises(Exception):
        call("liquid.add", behavior="FOUNTAIN")
