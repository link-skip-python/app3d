"""Ballistics (decision #65): cinematic-plausible bullets flown inside the rigid body world.

A gun is any mesh object with a Ballistics simulation (sim/gunshot.py). It fires along its local +X
(the guns in core/models.py point that way) from its muzzle: the middle of the mesh's front end,
or ``muzzle_offset``. Each round flies with gravity and quadratic air drag (0.5 rho Cd A v^2 over
the bullet's mass) in short steps; each step is a ray cast through the Jolt world of sim/rigid.py,
so bullets hit rigid bodies where they are at that instant (and wake sleeping fracture pieces) and
also hit every other visible mesh, which joins that world as ray-only scenery that bodies ignore.

On a hit, a round either glances off (when it meets the surface flatter than ``ricochet_angle``
times the material's knack for it, keeping 60 % of its speed), goes through, or stops and stays
embedded, riding along if the body moves. Going through costs energy: the material's resistance
(``MATERIALS``, a cinematic stand-in in MPa) times the round's frontal area per metre of material,
measured from where it enters to where it would come out (an open surface such as a plane counts
as a 2 mm sheet). A round that gets through flies on, slower and a little deflected. The material
is the object's ``props["ballistic_material"]`` (``ballistics.material_set``) or a guess from its
look (glass, metal, wood...), else concrete. The momentum the round loses (times
``impulse_scale``, for drama) pushes the body at the hit point. Each hit is an impact event: frame,
position, normal, speed, energy, object, material, ricochet / penetrated / exit (the far side of a
penetration); effects and sounds read them.

``scene.time_scale`` slows the whole physics world: at 0.001 a 370 m/s pistol round crosses 1.5 cm
per frame at 24 fps, so it can be watched leaving the barrel. Bullet objects (``<gun>_round_###``,
a real ogive-nosed mesh made by ``ballistics.add``) follow their rounds; they are hidden before
their round is fired.
"""

import math
import random
import zlib

from ..core import anim, modifiers
from ..core.mathutils import Mat4, Vec3
from ..core.scene import Mesh

MAX_ROUNDS = 500        # bullets per gun (each is an object): more would only freeze the app
AIR_DENSITY = 1.225      # kg/m^3, sea level
SHEET = 0.002            # m: an open surface (a single plane) is a sheet this thick
# Effective resistance (MPa): a round can push through energy / (resistance x frontal area) metres.
# 9 mm pistol (~430 J): ~2 cm of concrete, ~35 cm of wood, ~3 mm of steel; any glass pane, drywall.
MATERIALS = {"Concrete": 300.0, "Brick": 200.0, "Wood": 20.0, "Drywall": 3.0, "Glass": 30.0, "Metal": 2000.0,
             "Flesh": 30.0, "Soft": 1.0}
RICOCHET = {"Metal": 1.5, "Concrete": 1.0, "Brick": 1.0, "Glass": 0.7, "Wood": 0.6, "Drywall": 0.0, "Flesh": 0.0,
            "Soft": 0.0}   # x ricochet_angle: how readily rounds glance off it
_GUESS = (("Glass", ("glass", "window", "pane")), ("Wood", ("wood", "plank", "timber", "oak", "pine", "plywood")),
          ("Drywall", ("drywall", "plaster", "gypsum", "cardboard", "paper")), ("Brick", ("brick",)),
          ("Metal", ("metal", "steel", "iron", "alumin", "chrome", "copper", "brass")),
          ("Flesh", ("skin", "flesh", "body")), ("Soft", ("foam", "cloth", "fabric", "rubber")),
          ("Concrete", ("concrete", "stone", "rock", "cement", "asphalt")))
MAX_RANGE = 3000.0       # metres a round may fly before it is dropped
UNFIRED, FLYING, STOPPED = 0, 1, 2


