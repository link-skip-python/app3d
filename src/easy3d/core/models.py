"""Built-in 3D models for objects that are not plain meshes (guns, humans, cameras, lights, ...).

Every model is a list of ``Part``s: a mesh plus its own look (colour, metallic, roughness,
emission), so a pistol can have a steel slide and a polymer grip. The GPU viewport draws the parts
as real lit, depth-tested, pickable 3D geometry; all parts of one object share its selection
outline.

Conventions (match the simulations and presets): metres, Z up. Guns fire along +X with the grip
at the origin. Cameras and lights point down -Z. Humans stand on Z = 0 and face -Y.

Models are rebuilt only when the object's type or relevant props change (``display_parts``).
"""

import math
from dataclasses import dataclass

from . import meshkit as mk
from .scene import Mesh

# -- looks ---------------------------------------------------------------------------------------------
STEEL_DARK = dict(color=(0.16, 0.16, 0.17), metallic=0.9, roughness=0.32)
STEEL = dict(color=(0.52, 0.52, 0.54), metallic=1.0, roughness=0.25)
POLYMER = dict(color=(0.085, 0.085, 0.09), metallic=0.0, roughness=0.62)
RUBBER = dict(color=(0.05, 0.05, 0.05), metallic=0.0, roughness=0.85)
WOOD = dict(color=(0.42, 0.24, 0.12), metallic=0.0, roughness=0.55)
SKIN = dict(color=(0.78, 0.74, 0.70), metallic=0.0, roughness=0.55)   # neutral mannequin
JOINT = dict(color=(0.55, 0.53, 0.50), metallic=0.0, roughness=0.5)
GLASS = dict(color=(0.05, 0.07, 0.09), metallic=0.3, roughness=0.08)
CAMERA_BODY = dict(color=(0.13, 0.13, 0.14), metallic=0.2, roughness=0.45)
HOUSING = dict(color=(0.20, 0.20, 0.21), metallic=0.6, roughness=0.4)
AXIS_RGB = {"X": (0.83, 0.26, 0.31), "Y": (0.51, 0.72, 0.19), "Z": (0.24, 0.49, 0.84)}


@dataclass
class Part:
    mesh: Mesh
    color: tuple = (0.8, 0.8, 0.8)
    metallic: float = 0.0
    roughness: float = 0.5
    emission: tuple = (0.0, 0.0, 0.0)   # linear, already multiplied by strength
    material: object = None             # a node Material (textured real bodies), else the flat values


def _part(shapes, name, look, smooth=30.0, emission=(0.0, 0.0, 0.0)):
    """shapes: list of (shape, transform) pairs."""
    b = mk.Builder()
    for shape, xf in shapes:
        b.add(shape, xf)
    return Part(b.mesh(name, smooth), emission=emission, **look)


def _on(shape, p0, p1):
    """Place a +Z-aligned shape (built with the right length) onto the segment p0 -> p1."""
    xf, _ = mk.along(p0, p1)
    return shape, xf


def _seg_len(p0, p1):
    return math.dist(p0, p1)


