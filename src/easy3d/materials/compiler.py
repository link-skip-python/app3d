"""Shader node tree -> path tracer node program.

The path tracer (cpp/shaders/pathtrace.comp, ``run_material``) interprets a small register
bytecode per hit: 8 words per instruction, ``op | mode << 8 | dst << 16`` then four source
registers (``reg | component << 8`` for PACK) and three parameter words. A material's program
ends with OUTPUT, which hands six registers to the BSDF as its closure:

    0 base colour rgb (linear), metallic       1 emission rgb (x strength), roughness
    2 ior, transmission, alpha, subsurface     3 subsurface radius rgb, subsurface scale
    4 coat weight, coat roughness, 0, 0        5 shading normal xyz, 1

Values are compiled lazily from the Material Output backwards; every node output becomes a
virtual register, then a linear-scan pass maps them onto the shader's 32 physical registers
(closures take six consecutive ones). Bump nodes re-run their Height input three times with the
shading point nudged along the tangent frame (OFFSET).

Colours typed into the UI / node values are sRGB like ``Material.base_color``; they are made
linear here. Image textures are decoded by the GPU (sRGB formats for colour data).

``compile_material`` also returns a flat approximation of the material (average image colour
for an image on Base Color...) for the solid / material preview.
"""

import math
import struct

from ..core import log

NREG = 32

OP = dict(CONST=1, COORD=2, TEX=3, NOISE=4, CHECKER=5, VORONOI=6, RAMP=7, MATH=8, VMATH=9, MIX=10,
          SWIZZLE=11, PACK=12, INVERT=13, MAPPING=14, NORMAL_MAP=15, OFFSET=16, BUMP=17, MIX_CLOSURE=18,
          OUTPUT=19, GRADIENT=20, HSV=21, BRIGHT=22, GAMMA=23, MAP_RANGE=24, CLAMP=25)

COORD = {"UV": 0, "OBJECT": 1, "POSITION": 2, "NORMAL": 3, "INCOMING": 4, "TANGENT": 5, "COLOR": 6}

MATH_OPS = ["ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "POWER", "LOGARITHM", "SQRT", "ABSOLUTE", "MINIMUM",
            "MAXIMUM", "LESS_THAN", "GREATER_THAN", "ROUND", "FLOOR", "CEIL", "FRACT", "MODULO", "SINE",
            "COSINE", "TANGENT", "ARCTAN2", "MULTIPLY_ADD", "INVERSE_SQRT", "EXPONENT", "SIGN", "SNAP",
            "PINGPONG", "WRAP", "ARCSINE", "ARCCOSINE", "ARCTANGENT", "COMPARE"]
VECTOR_OPS = ["ADD", "SUBTRACT", "MULTIPLY", "DIVIDE", "CROSS_PRODUCT", "PROJECT", "REFLECT", "DOT_PRODUCT",
              "DISTANCE", "LENGTH", "SCALE", "NORMALIZE", "ABSOLUTE", "MINIMUM", "MAXIMUM", "FLOOR", "CEIL",
              "FRACTION", "MODULO", "SINE", "COSINE"]
VECTOR_SCALAR = {"DOT_PRODUCT", "DISTANCE", "LENGTH"}
BLEND_TYPES = ["MIX", "ADD", "MULTIPLY", "SUBTRACT", "SCREEN", "DIVIDE", "DIFFERENCE", "DARKEN", "LIGHTEN",
               "OVERLAY", "SOFT_LIGHT", "LINEAR_LIGHT"]
GRADIENT_TYPES = ["LINEAR", "QUADRATIC", "EASING", "DIAGONAL", "SPHERICAL", "QUADRATIC_SPHERE", "RADIAL"]
MAPPING_TYPES = ["POINT", "TEXTURE", "VECTOR", "NORMAL"]
RAMP_INTERP = {"LINEAR": 0, "CONSTANT": 1, "EASE": 2}

