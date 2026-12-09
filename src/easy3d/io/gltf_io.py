"""glTF 2.0 import / export (.glb and .gltf).

Import
* Node hierarchy with matrix or TRS transforms -> one object per mesh node, transform kept (shear
  dropped), Y-up converted to Z-up (geometry and transforms, so imported objects are not rotated 90 deg).
* Triangles, strips and fans; all primitives of a mesh are merged into one Easy3D mesh and welded at
  UV / normal seams (auto smooth needs connected faces). Sparse accessors are applied.
* UVs (TEXCOORD_0, with KHR_texture_transform applied and V flipped to Blender's convention).
* Materials: base colour, metallic, roughness, emissive (+ KHR_materials_emissive_strength), alpha,
  transmission, IOR, clear coat. glTF factors are linear, Easy3D colours are sRGB-ish. Textures become
  Image Texture nodes (base colour, metallic-roughness, normal, emissive, alpha) in the material's node
  tree; they point into the file (``path#image=N``) and are decoded on use, KTX2 / Basis Universal
  included (render/textures.py).
* Compressed files (EXT_meshopt_compression, KHR_mesh_quantization - the whole asset library, packed by
  gltfpack) are first unpacked with gltfpack itself (tools/bin/gltfpack.exe, or EASY3D_GLTFPACK).
  Draco is not supported.

Export: .glb (binary, default) or .gltf + .bin. Mesh objects only, world transform kept on the node,
flat or smooth normals split per corner like the viewport shows them, one material per object.
"""

import base64
import json
import math
import os
import shutil
import struct
import subprocess
import tempfile
from array import array

from ..core import modifiers
from ..core.mathutils import Mat4
from ..core.scene import Mesh, Object
from ..materials.material import Material
from .meshutil import YUP_TO_ZUP, ZUP_TO_YUP, corner_normals, decompose, triangulate_face, weld, yup_to_zup, zup_to_yup

COMPONENT = {5120: ("b", 1), 5121: ("B", 1), 5122: ("h", 2), 5123: ("H", 2), 5125: ("I", 4), 5126: ("f", 4)}
NORM_DIV = {5120: 127.0, 5121: 255.0, 5122: 32767.0, 5123: 65535.0}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT2": 4, "MAT3": 9, "MAT4": 16}
NEEDS_UNPACK = {"EXT_meshopt_compression", "KHR_mesh_quantization", "EXT_mesh_gpu_instancing"}


def _to_srgb(c):
    return max(0.0, c) ** (1.0 / 2.2)


def _to_linear(c):
    return max(0.0, c) ** 2.2


# =============================================================================
# Reading
# =============================================================================

def gltfpack_path():
    env = os.environ.get("EASY3D_GLTFPACK")
    if env and os.path.exists(env):
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    for up in (2, 3):   # src/easy3d/io -> repo root (dev checkout)
        root = here
        for _ in range(up):
            root = os.path.dirname(root)
        p = os.path.join(root, "tools", "bin", "gltfpack.exe" if os.name == "nt" else "gltfpack")
        if os.path.exists(p):
            return p
    return shutil.which("gltfpack")


