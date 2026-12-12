"""Rigid body world: every object with a Rigid Body simulation, stepped by Jolt (core.PhysicsWorld).

Like Blender's rigid body world, the simulation starts at the scene's first frame from each body's
*rest* transform (where it is at that frame) and caches every frame it reaches: playing the
timeline bakes as it goes, scrubbing back reads the cache, and ``bake`` fills it to the last frame.
Any change to the bodies (rest transforms edited at the first frame, settings, shapes, gravity,
frame rate) throws the cache away. Sub-frames (motion blur) interpolate between cached frames.

Settings (sim/physics.py RigidBody): Active bodies fall and collide; Passive ones only collide, and
follow their keyframes when ``animated`` (kinematic). Shapes: Box / Sphere / Capsule fitted to the
mesh bounds, Convex Hull, or Mesh (exact triangles; passive bodies only, active ones fall back to
the hull). Mass in kg, bounciness = restitution 0..1.
"""

import math
import weakref

from ..core import anim, events, log
from ..core import busy
from ..core.mathutils import Vec3
from ..core.scene import Mesh

SHAPES = {"Box": "BOX", "Sphere": "SPHERE", "Capsule": "CAPSULE", "Convex Hull": "CONVEX_HULL", "Mesh": "MESH"}


def available():
    from ..core.native import core
    return core is not None and hasattr(core, "PhysicsWorld")


# -- rotations ------------------------------------------------------------------------------------
def quat_from_euler(rx, ry, rz):
    """Quaternion (x, y, z, w) of Euler XYZ degrees (R = Rz Ry Rx, as Mat4.rotation_euler)."""
    hx, hy, hz = (math.radians(a) / 2 for a in (rx, ry, rz))
    cx, sx, cy, sy, cz, sz = math.cos(hx), math.sin(hx), math.cos(hy), math.sin(hy), math.cos(hz), math.sin(hz)
    return (sx * cy * cz - cx * sy * sz,
            cx * sy * cz + sx * cy * sz,
            cx * cy * sz - sx * sy * cz,
            cx * cy * cz + sx * sy * sz)


def euler_from_quat(q, near=None):
    """Euler XYZ degrees of a quaternion; with `near`, the equivalent angles closest to it (so
    angles keep turning past 180 instead of jumping)."""
    x, y, z, w = q
    r00 = 1 - 2 * (y * y + z * z)
    r10 = 2 * (x * y + z * w)
    r20 = 2 * (x * z - y * w)
    r21 = 2 * (y * z + x * w)
    r22 = 1 - 2 * (x * x + y * y)
    sy = max(-1.0, min(1.0, -r20))
    ry = math.asin(sy)
    if abs(sy) < 0.999999:
        rx, rz = math.atan2(r21, r22), math.atan2(r10, r00)
    else:   # gimbal lock: put everything in z
        r01 = 2 * (x * y - z * w)
        r11 = 1 - 2 * (x * x + z * z)
        rx, rz = 0.0, math.atan2(-r01, r11)
    e = [math.degrees(rx), math.degrees(ry), math.degrees(rz)]
    if near is None:
        return tuple(e)

    def wrap(vals):
        return [v + 360.0 * round((n - v) / 360.0) for v, n in zip(vals, near)]

    a = wrap(e)
    b = wrap([e[0] + 180.0, 180.0 - e[1], e[2] + 180.0])   # the other Euler triple for the same rotation
    da = sum((u - n) ** 2 for u, n in zip(a, near))
    db = sum((u - n) ** 2 for u, n in zip(b, near))
    return tuple(a if da <= db else b)


def slerp(a, b, t):
    d = sum(x * y for x, y in zip(a, b))
    if d < 0:
        b, d = tuple(-x for x in b), -d
    if d > 0.9995:
        q = tuple(x + (y - x) * t for x, y in zip(a, b))
    else:
        th = math.acos(d)
        s = math.sin(th)
        wa, wb = math.sin((1 - t) * th) / s, math.sin(t * th) / s
        q = tuple(wa * x + wb * y for x, y in zip(a, b))
    n = math.sqrt(sum(x * x for x in q)) or 1.0
    return tuple(x / n for x in q)


