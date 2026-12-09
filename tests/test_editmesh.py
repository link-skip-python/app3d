"""Edit Mode operations (core/editmesh.py): topology, orientation, volume, UVs and selection."""

import pytest

from easy3d.core import editmesh as em
from easy3d.core import primitives, uvs
from easy3d.core.mathutils import Vec3


def cube():
    m = primitives.make_cube(2.0)
    assert em.manifold_report(m) == {"boundary": 0, "non_manifold": 0, "inconsistent": 0}
    return m


def closed(m):
    return em.manifold_report(m) == {"boundary": 0, "non_manifold": 0, "inconsistent": 0}


def top_face(m):
    return max(range(len(m.faces)), key=lambda i: em.face_center(m.verts, m.faces[i]).z)


def euler(m):
    return len(m.verts) - len({em.edge_key(a, b) for f in m.faces for a, b in em.face_edges(f)}) + len(m.faces)


def test_extrude_top_face():
    m = cube()
    em.select(m, faces=[top_face(m)])
    em.extrude_region(m, distance=1.0)
    assert closed(m) and len(m.faces) == 10 and len(m.verts) == 12
    assert em.volume(m) == pytest.approx(8 + 4)
    top = em.selected_faces(m)
    assert len(top) == 1 and em.face_center(m.verts, m.faces[top[0]]).z == pytest.approx(2.0)
    assert uvs.valid(m)


def test_extrude_region_of_two_faces_and_individual():
    m = cube()
    t = top_face(m)
    side = next(i for i, f in enumerate(m.faces) if em.face_center(m.verts, f).x > 0.9)
    em.select(m, faces=[t, side])
    em.extrude_region(m, offset=(0.5, 0, 0.5))
    assert closed(m) and euler(m) == 2
    m = cube()
    em.select(m, faces=[t, side])
    em.extrude_individual(m, distance=0.5)
    assert closed(m) and euler(m) == 2
    assert em.volume(m) == pytest.approx(8 + 2 + 2)


def test_extrude_open_plane_edges():
    m = primitives.make_plane(2.0)
    em.select(m, verts=range(4))
    m.selected_faces = set()
    em.extrude_region(m, faces=[0], distance=1)     # a plane extrudes into an open box (no bottom)
    assert em.manifold_report(m)["boundary"] == 4 and len(m.faces) == 5
    m = primitives.make_plane(2.0)
    a, b = m.faces[0][0], m.faces[0][1]
    em.extrude_edges(m, edges=[(a, b)], offset=(0, 0, 1))
    assert len(m.faces) == 2 and em.manifold_report(m)["inconsistent"] == 0


def test_inset_region_and_individual():
    m = cube()
    em.select(m, faces=[top_face(m)])
    em.inset(m, thickness=0.25)
    assert closed(m) and len(m.faces) == 6 + 4
    inner = m.faces[em.selected_faces(m)[0]]
    xs = sorted(m.verts[v].x for v in inner)
    assert xs[0] == pytest.approx(-0.75) and xs[-1] == pytest.approx(0.75)
    assert em.volume(m) == pytest.approx(8)
    em.inset(m, thickness=0.1, depth=-0.3)              # a recess
    assert closed(m) and em.volume(m) < 8
    m = cube()
    em.select(m, faces=range(6))
    em.inset(m, thickness=0.2, individual=True)
    assert closed(m) and len(m.faces) == 6 * 5 and uvs.valid(m)


def test_subdivide_cube():
    m = cube()
    em.select(m, faces=range(6))
    em.subdivide(m, cuts=2)
    assert closed(m) and len(m.faces) == 6 * 9 and len(m.verts) == 56
    assert em.volume(m) == pytest.approx(8)
    assert uvs.valid(m)
    m = cube()
    em.select(m, faces=[top_face(m)])
    em.subdivide(m, cuts=1)                              # neighbours get the edge midpoints
    assert closed(m) and len(m.faces) == 9
    tri = em._set(primitives.make_plane(), [Vec3(0, 0, 0), Vec3(1, 0, 0), Vec3(0, 1, 0)], [(0, 1, 2)], None)
    em.subdivide(tri, faces=[0], cuts=2)
    assert len(tri.faces) == 9


