"""Preview pictures of presets: each preset is applied to a small standard scene (a ring and a ball on a
floor, lit, seen by a camera) and path traced. Runs as its own process so it never touches the
app's scene or undo history:

    python -m easy3d.presets.thumbnails [--size 160] [--samples 24] [ids...]

Pictures go to the thumbnail cache (``cache_dir()``) as <id>.png; ones already there are skipped.
Presets that do not change the picture (sounds, render settings, titles) get none: the Asset
Browser shows them as text cards.
"""

from __future__ import annotations

import argparse
import os
import sys

# categories whose presets change what a picture shows
VISUAL = ("Materials", "Lighting", "World", "Camera", "Modeling", "Physics", "VFX", "Humans", "Scenes")
VERSION = 1   # bump to re-render every thumbnail


def cache_dir():
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    return os.path.join(base, "Easy3D", "thumbnails", f"presets-v{VERSION}")


def path_for(pid):
    return os.path.join(cache_dir(), f"{pid}.png")


def wanted(p):
    """Presets whose effect a picture shows: they build something, dress the active object, light,
    surround or film the scene."""
    if p.get("category") not in VISUAL:
        return False
    if p.get("category") in ("Materials", "Lighting", "World", "Camera") or "object" in p.get("needs", []):
        return True
    return any(s["op"] in ("object.add", "preset.apply") for s in p.get("steps", []))


def _stage(ctx, p):
    """The standard scene for a preset's picture."""
    from ..core import operators
    from ..core.startup import load_startup_scene

    def call(op, **kw):
        return operators.call(op, raise_errors=True, **kw)

    load_startup_scene(ctx)
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    cat = p.get("category")
    def adds_ground(steps):
        for st in steps:
            if st["op"] == "object.add" and st["args"].get("kind") == "PLANE":
                return True
            if st["op"] == "preset.apply":
                from .. import presets
                if adds_ground(presets.get(st["args"]["preset"])["steps"]):
                    return True
        return False
    if not adds_ground(p["steps"]):
        call("object.add", kind="PLANE", name="Floor")
        call("object.transform_set", name="Floor", scale=[20, 20, 1])
        call("material.new", object="Floor", name="Floor", base_color=[0.5, 0.5, 0.5])
        call("material.set_surface", object="Floor", roughness=0.8)
    subject = None
    if "object" in p.get("needs", []) or cat in ("Lighting", "World", "Camera"):
        if cat == "Materials":
            subject = call("object.add", kind="UV_SPHERE", name="Subject", location=[0, 0, 1])
            call("object.shade_smooth")
        else:   # a ring leaning on a ball: curves and a hole show light and shadow well
            call("object.add", kind="UV_SPHERE", name="Ball", location=[0.55, 0.3, 0.45])
            call("object.transform_set", name="Ball", scale=[0.45, 0.45, 0.45])
            call("object.shade_smooth")
            subject = call("object.add", kind="TORUS", name="Subject", location=[-0.25, 0, 0.95])
            call("object.transform_set", name="Subject", rotation=[70, 0, 20])
            call("object.shade_smooth")
    if cat not in ("Lighting", "World"):
        call("world.set", color=[0.55, 0.6, 0.7], strength=0.6)
        call("object.add", kind="LIGHT_AREA", name="Key", location=[3, -3, 4])
        call("light.set", object="Key", power=700, size=2.0)
        call("object.add", kind="EMPTY", name="Key Target", location=[0, 0, 0.8])
        call("camera.track_to", object="Key", target="Key Target")
    # framed on the subject; presets that build things are framed on what they built (_frame)
    call("object.add", kind="CAMERA", name="Thumb Camera", location=[0, -4.2, 1.6])
    call("object.add", kind="EMPTY", name="Thumb Target", location=[0, 0, 1.0])
    call("camera.track_to", object="Thumb Camera", target="Thumb Target")
    call("camera.set", object="Thumb Camera", active=True, lens=50)
    if subject is not None:
        ctx.scene.active = subject
        ctx.scene.selected = [subject]


STAGE = ("Floor", "Subject", "Ball", "Key", "Key Target", "Thumb Camera", "Thumb Target")


