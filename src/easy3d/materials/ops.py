"""Material, shader node and UV operators (agents, scripts and the UI). Imported by core.ops_builtin.

Nodes are addressed by id (``material.node_add`` returns it) and sockets by name or index, like the
Python API of Blender's node trees.
"""

from ..core import events, uvs
from ..core.operators import INTEGER, NUMBER, STRING, described, enum, operator, schema
from ..core.scene import Mesh
from . import library
from .material import new_material
from .nodes import NODE_TYPES

OBJ_NAME = described(STRING, "Object name. Omit to use the active object.")
VEC3 = {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3}
SOCKET = described({"type": ["string", "integer"]}, "Socket name (e.g. 'Base Color') or index.")
PRINCIPLED_INPUTS = ["Base Color", "Metallic", "Roughness", "IOR", "Alpha", "Normal", "Emission",
                     "Emission Strength", "Transmission", "Subsurface Weight", "Coat Weight", "Coat Roughness"]
NON_COLOR = {"Metallic", "Roughness", "IOR", "Alpha", "Normal", "Transmission", "Subsurface Weight",
             "Coat Weight", "Coat Roughness", "Emission Strength"}


def _object(ctx, name):
    if name is None:
        if ctx.active_object is None:
            raise ValueError("No active object - pass 'object' or select an object first")
        return ctx.active_object
    for o in ctx.scene.objects:
        if o.name == name:
            return o
    raise ValueError(f"No object named {name!r}")


def _material(ctx, obj_name):
    obj = _object(ctx, obj_name)
    mat = obj.material()
    if mat is None:
        mat = new_material(f"{obj.name} Material")
        obj.materials.append(mat)
        obj.active_material = len(obj.materials) - 1
    return obj, mat


def _node(tree, node_id):
    for n in tree.nodes:
        if n.id == int(node_id):
            return n
    raise ValueError(f"No node with id {node_id}; nodes: {[(n.id, n.type.idname) for n in tree.nodes]}")


def _socket(sockets, sock, what):
    if isinstance(sock, int) or (isinstance(sock, str) and sock.isdigit()):
        i = int(sock)
        if 0 <= i < len(sockets):
            return i
    else:
        for i, (name, _) in enumerate(sockets):
            if name.lower() == str(sock).lower():
                return i
    raise ValueError(f"No {what} socket {sock!r}; sockets: {[s[0] for s in sockets]}")


def _principled(tree):
    for n in tree.nodes:
        if n.type.idname == "principled_bsdf":
            return n
    raise ValueError("The material has no Principled BSDF node")


def describe_tree(tree):
    """Plain description of a node tree (agents read this)."""
    return {"nodes": [{"id": n.id, "type": n.type.idname, "inputs": [s[0] for s in n.type.inputs],
                       "outputs": [s[0] for s in n.type.outputs], "values": dict(n.values)} for n in tree.nodes],
            "links": [{"from": l.from_node.id, "from_socket": l.from_node.type.outputs[l.from_socket][0],
                       "to": l.to_node.id, "to_socket": l.to_node.type.inputs[l.to_socket][0]} for l in tree.links]}


def _changed():
    events.emit("material")
    events.emit("redraw")


# -- flat values ----------------------------------------------------------------------------

@operator("material.set_surface", "Set Surface Values",
          "Change Principled BSDF values of the active material of an object (creates one if missing): "
          "glass = transmission 1, skin / wax = subsurface weight 1, car paint = coat weight 1.",
          params=schema(object=OBJ_NAME, base_color=described(VEC3, "RGB 0..1 (sRGB)"), metallic=NUMBER,
                        roughness=NUMBER, ior=NUMBER, alpha=NUMBER, transmission=NUMBER,
                        subsurface_weight=NUMBER, subsurface_radius=described(VEC3, "mean free path per RGB, m"),
                        subsurface_scale=NUMBER, coat_weight=NUMBER, coat_roughness=NUMBER,
                        emission=described(VEC3, "RGB 0..1"), emission_strength=NUMBER,
                        nested_priority=described(INTEGER, "> 0 makes the mesh a nested medium: where it overlaps "
                                                  "another, the higher priority wins (glass 2 holding water 1)")))
def material_set_surface(ctx, object=None, **values):
    obj, mat = _material(ctx, object)
    for key, value in values.items():
        if value is None:
            continue
        setattr(mat, key, tuple(float(v) for v in value) if isinstance(value, (list, tuple)) else float(value))
    _changed()
    return mat


@operator("material.set_volume", "Set Volume",
          "Fill an object with a homogeneous volume (fog, smoke, murky water, coloured glass absorption): "
          "a Principled Volume node on the material's Volume output. surface=false removes the surface so the "
          "mesh only bounds the volume (fog boxes); keep it for glass with absorption. density 0 removes "
          "the volume.",
          params=schema(object=OBJ_NAME, density=described(NUMBER, "per metre (default 1)"),
                        color=described(VEC3, "scattering colour, sRGB 0..1 (default 0.5 grey)"),
                        absorption_color=described(VEC3, "sRGB 0..1 (default black)"),
                        anisotropy=described(NUMBER, "-1 back .. 0 even .. 1 forward scattering"),
                        emission_strength=NUMBER, emission_color=VEC3,
                        surface={"type": "boolean"}))
