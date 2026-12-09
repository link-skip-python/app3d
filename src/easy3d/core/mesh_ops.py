"""Edit Mode operators (core/editmesh.py does the work). They act on the active mesh object, or the
one named by 'object', and its Edit Mode selection; agents set that selection with mesh.select."""

from . import editmesh as em
from . import events, log
from .mathutils import Vec3
from .operators import BOOL, INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema
from .scene import Mesh, Object

OBJ = described(STRING, "Mesh object; default: the active object")
INDICES = {"type": "array", "items": INTEGER}


def _mesh(ctx, name=None):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    return obj, obj.data


def _done(obj, what):
    m = obj.data
    events.emit("geometry", obj)
    events.emit("redraw")
    return {"object": obj.name, "result": what, "verts": len(m.verts), "faces": len(m.faces),
            "selected_verts": len(m.selected_verts), "selected_faces": len(em.selected_faces(m))}


# -- selection -----------------------------------------------------------------------------------
@operator("mesh.select", "Select Mesh Elements",
          "Set the Edit Mode selection by index: vertices and/or faces (a face selects its vertices). "
          "'extend' adds to the selection; 'deselect' removes.",
          params=schema(object=OBJ, verts=INDICES, faces=INDICES, extend=BOOL, deselect=BOOL))
def select(ctx, object=None, verts=None, faces=None, extend=False, deselect=False):
    obj, m = _mesh(ctx, object)
    verts, faces = set(verts or ()), set(faces or ())
    if any(not 0 <= v < len(m.verts) for v in verts) or any(not 0 <= f < len(m.faces) for f in faces):
        raise ValueError(f"{obj.name} has {len(m.verts)} vertices and {len(m.faces)} faces")
    fv = {v for f in faces for v in m.faces[f]}
    if deselect:
        m.selected_verts -= verts | fv
        m.selected_faces = set(m.selected_faces) - faces
    elif extend:
        m.selected_verts |= verts | fv
        m.selected_faces = set(m.selected_faces) | faces
    else:
        em.select(m, verts, faces)
    events.emit("selection")
    return _done(obj, "selected")


@operator("mesh.select_all", "Select All (Mesh)", params=schema(object=OBJ, action=enum("SELECT", "DESELECT", "INVERT")))
def select_all(ctx, object=None, action="SELECT"):
    obj, m = _mesh(ctx, object)
    if action == "SELECT":
        em.select(m, range(len(m.verts)), range(len(m.faces)) if ctx.edit_select_mode == "FACE" else ())
    elif action == "DESELECT":
        em.select(m)
    else:
        m.selected_verts = set(range(len(m.verts))) - m.selected_verts
        m.selected_faces = set(range(len(m.faces))) - set(m.selected_faces) if m.selected_faces else set()
    events.emit("selection")
    return _done(obj, action.lower())


@operator("mesh.select_by_normal", "Select Faces by Direction",
          "Select the faces whose normal points along 'direction' (object space) within 'angle' degrees, "
          "e.g. [0, 0, 1] for the top faces.",
          params=schema(["direction"], object=OBJ, direction=VEC3, angle=NUMBER, extend=BOOL))
def select_by_normal(ctx, direction, object=None, angle=30.0, extend=False):
    import math
    obj, m = _mesh(ctx, object)
    d = Vec3(*direction).normalized()
    cos = math.cos(math.radians(float(angle)))
    faces = [i for i, f in enumerate(m.faces) if em.face_normal(m.verts, f).dot(d) >= cos]
    if extend:
        faces = sorted(set(faces) | set(em.selected_faces(m)))
    em.select(m, (), faces)
    events.emit("selection")
    return _done(obj, f"{len(faces)} faces")


@operator("mesh.info", "Mesh Info",
          "Counts, the selection, and whether the mesh is closed (watertight) and consistently wound.",
          params=schema(object=OBJ, elements=described(BOOL, "Also list vertex positions and faces")),
          undo=False)
def info(ctx, object=None, elements=False):
    obj, m = _mesh(ctx, object)
    out = _done(obj, "info")
    out.update(em.manifold_report(m))
    out["volume"] = round(em.volume(m), 6)
    out["selection"] = {"verts": sorted(m.selected_verts), "faces": em.selected_faces(m)}
    if elements:
        out["vertices"] = [[round(v.x, 5), round(v.y, 5), round(v.z, 5)] for v in m.verts]
        out["face_list"] = [list(f) for f in m.faces]
    return out