def emitters(scene):
    """Guns: mesh objects or built-in gun models (object type GUN) with a Ballistics simulation."""
    from ..core import models
    return [o for o in scene.objects if "ballistics" in o.simulations
            and (isinstance(o.data, Mesh) or models.has_model(o))]


def bullets_of(scene, gun):
    """Bullet objects of a gun by round index."""
    out = {}
    for o in scene.objects:
        if o.props.get("bullet_of") == gun.name and isinstance(o.props.get("round"), int):
            out[o.props["round"]] = o
    return out


def is_bullet(obj):
    return "bullet_of" in obj.props


def ballistic_material(obj):
    """What a round meets in an object (a MATERIALS key): its own setting, else a guess from its
    material (name, transmission, metallic), else concrete."""
    if obj is None:
        return "Concrete"
    m = obj.props.get("ballistic_material")
    if m in MATERIALS:
        return m
    if obj.type == "HUMAN":
        return "Flesh"
    mat = obj.material() if hasattr(obj, "material") else None
    if mat is not None:
        name = mat.name.lower()
        for kind, words in _GUESS:
            if any(w in name for w in words):
                return kind
        if float(getattr(mat, "transmission", 0.0)) >= 0.5:
            return "Glass"
        if float(getattr(mat, "metallic", 0.0)) >= 0.5:
            return "Metal"
    return "Concrete"


def muzzle_local(gun, scene=None):
    """The muzzle in the gun's own space (scale applied): ``muzzle_offset`` if set, else the middle of
    the vertices within 1 cm of the mesh's front (+X) end."""
    from ..core import models
    st = gun.simulations["ballistics"].settings
    off = st.get("muzzle_offset")
    if off:
        return Vec3(*off)
    if isinstance(gun.data, Mesh):
        verts = modifiers.evaluated(gun, scene).verts
    elif models.has_model(gun):
        parts = models.display_parts(gun) or []
        bore = [p for p in parts if p.mesh.name == "Bore"]   # built-in guns: the bore's open end
        if bore:
            v = bore[0].mesh.verts
            return Vec3(max(p.x for p in v), sum(p.y for p in v) / len(v), sum(p.z for p in v) / len(v))
        verts = [v for p in parts for v in p.mesh.verts]
    else:
        verts = []
    if not verts:
        return Vec3()
    front = max(v.x for v in verts)
    tip = [v for v in verts if v.x >= front - 0.01]
    return Vec3(front, sum(v.y for v in tip) / len(tip), sum(v.z for v in tip) / len(tip))


def _matrix_at(obj, frame):
    loc = anim.evaluate_path(obj, "location", frame)
    rot = anim.evaluate_path(obj, "rotation", frame)
    return Mat4.compose(Vec3(*loc) if loc else obj.location, Vec3(*rot) if rot else obj.rotation, obj.scale)


def rotation_along(d):
    """Euler XYZ degrees turning +X onto direction d (no roll)."""
    x, y, z = d
    h = math.hypot(x, y)
    return (0.0, -math.degrees(math.atan2(z, h)), math.degrees(math.atan2(y, x)) if h > 1e-12 else 0.0)


def _norm(v):
    n = math.sqrt(sum(c * c for c in v))
    return tuple(c / n for c in v) if n > 0 else (1.0, 0.0, 0.0)


def _rot(q, v):
    """Rotate v by quaternion q (x, y, z, w)."""
    x, y, z, w = q
    tx, ty, tz = 2 * (y * v[2] - z * v[1]), 2 * (z * v[0] - x * v[2]), 2 * (x * v[1] - y * v[0])
    return (v[0] + w * tx + y * tz - z * ty, v[1] + w * ty + z * tx - x * tz, v[2] + w * tz + x * ty - y * tx)


def _inv(q):
    return (-q[0], -q[1], -q[2], q[3])


def _perp(d):
    up = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (0.0, 1.0, 0.0)
    u = _norm((d[1] * up[2] - d[2] * up[1], d[2] * up[0] - d[0] * up[2], d[0] * up[1] - d[1] * up[0]))
    return u, (d[1] * u[2] - d[2] * u[1], d[2] * u[0] - d[0] * u[2], d[0] * u[1] - d[1] * u[0])


