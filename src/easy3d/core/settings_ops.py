"""Operators for the settings the Properties editor shows: lights, cameras, the world (colour or an
HDRI from the bundled library) and render settings, so agents and presets can set them too."""

import json
import os

from . import events
from .operators import BOOL, NUMBER, STRING, VEC3, described, enum, operator, schema

HDRI_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "hdris"))
COLOR = described(VEC3, "RGB colour 0..1")
OBJ = described(STRING, "Object name. Omit to use the active object.")


def _object(ctx, name, kind):
    if name:
        obj = next((o for o in ctx.scene.objects if o.name == name), None)
        if obj is None:
            raise ValueError(f"No object named {name}")
    else:
        obj = ctx.scene.active
        if obj is None or obj.type != kind:
            obj = next((o for o in ctx.scene.objects if o.type == kind), None)
            if kind == "CAMERA":
                obj = getattr(ctx.scene, "camera", None) or obj
    if obj is None or obj.type != kind:
        raise ValueError(f"{getattr(obj, 'name', 'Nothing')} is not a {kind.lower()}")
    return obj


def _color(c):
    c = [float(x) for x in c][:3]
    if len(c) != 3:
        raise ValueError("A colour is [r, g, b]")
    return tuple(max(0.0, min(1.0, x)) for x in c)


# -- lights ---------------------------------------------------------------------------------------
@operator("light.set", "Light Settings",
          "Set a light: power (W; sun: irradiance W/m², ~3 bright day), color, radius (m, soft shadows of "
          "point / spot), angle (sun: its angular diameter in degrees, 0.5 = the real sun; bigger = softer shadows), spot_size / spot_blend (spot cone degrees, 0..1), "
          "size / size_y (area light m), type (Point, Sun, Spot, Area).",
          params=schema(object=OBJ, power=NUMBER, color=COLOR, radius=NUMBER, angle=NUMBER, spot_size=NUMBER,
                        spot_blend=NUMBER, size=NUMBER, size_y=NUMBER, type=enum("Point", "Sun", "Spot", "Area")))
def light_set(ctx, object=None, power=None, color=None, radius=None, angle=None, spot_size=None, spot_blend=None,
              size=None, size_y=None, type=None):
    obj = _object(ctx, object, "LIGHT")
    p = obj.props
    if type is not None:
        p["light_type"] = type
    if power is not None:
        p["power"] = max(0.0, float(power))
    if color is not None:
        p["color"] = _color(color)
    if radius is not None:
        p["radius"] = max(0.0, float(radius))
    if angle is not None:
        p["angle"] = max(0.0, min(180.0, float(angle)))
    if spot_size is not None:
        p["spot_size"] = max(1.0, min(180.0, float(spot_size)))
    if spot_blend is not None:
        p["spot_blend"] = max(0.0, min(1.0, float(spot_blend)))
    if size is not None:
        p["size"] = max(0.001, float(size))
        p.setdefault("size_y", p["size"])
    if size_y is not None:
        p["size_y"] = max(0.001, float(size_y))
    events.emit("scene")
    events.emit("redraw")
    return {"object": obj.name, **{k: (list(v) if isinstance(v, tuple) else v) for k, v in p.items()
                                   if k in ("light_type", "power", "color", "radius", "angle", "spot_size",
                                            "spot_blend", "size", "size_y")}}


# -- cameras --------------------------------------------------------------------------------------
@operator("camera.set", "Camera Settings",
          "Set a camera (default the scene camera): lens (mm; 18 wide .. 35 / 50 normal .. 85 portrait .. 200 "
          "tele), sensor (mm), clip_start / clip_end (m), dof (depth of field), fstop, focus_distance (m); "
          "active=true makes it the scene camera.",
          params=schema(object=OBJ, lens=NUMBER, sensor=NUMBER, clip_start=NUMBER, clip_end=NUMBER, dof=BOOL,
                        fstop=NUMBER, focus_distance=NUMBER, active=BOOL))