def material_set_volume(ctx, object=None, density=1.0, color=None, absorption_color=None, anisotropy=None,
                        emission_strength=None, emission_color=None, surface=None):
    _, mat = _material(ctx, object)
    t = mat.node_tree
    out = next((n for n in t.nodes if n.type.idname == "material_output"), None)
    if out is None:
        raise ValueError("The material has no Material Output node")
    old = [l for l in t.links if l.to_node is out and l.to_socket == 1]
    vol = old[0].from_node if old and old[0].from_node.type.idname == "principled_volume" else None
    if float(density) <= 0.0:
        if vol is not None:
            t.remove_node(vol)
        _changed()
        return None
    if vol is None:
        for l in old:
            t.links.remove(l)
        vol = t.add_node("principled_volume", out.x - 260, out.y - 220)
        t.link(vol, 0, out, 1)
    vol.values["Density"] = float(density)
    for key, value in (("Color", color), ("Absorption Color", absorption_color), ("Emission Color", emission_color)):
        if value is not None:
            vol.values[key] = [float(v) for v in value]
    for key, value in (("Anisotropy", anisotropy), ("Emission Strength", emission_strength)):
        if value is not None:
            vol.values[key] = float(value)
    if surface is False:
        for l in [l for l in t.links if l.to_node is out and l.to_socket == 0]:
            t.links.remove(l)
    elif surface is True and not any(l.to_node is out and l.to_socket == 0 for l in t.links):
        t.link(_principled(t), 0, out, 0)
    _changed()
    return vol.id


# -- node trees -----------------------------------------------------------------------------

@operator("material.nodes", "Material Nodes", "Describe the node tree of an object's active material.",
          params=schema(object=OBJ_NAME), undo=False)
def material_nodes(ctx, object=None):
    _, mat = _material(ctx, object)
    return describe_tree(mat.node_tree)


@operator("material.node_add", "Add Shader Node",
          "Add a node to the active material's tree. Returns its id. Settings that are not sockets "
          "go in values: image (path), colorspace ('sRGB' / 'Non-Color'), operation (Math / Vector Math), "
          "blend_type (Mix Color), stops ([[pos, [r,g,b,a]]...] for Color Ramp), type (Mapping), "
          "gradient_type, interpolation ('Linear' / 'Closest'), value (Value node), color (RGB node).",
          params=schema(["node"], object=OBJ_NAME, node=enum(*sorted(NODE_TYPES["SHADER"])),
                        x=NUMBER, y=NUMBER, values=described({"type": "object"}, "socket name -> value, settings")))
def material_node_add(ctx, node, object=None, x=0.0, y=0.0, values=None):
    _, mat = _material(ctx, object)
    n = mat.node_tree.add_node(node, float(x), float(y))
    if values:
        n.values.update(values)
    _changed()
    return n.id


@operator("material.node_set", "Set Node Values", "Set unlinked socket values or settings of a node.",
          params=schema(["node", "values"], object=OBJ_NAME, node=described(INTEGER, "node id"),
                        values=described({"type": "object"}, "socket name -> value, or settings")))
def material_node_set(ctx, node, values, object=None):
    _, mat = _material(ctx, object)
    n = _node(mat.node_tree, node)
    names = {s[0] for s in n.type.inputs}
    for k in values:
        if k not in names and not k.islower() and "." not in k:
            raise ValueError(f"{n.type.label} has no input {k!r}; inputs: {sorted(names)}")
    n.values.update(values)
    _changed()
    return dict(n.values)


@operator("material.node_link", "Link Nodes", "Connect an output socket to an input socket.",
          params=schema(["from_node", "from_socket", "to_node", "to_socket"], object=OBJ_NAME,
                        from_node=INTEGER, from_socket=SOCKET, to_node=INTEGER, to_socket=SOCKET))
def material_node_link(ctx, from_node, from_socket, to_node, to_socket, object=None):
    _, mat = _material(ctx, object)
    t = mat.node_tree
    a, b = _node(t, from_node), _node(t, to_node)
    t.link(a, _socket(a.type.outputs, from_socket, "output"), b, _socket(b.type.inputs, to_socket, "input"))
    _changed()
    return describe_tree(t)["links"]


@operator("material.node_remove", "Remove Node", "Delete a node and its links.",
          params=schema(["node"], object=OBJ_NAME, node=INTEGER))
def material_node_remove(ctx, node, object=None):
    _, mat = _material(ctx, object)
    mat.node_tree.remove_node(_node(mat.node_tree, node))
    _changed()


@operator("material.image", "Use Image",
          "Put an image file on a Principled BSDF input of the active material (Normal goes through a "
          "Normal Map node). Data maps (roughness, metallic, normal...) are read as Non-Color.",
          params=schema(["filepath"], object=OBJ_NAME, filepath=described(STRING, "image file"),
                        input=enum(*PRINCIPLED_INPUTS), scale=described(NUMBER, "UV tiling (default 1)")))