def _read_container(path):
    """(json, binary chunk or None) for a .glb or .gltf."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] == b"glTF":
        version, length = struct.unpack_from("<II", data, 4)
        if version != 2:
            raise ValueError(f"{os.path.basename(path)}: glTF version {version} is not supported (need 2.0)")
        pos, doc, binary = 12, None, None
        while pos + 8 <= min(length, len(data)):
            clen, ctype = struct.unpack_from("<II", data, pos)
            chunk = data[pos + 8: pos + 8 + clen]
            if ctype == 0x4E4F534A:
                doc = json.loads(chunk.decode("utf-8"))
            elif ctype == 0x004E4942:
                binary = chunk
            pos += 8 + clen + (-clen % 4)
        if doc is None:
            raise ValueError(f"{os.path.basename(path)}: no JSON chunk")
        return doc, binary
    return json.loads(data.decode("utf-8-sig")), None


def _unpack_compressed(path):
    tool = gltfpack_path()
    if not tool:
        raise ValueError("This glTF is compressed (meshopt / quantized). Easy3D needs gltfpack to read it: "
                         "put gltfpack.exe in tools/bin or set EASY3D_GLTFPACK")
    tmp = tempfile.mkdtemp(prefix="easy3d_gltf_")
    out = os.path.join(tmp, "unpacked.glb")
    proc = subprocess.run([tool, "-i", path, "-o", out, "-noq", "-kn", "-km", "-ke"],
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not os.path.exists(out):
        shutil.rmtree(tmp, ignore_errors=True)
        raise ValueError(f"Could not unpack {os.path.basename(path)}: {(proc.stderr or proc.stdout).strip()[-300:]}")
    return out, tmp


def read_image(path, index):
    """Bytes and MIME type of image `index` inside a glTF file (embedded or data: URI)."""
    doc, binary = _read_container(path)
    img = doc.get("images", [])[index]
    mime = img.get("mimeType", "")
    uri = img.get("uri")
    if uri is not None:
        if not uri.startswith("data:"):
            raise ValueError("image is an external file, not embedded")
        head, data = uri.split(",", 1)
        return base64.b64decode(data), head[5:].split(";")[0] or mime
    reader = _Reader(path, doc, binary)
    view = doc["bufferViews"][img["bufferView"]]
    start = view.get("byteOffset", 0)
    return reader.buffer(view["buffer"])[start:start + view["byteLength"]], mime


class _Reader:
    def __init__(self, path, doc, binary):
        self.path, self.doc, self.binary = path, doc, binary
        self.folder = os.path.dirname(os.path.abspath(path))
        self._buffers = {}

    def buffer(self, i):
        if i not in self._buffers:
            b = self.doc["buffers"][i]
            uri = b.get("uri")
            if uri is None:
                if self.binary is None:
                    raise ValueError("buffer without uri and no GLB binary chunk")
                data = self.binary
            elif uri.startswith("data:"):
                data = base64.b64decode(uri.split(",", 1)[1])
            else:
                from urllib.parse import unquote
                p = os.path.normpath(os.path.join(self.folder, unquote(uri)))
                if not p.startswith(self.folder):
                    raise ValueError(f"buffer uri points outside the file's folder: {uri}")
                with open(p, "rb") as f:
                    data = f.read()
            self._buffers[i] = data
        return self._buffers[i]

    def _raw(self, view_index, offset, count, width, comp):
        fmt, size = COMPONENT[comp]
        view = self.doc["bufferViews"][view_index]
        data = self.buffer(view["buffer"])
        start = view.get("byteOffset", 0) + offset
        stride = view.get("byteStride") or size * width
        if stride == size * width:
            arr = array(fmt)
            arr.frombytes(data[start: start + count * stride])
            if arr.itemsize != size:
                raise ValueError("unexpected item size")
            return list(arr)
        out = []
        for k in range(count):
            out.extend(struct.unpack_from(f"<{width}{fmt}", data, start + k * stride))
        return out

    def accessor(self, i):
        """Flat list of values (width * count)."""
        acc = self.doc["accessors"][i]
        comp, count, width = acc["componentType"], acc["count"], WIDTH[acc["type"]]
        if "bufferView" in acc:
            values = self._raw(acc["bufferView"], acc.get("byteOffset", 0), count, width, comp)
        else:
            values = [0] * (count * width)
        sparse = acc.get("sparse")
        if sparse:
            n = sparse["count"]
            idx = sparse["indices"]
            ids = self._raw(idx["bufferView"], idx.get("byteOffset", 0), n, 1, idx["componentType"])
            val = sparse["values"]
            vals = self._raw(val["bufferView"], val.get("byteOffset", 0), n, width, comp)
            for k, target in enumerate(ids):
                values[target * width:(target + 1) * width] = vals[k * width:(k + 1) * width]
        if acc.get("normalized") and comp in NORM_DIV:
            d = NORM_DIV[comp]
            values = [max(-1.0, v / d) for v in values]
        return values, width


def _node_matrix(node):
    if "matrix" in node:
        m = node["matrix"]   # column-major
        return Mat4([m[0], m[4], m[8], m[12], m[1], m[5], m[9], m[13],
                     m[2], m[6], m[10], m[14], m[3], m[7], m[11], m[15]])
    t = node.get("translation", [0, 0, 0])
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    s = node.get("scale", [1, 1, 1])
    r = [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w),
         2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w),
         2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]
    return Mat4([r[0] * s[0], r[1] * s[1], r[2] * s[2], t[0],
                 r[3] * s[0], r[4] * s[1], r[5] * s[2], t[1],
                 r[6] * s[0], r[7] * s[1], r[8] * s[2], t[2],
                 0, 0, 0, 1])


def _texture_source(doc, info):
    """Image index behind a textureInfo, or None."""
    try:
        tex = doc["textures"][info["index"]]
    except (KeyError, IndexError, TypeError):
        return None
    ext = tex.get("extensions", {})
    for name in ("KHR_texture_basisu", "EXT_texture_webp", "EXT_texture_avif", "MSFT_texture_dds"):
        if name in ext and "source" in ext[name]:
            return ext[name]["source"]
    return tex.get("source")


def _uv_transform(info):
    """KHR_texture_transform of a textureInfo as a function on (u, v), or None."""
    tt = (info or {}).get("extensions", {}).get("KHR_texture_transform")
    if not tt:
        return None
    ox, oy = tt.get("offset", [0.0, 0.0])
    sx, sy = tt.get("scale", [1.0, 1.0])
    r = float(tt.get("rotation", 0.0))
    c, s = math.cos(r), math.sin(r)

    def fn(u, v):
        u, v = u * sx, v * sy
        return c * u + s * v + ox, -s * u + c * v + oy
    return fn


def _material_uv_transform(doc, i):
    if i is None:
        return None
    try:
        m = doc["materials"][i]
    except (KeyError, IndexError):
        return None
    pbr = m.get("pbrMetallicRoughness", {})
    for info in (pbr.get("baseColorTexture"), pbr.get("metallicRoughnessTexture"), m.get("normalTexture"),
                 m.get("emissiveTexture")):
        if info:
            return _uv_transform(info)
    return None


def _image_ref(source_path, doc, image_index):
    """What an Image Texture node stores: the image's own file (uri) or ``file#image=N``."""
    img = doc.get("images", [])[image_index]
    uri = img.get("uri")
    if uri and not uri.startswith("data:"):
        from urllib.parse import unquote
        folder = os.path.dirname(os.path.abspath(source_path))
        p = os.path.normpath(os.path.join(folder, unquote(uri)))
        return p
    return f"{os.path.abspath(source_path)}#image={image_index}"