# -- topology ------------------------------------------------------------------------------------
@operator("mesh.extrude", "Extrude",
          "Extrude the selected faces as one region (or each face on its own with 'individual') by "
          "'distance' along their normal, or by an 'offset' vector. With only edges selected, the edges "
          "are extruded into new faces by 'offset' (default up).",
          shortcut="E",
          params=schema(object=OBJ, distance=NUMBER, offset=VEC3, individual=BOOL))
def extrude(ctx, object=None, distance=1.0, offset=None, individual=False):
    obj, m = _mesh(ctx, object)
    if em.selected_faces(m):
        if individual:
            em.extrude_individual(m, distance=distance)
        else:
            em.extrude_region(m, offset=offset, distance=distance)
        return _done(obj, "extruded faces")
    em.extrude_edges(m, offset=offset or (0, 0, distance))
    return _done(obj, "extruded edges")


@operator("mesh.inset", "Inset Faces",
          "Inset the selected faces by 'thickness' (and push the inner faces by 'depth').", shortcut="I",
          params=schema(object=OBJ, thickness=NUMBER, depth=NUMBER, individual=BOOL))
def inset(ctx, object=None, thickness=0.1, depth=0.0, individual=False):
    obj, m = _mesh(ctx, object)
    em.inset(m, thickness=thickness, depth=depth, individual=individual)
    return _done(obj, "inset")


@operator("mesh.bevel", "Bevel",
          "Bevel the selected edges: 'offset' from each edge, 'segments' rows (more = rounder), "
          "'profile' 0.5 round, 0 flat.", shortcut="Ctrl B",
          params=schema(object=OBJ, offset=NUMBER, segments=INTEGER, profile=NUMBER))
def bevel(ctx, object=None, offset=0.1, segments=1, profile=0.5):
    obj, m = _mesh(ctx, object)
    em.bevel(m, offset=offset, segments=segments, profile=profile)
    return _done(obj, "bevelled")


@operator("mesh.subdivide", "Subdivide", "Split the selected faces 'cuts' times per edge.",
          params=schema(object=OBJ, cuts=INTEGER))
def subdivide(ctx, object=None, cuts=1):
    obj, m = _mesh(ctx, object)
    em.subdivide(m, cuts=cuts)
    return _done(obj, "subdivided")


@operator("mesh.loopcut", "Loop Cut",
          "Cut edge loops through the ring of quads crossing 'edge' (two vertex indices; default: the two "
          "selected vertices). One cut sits at 'factor' along the ring.", shortcut="Ctrl R",
          params=schema(object=OBJ, edge=described(INDICES, "[vertex, vertex]"), cuts=INTEGER, factor=NUMBER))
def loopcut(ctx, object=None, edge=None, cuts=1, factor=0.5):
    obj, m = _mesh(ctx, object)
    if edge is None:
        if len(m.selected_verts) != 2:
            raise ValueError("Pass 'edge' or select exactly the two vertices of one edge")
        edge = sorted(m.selected_verts)
    em.loopcut(m, tuple(edge), cuts=cuts, factor=factor)
    return _done(obj, "loop cut")


@operator("mesh.bisect", "Bisect",
          "Cut the mesh (or the selected faces) with a plane through 'point' (object space) facing 'normal'; "
          "optionally delete one side and fill the cut.",
          params=schema(["point", "normal"], object=OBJ, point=VEC3, normal=VEC3, clear_inner=BOOL,
                        clear_outer=BOOL, fill=BOOL))
def bisect(ctx, point, normal, object=None, clear_inner=False, clear_outer=False, fill=False):
    obj, m = _mesh(ctx, object)
    em.bisect(m, point, normal, clear_inner=clear_inner, clear_outer=clear_outer, fill_cut=fill)
    return _done(obj, "bisected")


@operator("mesh.knife", "Knife",
          "Cut along a line through 'points' (object space) seen along 'view_dir': faces are split where "
          "the line crosses them, only between its ends.", shortcut="K",
          params=schema(["points"], object=OBJ,
                        points={"type": "array", "items": VEC3, "minItems": 2}, view_dir=VEC3))
def knife(ctx, points, object=None, view_dir=(0, 0, -1)):
    obj, m = _mesh(ctx, object)
    em.knife(m, points, view_dir)
    return _done(obj, "knife")


@operator("mesh.merge", "Merge Vertices",
          "Merge the selected vertices: at CENTER, CURSOR, FIRST, LAST, COLLAPSE (each connected group), or "
          "BY_DISTANCE (weld those closer than 'threshold').", shortcut="M",
          params=schema(object=OBJ, at=enum("CENTER", "CURSOR", "FIRST", "LAST", "COLLAPSE", "BY_DISTANCE"),
                        threshold=NUMBER))