def camera_set(ctx, object=None, lens=None, sensor=None, clip_start=None, clip_end=None, dof=None, fstop=None,
               focus_distance=None, active=None):
    obj = _object(ctx, object, "CAMERA")
    p = obj.props
    for key, value, lo, hi in (("lens", lens, 1.0, 5000.0), ("sensor", sensor, 1.0, 200.0),
                               ("clip_start", clip_start, 1e-4, 1e5), ("clip_end", clip_end, 1e-3, 1e7),
                               ("fstop", fstop, 0.5, 128.0), ("focus_distance", focus_distance, 0.01, 1e5)):
        if value is not None:
            p[key] = max(lo, min(hi, float(value)))
    if dof is not None:
        p["dof"] = bool(dof)
    if active:
        ctx.scene.camera = obj
    events.emit("scene")
    events.emit("redraw")
    return {"object": obj.name, **{k: p.get(k) for k in ("lens", "sensor", "clip_start", "clip_end", "dof", "fstop",
                                                          "focus_distance")}}


# -- world ----------------------------------------------------------------------------------------
_hdris = None


def hdris():
    """The bundled HDRI library (Poly Haven, CC0): dicts with id, name, file, categories."""
    global _hdris
    if _hdris is None:
        _hdris = []
        path = os.path.join(HDRI_ROOT, "manifest.jsonl")
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("file") and os.path.isfile(os.path.join(HDRI_ROOT, e["file"])):
                        _hdris.append(e)
    return _hdris


def hdri_search(query="", limit=20):
    words = str(query).lower().split()
    out = []
    for e in hdris():
        hay = " ".join([e.get("id", ""), e.get("name", ""), *e.get("categories", []), *e.get("tags", [])]).lower()
        if all(w in hay for w in words):
            out.append(e)
            if len(out) >= limit:
                break
    return out


def hdri_path(hdri):
    """A library id (or a search) or a file path -> absolute .hdr path."""
    if os.path.isfile(str(hdri)):
        return os.path.abspath(hdri)
    e = next((e for e in hdris() if e["id"] == hdri), None) or next(iter(hdri_search(hdri, 1)), None)
    if e is None:
        raise ValueError(f"No HDRI {hdri!r} (world.hdri_search lists the library)")
    return os.path.join(HDRI_ROOT, e["file"])


@operator("world.hdri_search", "Search HDRIs",
          "Search the bundled HDRI environments (1000 Poly Haven skies, interiors, studios, night...) by words "
          "such as 'sunset', 'studio', 'indoor', 'overcast', 'night'.",
          params=schema(query=STRING, limit=described({"type": "integer"}, "most results (default 20)")),
          undo=False)
def op_hdri_search(ctx, query="", limit=20):
    return [{"id": e["id"], "name": e.get("name", e["id"]), "categories": e.get("categories", [])}
            for e in hdri_search(query, int(limit))]


@operator("world.set", "World Settings",
          "The world around the scene: a plain colour and strength, or an HDRI environment (a library id from "
          "world.hdri_search, words to search for, or a .hdr path; '' clears it) and its rotation in degrees.",
          params=schema(color=COLOR, strength=NUMBER, hdri=STRING, hdri_rotation=NUMBER))
def world_set(ctx, color=None, strength=None, hdri=None, hdri_rotation=None):
    w = ctx.scene.world
    if color is not None:
        w.color = _color(color)
    if strength is not None:
        w.strength = max(0.0, float(strength))
    if hdri is not None:
        w.hdri = hdri_path(hdri) if hdri else ""
    if hdri_rotation is not None:
        w.hdri_rotation = float(hdri_rotation) % 360.0
    events.emit("scene")
    events.emit("redraw")
    return {"color": list(w.color), "strength": w.strength, "hdri": w.hdri, "hdri_rotation": w.hdri_rotation}