def _texture_nodes(mat, doc, m, source_path):
    """Build the material's node tree from the glTF textures (only when it has any)."""
    pbr = m.get("pbrMetallicRoughness", {})
    infos = {"base": pbr.get("baseColorTexture"), "mr": pbr.get("metallicRoughnessTexture"),
             "normal": m.get("normalTexture"), "emissive": m.get("emissiveTexture")}
    if not any(infos.values()) or source_path is None:
        return
    tree = mat.node_tree
    bsdf = next(n for n in tree.nodes if n.type.idname == "principled_bsdf")
    x = -700

    def image(info, colorspace, y):
        src = _texture_source(doc, info)
        if src is None:
            return None
        node = tree.add_node("image_texture", x, y)
        node.values["image"] = _image_ref(source_path, doc, src)
        node.values["colorspace"] = colorspace
        sampler = doc.get("samplers", [{}])[doc["textures"][info["index"]].get("sampler", 0)] \
            if doc.get("samplers") and "sampler" in doc["textures"][info["index"]] else {}
        if sampler.get("magFilter") == 9728:
            node.values["interpolation"] = "Closest"
        return node

    def times(out_node, out_socket, factor, y):
        if abs(factor - 1.0) < 1e-6:
            return out_node, out_socket
        mn = tree.add_node("math", x + 300, y)
        mn.values.update(operation="MULTIPLY", **{"Value.1": float(factor)})
        tree.link(out_node, out_socket, mn, 0)
        return mn, 0

    base_factor = pbr.get("baseColorFactor", [1, 1, 1, 1])
    alpha_mode = m.get("alphaMode", "OPAQUE")
    if infos["base"]:
        img = image(infos["base"], "sRGB", 300)
        if img is not None:
            if any(abs(c - 1.0) > 1e-6 for c in base_factor[:3]):
                mix = tree.add_node("mix_color", x + 300, 300)
                mix.values.update(blend_type="MULTIPLY", Fac=1.0, B=[_to_srgb(c) for c in base_factor[:3]])
                tree.link(img, 0, mix, 1)
                tree.link(mix, 0, bsdf, 0)
            else:
                tree.link(img, 0, bsdf, 0)
            if alpha_mode != "OPAQUE":
                node, sock = times(img, 1, float(base_factor[3]), 150)
                if alpha_mode == "MASK":
                    cut = tree.add_node("math", x + 450, 150)
                    cut.values.update(operation="GREATER_THAN", **{"Value.1": float(m.get("alphaCutoff", 0.5))})
                    tree.link(node, sock, cut, 0)
                    node, sock = cut, 0
                tree.link(node, sock, bsdf, 4)
    if infos["mr"]:
        img = image(infos["mr"], "Non-Color", 0)
        if img is not None:
            sep = tree.add_node("separate_color", x + 300, 0)
            tree.link(img, 0, sep, 0)
            node, sock = times(sep, 1, float(pbr.get("roughnessFactor", 1.0)), -60)
            tree.link(node, sock, bsdf, 2)
            node, sock = times(sep, 2, float(pbr.get("metallicFactor", 1.0)), 60)
            tree.link(node, sock, bsdf, 1)
    if infos["normal"]:
        img = image(infos["normal"], "Non-Color", -300)
        if img is not None:
            nm = tree.add_node("normal_map", x + 300, -300)
            nm.values["Strength"] = float(infos["normal"].get("scale", 1.0))
            tree.link(img, 0, nm, 1)
            tree.link(nm, 0, bsdf, 5)
    if infos["emissive"]:
        img = image(infos["emissive"], "sRGB", -500)
        if img is not None:
            tree.link(img, 0, bsdf, 6)
            if mat.emission_strength <= 0:
                mat.emission_strength = 1.0