def _bounds(objs):
    """World bounds of what a preset built (meshes by their vertices, people as 1.8 m boxes), leaving
    out ground planes; None when there is nothing to frame."""
    lo, hi = [1e18] * 3, [-1e18] * 3

    def grow(p):
        for i in range(3):
            lo[i], hi[i] = min(lo[i], p[i]), max(hi[i], p[i])
    for o in objs:
        if not o.visible:
            continue
        if o.type == "MESH" and getattr(o.data, "verts", None):
            m = o.matrix_world()
            pts = [m.transform3(v) for v in o.data.verts]
            xs, ys = [q.x for q in pts], [q.y for q in pts]
            if max(xs) - min(xs) > 15 or max(ys) - min(ys) > 15:
                continue   # the ground
            for q in pts:
                grow((q.x, q.y, q.z))
        elif o.type == "HUMAN":
            x, y, z = o.location.x, o.location.y, o.location.z
            grow((x - 0.4, y - 0.4, z))
            grow((x + 0.4, y + 0.4, z + 1.8))
    return None if hi[0] < lo[0] else (lo, hi)


def _frame(ctx, objs, lens=50.0):
    import math
    from ..core.mathutils import Vec3
    b = _bounds(objs)
    if b is None:
        return
    lo, hi = b
    c = [(lo[i] + hi[i]) / 2 for i in range(3)]
    r = max(0.3, 0.5 * math.dist(lo, hi))
    half = math.atan(18.0 / lens)
    d = r / math.sin(half) * 1.02
    v = (0.0, -1.0, 0.42)
    n = math.sqrt(sum(x * x for x in v))
    cam = next(o for o in ctx.scene.objects if o.name == "Thumb Camera")
    tgt = next(o for o in ctx.scene.objects if o.name == "Thumb Target")
    cam.location = Vec3(*(c[i] + v[i] / n * d for i in range(3)))
    tgt.location = Vec3(*c)
    cam.props["lens"] = lens
    cam.props["clip_end"] = max(1000.0, d * 4)


def render_one(ctx, p, size=160, samples=24):
    from ..core import operators
    from ..render.ops import _render
    from ..render import output
    _stage(ctx, p)
    before = {o.name for o in ctx.scene.objects}
    operators.call("preset.apply", raise_errors=True, preset=p["id"])
    cam = getattr(ctx.scene, "camera", None)
    if p.get("category") != "Camera" or cam is None or cam not in ctx.scene.objects:
        ctx.scene.camera = next(o for o in ctx.scene.objects if o.name == "Thumb Camera")
        built = [o for o in ctx.scene.objects if o.name not in before]
        if p.get("category") in ("Modeling", "Physics", "VFX", "Humans", "Scenes") and built:
            _frame(ctx, built)
    # simulations show best a little way in (smoke has risen, things have fallen)
    frame = ctx.scene.frame_start + (30 if p.get("category") in ("VFX", "Physics") else 0)
    operators.call("scene.frame_set", raise_errors=True, frame=frame)
    result, _engine, _w, _h = _render(ctx.scene, size, size, samples, True)
    os.makedirs(cache_dir(), exist_ok=True)
    tmp = path_for(p["id"]) + ".part.png"
    output.save(result, tmp, "PNG")
    os.replace(tmp, path_for(p["id"]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("ids", nargs="*")
    ap.add_argument("--size", type=int, default=160)
    ap.add_argument("--samples", type=int, default=24)
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args(argv)
    from .. import presets
    from ..core import ops_builtin  # noqa: F401,E501  pylint: disable=unused-import
    assert ops_builtin   # registers the operators
    from ..core.context import ctx
    from ..render import pathtracer
    if not pathtracer.available():
        print("no path tracer: nothing to do", flush=True)
        return 0
    todo = [presets.get(i) for i in a.ids] if a.ids else [p for p in presets.all_presets() if wanted(p)]
    done = 0
    for p in todo:
        if not a.force and os.path.isfile(path_for(p["id"])):
            continue
        if presets.missing(p):
            continue
        try:
            render_one(ctx, p, a.size, a.samples)
            done += 1
            print(f"thumb {p['id']}", flush=True)
        except Exception as e:   # one bad preset must not stop the rest
            print(f"fail {p['id']}: {type(e).__name__}: {e}", flush=True)
    print(f"done {done}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