def test_merge_and_weld():
    m = cube()
    em.select(m, faces=[top_face(m)])
    em.merge(m, at="CENTER")                             # top face collapses into a point: a pyramid
    assert closed(m) and len(m.verts) == 5 and len(m.faces) == 5
    assert em.volume(m) == pytest.approx(4 * 2 / 3)      # base 4, height 2 (apex at the top's centre)
    m = cube()
    m.verts.append(m.verts[0].copy())
    em.merge_by_distance(m, only_selected=False)
    assert len(m.verts) == 8


def test_delete_and_fill_close_the_hole():
    m = cube()
    t = top_face(m)
    em.select(m, faces=[t])
    em.delete(m, "ONLY_FACES")
    assert em.manifold_report(m)["boundary"] == 4
    em.select(m, verts=range(len(m.verts)))
    m.selected_faces = set()
    em.fill(m)
    assert closed(m) and em.volume(m) == pytest.approx(8)
    em.select(m, verts=[0])
    em.delete(m, "VERT")
    assert len(m.verts) == 7 and len(m.faces) == 3


def test_loopcut_ring_around_cube():
    m = cube()
    f = m.faces[top_face(m)]
    edge = (f[0], f[1])
    ring, closed_ring = em.edge_ring(m, edge)
    assert closed_ring and len(ring) == 4
    em.loopcut(m, edge, cuts=2)
    assert closed(m) and len(m.faces) == 6 + 4 * 2 and len(m.verts) == 16
    assert len(m.selected_verts) == 8 and em.volume(m) == pytest.approx(8)
    assert uvs.valid(m)


def test_loopcut_open_grid_and_factor():
    m = primitives.make_grid(2, 1, 2.0)
    f = m.faces[0]
    em.loopcut(m, (f[0], f[3]) if em.edge_key(f[0], f[3]) in em.edge_faces(m.faces) else (f[0], f[1]),
               cuts=1, factor=0.25)
    assert em.manifold_report(m)["inconsistent"] == 0 and len(m.faces) == 2 * len(primitives.make_grid(2, 1, 2.0).faces)


def test_bisect_and_fill_halves_volume():
    m = primitives.make_uv_sphere(16, 8, 1.0)
    em.bisect(m, (0, 0, 0.2), (0, 0, 1), clear_outer=True, fill_cut=True)
    assert closed(m)
    assert all(v.z <= 0.2 + 1e-6 for v in m.verts)
    m = cube()
    em.bisect(m, (0, 0, 0), (1, 1, 0))
    assert closed(m) and em.volume(m) == pytest.approx(8)


def test_knife_stays_within_its_line():
    m = primitives.make_grid(4, 4, 4.0)
    before = len(m.faces)
    em.knife(m, [(-2.5, 0.1, 0), (0.1, 0.1, 0)], view_dir=(0, 0, -1))
    assert len(m.faces) > before
    cut = [m.verts[v] for v in m.selected_verts]
    assert cut and all(p.x <= 0.1 + 1e-6 for p in cut) and all(abs(p.y - 0.1) < 1e-6 for p in cut)


@pytest.mark.parametrize("segments", [1, 3])
def test_bevel_one_cube_edge(segments):
    m = cube()
    f = m.faces[top_face(m)]
    em.bevel(m, edges=[(f[0], f[1])], offset=0.2, segments=segments)
    assert closed(m), em.manifold_report(m)
    assert euler(m) == 2
    chamfer = 8 - 0.2 * 0.2 / 2 * 2                      # a right-triangle prism cut off
    if segments == 1:
        assert em.volume(m) == pytest.approx(chamfer)
    else:                                                 # rounded: less removed, at most a quarter disc
        assert chamfer < em.volume(m) < 8 - (1 - 3.14159 / 4) * 0.04 + 1e-3


