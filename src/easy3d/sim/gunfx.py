"""Gunshot effects (decisions #67, #68): muzzle flash, sparks, debris, dust and bullet holes.

Everything here is a function of physics time and the events a ``ballistics.Gunfire`` recorded
while the rigid body world stepped (``shots`` and ``hits``), so effects need no cache of their own:
scrubbing, sub-frames (motion blur) and slow motion (``scene.time_scale``) all just work. Each
particle has a closed-form path (gravity, no drag; debris stops where it lands; dust decelerates
and swells) from a seed made of gun, round and hit, so every evaluation of a frame is identical.

A gun's effect objects (made by ``ballistics.effects``, ``props["fx_of"]`` = gun name and
``props["fx"]`` = role) are rebuilt in world space on every frame:

    flash        emissive petals at the muzzle while the flash lasts
    flash_light  a point light there, fading with the flash
    sparks       hot streaks: from the muzzle (burning powder) and from impacts (more on ricochets)
    debris       chips thrown off the hit surface; they fall and stop on the floor below the hit
    dust         puffs from impacts, drifting, swelling and thinning out: a volume (the puffs splatted
                 with billowy noise into a grid, render/volumes.py), path tracer only
    smoke        the same at the muzzle (its own grid, so neither stretches over the range)
    holes        bullet holes (scrapes for ricochets) that ride along on rigid bodies

Settings live on the gun: the Muzzle Flash simulation (sim/gunshot.py MuzzleFlash) and the Impact
Effects one (ImpactEffects).
"""

import math
import random
import zlib

from ..core.mathutils import Vec3
from ..core.scene import Mesh

# Per ballistic material (sim/ballistics.py MATERIALS): sparks, debris, dust multipliers.
LOOK = {"Concrete": (0.6, 1.0, 1.0), "Brick": (0.5, 1.2, 1.2), "Wood": (0.05, 1.3, 0.3), "Drywall": (0.0, 0.7, 1.6),
        "Glass": (0.3, 1.6, 0.1), "Metal": (1.6, 0.15, 0.1), "Flesh": (0.0, 0.0, 0.0), "Soft": (0.0, 0.2, 0.4)}
EXIT = (0.3, 1.4, 0.8)   # where a round comes out: spall more than sparks
FLASH_GLOW = 0.06   # petal emission per unit of flash_intensity (the light gets 200 W per unit)
ROLES = ("flash", "flash_light", "sparks", "debris", "dust", "smoke", "holes")


def is_fx(obj):
    return "fx_of" in obj.props


def fx_objects(scene, gun):
    """A gun's effect objects by role."""
    return {o.props["fx"]: o for o in scene.objects if o.props.get("fx_of") == gun.name and "fx" in o.props}


def _rng(*key):
    return random.Random(zlib.crc32(repr(key).encode()))


# -- vector helpers ---------------------------------------------------------------------------------
def _add(a, b, s=1.0):
    return (a[0] + b[0] * s, a[1] + b[1] * s, a[2] + b[2] * s)


def _scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    n = math.sqrt(_dot(a, a))
    return _scale(a, 1.0 / n) if n > 1e-12 else (0.0, 0.0, 1.0)


def _basis(d):
    """Two unit vectors perpendicular to d (and to each other)."""
    up = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (0.0, 1.0, 0.0)
    u = _norm(_cross(d, up))
    return u, _cross(d, u)


def _cone(rng, d, half_angle):
    """A random direction within half_angle (radians) of d, denser towards the middle."""
    u, w = _basis(d)
    a = half_angle * math.sqrt(rng.random())
    phi = rng.random() * math.tau
    s = math.sin(a)
    return _norm(_add(_add(_scale(d, math.cos(a)), u, s * math.cos(phi)), w, s * math.sin(phi)))


def _rot(q, v):
    x, y, z, w = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def _axis_angle(axis, angle, v):
    """Rotate v about a unit axis (Rodrigues)."""
    c, s = math.cos(angle), math.sin(angle)
    k = _cross(axis, v)
    return _add(_add(_scale(v, c), k, s), axis, _dot(axis, v) * (1 - c))