def _material(doc, i, cache, source_path=None):
    if i in cache:
        return cache[i]
    m = doc["materials"][i]
    pbr = m.get("pbrMetallicRoughness", {})
    mat = Material(m.get("name") or f"Material {i}")
    bc = pbr.get("baseColorFactor", [1, 1, 1, 1])
    mat.base_color = tuple(_to_srgb(c) for c in bc[:3])
    mat.alpha = float(bc[3]) if m.get("alphaMode", "OPAQUE") != "OPAQUE" else 1.0
    mat.metallic = float(pbr.get("metallicFactor", 1.0))
    mat.roughness = float(pbr.get("roughnessFactor", 1.0))
    if "baseColorTexture" in pbr and "baseColorFactor" not in pbr:
        mat.base_color = (0.8, 0.8, 0.8)   # texture-only colour: neutral until textures are supported
    if "metallicRoughnessTexture" in pbr:
        # factors multiply a texture we do not read yet: the texture usually holds the real values
        mat.metallic = mat.metallic if "metallicFactor" in pbr else 0.0
        mat.roughness = mat.roughness if "roughnessFactor" in pbr else 0.5
    em = m.get("emissiveFactor", [0, 0, 0])
    strength = m.get("extensions", {}).get("KHR_materials_emissive_strength", {}).get("emissiveStrength", 1.0)
    if any(em):
        peak = max(em)
        mat.emission = tuple(_to_srgb(c / peak) for c in em)
        mat.emission_strength = float(peak * strength)
    ext = m.get("extensions", {})
    if "KHR_materials_transmission" in ext:
        mat.transmission = float(ext["KHR_materials_transmission"].get("transmissionFactor", 0.0))
    if "KHR_materials_ior" in ext:
        mat.ior = float(ext["KHR_materials_ior"].get("ior", 1.5))
    if "KHR_materials_clearcoat" in ext:
        cc = ext["KHR_materials_clearcoat"]
        mat.coat_weight = float(cc.get("clearcoatFactor", 0.0))
        mat.coat_roughness = float(cc.get("clearcoatRoughnessFactor", 0.0))
    try:
        _texture_nodes(mat, doc, m, source_path)
    except (KeyError, IndexError, TypeError, StopIteration) as exc:   # malformed texture info: keep flat values
        from ..core import log
        log.warn(f"glTF material {mat.name}: textures skipped ({exc})")
    cache[i] = mat
    return mat