# Unlinked input defaults (Blender's), by node idname and socket name.
DEFAULTS = {
    "principled_bsdf": {"Base Color": (0.8, 0.8, 0.8), "Metallic": 0.0, "Roughness": 0.5, "IOR": 1.5,
                        "Alpha": 1.0, "Emission": (1.0, 1.0, 1.0), "Emission Strength": 0.0,
                        "Transmission": 0.0, "Subsurface Weight": 0.0, "Subsurface Radius": (1.0, 0.2, 0.1),
                        "Subsurface Scale": 0.05, "Coat Weight": 0.0, "Coat Roughness": 0.03},
    "emission": {"Color": (1.0, 1.0, 1.0), "Strength": 1.0},
    "mix_shader": {"Fac": 0.5},
    "diffuse_bsdf": {"Color": (0.8, 0.8, 0.8), "Roughness": 0.0},
    "glossy_bsdf": {"Color": (0.8, 0.8, 0.8), "Roughness": 0.5},
    "glass_bsdf": {"Color": (1.0, 1.0, 1.0), "Roughness": 0.0, "IOR": 1.45},
    "transparent_bsdf": {"Color": (1.0, 1.0, 1.0)},
    "subsurface_scattering": {"Color": (0.8, 0.8, 0.8), "Scale": 0.05, "Radius": (1.0, 0.2, 0.1)},
    "noise_texture": {"Scale": 5.0, "Detail": 2.0, "Roughness": 0.5, "Distortion": 0.0},
    "checker_texture": {"Color1": (0.8, 0.8, 0.8), "Color2": (0.2, 0.2, 0.2), "Scale": 5.0},
    "voronoi_texture": {"Scale": 5.0, "Randomness": 1.0},
    "color_ramp": {"Fac": 0.5},
    "mix_color": {"Fac": 0.5, "A": (0.5, 0.5, 0.5), "B": (0.5, 0.5, 0.5)},
    "invert": {"Fac": 1.0, "Color": (0.0, 0.0, 0.0)},
    "hue_saturation": {"Hue": 0.5, "Saturation": 1.0, "Value": 1.0, "Fac": 1.0, "Color": (0.8, 0.8, 0.8)},
    "bright_contrast": {"Color": (1.0, 1.0, 1.0), "Bright": 0.0, "Contrast": 0.0},
    "gamma": {"Color": (1.0, 1.0, 1.0), "Gamma": 1.0},
    "fresnel": {"IOR": 1.5},
    "layer_weight": {"Blend": 0.5},
    "mapping": {"Vector": (0.0, 0.0, 0.0), "Location": (0.0, 0.0, 0.0), "Rotation": (0.0, 0.0, 0.0),
                "Scale": (1.0, 1.0, 1.0)},
    "normal_map": {"Strength": 1.0, "Color": (0.5, 0.5, 1.0)},
    "bump": {"Strength": 1.0, "Distance": 1.0, "Height": 1.0},
    "math": {"Value": 0.5},
    "vector_math": {"Vector": (0.0, 0.0, 0.0), "Scale": 1.0},
    "map_range": {"Value": 1.0, "From Min": 0.0, "From Max": 1.0, "To Min": 0.0, "To Max": 1.0},
    "clamp": {"Value": 1.0, "Min": 0.0, "Max": 1.0},
    "separate_xyz": {"Vector": (0.0, 0.0, 0.0)},
    "combine_xyz": {"X": 0.0, "Y": 0.0, "Z": 0.0},
    "separate_color": {"Color": (0.8, 0.8, 0.8)},
    "combine_color": {"Red": 0.0, "Green": 0.0, "Blue": 0.0},
    "principled_volume": {"Color": (0.5, 0.5, 0.5), "Density": 1.0, "Anisotropy": 0.0,
                          "Absorption Color": (0.0, 0.0, 0.0), "Emission Strength": 0.0,
                          "Emission Color": (1.0, 1.0, 1.0)},
    "volume_scatter": {"Color": (0.8, 0.8, 0.8), "Density": 1.0, "Anisotropy": 0.0},
    "volume_absorption": {"Color": (0.8, 0.8, 0.8), "Density": 1.0},
}
# Principled inputs that fall back to the material's own fields (what the properties panel edits).
MATERIAL_FIELDS = {"Base Color": "base_color", "Metallic": "metallic", "Roughness": "roughness", "IOR": "ior",
                   "Alpha": "alpha", "Emission": "emission", "Emission Strength": "emission_strength",
                   "Transmission": "transmission", "Subsurface Weight": "subsurface_weight",
                   "Subsurface Radius": "subsurface_radius", "Subsurface Scale": "subsurface_scale",
                   "Coat Weight": "coat_weight", "Coat Roughness": "coat_roughness"}


class CompileError(Exception):
    pass


def srgb_to_linear(c):
    c = min(max(float(c), 0.0), 1.0)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _f(x):
    return struct.unpack("<I", struct.pack("<f", float(x)))[0]


class Reg:
    """A virtual register: one vec4, or a closure group of six."""
    __slots__ = ("size", "phys")

    def __init__(self, size=1):
        self.size = size
        self.phys = None


class Inst:
    __slots__ = ("op", "mode", "dst", "dst_k", "src", "par", "data")

    def __init__(self, op, mode=0, dst=None, dst_k=0, src=(), par=(), data=None):
        self.op, self.mode, self.dst, self.dst_k = op, mode, dst, dst_k
        self.src = list(src)      # [(word index 1..7, Reg, component)]
        self.par = list(par)      # [(word index, uint)]
        self.data = data          # raw 8 words (ramp stops)


class Value:
    """A compiled socket value: its register and how to read it."""
    __slots__ = ("reg", "kind")

    def __init__(self, reg, kind):
        self.reg, self.kind = reg, kind   # kind: float (broadcast), color, vector, shader


