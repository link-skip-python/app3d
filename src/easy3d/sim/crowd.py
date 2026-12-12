"""Crowds and procedural walking for humans.

Crowd (a Crowd emitter: an EMPTY with the "crowd" simulation, object.add kind=CROWD)
  owns ``agent_count`` HUMAN agents (props ``crowd`` = the emitter's name, ``crowd_index``), made
  by ``populate`` with a little variety in height, build and pace. Every frame from the scene's
  first, each agent picks a preferred velocity from its behaviour, and the native ORCA solver
  (core.Crowd, cpp/src/human.cpp) changes it as little as needed to avoid the others and the
  obstacles: the scene's meshes that stand in the way (their footprints, as convex polygons).
  Agents route around obstacles on a visibility graph (Crowd.plan), turn smoothly to face where
  they walk, and walk with a procedural gait (core/gait.py) whose phase follows the distance they
  cover, so their feet do not skate. The motion is simulated once and cached per frame.

  Behaviours: Wander (roam the spawn disc, a new spot each time they arrive), Go To Goal (walk to
  the ``goal`` object and gather round it), Flee (run from the ``goal`` object, or the emitter),
  Follow Path (walk the ``path``: a comma-separated list of objects, or one object with
  props["points"], in order, then loop).

Locomotion ("Procedural Walk / IK" on a HUMAN): a human whose location is keyed walks along it,
  with the gait matching its speed, and stands still when it stops.
"""

import math
import random
import weakref

from ..core import anim, gait, humanoid as H
from ..core import busy
from ..core.native import core
from ..core.mathutils import Vec3
from ..core.scene import Object
from .base import REGISTRY

SUBSTEPS = 2


def _patch_schemas():
    """Settings the Crowd and Locomotion simulations (sim/human.py) gain now they are real."""
    crowd = REGISTRY["crowd"]
    crowd.settings_schema = [
        ("agent_count", 24),
        ("spawn_radius", 6.0),
        ("walk_speed", 1.4),
        ("speed_variation", 0.15),
        ("avoidance_radius", 0.35),
        ("behavior", ("Wander", ["Wander", "Go To Goal", "Flee", "Follow Path"])),
        ("goal", ""),
        ("path", ""),
        ("gait", ("Walk", ["Walk", "Jog", "Run", "Sneak"])),
        ("height_variation", 0.06),
        ("seed", 0),
        ("bodies", ("Mannequins", ["Mannequins", "Avatars", "People"])),
    ]
    crowd.native_solver = "Crowd"
    crowd.description = "Agents that walk, wander, gather, flee or follow a path, avoiding each other and obstacles."
    loco = REGISTRY["locomotion"]
    loco.description = "Walk, jog or run cycles matched to how fast a human's keyed location moves."
    loco.settings_schema = [
        ("gait", ("Walk", ["Walk", "Jog", "Run", "Sneak"])),
        ("stride_length", 0.0),      # 0 = from the human's height
        ("arm_swing", 1.0),
    ]


_patch_schemas()


# == helpers ========================================================================================
def _avatar_pool():
    """Downloaded adult Rocketbox avatars (humans/rocketbox.py) a crowd can wear."""
    from ..humans import rocketbox
    swimwear = {"Sports_Female_01", "Sports_Male_01"}   # the Human Editor's bases, not street clothes
    found = [i for i in rocketbox.search(age="adult") if i["downloaded"] and i["name"] not in swimwear]
    textured = [i["name"] for i in found if i["textured"]]
    return textured or [i["name"] for i in found]   # dressed ones first: clay only when nothing else


def _random_shape(rng):
    """A plausible blank-body shape (humans/shape.py): sliders drawn around 0."""
    def g(sd):
        return max(-1.0, min(1.0, rng.gauss(0.0, sd)))
    shape = {"base": "female" if rng.random() < 0.5 else "male",
             "weight": g(0.45), "muscle": g(0.35), "belly": g(0.3), "chest": g(0.3), "hips": g(0.3),
             "waist": g(0.25), "shoulders": g(0.3), "leg_length": g(0.25), "head_size": g(0.15),
             "neck_girth": g(0.2), "arm_girth": g(0.25), "thigh_girth": g(0.25)}
    return {k: (round(v, 3) if isinstance(v, float) else v) for k, v in shape.items()}


