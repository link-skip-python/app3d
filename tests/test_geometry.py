"""Booleans (Manifold) and UV unwrapping (xatlas) through the native core."""

import math

import pytest

from easy3d.core import editmesh as em
from easy3d.core import geometry, operators, uvs

pytestmark = pytest.mark.skipif(not geometry.available(), reason="native core missing")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def test_cube_minus_cylinder(ctx):
    cube = call("object.add", kind="CUBE")
    cyl = call("object.add", kind="CYLINDER")
    call("object.transform_set", name=cyl.name, scale=[0.5, 0.5, 2])
    out = call("object.boolean", object=cube.name, cutter=cyl.name)
    m = cube.data
    assert em.manifold_report(m) == {"boundary": 0, "non_manifold": 0, "inconsistent": 0}
    hole = math.pi * 0.25 * 2 * 24 / (2 * math.pi) * math.sin(2 * math.pi / 24)   # 24-gon area x 2 m
    assert em.volume(m) == pytest.approx(8 - hole, rel=1e-4)
    assert not cyl.visible and out["faces"] < 120             # faces with a hole stay triangles
    assert sum(1 for f in m.faces if len(f) == 4) >= 4        # untouched sides stay quads
    assert uvs.valid(m)


def test_union_and_intersect_with_transforms(ctx):
    a = call("object.add", kind="CUBE")
    b = call("object.add", kind="CUBE")
    call("object.transform_set", name=b.name, location=[1, 1, 1], rotation=[0, 0, 0], scale=[1, 1, -1])
    call("object.boolean", object=a.name, cutter=b.name, operation="UNION", hide_cutter=False)
    # cubes rest on the floor (z 0..2): the overlap is 1 x 1 x 2
    assert em.volume(a.data) == pytest.approx(14)             # a mirrored cutter still works
    call("object.add", kind="CUBE")
    c = ctx.scene.active
    call("object.transform_set", name=c.name, location=[3, 3, 3])
    with pytest.raises(ValueError):
        call("object.boolean", object=c.name, cutter=c.name)
    call("object.boolean", object=c.name, cutter=b.name, operation="INTERSECT")
    assert len(c.data.faces) == 0                             # no overlap: nothing left


def test_open_mesh_is_refused(ctx):
    plane = call("object.add", kind="PLANE")
    cube = call("object.add", kind="CUBE")
    with pytest.raises(ValueError, match="closed"):
        call("object.boolean", object=plane.name, cutter=cube.name)


def test_unwrap(ctx):
    obj = call("object.add", kind="MONKEY")
    call("uv.unwrap", object=obj.name)
    m = obj.data
    assert uvs.valid(m)
    flat = [x for c in m.uvs for uv in c for x in uv]
    assert min(flat) >= 0 and max(flat) <= 1
    # no face flattens to nothing
    zero = 0
    for c in m.uvs:
        area = sum(c[i][0] * c[(i + 1) % len(c)][1] - c[(i + 1) % len(c)][0] * c[i][1] for i in range(len(c)))
        zero += abs(area) < 1e-9
    assert zero <= len(m.faces) // 100