def load(path):
    """Read a glTF. Returns (objects, materials); nothing is linked into a scene."""
    doc, binary = _read_container(path)
    used = set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))
    tmp = None
    if "KHR_draco_mesh_compression" in used:
        raise ValueError(f"{os.path.basename(path)} uses Draco compression, which Easy3D cannot read yet")
    if used & NEEDS_UNPACK:
        unpacked, tmp = _unpack_compressed(path)
        try:
            doc, binary = _read_container(unpacked)
            # images keep their order through gltfpack, so nodes can point into the original file
            return _build(_Reader(unpacked, doc, binary), os.path.basename(path), path)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return _build(_Reader(path, doc, binary), os.path.basename(path), path)


def _build(reader, filename, source_path=None):
    doc = reader.doc
    nodes = doc.get("nodes", [])
    scene_index = doc.get("scene", 0)
    scenes = doc.get("scenes") or [{"nodes": [i for i in range(len(nodes))
                                              if not any(i in n.get("children", []) for n in nodes)]}]
    roots = scenes[min(scene_index, len(scenes) - 1)].get("nodes", [])
    to_zup, to_yup = YUP_TO_ZUP, ZUP_TO_YUP
    mat_cache, objects, mats = {}, [], []
    mesh_cache = {}

    def visit(i, parent, depth):
        if depth > 256:
            raise ValueError("node hierarchy too deep (cycle?)")
        node = nodes[i]
        world = parent @ _node_matrix(node)
        if "mesh" in node:
            obj = _mesh_object(reader, node, world, mat_cache, mesh_cache, source_path)
            if obj is not None:
                objects.append(obj)
                for m in obj.materials:
                    if m not in mats:
                        mats.append(m)
        for c in node.get("children", []):
            visit(c, world, depth + 1)

    for r in roots:
        visit(r, Mat4(), 0)
    if not objects:
        raise ValueError(f"{filename} has no meshes")
    for o in objects:
        # node transform in Z-up: C * M * C^-1, geometry is converted below with C
        loc, rot, scl = decompose(to_zup @ o._gltf_world @ to_yup)
        o.location, o.rotation, o.scale = loc, rot, scl
        del o._gltf_world
    return objects, mats