def _dress(o, bodies, pool, rng, var):
    """Give a crowd agent its body: the mannequin, a random downloaded avatar, or a random blank body
    (People), with a height around that body's own."""
    if bodies == "Avatars" and pool:
        name = pool[rng.randrange(len(pool))]
        from ..humans import rocketbox
        body = rocketbox.load(name)
        o.props["body"] = f"rocketbox:{name}"
        o.props.pop("shape", None)
        base_h = body.height if body is not None else 1.76
    elif bodies == "People":
        o.props["body"] = "blank"
        o.props["shape"] = _random_shape(rng)
        base_h = 1.66 if o.props["shape"]["base"] == "female" else 1.78
    else:
        o.props.pop("body", None)
        o.props.pop("shape", None)
        return
    # heights rounded to the centimetre: agents of one body share rigs (core/humanoid.py)
    o.props["height"] = round(max(1.45, min(2.05, base_h * (1 + var * rng.gauss(0, 1)))), 2)
    o.props["build"] = 1.0
def crowds(scene):
    return [o for o in scene.objects if "crowd" in o.simulations]


def agents(scene, crowd):
    out = [o for o in scene.objects if o.type == "HUMAN" and o.props.get("crowd") == crowd.name]
    return sorted(out, key=lambda o: o.props.get("crowd_index", 0))


def _find(scene, name):
    return next((o for o in scene.objects if o.name == name), None) if name else None


def _spawn_points(n, radius, clearance, rng):
    """n points in a disc of `radius`, at least 2 * clearance apart where there is room."""
    pts = []
    radius = max(radius, clearance * math.sqrt(n) * 1.2)
    for _ in range(n):
        best, best_d = None, -1.0
        for _try in range(30):
            a, r = rng.uniform(0, 2 * math.pi), radius * math.sqrt(rng.random())
            p = (r * math.cos(a), r * math.sin(a))
            d = min((math.dist(p, q) for q in pts), default=1e9)
            if d > 2.2 * clearance:
                best = p
                break
            if d > best_d:
                best, best_d = p, d
        pts.append(best)
    return pts


def populate(scene, crowd):
    """Make (or trim) the crowd's agents to agent_count, each with its own height, build and pace."""
    st = crowd.simulations["crowd"].settings
    n = max(0, int(st["agent_count"]))
    have = agents(scene, crowd)
    for o in have[n:]:
        scene.unlink(o)
    rng = random.Random(int(st["seed"]) * 7919 + 17)
    spots = _spawn_points(n, float(st["spawn_radius"]), float(st["avoidance_radius"]), rng)
    var = float(st["height_variation"])
    bodies = st.get("bodies", "Mannequins")
    pool = _avatar_pool() if bodies == "Avatars" else []
    out = []
    for i in range(n):
        if i < len(have):
            o = have[i]
        else:
            o = Object(f"{crowd.name} Agent", "HUMAN")
            scene.link(o, select=False)
        arng = random.Random(int(st["seed"]) * 1000003 + i)
        o.props.update(crowd=crowd.name, crowd_index=i,
                       height=round(max(1.45, min(2.05, 1.76 * (1 + var * arng.gauss(0, 1)))), 3),
                       build=round(max(0.8, min(1.25, 1.0 + 0.09 * arng.gauss(0, 1))), 3))
        _dress(o, bodies, pool, arng, var)
        x, y = spots[i]
        o.location = Vec3(crowd.location.x + x, crowd.location.y + y, crowd.location.z)
        o.rotation = Vec3(0, 0, arng.uniform(-180, 180))
        o.props["home"] = [x, y, o.rotation.z]      # start, relative to the emitter
        out.append(o)
    _CACHE.pop(id(crowd), None)
    return out


def _hull(points):
    pts = sorted(set(points))
    if len(pts) < 3:
        return pts

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    lower, upper = [], []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    return lower[:-1] + upper[:-1]      # counter-clockwise


def obstacles(scene, crowd, members=()):
    """Footprints (convex, counter-clockwise xy polygons) of the meshes agents would walk into:
    visible meshes reaching between knee and head height above the emitter, that do not cover
    the emitter itself (a floor, a room's shell)."""
    z0 = crowd.location.z
    skip = {id(m) for m in members}
    out = []
    for o in scene.objects:
        if o.type != "MESH" or not o.visible or id(o) in skip or o.data is None or not o.data.verts:
            continue
        if any(s in o.simulations for s in ("crowd", "fluid_domain", "smoke_domain")):
            continue
        xs, ys, zs = [], [], []
        lo = [min(v[i] for v in o.data.verts) for i in range(3)]
        hi = [max(v[i] for v in o.data.verts) for i in range(3)]
        m = anim.matrix_at(o, getattr(o, "_frame", 0.0) or 0.0) if anim.is_animated(o) else o.matrix_world()
        for cx in (lo[0], hi[0]):
            for cy in (lo[1], hi[1]):
                for cz in (lo[2], hi[2]):
                    p = m.transform3(Vec3(cx, cy, cz))
                    xs.append(p.x), ys.append(p.y), zs.append(p.z)
        if max(zs) < z0 + 0.25 or min(zs) > z0 + 1.6:
            continue
        poly = _hull(list(zip(xs, ys)))
        if len(poly) < 3 or _inside(poly, (crowd.location.x, crowd.location.y)):
            continue
        out.append(poly)
    return out