# -- unit shapes ------------------------------------------------------------------------------------
def _icosphere(levels=2):
    t = (1 + 5 ** 0.5) / 2
    vs = [_norm(v) for v in [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t),
                             (0, -1, -t), (0, 1, -t), (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]]
    fs = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2),
          (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5),
          (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]
    mid = {}

    def m(a, b):
        k = (min(a, b), max(a, b))
        if k not in mid:
            mid[k] = len(vs)
            vs.append(_norm(_scale(_add(vs[a], vs[b]), 0.5)))
        return mid[k]

    for _ in range(levels):
        out = []
        for a, b, c in fs:
            ab, bc, ca = m(a, b), m(b, c), m(c, a)
            out += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        fs = out
    return vs, fs


SPHERE_V, SPHERE_F = _icosphere()
_DIRS = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]


class _Builder:
    """Accumulates world-space geometry for one effect object."""

    def __init__(self):
        self.verts, self.faces = [], []

    def add(self, verts, faces):
        o = len(self.verts)
        self.verts += verts
        self.faces += [tuple(i + o for i in f) for f in faces]

    def streak(self, tail, head, width, sides=4, at=0.7):
        """A thin double cone from tail to head, widest at `at` of the way (sparks, flame tongues)."""
        d = _add(head, tail, -1.0)
        length = math.sqrt(_dot(d, d))
        if length < 1e-9:
            d, length = (1.0, 0.0, 0.0), 1e-9
        d = _scale(d, 1.0 / length)
        u, w = _basis(d)
        mid = _add(tail, d, length * at)
        ring = [_add(_add(mid, u, width * math.cos(a)), w, width * math.sin(a))
                for a in (k * math.tau / sides for k in range(sides))]
        faces = []
        for k in range(sides):
            a, b = 2 + k, 2 + (k + 1) % sides
            faces += [(0, b, a), (1, a, b)]
        self.add([tail, head] + ring, faces)

    def blob(self, center, radius, axis=None, stretch=1.0):
        """A sphere; with axis, stretched along it (a fireball)."""
        if axis is None:
            self.add([_add(center, v, radius) for v in SPHERE_V], SPHERE_F)
            return
        self.add([_add(center, _add(v, axis, (stretch - 1.0) * _dot(v, axis)), radius) for v in SPHERE_V], SPHERE_F)

    def chip(self, center, radius, shape, axis, angle):
        """An irregular octahedron (a chip of the hit surface): shape = 6 radius factors."""
        vs = [_add(center, _axis_angle(axis, angle, _scale(d, radius * k))) for d, k in zip(_DIRS, shape)]
        self.add(vs, [(0, 2, 4), (2, 1, 4), (1, 3, 4), (3, 0, 4), (2, 0, 5), (1, 2, 5), (3, 1, 5), (0, 3, 5)])

    def disc(self, center, normal, radius, rng, stretch=None, sides=14):
        """A ragged disc on a surface (bullet hole); stretch = (direction, factor) for scrapes."""
        u, w = _basis(normal)
        if stretch is not None:
            d, k = stretch
            d = _norm(_add(d, normal, -_dot(d, normal)))
            u, w = d, _cross(normal, d)
        else:
            k = 1.0
        c = _add(center, normal, 0.0004)
        vs = [c]
        for i in range(sides):
            a = i * math.tau / sides
            r = radius * (0.75 + 0.5 * rng.random())
            vs.append(_add(_add(c, u, r * math.cos(a) * k), w, r * math.sin(a)))
        self.add(vs, [(0, 1 + i, 1 + (i + 1) % sides) for i in range(sides)])

    def mesh(self, obj):
        m = obj.data
        if not isinstance(m, Mesh):
            return
        m.verts = [Vec3(*v) for v in self.verts]
        m.faces = self.faces
        m.uvs = None
        m.touch()


# -- particle paths ---------------------------------------------------------------------------------
def _ballistic(p0, v0, g, t):
    return (p0[0] + v0[0] * t + 0.5 * g[0] * t * t,
            p0[1] + v0[1] * t + 0.5 * g[1] * t * t,
            p0[2] + v0[2] * t + 0.5 * g[2] * t * t)