class Compiler:
    def __init__(self, material, texture_slot=None):
        self.mat = material
        self.tree = material.node_tree
        self.texture_slot = texture_slot or (lambda path, srgb: None)
        self.code = []
        self.memo = {}
        self.consts = {}
        self.offset = 0
        self.alpha_program = False
        self.uses_generated = False
        self.textures = []          # (path, srgb) used
        self.links = {}
        for l in self.tree.links:
            self.links[(l.to_node.id, l.to_socket)] = (l.from_node, l.from_socket)

    # -- emission helpers ---------------------------------------------------------------------
    def emit(self, op, mode=0, dst=None, dst_k=0, src=(), par=()):
        self.code.append(Inst(OP[op], mode, dst, dst_k, src, par))

    def new(self, op, mode=0, src=(), par=(), kind="float"):
        r = Reg()
        self.emit(op, mode, r, 0, src, par)
        return Value(r, kind)

    def const(self, x, y=None, z=None, w=None, kind="float"):
        if y is None:
            y = z = w = x
        if z is None:
            z = 0.0
        if w is None:
            w = 1.0
        key = (float(x), float(y), float(z), float(w))
        reg = self.consts.get(key)
        if reg is None:
            reg = Reg()
            self.emit("CONST", 0, reg, 0, par=[(4, _f(x)), (5, _f(y)), (6, _f(z)), (7, _f(w))])
            self.consts[key] = reg
        return Value(reg, kind)

    def set_offset(self, k):
        if self.offset != k:
            self.code.append(Inst(OP["OFFSET"], k))
            self.offset = k

    def coord(self, which):
        return self.new("COORD", COORD[which], kind="vector")

    # -- conversions ----------------------------------------------------------------------------
    def as_float(self, v):
        if v.kind == "float":
            return v
        if v.kind == "shader":
            raise CompileError("a shader output cannot feed a value input")
        w = (0.2126, 0.7152, 0.0722) if v.kind == "color" else (1 / 3, 1 / 3, 1 / 3)
        return self.new("VMATH", VECTOR_OPS.index("DOT_PRODUCT"),
                        src=[(1, v.reg, 0), (2, self.const(*w, 0.0, kind="vector").reg, 0)])

    def as_kind(self, v, kind):
        if kind == "float":
            return self.as_float(v)
        if kind == "shader":
            if v.kind != "shader":
                # a colour plugged into a shader socket: Blender treats it as emission
                return self.emission_closure(self.as_kind(v, "color"), self.const(1.0))
            return v
        if v.kind == "shader":
            raise CompileError("a shader output cannot feed a value input")
        return Value(v.reg, kind)     # float broadcasts, colour <-> vector share xyz

    # -- inputs ---------------------------------------------------------------------------------
    def socket_index(self, node, name, nth=0):
        seen = 0
        for i, (n, _) in enumerate(node.type.inputs):
            if n == name:
                if seen == nth:
                    return i
                seen += 1
        raise CompileError(f"{node.type.label} has no input {name!r}")

    def linked(self, node, name, nth=0):
        return (node.id, self.socket_index(node, name, nth)) in self.links

    def input(self, node, name, nth=0, kind=None):
        idx = self.socket_index(node, name, nth)
        sock_kind = node.type.inputs[idx][1]
        want = kind or sock_kind
        link = self.links.get((node.id, idx))
        if link is not None:
            return self.as_kind(self.output(*link), want)
        key = name if nth == 0 else f"{name}.{nth}"
        if key in node.values:
            raw = node.values[key]
        elif node.type.idname == "principled_bsdf" and name in MATERIAL_FIELDS:
            raw = getattr(self.mat, MATERIAL_FIELDS[name], DEFAULTS["principled_bsdf"].get(name))
        else:
            raw = DEFAULTS.get(node.type.idname, {}).get(name)
        if raw is None:
            if sock_kind == "vector" and name == "Normal":
                return self.coord("NORMAL")
            if sock_kind == "vector" and name == "Vector":
                return self.default_vector(node)
            if sock_kind == "shader":
                return self.flat_closure()
            raw = 0.0
        return self.as_kind(self.literal(raw, sock_kind), want)

    def literal(self, raw, kind):
        if isinstance(raw, (list, tuple)):
            vals = [float(x) for x in raw][:4]
            if kind == "color":
                vals = [srgb_to_linear(c) for c in vals[:3]] + vals[3:]
            while len(vals) < 3:
                vals.append(0.0)
            return self.const(vals[0], vals[1], vals[2], vals[3] if len(vals) > 3 else 1.0,
                              kind="float" if kind == "float" else kind)
        x = float(raw)
        if kind == "color":
            x = srgb_to_linear(x)
        return self.const(x)

    def default_vector(self, node):
        """Unlinked Vector input of a texture: UVs for images, generated coordinates otherwise."""
        if node.type.idname == "image_texture":
            return self.coord("UV")
        return self.generated()

    def generated(self):
        """Object coordinates normalised to the mesh bounds (0..1), Blender's Generated."""
        self.uses_generated = True
        lo, size = getattr(self, "bounds", None) or ((-1.0, -1.0, -1.0), (2.0, 2.0, 2.0))
        obj = self.coord("OBJECT")
        shifted = self.new("VMATH", VECTOR_OPS.index("SUBTRACT"),
                           src=[(1, obj.reg, 0), (2, self.const(*lo, 0.0, kind="vector").reg, 0)], kind="vector")
        inv = [1.0 / s if s > 1e-9 else 0.0 for s in size]
        return self.new("VMATH", VECTOR_OPS.index("MULTIPLY"),
                        src=[(1, shifted.reg, 0), (2, self.const(*inv, 0.0, kind="vector").reg, 0)], kind="vector")

    # -- outputs --------------------------------------------------------------------------------
    def output(self, node, socket):
        key = (node.id, socket, self.offset)
        if key not in self.memo:
            method = getattr(self, "node_" + node.type.idname, None)
            if method is None:
                raise CompileError(f"{node.type.label} is not supported by the path tracer yet")
            outs = method(node)
            if not isinstance(outs, (list, tuple)):
                outs = [outs]
            for i, v in enumerate(outs):
                self.memo[(node.id, i, self.offset)] = v
        return self.memo[key]

    def swizzle(self, v, comp, kind="float"):
        return self.new("SWIZZLE", comp, src=[(1, v.reg, 0)], kind=kind)

    # -- closures -------------------------------------------------------------------------------
    def closure(self, base, metallic, emission, roughness, ior, transmission, alpha, sss, radius, scale,
                coat, coat_rough, normal):
        """Six registers from Values (base/emission/radius colours or vectors, normal vector)."""
        g = Reg(6)
        zero = self.const(0.0)
        one = self.const(1.0)

        def pack(k, parts):
            self.emit("PACK", 0, g, k, src=[(i + 1, v.reg, c) for i, (v, c) in enumerate(parts)])

        pack(0, [(base, 0), (base, 1), (base, 2), (metallic, 0)])
        pack(1, [(emission, 0), (emission, 1), (emission, 2), (roughness, 0)])
        pack(2, [(ior, 0), (transmission, 0), (alpha, 0), (sss, 0)])
        pack(3, [(radius, 0), (radius, 1), (radius, 2), (scale, 0)])
        pack(4, [(coat, 0), (coat_rough, 0), (zero, 0), (zero, 0)])
        pack(5, [(normal, 0), (normal, 1), (normal, 2), (one, 0)])
        return Value(g, "shader")

    def simple_closure(self, base=None, metallic=None, emission=None, roughness=None, ior=None,
                       transmission=None, alpha=None, normal=None):
        z = self.const(0.0)
        return self.closure(base or self.const(0.0), metallic or z, emission or z, roughness or self.const(0.5),
                            ior or self.const(1.5), transmission or z, alpha or self.const(1.0), z,
                            self.const(1.0, 0.2, 0.1, 0.0, kind="vector"), self.const(0.05), z, self.const(0.03),
                            normal or self.coord("NORMAL"))

    def emission_closure(self, color, strength):
        e = self.new("VMATH", VECTOR_OPS.index("SCALE"), src=[(1, color.reg, 0), (3, strength.reg, 0)], kind="color")
        return self.simple_closure(base=self.const(0.0), emission=e, ior=self.const(1.0))

    def flat_closure(self):
        """The material's own flat values (no tree, or nothing linked to the output)."""
        g = self.mat
        lin = lambda c: [srgb_to_linear(x) for x in c]  # noqa: E731
        base = self.const(*lin(g.base_color), 0.0, kind="color")
        em = [c * g.emission_strength for c in lin(g.emission)]
        return self.closure(base, self.const(g.metallic), self.const(*em, 0.0, kind="color"),
                            self.const(g.roughness), self.const(getattr(g, "ior", 1.5)),
                            self.const(getattr(g, "transmission", 0.0)), self.const(getattr(g, "alpha", 1.0)),
                            self.const(getattr(g, "subsurface_weight", 0.0)),
                            self.const(*getattr(g, "subsurface_radius", (1, .2, .1)), 0.0, kind="vector"),
                            self.const(getattr(g, "subsurface_scale", 0.05)),
                            self.const(getattr(g, "coat_weight", 0.0)), self.const(getattr(g, "coat_roughness", .03)),
                            self.coord("NORMAL"))

    # -- shader nodes ---------------------------------------------------------------------------
    def node_principled_bsdf(self, n):
        inp = lambda name, kind=None: self.input(n, name, kind=kind)  # noqa: E731
        color = inp("Emission")
        strength = inp("Emission Strength")
        em = self.new("VMATH", VECTOR_OPS.index("SCALE"), src=[(1, color.reg, 0), (3, strength.reg, 0)], kind="color")
        alpha_value = n.values.get("Alpha", getattr(self.mat, "alpha", 1.0))
        if self.linked(n, "Alpha") or float(alpha_value) < 1.0:
            self.alpha_program = True
        return self.closure(inp("Base Color"), inp("Metallic"), em, inp("Roughness"), inp("IOR"), inp("Transmission"),
                            inp("Alpha"), inp("Subsurface Weight"), inp("Subsurface Radius"),
                            inp("Subsurface Scale"), inp("Coat Weight"), inp("Coat Roughness"), inp("Normal"))

    def node_emission(self, n):
        return self.emission_closure(self.input(n, "Color"), self.input(n, "Strength"))

    def node_diffuse_bsdf(self, n):
        return self.simple_closure(base=self.input(n, "Color"), roughness=self.const(1.0), ior=self.const(1.0),
                                   normal=self.input(n, "Normal"))

    def node_glossy_bsdf(self, n):
        return self.simple_closure(base=self.input(n, "Color"), metallic=self.const(1.0),
                                   roughness=self.input(n, "Roughness"), normal=self.input(n, "Normal"))

    def node_glass_bsdf(self, n):
        return self.simple_closure(base=self.input(n, "Color"), roughness=self.input(n, "Roughness"),
                                   ior=self.input(n, "IOR"), transmission=self.const(1.0),
                                   normal=self.input(n, "Normal"))

    def node_transparent_bsdf(self, n):
        self.alpha_program = True
        alpha = self.new("MATH", MATH_OPS.index("SUBTRACT") | 128,
                         src=[(1, self.const(1.0).reg, 0), (2, self.as_float(self.input(n, "Color")).reg, 0)])
        return self.simple_closure(alpha=alpha)

    def node_subsurface_scattering(self, n):
        z = self.const(0.0)
        return self.closure(self.input(n, "Color"), z, z, self.const(1.0), self.const(1.4), z, self.const(1.0),
                            self.const(1.0), self.input(n, "Radius"), self.input(n, "Scale"), z, self.const(0.03),
                            self.input(n, "Normal"))

    def mix_closures(self, fac, a, b, mode):
        g = Reg(6)
        self.emit("MIX_CLOSURE", mode, g, 0, src=[(1, fac.reg, 0), (2, a.reg, 0), (3, b.reg, 0)])
        return Value(g, "shader")

    def node_mix_shader(self, n):
        fac = self.input(n, "Fac")
        a, b = self.input(n, "Shader", 0), self.input(n, "Shader", 1)
        return self.mix_closures(fac, a, b, 0)

    def node_add_shader(self, n):
        return self.mix_closures(self.const(0.5), self.input(n, "Shader", 0), self.input(n, "Shader", 1), 1)

    # -- inputs ---------------------------------------------------------------------------------
    def node_tex_coord(self, n):
        refl = self.new("VMATH", VECTOR_OPS.index("REFLECT"),
                        src=[(1, self.new("VMATH", VECTOR_OPS.index("SCALE"),
                                          src=[(1, self.coord("INCOMING").reg, 0),
                                               (3, self.const(-1.0).reg, 0)]).reg, 0),
                             (2, self.coord("NORMAL").reg, 0)], kind="vector")
        return [self.generated(), self.coord("UV"), self.coord("OBJECT"), self.coord("NORMAL"), refl]

    def node_geometry(self, n):
        return [self.coord("POSITION"), self.coord("NORMAL"), self.coord("INCOMING")]

    def node_value(self, n):
        return self.const(float(n.values.get("value", 0.5)))

    def node_color_attribute(self, n):
        """The mesh's painted vertex colours (white where it has none)."""
        c = self.new("COORD", COORD["COLOR"], kind="color")
        return [c, self.swizzle(c, 3)]

    def node_rgb(self, n):
        c = n.values.get("color", (0.5, 0.5, 0.5))
        return self.const(*[srgb_to_linear(x) for x in c[:3]], 1.0, kind="color")

    def _cos_term(self, n):
        nrm = self.input(n, "Normal")
        return self.new("VMATH", VECTOR_OPS.index("DOT_PRODUCT"),
                        src=[(1, nrm.reg, 0), (2, self.coord("INCOMING").reg, 0)])

    def _fresnel(self, cos_v, ior):
        # Schlick with f0 from the IOR: f0 + (1 - f0) (1 - cos)^5
        m = lambda op, a, b, c=None: self.new("MATH", MATH_OPS.index(op), src=[(1, a.reg, 0), (2, b.reg, 0)] + (  # noqa: E731
            [(3, c.reg, 0)] if c else []))
        one = self.const(1.0)
        r = m("DIVIDE", m("SUBTRACT", ior, one), m("ADD", ior, one))
        f0 = m("MULTIPLY", r, r)
        x = m("SUBTRACT", one, self.new("MATH", MATH_OPS.index("ABSOLUTE"), src=[(1, cos_v.reg, 0)]))
        x5 = m("POWER", x, self.const(5.0))
        return m("MULTIPLY_ADD", m("SUBTRACT", one, f0), x5, f0)

    def node_fresnel(self, n):
        return self._fresnel(self._cos_term(n), self.input(n, "IOR"))

    def node_layer_weight(self, n):
        blend = self.input(n, "Blend")
        cos_v = self._cos_term(n)
        one = self.const(1.0)
        # Fresnel with IOR 1 / (1 - blend); Facing = 1 - |cos|^(1 - blend) ... (close to Blender's)
        inv = self.new("MATH", MATH_OPS.index("SUBTRACT"), src=[(1, one.reg, 0), (2, blend.reg, 0)])
        eta = self.new("MATH", MATH_OPS.index("DIVIDE"),
                       src=[(1, one.reg, 0), (2, self.new("MATH", MATH_OPS.index("MAXIMUM"),
                                                          src=[(1, inv.reg, 0), (2, self.const(1e-5).reg, 0)]).reg, 0)])
        fres = self._fresnel(cos_v, eta)
        absc = self.new("MATH", MATH_OPS.index("ABSOLUTE"), src=[(1, cos_v.reg, 0)])
        powc = self.new("MATH", MATH_OPS.index("POWER"), src=[(1, absc.reg, 0), (2, inv.reg, 0)])
        facing = self.new("MATH", MATH_OPS.index("SUBTRACT") | 128, src=[(1, one.reg, 0), (2, powc.reg, 0)])
        return [fres, facing]

    # -- textures -------------------------------------------------------------------------------
    def node_image_texture(self, n):
        path = n.values.get("image") or ""
        srgb = str(n.values.get("colorspace", "sRGB")).lower() in ("srgb", "color")
        slot = self.texture_slot(path, srgb) if path else None
        if path and slot is None:
            log.warn(f"Image texture {path!r} could not be loaded (shown magenta)")
        if path:
            self.textures.append((path, srgb))
        vec = self.input(n, "Vector")
        mode = 1 if str(n.values.get("interpolation", "Linear")).upper() == "CLOSEST" else 0
        tex = self.new("TEX", mode, src=[(1, vec.reg, 0)],
                       par=[(5, 0xFFFFFFFF if slot is None else int(slot))], kind="color")
        return [tex, self.swizzle(tex, 3)]

    def node_noise_texture(self, n):
        v = self.new("NOISE", 0, src=[(1, self.input(n, "Vector").reg, 0), (2, self.input(n, "Scale").reg, 0),
                                      (3, self.input(n, "Detail").reg, 0), (4, self.input(n, "Roughness").reg, 0),
                                      (5, self.input(n, "Distortion").reg, 0)], kind="color")
        return [self.swizzle(v, 3), v]

    def node_checker_texture(self, n):
        v = self.new("CHECKER", 0, src=[(1, self.input(n, "Vector").reg, 0), (2, self.input(n, "Color1").reg, 0),
                                        (3, self.input(n, "Color2").reg, 0), (4, self.input(n, "Scale").reg, 0)],
                     kind="color")
        return [v, self.swizzle(v, 3)]

    def node_voronoi_texture(self, n):
        v = self.new("VORONOI", 0, src=[(1, self.input(n, "Vector").reg, 0), (2, self.input(n, "Scale").reg, 0),
                                        (3, self.input(n, "Randomness").reg, 0)], kind="color")
        return [self.swizzle(v, 3), v]

    def node_gradient_texture(self, n):
        kind = str(n.values.get("gradient_type", "LINEAR")).upper()
        v = self.new("GRADIENT", GRADIENT_TYPES.index(kind) if kind in GRADIENT_TYPES else 0,
                     src=[(1, self.input(n, "Vector").reg, 0)])
        return [Value(v.reg, "color"), v]

    # -- colour ---------------------------------------------------------------------------------
    def node_color_ramp(self, n):
        stops = n.values.get("stops") or [[0.0, [0.0, 0.0, 0.0, 1.0]], [1.0, [1.0, 1.0, 1.0, 1.0]]]
        stops = sorted(((float(p), list(c) + [1.0] * (4 - len(c))) for p, c in stops), key=lambda s: s[0])[:64]
        interp = RAMP_INTERP.get(str(n.values.get("interpolation", "LINEAR")).upper(), 0)
        fac = self.input(n, "Fac")
        r = Reg()
        self.emit("RAMP", 0, r, 0, src=[(1, fac.reg, 0)], par=[(5, len(stops)), (6, interp)])
        for pos, c in stops:
            words = [_f(pos)] + [_f(srgb_to_linear(x)) for x in c[:3]] + [_f(c[3]), 0, 0, 0]
            self.code.append(Inst(0, data=words))
        v = Value(r, "color")
        return [v, self.swizzle(v, 3)]

    def node_mix_color(self, n):
        blend = str(n.values.get("blend_type", "MIX")).upper()
        mode = (BLEND_TYPES.index(blend) if blend in BLEND_TYPES else 0) | (128 if n.values.get("use_clamp") else 0)
        return self.new("MIX", mode, src=[(1, self.input(n, "Fac").reg, 0), (2, self.input(n, "A").reg, 0),
                                          (3, self.input(n, "B").reg, 0)], kind="color")

    def node_invert(self, n):
        return self.new("INVERT", 0, src=[(1, self.input(n, "Fac").reg, 0), (2, self.input(n, "Color").reg, 0)],
                        kind="color")

    def node_hue_saturation(self, n):
        return self.new("HSV", 0, src=[(1, self.input(n, "Hue").reg, 0), (2, self.input(n, "Saturation").reg, 0),
                                       (3, self.input(n, "Value").reg, 0), (4, self.input(n, "Fac").reg, 0),
                                       (5, self.input(n, "Color").reg, 0)], kind="color")

    def node_bright_contrast(self, n):
        return self.new("BRIGHT", 0, src=[(1, self.input(n, "Color").reg, 0), (2, self.input(n, "Bright").reg, 0),
                                          (3, self.input(n, "Contrast").reg, 0)], kind="color")

    def node_gamma(self, n):
        return self.new("GAMMA", 0, src=[(1, self.input(n, "Color").reg, 0), (2, self.input(n, "Gamma").reg, 0)],
                        kind="color")

    # -- vector ---------------------------------------------------------------------------------
    def node_mapping(self, n):
        kind = str(n.values.get("type", "POINT")).upper()
        rot = self.input(n, "Rotation")
        # rotation values are degrees in this app (like object rotation); the shader wants radians
        rad = self.new("VMATH", VECTOR_OPS.index("SCALE"),
                       src=[(1, rot.reg, 0), (3, self.const(math.pi / 180).reg, 0)], kind="vector")
        return self.new("MAPPING", MAPPING_TYPES.index(kind) if kind in MAPPING_TYPES else 0,
                        src=[(1, self.input(n, "Vector").reg, 0), (2, self.input(n, "Location").reg, 0),
                             (3, rad.reg, 0), (4, self.input(n, "Scale").reg, 0)], kind="vector")

    def node_normal_map(self, n):
        return self.new("NORMAL_MAP", 0, src=[(1, self.input(n, "Strength").reg, 0),
                                              (2, self.input(n, "Color").reg, 0)], kind="vector")

    def node_bump(self, n):
        strength, distance = self.input(n, "Strength"), self.input(n, "Distance")
        normal = self.input(n, "Normal") if self.linked(n, "Normal") else None
        if not self.linked(n, "Height"):
            return normal or self.coord("NORMAL")
        saved = self.offset
        heights = []
        for k in (1, 2, 0):
            self.set_offset(k)
            heights.append(self.input(n, "Height"))
        self.set_offset(saved)
        ht, hb, h0 = heights
        src = [(1, strength.reg, 0), (2, distance.reg, 0), (4, h0.reg, 0), (5, ht.reg, 0), (6, hb.reg, 0)]
        if normal is not None:
            src.append((3, normal.reg, 0))
        inst = Inst(OP["BUMP"], 1 if n.values.get("invert") else 0, Reg(), 0, src)
        if normal is None:
            inst.par.append((3, 255))
        self.code.append(inst)
        return Value(inst.dst, "vector")

    # -- converters -----------------------------------------------------------------------------
    def node_math(self, n):
        op = str(n.values.get("operation", "ADD")).upper()
        mode = (MATH_OPS.index(op) if op in MATH_OPS else 0) | (128 if n.values.get("use_clamp") else 0)
        return self.new("MATH", mode, src=[(1, self.input(n, "Value", 0).reg, 0), (2, self.input(n, "Value", 1).reg, 0),
                                           (3, self.input(n, "Value", 2).reg, 0)])

    def node_vector_math(self, n):
        op = str(n.values.get("operation", "ADD")).upper()
        mode = VECTOR_OPS.index(op) if op in VECTOR_OPS else 0
        v = self.new("VMATH", mode, src=[(1, self.input(n, "Vector", 0).reg, 0), (2, self.input(n, "Vector", 1).reg, 0),
                                         (3, self.input(n, "Scale").reg, 0)], kind="vector")
        scalar = Value(v.reg, "float") if op in VECTOR_SCALAR else self.as_float(v)
        return [v, scalar]

    def node_map_range(self, n):
        return self.new("MAP_RANGE", 1 if n.values.get("clamp", True) else 0,
                        src=[(1, self.input(n, "Value").reg, 0), (2, self.input(n, "From Min").reg, 0),
                             (3, self.input(n, "From Max").reg, 0), (4, self.input(n, "To Min").reg, 0),
                             (5, self.input(n, "To Max").reg, 0)])

    def node_clamp(self, n):
        return self.new("CLAMP", 0, src=[(1, self.input(n, "Value").reg, 0), (2, self.input(n, "Min").reg, 0),
                                         (3, self.input(n, "Max").reg, 0)])

    def node_separate_xyz(self, n):
        v = self.input(n, "Vector")
        return [self.swizzle(v, 0), self.swizzle(v, 1), self.swizzle(v, 2)]

    def node_combine_xyz(self, n):
        x, y, z = self.input(n, "X"), self.input(n, "Y"), self.input(n, "Z")
        return self.new("PACK", 0, src=[(1, x.reg, 0), (2, y.reg, 0), (3, z.reg, 0), (4, self.const(1.0).reg, 0)],
                        kind="vector")

    def node_separate_color(self, n):
        v = self.input(n, "Color")
        return [self.swizzle(v, 0), self.swizzle(v, 1), self.swizzle(v, 2)]

    def node_combine_color(self, n):
        r, g, b = self.input(n, "Red"), self.input(n, "Green"), self.input(n, "Blue")
        return self.new("PACK", 0, src=[(1, r.reg, 0), (2, g.reg, 0), (3, b.reg, 0), (4, self.const(1.0).reg, 0)],
                        kind="color")

    # -- whole tree -----------------------------------------------------------------------------
    def compile(self):
        out = None
        for node in self.tree.nodes:
            if node.type.idname == "material_output":
                out = node
        if out is None or (out.id, 0) not in self.links:
            return None
        src = self.links[(out.id, 0)][0]
        if (src.type.idname == "principled_bsdf" and not src.values
                and not any(key[0] == src.id for key in self.links)):
            return None   # the default tree: the flat closure says it all, no program needed
        surface = self.as_kind(self.output(*self.links[(out.id, 0)]), "shader")
        self.emit("OUTPUT", 0, None, 0, src=[(1, surface.reg, 0)])
        return self.allocate()

    def allocate(self):
        """Linear scan: virtual registers -> the shader's physical registers, then encode."""
        last = {}   # last instruction that reads or writes each register
        for i, ins in enumerate(self.code):
            for _, reg, _ in ins.src:
                last[id(reg)] = i
            if ins.dst is not None:
                last[id(ins.dst)] = max(last.get(id(ins.dst), -1), i)
        free = [True] * NREG

        def grab(size):
            for base in range(NREG - size + 1):
                if all(free[base:base + size]):
                    for k in range(base, base + size):
                        free[k] = False
                    return base
            raise CompileError("material too complex for the path tracer (out of registers)")

        alive = []
        words = []
        for i, ins in enumerate(self.code):
            if ins.data is not None:
                words.extend(ins.data)
                continue
            if ins.dst is not None and ins.dst.phys is None:
                ins.dst.phys = grab(ins.dst.size)
                alive.append(ins.dst)
            w = [0] * 8
            w[0] = ins.op | (ins.mode & 255) << 8 | ((ins.dst.phys + ins.dst_k) if ins.dst is not None else 0) << 16
            for idx, reg, comp in ins.src:
                if reg.phys is None:
                    raise CompileError("internal: register read before it is written")
                w[idx] = reg.phys | (comp & 3) << 8
            for idx, val in ins.par:
                w[idx] = val & 0xFFFFFFFF
            words.extend(w)
            # free registers whose last read was this instruction (never the one just written)
            for reg in list(alive):
                if last.get(id(reg), -1) <= i and reg is not ins.dst:
                    for k in range(reg.phys, reg.phys + reg.size):
                        free[k] = True
                    alive.remove(reg)
        return struct.pack(f"<{len(words)}I", *words)


