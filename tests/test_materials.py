"""Materials (Phase 4): UV maps, the node -> GPU program compiler, material / node / UV operators,
glTF texture import, and (on a GPU with ray queries) textured renders."""

import base64
import json
import os
import struct
import zlib

import pytest

from easy3d.core import operators, primitives, uvs
from easy3d.core.mathutils import Mat4, Vec3
from easy3d.core.undo import stack
from easy3d.materials import compiler, library
from easy3d.materials.material import Material
from easy3d.render import pathtracer, textures
from easy3d.render.volumes import available as volumes_available


def _decode(program):
    """[(op, mode, dst)] of a compiled program; the stop rows after a ramp come back as (0, 0, 0)."""
    words = struct.unpack(f"<{len(program) // 4}I", program)
    out, i = [], 0
    while i < len(words) // 8:
        w = words[i * 8]
        out.append((w & 255, (w >> 8) & 255, (w >> 16) & 255))
        if w & 255 == compiler.OP["RAMP"]:
            n = words[i * 8 + 5]
            out.extend([(0, 0, 0)] * n)
            i += n
        i += 1
    return out


def _ops(program):
    names = {v: k for k, v in compiler.OP.items()}
    return [names.get(op, "DATA") for op, _, _ in _decode(program)]


def _bsdf(mat):
    return next(n for n in mat.node_tree.nodes if n.type.idname == "principled_bsdf")


# -- UVs ------------------------------------------------------------------------------------------

@pytest.mark.parametrize("make", [primitives.make_plane, primitives.make_cube, primitives.make_uv_sphere,
                                  primitives.make_ico_sphere, primitives.make_cylinder, primitives.make_cone,
                                  primitives.make_torus, primitives.make_grid])
def test_primitives_come_with_uvs(make):
    mesh = make()
    assert uvs.valid(mesh)
    flat = uvs.flat(mesh)
    assert len(flat) == 2 * sum(len(f) for f in mesh.faces)
    if len(mesh.faces) > 40:      # wrapped maps (spheres, cylinders, tori): no face smeared across the seam
        for corners in mesh.uvs:
            us = [u for u, _ in corners]
            assert max(us) - min(us) <= 0.5 + 1e-9


def test_box_projection_fills_each_face():
    mesh = primitives.make_cube()
    for corners in mesh.uvs:
        assert sorted(set(round(c, 6) for uv in corners for c in uv)) == [0.0, 1.0]


def test_invalid_uvs_are_ignored():
    mesh = primitives.make_cube()
    mesh.uvs = mesh.uvs[:-1]
    assert not uvs.valid(mesh) and uvs.flat(mesh) is None


def test_uv_operators_and_undo(ctx):
    operators.call("object.add", kind="CUBE")
    obj = ctx.scene.active
    operators.call("uv.clear", raise_errors=True)
    assert obj.data.uvs is None
    stack.undo()
    assert uvs.valid(obj.data)
    operators.call("uv.project", mode="SPHERE")
    assert uvs.valid(obj.data)
    with pytest.raises(ValueError):
        operators.call("uv.project", mode="NOPE", raise_errors=True)


# -- compiler -------------------------------------------------------------------------------------

def test_default_tree_needs_no_program():
    m = Material("Plain", (1.0, 0.5, 0.0))
    c = compiler.compile_material(m)
    assert c.program == b"" and c.error is None
    assert c.closure[:3] == pytest.approx([1.0, compiler.srgb_to_linear(0.5), 0.0])


def test_image_on_base_color_compiles_to_a_texture_lookup():
    m = Material("Textured")
    t = m.node_tree
    img = t.add_node("image_texture")
    img.values["image"] = "wood.png"
    t.link(img, 0, _bsdf(m), 0)
    asked = []
    c = compiler.compile_material(m, lambda path, srgb: asked.append((path, srgb)) or 5)
    ops = _ops(c.program)
    assert ops.index("COORD") < ops.index("TEX") and ops[-1] == "OUTPUT"
    assert asked == [("wood.png", True)] and c.textures == [("wood.png", True)]
    words = struct.unpack(f"<{len(c.program) // 4}I", c.program)
    tex = ops.index("TEX")
    assert words[tex * 8 + 5] == 5                       # the slot the loader gave
    assert ops.count("PACK") == 6                         # one closure