def _inside(poly, p):
    n = len(poly)
    for i in range(n):
        a, b = poly[i], poly[(i + 1) % n]
        if (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0]) < 0:
            return False
    return True


def _path_points(scene, spec):
    names = [s.strip() for s in str(spec or "").split(",") if s.strip()]
    if len(names) == 1:
        o = _find(scene, names[0])
        if o is not None and o.props.get("points"):
            m = o.matrix_world()
            return [(p.x, p.y) for p in (m.transform3(Vec3(*pt)) for pt in o.props["points"])]
    pts = []
    for name in names:
        o = _find(scene, name)
        if o is not None:
            pts.append((o.location.x, o.location.y))
    return pts


def _goal_at(scene, name, frame):
    o = _find(scene, name)
    if o is None:
        return None
    m = anim.matrix_at(o, frame) if anim.is_animated(o) else o.matrix_world()
    return (m.m[3], m.m[7])


# == the crowd simulation ===========================================================================
class _Run:
    """One crowd's simulation: per-frame states [(x, y, heading deg, speed, phase)] per agent."""

    def __init__(self, scene, crowd, members, sig):
        st = crowd.simulations["crowd"].settings
        self.sig = sig
        self.scene = weakref.ref(scene)
        self.crowd = weakref.ref(crowd)
        self.fps = float(scene.fps)
        self.start = int(scene.frame_start)
        self.behavior = st["behavior"]
        self.style = st["gait"]
        self.radius = max(0.1, float(st["avoidance_radius"]))
        self.spawn = max(1.0, float(st["spawn_radius"]))
        self.center = (crowd.location.x, crowd.location.y)
        self.goal, self.path_spec = st["goal"], st["path"]
        base = max(0.0, float(st["walk_speed"]))
        var = max(0.0, float(st["speed_variation"]))
        self.n = len(members)
        self.heights = [float(o.props.get("height", 1.8)) for o in members]
        self.strides = [gait.stride(h, self.style) for h in self.heights]
        self.rngs = [random.Random(int(st["seed"]) * 2654435761 + 97 * i) for i in range(self.n)]
        self.speed = [base * max(0.4, 1 + var * self.rngs[i].gauss(0, 1)) for i in range(self.n)]
        self.sim = core.Crowd()
        self.sim.neighbor_dist = max(3.0, 8 * self.radius)
        self.polys = obstacles(scene, crowd, members)
        for poly in self.polys:
            self.sim.add_obstacle([c for p in poly for c in p])
        state = []
        for i, o in enumerate(members):
            self.sim.add_agent(o.location.x, o.location.y, self.radius, self.speed[i] * 1.3)
            state.append((o.location.x, o.location.y, float(o.rotation.z), 0.0, self.rngs[i].random()))
        self.frames = [state]
        self.targets = [None] * self.n
        self.routes = [[] for _ in range(self.n)]
        self.route_age = [0] * self.n
        self.path = _path_points(scene, self.path_spec) if self.behavior == "Follow Path" else []
        self.path_next = [0] * self.n
        if self.path:          # each agent heads for the nearest path point first
            for i, s in enumerate(state):
                self.path_next[i] = min(range(len(self.path)), key=lambda k: math.dist(self.path[k], s[:2]))

    # -- where each agent wants to go -------------------------------------------------------------
    def _wander_target(self, i):
        rng = self.rngs[i]
        a, r = rng.uniform(0, 2 * math.pi), self.spawn * math.sqrt(rng.random())
        p = (self.center[0] + r * math.cos(a), self.center[1] + r * math.sin(a))
        for _ in range(8):       # not inside an obstacle
            if not any(_inside(poly, p) for poly in self.polys):
                break
            a, r = rng.uniform(0, 2 * math.pi), self.spawn * math.sqrt(rng.random())
            p = (self.center[0] + r * math.cos(a), self.center[1] + r * math.sin(a))
        return p

    def _target(self, i, pos, frame):
        """(target xy or None, arrive: slow down and stop there)."""
        b = self.behavior
        if b == "Go To Goal":
            g = _goal_at(self.scene(), self.goal, frame) if self.scene() else None
            if g is None:
                g = self.center
            # gather round it: each agent keeps its own spot in a sunflower around the goal
            ring = self.radius * 2.3 * math.sqrt(i + 0.5)
            ang = i * 2.39996
            return (g[0] + ring * math.cos(ang), g[1] + ring * math.sin(ang)), True
        if b == "Flee":
            g = _goal_at(self.scene(), self.goal, frame) if self.scene() else None
            if g is None:
                g = self.center
            dx, dy = pos[0] - g[0], pos[1] - g[1]
            d = math.hypot(dx, dy)
            if d > 3.0 * self.spawn:
                return None, True
            if d < 1e-6:
                a = self.rngs[i].uniform(0, 2 * math.pi)
                dx, dy, d = math.cos(a), math.sin(a), 1.0
            return (pos[0] + dx / d * 5.0, pos[1] + dy / d * 5.0), False
        if b == "Follow Path" and len(self.path) >= 1:
            k = self.path_next[i]
            p = self.path[k]
            if math.dist(p, pos) < max(0.6, 2 * self.radius):
                self.path_next[i] = k = (k + 1) % len(self.path)
                p = self.path[k]
            return p, len(self.path) == 1
        t = self.targets[i]           # Wander
        if t is None or math.dist(t, pos) < max(0.5, 1.5 * self.radius) or self.rngs[i].random() < 0.002:
            t = self.targets[i] = self._wander_target(i)
            self.routes[i] = []
        return t, False

    def _waypoint(self, i, pos, target):
        """Next point to steer at: straight to the target, or round the obstacles' corners."""
        if not self.polys:
            return target, True
        route = self.routes[i]
        self.route_age[i] -= 1
        if not route or self.route_age[i] <= 0 or math.dist(route[-1], target) > 0.5:
            pts = self.sim.plan(pos[0], pos[1], target[0], target[1], self.radius)
            route = self.routes[i] = [(pts[k], pts[k + 1]) for k in range(0, len(pts), 2)] or [target]
            self.route_age[i] = int(self.fps * 0.5)
        while len(route) > 1 and math.dist(route[0], pos) < max(0.35, 1.2 * self.radius):
            route.pop(0)
        return route[0], len(route) == 1

    # -- stepping ----------------------------------------------------------------------------------
    def _step(self):
        frame = self.start + len(self.frames) - 1
        prev = self.frames[-1]
        dt = 1.0 / self.fps / SUBSTEPS
        for _ in range(SUBSTEPS):
            pos = self.sim.positions()
            for i in range(self.n):
                p = (pos[2 * i], pos[2 * i + 1])
                target, arrive = self._target(i, p, frame)
                if target is None:
                    self.sim.set_preferred(i, 0.0, 0.0)
                    continue
                wp, last = self._waypoint(i, p, target)
                dx, dy = wp[0] - p[0], wp[1] - p[1]
                d = math.hypot(dx, dy)
                v = self.speed[i] * (1.6 if self.behavior == "Flee" else 1.0)
                if last and arrive:
                    v *= min(1.0, d / 1.2)
                    if d < 0.15:
                        v = 0.0
                if d > 1e-6:
                    self.sim.set_preferred(i, dx / d * v, dy / d * v)
                else:
                    self.sim.set_preferred(i, 0.0, 0.0)
            self.sim.step(dt)
        pos, vel = self.sim.positions(), self.sim.velocities()
        state = []
        for i in range(self.n):
            x, y = pos[2 * i], pos[2 * i + 1]
            vx, vy = vel[2 * i], vel[2 * i + 1]
            px, py, heading, _, phase = prev[i]
            moved = math.hypot(x - px, y - py)
            speed = moved * self.fps
            if speed > 0.12:      # turn to face the way it walks, at most 270 degrees a second
                want = math.degrees(math.atan2(vx if abs(vx) + abs(vy) > 1e-6 else x - px,
                                               -(vy if abs(vx) + abs(vy) > 1e-6 else y - py)))
                delta = (want - heading + 180.0) % 360.0 - 180.0
                limit = 270.0 / self.fps
                heading += max(-limit, min(limit, delta))
            phase = gait.advance(phase, moved, self.strides[i])
            state.append((x, y, heading, speed, phase))
        self.frames.append(state)

    def at(self, frame):
        """Per-agent (x, y, heading, speed, phase) at a (sub-)frame (simulating up to it)."""
        f = max(0.0, float(frame) - self.start)
        need = int(math.ceil(f))
        while len(self.frames) <= need:
            busy.tick(f"Crowd: frame {len(self.frames)} of {need}")
            self._step()
        lo = int(math.floor(f))
        a, b = self.frames[lo], self.frames[min(need, len(self.frames) - 1)]
        u = f - lo
        if u < 1e-6:
            return a
        out = []
        for sa, sb in zip(a, b):
            dh = (sb[2] - sa[2] + 180.0) % 360.0 - 180.0
            dp = (sb[4] - sa[4]) % 1.0
            out.append((sa[0] + (sb[0] - sa[0]) * u, sa[1] + (sb[1] - sa[1]) * u, sa[2] + dh * u,
                        sa[3] + (sb[3] - sa[3]) * u, (sa[4] + dp * u) % 1.0))
        return out


