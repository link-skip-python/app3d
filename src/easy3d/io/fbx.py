"""Binary FBX reader (FBX 7.x, as written by 3ds Max / Maya / Blender).

``read(path)`` returns the node tree; ``Scene(path)`` interprets what Easy3D uses: meshes (positions,
polygons, UVs, normals, materials), the skeleton (limb nodes with their rest transforms), skin weights
(clusters) and blend shapes, joined by the file's Connections. No Autodesk SDK needed.
"""

from __future__ import annotations

import math
import struct
import zlib

MAGIC = b"Kaydara FBX Binary  \x00"


class Node:
    __slots__ = ("name", "props", "children")

    def __init__(self, name, props, children):
        self.name, self.props, self.children = name, props, children

    def find(self, name):
        return next((c for c in self.children if c.name == name), None)

    def all(self, name):
        return [c for c in self.children if c.name == name]

    def value(self, name, default=None):
        c = self.find(name)
        return c.props[0] if c is not None and c.props else default

    def __repr__(self):
        return f"Node({self.name}, {[p if not isinstance(p, (list, bytes)) else type(p).__name__ for p in self.props][:4]}, {len(self.children)} children)"


_ARRAY = {b"f": ("f", 4), b"d": ("d", 8), b"l": ("q", 8), b"i": ("i", 4), b"b": ("?", 1)}


def _prop(data, pos):
    t = data[pos:pos + 1]
    pos += 1
    if t == b"Y":
        return struct.unpack_from("<h", data, pos)[0], pos + 2
    if t == b"C":
        return bool(data[pos]), pos + 1
    if t == b"I":
        return struct.unpack_from("<i", data, pos)[0], pos + 4
    if t == b"F":
        return struct.unpack_from("<f", data, pos)[0], pos + 4
    if t == b"D":
        return struct.unpack_from("<d", data, pos)[0], pos + 8
    if t == b"L":
        return struct.unpack_from("<q", data, pos)[0], pos + 8
    if t in (b"S", b"R"):
        n = struct.unpack_from("<I", data, pos)[0]
        raw = bytes(data[pos + 4:pos + 4 + n])
        return (raw.decode("utf-8", "replace") if t == b"S" else raw), pos + 4 + n
    if t in _ARRAY:
        count, enc, clen = struct.unpack_from("<III", data, pos)
        pos += 12
        raw = bytes(data[pos:pos + clen])
        if enc == 1:
            raw = zlib.decompress(raw)
        code, _size = _ARRAY[t]
        return list(struct.unpack(f"<{count}{code}", raw[:count * _size])), pos + clen
    raise ValueError(f"FBX: unknown property type {t!r} at {pos - 1}")


def _node(data, pos, wide):
    if wide:
        end, nprops, _plen = struct.unpack_from("<QQQ", data, pos)
        pos += 24
    else:
        end, nprops, _plen = struct.unpack_from("<III", data, pos)
        pos += 12
    nlen = data[pos]
    pos += 1
    if end == 0:
        return None, pos + nlen
    name = bytes(data[pos:pos + nlen]).decode("ascii", "replace")
    pos += nlen
    props = []
    for _ in range(nprops):
        v, pos = _prop(data, pos)
        props.append(v)
    children = []
    sentinel = 25 if wide else 13
    while pos < end:
        if end - pos == sentinel and not any(data[pos:end]):
            pos = end
            break
        child, pos = _node(data, pos, wide)
        if child is None:
            break
        children.append(child)
    return Node(name, props, children), end


def read(path):
    """The root Node of a binary FBX file (its children are the top-level sections)."""
    with open(path, "rb") as f:
        data = memoryview(f.read())
    if bytes(data[:21]) != MAGIC:
        raise ValueError(f"{path}: not a binary FBX file (ASCII FBX is not supported)")
    version = struct.unpack_from("<I", data, 23)[0]
    wide = version >= 7500
    pos, top = 27, []
    while pos < len(data) - 13:
        node, pos = _node(data, pos, wide)
        if node is None:
            break
        top.append(node)
    root = Node("", [], top)
    root.props = [version]
    return root


# -- interpretation ---------------------------------------------------------------------------------
def _props70(node):
    """A node's Properties70 as {name: values}."""
    out = {}
    p = node.find("Properties70")
    for c in (p.children if p is not None else []):
        if c.props:
            out[c.props[0]] = c.props[4:] if len(c.props) > 4 else []
    return out


def _clean(name):
    """'Model::Bip01 Spine' / 'Bip01 Spine\\x00\\x01Model' -> 'Bip01 Spine'."""
    if "\x00\x01" in name:
        name = name.split("\x00\x01")[0]
    return name.split("::", 1)[-1]