def test_missing_image_is_magenta_not_an_error():
    m = Material("Missing")
    img = m.node_tree.add_node("image_texture")
    img.values["image"] = "nope.png"
    m.node_tree.link(img, 0, _bsdf(m), 0)
    c = compiler.compile_material(m, lambda path, srgb: None)
    words = struct.unpack(f"<{len(c.program) // 4}I", c.program)
    assert words[_ops(c.program).index("TEX") * 8 + 5] == 0xFFFFFFFF


def test_long_chains_reuse_registers():
    m = Material("Chain")
    t = m.node_tree
    prev = t.add_node("value")
    prev.values["value"] = 0.1
    for _ in range(120):
        n = t.add_node("math")
        n.values["operation"] = "ADD"
        t.link(prev, 0, n, 0)
        prev = n
    t.link(prev, 0, _bsdf(m), 2)    # roughness
    c = compiler.compile_material(m)
    assert c.error is None and _ops(c.program).count("MATH") == 120
    assert max(dst for _, _, dst in _decode(c.program)) < compiler.NREG


def test_mix_shader_bump_ramp_and_glass():
    m = Material("Layered")
    t = m.node_tree
    out = next(n for n in t.nodes if n.type.idname == "material_output")
    glass = t.add_node("glass_bsdf")
    mix = t.add_node("mix_shader")
    noise = t.add_node("noise_texture")
    ramp = t.add_node("color_ramp")
    ramp.values["stops"] = [[0.2, [1, 0, 0, 1]], [0.5, [0, 1, 0, 1]], [0.9, [0, 0, 1, 1]]]
    bump = t.add_node("bump")
    t.link(noise, 0, ramp, 0)
    t.link(ramp, 0, _bsdf(m), 0)
    t.link(noise, 0, bump, 2)
    t.link(bump, 0, _bsdf(m), 5)
    t.link(noise, 0, mix, 0)
    t.link(_bsdf(m), 0, mix, 1)
    t.link(glass, 0, mix, 2)
    t.link(mix, 0, out, 0)
    c = compiler.compile_material(m)
    ops = _ops(c.program)
    assert c.error is None
    assert ops.count("DATA") == 3 and "RAMP" in ops        # three stops follow the ramp
    assert ops.count("OFFSET") >= 2 and "BUMP" in ops       # height evaluated beside the point
    assert ops.count("NOISE") >= 3
    assert "MIX_CLOSURE" in ops
    # closures are six consecutive registers and fit the register file
    assert max(dst for _, _, dst in _decode(c.program)) + 1 <= compiler.NREG


def test_unsupported_links_fall_back_to_flat_values():
    m = Material("Odd", (0.2, 0.4, 0.6))
    t = m.node_tree
    em = t.add_node("emission")
    t.link(em, 0, _bsdf(m), 2)      # a shader into Roughness
    c = compiler.compile_material(m)
    assert c.program == b"" and "shader" in c.error
    assert c.closure[:3] == pytest.approx([compiler.srgb_to_linear(x) for x in (0.2, 0.4, 0.6)])


def test_alpha_programs_are_flagged():
    m = Material("Leaf")
    tr = m.node_tree.add_node("transparent_bsdf")
    mix = m.node_tree.add_node("mix_shader")
    out = next(n for n in m.node_tree.nodes if n.type.idname == "material_output")
    m.node_tree.link(tr, 0, mix, 1)
    m.node_tree.link(_bsdf(m), 0, mix, 2)
    m.node_tree.link(mix, 0, out, 0)
    assert compiler.compile_material(m).alpha_program


def test_preview_color_follows_base_color_links():
    m = Material("P", (0.1, 0.2, 0.3))
    assert compiler.preview_color(m) == (0.1, 0.2, 0.3)
    rgb = m.node_tree.add_node("rgb")
    rgb.values["color"] = [0.9, 0.8, 0.7]
    m.node_tree.link(rgb, 0, _bsdf(m), 0)
    assert compiler.preview_color(m) == (0.9, 0.8, 0.7)


# -- operators -----------------------------------------------------------------------------------

