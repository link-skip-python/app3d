"""Booleans (Manifold) and automatic UVs (xatlas) for Easy3D meshes, through the native core.

Booleans come back as triangles tagged with the face they were cut from; ``_polygons`` stitches the
triangles of each source face back into n-gons (one per piece without holes), so a cube minus a
cylinder keeps its quads where they were not touched.
"""

from .mathutils import Mat4, Vec3
from .native import HAS_NATIVE, core

OPS = {"UNION": 0, "DIFFERENCE": 1, "INTERSECT": 2}


def available():
    return HAS_NATIVE and hasattr(core, "mesh_boolean")


def _need():
    if not available():
        raise RuntimeError("booleans and UV unwrapping need the native core (easy3d._core)")


def _input(mesh, matrix=None):
    from .uvs import valid
    verts = [tuple(matrix.transform3(v)) if matrix is not None else (v.x, v.y, v.z) for v in mesh.verts]
    faces = [list(f) for f in mesh.faces]
    uvs = [tuple(uv) for c in mesh.uvs for uv in c] if valid(mesh) else None
    return verts, faces, uvs


def _flips(m):
    """True when a matrix mirrors (negative determinant): faces must be reversed."""
    a = m.m
    det = (a[0] * (a[5] * a[10] - a[6] * a[9]) - a[1] * (a[4] * a[10] - a[6] * a[8])
           + a[2] * (a[4] * a[9] - a[5] * a[8]))
    return det < 0


def boolean(mesh, cutter, operation="DIFFERENCE", cutter_matrix=None):
    """Replace `mesh` with mesh <operation> cutter. `cutter_matrix` takes the cutter's vertices
    into the mesh's space. Returns the mesh."""
    from . import editmesh as em
    _need()
    op = OPS.get(operation.upper())
    if op is None:
        raise ValueError("operation: UNION, DIFFERENCE or INTERSECT")
    av, af, auv = _input(mesh)
    bv, bf, buv = _input(cutter, cutter_matrix)
    if cutter_matrix is not None and _flips(cutter_matrix):
        bf = [f[::-1] for f in bf]
        if buv is not None:   # corners reversed per face
            out, k = [], 0
            for f in cutter.faces:
                out.extend(buv[k:k + len(f)][::-1])
                k += len(f)
            buv = out
    if (auv is None) != (buv is None):   # one has UVs: give the other zeros so both carry them
        if auv is None:
            auv = [(0.0, 0.0)] * sum(len(f) for f in af)
        else:
            buv = [(0.0, 0.0)] * sum(len(f) for f in bf)
    try:
        r = core.mesh_boolean(av, af, auv, bv, bf, buv, op)
    except RuntimeError as exc:
        raise ValueError(str(exc)) from None
    flat = r["verts"]
    verts = [Vec3(flat[i], flat[i + 1], flat[i + 2]) for i in range(0, len(flat), 3)]
    faces, uvs = _polygons(r["tris"], r["tri_uvs"] if auv is not None else None, r["face_ids"])
    em._set(mesh, verts, faces, uvs)
    return mesh


def _polygons(tris, tri_uvs, face_ids):
    """Triangles grouped by source face -> polygons (each connected piece without holes becomes one
    n-gon, others stay triangles). UVs per corner follow."""
    groups = {}
    for t in range(len(tris) // 3):
        groups.setdefault(face_ids[t], []).append(t)
    faces, uvs = [], []
    for ts in groups.values():
        for piece in _pieces(tris, ts):
            loop = _outline(tris, piece)
            corner_uv = {}
            if tri_uvs:
                for t in piece:
                    for k in range(3):
                        corner_uv.setdefault(tris[3 * t + k], (tri_uvs[6 * t + 2 * k], tri_uvs[6 * t + 2 * k + 1]))
            if loop is not None:
                faces.append(tuple(loop))
                uvs.append([corner_uv[v] for v in loop] if tri_uvs else None)
            else:
                for t in piece:
                    tri = tuple(tris[3 * t:3 * t + 3])
                    faces.append(tri)
                    uvs.append([(tri_uvs[6 * t + 2 * k], tri_uvs[6 * t + 2 * k + 1]) for k in range(3)] if tri_uvs else None)
    return faces, (uvs if tri_uvs else None)


def _pieces(tris, ts):
    """Edge-connected components of triangles."""
    by_edge = {}
    for t in ts:
        for k in range(3):
            a, b = tris[3 * t + k], tris[3 * t + (k + 1) % 3]
            by_edge.setdefault((min(a, b), max(a, b)), []).append(t)
    seen, out = set(), []
    for t in ts:
        if t in seen:
            continue
        comp, stack = [], [t]
        seen.add(t)
        while stack:
            u = stack.pop()
            comp.append(u)
            for k in range(3):
                a, b = tris[3 * u + k], tris[3 * u + (k + 1) % 3]
                for w in by_edge[(min(a, b), max(a, b))]:
                    if w not in seen:
                        seen.add(w)
                        stack.append(w)
        out.append(comp)
    return out


def _outline(tris, piece):
    """The single boundary loop of a set of triangles, or None (holes, pinches)."""
    if len(piece) == 1:
        t = piece[0]
        return list(tris[3 * t:3 * t + 3])
    directed = set()
    for t in piece:
        for k in range(3):
            directed.add((tris[3 * t + k], tris[3 * t + (k + 1) % 3]))
    boundary = {a: b for a, b in directed if (b, a) not in directed}
    if len(boundary) != len({b for b in boundary.values()}):
        return None
    start = next(iter(boundary))
    loop, v = [start], boundary[start]
    while v != start:
        if v not in boundary or len(loop) > len(boundary):
            return None
        loop.append(v)
        v = boundary[v]
    return loop if len(loop) == len(boundary) else None


def object_matrix_to(obj, target):
    """Matrix taking `obj`'s local coordinates into `target`'s local coordinates."""
    return target.matrix_world().inverted() @ obj.matrix_world()


def unwrap(mesh, padding=2, resolution=1024):
    """Charts + packing by xatlas; sets the mesh's UV map. Returns the chart count."""
    _need()
    verts, faces, _ = _input(mesh)
    if any(len(f) > 255 for f in faces):
        raise ValueError("faces with more than 255 corners cannot be unwrapped")
    r = core.uv_unwrap(verts, faces, int(padding), int(resolution))
    flat, uvs, k = r["uvs"], [], 0
    for f in faces:
        uvs.append(tuple((flat[2 * (k + i)], flat[2 * (k + i) + 1]) for i in range(len(f))))
        k += len(f)
    mesh.uvs = uvs
    mesh.touch()
    return r["charts"]


__all__ = ["available", "boolean", "unwrap", "object_matrix_to", "Mat4"]


def voxel_remesh(mesh, voxel_size):
    """Rebuild a closed mesh as an even triangle mesh with edges about `voxel_size` long (UVs are
    dropped: the surface is new). Returns the new face count."""
    if not (HAS_NATIVE and hasattr(core, "voxel_remesh")):
        raise RuntimeError("voxel remesh needs the native core (easy3d._core)")
    verts, faces, _ = _input(mesh)
    r = core.voxel_remesh(verts, faces, float(voxel_size))
    v = r["verts"]
    t = r["tris"]
    from . import editmesh as em
    from .mathutils import Vec3
    em._set(mesh, [Vec3(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)],
            [(t[i], t[i + 1], t[i + 2]) for i in range(0, len(t), 3)], None, compact=False)
    mesh.uvs = None
    mesh.selected_verts, mesh.selected_faces = set(), set()
    return len(mesh.faces)