@pytest.mark.parametrize("segments", [1, 2])
def test_bevel_all_cube_edges(segments):
    m = cube()
    em.select(m, verts=range(8))
    m.selected_faces = set()
    em.bevel(m, offset=0.2, segments=segments)
    assert closed(m), em.manifold_report(m)
    assert euler(m) == 2
    assert len([f for f in m.faces if len(f) == 3]) >= 8 if segments == 1 else True
    assert 7.0 < em.volume(m) < 8


def test_recalc_and_flip_normals():
    m = cube()
    em.flip_normals(m, faces=[0, 2])
    assert em.manifold_report(m)["inconsistent"] > 0
    em.recalc_normals(m)
    assert closed(m) and em.volume(m) == pytest.approx(8)
    em.recalc_normals(m, inside=True)
    assert em.volume(m) == pytest.approx(-8)


def test_split_off():
    m = cube()
    em.select(m, faces=[top_face(m)])
    part = em.split_off(m)
    assert len(part.faces) == 1 and len(part.verts) == 4
    assert len(m.faces) == 5 and len(m.verts) == 8


# -- operators -----------------------------------------------------------------------------------
def call(op, **kw):
    from easy3d.core import operators
    return operators.call(op, raise_errors=True, **kw)


def test_operators_model_a_shape_and_undo(ctx):
    cube_obj = call("object.add", kind="CUBE")
    call("object.mode_set", mode="EDIT")
    call("mesh.select_by_normal", direction=[0, 0, 1])
    out = call("mesh.extrude", distance=0.5)
    assert out["faces"] == 10
    call("mesh.inset", thickness=0.2)
    call("mesh.extrude", distance=-0.3)
    info = call("mesh.info")
    assert info["boundary"] == 0 and info["inconsistent"] == 0
    assert info["volume"] < 12
    faces_before_bevel = info["faces"]
    call("mesh.select_all", action="SELECT")
    call("ed.undo")                                   # selection is part of the undo step
    assert len(em.selected_faces(cube_obj.data)) == 1
    call("ed.undo")                                   # the second extrude
    call("ed.undo")                                   # the inset
    assert len(cube_obj.data.faces) == 10
    call("ed.redo")
    call("ed.redo")
    assert len(cube_obj.data.faces) == faces_before_bevel


def test_operator_errors_and_loopcut_default_edge(ctx):
    call("object.add", kind="CUBE")
    with pytest.raises(ValueError):
        call("mesh.extrude")                           # nothing selected
    with pytest.raises(ValueError):
        call("mesh.select", verts=[99])
    m = ctx.scene.active.data
    a, b = m.faces[0][0], m.faces[0][1]
    call("mesh.select", verts=[a, b])
    call("mesh.loopcut", cuts=1)
    assert len(m.faces) == 10
    call("mesh.select_all", action="SELECT")
    call("mesh.merge", at="BY_DISTANCE", threshold=0.01)
    assert len(m.verts) == 12


def test_separate_and_cursor_merge(ctx):
    cube_obj = call("object.add", kind="CUBE")
    call("object.transform_set", location=[5, 0, 0])
    call("mesh.select_by_normal", direction=[0, 0, 1])
    out = call("mesh.separate")
    assert out["faces"] == 5 and out["new_object"] in [o.name for o in ctx.scene.objects]
    ctx.scene.cursor = Vec3(5, 0, 3)
    m = cube_obj.data
    rim = [i for i, v in enumerate(m.verts) if v.z > 0.5]   # the open top's rim
    call("mesh.select", verts=rim)
    call("mesh.merge", at="CURSOR")
    assert len(m.verts) == 5
    assert any(tuple(v) == pytest.approx((0, 0, 3)) for v in m.verts)   # the cursor, in object space