def _mesh_object(reader, node, world, mat_cache, mesh_cache, source_path=None):
    doc = reader.doc
    mi = node["mesh"]
    gmesh = doc["meshes"][mi]
    name = node.get("name") or gmesh.get("name") or f"Mesh {mi}"
    if mi in mesh_cache:
        verts, faces, mat_ids, face_uvs = mesh_cache[mi]
    else:
        positions, tris, mat_ids, tri_uvs = [], [], [], []
        any_uv = False
        for prim in gmesh.get("primitives", []):
            mode = prim.get("mode", 4)
            if mode not in (4, 5, 6) or "POSITION" not in prim.get("attributes", {}):
                continue
            pos, _ = reader.accessor(prim["attributes"]["POSITION"])
            base = len(positions)
            positions.extend(yup_to_zup(pos[k:k + 3]) for k in range(0, len(pos), 3))
            n = len(pos) // 3
            idx = reader.accessor(prim["indices"])[0] if "indices" in prim else list(range(n))
            if mode == 4:
                tri = [(idx[k], idx[k + 1], idx[k + 2]) for k in range(0, len(idx) - 2, 3)]
            elif mode == 5:
                tri = [((idx[k], idx[k + 1], idx[k + 2]) if k % 2 == 0 else (idx[k + 1], idx[k], idx[k + 2]))
                       for k in range(len(idx) - 2)]
            else:
                tri = [(idx[0], idx[k], idx[k + 1]) for k in range(1, len(idx) - 1)]
            tris.extend((a + base, b + base, c + base) for a, b, c in tri)
            uv = None
            if "TEXCOORD_0" in prim["attributes"]:
                raw, _ = reader.accessor(prim["attributes"]["TEXCOORD_0"])
                xf = _material_uv_transform(doc, prim.get("material"))
                uv = []
                for k in range(0, len(raw) - 1, 2):
                    u, v = (xf(raw[k], raw[k + 1]) if xf else (raw[k], raw[k + 1]))
                    uv.append((u, 1.0 - v))   # glTF V runs down the image, Blender's up
                any_uv = True
            for t in tri:
                tri_uvs.append(tuple(uv[i] if uv is not None and i < len(uv) else (0.0, 0.0) for i in t))
            if "material" in prim and prim["material"] not in mat_ids:
                mat_ids.append(prim["material"])
        if not tris:
            return None
        kept = []
        verts, faces = weld(positions, tris, kept=kept)
        face_uvs = [tri_uvs[k] for k in kept] if any_uv else None
        mesh_cache[mi] = (verts, faces, mat_ids, face_uvs)
    mesh = Mesh(verts, faces, gmesh.get("name") or name)
    mesh.uvs = list(face_uvs) if face_uvs is not None else None
    obj = Object(name, "MESH", mesh)
    obj.materials = [_material(doc, i, mat_cache, source_path) for i in mat_ids]
    obj._gltf_world = world
    return obj


# =============================================================================
# Writing
# =============================================================================