def euler_xyz_matrix(rx, ry, rz):
    """FBX eRotationOrder XYZ (degrees): R = Rz * Ry * Rx, column vectors, as a row-major 3x3."""
    x, y, z = (math.radians(a) for a in (rx, ry, rz))
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return [[cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
            [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
            [-sy, cy * sx, cy * cx]]


def _m3mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


class Model:
    """A transform node: a mesh holder, a bone (LimbNode) or a null."""

    def __init__(self, uid, name, kind, p70):
        self.uid, self.name, self.kind = uid, name, kind
        self.translation = tuple(p70.get("Lcl Translation", (0.0, 0.0, 0.0)))
        self.rotation = tuple(p70.get("Lcl Rotation", (0.0, 0.0, 0.0)))
        self.scaling = tuple(p70.get("Lcl Scaling", (1.0, 1.0, 1.0)))
        self.pre_rotation = tuple(p70.get("PreRotation", (0.0, 0.0, 0.0)))
        self.post_rotation = tuple(p70.get("PostRotation", (0.0, 0.0, 0.0)))
        # offset of the geometry inside its node (3ds Max object offset), not inherited by children
        self.geo_translation = tuple(p70.get("GeometricTranslation", (0.0, 0.0, 0.0)))
        self.geo_rotation = tuple(p70.get("GeometricRotation", (0.0, 0.0, 0.0)))
        self.geo_scaling = tuple(p70.get("GeometricScaling", (1.0, 1.0, 1.0)))
        self.parent = None
        self.children = []

    def local_matrix(self):
        """4x4 row-major local transform: T * Rpre * R * Rpost^-1 * S (pivots ignored)."""
        r = _m3mul(euler_xyz_matrix(*self.pre_rotation), euler_xyz_matrix(*self.rotation))
        post = euler_xyz_matrix(*self.post_rotation)
        r = _m3mul(r, [[post[j][i] for j in range(3)] for i in range(3)])
        s = self.scaling
        m = [[r[i][j] * s[j] for j in range(3)] for i in range(3)]
        t = self.translation
        return [m[0] + [t[0]], m[1] + [t[1]], m[2] + [t[2]], [0.0, 0.0, 0.0, 1.0]]

    def geometry_matrix(self):
        """4x4 world matrix of the geometry this node holds (its world matrix times the geometric
        offset)."""
        r = euler_xyz_matrix(*self.geo_rotation)
        s, t = self.geo_scaling, self.geo_translation
        g = [[r[i][0] * s[0], r[i][1] * s[1], r[i][2] * s[2], t[i]] for i in range(3)] + [[0.0, 0.0, 0.0, 1.0]]
        return _m4mul(self.world_matrix(), g)

    def world_matrix(self):
        m = self.local_matrix()
        p = self.parent
        while p is not None:
            m = _m4mul(p.local_matrix(), m)
            p = p.parent
        return m


def _m4mul(a, b):
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)] for i in range(4)]


class Mesh:
    def __init__(self, uid, name):
        self.uid, self.name = uid, name
        self.positions = []          # [(x, y, z)]
        self.polygons = []           # [[vertex index, ...]]
        self.uvs = []                # per polygon corner (u, v), same order as polygons flattened, or []
        self.normals = []            # per polygon corner, or []
        self.poly_material = []      # material index per polygon
        self.materials = []          # names
        self.model = None            # the Model holding it
        self.skin = {}               # bone name -> (indices, weights)
        self.bind = {}               # bone name -> 4x4 bind (TransformLink) world matrix
        self.bind_mesh = None        # 4x4 world matrix of the geometry at bind time (skinned meshes)
        self.shapes = {}             # blend shape name -> {vertex index: (dx, dy, dz)}


def _layer(geom, name, key, index_key):
    """Per polygon corner values of a LayerElement (UV / Normal), or []."""
    el = geom.find(name)
    if el is None:
        return [], None
    mapping = el.value("MappingInformationType", "")
    ref = el.value("ReferenceInformationType", "")
    values = el.value(key, [])
    idx = el.value(index_key, None) if ref in ("IndexToDirect", "Index") else None
    return (values, idx, mapping), mapping


