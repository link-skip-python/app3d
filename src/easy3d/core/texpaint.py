"""Texture Paint: brush strokes into the image on a material's Base Color, through the mesh's UVs.

The painted image lives in memory (``Image``: RGBA8, top row first, sRGB) while it is being painted;
render/textures.py uploads it in place of the file, so the viewport and the path tracer show every
dab. The PNG is written when a stroke ends. Texels are found by the native SculptMesh: each
triangle is rasterised in UV space and every texel is weighted by its 3D distance to the brush, so
the brush is round on the surface whatever the UV stretch. Undo snapshots the pixels (core/undo.py).
"""

import itertools
import os

from . import events, sculpt, uvs
from .mathutils import Vec3
from .operators import BOOL, INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema
from .scene import Mesh

BRUSHES = ["DRAW", "SOFTEN"]
TOOL_BRUSH = {"draw": "DRAW", "soften": "SOFTEN"}
BLENDS = ["MIX", "ADD", "SUBTRACT", "MULTIPLY", "LIGHTEN", "DARKEN"]
DEFAULT_SIZE = 1024

_versions = itertools.count(1)
_images = {}       # normcase(abs path) -> Image


class Image:
    """A paintable RGBA8 image (top row first) backed by a PNG file."""

    def __init__(self, path, width, height, pixels):
        self.path, self.width, self.height = path, int(width), int(height)
        self.pixels = bytearray(pixels)
        self.version = next(_versions)
        self._snapshot = None

    def changed(self):
        self.version = next(_versions)
        self._snapshot = None

    def snapshot(self):
        """Immutable copy of the pixels for undo (one per version)."""
        if self._snapshot is None:
            self._snapshot = bytes(self.pixels)
        return self._snapshot

    def restore(self, version, data):
        if self.version != version:
            self.pixels[:] = data
            self.version, self._snapshot = version, data
            save(self)

    def pixel(self, x, y):
        i = 4 * (int(y) * self.width + int(x))
        return tuple(self.pixels[i:i + 4])


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def images():
    """Images loaded for painting (undo captures their pixels)."""
    return list(_images.values())


def find(path):
    """The in-memory image of a file, if it is being painted (render/textures.py asks)."""
    return _images.get(_key(path)) if path else None


def load(path):
    """The paintable image of a file (loaded once)."""
    from ..render import textures
    img = find(path)
    if img is not None:
        return img
    full = textures.resolve(path) or path
    data = textures._load_rgba(full) if os.path.isfile(full) else None
    if data is None:
        raise ValueError(f"Cannot load image {path}")
    w, h, raw = data
    img = _images[_key(full)] = Image(full, w, h, raw)
    return img


def new(path, width=DEFAULT_SIZE, height=DEFAULT_SIZE, color=(1.0, 1.0, 1.0, 1.0)):
    """Create (or overwrite) a PNG filled with an sRGB colour and load it for painting."""
    c = list(color) + [1.0] * (4 - len(color))
    px = bytes(max(0, min(255, round(float(v) * 255))) for v in c[:4])
    img = Image(os.path.abspath(path), width, height, px * (int(width) * int(height)))
    os.makedirs(os.path.dirname(img.path) or ".", exist_ok=True)
    save(img)
    _images[_key(img.path)] = img
    return img


def save(img):
    """Write the image to its PNG file."""
    from PySide6.QtGui import QImage
    q = QImage(bytes(img.pixels), img.width, img.height, img.width * 4, QImage.Format_RGBA8888)
    if not q.save(img.path):
        raise OSError(f"Cannot write {img.path}")
    from ..render import textures
    textures._averages.pop(os.path.normcase(img.path), None)


def forget():
    _images.clear()


# -- the material's paint target ------------------------------------------------------------------

def _base_color_image(mat):
    """The image_texture node feeding the Principled BSDF's Base Color, or None."""
    tree = getattr(mat, "node_tree", None)
    if tree is None:
        return None
    links = {(l.to_node.id, l.to_socket): l.from_node for l in tree.links}
    for n in tree.nodes:
        if n.type.idname == "principled_bsdf":
            src = links.get((n.id, 0))
            if src is not None and src.type.idname == "image_texture" and src.values.get("image"):
                return src
    return None


def _default_path(ctx, obj):
    base = os.path.dirname(ctx.filepath) if getattr(ctx, "filepath", None) else None
    if not base:
        from .files import data_dir
        base = data_dir()
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in obj.name)
    return os.path.join(base, "textures", f"{safe}_paint.png")