class Round:
    __slots__ = ("gun", "index", "t_fire", "mass", "k_drag", "gravity", "area", "state", "pos", "vel", "dir",
                 "travelled", "body", "local_pos", "local_dir", "hits", "ricochets")

    def __init__(self, gun, index, t_fire, mass, k_drag, gravity, area=6.4e-5):
        self.gun, self.index, self.t_fire = gun, index, t_fire
        self.mass, self.k_drag, self.gravity, self.area = mass, k_drag, gravity, area
        self.state = UNFIRED
        self.pos = self.vel = self.dir = (0.0, 0.0, 0.0)
        self.travelled = 0.0
        self.body = -1
        self.local_pos = self.local_dir = None
        self.hits = 0
        self.ricochets = 0

    def accel(self, v):
        s = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
        return tuple(g - self.k_drag * s * c for g, c in zip(self.gravity, v))


class Gunfire:
    """Every round of every gun in one rigid world, stepped with it (see the module docstring)."""

    def __init__(self, scene, guns, body_objects):
        self.rounds, self.impacts = [], []
        self.shots = []      # per fired round: gun, round, time, muzzle position, direction (effects)
        self.hits = []       # per impact: what the effects need (sim/gunfx.py), parallel to impacts
        self.body_objects = body_objects          # body index -> object (rigid bodies and scenery)
        self.dynamic = set()                      # body indices that respond to impulses
        self.on_hit = None                        # callback(body) before a hit pushes it (ragdolls)
        fps = max(1, int(scene.fps))
        self.time_scale = max(1e-6, float(getattr(scene, "time_scale", 1.0)))
        self.fps, self.frame_start = fps, scene.frame_start
        self.settings = {}
        for gun in guns:
            st = gun.simulations["ballistics"].settings
            self.settings[gun] = st
            mass = max(1e-5, float(st.get("projectile_mass_g", 8.0)) / 1000.0)
            r = float(st.get("caliber_mm", 9.0)) / 2000.0
            k = 0.5 * AIR_DENSITY * float(st.get("drag_coefficient", 0.3)) * math.pi * r * r / mass
            g = tuple(scene.gravity) if st.get("use_gravity", True) else (0.0, 0.0, 0.0)
            first = self.sim_time(float(st.get("fire_frame", 10)))
            every = 60.0 / max(1e-3, float(st.get("fire_rate", 600.0)))
            for i in range(max(1, min(MAX_ROUNDS, int(st.get("rounds", 1))))):
                self.rounds.append(Round(gun, i, first + i * every, mass, k, g, math.pi * r * r))
        self.materials = {b: ballistic_material(o) for b, o in body_objects.items()}

    def sim_time(self, frame):
        """Physics seconds since the first frame at a (fractional) frame."""
        return (frame - self.frame_start) * self.time_scale / self.fps

    def frame_at(self, t):
        return self.frame_start + t * self.fps / self.time_scale

    def _fire(self, rnd, scene):
        st = self.settings[rnd.gun]
        m = _matrix_at(rnd.gun, self.frame_at(rnd.t_fire))
        muzzle = muzzle_local(rnd.gun, scene)
        d = Vec3(*_norm(tuple(m.transform_dir(Vec3(1, 0, 0)))))
        spread = math.radians(float(st.get("spread_deg", 0.0)))
        if spread > 0 and rnd.index > 0:   # the first round goes where it is aimed
            golden = rnd.index * 2.399963
            a = spread * math.sqrt((rnd.index % 16 + 0.5) / 16.0)
            up = Vec3(0, 0, 1) if abs(d.z) < 0.9 else Vec3(0, 1, 0)
            u = d.cross(up).normalized()
            w = d.cross(u)
            d = (d + u * (math.tan(a) * math.cos(golden)) + w * (math.tan(a) * math.sin(golden))).normalized()
        rnd.pos = tuple(m.transform3(muzzle))
        speed = float(st.get("muzzle_velocity", 370.0))
        rnd.vel = tuple(c * speed for c in d)
        rnd.dir = tuple(d)
        rnd.state = FLYING
        self.shots.append({"gun": rnd.gun, "round": rnd.index, "time": rnd.t_fire, "position": rnd.pos,
                           "direction": rnd.dir})

    def advance(self, world, scene, t, dt):
        """Fly every round from physics time t to t + dt (before the world steps over that time)."""
        self._t_end = t + dt
        for rnd in self.rounds:
            if rnd.state == UNFIRED and rnd.t_fire <= t + dt + 1e-12:
                self._fire(rnd, scene)
                self._fly(rnd, world, max(0.0, t + dt - max(rnd.t_fire, t)))
            elif rnd.state == FLYING:
                self._fly(rnd, world, dt)

    def _fly(self, rnd, world, dt):
        remaining = dt
        for _ in range(4):   # a ricochet continues within the same step
            if remaining <= 0 or rnd.state != FLYING:
                return
            p, v = rnd.pos, rnd.vel
            a1 = rnd.accel(v)                                         # midpoint (RK2) step
            vm = tuple(c + 0.5 * remaining * a for c, a in zip(v, a1))
            a2 = rnd.accel(vm)
            v2 = tuple(c + remaining * a for c, a in zip(v, a2))
            seg = tuple(remaining * c for c in vm)
            length = math.sqrt(sum(c * c for c in seg))
            if length <= 1e-12:
                return
            hit = world.raycast(p, seg, length)
            if hit is None:
                rnd.pos, rnd.vel = tuple(a + b for a, b in zip(p, seg)), v2
                rnd.dir = _norm(rnd.vel)
                rnd.travelled += length
                if rnd.travelled > MAX_RANGE:
                    rnd.state = STOPPED
                    rnd.body = -2   # out of range: hidden
                return
            frac = min(1.0, float(hit["t"]) / length)
            rnd.travelled += length * frac
            self._now = self._t_end - remaining * (1.0 - frac)
            remaining *= 1.0 - frac
            self._impact(rnd, world, hit, vm)

    def _impact(self, rnd, world, hit, v):
        st = self.settings[rnd.gun]
        body = int(hit["body"])
        pos, n = tuple(hit["position"]), _norm(tuple(hit["normal"]))
        speed = math.sqrt(sum(c * c for c in v))
        d = tuple(c / speed for c in v) if speed > 0 else rnd.dir
        cos_in = -sum(a * b for a, b in zip(d, n))
        if cos_in < 0:   # hit from behind (inside a mesh): face the ray
            n, cos_in = tuple(-c for c in n), -cos_in
        grazing = math.degrees(math.asin(max(-1.0, min(1.0, cos_in))))
        obj = self.body_objects.get(body)
        material = self.materials.get(body, "Concrete")
        ricochet = (grazing < float(st.get("ricochet_angle", 12.0)) * RICOCHET.get(material, 1.0)
                    and rnd.ricochets < 3)
        push = float(st.get("impulse_scale", 1.0))
        through = None
        if ricochet:
            dv = 2.0 * cos_in
            out = tuple((c + dv * m) for c, m in zip(d, n))
            new_speed = 0.6 * speed
            new_v = tuple(c * new_speed for c in _norm(out))
            transfer = tuple(rnd.mass * (a - b) * push for a, b in zip(v, new_v))
        else:
            if st.get("penetration", True):
                through = self._penetrate(rnd, world, body, pos, d, speed, material)
            new_v = None
            kept = through[2] if through is not None else 0.0
            transfer = tuple(rnd.mass * c * (1.0 - kept / speed if speed > 0 else 1.0) * push for c in v)
        local = None
        if body in self.dynamic:   # where on the body (its own space), for holes that ride along
            tr = world.transforms()
            bp, bq = tuple(tr[7 * body:7 * body + 3]), tuple(tr[7 * body + 3:7 * body + 7])
            iq = _inv(bq)
            local = (_rot(iq, tuple(a - b for a, b in zip(pos, bp))), _rot(iq, n), _rot(iq, d))
        down = world.raycast(tuple(a + 0.005 * b for a, b in zip(pos, n)), (0.0, 0.0, -1.0), 100.0)
        self._event(rnd, obj, material, pos, n, d, _norm(new_v) if ricochet else None, speed, ricochet,
                    through is not None, False, local, down)
        if self.on_hit is not None:   # a ragdoll goes limp before the round pushes it
            self.on_hit(body)
        if body in self.dynamic and push > 0:
            world.add_impulse(body, transfer, pos)
        if ricochet:
            rnd.ricochets += 1
            rnd.pos = tuple(a + 1e-4 * b for a, b in zip(pos, n))
            rnd.vel, rnd.dir = new_v, _norm(new_v)
            return
        if through is not None:   # out the far side, slower and a little off line
            exit_pos, exit_n, speed2, thickness = through
            rng = random.Random(zlib.crc32(repr((rnd.gun.name, rnd.index, rnd.hits)).encode()))
            u, w = _perp(d)
            dev = math.radians(4.0) * (1.0 - speed2 / speed if speed > 0 else 1.0)
            a = rng.random() * math.tau
            out = _norm(tuple(c + dev * (math.cos(a) * x + math.sin(a) * y) for c, x, y in zip(d, u, w)))
            elocal = None
            if local is not None:
                tr = world.transforms()
                bp, bq = tuple(tr[7 * body:7 * body + 3]), tuple(tr[7 * body + 3:7 * body + 7])
                iq = _inv(bq)
                elocal = (_rot(iq, tuple(a - b for a, b in zip(exit_pos, bp))), _rot(iq, exit_n), _rot(iq, out))
            edown = world.raycast(tuple(a + 0.005 * b for a, b in zip(exit_pos, exit_n)), (0.0, 0.0, -1.0), 100.0)
            self._event(rnd, obj, material, exit_pos, exit_n, out, None, speed2, False, False, True, elocal, edown)
            rnd.pos = tuple(a + 1e-4 * b for a, b in zip(exit_pos, out))
            rnd.vel, rnd.dir = tuple(c * speed2 for c in out), out
            return
        rnd.state, rnd.body, rnd.pos = STOPPED, body, pos
        if body in self.dynamic:   # ride along with the body
            tr = world.transforms()
            bp, bq = tuple(tr[7 * body:7 * body + 3]), tuple(tr[7 * body + 3:7 * body + 7])
            iq = _inv(bq)
            rnd.local_pos = _rot(iq, tuple(a - b for a, b in zip(pos, bp)))
            rnd.local_dir = _rot(iq, d)
        rnd.dir = d

    def _penetrate(self, rnd, world, body, pos, d, speed, material):
        """(exit position, exit normal, speed after, thickness) if the round gets through, else None."""
        resist = MATERIALS.get(material, MATERIALS["Concrete"]) * 1e6
        energy = 0.5 * rnd.mass * speed * speed
        reach = energy / (resist * rnd.area)   # metres of this material the round can push through
        if reach < 1e-4:
            return None
        start = tuple(a + 1e-5 * b for a, b in zip(pos, d))
        back = world.raycast(start, d, 1e4, body)
        if back is None:   # an open surface: a thin sheet
            thickness, exit_pos, exit_n = SHEET, tuple(a + SHEET * b for a, b in zip(pos, d)), d
        else:
            thickness = float(back["t"]) + 1e-5
            exit_pos = tuple(back["position"])
            exit_n = _norm(tuple(back["normal"]))
            if sum(a * b for a, b in zip(exit_n, d)) < 0:
                exit_n = tuple(-c for c in exit_n)   # out of the far face
        if thickness >= reach:
            return None
        left = energy - resist * rnd.area * thickness
        return exit_pos, exit_n, math.sqrt(2.0 * left / rnd.mass), thickness

    def _event(self, rnd, obj, material, pos, n, d, out, speed, ricochet, penetrated, exit, local, down):
        energy = 0.5 * rnd.mass * speed * speed
        self.hits.append({
            "time": self._now, "gun": rnd.gun, "round": rnd.index, "hit": rnd.hits, "object": obj,
            "material": material, "position": pos, "normal": n, "incoming": d, "outgoing": out,
            "speed": speed, "energy": energy, "ricochet": ricochet, "penetrated": penetrated, "exit": exit,
            "local": local, "floor": float(down["position"][2]) if down is not None else pos[2] - 100.0,
        })
        self.impacts.append({
            "frame": round(self.frame_at(self._now), 4), "time": round(self._now, 7), "gun": rnd.gun.name,
            "round": rnd.index, "object": obj.name if obj is not None else None, "material": material,
            "position": tuple(round(c, 5) for c in pos), "normal": tuple(round(c, 5) for c in n),
            "speed": round(speed, 2), "energy": round(energy, 2), "ricochet": ricochet,
            "penetrated": penetrated, "exit": exit,
        })
        rnd.hits += 1

    _now = 0.0
    _t_end = 0.0

    def snapshot(self, world):
        """Per round: (state, position, direction) now; embedded rounds follow their body."""
        tr = None
        out = []
        for rnd in self.rounds:
            if rnd.state == STOPPED and rnd.local_pos is not None:
                tr = tr if tr is not None else world.transforms()
                b = rnd.body
                bp, bq = tuple(tr[7 * b:7 * b + 3]), tuple(tr[7 * b + 3:7 * b + 7])
                pos = tuple(a + c for a, c in zip(bp, _rot(bq, rnd.local_pos)))
                out.append((STOPPED, pos, _rot(bq, rnd.local_dir)))
            elif rnd.state == STOPPED and rnd.body == -2:
                out.append((UNFIRED, rnd.pos, rnd.dir))   # gone: hide it
            else:
                out.append((rnd.state, rnd.pos, rnd.dir))
        return out


