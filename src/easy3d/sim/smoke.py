"""Smoke and fire: a Gas Fluid Domain simulated by the native gas solver (core.GasSim, smoke.hpp).

The domain is a mesh whose world bounding box is the simulated space (``resolution`` cells along
its longest side). Fluid Flow objects inside it emit smoke, fire (fuel that burns into flame, heat
and soot) or both, from their whole volume (or their surface, for planes); Outflow ones empty what
they cover; Geometry ones emit once at the first frame. Fluid Effector objects are obstacles the gas
flows around. Flows and effectors follow their keyframes.

Like rigid bodies, the gas starts at the scene's first frame, runs forward as the timeline plays
and caches every frame it reaches (compressed density and flame grids); scrubbing back reads the
cache, and any change to the domain, flows or effectors starts it again.

The domain itself is drawn as its bounds (``props["display"] = "BOUNDS"``); a managed child object
(``props["gas_of"]``) carries the volume (density -> smoke, flame -> emission) for the path tracer.
"""

import math
import weakref
import zlib

from ..core import anim, log
from ..core import busy
from ..core.mathutils import Vec3
from ..core.scene import Mesh
from .cloth import keyed_matrix

FIRE_COLOR = (1.0, 0.5, 0.15)


def available():
    from ..core.native import core
    return core is not None and hasattr(core, "GasSim")


def domains(scene):
    return [o for o in scene.objects if "fluid_domain" in o.simulations and isinstance(o.data, Mesh) and o.data.verts
            and o.simulations["fluid_domain"].settings.get("domain_type", "Liquid") == "Gas"]


def flows(scene):
    return [o for o in scene.objects if "fluid_flow" in o.simulations and isinstance(o.data, Mesh) and o.data.faces
            and o.simulations["fluid_flow"].settings.get("flow_type", "Smoke") != "Liquid"]


def effectors(scene):
    return [o for o in scene.objects if "fluid_effector" in o.simulations and isinstance(o.data, Mesh) and o.data.faces
            and o.simulations["fluid_effector"].settings.get("effector_type", "Collision") == "Collision"]


def gas_object(scene, domain):
    return next((o for o in scene.objects if o.props.get("gas_of") == domain.name), None)


def is_gas(obj):
    return "gas_of" in obj.props


def bounds(domain, scene, frame=None):
    """World-space (min, max) of the domain at a frame (its keyframes; the current transform otherwise)."""
    from ..core import modifiers
    m = keyed_matrix(domain, scene.frame_start if frame is None else frame)
    pts = [m.transform3(v) for v in modifiers.evaluated(domain, scene).verts]
    return (tuple(min(p[a] for p in pts) for a in range(3)), tuple(max(p[a] for p in pts) for a in range(3)))


def _world_mesh(obj, scene, frame):
    from ..core import modifiers
    mesh = modifiers.evaluated(obj, scene)
    m = keyed_matrix(obj, frame)
    verts = [c for v in mesh.verts for c in tuple(m.transform3(v))]
    tris = [i for f in mesh.faces for k in range(1, len(f) - 1) for i in (f[0], f[k], f[k + 1])]
    return verts, tris


def _velocity(obj, frame, fps):
    """Its keyed velocity (m/s) at a frame, from the location a frame either side."""
    a = keyed_matrix(obj, frame - 0.5).transform3((0, 0, 0))
    b = keyed_matrix(obj, frame + 0.5).transform3((0, 0, 0))
    return tuple((y - x) * fps for x, y in zip(a, b))


def _settings_key(sim):
    return tuple(sorted((k, repr(v)) for k, v in sim.settings.items()))