def save(path, objects, binary=None):
    """Export mesh objects. `binary` defaults to True for .glb, False for .gltf. Returns count."""
    meshes = [o for o in objects if isinstance(o.data, Mesh) and o.data.faces]
    if not meshes:
        raise ValueError("Nothing to export: no mesh objects with faces")
    if binary is None:
        binary = not path.lower().endswith(".gltf")
    blob = bytearray()
    views, accessors, gmeshes, gnodes, gmats, mat_index = [], [], [], [], [], {}

    def add_view(data, target):
        while len(blob) % 4:
            blob.append(0)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target})
        blob.extend(data)
        return len(views) - 1

    for o in meshes:
        mesh = modifiers.evaluated(o, render=True)   # exports carry the modifier results
        pts = [zup_to_yup(tuple(v)) for v in mesh.verts]
        normals = corner_normals([tuple(v) for v in mesh.verts], mesh.faces, mesh.smooth_angle)
        out_p, out_n, out_i, seen = [], [], [], {}
        for face, ns in zip(mesh.faces, normals):
            corner = []
            for v, n in zip(face, ns):
                ny = zup_to_yup(n)
                key = (v, round(ny[0], 4), round(ny[1], 4), round(ny[2], 4))
                k = seen.get(key)
                if k is None:
                    k = seen[key] = len(out_p)
                    out_p.append(pts[v])
                    out_n.append(ny)
                corner.append(k)
            for a, b, c in triangulate_face([pts[v] for v in face]):
                out_i.extend((corner[a], corner[b], corner[c]))
        pos = array("f", [c for p in out_p for c in p])
        nrm = array("f", [c for n in out_n for c in n])
        big = len(out_p) > 65535
        ind = array("I" if big else "H", out_i)
        lo = [min(p[i] for p in out_p) for i in range(3)]
        hi = [max(p[i] for p in out_p) for i in range(3)]
        accessors.append({"bufferView": add_view(pos.tobytes(), 34962), "componentType": 5126,
                          "count": len(out_p), "type": "VEC3", "min": lo, "max": hi})
        accessors.append({"bufferView": add_view(nrm.tobytes(), 34962), "componentType": 5126,
                          "count": len(out_n), "type": "VEC3"})
        accessors.append({"bufferView": add_view(ind.tobytes(), 34963), "componentType": 5125 if big else 5123,
                          "count": len(out_i), "type": "SCALAR"})
        prim = {"attributes": {"POSITION": len(accessors) - 3, "NORMAL": len(accessors) - 2},
                "indices": len(accessors) - 1, "mode": 4}
        m = o.material()
        if m is not None:
            if id(m) not in mat_index:
                mat_index[id(m)] = len(gmats)
                gm = {"name": m.name, "pbrMetallicRoughness": {
                    "baseColorFactor": [*(_to_linear(c) for c in m.base_color), float(m.alpha)],
                    "metallicFactor": float(m.metallic), "roughnessFactor": float(m.roughness)}}
                if m.alpha < 1.0:
                    gm["alphaMode"] = "BLEND"
                if m.emission_strength > 0 and any(m.emission):
                    em = [_to_linear(c) * m.emission_strength for c in m.emission]
                    peak = max(em)
                    gm["emissiveFactor"] = [c / max(peak, 1.0) for c in em]
                    if peak > 1.0:
                        gm.setdefault("extensions", {})["KHR_materials_emissive_strength"] = {
                            "emissiveStrength": peak}
                gmats.append(gm)
            prim["material"] = mat_index[id(m)]
        gmeshes.append({"name": mesh.name, "primitives": [prim]})
        loc, rot, scl = o.location, o.rotation, o.scale
        mw = ZUP_TO_YUP @ Mat4.compose(loc, rot, scl) @ YUP_TO_ZUP
        a = mw.m
        gnodes.append({"name": o.name, "mesh": len(gmeshes) - 1,
                       "matrix": [a[0], a[4], a[8], a[12], a[1], a[5], a[9], a[13],
                                  a[2], a[6], a[10], a[14], a[3], a[7], a[11], a[15]]})

    doc = {"asset": {"version": "2.0", "generator": "Easy3D"}, "scene": 0,
           "scenes": [{"nodes": list(range(len(gnodes)))}], "nodes": gnodes, "meshes": gmeshes,
           "accessors": accessors, "bufferViews": views, "buffers": [{"byteLength": len(blob)}]}
    if gmats:
        doc["materials"] = gmats
    if any("extensions" in m for m in gmats):
        doc["extensionsUsed"] = ["KHR_materials_emissive_strength"]
    if binary:
        js = json.dumps(doc, separators=(",", ":")).encode("utf-8")
        js += b" " * (-len(js) % 4)
        bin_ = bytes(blob) + b"\0" * (-len(blob) % 4)
        total = 12 + 8 + len(js) + 8 + len(bin_)
        with open(path, "wb") as f:
            f.write(struct.pack("<III", 0x46546C67, 2, total))
            f.write(struct.pack("<II", len(js), 0x4E4F534A) + js)
            f.write(struct.pack("<II", len(bin_), 0x004E4942) + bin_)
    else:
        bin_name = os.path.splitext(os.path.basename(path))[0] + ".bin"
        doc["buffers"][0]["uri"] = bin_name
        with open(os.path.join(os.path.dirname(os.path.abspath(path)), bin_name), "wb") as f:
            f.write(bytes(blob))
        with open(path, "w", encoding="utf-8") as f:
            json.dump(doc, f, indent=1)
    return len(meshes)

