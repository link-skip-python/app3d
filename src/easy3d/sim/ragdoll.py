"""Ragdolls: a human's skeleton as Jolt bodies and joints in the rigid world (sim/rigid.py).

Each human with a Ragdoll simulation becomes 14 bodies (pelvis, spine, chest, head with the neck,
upper arms, forearms with the hands, thighs, shins, feet), each the convex hull of the skin its
bones carry, joined at the skeleton's joints: swing-twist cones at the hips, shoulders, spine, neck
and ankles, hinges at the elbows and knees. Neighbouring parts never collide with each other.

Until it activates, the ragdoll follows the human's animation (keyframed pose, mocap clip and
object keys) as kinematic bodies that push what they touch. It activates (settings ``activate_on``):

* Start: it is limp from the first frame;
* Frame: at ``activate_frame``;
* Impact: when a bullet hits it or something hits it faster than 2 m/s.

Activated, the parts turn dynamic keeping the animation's velocities (``blend_from_animation``;
off: they start still), fall, collide with rigid bodies, Collision objects and the scene's meshes,
and take bullet impulses. ``joint_stiffness`` (0..1) drives the joints toward the animation's pose
with motors (0 = limp; ~0.3 stumbles; 1 nearly holds the pose); ``joint_damping`` adds friction
in the joints. ``body_mass_kg`` is shared out over the parts by typical proportions.

While active, the human's bones take the parts' transforms (core/humanoid.py ``_ragdoll_pose``).
"""

import math

from ..core import anim, humanoid as H

# segment -> bones it carries (the first one's head is the segment's origin)
SEGMENTS = {"pelvis": ["pelvis"], "spine": ["spine"], "chest": ["chest"], "head": ["neck", "head"]}
for _s in ("L", "R"):
    SEGMENTS.update({f"upper_arm.{_s}": [f"upper_arm.{_s}"], f"forearm.{_s}": [f"forearm.{_s}", f"hand.{_s}"],
                     f"thigh.{_s}": [f"thigh.{_s}"], f"shin.{_s}": [f"shin.{_s}"], f"foot.{_s}": [f"foot.{_s}"]})
NAMES = list(SEGMENTS)
SEG_OF = {b: s for s, bones in SEGMENTS.items() for b in bones}
PARENT = {"pelvis": None, "spine": "pelvis", "chest": "spine", "head": "chest"}
MASS = {"pelvis": 0.15, "spine": 0.13, "chest": 0.18, "head": 0.08}
# (kind, normal cone, plane cone, twist min, twist max) in degrees; hinges: [min, max] bend
LIMITS = {"spine": ("SWING_TWIST", 20, 25, -20, 20), "chest": ("SWING_TWIST", 20, 25, -20, 20),
          "head": ("SWING_TWIST", 40, 45, -60, 60)}
for _s in ("L", "R"):
    PARENT.update({f"upper_arm.{_s}": "chest", f"forearm.{_s}": f"upper_arm.{_s}", f"thigh.{_s}": "pelvis",
                   f"shin.{_s}": f"thigh.{_s}", f"foot.{_s}": f"shin.{_s}"})
    MASS.update({f"upper_arm.{_s}": 0.03, f"forearm.{_s}": 0.025, f"thigh.{_s}": 0.10, f"shin.{_s}": 0.045,
                 f"foot.{_s}": 0.015})
    LIMITS.update({f"upper_arm.{_s}": ("SWING_TWIST", 80, 80, -60, 60), f"forearm.{_s}": ("HINGE", -3, 145),
                   f"thigh.{_s}": ("SWING_TWIST", 45, 75, -30, 30), f"shin.{_s}": ("HINGE", -3, 150),
                   f"foot.{_s}": ("SWING_TWIST", 15, 35, -10, 10)})
# hinge axes in the object's rest frame: positive turns bend the joint the natural way
HINGE_AXIS = {"forearm.L": (-1.0, 0.0, 0.0), "forearm.R": (-1.0, 0.0, 0.0),
              "shin.L": (1.0, 0.0, 0.0), "shin.R": (1.0, 0.0, 0.0)}
HIT_SPEED = 2.0   # m/s: anything touching faster than this activates an Impact ragdoll


def ragdoll_objects(scene):
    return [o for o in scene.objects if o.type == "HUMAN" and "ragdoll" in o.simulations and o.visible]


def settings(obj):
    return obj.simulations["ragdoll"].settings


def signature(scene):
    out = []
    for o in ragdoll_objects(scene):
        p = o.props
        out.append((id(o), tuple(o.location), tuple(o.rotation), tuple(o.scale),
                    tuple(sorted((k, repr(v)) for k, v in settings(o).items())),
                    repr(anim.curves(o)) if anim.is_animated(o) else None, repr(p.get("pose")),
                    tuple(sorted((k, repr(v)) for k, v in p.items() if k.startswith("mocap"))),
                    p.get("height"), p.get("build")))
    return tuple(out)


