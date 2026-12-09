"""The modifier stack: evaluation, operators, apply, undo and the renderers' use of the result."""

import pytest

from easy3d.core import editmesh as em
from easy3d.core import geometry, modifiers, operators, uvs


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def closed(m):
    return em.manifold_report(m) == {"boundary": 0, "non_manifold": 0, "inconsistent": 0}


def bbox(m):
    xs = [v.x for v in m.verts]
    ys = [v.y for v in m.verts]
    zs = [v.z for v in m.verts]
    return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))


def test_subsurf_rounds_a_cube(ctx):
    cube = call("object.add", kind="CUBE")
    out = call("object.modifier_add", type="SUBSURF", settings={"levels": 2})
    assert out["evaluated_faces"] == 96 and len(cube.data.faces) == 6      # the mesh itself is untouched
    ev = modifiers.evaluated(cube)
    assert closed(ev) and uvs.valid(ev)
    assert 2.6 < em.volume(ev) < 3.2                     # Catmull-Clark pulls a cube well inside itself
    call("object.modifier_set", settings={"levels": 3})
    assert len(modifiers.evaluated(cube).faces) == 384
    assert modifiers.evaluated(cube) is ev                                 # one mesh, updated in place
    call("object.modifier_set", settings={"render_levels": 1})
    assert len(modifiers.evaluated(cube, render=True).faces) == 24


def test_mirror_array_and_stack_order(ctx):
    cube = call("object.add", kind="CUBE")
    for v in cube.data.verts:
        v.x += 1.5
    cube.data.touch()
    call("object.modifier_add", type="MIRROR")
    ev = modifiers.evaluated(cube)
    assert len(ev.verts) == 16 and len(ev.faces) == 12 and closed(ev)
    assert bbox(ev)[0][0] == pytest.approx(-2.5)
    call("object.modifier_add", type="ARRAY", settings={"count": 3, "relative_offset": [0, 1, 0]})
    ev = modifiers.evaluated(cube)
    assert len(ev.faces) == 36
    assert bbox(ev)[1][1] - bbox(ev)[0][1] == pytest.approx(6)
    call("object.modifier_move", modifier="Array", direction="UP")
    assert [m["type"] for m in cube.modifiers] == ["ARRAY", "MIRROR"]
    assert len(modifiers.evaluated(cube).faces) == 36
    call("object.modifier_set", modifier=0, settings={"show_viewport": False})
    assert len(modifiers.evaluated(cube).faces) == 12
    assert len(modifiers.evaluated(cube, render=True).faces) == 36       # still rendered


def test_solidify_closes_a_plane(ctx):
    plane = call("object.add", kind="PLANE")
    call("object.modifier_add", type="SOLIDIFY", settings={"thickness": 0.1})
    ev = modifiers.evaluated(plane)
    assert closed(ev)
    assert em.volume(ev) == pytest.approx(0.4, rel=1e-3)     # 2 x 2 plane, outward normals
    lo, hi = bbox(ev)
    assert hi[2] - lo[2] == pytest.approx(0.1, rel=1e-3)


@pytest.mark.skipif(not geometry.available(), reason="native core missing")
def test_boolean_modifier_follows_the_cutter(ctx):
    cube = call("object.add", kind="CUBE")
    cyl = call("object.add", kind="CYLINDER")
    call("object.transform_set", name=cyl.name, scale=[0.5, 0.5, 2])
    call("object.modifier_add", object=cube.name, type="BOOLEAN", settings={"object": cyl.name})
    cut = em.volume(modifiers.evaluated(cube))
    assert cut < 7.5
    call("object.transform_set", name=cyl.name, location=[5, 0, 0])
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(8)
    call("object.transform_set", name=cyl.name, location=[0, 0, 0])
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(cut)
    call("object.modifier_set", object=cube.name, settings={"operation": "INTERSECT"})
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(8 - cut)


def test_apply_bakes_and_undo_restores(ctx):
    cube = call("object.add", kind="CUBE")
    call("object.modifier_add", type="SUBSURF", settings={"levels": 1})
    call("object.modifier_add", type="DISPLACE", settings={"strength": 0.1})
    shape = [v.copy() for v in modifiers.evaluated(cube).verts]
    call("object.modifier_apply", modifier=0)
    assert len(cube.data.faces) == 24 and [m["type"] for m in cube.modifiers] == ["DISPLACE"]
    assert [c for v in modifiers.evaluated(cube).verts for c in v] == pytest.approx([c for v in shape for c in v])
    call("ed.undo")
    assert len(cube.data.faces) == 6 and len(cube.modifiers) == 2
    call("object.modifier_remove", modifier="Displace")
    call("object.modifier_remove")
    assert cube.modifiers == [] and modifiers.evaluated(cube) is cube.data
    call("ed.undo")
    assert len(cube.modifiers) == 1
    with pytest.raises(ValueError):
        call("object.modifier_add", type="SUBSURF", settings={"bogus": 1})


def test_weld_smooth_triangulate_bevel(ctx):
    cube = call("object.add", kind="CUBE")
    call("object.modifier_add", type="TRIANGULATE")
    assert len(modifiers.evaluated(cube).faces) == 12
    call("object.modifier_remove")
    call("object.modifier_add", type="BEVEL", settings={"width": 0.1, "segments": 1})
    ev = modifiers.evaluated(cube)
    assert closed(ev) and len(ev.faces) == 26
    call("object.modifier_add", type="SMOOTH", settings={"iterations": 3})
    assert closed(modifiers.evaluated(cube))
    call("object.modifier_add", type="WELD", settings={"distance": 10.0})   # everything collapses
    assert len(modifiers.evaluated(cube).verts) < 8


def test_renderers_and_exporters_see_the_stack(ctx, tmp_path):
    from easy3d.io import obj_io
    cube = call("object.add", kind="CUBE")
    call("object.modifier_add", type="SUBSURF", settings={"levels": 1, "render_levels": 2})
    assert len(modifiers.evaluated(cube, ctx.scene, render=True).faces) == 96
    path = tmp_path / "out.obj"
    obj_io.save(str(path), [cube])
    assert sum(1 for line in path.read_text().splitlines() if line.startswith("f ")) == 96
    assert len(cube.data.faces) == 6