def test_node_operators_build_a_tree(ctx):
    operators.call("object.add", kind="UV_SPHERE")
    nid = operators.call("material.node_add", node="checker_texture", values={"Scale": 3.0})
    bsdf = next(n["id"] for n in operators.call("material.nodes")["nodes"] if n["type"] == "principled_bsdf")
    operators.call("material.node_link", from_node=nid, from_socket="Color", to_node=bsdf, to_socket="Base Color")
    tree = operators.call("material.nodes")
    assert {"from": nid, "from_socket": "Color", "to": bsdf, "to_socket": "Base Color"} in tree["links"]
    operators.call("material.node_set", node=nid, values={"Color1": [1, 0, 0]})
    with pytest.raises(ValueError):
        operators.call("material.node_set", node=nid, values={"Colour 9": 1}, raise_errors=True)
    with pytest.raises(ValueError):
        operators.call("material.node_link", from_node=nid, from_socket="Nope", to_node=bsdf, to_socket=0,
                       raise_errors=True)
    mat = ctx.scene.active.material()
    assert "CHECKER" in _ops(compiler.compile_material(mat).program)
    operators.call("material.node_remove", node=nid)
    assert compiler.compile_material(mat).program == b""


def test_material_image_and_surface_values(ctx):
    operators.call("object.add", kind="CUBE")
    operators.call("material.set_surface", transmission=1.0, ior=1.33, coat_weight=0.5,
                   subsurface_radius=[1, 0.5, 0.25])
    mat = ctx.scene.active.material()
    assert (mat.transmission, mat.ior, mat.coat_weight) == (1.0, 1.33, 0.5)
    assert mat.subsurface_radius == (1.0, 0.5, 0.25)
    operators.call("material.image", filepath="rough.png", input="Roughness", scale=4)
    operators.call("material.image", filepath="normal.png", input="Normal")
    types = [n.type.idname for n in mat.node_tree.nodes]
    assert types.count("image_texture") == 2 and "normal_map" in types and "mapping" in types
    imgs = [n for n in mat.node_tree.nodes if n.type.idname == "image_texture"]
    assert all(n.values["colorspace"] == "Non-Color" for n in imgs)
    # materials survive the file round trip with their trees
    again = Material.from_dict(json.loads(json.dumps(mat.to_dict())))
    assert again.transmission == 1.0 and len(again.node_tree.links) == len(mat.node_tree.links)


@pytest.mark.skipif(not library.search("", 1), reason="material library not downloaded")
def test_library_search_and_apply(ctx):
    found = operators.call("material.library_search", query="wood", limit=3)
    assert found and all("wood" in (f["id"] + f["name"] + " ".join(f["categories"])).lower() for f in found)
    operators.call("object.add", kind="CUBE")
    mat = operators.call("material.library_apply", asset=found[0]["id"], uv_scale=2)
    assert any(n.type.idname == "image_texture" for n in mat.node_tree.nodes)
    assert any(n.type.idname == "mapping" for n in mat.node_tree.nodes)
    with pytest.raises(ValueError):
        operators.call("material.library_apply", asset="no_such_material", raise_errors=True)


# -- glTF textures --------------------------------------------------------------------------------

def _png(w, h, rgb):
    raw = b"".join(b"\x00" + bytes(rgb) * w for _ in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def _quad_gltf(path):
    pos = struct.pack("<12f", 0, 0, 0, 1, 0, 0, 1, 0, -1, 0, 0, -1)       # Y-up quad in XZ
    uv = struct.pack("<8f", 0, 0, 1, 0, 1, 1, 0, 1)
    idx = struct.pack("<6H", 0, 1, 2, 0, 2, 3)
    buf = pos + uv + idx
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2, "material": 0}]}],
        "materials": [{"name": "Tex", "pbrMetallicRoughness": {
            "baseColorTexture": {"index": 0, "extensions": {"KHR_texture_transform": {"scale": [2, 2]}}},
            "metallicFactor": 0.0}}],
        "textures": [{"source": 0}],
        "images": [{"uri": "data:image/png;base64," + base64.b64encode(_png(4, 4, (255, 0, 0))).decode()}],
        "buffers": [{"byteLength": len(buf), "uri": "data:application/octet-stream;base64," + base64.b64encode(buf).decode()}],
        "bufferViews": [{"buffer": 0, "byteOffset": 0, "byteLength": 48}, {"buffer": 0, "byteOffset": 48, "byteLength": 32},
                        {"buffer": 0, "byteOffset": 80, "byteLength": 12}],
        "accessors": [{"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3"},
                      {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC2"},
                      {"bufferView": 2, "componentType": 5123, "count": 6, "type": "SCALAR"}],
    }
    path.write_text(json.dumps(doc))


