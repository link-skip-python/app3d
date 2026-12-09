"""Sculpting through the native SculptMesh: strokes, symmetry, grab, mask, undo, the operators."""

import pytest

from easy3d.core import editmesh as em
from easy3d.core import operators, sculpt

pytestmark = pytest.mark.skipif(not sculpt.available(), reason="native core missing")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def dense_plane(ctx, cuts=31):
    plane = call("object.add", kind="PLANE")
    em.subdivide(plane.data, faces=[0], cuts=cuts)
    plane.data.touch()
    return plane


def top(mesh):
    return max(v.z for v in mesh.verts)


def test_draw_stroke_raises_a_ridge_with_symmetry(ctx):
    plane = dense_plane(ctx)
    z = plane.location.z
    out = call("sculpt.stroke", object=plane.name, brush="DRAW",
               points=[[0.3, -0.6, z], [0.3, 0.6, z]], radius=0.2, strength=1.0)
    m = plane.data
    assert out["dabs_moved_vertices"] > 0 and top(m) > 0.02
    # X symmetry (on by default): a matching ridge at x = -0.3
    right = max(v.z for v in m.verts if abs(v.x - 0.3) < 0.04 and abs(v.y) < 0.4)
    left = max(v.z for v in m.verts if abs(v.x + 0.3) < 0.04 and abs(v.y) < 0.4)
    assert left == pytest.approx(right, rel=0.02)          # triangle diagonals are not mirrored
    assert max(v.z for v in m.verts if abs(v.x) < 0.05) < right * 0.5   # nothing in between
    call("ed.undo")
    assert top(plane.data) == pytest.approx(0)


def test_invert_and_smooth(ctx):
    plane = dense_plane(ctx)
    m = plane.data
    sculpt.stroke(m, "DRAW", [(0, 0, 0)] * 1, 0.3, 1.0, invert=True)
    assert min(v.z for v in m.verts) < -0.03
    low = min(v.z for v in m.verts)
    for _ in range(6):
        sculpt.stroke(m, "SMOOTH", [(0, 0, low)], 0.5, 1.0)
    assert min(v.z for v in m.verts) > low * 0.8


def test_grab_and_snake_hook_pull_geometry(ctx):
    plane = dense_plane(ctx)
    m = plane.data
    sculpt.stroke(m, "GRAB", [(0, 0, 0), (0, 0, 0.3), (0, 0, 0.5)], 0.3, symmetry=())
    assert top(m) == pytest.approx(0.5, abs=1e-3)
    plane2 = dense_plane(ctx)
    m2 = plane2.data
    sculpt.stroke(m2, "SNAKE_HOOK", [(0.5, 0.5, 0), (0.5, 0.5, 0.2), (0.5, 0.5, 0.4)], 0.15, 1.0, symmetry=())
    assert top(m2) > 0.25


def test_mask_freezes_and_clears(ctx):
    plane = dense_plane(ctx)
    m = plane.data
    sculpt.stroke(m, "MASK", [(0, 0, 0)], 0.4, 1.0)
    for _ in range(3):
        sculpt.stroke(m, "MASK", [(0, 0, 0)], 0.4, 1.0)
    assert max(sculpt.mask(m)) == pytest.approx(1.0)
    sculpt.stroke(m, "DRAW", [(0, 0, 0)], 0.2, 1.0)
    assert top(m) == pytest.approx(0)
    call("sculpt.mask_clear", object=plane.name)
    sculpt.stroke(m, "DRAW", [(0, 0, 0)], 0.2, 1.0)
    assert top(m) > 0.01


def test_session_follows_outside_edits(ctx):
    plane = dense_plane(ctx)
    m = plane.data
    sculpt.stroke(m, "DRAW", [(0, 0, 0)], 0.3, 1.0, symmetry=())
    for v in m.verts:
        v.z += 1.0
    m.touch()                                   # an edit elsewhere: the session must resync
    hit = sculpt.raycast(m, (0.9, 0.9, 5), (0, 0, -1))
    assert hit["position"][2] == pytest.approx(1.0)


def test_raycast_operator_world_space(ctx):
    cube = call("object.add", kind="CUBE")
    call("object.transform_set", name=cube.name, location=[3, 0, 1], scale=[2, 2, 2])
    hit = call("sculpt.raycast", object=cube.name, origin=[3, 0, 10], direction=[0, 0, -1])
    assert hit["position"][2] == pytest.approx(3.0)
    assert hit["normal"] == pytest.approx([0, 0, 1])
    assert call("sculpt.raycast", object=cube.name, origin=[30, 0, 10], direction=[0, 0, -1]) is None


def test_voxel_remesh_then_sculpt(ctx):
    cube = call("object.add", kind="CUBE")
    out = call("sculpt.remesh", object=cube.name, voxel_size=0.1)
    m = cube.data
    assert out["faces"] > 2000 and all(len(f) == 3 for f in m.faces)
    assert em.volume(m) == pytest.approx(8, rel=0.03)
    assert em.manifold_report(m) == {"boundary": 0, "non_manifold": 0, "inconsistent": 0}
    z0 = max(v.z for v in m.verts)
    call("sculpt.stroke", object=cube.name, brush="DRAW", points=[[0, 0, cube.location.z + 1]], radius=0.4,
         strength=1.0)
    assert max(v.z for v in m.verts) > z0 + 0.02
    call("ed.undo")
    call("ed.undo")
    assert len(cube.data.faces) == 6
    plane = call("object.add", kind="PLANE")
    with pytest.raises(RuntimeError):
        call("sculpt.remesh", object=plane.name)
