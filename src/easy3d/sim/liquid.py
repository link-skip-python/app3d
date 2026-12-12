"""Liquids: a Liquid Fluid Domain simulated by the native FLIP solver (core.FlipSim, flip.hpp).

The domain is a mesh whose world bounding box holds the liquid (``resolution`` cells along its
longest side); its walls are solid. Fluid Flow objects of type Liquid inside it add liquid:
Geometry fills their volume once at the first frame (a dam, a glass of water), Inflow keeps
pouring (``velocity`` aims the spout), Outflow drains. Fluid Effector objects are obstacles the
liquid flows around and rests on. Flows and effectors follow their keyframes.

Like the other simulations it runs from the scene's first frame as the timeline plays and caches
each frame (the surface mesh, compressed); scrubbing back reads the cache, edits start it again.
A managed object (``props["liquid_of"]``) shows the surface, with a water material; the domain
itself is drawn as its bounds.
"""

import array
import math
import weakref
import zlib

from ..core import anim, log
from ..core import busy
from ..core.mathutils import Vec3
from ..core.scene import Mesh
from .cloth import keyed_matrix
from .smoke import _settings_key, _velocity, _world_mesh, bounds


def available():
    from ..core.native import core
    return core is not None and hasattr(core, "FlipSim")


def domains(scene):
    return [o for o in scene.objects if "fluid_domain" in o.simulations and isinstance(o.data, Mesh) and o.data.verts
            and o.simulations["fluid_domain"].settings.get("domain_type", "Liquid") == "Liquid"]


def flows(scene):
    return [o for o in scene.objects if "fluid_flow" in o.simulations and isinstance(o.data, Mesh) and o.data.faces
            and o.simulations["fluid_flow"].settings.get("flow_type") == "Liquid"]


def effectors(scene):
    from .smoke import effectors as gas_effectors
    return gas_effectors(scene)


def liquid_object(scene, domain):
    return next((o for o in scene.objects if o.props.get("liquid_of") == domain.name), None)


def is_liquid(obj):
    return "liquid_of" in obj.props


class LiquidDomain:
    """The cache of one domain (see the module docstring)."""

    def __init__(self, domain):
        self.domain_ref = weakref.ref(domain)
        self.sim = None
        self.sig = None
        self.cache = {}       # frame -> (zlib float32 verts, zlib int32 tris, particle count, mean position)
        self.last = None
        self.shown = None

    def signature(self, scene):
        d = self.domain_ref()
        parts = [(id(d), _settings_key(d.simulations["fluid_domain"]), d.data.version, len(d.data.verts),
                  tuple(keyed_matrix(d, scene.frame_start).m))]
        for o in flows(scene) + effectors(scene):
            sim = o.simulations.get("fluid_flow") or o.simulations.get("fluid_effector")
            parts.append((id(o), _settings_key(sim), o.data.version, len(o.data.verts),
                          tuple(keyed_matrix(o, scene.frame_start).m),
                          repr(anim.curves(o)) if anim.is_animated(o) else None))
        return (tuple(parts), tuple(scene.gravity), scene.fps, scene.frame_start,
                float(getattr(scene, "time_scale", 1.0)))

    def invalidate(self):
        self.sim = None
        self.cache.clear()
        self.last = None
        self.shown = None
        d = self.domain_ref()
        if d is not None and "fluid_domain" in d.simulations:
            d.simulations["fluid_domain"].baked = False

    def _build(self, scene):
        from ..core.native import core
        d = self.domain_ref()
        st = d.simulations["fluid_domain"].settings
        lo, hi = bounds(d, scene)
        size = [max(1e-3, b - a) for a, b in zip(lo, hi)]
        res = max(8, min(400, int(st.get("resolution", 64))))
        voxel = max(size) / res
        n = [max(4, int(math.ceil(s / voxel - 1e-6))) for s in size]
        self.sim = core.FlipSim(n[0], n[1], n[2], voxel, lo)
        ls = self.sim.settings
        g = scene.gravity
        ls.gravity = (g.x, g.y, g.z)
        ls.flip_ratio = float(st.get("flip_ratio", 0.95))
        self.ids = {}
        self.last = scene.frame_start
        self._sources(scene, scene.frame_start, first=True)
        self.cache.clear()
        self._store(scene.frame_start)

    def _sources(self, scene, frame, first=False):
        fps = max(1, int(scene.fps))
        for o in effectors(scene):   # obstacles first, so liquid is not seeded inside them
            i = self.ids.setdefault(("effector", id(o)), len(self.ids))
            if not first and not anim.is_animated(o):
                continue
            verts, tris = _world_mesh(o, scene, frame)
            self.sim.set_obstacle(i, verts, tris, _velocity(o, frame, fps) if anim.is_animated(o) else (0.0, 0.0, 0.0))
        for o in flows(scene):
            st = o.simulations["fluid_flow"].settings
            i = self.ids.setdefault(("flow", id(o)), len(self.ids))
            behavior = st.get("flow_behavior", "Geometry")
            vel = tuple(float(c) for c in st.get("velocity", (0.0, 0.0, 0.0)))
            if st.get("initial_velocity", False) and anim.is_animated(o):
                vel = tuple(a + b for a, b in zip(vel, _velocity(o, frame, fps)))
            if behavior == "Geometry":
                if first:
                    verts, tris = _world_mesh(o, scene, frame)
                    self.sim.add_liquid(verts, tris, vel)
                continue
            if not first and not anim.is_animated(o):
                continue
            verts, tris = _world_mesh(o, scene, frame)
            self.sim.set_emitter(i, verts, tris, vel, outflow=behavior == "Outflow")

    def _store(self, frame):
        st = self.domain_ref().simulations["fluid_domain"].settings
        verts, tris = self.sim.mesh(int(st.get("mesh_subdivide", 1)), float(st.get("particle_radius", 0.5)),
                                    int(st.get("mesh_smoothing", 3)))
        self.cache[frame] = (zlib.compress(array.array("f", verts).tobytes(), 1),
                             zlib.compress(array.array("i", tris).tobytes(), 1), self.sim.particle_count,
                             tuple(self.sim.mean_position()))

    def _step_to(self, scene, frame):
        d = self.domain_ref()
        st = d.simulations["fluid_domain"].settings
        fps = max(1, int(scene.fps))
        dt = float(getattr(scene, "time_scale", 1.0)) * float(st.get("time_scale", 1.0)) / fps
        first = self.last
        while self.last < frame:
            busy.tick(f"Liquid: frame {self.last + 1} of {frame}", (self.last - first) / max(1, frame - first))
            nxt = self.last + 1
            self._sources(scene, nxt)
            self.sim.step(dt)
            self.last = nxt
            self._store(nxt)

    def ensure(self, scene, frame):
        sig = self.signature(scene)
        if sig != self.sig:
            self.invalidate()
            self.sig = sig
        start, end = scene.frame_start, max(scene.frame_start, scene.frame_end)
        f = min(max(int(math.floor(frame)), start), end)
        if f not in self.cache:
            if self.sim is None or self.last is None or self.last > f:
                self._build(scene)
            self._step_to(scene, f)
        return f

    def surface(self, frame):
        """(verts [Vec3], faces [(a, b, c)]) of a cached frame, or None."""
        entry = self.cache.get(int(frame))
        if entry is None:
            return None
        v = array.array("f")
        v.frombytes(zlib.decompress(entry[0]))
        t = array.array("i")
        t.frombytes(zlib.decompress(entry[1]))
        return ([Vec3(v[i], v[i + 1], v[i + 2]) for i in range(0, len(v), 3)],
                [(t[i], t[i + 1], t[i + 2]) for i in range(0, len(t), 3)])

    def show(self, scene, frame):
        d = self.domain_ref()
        obj = make_object(scene, d)
        if self.shown == (frame, self.sig):
            return
        surf = self.surface(frame)
        m = obj.data
        if surf is None:
            m.verts, m.faces = [], []
        else:
            m.verts, m.faces = surf
        m.uvs = None
        m.selected_verts, m.selected_faces = set(), set()
        m.face_material = None
        m.touch()
        obj.location, obj.rotation, obj.scale = Vec3(), Vec3(), Vec3(1, 1, 1)
        obj.visible = bool(m.faces)
        self.shown = (frame, self.sig)