# =============================================================================
# Public API
# =============================================================================

def flat_closure(mat):
    """24 floats: the material's flat values as a closure (see module docstring)."""
    if mat is None:
        return [0.8, 0.8, 0.8, 0.0, 0, 0, 0, 0.5, 1.5, 0, 1.0, 0, 1.0, 0.2, 0.1, 0.05, 0, 0.03, 0, 0, 0, 0, 0, 0]
    base = [srgb_to_linear(c) for c in mat.base_color[:3]]
    em = [srgb_to_linear(c) * mat.emission_strength for c in mat.emission[:3]]
    rad = list(getattr(mat, "subsurface_radius", (1.0, 0.2, 0.1)))[:3]
    return [*base, float(mat.metallic), *em, float(mat.roughness),
            float(getattr(mat, "ior", 1.5)), float(getattr(mat, "transmission", 0.0)),
            float(getattr(mat, "alpha", 1.0)), float(getattr(mat, "subsurface_weight", 0.0)),
            *rad, float(getattr(mat, "subsurface_scale", 0.05)),
            float(getattr(mat, "coat_weight", 0.0)), float(getattr(mat, "coat_roughness", 0.03)), 0.0, 0.0,
            0.0, 0.0, 0.0, 0.0]


class Compiled:
    __slots__ = ("closure", "program", "alpha_program", "textures", "error", "uses_generated", "volume")

    def __init__(self, closure, program=b"", alpha_program=False, textures=(), error=None, uses_generated=False,
                 volume=None):
        self.closure, self.program, self.alpha_program = closure, program, alpha_program
        self.textures, self.error, self.uses_generated = list(textures), error, uses_generated
        self.volume = volume

    def core(self):
        """The tuple VulkanViewport.path_trace takes per material."""
        if self.volume is None:
            return (self.closure, self.program, self.alpha_program)
        return (self.closure, self.program, self.alpha_program, self.volume)