# ======================================================================================================
# Guns (barrel along +X, grip at the origin)
# ======================================================================================================
def pistol():
    W = 0.0235   # slide width
    slide_prof = mk.chamfer([(-0.032, 0.082), (0.158, 0.082), (0.158, 0.112), (-0.030, 0.112)], 0.0035)
    slide = mk.extrude(slide_prof, W)
    # Rear slide serrations: shallow ridges on both sides
    serr = [(mk.box(0.0022, W + 0.0012, 0.020, (-0.024 + i * 0.0055, 0, 0.097)), mk.IDENTITY) for i in range(6)]
    ejection = mk.box(0.034, 0.004, 0.011, (0.052, W / 2, 0.104))
    sights = [mk.box(0.009, 0.012, 0.006, (-0.024, 0, 0.115)),     # rear
              mk.box(0.004, 0.004, 0.0055, (0.150, 0, 0.1145))]     # front
    frame_prof = [(-0.030, 0.082), (0.150, 0.082), (0.150, 0.066), (0.062, 0.066), (0.055, 0.060),
                  (0.018, 0.060), (0.008, 0.066), (-0.030, 0.070)]
    frame = mk.extrude(mk.chamfer(frame_prof, 0.002), 0.022)
    rail = [mk.box(0.003, 0.0226, 0.0045, (0.098 + i * 0.012, 0, 0.0685)) for i in range(4)]   # rail slots
    # Grip, raked back ~18 degrees
    grip_prof = [(0.012, 0.066), (-0.010, -0.040), (-0.046, -0.040), (-0.044, -0.020),
                 (-0.034, 0.060), (-0.048, 0.078), (-0.040, 0.084), (-0.030, 0.078)]
    grip = mk.extrude(mk.chamfer(grip_prof, 0.003), 0.030)
    texture = []   # stippled grip panels: small blocks between the raked front and back straps
    for j in range(9):
        z = 0.046 - j * 0.0085
        x_front = 0.012 - (0.066 - z) * 0.2075 - 0.007
        x_back = -0.034 - (0.060 - z) * 0.125 + 0.006
        for i in range(4):
            x = x_back + (x_front - x_back) * (i + 0.5 * (j % 2)) / 4.0
            texture.append((mk.box(0.0035, 0.0315, 0.0035, (x, 0, z)), mk.IDENTITY))
    baseplate = mk.box(0.044, 0.033, 0.007, (-0.028, 0, -0.0425))
    guard_pts = ([(0.010, 0, 0.066), (0.014, 0, 0.050)] + mk.arc_points((0.026, 0, 0.046), 0.012, 180, 270, 4)
                 + [(0.050, 0, 0.034)] + mk.arc_points((0.050, 0, 0.046), 0.012, 270, 360, 4) + [(0.062, 0, 0.066)])
    guard = mk.sweep(guard_pts, 0.0035, sides=8)
    trigger = mk.sweep(mk.arc_points((0.050, 0, 0.068), 0.020, 200, 245, 6), 0.0028, sides=8)
    barrel = mk.cylinder(0.0068, 0.012, 20)                 # muzzle crown, along +X
    bore = mk.cylinder(0.0045, 0.004, 16)                   # dark bore just inside the crown
    hammer = mk.box(0.008, 0.008, 0.012, (-0.036, 0, 0.104))
    slide_stop = mk.box(0.016, 0.0255, 0.004, (0.030, 0, 0.078))
    return [
        _part([(slide, mk.IDENTITY)] + serr + [(ejection, mk.IDENTITY)], "Slide", STEEL_DARK),
        _part([(s, mk.IDENTITY) for s in sights + [hammer, slide_stop]], "Controls", STEEL_DARK),
        _part([(frame, mk.IDENTITY)] + [(r, mk.IDENTITY) for r in rail] + [(grip, mk.IDENTITY),
              (baseplate, mk.IDENTITY), (guard, mk.IDENTITY)], "Frame", POLYMER),
        _part(texture, "Grip Texture", RUBBER),
        _part([(trigger, mk.IDENTITY)], "Trigger", STEEL_DARK),
        _part([(barrel, mk.xform(t=(0.152, 0, 0.096), r=(0, 90, 0)))], "Barrel", STEEL, smooth=40),
        _part([(bore, mk.xform(t=(0.161, 0, 0.096), r=(0, 90, 0)))], "Bore", RUBBER, smooth=40),
    ]