def water_material(name):
    from ..materials.material import Material
    m = Material(name, (0.8, 0.92, 1.0))
    m.roughness, m.transmission, m.ior, m.metallic = 0.02, 1.0, 1.333, 0.0
    m.nested_priority = 1   # inside a glass, the water wins where they overlap
    for n in m.node_tree.nodes:
        if n.type.idname == "principled_bsdf":
            n.values.update({"Base Color": [0.8, 0.92, 1.0], "Roughness": 0.02, "Transmission": 1.0, "IOR": 1.333})
    return m


def make_object(scene, domain):
    """The domain's liquid surface (created once)."""
    obj = liquid_object(scene, domain)
    if obj is not None:
        return obj
    from ..core.scene import Object
    obj = Object(f"{domain.name} Liquid", "MESH", Mesh([], [], f"{domain.name} Liquid"))
    obj.data.smooth_angle = 180.0
    obj.materials = [water_material(f"{domain.name} Water")]
    obj.props["liquid_of"] = domain.name
    obj.visible = False
    scene.link(obj, select=False)
    return obj


_caches = weakref.WeakKeyDictionary()


def cache_of(domain):
    c = _caches.get(domain)
    if c is None:
        c = _caches[domain] = LiquidDomain(domain)
    return c


def evaluate(scene, frame):
    for d in domains(scene):
        if not any(o.props.get("liquid_of") == d.name for o in scene.objects) and not flows(scene):
            continue   # a bare domain (object.add FLUID_DOMAIN): nothing to show yet
        if d.props.get("display") != "BOUNDS":
            d.props["display"] = "BOUNDS"
        c = cache_of(d)
        try:
            f = c.ensure(scene, frame)
        except (ValueError, RuntimeError) as exc:
            log.warn(f"Liquid {d.name}: {exc}")
            continue
        c.show(scene, f)
    for obj in [o for o in scene.objects if is_liquid(o)]:
        if not any(d.name == obj.props["liquid_of"] for d in domains(scene)):
            obj.visible = False


def bake(scene):
    n = 0
    for d in domains(scene):
        c = cache_of(d)
        before = len(c.cache)
        c.ensure(scene, max(scene.frame_start, scene.frame_end))
        d.simulations["fluid_domain"].baked = True
        n += len(c.cache) - before
    evaluate(scene, scene.frame_current)
    return n


class _Evaluator:
    """Hooks liquid domains into frame changes (core/anim.py EVALUATORS)."""

    @staticmethod
    def evaluate(scene, frame):
        if available() and (domains(scene) or any(is_liquid(o) for o in scene.objects)):
            evaluate(scene, frame)

    @staticmethod
    def moves(scene):
        return available() and bool(domains(scene)) and bool(flows(scene))


if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
    anim.EVALUATORS.append(_Evaluator())
