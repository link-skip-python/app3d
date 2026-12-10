"""Material slots per face (Blender's material index).

``Mesh.face_material[i]`` is the slot of face i: it renders with ``obj.materials[slot]``. Without it
(None, or a list that no longer matches the faces) the whole mesh uses the object's active material,
as before. Renderers draw a mesh with several slots as one submesh per slot (``parts``); the
submeshes are cached per mesh until its geometry or slots change, so they upload once.
"""

import weakref

from .scene import Mesh


def valid(mesh):
    fm = getattr(mesh, "face_material", None)
    return fm is not None and len(fm) == len(mesh.faces)


def slot_material(obj, slot):
    mats = obj.materials
    return mats[slot] if 0 <= slot < len(mats) else obj.material()


_cache = weakref.WeakKeyDictionary()   # mesh -> (signature, [(slot, submesh)] or None)


def split(mesh):
    """[(slot, submesh)] of a mesh whose faces use more than one slot, else None."""
    from . import uvs
    if not valid(mesh):
        return None
    fm = mesh.face_material
    sig = (mesh.version, len(mesh.verts), len(mesh.faces), hash(tuple(fm)), mesh.smooth_angle,
           uvs.valid(mesh), mesh.colors_valid())
    hit = _cache.get(mesh)
    if hit is not None and hit[0] == sig:
        return hit[1]
    slots = sorted(set(fm))
    parts = None
    if len(slots) > 1:
        parts = []
        has_uv, has_col = uvs.valid(mesh), mesh.colors_valid()
        for s in slots:
            remap, verts, faces, face_uv = {}, [], [], []
            for i, slot in enumerate(fm):
                if slot != s:
                    continue
                nf = []
                for v in mesh.faces[i]:
                    if v not in remap:
                        remap[v] = len(verts)
                        verts.append(mesh.verts[v])
                    nf.append(remap[v])
                faces.append(tuple(nf))
                if has_uv:
                    face_uv.append(mesh.uvs[i])
            sub = Mesh(name=f"{mesh.name}.{s}")
            sub.verts, sub.faces = verts, faces
            sub.uvs = face_uv if has_uv else None
            if has_col:
                order = sorted(remap, key=remap.get)
                sub.vertex_colors = [mesh.vertex_colors[v] for v in order]
            sub.smooth_angle = mesh.smooth_angle
            parts.append((s, sub))
    _cache[mesh] = (sig, parts)
    return parts


def parts(obj, mesh):
    """[(material or None, mesh)] to draw: one per slot the faces use."""
    if not valid(mesh):
        return [(obj.material(), mesh)]
    pieces = split(mesh)
    if pieces is None:
        return [(slot_material(obj, mesh.face_material[0] if mesh.face_material else 0), mesh)]
    return [(slot_material(obj, s), sub) for s, sub in pieces]


def carry(old_faces, old_slots, new_faces, old_vert_count=None):
    """Slots for a new face list made from an old one (Edit Mode operations): a face with the same
    vertices keeps its slot, else the face at its index keeps that one's (operations rewrite faces in
    place and append new ones); appended faces take the slot of the faces they share new vertices
    with (extruded sides take the extruded face's), else of any neighbour, else 0."""
    if old_slots is None or len(old_slots) != len(old_faces):
        return None
    exact = {frozenset(f): s for f, s in zip(old_faces, old_slots)}
    out = []
    for i, f in enumerate(new_faces):
        s = exact.get(frozenset(f))
        if s is None and i < len(old_faces):
            s = old_slots[i]
        out.append(s)
    fresh = old_vert_count if old_vert_count is not None else 1 + max((v for f in old_faces for v in f), default=-1)
    by_vert = {}
    for f, s in zip(new_faces, out):
        if s is not None:
            for v in f:
                by_vert.setdefault(v, []).append(s)
    for i, f in enumerate(new_faces):
        if out[i] is not None:
            continue
        for only_new in (True, False):
            votes = {}
            for v in f:
                if only_new and v < fresh:
                    continue
                for t in by_vert.get(v, ()):
                    votes[t] = votes.get(t, 0) + 1
            if votes:
                out[i] = max(sorted(votes), key=votes.get)
                break
        if out[i] is None:
            out[i] = 0
    return out
