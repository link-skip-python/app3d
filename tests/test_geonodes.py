"""Geometry Nodes: fields, primitives, instancing, point scattering, the NODES modifier and operators."""

import math

import pytest

from easy3d.core import editmesh as em
from easy3d.core import geonodes, modifiers, operators


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def group(ctx, name="G"):
    call("node.group_new", name=name, empty=True)
    return ctx.scene.node_trees[name]


def add(tree, kind, **values):
    return call("node.add", tree=tree.name, node=kind, values=values or None)


def link(tree, a, sa, b, sb, **kw):
    call("node.link", tree=tree.name, from_node=a, from_socket=sa, to_node=b, to_socket=sb, **kw)


def run(ctx, tree, obj=None):
    mesh = obj.data if obj is not None else None
    from easy3d.core.scene import Mesh
    return geonodes.evaluate_tree(tree, mesh or Mesh(), obj, ctx.scene)


def test_default_group_is_pass_through(ctx):
    cube = call("object.add", kind="CUBE")
    call("object.modifier_add", type="NODES")          # the scene's default GEOMETRY tree
    ev = modifiers.evaluated(cube)
    assert len(ev.verts) == 8 and len(ev.faces) == 6
    assert em.volume(ev) == pytest.approx(8)


def test_set_position_with_fields(ctx):
    t = group(ctx)
    gi, go = add(t, "group_input"), add(t, "group_output")
    sp = add(t, "set_position")
    pos = add(t, "position")
    sep = add(t, "separate_xyz")
    comb = add(t, "combine_xyz")
    mul = add(t, "math", operation="MULTIPLY", **{"Value.1": 0.5})
    link(t, gi, "Geometry", sp, "Geometry")
    link(t, pos, "Position", sep, "Vector")
    link(t, sep, "X", mul, 0)
    link(t, mul, "Value", comb, "Z")
    link(t, comb, "Vector", sp, "Offset")
    link(t, sp, "Geometry", go, "Geometry")
    grid = call("object.add", kind="GRID")
    out = run(ctx, t, grid)
    for v, src in zip(out.verts, grid.data.verts):
        assert v.z == pytest.approx(src.z + src.x * 0.5)


def test_primitives_join_transform(ctx):
    t = group(ctx)
    go = add(t, "group_output")
    cube = add(t, "mesh_cube", Size=[2, 2, 2])
    sph = add(t, "mesh_uv_sphere", Segments=16, Rings=8, Radius=0.5)
    tf = add(t, "transform", Translation=[3, 0, 0], Scale=[2, 2, 2])
    join = add(t, "join_geometry")
    link(t, sph, "Mesh", tf, "Geometry")
    link(t, cube, "Mesh", join, 0)
    link(t, tf, "Geometry", join, "Geometry", to_index=1)
    link(t, join, "Geometry", go, "Geometry")
    out = run(ctx, t)
    assert len(out.faces) == 6 + 16 * 8
    assert max(v.x for v in out.verts) == pytest.approx(4.0)
    assert out.uvs is not None and len(out.uvs) == len(out.faces)


def test_instances_on_grid_points_with_random_scale(ctx):
    t = group(ctx)
    go = add(t, "group_output")
    grid = add(t, "mesh_grid", **{"Size X": 4, "Size Y": 4, "Vertices X": 5, "Vertices Y": 5})
    cube = add(t, "mesh_cube", Size=[0.2, 0.2, 0.2])
    inst = add(t, "instance_on_points")
    rnd = add(t, "random_value", Min=0.5, Max=1.5, Seed=3)
    link(t, grid, "Mesh", inst, "Points")
    link(t, cube, "Mesh", inst, "Instance")
    link(t, rnd, "Vector", inst, "Scale")
    link(t, inst, "Instances", go, "Geometry")
    out = run(ctx, t)
    assert len(out.faces) == 25 * 6
    vol = em.volume(out)
    assert 25 * 0.008 * 0.5 ** 3 < vol < 25 * 0.008 * 1.5 ** 3
    assert run(ctx, t).verts[5].x == out.verts[5].x            # deterministic


def test_distribute_points_density_and_alignment(ctx):
    t = group(ctx)
    gi, go = add(t, "group_input"), add(t, "group_output")
    dist = add(t, "distribute_points", Density=50, Seed=1)
    cone = add(t, "mesh_cone", Vertices=8, Radius=0.05, Depth=0.2)
    inst = add(t, "instance_on_points")
    link(t, gi, "Geometry", dist, "Mesh")
    link(t, dist, "Points", inst, "Points")
    link(t, cone, "Mesh", inst, "Instance")
    link(t, dist, "Rotation", inst, "Rotation")
    link(t, inst, "Instances", go, "Geometry")
    cube = call("object.add", kind="CUBE")                    # 24 m^2 -> about 1200 points
    out = run(ctx, t, cube)
    from easy3d.core.primitives import make_cone
    count = len(out.faces) / len(make_cone(8, 0.05, 0.2).faces)
    assert count == int(count) and 1000 < count < 1400
    # cones stand on the faces they grew from: every vertex stays near the cube's surface
    assert all(max(abs(v.x), abs(v.y), abs(v.z)) < 1.3 for v in out.verts)