def rifle():
    # Receiver + stock + barrel + handguard + magazine + optic. ~0.95 m long.
    recv = mk.extrude(mk.chamfer([(-0.10, 0.030), (0.20, 0.030), (0.20, 0.085), (-0.10, 0.085)], 0.006), 0.034)
    stock_prof = [(-0.10, 0.035), (-0.10, 0.082), (-0.40, 0.075), (-0.43, 0.090), (-0.45, 0.085),
                  (-0.45, -0.050), (-0.42, -0.055), (-0.33, -0.010), (-0.18, 0.012)]
    stock = mk.extrude(mk.chamfer(stock_prof, 0.006), 0.040)
    butt_pad = mk.extrude(mk.chamfer([(-0.462, -0.052), (-0.448, -0.052), (-0.448, 0.088), (-0.462, 0.088)], 0.004),
                          0.042)
    grip = mk.extrude(mk.chamfer([(-0.02, 0.032), (-0.045, -0.075), (-0.080, -0.075), (-0.062, 0.032)], 0.006),
                      0.030)
    handguard = mk.lathe([(0.022, 0.0), (0.024, 0.01), (0.024, 0.27), (0.021, 0.28)], 10)
    barrel = mk.lathe([(0.0095, 0.0), (0.0095, 0.25), (0.008, 0.26), (0.008, 0.46)], 18)
    brake = mk.lathe([(0.012, 0.0), (0.012, 0.055), (0.009, 0.06)], 18)
    bore = mk.cylinder(0.0045, 0.004, 14)
    mag_prof = [(0.06, 0.032), (0.12, 0.032), (0.135, -0.06), (0.145, -0.16), (0.095, -0.17),
                (0.083, -0.07), (0.07, 0.0)]
    magazine = mk.extrude(mk.chamfer(mag_prof, 0.004), 0.026)
    guard = mk.sweep([(0.000, 0, 0.032), (0.002, 0, 0.002), (0.055, 0, 0.000), (0.060, 0, 0.032)], 0.004, 8)
    trigger = mk.sweep(mk.arc_points((0.035, 0, 0.040), 0.026, 205, 250, 6), 0.003, 8)
    # Optic: tube with bells, on two rings
    tube = mk.lathe([(0.0, -0.05), (0.020, -0.05), (0.022, -0.035), (0.015, 0.0), (0.015, 0.16),
                     (0.025, 0.21), (0.025, 0.24), (0.0, 0.24)], 24)
    turret = mk.cylinder(0.010, 0.022, 16)
    rings = [mk.box(0.018, 0.036, 0.036, (x, 0, 0.115)) for x in (0.02, 0.15)]
    lens_front = mk.cylinder(0.022, 0.002, 24)
    rail = [mk.box(0.006, 0.024, 0.005, (-0.06 + i * 0.014, 0, 0.088)) for i in range(18)]
    z_axis = 0.068
    return [
        _part([(recv, mk.IDENTITY), (grip, mk.IDENTITY)] + [(r, mk.IDENTITY) for r in rail], "Receiver", POLYMER),
        _part([(stock, mk.IDENTITY)], "Stock", WOOD),
        _part([(butt_pad, mk.IDENTITY)], "Butt Pad", RUBBER),
        _part([(handguard, mk.xform(t=(0.20, 0, z_axis), r=(0, 90, 0)))], "Handguard", POLYMER, smooth=50),
        _part([(barrel, mk.xform(t=(0.20, 0, z_axis), r=(0, 90, 0))),
               (brake, mk.xform(t=(0.66, 0, z_axis), r=(0, 90, 0)))], "Barrel", STEEL_DARK, smooth=40),
        _part([(bore, mk.xform(t=(0.718, 0, z_axis), r=(0, 90, 0)))], "Bore", RUBBER),
        _part([(magazine, mk.IDENTITY)], "Magazine", STEEL_DARK),
        _part([(guard, mk.IDENTITY), (trigger, mk.IDENTITY)], "Trigger Group", STEEL_DARK),
        _part([(tube, mk.xform(t=(-0.05, 0, 0.14), r=(0, 90, 0))),
               (turret, mk.xform(t=(0.085, 0, 0.152))),
               (turret, mk.xform(t=(0.085, 0.012, 0.14), r=(-90, 0, 0)))]
              + [(r, mk.IDENTITY) for r in rings], "Optic", STEEL_DARK, smooth=40),
        _part([(lens_front, mk.xform(t=(0.19, 0, 0.14), r=(0, 90, 0)))], "Lens", GLASS),
    ]


GUN_MODELS = {"PISTOL": pistol, "RIFLE": rifle}