# -- volumes -----------------------------------------------------------------------------------------
VOLUME_NODES = {"principled_volume", "volume_scatter", "volume_absorption"}


def _volume_value(node, name, links, color=False):
    """Constant input of a volume node (unlinked value, or a Value / RGB node linked to it)."""
    idx = next(i for i, (n, _) in enumerate(node.type.inputs) if n == name)
    src = links.get((node.id, idx))
    if src is not None:
        from_node = src[0]
        if from_node.type.idname == "rgb":
            raw = from_node.values.get("color", (0.5, 0.5, 0.5))
        elif from_node.type.idname == "value":
            raw = from_node.values.get("value", 0.5)
        else:
            raise CompileError(f"{node.type.label}.{name}: only constant (or Value / RGB) inputs are supported")
    else:
        raw = node.values.get(name, DEFAULTS[node.type.idname][name])
    if color:
        if not isinstance(raw, (list, tuple)):
            raw = (raw, raw, raw)
        return [srgb_to_linear(float(c)) for c in raw[:3]]
    return float(raw[0] if isinstance(raw, (list, tuple)) else raw)


def _volume_terms(node, links, depth=0):
    """(scattering rgb, absorption rgb, emission rgb, anisotropy) of a volume shader sub-tree,
    with Cycles' definitions (Principled Volume: sigma_s = color * density, sigma_a = density *
    (1 - color) * (1 - absorption color))."""
    if depth > 16:
        raise CompileError("volume shader tree too deep")
    t = node.type.idname
    zero = [0.0, 0.0, 0.0]
    if t == "principled_volume":
        col = _volume_value(node, "Color", links, True)
        dens = max(0.0, _volume_value(node, "Density", links))
        absc = _volume_value(node, "Absorption Color", links, True)
        ss = [c * dens for c in col]
        sa = [dens * max(0.0, 1.0 - c) * max(0.0, 1.0 - a) for c, a in zip(col, absc)]
        em_s = _volume_value(node, "Emission Strength", links)
        em = [c * em_s for c in _volume_value(node, "Emission Color", links, True)]
        return ss, sa, em, _volume_value(node, "Anisotropy", links)
    if t == "volume_scatter":
        dens = max(0.0, _volume_value(node, "Density", links))
        return [c * dens for c in _volume_value(node, "Color", links, True)], zero, zero, \
            _volume_value(node, "Anisotropy", links)
    if t == "volume_absorption":
        dens = max(0.0, _volume_value(node, "Density", links))
        return zero, [dens * max(0.0, 1.0 - c) for c in _volume_value(node, "Color", links, True)], zero, 0.0
    if t == "emission":
        strength = _volume_value(node, "Strength", links)
        return zero, zero, [c * strength for c in _volume_value(node, "Color", links, True)], 0.0
    if t in ("add_shader", "mix_shader"):
        first = 1 if t == "mix_shader" else 0
        fac = 0.5
        if t == "mix_shader":
            if (node.id, 0) in links:
                raise CompileError("Mix Shader of volumes needs a constant Fac")
            fac = min(1.0, max(0.0, float(node.values.get("Fac", 0.5))))
        parts = []
        for k, w in ((first, 1.0 - fac if t == "mix_shader" else 1.0), (first + 1, fac if t == "mix_shader" else 1.0)):
            src = links.get((node.id, k))
            if src is not None:
                parts.append((w, _volume_terms(src[0], links, depth + 1)))
        ss, sa, em, gsum, wsum = [0.0] * 3, [0.0] * 3, [0.0] * 3, 0.0, 0.0
        for w, (s1, a1, e1, g1) in parts:
            ss = [x + w * y for x, y in zip(ss, s1)]
            sa = [x + w * y for x, y in zip(sa, a1)]
            em = [x + w * y for x, y in zip(em, e1)]
            weight = w * sum(s1)
            gsum += g1 * weight
            wsum += weight
        return ss, sa, em, gsum / wsum if wsum > 0 else 0.0
    raise CompileError(f"{node.type.label} is not a volume shader")