def test_extrude_top_selection_and_delete(ctx):
    t = group(ctx)
    gi, go = add(t, "group_input"), add(t, "group_output")
    nrm = add(t, "normal")
    sep = add(t, "separate_xyz")
    cmp_ = add(t, "compare", operation="GREATER_THAN", B=0.5)
    ex = add(t, "extrude_mesh", **{"Offset Scale": 1.0})
    link(t, gi, "Geometry", ex, "Mesh")
    link(t, nrm, "Normal", sep, "Vector")
    link(t, sep, "Z", cmp_, "A")
    link(t, cmp_, "Result", ex, "Selection")
    link(t, ex, "Mesh", go, "Geometry")
    cube = call("object.add", kind="CUBE")
    out = run(ctx, t, cube)
    assert em.volume(out) == pytest.approx(12)
    assert em.manifold_report(out)["boundary"] == 0
    # now delete the extruded top: a box open at the top
    dl = add(t, "delete_geometry", domain="FACE")
    link(t, ex, "Mesh", dl, "Geometry")
    link(t, ex, "Top", dl, "Selection")
    link(t, dl, "Geometry", go, "Geometry")
    out = run(ctx, t, cube)
    assert len(out.faces) == 9 and em.manifold_report(out)["boundary"] == 4


def test_noise_displacement_and_bounding_box(ctx):
    t = group(ctx)
    gi, go = add(t, "group_input"), add(t, "group_output")
    sub = add(t, "subdivision_surface", Level=2)
    sp = add(t, "set_position")
    noise = add(t, "noise_texture", Scale=2.0)
    nrm = add(t, "normal")
    vm = add(t, "vector_math", operation="SCALE")
    link(t, gi, "Geometry", sub, "Mesh")
    link(t, sub, "Mesh", sp, "Geometry")
    link(t, nrm, "Normal", vm, 0)
    link(t, noise, "Fac", vm, "Scale")
    link(t, vm, "Vector", sp, "Offset")
    bb = add(t, "bounding_box")
    link(t, sp, "Geometry", bb, "Geometry")
    link(t, bb, "Bounding Box", go, "Geometry")
    cube = call("object.add", kind="CUBE")
    out = run(ctx, t, cube)
    assert len(out.faces) == 6 and em.volume(out) > 0
    link(t, sp, "Geometry", go, "Geometry")
    out = run(ctx, t, cube)
    assert len(out.faces) == 96


def test_modifier_follows_tree_edits_and_undo(ctx):
    call("node.group_new", name="Scatter")
    t = ctx.scene.node_trees["Scatter"]
    cube = call("object.add", kind="CUBE")
    call("object.modifier_add", type="NODES", settings={"group": "Scatter"})
    assert len(modifiers.evaluated(cube).faces) == 6
    gi = next(n.id for n in t.nodes if n.type.idname == "group_input")
    go = next(n.id for n in t.nodes if n.type.idname == "group_output")
    tf = call("node.add", tree="Scatter", node="transform", values={"Scale": [1, 1, 3]})
    call("node.link", tree="Scatter", from_node=gi, from_socket=0, to_node=tf, to_socket="Geometry")
    call("node.link", tree="Scatter", from_node=tf, from_socket=0, to_node=go, to_socket="Geometry")
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(24)
    call("node.set", tree="Scatter", node=tf, values={"Scale": [1, 1, 2]})
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(16)
    call("ed.undo")
    assert em.volume(modifiers.evaluated(cube)) == pytest.approx(24)
    res = call("node.evaluate", tree="Scatter", object=cube.name)
    assert res["max"][2] == pytest.approx(3)
    with pytest.raises(ValueError):
        call("node.add", tree="Scatter", node="no_such_node")


def test_object_info_relative(ctx):
    target = call("object.add", kind="CUBE")
    other = call("object.add", kind="UV_SPHERE")
    call("object.transform_set", name=other.name, location=[5, 0, 0])
    call("node.group_new", name="Copy")
    t = ctx.scene.node_trees["Copy"]
    go = next(n.id for n in t.nodes if n.type.idname == "group_output")
    oi = call("node.add", tree="Copy", node="object_info", values={"object": other.name, "transform_space": "RELATIVE"})
    call("node.link", tree="Copy", from_node=oi, from_socket="Geometry", to_node=go, to_socket=0)
    call("object.modifier_add", object=target.name, type="NODES", settings={"group": "Copy"})
    ev = modifiers.evaluated(target)
    cx = sum(v.x for v in ev.verts) / len(ev.verts)
    assert cx == pytest.approx(5 - target.location.x, abs=1e-6)
    call("object.transform_set", name=other.name, location=[7, 0, 0])
    ev = modifiers.evaluated(target)
    assert sum(v.x for v in ev.verts) / len(ev.verts) == pytest.approx(7 - target.location.x, abs=1e-6)


def test_euler_from_z():
    from easy3d.core.mathutils import Mat4, Vec3
    for n in [(0, 0, 1), (0, 0, -1), (1, 0, 0), (0.3, -0.5, 0.8), (0, 1, 0)]:
        e = geonodes.euler_from_z(n)
        z = Mat4.rotation_euler(*e).transform_dir(Vec3(0, 0, 1))
        want = Vec3(*n).normalized()
        assert [z.x, z.y, z.z] == pytest.approx([want.x, want.y, want.z], abs=1e-9)
    assert math.isfinite(geonodes.hash01(5, 2))