class GasDomain:
    """The cache of one domain (see the module docstring)."""

    def __init__(self, domain):
        self.domain_ref = weakref.ref(domain)
        self.sim = None
        self.sig = None
        self.cache = {}       # frame -> (zlib density, zlib flame, dict without values)
        self.last = None
        self.shown = None
        self.version = 0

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

    # -- the native solver ---------------------------------------------------------------------
    def _build(self, scene):
        from ..core.native import core
        d = self.domain_ref()
        st = d.simulations["fluid_domain"].settings
        lo, hi = bounds(d, scene)
        size = [max(1e-3, b - a) for a, b in zip(lo, hi)]
        res = max(8, min(512, int(st.get("resolution", 64))))
        voxel = max(size) / res
        n = [max(4, int(math.ceil(s / voxel - 1e-6))) for s in size]
        self.sim = core.GasSim(n[0], n[1], n[2], voxel, lo)
        gs = self.sim.settings
        g = scene.gravity
        gs.gravity = (g.x, g.y, g.z)
        gs.vorticity = float(st.get("vorticity", 0.25))
        gs.heat_buoyancy = float(st.get("buoyancy_heat", 1.5))
        gs.smoke_buoyancy = float(st.get("buoyancy_density", 0.0))
        gs.dissipation = float(st.get("dissipation", 0.0))
        gs.cooling = float(st.get("cooling", 0.8))
        gs.burn_rate = float(st.get("burn_rate", 7.0))
        gs.flame_smoke = float(st.get("flame_smoke", 0.6))
        gs.closed_walls = bool(st.get("closed_walls", False))
        gs.emit_noise = float(st.get("emitter_noise", 0.6))
        self.ids = {}
        self.last = scene.frame_start
        self._sources(scene, scene.frame_start, first=True)
        self.cache.clear()
        self._store(scene.frame_start)

    def _sources(self, scene, frame, first=False):
        fps = max(1, int(scene.fps))
        for o in flows(scene):
            st = o.simulations["fluid_flow"].settings
            i = self.ids.setdefault(("flow", id(o)), len(self.ids))
            behavior = st.get("flow_behavior", "Inflow")
            if behavior == "Geometry" and not first:
                self.sim.clear_emitter(i)
                continue
            if not first and not anim.is_animated(o):
                continue   # unchanged since the first frame
            kind = st.get("flow_type", "Smoke")
            smoke = kind in ("Smoke", "Fire + Smoke")
            fire = kind in ("Fire", "Fire + Smoke")
            heat = float(st.get("temperature", 1.0))
            verts, tris = _world_mesh(o, scene, frame)
            vel = tuple(float(c) for c in st.get("velocity", (0.0, 0.0, 0.0)))
            if st.get("initial_velocity", False) and anim.is_animated(o):   # carry the object's own motion
                vel = tuple(a + b for a, b in zip(vel, _velocity(o, frame, fps)))
            self.sim.set_emitter(i, verts, tris,
                                 density=float(st.get("density", 1.0)) if smoke else 0.0,
                                 heat=max(heat, 1.0) if fire else heat,
                                 fuel=float(st.get("fuel", 1.0)) if fire else 0.0,
                                 velocity=vel, use_velocity=any(abs(c) > 1e-9 for c in vel),
                                 outflow=behavior == "Outflow")
        for o in effectors(scene):
            i = self.ids.setdefault(("effector", id(o)), len(self.ids))
            if not first and not anim.is_animated(o):
                continue
            verts, tris = _world_mesh(o, scene, frame)
            self.sim.set_obstacle(i, verts, tris, _velocity(o, frame, fps) if anim.is_animated(o) else (0.0, 0.0, 0.0))

    def _store(self, frame):
        dens = self.sim.grid("density")
        flame = self.sim.grid("flame")
        meta = {k: v for k, v in dens.items() if k != "values"}
        self.cache[frame] = (zlib.compress(dens["values"], 1), zlib.compress(flame["values"], 1), meta,
                             float(flame["max_value"]))

    def _step_to(self, scene, frame):
        d = self.domain_ref()
        st = d.simulations["fluid_domain"].settings
        fps = max(1, int(scene.fps))
        dt = float(getattr(scene, "time_scale", 1.0)) * float(st.get("time_scale", 1.0)) / fps
        first = self.last
        while self.last < frame:
            busy.tick(f"Smoke: frame {self.last + 1} of {frame}", (self.last - first) / max(1, frame - first))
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

    # -- showing a frame ------------------------------------------------------------------------
    def show(self, scene, frame):
        from ..render import volumes
        d = self.domain_ref()
        gas = make_object(scene, d)
        entry = self.cache.get(frame)
        if entry is None:
            gas.visible = False
            return
        if self.shown == (frame, self.sig):
            return
        dens, flame, meta, flame_max = entry
        node = _volume_node(gas)
        name = f"gas:{d.name}"
        node.values["density_grid"] = volumes.put(name + "/density", dict(meta, values=zlib.decompress(dens)))
        fire = flame_max > 1e-4
        if fire:
            flame_meta = dict(meta, name="flame", max_value=flame_max)
            node.values["emission_grid"] = volumes.put(name + "/flame", dict(flame_meta, values=zlib.decompress(flame)))
        else:
            node.values.pop("emission_grid", None)
        st = d.simulations["fluid_domain"].settings
        node.values["Density"] = float(st.get("smoke_density", 15.0))
        node.values["Color"] = [float(c) for c in st.get("smoke_color", (0.55, 0.55, 0.57))]
        node.values["Emission Strength"] = float(st.get("flame_strength", 15.0)) if fire else 0.0
        node.values["Emission Color"] = [float(c) for c in st.get("flame_color", FIRE_COLOR)]
        nx, ny, nz = meta["nx"], meta["ny"], meta["nz"]
        hi = (nx - 0.5, ny - 0.5, nz - 0.5)
        verts = [(x, y, z) for z in (-0.5, hi[2]) for y in (-0.5, hi[1]) for x in (-0.5, hi[0])]
        m = gas.data
        if len(m.verts) != 8 or tuple(m.verts[7]) != hi:
            m.verts = [Vec3(*v) for v in verts]
            m.faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
            m.uvs = None
        m.touch()
        t = meta["index_to_world"]
        gas.location, gas.rotation, gas.scale = Vec3(t[3], t[7], t[11]), Vec3(), Vec3(t[0], t[5], t[10])
        gas.visible = True
        self.shown = (frame, self.sig)

    def grid(self, frame, name="density"):
        """A cached frame's grid in read_vdb's form (tests, agents), or None."""
        entry = self.cache.get(int(frame))
        if entry is None:
            return None
        dens, flame, meta, flame_max = entry
        if name == "density":
            return dict(meta, values=zlib.decompress(dens))
        return dict(meta, name="flame", max_value=flame_max, values=zlib.decompress(flame))