def material_image(ctx, filepath, object=None, input="Base Color", scale=1.0):
    _, mat = _material(ctx, object)
    t = mat.node_tree
    bsdf = _principled(t)
    slot = _socket(bsdf.type.inputs, input, "input")
    img = t.add_node("image_texture", bsdf.x - 520, bsdf.y - 120 * slot)
    img.values.update(image=filepath, colorspace="Non-Color" if input in NON_COLOR else "sRGB")
    if float(scale) != 1.0:
        mp = t.add_node("mapping", img.x - 260, img.y)
        mp.values["Scale"] = [float(scale), float(scale), 1.0]
        uv = t.add_node("tex_coord", mp.x - 220, mp.y)
        t.link(uv, 1, mp, 0)
        t.link(mp, 0, img, 0)
    if input == "Normal":
        nm = t.add_node("normal_map", bsdf.x - 240, img.y)
        t.link(img, 0, nm, 1)
        t.link(nm, 0, bsdf, slot)
    elif input in NON_COLOR:
        sep = t.add_node("separate_color", bsdf.x - 240, img.y)   # data maps: red channel
        t.link(img, 0, sep, 0)
        t.link(sep, 0, bsdf, slot)
    else:
        t.link(img, 0, bsdf, slot)
    _changed()
    return img.id


# -- library ---------------------------------------------------------------------------------

@operator("material.library_search", "Search Material Library",
          "Find texture-set materials (Poly Haven, ambientCG; CC0) by words like 'wood floor', 'rusty metal'.",
          params=schema(query=STRING, limit=INTEGER), undo=False)
def material_library_search(ctx, query="", limit=30):
    return [{"id": e["id"], "name": e.get("name"), "categories": e.get("categories", []),
             "source": e.get("source")} for e in library.search(query, int(limit))]


@operator("material.library_apply", "Apply Library Material",
          "Give an object a material from the library (by id from material.library_search). Its textures "
          "follow the object's UVs; tile them with uv_scale.",
          params=schema(["asset"], object=OBJ_NAME, asset=STRING,
                        uv_scale=described(NUMBER, "texture repeats across the UV map (default 1)")))
def material_library_apply(ctx, asset, object=None, uv_scale=1.0):
    obj = _object(ctx, object)
    mat = library.load(asset)
    if float(uv_scale) != 1.0:
        mat = _scaled_copy(mat, float(uv_scale))
    if obj.materials:
        obj.materials[obj.active_material] = mat
    else:
        obj.materials.append(mat)
        obj.active_material = 0
    if isinstance(obj.data, Mesh) and not uvs.valid(obj.data):
        uvs.project(obj.data, "BOX")
    _changed()
    return mat


def _scaled_copy(mat, scale):
    from .material import Material, register_material
    copy = Material.from_dict(mat.to_dict())
    copy.name = f"{mat.name} x{scale:g}"
    t = copy.node_tree
    mp = t.add_node("mapping", -1100, 0)
    mp.values["Scale"] = [scale, scale, 1.0]
    uv = t.add_node("tex_coord", -1300, 0)
    t.link(uv, 1, mp, 0)
    for n in list(t.nodes):
        if n.type.idname == "image_texture":
            t.link(mp, 0, n, 0)
    return register_material(copy)


# -- UVs --------------------------------------------------------------------------------------

@operator("uv.project", "Project UVs",
          "Give a mesh a new UV map by projection: BOX (hard-surface), SPHERE, CYLINDER, PLANAR (top-down), "
          "TORUS.", params=schema(object=OBJ_NAME, mode=enum(*sorted(uvs.PROJECTIONS))))
def uv_project(ctx, object=None, mode="BOX"):
    obj = _object(ctx, object)
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    uvs.project(obj.data, mode)
    _changed()
    return f"{obj.name}: {mode} UVs on {len(obj.data.faces)} faces"


@operator("uv.unwrap", "Unwrap",
          "Automatic UVs (xatlas): the mesh is cut into charts that flatten with little stretch, packed "
          "into the 0-1 square without overlaps. Good for baking and painting.", shortcut="U",
          params=schema(object=OBJ_NAME, padding=described(INTEGER, "texels between charts"),
                        resolution=described(INTEGER, "atlas size the padding is measured in")))
def uv_unwrap(ctx, object=None, padding=4, resolution=1024):
    from ..core import geometry
    obj = _object(ctx, object)
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    charts = geometry.unwrap(obj.data, padding, resolution)
    _changed()
    return f"{obj.name}: {charts} charts"


@operator("uv.clear", "Clear UVs", "Remove an object's UV map.", params=schema(object=OBJ_NAME))
def uv_clear(ctx, object=None):
    obj = _object(ctx, object)
    if isinstance(obj.data, Mesh):
        obj.data.uvs = None
        obj.data.touch()
    _changed()

