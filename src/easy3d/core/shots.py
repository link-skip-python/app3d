"""Shots: place a camera by what it should show, not by coordinates.

``frame(scene, subjects, shot, angle)`` puts the camera where a film crew would: a WIDE shot shows
the whole subject with room around it, a MEDIUM shot of a person cuts at the waist, a CLOSE_UP
shows head and shoulders. ``angle`` says where from (FRONT, THREE_QUARTER, SIDE, BACK, HIGH, LOW,
TOP, OVER_SHOULDER behind another person). The distance comes from the camera's lens and the
render's aspect, so the framing is right in the final picture.

Humans and objects face -Y in their own axes (core/humanoid.py), which is "the front" here.
"""

import math

from . import humanoid as H
from .mathutils import Vec3

# shot -> (fraction of the frame height the framed part fills, part of a human)
SHOTS = {
    "EXTREME_WIDE": "the subject small in a big space",
    "WIDE": "the whole subject with room around it",
    "FULL": "the whole subject, filling the frame",
    "MEDIUM": "a person from the waist up (an object: most of it)",
    "MEDIUM_CLOSE": "a person from the chest up",
    "CLOSE_UP": "a person's head and shoulders (an object: a detail)",
    "EXTREME_CLOSE_UP": "a person's face (eyes and mouth)",
}
FILL = {"EXTREME_WIDE": 0.16, "WIDE": 0.42, "FULL": 0.86, "MEDIUM": 0.9, "MEDIUM_CLOSE": 0.9, "CLOSE_UP": 0.9,
        "EXTREME_CLOSE_UP": 0.95}
OBJECT_FILL = {"MEDIUM": 1.15, "MEDIUM_CLOSE": 1.5, "CLOSE_UP": 2.0, "EXTREME_CLOSE_UP": 3.0}

# angle -> (degrees round from the subject's front, towards its right; elevation degrees)
ANGLES = {
    "FRONT": (0.0, 4.0),
    "THREE_QUARTER": (35.0, 6.0),
    "SIDE": (90.0, 3.0),
    "BACK": (180.0, 6.0),
    "HIGH": (20.0, 35.0),
    "LOW": (20.0, -18.0),
    "TOP": (0.0, 88.0),
    "OVER_SHOULDER": (0.0, 0.0),
}


def _find(scene, name):
    o = next((o for o in scene.objects if o.name == name), None)
    if o is None:
        raise ValueError(f"No object named {name!r}")
    return o


def _box(objs):
    from .scene_check import Shape
    lo, hi = [1e18] * 3, [-1e18] * 3
    for o in objs:
        s = Shape(o)
        if not s.lo:
            p = tuple(o.location)
            s.lo = s.hi = p
        for i in range(3):
            lo[i] = min(lo[i], s.lo[i])
            hi[i] = max(hi[i], s.hi[i])
    return lo, hi


def _front(obj):
    """The subject's front direction (world, flat)."""
    d = obj.matrix_world().transform_dir((0.0, -1.0, 0.0))
    n = math.hypot(d.x, d.y)
    return (d.x / n, d.y / n) if n > 1e-6 else (0.0, -1.0)


def _human_region(obj, shot):
    """(points that must be in the frame) for a human shot."""
    from . import posing
    from .scene_check import Shape
    r = H.rig_of(obj)
    k = r.k * (obj.scale.z or 1.0)
    head_top = posing.joint_world(obj, "head", True)
    head_top = (head_top[0], head_top[1], head_top[2] + 0.03 * k)
    j = lambda b, end=False: posing.joint_world(obj, b, end)   # noqa: E731
    sh_l, sh_r = j("upper_arm.L"), j("upper_arm.R")
    if shot in ("EXTREME_WIDE", "WIDE", "FULL"):
        s = Shape(obj)
        return [tuple(s.lo), tuple(s.hi), (s.lo[0], s.hi[1], s.lo[2]), (s.hi[0], s.lo[1], s.hi[2])]
    neck = j("neck")
    h0, h1 = j("head"), j("head", True)
    hc = tuple(h0[i] + (h1[i] - h0[i]) * 0.5 for i in range(3))
    if shot == "EXTREME_CLOSE_UP":
        # the face: eyes to mouth, across the cheeks, and its front surface (nearest the camera)
        fx, fy = _front(obj)
        w = 0.075 * k
        eyes = (hc[0], hc[1], hc[2] + 0.015 * k)
        return [(eyes[0] - w * fy, eyes[1] + w * fx, eyes[2]), (eyes[0] + w * fy, eyes[1] - w * fx, eyes[2]),
                (eyes[0], eyes[1], eyes[2] + 0.055 * k), (eyes[0], eyes[1], eyes[2] - 0.085 * k),
                (hc[0] + fx * 0.1 * k, hc[1] + fy * 0.1 * k, hc[2])]
    r = 0.11 * k      # the head is a ball round its middle: all of it must fit, not just its axis
    ball = [(hc[0] + dx * r, hc[1] + dy * r, hc[2] + dz * r)
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1))]
    cut = {"MEDIUM": j("pelvis"), "MEDIUM_CLOSE": j("chest"), "CLOSE_UP": tuple(
        neck[i] + (j("chest")[i] - neck[i]) * 0.55 for i in range(3))}[shot]
    pts = [head_top, cut, sh_l, sh_r] + ball
    if shot == "MEDIUM":
        pts += [j("hand.L"), j("hand.R")] if _hands_up(obj, cut) else []
    return pts


