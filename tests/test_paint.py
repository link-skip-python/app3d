"""Vertex Paint and Weight Paint: strokes, fills, gradients, groups, undo, edits and files keep the layers."""

import pytest

from easy3d.core import editmesh as em
from easy3d.core import operators, paint, sculpt

pytestmark = pytest.mark.skipif(not sculpt.available(), reason="native core missing")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def grid(ctx, cuts=19):
    plane = call("object.add", kind="PLANE")
    em.subdivide(plane.data, faces=[0], cuts=cuts)
    plane.data.touch()
    return plane


def test_color_stroke_paints_under_the_brush(ctx):
    plane = grid(ctx)
    z = plane.location.z
    out = call("paint.stroke", object=plane.name, points=[[0, 0, z]], radius=0.3, color=[1, 0, 0])
    m = plane.data
    assert out["vertices_painted"] > 0 and m.colors_valid()
    centre = min(range(len(m.verts)), key=lambda i: m.verts[i].length())
    corner = max(range(len(m.verts)), key=lambda i: m.verts[i].length())
    assert m.vertex_colors[centre][:3] == pytest.approx((1, 0, 0))
    assert m.vertex_colors[corner][:3] == pytest.approx((1, 1, 1))
    call("ed.undo")
    assert not plane.data.colors_valid()


def test_blend_modes_blur_and_invert(ctx):
    plane = grid(ctx)
    m = plane.data
    paint.stroke(m, "COLOR", "DRAW", [(0, 0, 0)], 0.4, color=(0.2, 0.4, 0.6))
    centre = min(range(len(m.verts)), key=lambda i: m.verts[i].length())
    paint.stroke(m, "COLOR", "DRAW", [(0, 0, 0)], 0.4, color=(0.5, 0.5, 0.5), blend="MULTIPLY")
    assert m.vertex_colors[centre][:3] == pytest.approx((0.1, 0.2, 0.3))
    paint.stroke(m, "COLOR", "DRAW", [(0, 0, 0)], 0.4, color=(1, 1, 1), invert=True)   # paints black
    assert m.vertex_colors[centre][:3] == pytest.approx((0, 0, 0))
    before = m.vertex_colors[centre][0]
    for _ in range(5):
        paint.stroke(m, "COLOR", "BLUR", [(0, 0, 0)], 0.6)
    assert m.vertex_colors[centre][0] > before


def test_weight_paint_groups_and_gradient(ctx):
    plane = grid(ctx)
    name = call("object.vertex_group_add", object=plane.name, name="Arm")
    assert name == "Arm" and plane.data.active_group == "Arm"
    call("paint.stroke", object=plane.name, target="WEIGHT", points=[[0.5, 0, plane.location.z]], radius=0.3,
         weight=1.0)
    w = plane.data.vertex_groups["Arm"]
    assert max(w) == pytest.approx(1.0) and min(w) == 0.0
    call("paint.stroke", object=plane.name, target="WEIGHT", points=[[0.5, 0, plane.location.z]], radius=0.3,
         invert=True)
    assert max(plane.data.vertex_groups["Arm"]) < 0.01
    call("object.vertex_group_add", object=plane.name, name="Leg")
    call("paint.weight_gradient", object=plane.name, start=[-1, 0, 0], end=[1, 0, 0])
    m = plane.data
    leg = m.vertex_groups["Leg"]
    left = min(range(len(m.verts)), key=lambda i: m.verts[i].x)
    right = max(range(len(m.verts)), key=lambda i: m.verts[i].x)
    assert leg[left] == pytest.approx(1) and leg[right] == pytest.approx(0)
    info = call("object.vertex_groups", object=plane.name)
    assert info["active"] == "Leg" and set(info["groups"]) == {"Arm", "Leg"}
    call("ed.undo")
    assert max(plane.data.vertex_groups["Leg"]) == 0.0


