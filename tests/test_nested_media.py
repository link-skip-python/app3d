"""Nested media in the path tracer: a medium stack with priorities (overlapping volumes, glass in water)."""

import math

import pytest

from easy3d.core import operators
from easy3d.core.mathutils import Mat4, Vec3
from easy3d.materials import compiler
from easy3d.render import pathtracer

@pytest.fixture(autouse=True)
def _path_tracing(ctx):
    """These tests check the full path tracer (many bounces), not the default Ray Tracing engine."""
    ctx.scene.render.engine = "PATHTRACER"


rt = pytest.mark.skipif(not pathtracer.available(), reason="no GPU with hardware ray tracing")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _clear(ctx):
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)


def _lin(b):
    c = b / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _mean(res):
    px = res.rgba
    return sum(_lin(px[i]) for i in range(0, len(px), 4)) / (len(px) // 4)


def _box(name, scale, density, priority):
    obj = call("object.add", kind="CUBE")
    call("object.transform_set", name=obj.name, location=[0, 0, 0], scale=scale)
    call("material.set_volume", object=obj.name, density=density, color=[0, 0, 0], surface=False)
    if priority:
        call("material.set_surface", object=obj.name, nested_priority=priority)
    obj.name = name
    return obj


def _render(ctx, w=32, fov=4.0, samples=64):
    r = ctx.scene.render
    r.view_transform, r.samples, r.use_denoising, r.use_adaptive = "Standard", samples, False, False
    view = Mat4.look_at(Vec3(0, -8, 0), Vec3(0, 0, 0), Vec3(0, 0, 1))
    return pathtracer.PathTracerEngine().render(ctx.scene, view, Mat4.perspective(fov, 1.0, 0.1, 100), w, w)


def test_priority_rides_in_the_volume_block(ctx):
    obj = call("object.add", kind="CUBE")
    call("material.set_surface", object=obj.name, transmission=1.0, nested_priority=3)
    c = compiler.compile_material(obj.material())
    assert c.volume is not None and c.volume[22] == 3.0 and c.volume[7] == 0.0   # no volume, just a priority
    call("material.set_surface", object=obj.name, nested_priority=0)
    assert compiler.compile_material(obj.material()).volume is None
    assert obj.material().to_dict()["nested_priority"] == 0


@rt
@pytest.mark.parametrize("inner, outer, expected", [
    (2, 1, 0.3 * 3 + 1.0 * 1),   # the inner box wins where they overlap: 3 m of outer, 1 m of inner
    (0, 0, 0.3 * 3 + 1.0 * 1),   # no priorities: the latest entered wins
    (1, 2, 0.3 * 4),             # the outer box wins: the inner one is not there
])
def test_overlapping_volumes_follow_priority(ctx, inner, outer, expected):
    """A 4 m absorbing box (0.3 / m) holding a 1 m one (1.0 / m), looked through along y. Before the
    medium stack, leaving the inner box went back to vacuum (optical depth 0.3 * 1.5 + 1 = 1.45)."""
    _clear(ctx)
    ctx.scene.world.color = (1.0, 1.0, 1.0)
    empty = _mean(_render(ctx))
    _box("Outer", [1.0, 2.0, 1.0], 0.3, outer)
    _box("Inner", [0.5, 0.5, 0.5], 1.0, inner)
    t = _mean(_render(ctx)) / empty
    assert t == pytest.approx(math.exp(-expected), rel=0.04)


@rt
def test_glass_in_index_matched_water_disappears(ctx):
    """A glass ball of IOR 1.33 inside water of IOR 1.33 (water priority 1, glass 2) does not bend
    light; at IOR 1.6 it does. The checker behind is compared with the water-only image."""
    _clear(ctx)
    ctx.scene.world.color = (0, 0, 0)
    back = call("object.add", kind="PLANE")
    call("object.transform_set", name=back.name, location=[0, 3, 0], rotation=[90, 0, 0], scale=[3, 3, 3])
    nid = call("material.node_add", object=back.name, node="checker_texture",
               values={"Scale": 6.0, "Color1": [1, 1, 1], "Color2": [0, 0, 0]})
    mat = back.material()
    out = next(n for n in mat.node_tree.nodes if n.type.idname == "material_output")
    em = call("material.node_add", object=back.name, node="emission", values={"Strength": 1.0})
    call("material.node_link", object=back.name, from_node=nid, from_socket="Color", to_node=em, to_socket="Color")
    call("material.node_link", object=back.name, from_node=em, from_socket=0, to_node=out.id, to_socket="Surface")
    water = call("object.add", kind="CUBE")
    call("object.transform_set", name=water.name, location=[0, 0, 0], scale=[1.2, 1.2, 1.2])
    call("material.new", object=water.name, name="Water")
    call("material.set_surface", object=water.name, base_color=[1, 1, 1], transmission=1.0, roughness=0.0,
         ior=1.33, nested_priority=1)

    def image():
        res = _render(ctx, w=48, fov=30.0, samples=96)
        return [_lin(res.rgba[i]) for i in range(0, len(res.rgba), 4)]

    def diff(a, b):
        return sum(abs(x - y) for x, y in zip(a, b)) / len(a)

    reference = image()
    ball = call("object.add", kind="UV_SPHERE")
    call("object.transform_set", name=ball.name, location=[0, 0, 0], scale=[0.6, 0.6, 0.6])
    call("material.new", object=ball.name, name="Glass")
    call("material.set_surface", object=ball.name, base_color=[1, 1, 1], transmission=1.0, roughness=0.0,
         ior=1.33, nested_priority=2)
    matched = diff(image(), reference)
    call("material.set_surface", object=ball.name, ior=1.6)
    bent = diff(image(), reference)
    assert matched < bent * 0.35, (matched, bent)
