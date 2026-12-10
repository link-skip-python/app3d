"""Cloth: objects with a Cloth simulation are Jolt soft bodies in the rigid body world (sim/rigid.py).

The cloth simulates the object's own mesh (before its modifiers, so a Subdivision after it smooths
the result). Its vertices start where the mesh is at the scene's first frame and are cached per
frame in world space; the deformed mesh reaches the viewport, the renderer and the modifier stack
through ``modifiers.DEFORMERS``. ``obj.data`` keeps the rest shape.

Pins: vertices whose weight in the ``pin_group`` vertex group is 0.5 or more don't fall. They ride
with the object, so keyframing the object's transform drags the cloth by its pins.

Colliders: rigid bodies (active and passive) and objects with a Collision simulation, which only
cloth meets (a mannequin, a table). Keyframed Collision objects move (kinematic), carrying the
cloth along by friction; their shape is the one at the first frame.
Cloth does not collide with itself or with other cloth (Jolt has no soft-soft contacts).

Settings (sim/physics.py Cloth) map onto XPBD compliances: higher ``tension`` stretches less,
higher ``bending`` folds less, ``air_damping`` slows everything, ``pressure`` inflates closed meshes.
"""

from ..core import anim
from ..core.mathutils import Mat4
from ..core.scene import Mesh

# name -> settings: what each fabric changes (the rest keep their defaults)
PRESETS = {
    "Silk": {"vertex_mass": 0.15, "tension": 5.0, "bending": 0.05, "air_damping": 1.0, "friction": 0.3},
    "Cotton": {"vertex_mass": 0.3, "tension": 15.0, "bending": 0.5, "air_damping": 1.0, "friction": 0.5},
    "Denim": {"vertex_mass": 1.0, "tension": 40.0, "bending": 10.0, "air_damping": 1.0, "friction": 0.6},
    "Leather": {"vertex_mass": 0.4, "tension": 80.0, "bending": 25.0, "air_damping": 1.0, "friction": 0.7},
    "Rubber": {"vertex_mass": 0.3, "tension": 1.0, "bending": 25.0, "air_damping": 1.0, "friction": 0.9},
}
PIN_WEIGHT = 0.5


def cloth_objects(scene):
    return [o for o in scene.objects if "cloth" in o.simulations and isinstance(o.data, Mesh) and o.data.faces
            and "rigid_body" not in o.simulations]


def collider_objects(scene):
    return [o for o in scene.objects if "collision" in o.simulations and isinstance(o.data, Mesh) and o.data.faces
            and "rigid_body" not in o.simulations and "cloth" not in o.simulations]


def keyed_matrix(obj, frame):
    """The object's matrix at a frame from its keyframes (its own transform where unkeyed)."""
    loc = anim.evaluate_path(obj, "location", frame)
    rot = anim.evaluate_path(obj, "rotation", frame)
    scl = anim.evaluate_path(obj, "scale", frame)
    return Mat4.compose(tuple(loc) if loc else tuple(obj.location), tuple(rot) if rot else tuple(obj.rotation),
                        tuple(scl) if scl else tuple(obj.scale))


def pins(obj):
    """Vertex indices held by the pin group."""
    group = obj.simulations["cloth"].settings.get("pin_group") or ""
    weights = obj.data.vertex_groups.get(group) if group else None
    if not weights:
        return []
    return [i for i, w in enumerate(weights[:len(obj.data.verts)]) if w >= PIN_WEIGHT]


def native_settings(obj, scene):
    """add_cloth keyword arguments from the object's Cloth settings."""
    st = obj.simulations["cloth"].settings
    tension = max(1e-3, float(st.get("tension", 15.0)))
    bending = max(1e-4, float(st.get("bending", 0.5)))
    thick = float(st.get("thickness", 0.01))
    for c in collider_objects(scene):
        thick = max(thick, float(c.simulations["collision"].settings.get("thickness_outer", 0.0)))
    return {
        "edge_compliance": 1e-4 / tension,
        "shear_compliance": 1e-3 / tension,
        "bend_compliance": 0.5 / bending,
        "iterations": max(1, int(st.get("quality", 5)) * 2),
        "damping": 0.5 * max(0.0, float(st.get("air_damping", 1.0))),
        "friction": max(0.0, float(st.get("friction", 0.5))),
        "pressure": max(0.0, float(st.get("pressure", 0.0))),
        "thickness": max(0.0, thick),
    }