def _volume_node(gas):
    tree = gas.materials[0].node_tree
    return next(n for n in tree.nodes if n.type.idname == "principled_volume")


def make_object(scene, domain):
    """The domain's volume carrier (created once)."""
    gas = gas_object(scene, domain)
    if gas is not None:
        return gas
    from ..core.scene import Object
    from .gunfx import smoke_material
    gas = Object(f"{domain.name} Gas", "MESH", Mesh([], [], f"{domain.name} Gas"))
    gas.data.smooth_angle = 0.0
    gas.materials = [smoke_material(f"{domain.name} Smoke", (0.55, 0.55, 0.57), 4.0)]
    gas.props.update(gas_of=domain.name, render_only=True)
    gas.visible = False
    scene.link(gas, select=False)
    return gas


_caches = weakref.WeakKeyDictionary()   # domain object -> GasDomain


def cache_of(domain):
    c = _caches.get(domain)
    if c is None:
        c = _caches[domain] = GasDomain(domain)
    return c


def evaluate(scene, frame):
    for d in domains(scene):
        if d.props.get("display") != "BOUNDS":
            d.props["display"] = "BOUNDS"   # switched to Gas in the UI: show the box, render the smoke
        c = cache_of(d)
        try:
            f = c.ensure(scene, frame)
        except (ValueError, RuntimeError) as exc:
            log.warn(f"Smoke {d.name}: {exc}")
            continue
        c.show(scene, f)
    for gas in [o for o in scene.objects if is_gas(o)]:   # domains removed or switched to Liquid
        owner = next((d for d in domains(scene) if d.name == gas.props["gas_of"]), None)
        if owner is None:
            gas.visible = False


def bake(scene):
    """Every gas domain to the last frame. Returns frames simulated."""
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
    """Hooks gas domains into frame changes (core/anim.py EVALUATORS)."""

    @staticmethod
    def evaluate(scene, frame):
        if available() and (domains(scene) or any(is_gas(o) for o in scene.objects)):
            evaluate(scene, frame)

    @staticmethod
    def moves(scene):
        return available() and bool(domains(scene))


if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
    anim.EVALUATORS.append(_Evaluator())