# -- render settings ------------------------------------------------------------------------------
_RENDER = {   # key: (kind, low, high)
    "resolution_x": (int, 16, 16384), "resolution_y": (int, 16, 16384), "resolution_percent": (int, 1, 400),
    "samples": (int, 1, 1 << 16), "preview_samples": (int, 1, 1 << 16), "max_bounces": (int, 0, 64),
    "rt_samples": (int, 1, 1 << 16), "rt_preview_samples": (int, 1, 1 << 16), "rt_max_bounces": (int, 0, 64),
    "adaptive_threshold": (float, 0.0, 1.0), "clamp_indirect": (float, 0.0, 1e6), "exposure": (float, -20, 20),
    "motion_blur_shutter": (float, 0.0, 10.0),
    "use_adaptive": (bool,), "use_denoising": (bool,), "use_denoising_viewport": (bool,),
    "film_transparent": (bool,), "use_motion_blur": (bool,),
}


@operator("render.settings", "Render Settings",
          "Final render settings. engine: RAYTRACE (Ray Tracing, the default: fast and denoised), PATHTRACER "
          "(Path Tracing, experimental: slow, many bounces) or RASTER. Ray Tracing uses rt_samples / "
          "rt_preview_samples / rt_max_bounces; Path Tracing uses samples / preview_samples / max_bounces. "
          "Also resolution_x / resolution_y / resolution_percent, use_adaptive / adaptive_threshold, use_denoising, clamp_indirect, exposure (stops), "
          "view_transform (AgX or Standard), film_transparent, use_motion_blur / motion_blur_shutter (frames). "
          "fps: the frame rate animations and videos play and render at (1..240; 24 film, 30 or 60 smooth). "
          "quality: LOW (half the resolution) or HIGH (full), the choice users see. Returns them all.",
          params=schema(resolution_x=described({"type": "integer"}, "px"),
                        resolution_y=described({"type": "integer"}, "px"),
                        resolution_percent={"type": "integer"}, samples={"type": "integer"},
                        preview_samples={"type": "integer"}, max_bounces={"type": "integer"},
                        rt_samples={"type": "integer"}, rt_preview_samples={"type": "integer"},
                        rt_max_bounces={"type": "integer"}, engine=enum("RAYTRACE", "PATHTRACER", "RASTER"),
                        adaptive_threshold=NUMBER, clamp_indirect=NUMBER, exposure=NUMBER, motion_blur_shutter=NUMBER,
                        use_adaptive=BOOL, use_denoising=BOOL, use_denoising_viewport=BOOL, film_transparent=BOOL,
                        use_motion_blur=BOOL, view_transform=enum("AgX", "Standard"),
                        fps=described({"type": "integer", "minimum": 1, "maximum": 240}, "frames per second"),
                        quality=enum("LOW", "HIGH")))
def render_settings(ctx, view_transform=None, engine=None, fps=None, quality=None, **kw):
    r = ctx.scene.render
    if engine is not None:
        r.engine = engine
    if fps is not None:
        ctx.scene.fps = max(1, min(240, int(fps)))
        events.emit("frame", ctx.scene.frame_current)
    if quality is not None:
        kw["resolution_percent"] = QUALITY[str(quality).upper()]
    for key, value in kw.items():
        if value is None or key not in _RENDER:
            continue
        spec = _RENDER[key]
        setattr(r, key, bool(value) if spec[0] is bool else max(spec[1], min(spec[2], spec[0](value))))
    if view_transform is not None:
        r.view_transform = view_transform
    events.emit("scene")
    events.emit("redraw")
    out = {k: getattr(r, k) for k in ("engine", *_RENDER, "view_transform")}
    out.update(fps=ctx.scene.fps, quality=quality_of(r),
               output_size=[max(4, r.resolution_x * r.resolution_percent // 100),
                            max(4, r.resolution_y * r.resolution_percent // 100)])
    return out


QUALITY = {"LOW": 50, "HIGH": 100}


def quality_of(r):
    """LOW or HIGH: the resolution choice users see (half or full size)."""
    return "HIGH" if r.resolution_percent >= 100 else "LOW"