_CACHE = {}     # id(crowd) -> _Run


def _signature(scene, crowd, members):
    st = crowd.simulations["crowd"].settings
    goal = _find(scene, st.get("goal"))
    meshes = [(o.name, tuple(o.location), tuple(o.rotation), tuple(o.scale), len(o.data.verts) if o.data else 0,
               repr(anim.curves(o)))
              for o in scene.objects if o.type == "MESH" and o.visible]
    return (tuple(sorted((k, repr(v)) for k, v in st.items())), tuple(crowd.location), scene.fps,
            scene.frame_start, tuple((o.name, o.props.get("height"), tuple(o.props.get("home", ()))) for o in members),
            (tuple(goal.location), repr(anim.curves(goal))) if goal is not None else None, tuple(meshes),
            repr(_path_points(scene, st.get("path"))))


def run(scene, crowd):
    if core is None or not hasattr(core, "Crowd"):
        return None
    members = agents(scene, crowd)
    if not members:
        return None
    for o in members:
        if "home" not in o.props:      # start where it stands (relative to the emitter)
            o.props["home"] = [o.location.x - crowd.location.x, o.location.y - crowd.location.y, o.rotation.z]
    sig = _signature(scene, crowd, members)
    r = _CACHE.get(id(crowd))
    if r is None or r.sig != sig or r.crowd() is not crowd:
        c = crowd.location
        for o in members:
            h = o.props["home"]
            o.location, o.rotation = Vec3(c.x + h[0], c.y + h[1], c.z), Vec3(0, 0, h[2])
        r = _CACHE[id(crowd)] = _Run(scene, crowd, members, sig)
    r.members = [weakref.ref(o) for o in members]
    return r