def _sparks(b, rng, origin, direction, cone, count, speed, life, age, g, floor, frame_dt, width):
    for _ in range(count):
        d = _cone(rng, direction, cone)
        v = _scale(d, speed * (0.35 + 0.65 * rng.random()))
        lifetime = life * (0.4 + 0.6 * rng.random())
        if age > lifetime:
            continue
        head = _ballistic(origin, v, g, age)
        trail = max(min(age, frame_dt * 0.5, 0.012), 0.0)
        tail = _ballistic(origin, v, g, age - trail)
        if head[2] < floor:
            head = (head[0], head[1], floor + 0.001)
            tail = (tail[0], tail[1], max(tail[2], floor + 0.001))
        seg = _add(head, tail, -1.0)
        if _dot(seg, seg) < (4 * width) ** 2:   # very slow motion: keep a short glint
            tail = _add(head, _norm(v), -4 * width)
        fade = 1.0 - age / lifetime
        b.streak(tail, head, width * (0.5 + 0.5 * fade))


def _land_time(z0, vz, gz, floor):
    """When a particle thrown up at vz from z0 reaches the floor (None if never)."""
    if gz >= 0:
        return None
    a, bq, c = 0.5 * gz, vz, z0 - floor
    disc = bq * bq - 4 * a * c
    if disc < 0:
        return None
    r = math.sqrt(disc)
    t = max((-bq - r) / (2 * a), (-bq + r) / (2 * a))
    return t if t >= 0 else 0.0


def _debris(b, rng, hit, count, size, age, g):
    n = hit["normal"]
    for _ in range(count):
        d = _cone(rng, n, math.radians(55))
        v = _scale(d, 1.2 + 4.5 * rng.random())
        r = size * (0.3 + 0.7 * rng.random())
        shape = [0.6 + 0.8 * rng.random() for _ in range(6)]
        axis = _norm((rng.uniform(-1, 1), rng.uniform(-1, 1), rng.uniform(-1, 1)))
        spin = rng.uniform(8, 40)
        p0 = _add(hit["position"], n, r)
        t = age
        landed = _land_time(p0[2], v[2], g[2], hit["floor"] + r * 0.8)
        c = None
        if landed is not None and t > landed:   # resting: its lowest corner on the floor
            t = landed
            c = _ballistic(p0, v, g, t)
            low = min(_axis_angle(axis, spin * t, _scale(d6, r * k))[2] for d6, k in zip(_DIRS, shape))
            c = (c[0], c[1], hit["floor"] - low)
        b.chip(c or _ballistic(p0, v, g, t), r, shape, axis, spin * t)


def _puffs(out, rng, origin, direction, cone, count, radius, life, age, speed, density):
    """Puffs (x, y, z, radius, density): they drift out and slow down, swell and thin out, then fade."""
    for _ in range(count):
        d = _cone(rng, direction, cone)
        v = speed * (0.4 + 0.6 * rng.random())
        lifetime = life * (0.6 + 0.4 * rng.random())
        if age > lifetime:
            continue
        tau = 0.15 + 0.2 * rng.random()
        travel = v * tau * (1.0 - math.exp(-age / tau))
        c = _add(_add(origin, d, travel), (0.0, 0.0, 1.0), -0.02 * age)   # dust settles slowly
        swell = 1.0 + 5.0 * (1.0 - math.exp(-age / 0.35))
        u = age / lifetime
        fade = 1.0 if u < 0.5 else max(0.0, 1.0 - (u - 0.5) / 0.5)
        r = radius * (0.6 + 0.4 * rng.random()) * swell
        dens = density * fade / swell ** 1.5
        if r > 1e-5 and dens > 1e-4:
            out.append((c[0], c[1], c[2], r, dens))


# -- the effects of one scene at one moment -----------------------------------------------------------
def _settings(gun, idname):
    sim = gun.simulations.get(idname)
    return sim.settings if sim is not None else None


def flash_duration(flash, frame_dt):
    """Physics seconds a flash lasts: its real length, or at least ``duration_frames`` frames."""
    return max(float(flash.get("flash_ms", 1.5)) / 1000.0, frame_dt * max(1, int(flash.get("duration_frames", 2))))