def _find_grid_node(node, links, depth=0):
    """The Principled Volume node of a volume sub-tree that names grids, if any."""
    if depth > 16:
        return None
    if node.type.idname == "principled_volume":
        return node if node.values.get("density_grid") or node.values.get("emission_grid") else None
    for k in range(len(node.type.inputs)):
        src = links.get((node.id, k))
        if src is not None and src[0].type.outputs and src[0].type.outputs[0][1] == "shader":
            found = _find_grid_node(src[0], links, depth + 1)
            if found is not None:
                return found
    return None


def volume_of(mat, grid_slot=None):
    """The 24 floats of a material's volume (see PTMaterial::volume), or None. Grids named on a
    Principled Volume node (``density_grid`` / ``emission_grid``: "file.vdb#name") are looked up with
    `grid_slot(ref)` -> render.volumes.Grid or None; without one the volume is homogeneous.
    Raises CompileError for trees the path tracer cannot represent."""
    tree = getattr(mat, "node_tree", None) if mat is not None and getattr(mat, "use_nodes", True) else None
    if tree is None:
        return None
    out = next((n for n in tree.nodes if n.type.idname == "material_output"), None)
    if out is None:
        return None
    links = {(l.to_node.id, l.to_socket): (l.from_node, l.from_socket) for l in tree.links}
    src = links.get((out.id, 1))
    if src is None:
        return None
    ss, sa, em, g = _volume_terms(src[0], links)
    flags = 1.0 + (2.0 if (out.id, 0) not in links else 0.0)
    vol = [*ss, max(-0.99, min(0.99, g)), *sa, flags, *em, 0.0,
           0.0, 0.0, 0.0, -1.0, 1.0, 1.0, 1.0, -1.0, 1.0, 1.0, 0.0, 0.0]
    node = _find_grid_node(src[0], links)
    if node is not None and grid_slot is not None:
        dens = grid_slot(node.values["density_grid"]) if node.values.get("density_grid") else None
        emis = None
        if dens is not None and node.values.get("emission_grid"):
            emis = grid_slot(node.values["emission_grid"], like=dens)   # resampled onto the density block
        # Grids need a density grid (it bounds the medium) and a mesh that is only their bounds.
        if dens is not None and flags >= 3.0:
            vol[12:15] = dens.box_min
            vol[16:19] = dens.box_max
            vol[15] = float(dens.slot)
            vol[20] = max(dens.max_value, 1e-6)
            if emis is not None:
                vol[19] = float(emis.slot)
                vol[21] = 1.0 / emis.max_value if emis.max_value > 0 else 1.0
    return vol