def _hands_up(obj, cut):
    from . import posing
    return any(posing.joint_world(obj, b)[2] > cut[2] for b in ("hand.L", "hand.R"))


def _fov(cam, scene):
    r = scene.render
    w = max(1, int(getattr(r, "resolution_x", 1920)))
    h = max(1, int(getattr(r, "resolution_y", 1080)))
    lens = max(1.0, float(cam.props.get("lens", 50.0)))
    sensor = max(1.0, float(cam.props.get("sensor", 36.0)))
    aspect = w / h
    half = math.atan(sensor / 2.0 / lens)
    if aspect >= 1:
        hx, hy = half, math.atan(math.tan(half) / aspect)
    else:
        hy, hx = half, math.atan(math.tan(half) * aspect)
    return hx, hy


def _camera(scene, name=None):
    from .scene import Object
    if name:
        cam = _find(scene, name)
        if cam.type != "CAMERA":
            raise ValueError(f"{name} is not a camera")
        return cam, False
    from ..render.pathtracer import scene_camera
    cam = scene_camera(scene)
    if cam is not None:
        return cam, False
    cam = Object("Camera", "CAMERA")
    cam.props.update(lens=50.0, sensor=36.0)
    scene.link(cam, select=False)
    scene.camera = cam
    return cam, True


def frame(scene, subjects, shot="MEDIUM", angle="THREE_QUARTER", camera=None, over=None, lens=None,
          side=1.0, avoid=True):
    """Place and aim the camera. Returns a description (camera, location, rotation, distance)."""
    from .camera_tools import aim
    shot = str(shot).upper()
    angle = str(angle).upper()
    if shot not in SHOTS:
        raise ValueError(f"Unknown shot {shot!r}: {', '.join(SHOTS)}")
    if angle not in ANGLES:
        raise ValueError(f"Unknown angle {angle!r}: {', '.join(ANGLES)}")
    if isinstance(subjects, str):
        subjects = [subjects]
    objs = [_find(scene, n) for n in subjects or ()]
    if not objs:
        raise ValueError("Give the subject: one or more object names")
    if angle == "OVER_SHOULDER" and not over:
        raise ValueError("OVER_SHOULDER needs over: the person the camera looks over")
    cam, made = _camera(scene, camera)
    if lens is not None:
        cam.props["lens"] = max(1.0, min(5000.0, float(lens)))
    hx, hy = _fov(cam, scene)

    one_human = len(objs) == 1 and objs[0].type == "HUMAN"
    if one_human:
        pts = _human_region(objs[0], shot)
        fill = FILL[shot]
    else:
        lo, hi = _box(objs)
        pts = [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
        fill = FILL.get(shot, 0.86) if shot in ("EXTREME_WIDE", "WIDE", "FULL") else 0.86 * OBJECT_FILL[shot]
    centre = tuple(sum(p[i] for p in pts) / len(pts) for i in range(3))
    if one_human and shot in ("MEDIUM", "MEDIUM_CLOSE", "CLOSE_UP"):
        # headroom: the eyes sit about a third down the frame
        top = max(p[2] for p in pts)
        centre = (centre[0], centre[1], centre[2] + (top - centre[2]) * 0.08)

    main = objs[0]
    fx, fy = _front(main)
    yaw, elev = ANGLES[angle]
    if angle == "OVER_SHOULDER":
        return _over_shoulder(scene, cam, _find(scene, over), main, pts, centre, hx, hy, fill, made, shot, side)
    # turn the front direction towards the subject's right (clockwise seen from above; side=-1: its left)
    blockers = _blockers(scene, objs + [cam])
    first = None
    for turn in ((0.0, 25.0, -25.0, 50.0, -50.0) if avoid else (0.0,)):
        a = -math.radians(yaw * (1 if side >= 0 else -1) + turn)
        dx = fx * math.cos(a) - fy * math.sin(a)
        dy = fx * math.sin(a) + fy * math.cos(a)
        e = math.radians(elev)
        view = (dx * math.cos(e), dy * math.cos(e), math.sin(e))    # from the subject towards the camera
        dist = _distance(pts, centre, view, hx, hy, fill)
        eye = tuple(centre[i] + view[i] * dist for i in range(3))
        if eye[2] < 0.15:                    # never under the floor
            eye = (eye[0], eye[1], 0.15)
        hit = _blocked(blockers, eye, pts + [centre])
        if first is None:
            first = (eye, dist, hit, turn)
        if not hit:
            first = (eye, dist, hit, turn)
            break
    eye, dist, hit, turn = first
    out = _place(scene, cam, eye, centre, made, shot, angle, dist, aim)
    if turn:
        out["moved_round_deg"] = turn
        out["note"] = f"Moved {abs(turn):.0f} degrees round the subject for a clear view"
    if hit:
        out["blocked_by"] = sorted(hit)
        out["note"] = f"{', '.join(sorted(hit))} stands between the camera and the subject: move it, or pick another angle"
    return out


def _blockers(scene, skip):
    from .scene_check import SKIP_TYPES, Shape
    out = []
    for o in scene.objects:
        if o in skip or o.type in SKIP_TYPES or o.props.get("ground") or not getattr(o, "visible", True):
            continue
        sh = Shape(o)
        if sh.lo:
            out.append(sh)
    return out


def _blocked(shapes, eye, pts):
    """Names of the shapes that hide more than a third of the points from the eye."""
    hit = set()
    for sh in shapes:
        n = 0
        for p in pts:
            lo = [min(eye[i], p[i]) for i in range(3)]
            hi = [max(eye[i], p[i]) for i in range(3)]
            if any(hi[i] < sh.lo[i] or lo[i] > sh.hi[i] for i in range(3)):
                continue
            if any(_segment_hits(eye, p, t) for t in sh.tris):
                n += 1
        if n * 3 > len(pts):
            hit.add(sh.obj.name)
    return hit


def _segment_hits(a, b, tri, eps=1e-9):
    """Does the segment a-b cross the triangle (Moller-Trumbore)?"""
    p0, p1, p2 = tri
    d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    e1 = (p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2])
    e2 = (p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2])
    h = _cross(d, e2)
    det = e1[0] * h[0] + e1[1] * h[1] + e1[2] * h[2]
    if abs(det) < eps:
        return False
    f = 1.0 / det
    s = (a[0] - p0[0], a[1] - p0[1], a[2] - p0[2])
    u = f * (s[0] * h[0] + s[1] * h[1] + s[2] * h[2])
    if u < 0.0 or u > 1.0:
        return False
    q = _cross(s, e1)
    v = f * (d[0] * q[0] + d[1] * q[1] + d[2] * q[2])
    if v < 0.0 or u + v > 1.0:
        return False
    t = f * (e2[0] * q[0] + e2[1] * q[1] + e2[2] * q[2])
    return 0.0 < t < 1.0