def place(scene, gunfire, frame):
    """Rebuild every gun's effect objects for a (fractional) frame."""
    if gunfire is None:
        return
    from .rigid import quat_from_euler
    t = gunfire.sim_time(frame)
    frame_dt = gunfire.time_scale / gunfire.fps
    g = tuple(scene.gravity)
    for gun in gunfire.settings:
        objs = fx_objects(scene, gun)
        if not objs:
            continue
        st = gunfire.settings[gun]
        caliber = float(st.get("caliber_mm", 9.0)) / 1000.0
        vel = float(st.get("muzzle_velocity", 370.0))
        flash, fx = _settings(gun, "muzzle_flash"), _settings(gun, "impact_effects")
        builders = {k: _Builder() for k in ("flash", "sparks", "debris", "holes")}
        puffs, smoke_puffs = [], []
        light = None   # (position, strength 0..1) of the brightest flash now
        for shot in (s for s in gunfire.shots if s["gun"] is gun and s["time"] <= t):
            age = t - shot["time"]
            rng = _rng(gun.name, shot["round"], "muzzle")
            if flash is None:
                continue
            p, d = shot["position"], shot["direction"]
            dur = flash_duration(flash, frame_dt)
            if age < dur:
                u = age / dur
                strength = (1.0 - u) ** 1.5
                if light is None or strength > light[1]:
                    light = (_add(p, d, caliber * 4), strength)
                length = max(0.03, caliber * 9.0 * math.sqrt(vel / 370.0))
                size = length * min(1.0, 0.55 + u * 6.0) * (1.0 - u) ** 0.4
                _flash(builders["flash"], rng, p, d, size, caliber)
            _sparks(builders["sparks"], rng, p, d, math.radians(14), int(flash.get("spark_count", 30)),
                    vel * 0.12, 0.06, age, g, -1e9, frame_dt, max(0.0004, caliber * 0.06))
            smoke = float(flash.get("smoke_amount", 0.5))
            delay = 0.3 * dur   # the smoke rolls out of the fireball as it dies down
            if smoke > 0 and age > delay:
                _puffs(smoke_puffs, rng, _add(p, d, caliber * 2), d, math.radians(25), max(1, round(6 * smoke)),
                       caliber * 2.0, 2.5, age - delay, 2.0, SMOKE_DENSITY * min(1.0, smoke))
        for hit in (h for h in gunfire.hits if h["gun"] is gun and h["time"] <= t):
            if fx is None:
                continue
            age = t - hit["time"]
            rng = _rng(gun.name, hit["round"], hit["hit"])
            e = max(0.2, min(3.0, math.sqrt(hit["energy"] / 500.0)))
            look = LOOK.get(hit.get("material"), LOOK["Concrete"])
            if hit.get("exit"):
                look = tuple(a * b for a, b in zip(look, EXIT))
            n = hit["normal"]
            out = hit["outgoing"]
            if hit.get("exit"):   # out of the far side: on along the round's line
                out = n
            elif out is None:   # sparks fly back off the surface, between the reflection and the normal
                i = hit["incoming"]
                out = _norm(_add(_scale(_add(i, n, -2.0 * _dot(i, n)), 0.5), n, 0.5))
            count = int(fx.get("spark_count", 24)) * (2 if hit["ricochet"] else 1) * look[0]
            _sparks(builders["sparks"], rng, hit["position"], out, math.radians(40 if hit["ricochet"] else 55),
                    max(0, round(count * e)), 6.0 + 14.0 * e, 0.35, age, g, hit["floor"], frame_dt,
                    max(0.0003, caliber * 0.05))
            if not hit["ricochet"]:
                _debris(builders["debris"], rng, hit, max(0, round(int(fx.get("debris_count", 12)) * e * look[1])),
                        max(0.002, caliber * float(fx.get("debris_size", 0.8))), age, g)
            dust = float(fx.get("dust_amount", 0.5))
            if dust > 0 and look[2] > 0:
                _puffs(puffs, rng, _add(hit["position"], n, caliber), n, math.radians(50),
                       max(1, round(8 * dust * e * look[2])),
                       caliber * 2.5, 3.0, age, 1.6, float(fx.get("dust_density", 250.0)))
            if fx.get("bullet_holes", True):
                pos, nn = hit["position"], n
                obj, local = hit["object"], hit["local"]
                if local is not None and obj is not None:   # on a rigid body: follow it
                    q = quat_from_euler(*obj.rotation)
                    pos = _add(tuple(obj.location), _rot(q, local[0]))
                    nn = _rot(q, local[1])
                stretch = (hit["outgoing"], 3.5) if hit["ricochet"] else None
                builders["holes"].disc(pos, nn, caliber * (0.55 if not hit["ricochet"] else 0.35), rng, stretch)
        for role, b in builders.items():
            o = objs.get(role)
            if o is not None:
                b.mesh(o)
                o.visible = bool(b.faces)
        sync_materials(objs, flash, fx)
        for role, pf in (("dust", puffs), ("smoke", smoke_puffs)):
            if objs.get(role) is not None:
                _volume(objs[role], pf, zlib.crc32(f"{gun.name}{role}".encode()))
        lo = objs.get("flash_light")
        if lo is not None:
            if light is not None and flash is not None:
                lo.location = Vec3(*light[0])
                lo.props["power"] = float(flash.get("flash_intensity", 50.0)) * 200.0 * light[1] ** 2
                lo.props["color"] = tuple(flash.get("flash_color", (1.0, 0.75, 0.35)))
                lo.visible = True
            else:
                lo.props["power"] = 0.0
                lo.visible = False