# ======================================================================================================
# Human mannequin (stands on Z = 0, faces -Y). Proportions scale with props["height"] (metres).
# ======================================================================================================
def human(height=1.8, build=1.0):
    k = height / 1.8
    w = build

    def P(x, y, z):
        return (x * k * w, y * k * w, z * k)

    body, joints = [], []

    def limb(a, b, r0, r1):
        ln = _seg_len(a, b)
        body.append(_on(mk.capsule(r0, ln, 14, 4, r2=r1), a, b))

    def joint(p, r):
        joints.append((mk.sphere(r, 14, 8), mk.xform(t=p)))

    # Torso: lathe profile scaled flat front-to-back
    torso = mk.lathe([(0.0, 0.0), (0.150, 0.0), (0.165, 0.08), (0.150, 0.20), (0.135, 0.28),
                      (0.165, 0.40), (0.190, 0.48), (0.180, 0.53), (0.090, 0.58), (0.0, 0.585)], 20)
    body.append((torso, mk.xform(t=P(0, 0, 0.92), s=(k * w, 0.62 * k * w, k))))
    pelvis = mk.lathe([(0.0, -0.10), (0.125, -0.085), (0.165, 0.0), (0.155, 0.06), (0.0, 0.065)], 20)
    body.append((pelvis, mk.xform(t=P(0, 0, 0.93), s=(k * w, 0.7 * k * w, k))))
    limb(P(0, 0, 1.49), P(0, 0.005, 1.58), 0.055 * k, 0.05 * k)                     # neck
    head = mk.sphere(0.105, 24, 14)
    body.append((head, mk.xform(t=P(0, -0.01, 1.68), s=(0.86 * k, 0.98 * k, 1.12 * k))))
    nose = mk.capsule(0.018, 0.03, 10, 3)
    body.append((nose, mk.xform(t=P(0, -0.09, 1.665), r=(90, 0, 0), s=(k, k, k))))

    for side in (-1, 1):
        sh, el, wr = P(0.20 * side, 0, 1.44), P(0.27 * side, 0.01, 1.15), P(0.30 * side, -0.02, 0.88)
        limb(sh, el, 0.050 * k, 0.042 * k)
        limb(el, wr, 0.040 * k, 0.032 * k)
        joint(sh, 0.058 * k)
        hand = mk.capsule(0.030, 0.10, 12, 4)
        body.append((hand, mk.xform(t=P(0.305 * side, -0.02, 0.87), r=(180, 0, 0), s=(1.0 * k, 0.55 * k, k))))
        hip, kn, an = P(0.095 * side, 0, 0.90), P(0.105 * side, -0.01, 0.49), P(0.11 * side, 0.01, 0.085)
        limb(hip, kn, 0.075 * k, 0.055 * k)
        limb(kn, an, 0.052 * k, 0.038 * k)
        foot = mk.extrude(mk.chamfer([(-0.05, 0.0), (0.20, 0.0), (0.21, 0.04), (0.10, 0.075), (-0.05, 0.08)],
                                     0.018), 0.09)
        body.append((foot, mk.xform(t=P(0.11 * side, 0.05, 0.0), r=(0, 0, -90), s=(k, k, k))))
    return [_part(body, "Body", SKIN, smooth=60), _part(joints, "Joints", JOINT, smooth=60)]


