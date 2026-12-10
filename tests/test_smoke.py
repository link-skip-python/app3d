"""Smoke and fire (sim/smoke.py on core.GasSim) and the smoke.* operators."""

import struct

import pytest

from easy3d.core import operators
from easy3d.sim import smoke

pytestmark = pytest.mark.skipif(not smoke.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, frames=24):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, frames
    call("scene.frame_set", frame=1)


def _emitter(ctx, kind="SMOKE", resolution=24):
    call("object.add", kind="CUBE")
    src = ctx.scene.active
    call("object.transform_set", location=[0, 0, 0.3], scale=[0.15, 0.15, 0.1])
    res = call("smoke.quick", kind=kind, resolution=resolution)
    dom = next(o for o in ctx.scene.objects if o.name == res["domain"])
    return src, dom, res


def _values(grid):
    return struct.unpack(f"{len(grid['values']) // 4}f", grid["values"])


def _above(grid, z):
    """Fraction of the smoke above height z."""
    vals = _values(grid)
    t, nx, ny = grid["index_to_world"], grid["nx"], grid["ny"]
    total = sum(vals)
    up = sum(v for i, v in enumerate(vals) if t[11] + (i // (nx * ny)) * t[10] > z)
    return up / total if total else 0.0


def test_quick_smoke_rises_and_caches(ctx):
    _scene(ctx)
    src, dom, res = _emitter(ctx)
    assert dom.props["display"] == "BOUNDS"
    lo, hi = res["bounds"]
    assert lo[2] < 0.2 and hi[2] > 1.0                                 # room above the emitter
    call("scene.frame_set", frame=12)
    early = call("smoke.stats")
    call("scene.frame_set", frame=24)
    late = call("smoke.stats")
    assert late["density"]["total"] > early["density"]["total"] > 0
    assert late["density"]["mean_height"] > early["density"]["mean_height"]   # it climbs
    assert late["flame"]["max"] == 0.0
    gas = smoke.gas_object(ctx.scene, dom)
    assert gas.visible and gas.props["render_only"]
    node = next(n for n in gas.materials[0].node_tree.nodes if n.type.idname == "principled_volume")
    assert node.values["density_grid"].startswith("proc:gas:")
    assert "emission_grid" not in node.values
    c = smoke.cache_of(dom)
    assert set(c.cache) == set(range(1, 25))
    call("scene.frame_set", frame=6)                                    # scrubbing back reads the cache
    assert c.last == 24 and gas.location[2] == pytest.approx(c.cache[6][2]["index_to_world"][11])


def test_fire_burns_with_flame_and_emission(ctx):
    _scene(ctx, frames=16)
    _, dom, _ = _emitter(ctx, kind="FIRE")
    call("scene.frame_set", frame=16)
    stats = call("smoke.stats")
    assert stats["flame"]["max"] > 0.2 and stats["density"]["total"] > 0   # soot from burning
    gas = smoke.gas_object(ctx.scene, dom)
    node = next(n for n in gas.materials[0].node_tree.nodes if n.type.idname == "principled_volume")
    assert node.values["emission_grid"].startswith("proc:gas:") and node.values["Emission Strength"] > 0


def test_edits_resimulate_and_obstacles_block(ctx):
    _scene(ctx, frames=40)
    src, dom, _ = _emitter(ctx)
    call("scene.frame_set", frame=40)
    c = smoke.cache_of(dom)
    free = _above(c.grid(40), 0.64)
    call("object.add", kind="CUBE")
    assert ctx.scene.active.name.startswith("Cube")
    call("object.transform_set", location=[0, 0, 0.58], scale=[0.4, 0.4, 0.03])
    call("smoke.obstacle_add")
    call("scene.frame_set", frame=1)
    call("scene.frame_set", frame=40)                                   # a new obstacle: simulated again
    blocked = _above(c.grid(40), 0.64)
    assert free > 0.05 and blocked < 0.5 * free                                         # much less gets over the lid
    g = c.grid(40)
    vals = _values(g)
    t = g["index_to_world"]
    k = int(round((0.58 - t[11]) / t[10]))
    nx, ny = g["nx"], g["ny"]
    assert vals[(k * ny + ny // 2) * nx + nx // 2] == 0.0                # nothing inside the lid


def test_switching_off_hides_the_gas(ctx):
    _scene(ctx, frames=8)
    _, dom, _ = _emitter(ctx)
    call("scene.frame_set", frame=8)
    gas = smoke.gas_object(ctx.scene, dom)
    assert gas.visible
    dom.simulations["fluid_domain"].settings["domain_type"] = "Liquid"
    call("scene.frame_set", frame=4)
    assert not gas.visible
    with pytest.raises(Exception):
        call("smoke.emitter_add", kind="PLASMA")


def test_export_vdb_reads_back(ctx, tmp_path):
    from easy3d.render import volumes
    _scene(ctx, frames=6)
    _, dom, _ = _emitter(ctx, kind="FIRE")
    out = call("smoke.export_vdb", filepath=str(tmp_path / "fire_####"), frame_start=3, frame_end=6)
    assert out["files"] == 4 and out["last"].endswith("fire_0006.vdb")
    names = [g["name"] for g in volumes.grids(out["last"])]
    assert names == ["density", "flame"]
    back = volumes.read(out["last"] + "#density")
    c = smoke.cache_of(dom)
    assert sum(_values(back)) == pytest.approx(sum(v for v in _values(c.grid(6)) if v > 1e-4), rel=1e-4)
    with pytest.raises(Exception):
        call("smoke.export_vdb", filepath=str(tmp_path / "fire_####"), frame_start=3, frame_end=6)
    call("smoke.export_vdb", filepath=str(tmp_path / "fire_####"), frame_start=3, frame_end=6, overwrite=True)