def wants_world(scene):
    """Ragdolls that will move by themselves (Start / Frame) need the world even when nothing
    else does; Impact ones only when something could hit them."""
    return any(settings(o).get("activate_on", "Impact") != "Impact" for o in ragdoll_objects(scene))


# -- maths --------------------------------------------------------------------------------------------
def _obj_frame(obj, frame):
    """(rotation 3x3, translation, uniform scale) of the object at a frame (keys included)."""
    m = anim.matrix_at(obj, frame).m
    cols = [(m[0], m[4], m[8]), (m[1], m[5], m[9]), (m[2], m[6], m[10])]
    s = sum(math.sqrt(c[0] ** 2 + c[1] ** 2 + c[2] ** 2) for c in cols) / 3.0 or 1.0
    R = ((m[0] / s, m[1] / s, m[2] / s), (m[4] / s, m[5] / s, m[6] / s), (m[8] / s, m[9] / s, m[10] / s))
    return R, (m[3], m[7], m[11]), s


def _quat_mul(a, b):
    ax, ay, az, aw = a
    bx, by, bz, bw = b
    return (aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
            aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz)


def _conj(q):
    return (-q[0], -q[1], -q[2], q[3])


class Ragdoll:
    """One human's bodies and joints in a native world."""

    def __init__(self, world, obj, scene):
        self.obj = obj
        self.rig = H.rig_of(obj)
        st = settings(obj)
        self.st = st
        self.mode = st.get("activate_on", "Impact")
        self.frame = int(st.get("activate_frame", 1))
        self.blend = bool(st.get("blend_from_animation", True))
        self.stiffness = max(0.0, min(1.0, float(st.get("joint_stiffness", 0.3))))
        self.damping = max(0.0, float(st.get("joint_damping", 0.5)))
        self.mass = max(1.0, float(st.get("body_mass_kg", 75.0)))
        self.active = False
        self.active_from = None   # frame it went limp
        f0 = scene.frame_start
        self.rest_R, self.rest_T, self.scale = _obj_frame(obj, f0)
        r = self.rig
        # segment origins and hull points (object rest space)
        self.origin = {s: r.head[H.INDEX[bones[0]]] for s, bones in SEGMENTS.items()}
        pts = {s: [] for s in NAMES}
        for sp in r.parts:
            for i in range(sp.count):
                w = sp.weights[3 * i:3 * i + 3]
                k = max(range(3), key=lambda j: w[j])
                bone = H.BONES[sp.bones[3 * i + k]]
                pts[SEG_OF[bone]].append(tuple(sp.rest[3 * i:3 * i + 3]))
        # bodies and joints are made in the rest pose (the joints' limits are measured from it),
        # then moved to the animation's first frame
        poses = {s: (self._world_point(self.origin[s], self.rest_R, self.rest_T), H.matrix_quat(self.rest_R))
                 for s in NAMES}
        total = sum(MASS.values())
        self.body = {}
        for s in NAMES:
            o = self.origin[s]
            # shrink toward the bone a little so neighbours' hulls do not overlap at rest
            bones = SEGMENTS[s]
            a, b = r.head[H.INDEX[bones[0]]], r.tail[H.INDEX[bones[-1]]]
            local = []
            for p in pts[s] or [o]:
                c = _closest_on(a, b, p)
                q = tuple(ci + 0.92 * (pi - ci) for pi, ci in zip(p, c))
                local += [(q[k] - o[k]) * self.scale for k in range(3)]
            pos, quat = poses[s]
            self.body[s] = world.add_body("CONVEX_HULL", "KINEMATIC", local, [], pos, quat,
                                          mass=self.mass * MASS[s] / total, friction=0.8, restitution=0.05,
                                          linear_damping=0.05, angular_damping=0.2, ragdoll=True)
        order = [self.body[s] for s in NAMES]
        pairs = []
        for i, si in enumerate(NAMES):
            for j, sj in enumerate(NAMES):
                if j > i and _near(si, sj):
                    pairs += [i, j]
        world.no_collide(order, pairs)
        self.joint = {}
        Rw = self.rest_R
        friction = self.damping * 6.0 * self.mass / 75.0
        for s in NAMES:
            p = PARENT[s]
            if p is None:
                continue
            bi = H.INDEX[SEGMENTS[s][0]]
            lim = LIMITS[s]
            pivot = self._world_point(r.head[bi], Rw, self.rest_T)
            Rb = Rw
            if lim[0] == "HINGE":
                axis = H.mvec(Rb, HINGE_AXIS[s])
                plane = H.mvec(Rb, r.direction(bi))
                jid = world.add_joint("HINGE", self.body[p], self.body[s], pivot, axis, plane,
                                      twist_min=math.radians(lim[1]), twist_max=math.radians(lim[2]),
                                      friction_torque=friction)
            else:
                twist = H.mvec(Rb, r.direction(bi))
                plane = H.mvec(Rb, (1.0, 0.0, 0.0))
                jid = world.add_joint("SWING_TWIST", self.body[p], self.body[s], pivot, twist, plane,
                                      normal_half_cone=math.radians(lim[1]), plane_half_cone=math.radians(lim[2]),
                                      twist_min=math.radians(lim[3]), twist_max=math.radians(lim[4]),
                                      friction_torque=friction)
            self.joint[s] = jid
        for s, (pos, quat) in self._targets(scene, f0).items():
            world.teleport(self.body[s], pos, quat)
        for s in NAMES:
            world.watch_contacts(self.body[s])
        if self.mode == "Start":
            self.activate(world, f0)

    # -- poses ---------------------------------------------------------------------------------
    def _world_point(self, p, R, T):
        s = self.scale
        q = H.mvec(R, (p[0] * s, p[1] * s, p[2] * s))
        return (q[0] + T[0], q[1] + T[1], q[2] + T[2])

    def _targets(self, scene, frame):
        """{segment: (world position, world quaternion)} of the animation at a frame."""
        R, t = H.bone_transforms(self.obj, frame)
        Ro, To, _ = _obj_frame(self.obj, frame)
        out = {}
        for s in NAMES:
            bi = H.INDEX[SEGMENTS[s][0]]
            o = self.origin[s]
            p = H._add(H.mvec(R[bi], o), t[bi])
            out[s] = (self._world_point(p, Ro, To), H.matrix_quat(H.mmul(Ro, R[bi])))
        return out

    def follow(self, world, scene, frame, dt):
        """Kinematic: move toward the animation at `frame` over the next dt."""
        for s, (pos, quat) in self._targets(scene, frame).items():
            world.move_kinematic(self.body[s], pos, quat, dt)

    def drive(self, world, scene, frame):
        """Active with stiffness: motors toward the animation's joint rotations at `frame`."""
        if self.stiffness <= 0:
            return
        R, _ = H.bone_transforms(self.obj, frame)
        freq = 2.0 + 8.0 * self.stiffness
        torque = self.stiffness * 400.0 * self.mass / 75.0
        for s, j in self.joint.items():
            p = PARENT[s]
            Ra, Rb = R[H.INDEX[SEGMENTS[p][0]]], R[H.INDEX[SEGMENTS[s][0]]]
            world.set_joint_motor(j, H.matrix_quat(H.mmul(H.transpose(Ra), Rb)), freq, 0.6 + self.damping,
                                  torque)

    def activate(self, world, frame):
        if self.active:
            return
        self.active = True
        self.active_from = frame
        for s in NAMES:
            b = self.body[s]
            world.set_motion(b, "DYNAMIC")
            if not self.blend:
                world.set_velocity(b, (0.0, 0.0, 0.0), (0.0, 0.0, 0.0))

    def check(self, world, frame):
        """Activate by frame or by what touched the bodies (Impact)."""
        if self.active:
            return
        if self.mode == "Frame" and frame >= self.frame:
            self.activate(world, frame)

    def bodies(self):
        return set(self.body.values())

    # -- the result -----------------------------------------------------------------------------
    def bone_pose(self, transforms, frame):
        """Object-space (R, t) per bone from body transforms (7 floats per body, flat) at a frame."""
        Ro, To, s = _obj_frame(self.obj, frame)
        RoT = H.transpose(Ro)
        R, t = [None] * len(H.BONES), [None] * len(H.BONES)
        for seg in NAMES:
            b = self.body[seg]
            pos, quat = transforms[7 * b:7 * b + 3], transforms[7 * b + 3:7 * b + 7]
            Rw = H.quat_matrix(quat)
            Rb = H.mmul(RoT, Rw)   # object-space rotation of the segment
            # object-space position of the segment origin
            d = (pos[0] - To[0], pos[1] - To[1], pos[2] - To[2])
            po = tuple(c / s for c in H.mvec(RoT, d))
            o = self.origin[seg]
            tb = H._sub(po, H.mvec(Rb, o))
            for bone in SEGMENTS[seg]:
                i = H.INDEX[bone]
                R[i], t[i] = Rb, tb
        return R, t


def _closest_on(a, b, p):
    ab = H._sub(b, a)
    L = H._dot(ab, ab)
    u = 0.0 if L < 1e-12 else max(0.0, min(1.0, H._dot(H._sub(p, a), ab) / L))
    return (a[0] + ab[0] * u, a[1] + ab[1] * u, a[2] + ab[2] * u)


def _chain(s):
    out = [s]
    while PARENT[out[-1]] is not None:
        out.append(PARENT[out[-1]])
    return out


def _near(a, b):
    """Parts that touch at rest and must not collide: within two joints of each other, the whole
    torso, and the upper arms against the torso."""
    ca, cb = _chain(a), _chain(b)
    common = next(x for x in ca if x in cb)
    if ca.index(common) + cb.index(common) <= 2:
        return True
    torso = {"pelvis", "spine", "chest", "head"}
    if a in torso and b in torso:
        return True
    arm = {"upper_arm.L", "upper_arm.R"}
    return (a in arm and b in torso) or (b in arm and a in torso)
