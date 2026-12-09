"""Wavefront OBJ (+ MTL) import / export.

OBJ is Y-up by convention (Blender's default export: -Z forward, Y up); Easy3D is Z-up, so positions
are converted both ways. Import: one object per `o` (or `g` when a file has no `o`), n-gons kept,
negative indices, `usemtl` / `mtllib` diffuse colour. Export: world-space positions, one `o` per mesh
object, per-corner normals from the auto smooth angle, an .mtl with the material values.
"""

import os

from ..core import modifiers
from ..core.scene import Mesh, Object
from ..materials.material import Material
from .meshutil import corner_normals, yup_to_zup, zup_to_yup


def _parse_mtl(path):
    mats, cur, has_pr = {}, None, set()
    if not os.path.exists(path):
        return mats
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            parts = line.split()
            if not parts:
                continue
            key = parts[0].lower()
            if key == "newmtl":
                cur = Material(" ".join(parts[1:]) or "Material")
                mats[cur.name] = cur
            elif cur is None:
                continue
            elif key == "kd" and len(parts) >= 4:
                cur.base_color = tuple(float(v) for v in parts[1:4])
            elif key == "ke" and len(parts) >= 4:
                cur.emission = tuple(float(v) for v in parts[1:4])
                cur.emission_strength = 1.0 if any(cur.emission) else 0.0
            elif key == "d" and len(parts) >= 2:
                cur.alpha = float(parts[1])
            elif key == "tr" and len(parts) >= 2:
                cur.alpha = 1.0 - float(parts[1])
            elif key == "pr" and len(parts) >= 2:     # PBR extension, wins over Ns
                cur.roughness = float(parts[1])
                has_pr.add(cur.name)
            elif key == "pm" and len(parts) >= 2:
                cur.metallic = float(parts[1])
            elif key == "ns" and len(parts) >= 2 and cur.name not in has_pr:
                # Phong exponent 0..1000 -> roughness (rough approximation, Blender's mapping)
                cur.roughness = max(0.0, min(1.0, 1.0 - (float(parts[1]) / 1000.0) ** 0.5))
    return mats


def load(path):
    """Read an OBJ file. Returns (objects, materials) - nothing is linked into a scene."""
    folder = os.path.dirname(os.path.abspath(path))
    positions = []
    groups = []           # [name, {global vertex index -> local}, local verts, faces, material]
    library = {}
    current = None
    current_mat = None
    has_o = False
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    has_o = any(l.startswith("o ") for l in lines)

    def start(name):
        nonlocal current
        current = [name, {}, [], [], None]   # material: its first usemtl, or the active one at its first face
        groups.append(current)

    for line in lines:
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        key = parts[0]
        if key == "v" and len(parts) >= 4:
            positions.append(yup_to_zup((float(parts[1]), float(parts[2]), float(parts[3]))))
        elif key == "f" and len(parts) >= 4:
            if current is None:
                start(os.path.splitext(os.path.basename(path))[0] or "Object")
            if current[4] is None:
                current[4] = current_mat
            face = []
            for token in parts[1:]:
                i = int(token.split("/")[0])
                i = i - 1 if i > 0 else len(positions) + i
                if not 0 <= i < len(positions):
                    raise ValueError(f"{os.path.basename(path)}: face uses vertex {token} that does not exist")
                local = current[1].get(i)
                if local is None:
                    local = current[1][i] = len(current[2])
                    current[2].append(positions[i])
                face.append(local)
            if len(set(face)) >= 3:
                current[3].append(tuple(face))
        elif key == "o" or (key == "g" and not has_o):
            start(" ".join(parts[1:]) or "Object")
        elif key == "usemtl":
            current_mat = " ".join(parts[1:])
            if current is not None and current[4] is None:
                current[4] = current_mat
        elif key == "mtllib":
            for name in [" ".join(parts[1:])] + parts[1:]:
                p = os.path.join(folder, name)
                if os.path.exists(p):
                    library.update(_parse_mtl(p))
                    break

    objects, used = [], []
    for name, _, verts, faces, mat_name in groups:
        if not faces:
            continue
        obj = Object(name, "MESH", Mesh(verts, faces, name))
        mat = library.get(mat_name)
        if mat is not None:
            obj.materials.append(mat)
            if mat not in used:
                used.append(mat)
        objects.append(obj)
    if not objects:
        raise ValueError(f"{os.path.basename(path)} has no faces")
    return objects, used


def _fmt(x):
    s = f"{x:.6f}".rstrip("0").rstrip(".")
    return s if s not in ("-0", "") else "0"


def save(path, objects):
    """Write mesh objects (world space) to an OBJ + MTL next to it. Returns the number written."""
    meshes = [o for o in objects if isinstance(o.data, Mesh) and o.data.faces]
    if not meshes:
        raise ValueError("Nothing to export: no mesh objects with faces")
    mtl_path = os.path.splitext(path)[0] + ".mtl"
    mats = []
    for o in meshes:
        m = o.material()
        if m is not None and m not in mats:
            mats.append(m)
    vbase = nbase = 1
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("# Easy3D OBJ export (Y up)\n")
        if mats:
            f.write(f"mtllib {os.path.basename(mtl_path)}\n")
        for o in meshes:
            mesh, mw = modifiers.evaluated(o, render=True), o.matrix_world()
            world = [tuple(mw.transform3(v)) for v in mesh.verts]
            f.write(f"o {o.name}\n")
            for p in world:
                x, y, z = zup_to_yup(p)
                f.write(f"v {_fmt(x)} {_fmt(y)} {_fmt(z)}\n")
            normals = corner_normals(world, mesh.faces, mesh.smooth_angle)
            nindex, nlist, face_n = {}, [], []
            for corners in normals:
                ids = []
                for n in corners:
                    key = (round(n[0], 5), round(n[1], 5), round(n[2], 5))
                    if key not in nindex:
                        nindex[key] = len(nlist)
                        nlist.append(key)
                    ids.append(nindex[key])
                face_n.append(ids)
            for n in nlist:
                x, y, z = zup_to_yup(n)
                f.write(f"vn {_fmt(x)} {_fmt(y)} {_fmt(z)}\n")
            m = o.material()
            if m is not None:
                f.write(f"usemtl {m.name}\n")
            f.write("s off\n")
            for face, ns in zip(mesh.faces, face_n):
                f.write("f " + " ".join(f"{vbase + v}//{nbase + n}" for v, n in zip(face, ns)) + "\n")
            vbase += len(world)
            nbase += len(nlist)
    if mats:
        with open(mtl_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Easy3D MTL export\n")
            for m in mats:
                r, g, b = m.base_color
                e = [c * m.emission_strength for c in m.emission]
                f.write(f"\nnewmtl {m.name}\nKd {_fmt(r)} {_fmt(g)} {_fmt(b)}\nKa 0 0 0\nKs 0.5 0.5 0.5\n"
                        f"Ns {_fmt(1000.0 * (1.0 - m.roughness) ** 2)}\nKe {_fmt(e[0])} {_fmt(e[1])} {_fmt(e[2])}\n"
                        f"d {_fmt(m.alpha)}\nPr {_fmt(m.roughness)}\nPm {_fmt(m.metallic)}\nillum 2\n")
    return len(meshes)