def test_gltf_import_brings_uvs_and_image_nodes(tmp_path):
    from easy3d.io import gltf_io
    f = tmp_path / "quad.gltf"
    _quad_gltf(f)
    objs, mats = gltf_io.load(str(f))
    mesh = objs[0].data
    assert uvs.valid(mesh)
    # texture transform (x2) applied, V flipped: glTF (1, 1) -> (2, 1 - 2)
    corners = {c for face in mesh.uvs for c in face}
    assert (2.0, -1.0) in corners and (0.0, 1.0) in corners
    img = next(n for n in mats[0].node_tree.nodes if n.type.idname == "image_texture")
    assert img.values["image"].endswith("#image=0") and img.values["colorspace"] == "sRGB"
    assert compiler.compile_material(mats[0], lambda p, s: 0).program
    assert textures.average_color(img.values["image"]) == pytest.approx((1.0, 0.0, 0.0), abs=0.01)


def test_ktx2_library_textures_decode():
    path = os.path.join(library.ROOT, "polyhaven", "aerial_asphalt_01.glb")
    if not os.path.isfile(path):
        pytest.skip("material library not downloaded")
    from easy3d.core.native import HAS_NATIVE, core
    if not HAS_NATIVE or not hasattr(core, "decode_ktx2"):
        pytest.skip("native core not built")
    from easy3d.io import gltf_io
    data, mime = gltf_io.read_image(path, 0)
    assert mime == "image/ktx2"
    img = core.decode_ktx2(data)
    assert img["width"] > 0 and len(img["rgba"]) == img["width"] * img["height"] * 4
    with pytest.raises(RuntimeError):
        core.decode_ktx2(b"not a texture")


# -- rendering ------------------------------------------------------------------------------------

rt = pytest.mark.skipif(not pathtracer.available(), reason="no GPU with hardware ray tracing")


@rt
def test_checker_material_renders_both_colours(ctx):
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)
    operators.call("object.add", kind="PLANE")
    nid = operators.call("material.node_add", node="checker_texture",
                         values={"Scale": 4.0, "Color1": [1, 0, 0], "Color2": [0, 0, 1]})
    mat = ctx.scene.active.material()
    out = next(n for n in mat.node_tree.nodes if n.type.idname == "material_output")
    emission = operators.call("material.node_add", node="emission", values={"Strength": 1.0})
    operators.call("material.node_link", from_node=nid, from_socket="Color", to_node=emission, to_socket="Color")
    operators.call("material.node_link", from_node=emission, from_socket=0, to_node=out.id, to_socket="Surface")
    ctx.scene.world.color = (0, 0, 0)
    ctx.scene.render.view_transform = "Standard"
    ctx.scene.render.samples = 8
    view = Mat4.look_at(Vec3(0, 0, 3), Vec3(0, 0, 0), Vec3(0, 1, 0))
    proj = Mat4.perspective(30, 1.0, 0.1, 100)
    res = pathtracer.PathTracerEngine().render(ctx.scene, view, proj, 64, 64)
    px = [res.rgba[i:i + 3] for i in range(0, len(res.rgba), 4)]
    reds = sum(1 for p in px if p[0] > 200 and p[2] < 40)
    blues = sum(1 for p in px if p[2] > 200 and p[0] < 40)
    assert reds > 200 and blues > 200


def _roughness(rgba, w):
    g = rgba[1::4]
    return sum(abs(g[i] - g[i + 1]) for i in range(len(g) - 1) if (i + 1) % w) / len(g)


@rt
@pytest.mark.skipif(not __import__("easy3d.render.denoise", fromlist=["x"]).available(),
                    reason="Open Image Denoise not available")