# ======================================================================================================
# Camera (looks down -Z, like Blender), lights (shine down -Z), empty, force field, speaker
# ======================================================================================================
def camera():
    """Film camera in camera space: looks down -Z, up is +Y (like Blender's camera)."""
    body = mk.box(0.20, 0.22, 0.30, (0, 0, 0.12))
    viewfinder = mk.box(0.05, 0.05, 0.12, (0.125, 0.05, 0.20))
    lens_barrel = mk.lathe([(0.0, 0.0), (0.075, 0.0), (0.075, 0.04), (0.068, 0.05), (0.068, 0.17),
                            (0.085, 0.20), (0.085, 0.24), (0.0, 0.24)], 28)
    glass = mk.cylinder(0.072, 0.004, 28)
    side = (0, 90, 0)   # disc axis along X
    reels = [(mk.cylinder(0.11, 0.035, 28), mk.xform(t=(-0.0175, 0.22, z), r=side)) for z in (0.03, 0.23)]
    hubs = [(mk.cylinder(0.03, 0.045, 16), mk.xform(t=(-0.0225, 0.22, z), r=side)) for z in (0.03, 0.23)]
    handle = mk.sweep([(0.10, 0.0, 0.04), (0.15, 0.0, 0.04), (0.15, 0.0, 0.22), (0.10, 0.0, 0.22)], 0.012, 8)
    return [
        _part([(body, mk.IDENTITY), (viewfinder, mk.IDENTITY)], "Body", CAMERA_BODY),
        _part([(lens_barrel, mk.xform(t=(0, 0, -0.03), r=(180, 0, 0)))], "Lens", HOUSING, smooth=40),
        _part([(glass, mk.xform(t=(0, 0, -0.276)))], "Glass", GLASS),
        _part(reels + hubs, "Reels", HOUSING, smooth=40),
        _part([(handle, mk.IDENTITY)], "Handle", RUBBER),
    ]


def light(light_type="Point", color=(1.0, 1.0, 1.0), power=1000.0):
    glow = tuple(c * 4.0 for c in color)
    if light_type == "Sun":
        disc = mk.sphere(0.16, 20, 10)
        rays = [_on(mk.capsule(0.012, 0.16, 8, 2), (math.cos(a) * 0.24, math.sin(a) * 0.24, 0),
                    (math.cos(a) * 0.42, math.sin(a) * 0.42, 0))
                for a in (i * math.tau / 8 for i in range(8))]
        beam = _on(mk.capsule(0.012, 1.0, 8, 2), (0, 0, -0.22), (0, 0, -1.25))
        return [_part([(disc, mk.IDENTITY)], "Sun", dict(color=color, metallic=0, roughness=0.4), emission=glow),
                _part(rays + [beam], "Rays", dict(color=(0.9, 0.8, 0.35), metallic=0, roughness=0.5),
                      emission=tuple(c * 1.5 for c in color))]
    if light_type == "Spot":
        housing = mk.lathe([(0.15, -0.11), (0.16, -0.10), (0.09, 0.12), (0.07, 0.18), (0.0, 0.18)], 28)
        lens = mk.cylinder(0.145, 0.006, 28, z0=-0.112)
        yoke = mk.sweep([(-0.19, 0, -0.02), (-0.19, 0, 0.22), (0.19, 0, 0.22), (0.19, 0, -0.02)], 0.012, 8)
        return [_part([(housing, mk.IDENTITY), (yoke, mk.IDENTITY)], "Housing", HOUSING, smooth=40),
                _part([(lens, mk.IDENTITY)], "Lens", dict(color=color, metallic=0, roughness=0.2), emission=glow)]
    if light_type == "Area":
        panel = mk.box(1.0, 1.0, 0.012, (0, 0, -0.006))
        frame = mk.box(1.06, 1.06, 0.04, (0, 0, 0.02))
        pointer = _on(mk.capsule(0.01, 0.5, 8, 2), (0, 0, -0.02), (0, 0, -0.55))
        return [_part([(frame, mk.IDENTITY)], "Frame", HOUSING),
                _part([(panel, mk.IDENTITY)], "Panel", dict(color=color, metallic=0, roughness=0.6), emission=glow),
                _part([pointer], "Direction", dict(color=(0.9, 0.8, 0.35), metallic=0, roughness=0.5))]
    # Point: a bulb on a small socket
    bulb = mk.lathe([(0.0, -0.13), (0.05, -0.12), (0.085, -0.08), (0.09, -0.03), (0.06, 0.03), (0.035, 0.06),
                     (0.035, 0.07)], 24)
    socket = mk.lathe([(0.04, 0.07), (0.04, 0.13), (0.025, 0.15), (0.0, 0.15)], 20)
    return [_part([(bulb, mk.IDENTITY)], "Bulb", dict(color=color, metallic=0, roughness=0.15), smooth=60,
                  emission=glow),
            _part([(socket, mk.IDENTITY)], "Socket", HOUSING, smooth=40)]