def sync_materials(objs, flash, fx):
    """Keep the effect materials in step with the settings (colours, flash brightness)."""
    def first(role):
        o = objs.get(role)
        return o.materials[0] if o is not None and o.materials else None

    m = first("flash")
    if m is not None and flash is not None:
        m.emission = tuple(flash.get("flash_color", (1.0, 0.75, 0.35)))
        m.emission_strength = float(flash.get("flash_intensity", 50.0)) * FLASH_GLOW
    m = first("debris")
    if m is not None and fx is not None:
        m.base_color = tuple(fx.get("debris_color", (0.42, 0.40, 0.37)))
    m = first("dust")
    if m is not None and fx is not None and m.node_tree is not None:
        node = next((n for n in m.node_tree.nodes if n.type.idname == "principled_volume"), None)
        if node is not None:
            node.values["Color"] = [float(c) for c in fx.get("dust_color", (0.78, 0.74, 0.68))]


SMOKE_DENSITY = 150.0   # per metre, for smoke_amount 1


def _volume(obj, puffs, seed):
    """Dust and smoke: the puffs splatted (with billowy noise) into a grid that fills the object's box;
    the box sits in the grid's voxel space (location = first voxel, scale = voxel size)."""
    from ..core.native import core
    from ..render import volumes
    node = None
    if obj.materials:
        tree = obj.materials[0].node_tree
        node = next((n for n in tree.nodes if n.type.idname == "principled_volume"), None) if tree else None
    if not puffs or node is None or core is None or not hasattr(core, "splat_puffs"):
        obj.visible = False
        return
    rmin = min(p[3] for p in puffs)
    rmean = sum(p[3] for p in puffs) / len(puffs)
    data = core.splat_puffs([c for p in puffs for c in p], voxel=max(0.001, rmin / 3.0), noise=0.7, seed=seed,
                            max_resolution=VOLUME_RESOLUTION, noise_scale=max(0.002, rmean * 0.6))
    node.values["density_grid"] = volumes.put(obj.name, data)
    node.values["Density"] = 1.0
    hi = [data["nx"] - 0.5, data["ny"] - 0.5, data["nz"] - 0.5]
    verts = [(x, y, z) for z in (-0.5, hi[2]) for y in (-0.5, hi[1]) for x in (-0.5, hi[0])]
    faces = [(0, 2, 3, 1), (4, 5, 7, 6), (0, 1, 5, 4), (2, 6, 7, 3), (0, 4, 6, 2), (1, 3, 7, 5)]
    m = obj.data
    m.verts, m.faces, m.uvs = [Vec3(*v) for v in verts], faces, None
    m.touch()
    t = data["index_to_world"]
    obj.location, obj.rotation, obj.scale = Vec3(t[3], t[7], t[11]), Vec3(), Vec3(t[0], t[5], t[10])
    obj.visible = True


VOLUME_RESOLUTION = 96