def test_final_render_is_denoised(ctx):
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)
    operators.call("object.add", kind="PLANE")
    ctx.scene.active.scale = Vec3(4, 4, 1)
    operators.call("object.add", kind="UV_SPHERE", location=[0, 0, 1])
    operators.call("object.add", kind="LIGHT_AREA", location=[1, -1, 3])
    ctx.scene.world.color = (0.05, 0.05, 0.05)
    ctx.scene.render.view_transform = "Standard"
    ctx.scene.render.exposure = -2.0
    ctx.scene.render.samples = 2
    ctx.scene.render.use_adaptive = False
    view = Mat4.look_at(Vec3(0, -4, 2), Vec3(0, 0, 0.5), Vec3(0, 0, 1))
    proj = Mat4.perspective(40, 1.0, 0.1, 100)
    eng = pathtracer.PathTracerEngine()
    ctx.scene.render.use_denoising = False
    noisy = eng.render(ctx.scene, view, proj, 96, 96)
    ctx.scene.render.use_denoising = True
    clean = eng.render(ctx.scene, view, proj, 96, 96)
    assert "denoised" in clean.message and "denoised" not in noisy.message
    assert _roughness(clean.rgba, 96) < 0.6 * _roughness(noisy.rgba, 96)
    ctx.scene.render.samples = 256
    reference = eng.render(ctx.scene, view, proj, 96, 96)
    mean = lambda b: sum(b[1::4]) / (len(b) / 4)
    assert abs(mean(clean.rgba) - mean(reference.rgba)) < 0.05 * mean(reference.rgba)   # 2 spp + OIDN ~ converged


# -- volumes -----------------------------------------------------------------------------------
def test_volume_coefficients_follow_cycles(ctx):
    operators.call("object.add", kind="CUBE")
    vid = operators.call("material.set_volume", density=2.0, color=[1, 1, 1], absorption_color=[0, 0, 0],
                         anisotropy=0.3, surface=False, raise_errors=True)
    mat = ctx.scene.active.material()
    c = compiler.compile_material(mat)
    v = c.volume
    assert v[:3] == pytest.approx([2, 2, 2]) and v[3] == pytest.approx(0.3)
    assert v[4:7] == pytest.approx([0, 0, 0])      # white scatters everything
    assert v[7] == 3.0                              # volume, no surface
    assert len(c.core()) == 4 and not c.program
    operators.call("material.node_set", node=vid, values={"Color": [0, 0, 0]}, raise_errors=True)
    v = compiler.compile_material(mat).volume
    assert v[:3] == pytest.approx([0, 0, 0]) and v[4:7] == pytest.approx([2, 2, 2])   # black absorbs
    # glass with absorption keeps its surface
    operators.call("material.set_volume", density=1.0, surface=True, raise_errors=True)
    assert compiler.compile_material(mat).volume[7] == 1.0
    operators.call("material.set_volume", density=0.0, raise_errors=True)
    assert compiler.compile_material(mat).volume is None


def test_add_and_mix_volume_shaders():
    from easy3d.materials.nodes import NodeTree
    mat = Material("v")
    t = mat.node_tree
    out = next(n for n in t.nodes if n.type.idname == "material_output")
    a = t.add_node("volume_scatter")
    a.values.update({"Density": 4.0, "Color": [1, 1, 1], "Anisotropy": 0.5})
    b = t.add_node("volume_absorption")
    b.values.update({"Density": 2.0, "Color": [0, 0, 0]})
    add = t.add_node("add_shader")
    t.link(a, 0, add, 0)
    t.link(b, 0, add, 1)
    t.link(add, 0, out, 1)
    v = compiler.volume_of(mat)
    assert v[:3] == pytest.approx([4, 4, 4]) and v[4:7] == pytest.approx([2, 2, 2]) and v[3] == pytest.approx(0.5)
    assert v[7] == 1.0   # the default Principled BSDF surface is still linked
    tex = t.add_node("noise_texture")
    t.link(tex, 0, a, 1)
    c = compiler.compile_material(mat)
    assert c.volume is None and "constant" in c.error


@rt
def test_fog_scatters_light(ctx):
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)
    operators.call("object.add", kind="CUBE")
    operators.call("material.set_volume", density=3.0, color=[1, 1, 1], surface=False, raise_errors=True)
    operators.call("object.add", kind="LIGHT_SUN")
    ctx.scene.world.color = (0, 0, 0)
    r = ctx.scene.render
    r.view_transform, r.samples, r.use_denoising = "Standard", 64, False
    view = Mat4.look_at(Vec3(0, -6, 1), Vec3(0, 0, 1), Vec3(0, 0, 1))   # the cube rests on the floor: z 0..2
    proj = Mat4.perspective(30, 1.0, 0.1, 100)
    res = pathtracer.PathTracerEngine().render(ctx.scene, view, proj, 48, 48)
    centre = res.rgba[(24 * 48 + 24) * 4]
    corner = res.rgba[(2 * 48 + 2) * 4]
    assert centre > 40 and corner < 5   # lit fog in the middle, black sky around