def target(ctx, obj, create=False, size=DEFAULT_SIZE, color=(1.0, 1.0, 1.0, 1.0)):
    """The Image painted on `obj` (its material's Base Color image). With `create`, an object without
    one gets UVs (xatlas unwrap) if it has none, a material if needed, and a new image."""
    mat = obj.material()
    node = _base_color_image(mat) if mat is not None else None
    if node is not None:
        return load(node.values["image"])
    if not create:
        raise ValueError(f"{obj.name} has no image on its material's Base Color: run paint.texture_new")
    return texture_new(ctx, obj, size=size, color=color)


def texture_new(ctx, obj, path=None, size=DEFAULT_SIZE, color=(1.0, 1.0, 1.0, 1.0)):
    mesh = obj.data
    if not uvs.valid(mesh):
        from . import geometry
        if geometry.available():
            geometry.unwrap(mesh, padding=4, resolution=int(size))
        else:
            uvs.project(mesh, "BOX")
    img = new(path or _default_path(ctx, obj), size, size, color)
    mat = obj.material()
    if mat is None:
        from .ops_builtin import material_new
        mat = material_new(ctx, object=obj.name, name=f"{obj.name} Paint")
    tree = mat.node_tree
    bsdf = next((n for n in tree.nodes if n.type.idname == "principled_bsdf"), None)
    if bsdf is None:
        raise ValueError("The material has no Principled BSDF node")
    node = _base_color_image(mat)
    if node is None:
        node = tree.add_node("image_texture", bsdf.x - 520, bsdf.y)
        tree.link(node, 0, bsdf, 0)
    node.values.update(image=img.path, colorspace="sRGB")
    events.emit("material")
    return img


# -- strokes ------------------------------------------------------------------------------------

class TextureStroke:
    """One stroke into an Image; points are local to the object."""

    def __init__(self, mesh, image, brush="DRAW", radius=0.1, strength=1.0, color=(1, 1, 1), blend="MIX",
                 invert=False, symmetry=(), spacing=0.1, alpha=1.0):
        brush, blend = brush.upper(), blend.upper()
        if brush not in BRUSHES:
            raise ValueError(f"Unknown texture brush {brush!r}: {', '.join(BRUSHES)}")
        if blend not in BLENDS:
            raise ValueError(f"Unknown blend {blend!r}: {', '.join(BLENDS)}")
        if not uvs.valid(mesh):
            raise ValueError("Texture painting needs a UV map (uv.unwrap)")
        self.mesh, self.image, self.brush, self.blend = mesh, image, brush, BLENDS.index(blend)
        self.radius, self.strength = float(radius), max(0.0, min(1.0, float(strength)))
        color = tuple(float(c) for c in color)[:3]
        if invert:
            color = tuple(1.0 - c for c in color)
        self.rgba = (*color, float(alpha))
        self.symmetry = list(symmetry or ())
        self.spacing = max(0.02, float(spacing)) * self.radius
        self.sm = sculpt.session(mesh)
        self.sm.set_uvs(uvs.flat(mesh))
        self.last = None
        self.touched = 0

    def add(self, point):
        p = Vec3(*point)
        if self.last is None:
            self.last = p
            self._dab(p)
            return
        d = p - self.last
        length = d.length()
        if length < self.spacing:
            return
        steps = int(length / self.spacing)
        for k in range(1, steps + 1):
            self._dab(self.last + d * (k * self.spacing / length))
        self.last = self.last + d * (steps * self.spacing / length)

    def _dab(self, p):
        img = self.image
        for q in sculpt._mirrors(p, self.symmetry):
            self.touched += self.sm.paint_texture(tuple(q), self.radius, self.rgba, self.strength, self.blend,
                                                  self.brush == "SOFTEN", img.pixels, img.width, img.height)
        img.changed()

    def finish(self):
        save(self.image)


def stroke(mesh, image, points, radius, brush="DRAW", snap=True, **kw):
    s = TextureStroke(mesh, image, brush, radius, **kw)
    for p in points:
        if snap:
            hit = s.sm.closest_point(tuple(p))
            if hit is not None:
                p = hit["position"]
        s.add(p)
    s.finish()
    return s.touched