def _distance(pts, centre, view, hx, hy, fill):
    """How far back the camera goes (along `view`) so the points fill `fill` of the frame."""
    fwd = (-view[0], -view[1], -view[2])
    up0 = (0.0, 0.0, 1.0) if abs(view[2]) < 0.95 else (0.0, 1.0, 0.0)
    right = _norm(_cross(fwd, up0))
    up = _cross(right, fwd)
    need = 0.0
    for p in pts:
        d = [p[i] - centre[i] for i in range(3)]
        x = abs(sum(d[i] * right[i] for i in range(3)))
        y = abs(sum(d[i] * up[i] for i in range(3)))
        z = sum(d[i] * fwd[i] for i in range(3))     # nearer the camera: needs more room
        need = max(need, x / (math.tan(hx) * fill) - z, y / (math.tan(hy) * fill) - z)
    return max(0.3, need)


def _over_shoulder(scene, cam, over, main, pts, centre, hx, hy, fill, made, shot, side):
    from . import posing
    from .camera_tools import aim
    if over.type != "HUMAN":
        raise ValueError(f"{over.name} is not a person (OVER_SHOULDER looks over a human's shoulder)")
    s = posing.joint_world(over, "upper_arm.R" if side >= 0 else "upper_arm.L")
    head = posing.joint_world(main, "head", True)
    look = centre if shot not in ("WIDE", "EXTREME_WIDE", "FULL") else head
    d = [look[i] - s[i] for i in range(3)]
    n = math.sqrt(sum(c * c for c in d)) or 1.0
    d = [c / n for c in d]
    k = H.rig_of(over).k
    eye = (s[0] - d[0] * 0.55 * k, s[1] - d[1] * 0.55 * k, s[2] + 0.12 * k)
    # sideways out past the shoulder a little
    side_v = _norm(_cross((d[0], d[1], 0.0), (0, 0, 1)))
    eye = tuple(eye[i] + side_v[i] * 0.12 * k * (1 if side >= 0 else -1) for i in range(3))
    dist = math.dist(eye, look)
    return _place(scene, cam, eye, look, made, shot, "OVER_SHOULDER", dist, aim)


def _place(scene, cam, eye, target, made, shot, angle, dist, aim):
    from . import events
    cam.props.pop("track_to", None)
    cam.location = Vec3(*eye)
    cam.rotation = Vec3(*aim(eye, target, 0.0, "CAMERA"))
    if cam.props.get("dof"):
        cam.props["focus_distance"] = round(max(0.05, dist), 4)
    events.emit("transform")
    return {"camera": cam.name, "created": made, "shot": shot, "angle": angle,
            "location": [round(c, 3) for c in eye], "rotation": [round(c, 2) for c in cam.rotation],
            "looking_at": [round(c, 3) for c in target], "distance_m": round(dist, 3),
            "lens": cam.props.get("lens", 50.0)}


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(a):
    n = math.sqrt(sum(c * c for c in a)) or 1.0
    return tuple(c / n for c in a)