# -- OpenVDB volumes -----------------------------------------------------------------------------
SMOKE_VDB = os.path.join(os.path.dirname(__file__), "..", "assets", "volumes", "openvdb", "fire.vdb")
vdb_sample = pytest.mark.skipif(not os.path.isfile(SMOKE_VDB) or not volumes_available(),
                                reason="OpenVDB samples or the native core missing")


def test_grids_fill_the_volume_layout():
    mat = Material("v")
    t = mat.node_tree
    out = next(n for n in t.nodes if n.type.idname == "material_output")
    for link in [l for l in t.links if l.to_node is out]:
        t.links.remove(link)
    vol = t.add_node("principled_volume")
    vol.values.update({"density_grid": "a.vdb#density", "emission_grid": "a.vdb#temperature", "Density": 2.0})
    t.link(vol, 0, out, 1)

    class G:
        def __init__(self, slot, mx):
            self.slot, self.max_value = slot, mx
            self.box_min, self.box_max = (-0.5, -0.5, -0.5), (15.5, 31.5, 7.5)

    calls = []

    def grid_slot(ref, like=None):
        calls.append((ref, like))
        return G(3, 4.0) if ref.endswith("density") else G(5, 2000.0)

    v = compiler.volume_of(mat, grid_slot)
    assert len(v) == 24 and v[7] == 3.0
    assert v[12:15] == [-0.5, -0.5, -0.5] and v[16:19] == [15.5, 31.5, 7.5]
    assert v[15] == 3.0 and v[19] == 5.0 and v[20] == 4.0 and v[21] == pytest.approx(1 / 2000)
    assert calls[1][1] is not None   # the emission grid is resampled onto the density block
    # without a GPU (no slots) the volume stays homogeneous
    v = compiler.volume_of(mat, lambda ref, like=None: None)
    assert v[15] == -1.0 and v[19] == -1.0


def test_vdb_transform_decomposition():
    from easy3d.io.vdb_io import _decompose
    from easy3d.core.mathutils import Mat4
    m = Mat4.compose(Vec3(1, 2, 3), Vec3(30, -20, 45), Vec3(0.1, 0.1, 0.1)).m
    loc, rot, scale = _decompose(m)
    assert tuple(loc) == pytest.approx((1, 2, 3))
    assert tuple(rot) == pytest.approx((30, -20, 45))
    assert tuple(scale) == pytest.approx((0.1, 0.1, 0.1))


@vdb_sample
def test_import_vdb(ctx):
    name = operators.call("wm.import_vdb", filepath=SMOKE_VDB, raise_errors=True)
    obj = ctx.scene.active
    assert obj.name == name and len(obj.data.faces) == 6
    assert obj.rotation.x == pytest.approx(90)              # Y up -> Z up
    vol = next(n for n in obj.material().node_tree.nodes if n.type.idname == "principled_volume")
    assert vol.values["density_grid"].endswith("#density")
    assert vol.values["emission_grid"].endswith("#temperature")   # fire.vdb has one: it glows
    with pytest.raises(ValueError):
        operators.call("wm.import_vdb", filepath=SMOKE_VDB, grid="nope", raise_errors=True)


@rt
@vdb_sample
def test_vdb_renders(ctx):
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)
    operators.call("wm.import_vdb", filepath=SMOKE_VDB, raise_errors=True)
    obj = ctx.scene.active
    comp = pathtracer.compiled_material(obj.material())
    assert comp.volume[15] >= 0 and comp.volume[19] >= 0       # density + emission grids on the GPU
    m = obj.matrix_world().m
    c = [sum(m[r * 4 + k] * x for k, x in enumerate((7.0, 60.0, 27.0, 1.0))) for r in range(3)]   # mid-grid
    ctx.scene.world.color = (0, 0, 0)
    r = ctx.scene.render
    r.view_transform, r.samples, r.use_denoising = "Standard", 16, False
    view = Mat4.look_at(Vec3(c[0], c[1] - 150, c[2]), Vec3(*c), Vec3(0, 0, 1))
    res = pathtracer.PathTracerEngine().render(ctx.scene, view, Mat4.perspective(40, 1.0, 0.1, 1000), 48, 48)
    lit = sum(1 for i in range(0, len(res.rgba), 4) if res.rgba[i] > 30)
    assert lit > 48 * 48 // 20   # the flames glow against the black sky