def compile_material(mat, texture_slot=None, bounds=None, grid_slot=None):
    """Compile `mat` for the path tracer. Never raises: a tree that cannot be compiled falls back
    to the flat values (``error`` says why). `texture_slot(path, srgb)` -> slot or None loads
    images; `bounds` = (min xyz, size xyz) of the mesh for Generated coordinates."""
    flat = flat_closure(mat)
    if mat is None or not getattr(mat, "use_nodes", True) or mat.node_tree is None:
        return Compiled(flat)
    try:
        volume = volume_of(mat, grid_slot)
        vol_error = None
    except CompileError as exc:
        volume, vol_error = None, str(exc)
    prio = float(getattr(mat, "nested_priority", 0) or 0)
    if prio > 0:   # nesting priority rides in the volume block (vol[5].z); an empty one if needed
        if volume is None:
            volume = [0.0] * 12 + [0.0, 0.0, 0.0, -1.0, 1.0, 1.0, 1.0, -1.0, 1.0, 1.0, 0.0, 0.0]
        volume[22] = prio
    if volume is not None and volume[7] >= 2.0:
        return Compiled(flat, volume=volume)   # only a volume: the mesh just bounds it
    c = Compiler(mat, texture_slot)
    if bounds is not None:
        c.bounds = bounds
    try:
        prog = c.compile()
    except CompileError as exc:
        return Compiled(flat, error=str(exc), volume=volume)
    if prog is None:
        return Compiled(flat, error=vol_error, volume=volume)
    return Compiled(flat, prog, c.alpha_program, c.textures, error=vol_error, uses_generated=c.uses_generated,
                    volume=volume)


def preview_color(mat, image_average=None):
    """sRGB colour for solid / material preview: an image on Base Color shows its average."""
    if mat is None:
        return (0.8, 0.8, 0.8)
    tree = mat.node_tree
    if tree is not None and getattr(mat, "use_nodes", True):
        links = {(l.to_node.id, l.to_socket): l.from_node for l in tree.links}
        for node in tree.nodes:
            if node.type.idname != "principled_bsdf":
                continue
            src = links.get((node.id, 0))
            if src is None:
                break
            if src.type.idname == "image_texture" and image_average and src.values.get("image"):
                avg = image_average(src.values["image"])
                if avg is not None:
                    return avg
            if src.type.idname == "rgb":
                return tuple(src.values.get("color", (0.5, 0.5, 0.5))[:3])
            break
    return tuple(mat.base_color[:3])
