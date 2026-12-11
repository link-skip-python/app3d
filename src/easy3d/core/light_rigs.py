"""Light rigs placed around a subject, from where the camera looks.

``rig(scene, subjects, style)`` puts the lights a photographer would: for THREE_POINT a key light 45
degrees to one side of the camera and above, a soft fill on the other side, and a rim light behind.
Positions follow the camera (so "key from the left" means the left of the picture), distances
follow the subject's size, and power follows distance (inverse square), so a rig on a mug and on a
person look alike. A new rig replaces the previous one (lights tagged ``props["light_rig"]``).
"""

import math

from .mathutils import Vec3

EXPOSURE = 0.3      # tuned on renders: a mid-grey face a little under white with the key alone

# style -> description, world (color, strength) or None, lights:
#   (name, kind, yaw deg from the camera direction (+ = picture's right), elevation deg, distance x size,
#    power at 1 m for a 1 m subject (W), settings)
STYLES = {
    "THREE_POINT": ("Key, fill and rim: the classic studio set-up", ((0.02, 0.02, 0.025), 1.0), (
        ("Key", "LIGHT_AREA", -45, 35, 2.2, 260, dict(size=0.8)),
        ("Fill", "LIGHT_AREA", 50, 15, 2.6, 80, dict(size=1.4, color=[0.8, 0.88, 1.0])),
        ("Rim", "LIGHT_SPOT", 160, 40, 2.4, 420, dict(spot_size=40)))),
    "TWO_POINT": ("A key light and a soft fill: simple and flattering", ((0.03, 0.03, 0.035), 1.0), (
        ("Key", "LIGHT_AREA", -40, 30, 2.2, 260, dict(size=1.0)),
        ("Fill", "LIGHT_AREA", 45, 10, 2.4, 90, dict(size=1.6)))),
    "REMBRANDT": ("One high key at 45 degrees: a triangle of light on the far cheek", ((0, 0, 0), 0.0), (
        ("Key", "LIGHT_AREA", -45, 45, 2.0, 300, dict(size=0.6, color=[1.0, 0.85, 0.7])),
        ("Bounce", "LIGHT_AREA", 70, 0, 2.6, 25, dict(size=1.5)))),
    "BUTTERFLY": ("A key high in front: glamour, a small shadow under the nose", ((0.02, 0.02, 0.02), 1.0), (
        ("Key", "LIGHT_AREA", 0, 50, 2.0, 280, dict(size=0.8)),
        ("Under Fill", "LIGHT_AREA", 0, -25, 1.8, 50, dict(size=1.2)))),
    "SPLIT": ("Light from one side only: half in shadow, moody", ((0, 0, 0), 0.0), (
        ("Side", "LIGHT_AREA", -90, 5, 2.0, 450, dict(size=0.6)),)),
    "RIM": ("Only light from behind: a dark shape with bright edges", ((0, 0, 0), 0.0), (
        ("Rim Left", "LIGHT_SPOT", -150, 30, 2.2, 1000, dict(spot_size=35)),
        ("Rim Right", "LIGHT_SPOT", 150, 30, 2.2, 1000, dict(spot_size=35)))),
    "SOFT": ("One big soft light from above the camera: even, gentle, products", ((0.5, 0.5, 0.5), 0.4), (
        ("Softbox", "LIGHT_AREA", 0, 60, 2.2, 320, dict(size=2.0)),)),
    "HORROR": ("A light from below: unnatural shadows going up the face", ((0, 0, 0), 0.0), (
        ("Under", "LIGHT_SPOT", -10, -35, 1.6, 500, dict(spot_size=50, color=[0.85, 0.95, 1.0])),)),
    "NEON": ("Pink from one side, blue from the other", ((0.01, 0.0, 0.02), 1.0), (
        ("Neon Pink", "LIGHT_AREA", -80, 10, 2.0, 220, dict(size=1.0, color=[1.0, 0.15, 0.6])),
        ("Neon Blue", "LIGHT_AREA", 80, 10, 2.0, 220, dict(size=1.0, color=[0.15, 0.4, 1.0])))),
}


def _find(scene, name):
    o = next((o for o in scene.objects if o.name == name), None)
    if o is None:
        raise ValueError(f"No object named {name!r}")
    return o


def clear(scene):
    """Remove the lights (and aim target) a previous rig made. Returns their names."""
    gone = [o for o in scene.objects if o.props.get("light_rig")]
    for o in gone:
        scene.unlink(o)
    return [o.name for o in gone]


def rig(scene, subjects, style="THREE_POINT", side=1.0, strength=1.0, world=True):
    """Light `subjects` in `style`. side=-1 puts the key on the picture's other side."""
    from . import operators
    from ..render.pathtracer import scene_camera
    from .shots import _box
    style = str(style).upper()
    if style not in STYLES:
        raise ValueError(f"Unknown light rig {style!r}: {', '.join(STYLES)}")
    if isinstance(subjects, str):
        subjects = [subjects]
    objs = [_find(scene, n) for n in subjects or ()]
    if not objs:
        raise ValueError("Give the subject: one or more object names")
    lo, hi = _box(objs)
    centre = tuple((lo[i] + hi[i]) / 2 for i in range(3))
    size = max(0.1, max(hi[i] - lo[i] for i in range(3)))
    if len(objs) == 1 and objs[0].type == "HUMAN":
        centre = (centre[0], centre[1], lo[2] + (hi[2] - lo[2]) * 0.82)   # light the face, not the belly
        size = max(0.6, (hi[2] - lo[2]) * 0.55)
    cam = scene_camera(scene)
    if cam is not None:
        to_cam = (cam.location.x - centre[0], cam.location.y - centre[1])
    else:                                   # no camera: from the subject's front
        d = objs[0].matrix_world().transform_dir((0.0, -1.0, 0.0))
        to_cam = (d.x, d.y)
    n = math.hypot(*to_cam) or 1.0
    base = math.atan2(to_cam[1] / n, to_cam[0] / n)

    removed = clear(scene)
    from .scene import Object
    target = Object("Light Target", "EMPTY")
    target.location = Vec3(*centre)
    target.props["light_rig"] = True
    scene.link(target, select=False)

    desc, wset, lights = STYLES[style]
    made = []
    for name, kind, yaw, elev, dist, power, settings in lights:
        # +yaw = the picture's right: seen from above, counter-clockwise from the subject-to-camera line
        a = base + math.radians(yaw) * (1 if side >= 0 else -1)
        e = math.radians(elev)
        r = dist * size
        loc = [centre[0] + math.cos(a) * math.cos(e) * r, centre[1] + math.sin(a) * math.cos(e) * r,
               max(0.05, centre[2] + math.sin(e) * r)]
        obj = operators.call("object.add", raise_errors=True, kind=kind, name=f"{name} Light", location=loc)
        obj.props["light_rig"] = True
        kw = dict(settings)
        if "size" in kw:
            kw["size"] = round(kw["size"] * size, 3)
        real = math.dist(loc, centre)
        kw["power"] = round(EXPOSURE * power * strength * (real ** 2) / max(0.25, size), 1)
        operators.call("light.set", raise_errors=True, object=obj.name, **kw)
        operators.call("camera.track_to", raise_errors=True, object=obj.name, target=target.name)
        made.append(obj.name)
    if world and wset is not None:
        color, s = wset
        operators.call("world.set", raise_errors=True, color=list(color), strength=s)
    return {"style": style, "description": desc, "lights": made, "target": target.name,
            "replaced": [n for n in removed if n != "Light Target"]}