def signature(scene):
    """What the cloth part of the world depends on (cache key)."""
    parts = []
    for o in cloth_objects(scene):
        sim = o.simulations["cloth"]
        parts.append(("cloth", id(o), o.data.version, len(o.data.verts), len(o.data.faces),
                      tuple(sorted((k, repr(v)) for k, v in sim.settings.items())),
                      tuple(pins(o)), tuple(keyed_matrix(o, scene.frame_start).m),
                      repr(anim.curves(o)) if anim.is_animated(o) else None))
    for o in collider_objects(scene):
        parts.append(("collider", id(o), o.data.version, len(o.data.verts), tuple(keyed_matrix(o, scene.frame_start).m),
                      repr(anim.curves(o)) if anim.is_animated(o) else None,
                      tuple(sorted((k, repr(v)) for k, v in o.simulations["collision"].settings.items()))))
    return tuple(parts)


class Cloth:
    """One cloth object in a native world."""

    def __init__(self, world, obj, scene):
        self.obj = obj
        mesh = obj.data
        self.local = [(v.x, v.y, v.z) for v in mesh.verts]
        m = keyed_matrix(obj, scene.frame_start)
        rest = [c for v in self.local for c in tuple(m.transform3(v))]
        tris = [i for f in mesh.faces for k in range(1, len(f) - 1) for i in (f[0], f[k], f[k + 1])]
        st = obj.simulations["cloth"].settings
        inv = 1.0 / max(1e-6, float(st.get("vertex_mass", 0.3)))
        inv_mass = [inv] * len(self.local)
        self.pins = pins(obj)
        for i in self.pins:
            inv_mass[i] = 0.0
        self.animated = bool(self.pins) and anim.is_animated(obj)
        self.body = world.add_cloth(rest, tris, inv_mass, **native_settings(obj, scene))
        self.targets = list(rest)
        self.rest = rest

    def move_pins(self, world, frame, dt):
        if not self.animated:
            return
        m = keyed_matrix(self.obj, frame)
        for i in self.pins:
            p = m.transform3(self.local[i])
            self.targets[3 * i:3 * i + 3] = (p.x, p.y, p.z)
        world.move_cloth_pins(self.body, self.targets, dt)


def add_colliders(world, scene):
    """Collision objects as cloth-only bodies. Returns [(body, object)] of the keyframed ones."""
    from ..core import modifiers
    from . import rigid
    moving = []
    for o in collider_objects(scene):
        mesh = modifiers.evaluated(o, scene)
        sx, sy, sz = o.scale
        verts = [c for v in mesh.verts for c in (v.x * sx, v.y * sy, v.z * sz)]
        tris = [i for f in mesh.faces for k in range(1, len(f) - 1) for i in (f[0], f[k], f[k + 1])]
        friction = max(0.0, float(o.simulations["collision"].settings.get("friction", 5.0))) / 10.0
        animated = anim.is_animated(o)
        loc, rot = rigid._keyed(o, scene.frame_start)
        i = world.add_body("MESH", "KINEMATIC" if animated else "STATIC", verts, tris, loc, rigid.quat_from_euler(*rot),
                           friction=friction, cloth_collider=True)
        if animated:
            moving.append((i, o))
    return moving


# -- the deformed mesh -------------------------------------------------------------------------------
class _Deformer:
    """modifiers.DEFORMERS entry: the cloth's current shape in the object's local space."""

    @staticmethod
    def deform(obj, scene):
        if "cloth" not in obj.simulations or scene is None:
            return None
        from . import rigid
        w = rigid._worlds.get(scene)
        state = w.cloth_now.get(obj) if w is not None else None
        if state is None:
            return None
        key, flat = state
        if len(flat) != 3 * len(obj.data.verts):
            return None
        inv = obj.matrix_world().inverted()
        return key, [inv.transform3(flat[3 * i:3 * i + 3]) for i in range(len(flat) // 3)]


def _install():
    from ..core import modifiers
    if not any(isinstance(d, _Deformer) for d in modifiers.DEFORMERS):
        modifiers.DEFORMERS.append(_Deformer())


_install()