def _crowd_gait(obj, frame):
    if obj.type != "HUMAN" or not obj.props.get("crowd"):
        return None
    ref = getattr(obj, "_crowd_run", None)
    r = ref() if ref is not None else None
    if r is None or frame is None:
        return None
    i = int(obj.props.get("crowd_index", 0))
    states = r.at(frame)
    if i >= len(states):
        return None
    _, _, _, speed, phase = states[i]
    return gait.pose(phase, speed, r.style, r.heights[i])


# == Locomotion: walk along keyed motion ============================================================
class _Track:
    def __init__(self, obj, fps, start, end, sig):
        self.sig, self.fps, self.start = sig, fps, start
        st = obj.simulations["locomotion"].settings
        self.style = st["gait"]
        self.arm = float(st.get("arm_swing", 1.0))
        self.height = float(obj.props.get("height", 1.8))
        step = gait.stride(self.height, self.style, st.get("stride_length") or None)
        pts = [anim.matrix_at(obj, f) for f in range(start, end + 2)]
        pts = [(m.m[3], m.m[7]) for m in pts]
        self.phase, self.speed = [0.0], []
        for a, b in zip(pts, pts[1:]):
            d = math.dist(a, b)
            self.phase.append(gait.advance(self.phase[-1], d, step))
            self.speed.append(d * fps)
        self.speed.append(self.speed[-1] if self.speed else 0.0)
        sm = []          # smooth the speed a little so starts and stops ease in
        for k in range(len(self.speed)):
            w = self.speed[max(0, k - 2):k + 3]
            sm.append(sum(w) / len(w))
        self.speed = sm

    def at(self, frame):
        f = max(0.0, min(len(self.speed) - 1.0, float(frame) - self.start))
        lo = int(math.floor(f))
        hi = min(lo + 1, len(self.speed) - 1)
        u = f - lo
        dp = (self.phase[hi] - self.phase[lo]) % 1.0
        return (self.phase[lo] + dp * u) % 1.0, self.speed[lo] + (self.speed[hi] - self.speed[lo]) * u