# -- the bullet model ------------------------------------------------------------------------------
def bullet_mesh(caliber_mm=9.0, name="Bullet"):
    """A round-nose bullet (ogive) along +X, base at x = 0: real size from the calibre."""
    r = caliber_mm / 2000.0
    length = r * 3.2
    seg = 16
    profile = [(0.0, 0.0), (0.0, r * 0.92), (r * 0.08, r)]          # flat base with a small bevel
    body_end = length * 0.42
    profile.append((body_end, r))
    for i in range(1, 8):                                             # tangent ogive nose
        a = i / 8 * math.pi / 2
        profile.append((body_end + (length - body_end) * math.sin(a), r * math.cos(a) ** 0.85))
    profile.append((length, 0.0))
    verts, faces = [], []
    ring_index = []
    for x, rad in profile:
        if rad <= 1e-12:
            ring_index.append([len(verts)])
            verts.append((x, 0.0, 0.0))
        else:
            ring = []
            for k in range(seg):
                a = 2 * math.pi * k / seg
                ring.append(len(verts))
                verts.append((x, rad * math.cos(a), rad * math.sin(a)))
            ring_index.append(ring)
    for a, b in zip(ring_index, ring_index[1:]):
        if len(a) == 1:
            for k in range(seg):
                faces.append((a[0], b[(k + 1) % seg], b[k]))
        elif len(b) == 1:
            for k in range(seg):
                faces.append((a[k], a[(k + 1) % seg], b[0]))
        else:
            for k in range(seg):
                faces.append((a[k], a[(k + 1) % seg], b[(k + 1) % seg], b[k]))
    m = Mesh(verts, faces, name)
    m.smooth_angle = 60.0
    return m