def empty():
    parts = []
    for axis, rotation in (("X", (0, 90, 0)), ("Y", (-90, 0, 0)), ("Z", (0, 0, 0))):
        shaft = mk.cylinder(0.012, 0.82, 10)
        tip = mk.lathe([(0.04, 0.0), (0.0, 0.18)], 16)
        parts.append(_part([(shaft, mk.xform(r=rotation)), (tip, mk.xform(t=_axis_point(axis, 0.82), r=rotation))],
                           f"{axis} Axis", dict(color=AXIS_RGB[axis], metallic=0, roughness=0.5), smooth=40))
    parts.append(_part([(mk.sphere(0.045, 16, 8), mk.IDENTITY)], "Origin", dict(color=(0.85, 0.85, 0.85),
                       metallic=0, roughness=0.5), smooth=60))
    return parts


def _axis_point(axis, d):
    return {"X": (d, 0, 0), "Y": (0, d, 0), "Z": (0, 0, d)}[axis]


def force_field():
    look = dict(color=(0.62, 0.40, 0.92), metallic=0, roughness=0.4)
    rings = [(mk.torus(r, 0.018, 48, 8), mk.xform(t=(0, 0, 0.02 * i))) for i, r in enumerate((1.0, 0.66, 0.33))]
    arrow = [_on(mk.cylinder(0.02, 0.9, 10), (0, 0, 0), (0, 0, 0.9)),
             (mk.lathe([(0.06, 0.0), (0.0, 0.22)], 16), mk.xform(t=(0, 0, 0.9)))]
    return [_part(rings + arrow, "Field", look, smooth=50, emission=(0.12, 0.05, 0.22))]


def speaker():
    cabinet = mk.extrude(mk.chamfer([(-0.18, -0.30), (0.18, -0.30), (0.18, 0.30), (-0.18, 0.30)], 0.03), 0.28,
                         plane="XY")
    woofer = mk.lathe([(0.13, 0.0), (0.10, 0.02), (0.03, 0.06), (0.0, 0.065)], 28)
    tweeter = mk.sphere(0.035, 16, 8)
    return [_part([(cabinet, mk.xform(t=(0.14, 0, 0.30), r=(0, -90, 0)))], "Cabinet", WOOD),
            _part([(woofer, mk.xform(t=(0.142, 0, 0.18), r=(0, 90, 0))),
                   (tweeter, mk.xform(t=(0.142, 0, 0.45), s=(0.5, 1, 1)))], "Drivers", RUBBER, smooth=50)]


# ======================================================================================================
def build(obj):
    """Parts for a non-mesh object, or None when it has no built-in model."""
    t = obj.type
    if t == "GUN":
        return GUN_MODELS.get(str(obj.props.get("gun_model", "PISTOL")).upper(), pistol)()
    if t == "HUMAN":
        return human(float(obj.props.get("height", 1.8)), float(obj.props.get("build", 1.0)))
    if t == "CAMERA":
        return camera()
    if t == "LIGHT":
        return light(obj.props.get("light_type", "Point"), tuple(obj.props.get("color", (1, 1, 1))),
                     float(obj.props.get("power", 1000.0)))
    if t == "EMPTY":
        return empty()
    if t == "FORCE_FIELD":
        return force_field()
    if t == "SPEAKER":
        return speaker()
    return None


def _signature(obj):
    p = obj.props
    return (obj.type, p.get("gun_model"), p.get("height"), p.get("build"), p.get("light_type"),
            tuple(p.get("color", ())) if obj.type == "LIGHT" else None)


def display_parts(obj):
    """Cached parts for an object (rebuilt when its type or model props change). Humans are
    skinned to their current pose (core/humanoid.py)."""
    if obj.type == "HUMAN":
        from . import humanoid
        return humanoid.display_parts(obj)
    sig = _signature(obj)
    cache = getattr(obj, "_display_cache", None)
    if cache is None or cache[0] != sig:
        cache = (sig, build(obj))
        obj._display_cache = cache
    return cache[1]


def has_model(obj):
    return obj.type in ("GUN", "HUMAN", "CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER")