def _loco_gait(obj, frame):
    if obj.type != "HUMAN" or "locomotion" not in obj.simulations or frame is None or obj.props.get("crowd"):
        return None
    info = getattr(obj, "_loco_scene", None)
    if info is None:
        return None
    fps, start, end = info
    st = obj.simulations["locomotion"].settings
    sig = (repr(anim.curves(obj)), tuple(sorted((k, repr(v)) for k, v in st.items())), obj.props.get("height"),
           fps, start, end)
    tr = getattr(obj, "_loco_track", None)
    if tr is None or tr.sig != sig:
        tr = obj._loco_track = _Track(obj, fps, start, end, sig)
    phase, speed = tr.at(frame)
    return gait.pose(phase, speed, tr.style, tr.height, tr.arm)


# == evaluation =====================================================================================
class _Evaluator:
    """Moves every crowd's agents to the frame, and tells walking humans the scene's frame range
    (core/anim.py EVALUATORS: after the humans learn the frame, before the physics)."""

    @staticmethod
    def evaluate(scene, frame):
        for o in scene.objects:
            if o.type == "HUMAN" and "locomotion" in o.simulations:
                o._loco_scene = (float(scene.fps), int(scene.frame_start), int(scene.frame_end))
        for c in crowds(scene):
            r = run(scene, c)
            if r is None:
                continue
            states = r.at(frame)
            z = c.location.z
            for ref, s in zip(r.members, states):
                o = ref()
                if o is None:
                    continue
                o._crowd_run = weakref.ref(r)
                o.location = Vec3(s[0], s[1], z)
                o.rotation = Vec3(0.0, 0.0, s[2])

    @staticmethod
    def moves(scene):
        return any(crowds(scene)) or any(o.type == "HUMAN" and "locomotion" in o.simulations and anim.is_animated(o)
                                         for o in scene.objects)


def _register():
    if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
        at = next((k + 1 for k, e in enumerate(anim.EVALUATORS) if isinstance(e, H._Evaluator)), 0)
        anim.EVALUATORS.insert(at, _Evaluator())
    for src in (_crowd_gait, _loco_gait):
        if src not in H.GAIT_SOURCES:
            H.GAIT_SOURCES.append(src)


_register()


# == footsteps (audio/scene_audio.py) ===============================================================
STRIKES = (0.25, 0.75)   # gait phases at which the left and right heels land (core/gait.py)


def _crossed(a, b, mark):
    """Did the phase pass `mark` going from a to b (forward, wrapping at 1)?"""
    d = (b - a) % 1.0
    return d < 0.5 and 0 < (mark - a) % 1.0 <= d


def footsteps(scene, upto=None):
    """[{frame, object, position, speed}] each time a walking human's heel lands: crowd agents
    and humans with a Locomotion simulation, from the first frame to `upto` (default the last)."""
    start = int(scene.frame_start)
    end = int(scene.frame_end if upto is None else min(upto, scene.frame_end))
    out = []
    for c in crowds(scene):
        r = run(scene, c)
        if r is None:
            continue
        prev = r.at(start)
        names = [ref() for ref in r.members]
        for f in range(start + 1, end + 1):
            cur = r.at(f)
            for i, (a, b) in enumerate(zip(prev, cur)):
                if b[3] > 0.2 and names[i] is not None:
                    for m in STRIKES:
                        if _crossed(a[4], b[4], m):
                            out.append({"frame": f, "object": names[i], "position": (b[0], b[1], c.location.z),
                                        "speed": b[3]})
            prev = cur
    fps = float(scene.fps)
    for o in scene.objects:
        if o.type != "HUMAN" or "locomotion" not in o.simulations or o.props.get("crowd") or not anim.is_animated(o):
            continue
        tr = _Track(o, fps, start, int(scene.frame_end), None)
        prev = tr.at(start)
        for f in range(start + 1, end + 1):
            cur = tr.at(f)
            if cur[1] > 0.2:
                for m in STRIKES:
                    if _crossed(prev[0], cur[0], m):
                        mt = anim.matrix_at(o, f)
                        out.append({"frame": f, "object": o, "position": (mt.m[3], mt.m[7], mt.m[11]), "speed": cur[1]})
            prev = cur
    out.sort(key=lambda e: e["frame"])
    return out