def _flash(b, rng, p, d, size, caliber):
    """Muzzle flash: a fireball just past the muzzle, a ring of thin flame tongues of random length
    splaying out of it, and a few long jets down the line of fire."""
    u, w = _basis(d)
    base = _add(p, d, caliber * 0.3)
    ball = max(caliber * 0.8, size * 0.16)
    b.blob(_add(base, d, ball * 1.1), ball, d, 1.7)
    tongues = rng.randint(9, 14)
    roll = rng.random() * math.tau
    for k in range(tongues):
        a = roll + k * math.tau / tongues + rng.uniform(-0.3, 0.3)
        side = _add(_scale(u, math.cos(a)), w, math.sin(a))
        tilt = rng.uniform(0.25, 1.1)
        root = _add(_add(base, d, ball * rng.uniform(0.4, 1.4)), side, ball * 0.5)
        tip = _add(root, _norm(_add(d, side, tilt)), size * rng.uniform(0.18, 0.55))
        b.streak(root, tip, ball * rng.uniform(0.22, 0.4), sides=8, at=0.25)
    for _ in range(rng.randint(2, 3)):
        jet = _cone(rng, d, math.radians(6))
        root = _add(base, d, ball)
        b.streak(root, _add(root, jet, size * rng.uniform(0.6, 1.0)), ball * rng.uniform(0.3, 0.45), sides=10, at=0.2)


def smoke_material(name, color, density):
    """A volume with no surface (scattering dust / smoke): soft edges in the path tracer; the
    viewport shows the flat colour, see-through."""
    from ..materials.material import Material
    m = Material(name, color)
    m.roughness, m.alpha = 1.0, 0.3
    t = m.node_tree
    out = next(n for n in t.nodes if n.type.idname == "material_output")
    for link in [lk for lk in t.links if lk.to_node is out]:
        t.links.remove(link)
    vol = t.add_node("principled_volume", out.x - 260, out.y - 220)
    t.link(vol, 0, out, 1)
    vol.values["Color"] = [float(c) for c in color]
    vol.values["Density"] = float(density)
    vol.values["Anisotropy"] = 0.3
    return m


# -- making the objects -------------------------------------------------------------------------------
def make_objects(scene, gun):
    """Create (or keep) a gun's effect objects with their materials. Returns them by role."""
    from ..core.scene import Object
    from ..materials.material import Material
    have = fx_objects(scene, gun)
    flash = _settings(gun, "muzzle_flash") or {}
    fx = _settings(gun, "impact_effects") or {}
    color = tuple(flash.get("flash_color", (1.0, 0.75, 0.35)))

    def mat(name, base, rough=0.6, metallic=0.0, emit=None, strength=0.0, alpha=1.0):
        m = Material(name, base)
        m.roughness, m.metallic, m.alpha = rough, metallic, alpha
        if emit is not None:
            m.emission, m.emission_strength = tuple(emit), strength
            if not any(base):
                m.ior = 1.0   # no specular either: a pure glow the flash light cannot brighten
        return m

    specs = {
        "flash": lambda: mat("Muzzle Flash", (0.0, 0.0, 0.0), rough=1.0, emit=color,   # pure glow: unlit
                             strength=float(flash.get("flash_intensity", 50.0)) * FLASH_GLOW),
        "sparks": lambda: mat("Sparks", (1.0, 0.6, 0.25), emit=(1.0, 0.55, 0.2), strength=30.0),
        "debris": lambda: mat("Debris", tuple(fx.get("debris_color", (0.42, 0.40, 0.37))), rough=0.9),
        "dust": lambda: smoke_material("Dust", tuple(fx.get("dust_color", (0.78, 0.74, 0.68))), 1.0),
        "smoke": lambda: smoke_material("Gun Smoke", (0.8, 0.8, 0.82), 1.0),
        "holes": lambda: mat("Bullet Hole", (0.025, 0.022, 0.02), rough=0.95),
    }
    for role in ROLES:
        if role in have:
            continue
        name = f"{gun.name}_{role}"
        if role == "flash_light":
            o = Object(name, "LIGHT")
            o.props.update(light_type="Point", power=0.0, color=color, radius=0.02)
        else:
            o = Object(name, "MESH", Mesh([], [], name))
            o.data.smooth_angle = 180.0 if role in ("flash", "sparks") else 30.0
            o.materials = [specs[role]()]
            if role in ("dust", "smoke"):
                o.data.smooth_angle = 0.0
                o.props["render_only"] = True   # a volume: the viewport would show its box
        o.props.update(fx_of=gun.name, fx=role)
        o.visible = False
        scene.link(o, select=False)
        have[role] = o
    return have