class Scene:
    """What a FBX file holds, ready for import."""

    def __init__(self, path):
        self.root = read(path)
        self.version = self.root.props[0]
        gs = self.root.find("GlobalSettings")
        g = _props70(gs) if gs is not None else {}
        self.up_axis = int(g.get("UpAxis", [1])[0]) if g.get("UpAxis") else 1
        self.unit_scale = float(g.get("UnitScaleFactor", [1.0])[0]) if g.get("UnitScaleFactor") else 1.0
        objects = self.root.find("Objects")
        conns = self.root.find("Connections")
        self.models, self.meshes = {}, {}
        geoms, deformers, mats, shapes = {}, {}, {}, {}
        for n in objects.children:
            uid = n.props[0]
            name = _clean(n.props[1]) if len(n.props) > 1 else ""
            kind = n.props[2] if len(n.props) > 2 else ""
            if n.name == "Model":
                self.models[uid] = Model(uid, name, kind, _props70(n))
            elif n.name == "Geometry" and kind == "Mesh":
                geoms[uid] = n
            elif n.name == "Geometry" and kind == "Shape":
                shapes[uid] = (name, n)
            elif n.name == "Deformer":
                deformers[uid] = (name, kind, n)
            elif n.name == "Material":
                mats[uid] = name
        links = []
        for c in (conns.children if conns is not None else []):
            if c.name == "C" and len(c.props) >= 3:
                links.append((c.props[0], c.props[1], c.props[2]))
        parent_of = {}
        for kind, child, parent in links:
            if kind == "OO":
                parent_of.setdefault(child, []).append(parent)
        for uid, m in self.models.items():
            for p in parent_of.get(uid, []):
                if p in self.models:
                    m.parent = self.models[p]
                    self.models[p].children.append(m)
        for uid, g in geoms.items():
            mesh = self._mesh(uid, g)
            for p in parent_of.get(uid, []):
                if p in self.models:
                    mesh.model = self.models[p]
                    mesh.name = mesh.model.name
                    mesh.materials = [mats[c] for k, c, pp in links if pp == p and c in mats]
            self.meshes[uid] = mesh
        # skins: Deformer Skin -> Geometry; Cluster -> Skin; LimbNode Model -> Cluster
        for uid, (name, kind, n) in deformers.items():
            if kind != "Cluster":
                continue
            skin = next((p for p in parent_of.get(uid, []) if p in deformers), None)
            geom = next((p for p in parent_of.get(skin, []) if p in self.meshes), None) if skin else None
            bone = next((self.models[c] for k, c, p in links if p == uid and c in self.models), None)
            if geom is None or bone is None:
                continue
            idx = n.value("Indexes", [])
            w = n.value("Weights", [])
            link = n.value("TransformLink", None)
            xf = n.value("Transform", None)
            mesh = self.meshes[geom]
            if xf and mesh.bind_mesh is None:
                # the mesh's own world matrix at bind time: places the geometry the bones were bound to
                mesh.bind_mesh = [[xf[c * 4 + r] for c in range(4)] for r in range(4)]
            mesh.skin[bone.name] = (idx, w)
            if link:
                # the file holds it column-major: store row-major (it equals the bone's world matrix)
                mesh.bind[bone.name] = [[link[c * 4 + r] for c in range(4)] for r in range(4)]
        # blend shapes: Shape geometry -> BlendShapeChannel -> BlendShape -> Geometry
        for uid, (name, n) in shapes.items():
            chan = next((p for p in parent_of.get(uid, []) if p in deformers), None)
            bs = next((p for p in parent_of.get(chan, []) if p in deformers), None) if chan else None
            geom = next((p for p in parent_of.get(bs, []) if p in self.meshes), None) if bs else None
            if geom is None:
                continue
            idx = n.value("Indexes", [])
            v = n.value("Vertices", [])
            label = deformers[chan][0] if chan in deformers else name
            self.meshes[geom].shapes[label] = {i: (v[3 * k], v[3 * k + 1], v[3 * k + 2]) for k, i in enumerate(idx)}

    def _mesh(self, uid, g):
        mesh = Mesh(uid, "")
        v = g.value("Vertices", [])
        mesh.positions = [(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v) - 2, 3)]
        poly, cur = [], []
        for i in g.value("PolygonVertexIndex", []):
            if i < 0:
                cur.append(~i)
                poly.append(cur)
                cur = []
            else:
                cur.append(i)
        mesh.polygons = poly
        corners = sum(len(p) for p in poly)
        # UVs per corner
        el = g.find("LayerElementUV")
        if el is not None:
            uv = el.value("UV", [])
            idx = el.value("UVIndex", None)
            mapping = el.value("MappingInformationType", "")
            if mapping == "ByPolygonVertex":
                ids = idx if idx is not None else list(range(corners))
                mesh.uvs = [(uv[2 * k], uv[2 * k + 1]) for k in ids]
            elif mapping in ("ByVertice", "ByVertex", "ByControlPoint"):
                flat = [i for p in poly for i in p]
                mesh.uvs = [(uv[2 * k], uv[2 * k + 1]) for k in (idx[i] if idx else i for i in flat)]
        el = g.find("LayerElementNormal")
        if el is not None:
            nv = el.value("Normals", [])
            idx = el.value("NormalsIndex", None)
            mapping = el.value("MappingInformationType", "")
            if mapping == "ByPolygonVertex":
                ids = idx if idx is not None else list(range(corners))
                mesh.normals = [(nv[3 * k], nv[3 * k + 1], nv[3 * k + 2]) for k in ids]
            elif mapping in ("ByVertice", "ByVertex", "ByControlPoint"):
                flat = [i for p in poly for i in p]
                mesh.normals = [(nv[3 * i], nv[3 * i + 1], nv[3 * i + 2]) for i in flat]
        el = g.find("LayerElementMaterial")
        if el is not None:
            m = el.value("Materials", [])
            if el.value("MappingInformationType", "") == "AllSame" or len(m) < len(poly):
                mesh.poly_material = [m[0] if m else 0] * len(poly)
            else:
                mesh.poly_material = list(m[:len(poly)])
        return mesh

    def bones(self):
        return [m for m in self.models.values() if m.kind == "LimbNode"]