# =============================================================================================
# Operators
# =============================================================================================
OBJ = described(STRING, "Mesh object; default: the active object")
COLOR = {"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 4}


def _object(ctx, name):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    return obj


def _changed():
    events.emit("texture")
    events.emit("redraw")


@operator("paint.texture_new", "New Paint Texture",
          "Give an object a blank image to paint on: a PNG on its material's Base Color (a material is made "
          "if it has none; UVs are unwrapped if it has none). Returns the image path.",
          params=schema(object=OBJ, filepath=described(STRING, "PNG path (default: textures/<object>_paint.png "
                                                       "beside the saved file)"),
                        size=described(INTEGER, "pixels per side (default 1024)"), color=COLOR))
def op_texture_new(ctx, object=None, filepath=None, size=DEFAULT_SIZE, color=(1.0, 1.0, 1.0, 1.0)):
    obj = _object(ctx, object)
    size = max(16, min(8192, int(size)))
    img = texture_new(ctx, obj, filepath, size, color)
    obj.data.touch()
    events.emit("geometry", obj)
    _changed()
    return {"object": obj.name, "image": img.path, "size": [img.width, img.height]}


@operator("paint.texture_stroke", "Texture Paint Stroke",
          "Paint the image on the object's Base Color along world-space points on its surface, through its "
          "UVs. Brushes: DRAW, SOFTEN (blur). Blend modes for DRAW: MIX, ADD, SUBTRACT, MULTIPLY, LIGHTEN, "
          "DARKEN. Colours are 0..1 sRGB. Without an image one is made first (paint.texture_new).",
          params=schema(["points"], object=OBJ, brush=enum(*BRUSHES),
                        points={"type": "array", "items": VEC3, "minItems": 1},
                        radius=described(NUMBER, "metres (default 0.1)"), strength=NUMBER, color=COLOR,
                        blend=enum(*BLENDS), invert=BOOL, symmetry={"type": "array", "items": BOOL, "maxItems": 3}))
def op_texture_stroke(ctx, points, object=None, brush="DRAW", radius=0.1, strength=1.0, color=(1, 1, 1),
                      blend="MIX", invert=False, symmetry=None):
    obj = _object(ctx, object)
    img = target(ctx, obj, create=True)
    inv = obj.matrix_world().inverted()
    local = [inv.transform3(Vec3(*p)) for p in points]
    alpha = float(color[3]) if len(color) > 3 else 1.0
    n = stroke(obj.data, img, local, float(radius) / sculpt._scale(obj), brush, strength=strength,
               color=tuple(color)[:3], blend=blend, invert=invert, symmetry=symmetry or (), alpha=alpha)
    _changed()
    return {"object": obj.name, "image": img.path, "texels_painted": n}


@operator("paint.texture_fill", "Fill Texture", "Fill the whole image on the object's Base Color with a colour.",
          params=schema(object=OBJ, color=COLOR))
def op_texture_fill(ctx, object=None, color=(1.0, 1.0, 1.0, 1.0)):
    obj = _object(ctx, object)
    img = target(ctx, obj, create=True)
    c = list(color) + [1.0] * (4 - len(color))
    px = bytes(max(0, min(255, round(float(v) * 255))) for v in c[:4])
    img.pixels[:] = px * (img.width * img.height)
    img.changed()
    save(img)
    _changed()
    return {"object": obj.name, "image": img.path}


@operator("paint.texture_sample", "Sample Texture", "The image colour (sRGB 0..1) on the surface nearest a world point.",
          params=schema(["point"], object=OBJ, point=VEC3), undo=False)
def op_texture_sample(ctx, point, object=None):
    obj = _object(ctx, object)
    img = target(ctx, obj)
    mesh = obj.data
    local = obj.matrix_world().inverted().transform3(Vec3(*point))
    hit = sculpt.session(mesh).closest_point(tuple(local))
    if hit is None:
        raise ValueError("No surface near the point")
    u, v = _uv_at(mesh, hit)
    x = min(img.width - 1, max(0, int(u % 1.0 * img.width)))
    y = min(img.height - 1, max(0, int((1.0 - v % 1.0) * img.height)))
    return {"color": [c / 255.0 for c in img.pixel(x, y)], "uv": [u, v]}


def _uv_at(mesh, hit):
    """UV at a surface hit: barycentric over the hit face's corners (fan of the polygon)."""
    face = hit["face"]
    f, corners = mesh.faces[face], mesh.uvs[face]
    p = Vec3(*hit["position"])
    best = None
    for k in range(1, len(f) - 1):
        a, b, c = (mesh.verts[f[i]] for i in (0, k, k + 1))
        v0, v1, v2 = b - a, c - a, p - a
        d00, d01, d11 = v0.dot(v0), v0.dot(v1), v1.dot(v1)
        d20, d21 = v2.dot(v0), v2.dot(v1)
        den = d00 * d11 - d01 * d01
        if abs(den) < 1e-20:
            continue
        wb = (d11 * d20 - d01 * d21) / den
        wc = (d00 * d21 - d01 * d20) / den
        wa = 1.0 - wb - wc
        err = -min(wa, wb, wc, 0.0)
        if best is None or err < best[0]:
            ua, ub, uc = corners[0], corners[k], corners[k + 1]
            best = (err, (wa * ua[0] + wb * ub[0] + wc * uc[0], wa * ua[1] + wb * ub[1] + wc * uc[1]))
    return best[1] if best else tuple(corners[0])