# -- the world ------------------------------------------------------------------------------------
def rigid_objects(scene):
    return [o for o in scene.objects if "rigid_body" in o.simulations and isinstance(o.data, Mesh) and o.data.faces]


def scenery(scene, rigid, guns):
    """Visible meshes that are neither rigid bodies, guns nor bullets: ray-only targets for bullets."""
    from .ballistics import is_bullet
    from .cloth import cloth_objects
    from .gunfx import is_fx
    from .liquid import is_liquid
    from .smoke import is_gas
    skip = set(rigid) | set(guns) | set(cloth_objects(scene))
    return [o for o in scene.objects if isinstance(o.data, Mesh) and o.data.faces and o.visible
            and o not in skip and not is_bullet(o) and not is_fx(o) and not is_gas(o) and not is_liquid(o)
            and o.props.get("display") != "BOUNDS"]


def active(scene):
    """Does the world have anything to simulate (rigid bodies, cloth or guns)?"""
    from .ballistics import emitters
    from .cloth import cloth_objects
    from .ragdoll import wants_world
    return (bool(rigid_objects(scene)) or bool(cloth_objects(scene)) or bool(emitters(scene))
            or wants_world(scene))


def _transform(obj):
    return (tuple(obj.location), tuple(obj.rotation))


class RigidWorld:
    """The rigid body cache of one scene (see the module docstring)."""

    def __init__(self, scene):
        self.scene_ref = weakref.ref(scene)
        self.rest = {}          # object -> (location, rotation) at the first frame
        self.applied = {}       # object -> transform we last put on it
        self.cache = {}         # frame -> {object: (position, quaternion)}
        self.sig = None
        self.world = None
        self.order = []         # objects in body order
        self.kinematic = set()
        self.last = None        # last frame the native world has reached
        self.prev_frame = None
        self.baked = False
        self.euler = {}         # object -> last Euler written (continuity)
        self.gunfire = None     # ballistics.Gunfire when the scene has guns
        self.collisions = []    # {frame, object, speed, position}: bodies hitting things (sounds)
        self._last_hit = {}     # body -> frame of its last recorded collision
        self.glue = []          # (object, object) per glue joint, in the native world's order
        self.bullet_cache = {}  # frame -> [(state, position, direction)] per round
        self.cloths = []        # cloth.Cloth per cloth object
        self.colliders = []     # (body, object) of keyframed Collision objects
        self.cloth_cache = {}   # frame -> {object: flat world xyz per vertex}
        self.cloth_now = {}     # object -> (key, flat world xyz) shown now (cloth._Deformer)
        self._cloth_key = 0
        self.ragdolls = []      # ragdoll.Ragdoll per human
        self.ragdoll_cache = {}   # frame -> (flat body transforms, {human: active})
        self._stepping = None   # frame being stepped to

    # -- bookkeeping ---------------------------------------------------------------------
    def _signature(self, scene, objs):
        parts = []
        for o in objs:
            sim = o.simulations["rigid_body"]
            parts.append((id(o), self.rest.get(o), tuple(sorted((k, repr(v)) for k, v in sim.settings.items())),
                          o.data.version, len(o.data.verts), tuple(o.scale), anim.is_animated(o)))
        from .ballistics import ballistic_material, emitters
        guns = emitters(scene)
        for o in guns:   # a gun's aim (keys included), its settings and its shape (the muzzle)
            sim = o.simulations["ballistics"]
            parts.append((id(o), _transform(o), tuple(o.scale), repr(anim.curves(o)) if anim.is_animated(o) else None,
                          tuple(sorted((k, repr(v)) for k, v in sim.settings.items())),
                          getattr(o.data, "version", None), repr(o.props.get("gun_model"))))
        from . import ragdoll
        if guns or ragdoll.ragdoll_objects(scene):
            for o in scenery(scene, objs, guns):
                parts.append((id(o), _transform(o), tuple(o.scale), o.data.version, len(o.data.verts),
                              ballistic_material(o)))
            parts += [(id(o), ballistic_material(o)) for o in objs]
        from . import cloth, ragdoll
        parts.append(cloth.signature(scene))
        parts.append(ragdoll.signature(scene))
        return (tuple(parts), tuple(scene.gravity), scene.fps, scene.frame_start,
                float(getattr(scene, "time_scale", 1.0)))

    def invalidate(self):
        self.cache.clear()
        self.bullet_cache.clear()
        self.cloth_cache.clear()
        self.cloth_now = {}
        self.cloths = []
        self.ragdoll_cache.clear()
        for rd in self.ragdolls:
            rd.obj._ragdoll_pose = None
        self.ragdolls = []
        self.gunfire = None
        self.collisions = []
        self._last_hit = {}
        self.world = None
        self.last = None
        self.baked = False
        for o in list(self.rest):
            if "rigid_body" in o.simulations:
                o.simulations["rigid_body"].baked = False
        scene = self.scene_ref()
        if scene is not None:
            from .cloth import cloth_objects
            for o in cloth_objects(scene):
                o.simulations["cloth"].baked = False

    def _track_edits(self, scene, objs):
        """Transforms the user changed since we last placed the objects become rest transforms
        when made at the first frame (or for new bodies); elsewhere the cache wins, as in Blender."""
        at_start = self.prev_frame is None or self.prev_frame <= scene.frame_start
        for o in objs:
            cur = _transform(o)
            if o not in self.rest or (cur != self.applied.get(o) and at_start):
                self.rest[o] = cur
        for o in [o for o in self.rest if o not in objs]:
            del self.rest[o]

    # -- the native world -----------------------------------------------------------------------
    def _build(self, scene, objs):
        from ..core import modifiers
        from ..core.native import core
        g = scene.gravity
        self.world = core.PhysicsWorld((g.x, g.y, g.z))
        self.order, self.kinematic = [], set()
        for o in objs:
            st = o.simulations["rigid_body"].settings
            mesh = modifiers.evaluated(o, scene)
            sx, sy, sz = o.scale
            verts = [c for v in mesh.verts for c in (v.x * sx, v.y * sy, v.z * sz)]
            shape = SHAPES.get(st.get("shape", "Convex Hull"), "CONVEX_HULL")
            passive = st.get("type", "Active") == "Passive"
            animated = passive and bool(st.get("animated", False)) and anim.is_animated(o)
            motion = "KINEMATIC" if animated else ("STATIC" if passive else "DYNAMIC")
            tris = []
            if shape == "MESH":
                for f in mesh.faces:
                    for k in range(1, len(f) - 1):
                        tris += [f[0], f[k], f[k + 1]]
            loc, rot = self.rest[o]
            v0 = st.get("initial_velocity", (0.0, 0.0, 0.0))
            try:
                self.world.add_body(shape, motion, verts, tris, loc, quat_from_euler(*rot),
                                    mass=float(st.get("mass", 1.0)), friction=float(st.get("friction", 0.5)),
                                    restitution=float(st.get("bounciness", 0.0)),
                                    linear_damping=float(st.get("linear_damping", 0.04)),
                                    angular_damping=float(st.get("angular_damping", 0.1)),
                                    linear_velocity=tuple(float(c) for c in v0),
                                    start_asleep=bool(st.get("start_deactivated", False)))
            except (ValueError, RuntimeError) as exc:
                log.warn(f"Rigid body {o.name}: {exc}")
                self.world = None
                raise
            self.order.append(o)
            if animated:
                self.kinematic.add(len(self.order) - 1)
        self._glue(objs)
        for i in range(len(self.order)):   # report what dynamic bodies hit (impact sounds)
            if i not in self.kinematic and self.order[i].simulations["rigid_body"].settings.get("type", "Active") != "Passive":
                self.world.watch_contacts(i)
        from . import ballistics, cloth
        self.colliders = cloth.add_colliders(self.world, scene)
        self._cloth_key += 1   # a new world: new deformed meshes
        self.cloths = []
        for o in cloth.cloth_objects(scene):
            try:
                self.cloths.append(cloth.Cloth(self.world, o, scene))
            except (ValueError, RuntimeError) as exc:
                log.warn(f"Cloth {o.name}: {exc}")
        self.cloth_cache[scene.frame_start] = {c.obj: c.rest for c in self.cloths}
        from . import ragdoll
        self.ragdolls = []
        for o in ragdoll.ragdoll_objects(scene):
            try:
                self.ragdolls.append(ragdoll.Ragdoll(self.world, o, scene))
            except (ValueError, RuntimeError) as exc:
                log.warn(f"Ragdoll {o.name}: {exc}")
        if self.ragdolls:   # the scene's meshes are ground for ragdolls (not for rigid bodies)
            for o in scenery(scene, objs, ballistics.emitters(scene)):
                mesh = modifiers.evaluated(o, scene)
                sx, sy, sz = o.scale
                verts = [c for v in mesh.verts for c in (v.x * sx, v.y * sy, v.z * sz)]
                tris = [i for f in mesh.faces for k in range(1, len(f) - 1) for i in (f[0], f[k], f[k + 1])]
                try:
                    self.world.add_body("MESH", "STATIC", verts, tris, tuple(o.location),
                                        quat_from_euler(*o.rotation), ragdoll_collider=True)
                except (ValueError, RuntimeError) as exc:
                    log.warn(f"Ragdoll ground {o.name}: {exc}")
            self.world.contacts()
            self.ragdoll_cache[scene.frame_start] = (tuple(self.world.transforms()),
                                                     {rd.obj: rd.active for rd in self.ragdolls})
        guns = ballistics.emitters(scene)
        if guns:
            body_objects = dict(enumerate(self.order))
            body_objects.update({c.body: c.obj for c in self.cloths})
            for rd in self.ragdolls:
                body_objects.update({b: rd.obj for b in rd.bodies()})
            for o in scenery(scene, objs, guns):
                mesh = modifiers.evaluated(o, scene)
                sx, sy, sz = o.scale
                verts = [c for v in mesh.verts for c in (v.x * sx, v.y * sy, v.z * sz)]
                tris = [i for f in mesh.faces for k in range(1, len(f) - 1) for i in (f[0], f[k], f[k + 1])]
                try:
                    i = self.world.add_body("MESH", "STATIC", verts, tris, tuple(o.location),
                                            quat_from_euler(*o.rotation), ray_only=True)
                except (ValueError, RuntimeError) as exc:
                    log.warn(f"Ballistics: {o.name} cannot be hit ({exc})")
                    continue
                body_objects[i] = o
            self.gunfire = ballistics.Gunfire(scene, guns, body_objects)
            self.gunfire.dynamic = {i for i, o in enumerate(self.order)
                                    if o.simulations["rigid_body"].settings.get("type", "Active") != "Passive"}
            owner = {b: rd for rd in self.ragdolls for b in rd.bodies()}
            self.gunfire.dynamic |= set(owner)
            world = self.world

            def on_hit(body, owner=owner, world=world):
                rd = owner.get(body)
                if rd is not None and rd.mode == "Impact" and not rd.active:
                    rd.activate(world, self._stepping)
            self.gunfire.on_hit = on_hit
            self.bullet_cache[scene.frame_start] = self.gunfire.snapshot(self.world)
        self.last = scene.frame_start
        self.cache[scene.frame_start] = {o: (self.rest[o][0], quat_from_euler(*self.rest[o][1])) for o in objs}

    def _glue(self, objs):
        """Fracture pieces with a glue strength hold on to their neighbours (props fracture_glue:
        neighbour name -> shared area) until it takes more than strength x area to part them."""
        self.glue = []
        index = {o.name: i for i, o in enumerate(self.order)}
        for i, o in enumerate(self.order):
            st = o.simulations["rigid_body"].settings
            kpa = float(st.get("glue_strength", 0.0))
            if kpa <= 0 or st.get("type", "Active") == "Passive":
                continue
            for name, area in (o.props.get("fracture_glue") or {}).items():
                j = index.get(name)
                if j is None or j <= i:
                    continue
                other = self.order[j].simulations["rigid_body"].settings
                strength = min(kpa, float(other.get("glue_strength", 0.0))) * 1000.0 * float(area)
                if strength <= 0:
                    continue
                self.world.add_glue(i, j, strength, strength * math.sqrt(float(area)) * 0.5)
                self.glue.append((o, self.order[j]))

    def broken_glue(self):
        """(object, object) of every glue joint that has broken so far."""
        if self.world is None or not self.glue:
            return []
        return [self.glue[k] for k in self.world.broken_glue()]

    def _step_to(self, scene, frame):
        fps = max(1, int(scene.fps))
        scale = max(1e-6, float(getattr(scene, "time_scale", 1.0)))
        dt = scale / fps                       # physics seconds per frame (slow motion below 1)
        substeps = max(1, round(120 / fps))   # ~120 collision steps per second of animation
        sub = dt / substeps
        first = self.last
        while self.last < frame:
            busy.tick(f"Physics: frame {self.last + 1} of {frame}", (self.last - first) / max(1, frame - first))
            nxt = self.last + 1
            for i in self.kinematic:   # animated passive bodies follow their keys
                loc, rot = _keyed(self.order[i], nxt)
                self.world.move_kinematic(i, loc, quat_from_euler(*rot), dt)
            for i, o in self.colliders:
                loc, rot = _keyed(o, nxt)
                self.world.move_kinematic(i, loc, quat_from_euler(*rot), dt)
            for c in self.cloths:      # pinned vertices ride with their object's keys
                c.move_pins(self.world, nxt, dt)
            self._stepping = nxt
            for rd in self.ragdolls:   # follow the animation until something sets them off
                rd.check(self.world, nxt)
                if rd.active:
                    rd.drive(self.world, scene, nxt)
                else:
                    rd.follow(self.world, scene, nxt, dt)
            t0 = (self.last - scene.frame_start) * dt
            for k in range(substeps):
                if self.gunfire is not None:   # bullets fly through the world as it is, then it steps
                    self.gunfire.advance(self.world, scene, t0 + k * sub, sub)
                self.world.step(sub, 1)
            t = self.world.transforms()
            self.cache[nxt] = {o: (tuple(t[7 * i:7 * i + 3]), tuple(t[7 * i + 3:7 * i + 7]))
                               for i, o in enumerate(self.order)}
            if self.cloths:
                self.cloth_cache[nxt] = {c.obj: self.world.cloth_positions(c.body) for c in self.cloths}
            touched = self.world.contacts()
            self._record_collisions(touched, t, nxt)
            if self.ragdolls:
                from .ragdoll import HIT_SPEED
                hit = {b for b, speed in touched if speed > HIT_SPEED}
                for rd in self.ragdolls:
                    if rd.mode == "Impact" and not rd.active and hit & rd.bodies():
                        rd.activate(self.world, nxt)
                self.ragdoll_cache[nxt] = (tuple(t), {rd.obj: rd.active for rd in self.ragdolls})
            if self.gunfire is not None:
                self.bullet_cache[nxt] = self.gunfire.snapshot(self.world)
            self.last = nxt

    SOUND_SPEED = 0.8   # m/s: slower touches make no sound

    def _record_collisions(self, touched, t, frame):
        owner = None
        for b, speed in touched:
            if speed < self.SOUND_SPEED or frame - self._last_hit.get(b, -99) < 3:
                continue
            if b < len(self.order):
                obj = self.order[b]
            else:
                if owner is None:
                    owner = {i: rd.obj for rd in self.ragdolls for i in rd.bodies()}
                obj = owner.get(b)
                if obj is None:
                    continue
            self._last_hit[b] = frame
            self.collisions.append({"frame": frame, "object": obj, "speed": float(speed),
                                    "position": tuple(t[7 * b:7 * b + 3])})

    # -- frames ---------------------------------------------------------------------------------
    def moves(self, scene):
        return active(scene)

    def evaluate(self, scene, frame):
        objs = rigid_objects(scene)
        if not active(scene):
            if self.rest or self.ragdolls:
                self.rest.clear()
                self.invalidate()
            self.prev_frame = frame
            return
        self._track_edits(scene, objs)
        sig = self._signature(scene, objs)
        if sig != self.sig:
            self.invalidate()
            self.sig = sig
        start, end = scene.frame_start, max(scene.frame_start, scene.frame_end)
        f = min(max(float(frame), start), end)
        lo, hi = int(math.floor(f)), int(math.ceil(f))
        try:
            if hi not in self.cache:
                if self.world is None:
                    self.cache.clear()
                    self._build(scene, objs)
                if self.last is not None and self.last < hi:
                    self._step_to(scene, hi)
        except (ValueError, RuntimeError):
            self.prev_frame = frame
            return
        a, b = self.cache.get(lo), self.cache.get(hi)
        if a is None or b is None:
            self.prev_frame = frame
            return
        t = f - lo
        for o in objs:
            if o not in a or o not in b:
                continue
            (pa, qa), (pb, qb) = a[o], b[o]
            pos = tuple(x + (y - x) * t for x, y in zip(pa, pb))
            q = slerp(qa, qb, t) if t > 0 else qa
            if lo == start and t == 0:
                loc, rot = self.rest[o]   # the first frame is exactly where the user put it
            else:
                loc, rot = pos, euler_from_quat(q, self.euler.get(o, self.rest[o][1]))
            o.location = Vec3(*loc)
            o.rotation = Vec3(*rot)
            self.euler[o] = tuple(rot)
            self.applied[o] = _transform(o)
        self._place_cloth(scene, lo, hi, t, lo == start and t == 0)
        self._place_ragdolls(lo, hi, t)
        self._place_bullets(scene, lo, hi, t)
        if self.gunfire is not None:
            from . import gunfx
            gunfx.place(scene, self.gunfire, f)
        self.prev_frame = frame

    def _place_cloth(self, scene, lo, hi, t, at_rest):
        a, b = self.cloth_cache.get(lo), self.cloth_cache.get(hi)
        if not self.cloths and not self.cloth_now:
            return
        now = {}
        for c in self.cloths:
            if at_rest or a is None or b is None or c.obj not in a or c.obj not in b:
                continue   # the first frame shows the mesh as the user made it
            pa, pb = a[c.obj], b[c.obj]
            now[c.obj] = pa if t == 0 else [x + (y - x) * t for x, y in zip(pa, pb)]
        key = ("cloth", id(self), self._cloth_key, lo, hi, t)
        self.cloth_now = {o: (key, p) for o, p in now.items()}

    def _place_ragdolls(self, lo, hi, t):
        a, b = self.ragdoll_cache.get(lo), self.ragdoll_cache.get(hi)
        for rd in self.ragdolls:
            o = rd.obj
            if a is None or b is None or not b[1].get(o):
                o._ragdoll_pose = None   # the animation drives it
                continue
            ta, tb = (a[0] if a[1].get(o) else b[0]), b[0]
            if t <= 0:
                tr = ta
            else:
                tr = list(tb)
                for body in rd.bodies():
                    k = 7 * body
                    tr[k:k + 3] = [x + (y - x) * t for x, y in zip(ta[k:k + 3], tb[k:k + 3])]
                    tr[k + 3:k + 7] = slerp(tuple(ta[k + 3:k + 7]), tuple(tb[k + 3:k + 7]), t)
            o._ragdoll_pose = rd.bone_pose(tr, lo + t)

    def ragdoll_pose_at(self, obj, frame):
        """Object-space (R, t) per bone of a human's ragdoll at a cached frame where it drives the
        body, else None."""
        cached = self.ragdoll_cache.get(int(frame))
        if cached is None or not cached[1].get(obj):
            return None
        rd = next((r for r in self.ragdolls if r.obj is obj), None)
        return None if rd is None else rd.bone_pose(cached[0], int(frame))

    def ragdoll_state(self, obj):
        """(active now, frame it activated) of a human's ragdoll, or None when it has none."""
        rd = next((r for r in self.ragdolls if r.obj is obj), None)
        return None if rd is None else (rd.active, rd.active_from)

    def cloth_positions(self, obj, frame):
        """World xyz per vertex of a cloth object at a cached frame (None when not simulated yet)."""
        cached = self.cloth_cache.get(int(frame))
        return None if cached is None else cached.get(obj)

    def _place_bullets(self, scene, lo, hi, t):
        from . import ballistics
        a, b = self.bullet_cache.get(lo), self.bullet_cache.get(hi)
        if self.gunfire is None or a is None or b is None:
            return
        objects = {g: ballistics.bullets_of(scene, g) for g in {r.gun for r in self.gunfire.rounds}}
        for n, rnd in enumerate(self.gunfire.rounds):
            o = objects[rnd.gun].get(rnd.index)
            if o is None or n >= len(a) or n >= len(b):
                continue
            (sa, pa, da), (sb, pb, db) = a[n], b[n]
            state = sa if t == 0 else sb
            if state == ballistics.UNFIRED:
                o.visible = False
                continue
            if sa != ballistics.UNFIRED and t > 0:
                pos = tuple(x + (y - x) * t for x, y in zip(pa, pb))
                d = tuple(x + (y - x) * t for x, y in zip(da, db))
            else:
                pos, d = (pa, da) if t == 0 else (pb, db)
            o.visible = True
            o.location = Vec3(*pos)
            o.rotation = Vec3(*ballistics.rotation_along(d))

    def _simulate_to(self, scene, upto):
        end = max(scene.frame_start, scene.frame_end) if upto is None else int(upto)
        end = min(max(end, scene.frame_start), max(scene.frame_start, scene.frame_end))
        if not active(scene):
            return None
        objs = rigid_objects(scene)
        self._track_edits(scene, objs)
        sig = self._signature(scene, objs)
        if sig != self.sig:
            self.invalidate()
            self.sig = sig
        if self.world is None:
            self.cache.clear()
            self._build(scene, objs)
        self._step_to(scene, end)
        return end

    def impacts(self, scene, upto=None):
        """Impact events simulated so far (the world steps to `upto` first, default the last frame)."""
        end = self._simulate_to(scene, upto)
        if end is None or self.gunfire is None:
            return []
        return [e for e in self.gunfire.impacts if e["frame"] <= end + 1e-6]

    def sound_events(self, scene, upto=None):
        """What the physics did that can be heard, to `upto` (default the last frame): shots
        [{frame, gun, position, direction}], bullet impacts (as `impacts`) and collisions
        [{frame, object, speed, position}]."""
        end = self._simulate_to(scene, upto)
        if end is None:
            return [], [], []
        shots, hits = [], []
        if self.gunfire is not None:
            for s in self.gunfire.shots:
                f = self.gunfire.frame_at(s["time"])
                if f <= end + 1e-6:
                    shots.append({"frame": f, "gun": s["gun"], "position": tuple(s["position"]),
                                  "direction": tuple(s.get("direction", (1.0, 0.0, 0.0)))})
            hits = [e for e in self.gunfire.impacts if e["frame"] <= end + 1e-6]
        return shots, hits, [c for c in self.collisions if c["frame"] <= end]

    def bake(self, scene):
        """Fill the cache to the last frame. Returns the number of frames simulated."""
        objs = rigid_objects(scene)
        if not active(scene):
            return 0
        self._track_edits(scene, objs)
        sig = self._signature(scene, objs)
        if sig != self.sig:
            self.invalidate()
            self.sig = sig
        before = len(self.cache)
        if self.world is None:
            self.cache.clear()
            self._build(scene, objs)
        self._step_to(scene, max(scene.frame_start, scene.frame_end))
        self.baked = True
        for o in objs:
            o.simulations["rigid_body"].baked = True
        for c in self.cloths:
            c.obj.simulations["cloth"].baked = True
        for rd in self.ragdolls:
            rd.obj.simulations["ragdoll"].baked = True
        self.evaluate(scene, scene.frame_current)
        events.emit("simulation")
        return len(self.cache) - before


def _keyed(obj, frame):
    """Location and rotation from the object's keyframes at a frame (its own values where unkeyed)."""
    loc = anim.evaluate_path(obj, "location", frame)
    rot = anim.evaluate_path(obj, "rotation", frame)
    return (tuple(loc) if loc else tuple(obj.location)), (tuple(rot) if rot else tuple(obj.rotation))


_worlds = weakref.WeakKeyDictionary()


def world(scene):
    w = _worlds.get(scene)
    if w is None:
        w = _worlds[scene] = RigidWorld(scene)
    return w


class _Evaluator:
    """Hooks the worlds into frame changes (core/anim.py EVALUATORS)."""

    @staticmethod
    def evaluate(scene, frame):
        if available() and (active(scene) or scene in _worlds):
            world(scene).evaluate(scene, frame)

    @staticmethod
    def moves(scene):
        return available() and active(scene)


if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
    anim.EVALUATORS.append(_Evaluator())