def test_layers_follow_topology_edits(ctx):
    cube = call("object.add", kind="CUBE")
    m = cube.data
    call("paint.fill", object=cube.name, color=[0, 1, 0])
    call("object.vertex_group_add", object=cube.name, name="Top")
    top = [i for i, v in enumerate(m.verts) if v.z > 0]
    call("object.vertex_group_assign", object=cube.name, verts=top, weight=1.0)
    call("object.mode_set", mode="EDIT")
    call("mesh.select_by_normal", direction=[0, 0, 1])
    call("mesh.extrude", distance=1.0)
    call("object.mode_set", mode="OBJECT")
    assert len(m.verts) == 12 and m.colors_valid()
    assert all(c[:3] == (0, 1, 0) for c in m.vertex_colors)
    w = m.vertex_groups["Top"]
    assert all(w[i] == 1.0 for i, v in enumerate(m.verts) if v.z > 0)      # new top copied the old top
    assert all(w[i] == 0.0 for i, v in enumerate(m.verts) if v.z < 0)


def test_display_colors_and_save(ctx, tmp_path):
    from easy3d.core import files
    from easy3d.render import device
    plane = grid(ctx, cuts=3)
    m = plane.data
    paint.stroke(m, "COLOR", "DRAW", [(0, 0, 0)], 0.6, color=(0, 0, 1))
    flat = device.display_colors(m)
    assert len(flat) == 4 * sum(len(f) for f in m.faces)
    m.vertex_groups["G"] = [0.0] * len(m.verts)
    m.show_weights = "G"
    assert device.display_colors(m)[:3] == pytest.approx(device.heat(0.0))
    m.show_weights = None
    m.active_group = "G"
    path = str(tmp_path / "paint.usda")
    files.save_file(ctx, path)
    colors, groups = list(m.vertex_colors), {k: list(v) for k, v in m.vertex_groups.items()}
    files.open_file(ctx, path, remember=False)
    back = next(o for o in ctx.scene.objects if o.name == plane.name).data
    assert back.colors_valid()
    assert [x for c in back.vertex_colors for x in c[:3]] == pytest.approx([x for c in colors for x in c[:3]], abs=1e-6)
    assert back.vertex_groups == groups and back.active_group == "G"
    assert back.uvs is not None and len(back.uvs) == len(back.faces)


def test_use_vertex_colors_in_material(ctx):
    plane = grid(ctx, cuts=3)
    call("paint.fill", object=plane.name, color=[1, 0, 0])
    out = call("material.use_vertex_colors", object=plane.name)
    tree = plane.material().node_tree
    attr = next(n for n in tree.nodes if n.type.idname == "color_attribute")
    assert any(l.from_node is attr for l in tree.links) and out["material"]
    from easy3d.materials import compiler
    comp = compiler.compile_material(plane.material(), lambda *a, **k: 0)
    assert not comp.error


@pytest.mark.skipif(not __import__("easy3d.render.pathtracer", fromlist=["x"]).available(),
                    reason="no GPU with hardware ray tracing")
def test_painted_colors_render_through_color_attribute(ctx):
    from easy3d.core.mathutils import Mat4, Vec3
    from easy3d.render import pathtracer
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)
    plane = grid(ctx, cuts=7)
    m = plane.data
    paint.ensure_colors(m)
    m.vertex_colors = [(1.0, 0.0, 0.0, 1.0) if v.x < 0 else (0.0, 0.0, 1.0, 1.0) for v in m.verts]
    m.touch()
    call("material.use_vertex_colors", object=plane.name)
    tree = plane.material().node_tree
    out = next(n for n in tree.nodes if n.type.idname == "material_output")
    attr = next(n for n in tree.nodes if n.type.idname == "color_attribute")
    em_id = call("material.node_add", object=plane.name, node="emission", values={"Strength": 1.0})
    call("material.node_link", object=plane.name, from_node=attr.id, from_socket="Color", to_node=em_id,
         to_socket="Color")
    call("material.node_link", object=plane.name, from_node=em_id, from_socket=0, to_node=out.id, to_socket="Surface")
    ctx.scene.world.color = (0, 0, 0)
    ctx.scene.render.view_transform = "Standard"
    ctx.scene.render.samples = 8
    z = plane.location.z
    view = Mat4.look_at(Vec3(0, 0, z + 3), Vec3(0, 0, z), Vec3(0, 1, 0))
    res = pathtracer.PathTracerEngine().render(ctx.scene, view, Mat4.perspective(30, 1.0, 0.1, 100), 64, 64)
    left = res.rgba[(32 * 64 + 8) * 4:(32 * 64 + 8) * 4 + 3]
    right = res.rgba[(32 * 64 + 56) * 4:(32 * 64 + 56) * 4 + 3]
    assert left[0] > 180 and left[2] < 60
    assert right[2] > 180 and right[0] < 60