def merge(ctx, object=None, at="CENTER", threshold=1e-4):
    obj, m = _mesh(ctx, object)
    if at == "BY_DISTANCE":
        n = em.merge_by_distance(m, threshold)
    else:
        cursor = ctx.scene.cursor
        local = _to_local(obj, cursor)
        n = em.merge(m, at=at, cursor=local)
    log.info(f"Merged away {n} vertices")
    return _done(obj, f"removed {n} vertices")


def _to_local(obj, p):
    """World point -> the object's local space (inverse of location / rotation / scale)."""
    from .mathutils import Mat4
    r = Mat4.rotation_euler(*obj.rotation).m
    d = Vec3(*p) - obj.location
    local = (r[0] * d.x + r[4] * d.y + r[8] * d.z, r[1] * d.x + r[5] * d.y + r[9] * d.z,
             r[2] * d.x + r[6] * d.y + r[10] * d.z)
    return tuple(c / (s if abs(s) > 1e-12 else 1.0) for c, s in zip(local, obj.scale))


@operator("mesh.fill", "Fill", "Make a face from the selected vertices (closing boundary loops).", shortcut="F",
          params=schema(object=OBJ))
def fill(ctx, object=None):
    obj, m = _mesh(ctx, object)
    em.fill(m)
    return _done(obj, "filled")


@operator("mesh.delete", "Delete",
          "Delete the selected VERT (vertices and their faces), EDGE, FACE or ONLY_FACES.",
          shortcut="X", destructive=True,
          params=schema(object=OBJ, type=enum("VERT", "EDGE", "FACE", "ONLY_FACES")))
def delete(ctx, object=None, type="VERT"):
    obj, m = _mesh(ctx, object)
    if not m.selected_verts and not m.selected_faces:
        raise ValueError("Nothing selected to delete")
    em.delete(m, type)
    return _done(obj, f"deleted {type.lower()}")


@operator("mesh.separate", "Separate", "Move the selected faces into a new object.", shortcut="P",
          params=schema(object=OBJ))
def separate(ctx, object=None):
    obj, m = _mesh(ctx, object)
    part = em.split_off(m)
    new = Object(obj.name, "MESH", part)
    new.location, new.rotation, new.scale = obj.location.copy(), obj.rotation.copy(), obj.scale.copy()
    new.materials = list(obj.materials)
    ctx.scene.link(new, select=False)
    events.emit("geometry", obj)
    return _done(obj, f"separated into {new.name}") | {"new_object": new.name}


@operator("mesh.normals_recalc", "Recalculate Normals",
          "Make face windings consistent and point the normals outward ('inside' for inward).",
          shortcut="Shift N", params=schema(object=OBJ, inside=BOOL))
def normals_recalc(ctx, object=None, inside=False):
    obj, m = _mesh(ctx, object)
    n = em.recalc_normals(m, inside)
    return _done(obj, f"flipped {n} faces")


@operator("mesh.flip_normals", "Flip Normals", "Reverse the selected faces.", params=schema(object=OBJ))
def flip_normals(ctx, object=None):
    obj, m = _mesh(ctx, object)
    em.flip_normals(m)
    return _done(obj, "flipped")


# -- booleans / UVs (native: Manifold, xatlas) ---------------------------------------------------
@operator("object.boolean", "Boolean",
          "Cut, join or intersect an object with another (both must be closed solids): DIFFERENCE carves "
          "the cutter out, UNION merges, INTERSECT keeps the overlap. The cutter is hidden afterwards "
          "unless hide_cutter is false. (For a live, editable cut use a Boolean modifier.)",
          params=schema(["cutter"], object=OBJ, cutter=described(STRING, "The other object"),
                        operation=enum("DIFFERENCE", "UNION", "INTERSECT"), hide_cutter=BOOL))
def object_boolean(ctx, cutter, object=None, operation="DIFFERENCE", hide_cutter=True):
    from . import geometry
    obj, m = _mesh(ctx, object)
    other, om = _mesh(ctx, cutter)
    if other is obj:
        raise ValueError("The cutter must be another object")
    geometry.boolean(m, om, operation, geometry.object_matrix_to(other, obj))
    if hide_cutter:
        other.visible = False
        events.emit("scene")
    return _done(obj, f"{operation.lower()} with {other.name}")
