"""Render operators for agents and scripts (F12 itself lives in the main window)."""

import math
import os
import re
import time

from ..core import log
from ..core.mathutils import Mat4, Vec3
from ..core.operators import INTEGER, STRING, described, enum, operator, schema
from . import output, pathtracer
from .engine import get_engine

BOOLEAN = {"type": "boolean"}


def _render(scene, width=None, height=None, samples=None, denoise=None):
    """Render the scene's current frame from its camera: (RenderResult, engine, width, height)."""
    r = scene.render
    w = int(width or max(4, r.resolution_x * r.resolution_percent // 100))
    h = int(height or max(4, r.resolution_y * r.resolution_percent // 100))
    cam = pathtracer.scene_camera(scene)
    if cam is not None:
        view, proj, aperture, focus = pathtracer.camera_view(cam, w, h)
    else:   # Blender's default camera spot, looking at the origin
        view = Mat4.look_at(Vec3(7.4, -6.5, 5.3), Vec3(0, 0, 0), Vec3(0, 0, 1))
        half = math.atan(18.0 / 50.0)   # 50 mm lens, 36 mm sensor across the larger side
        fov_y = 2 * (math.atan(math.tan(half) * h / w) if w >= h else half)
        proj = Mat4.perspective(math.degrees(fov_y), w / h, 0.1, 1000.0)
        aperture, focus = 0.0, 10.0
    engine = get_engine(r.engine)
    if engine is None or not getattr(engine, "available", lambda: True)():
        engine = get_engine("RASTER")
    saved = (r.samples, getattr(r, "use_denoising", True))
    try:
        if samples is not None:
            r.samples = max(1, int(samples))
        if denoise is not None:
            r.use_denoising = bool(denoise)
        if engine.idname == "PATHTRACER":
            result = engine.render(scene, view, proj, w, h, aperture, focus)
        else:
            result = engine.render(scene, view, proj, w, h)
    finally:
        r.samples, r.use_denoising = saved
    if result is None:
        raise RuntimeError("the render engine produced no image")
    return result, engine, w, h


@operator("render.write", "Render to File",
          "Render the scene from its camera (or a default view) and save it. PNG / JPEG / TIFF are what the "
          "render window shows; OpenEXR keeps linear floats plus the Noisy, Albedo and Normal passes. "
          "Uses the scene's render settings unless overridden. Will not replace an existing file unless "
          "overwrite is true.",
          params=schema(filepath=described(STRING, "Output file or folder; default: render.output_path"),
                        file_format=enum(*output.FORMATS),
                        samples=described(INTEGER, "Path tracer samples (default: render.samples)"),
                        width=INTEGER, height=INTEGER,
                        denoise=described(BOOLEAN, "Open Image Denoise (default: render.use_denoising)"),
                        overwrite=BOOLEAN),
          undo=False)
def render_write(ctx, filepath=None, file_format=None, samples=None, width=None, height=None, denoise=None,
                 overwrite=False):
    scene = ctx.scene
    r = scene.render
    file_format = file_format or (output.format_for(filepath, r.file_format) if filepath else r.file_format)
    if file_format not in output.FORMATS:
        file_format = "PNG"
    path = output.resolve_path(filepath or r.output_path, getattr(ctx, "filepath", None), "render", file_format)
    if os.path.exists(path) and not overwrite:
        raise ValueError(f"{path} exists; pass overwrite=true to replace it")
    result, engine, w, h = _render(scene, width, height, samples, denoise)
    output.save(result, path, file_format)
    log.info(f"render.write: {w}x{h} {engine.label} -> {path}")
    return {"filepath": path, "width": w, "height": h, "engine": engine.label, "info": result.message}


def frame_path(path, frame):
    """Output file for one frame: '#' runs become the zero-padded frame, a folder gets '0001.png',
    otherwise the number goes before the extension."""
    folder, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    if "#" in stem:
        run = max(len(m) for m in re.findall("#+", stem))
        return os.path.join(folder, stem.replace("#" * run, f"{frame:0{run}d}", 1).replace("#", "") + ext)
    return os.path.join(folder, f"{stem}{frame:04d}{ext}")


@operator("render.render_animation", "Render Animation",
          "Render every frame from frame_start to frame_end (scene range by default) to numbered files: "
          "'#' in the name marks the frame number, a folder gets 0001.png, 0002.png... Uses motion blur "
          "when render.use_motion_blur is on. Will not replace existing files unless overwrite is true.",
          shortcut="Ctrl F12",
          params=schema(filepath=described(STRING, "Output folder or name pattern; default: render.output_path"),
                        file_format=enum(*output.FORMATS),
                        frame_start=INTEGER, frame_end=INTEGER,
                        frame_step=described(INTEGER, "Render every n-th frame"),
                        samples=INTEGER, width=INTEGER, height=INTEGER, denoise=BOOLEAN, overwrite=BOOLEAN),
          undo=False)
def render_animation(ctx, filepath=None, file_format=None, frame_start=None, frame_end=None, frame_step=1,
                     samples=None, width=None, height=None, denoise=None, overwrite=False):
    scene = ctx.scene
    r = scene.render
    file_format = file_format or (output.format_for(filepath, r.file_format) if filepath else r.file_format)
    if file_format not in output.FORMATS:
        file_format = "PNG"
    first = int(scene.frame_start if frame_start is None else frame_start)
    last = int(scene.frame_end if frame_end is None else frame_end)
    step = max(1, int(frame_step or 1))
    if last < first:
        raise ValueError(f"frame_end {last} is before frame_start {first}")
    pattern = output.resolve_path(filepath or r.output_path, getattr(ctx, "filepath", None), "", file_format)
    if os.path.basename(pattern) == output.FORMATS.get(file_format, ".png"):   # a folder: frames only
        pattern = os.path.join(os.path.dirname(pattern), "####" + output.FORMATS.get(file_format, ".png"))
    frames = list(range(first, last + 1, step))
    paths = [frame_path(pattern, f) for f in frames]
    clash = [p for p in paths if os.path.exists(p)]
    if clash and not overwrite:
        raise ValueError(f"{len(clash)} output file(s) exist, e.g. {clash[0]}; pass overwrite=true to replace them")
    os.makedirs(os.path.dirname(paths[0]), exist_ok=True)
    was = scene.frame_current
    started = time.perf_counter()
    try:
        for n, (f, path) in enumerate(zip(frames, paths)):
            scene.set_frame(f)
            result, engine, w, h = _render(scene, width, height, samples, denoise)
            output.save(result, path, file_format)
            log.info(f"render.render_animation: frame {f} ({n + 1}/{len(frames)}) -> {path}")
    finally:
        scene.set_frame(was)
    return {"frames": len(frames), "first": paths[0], "last": paths[-1], "width": w, "height": h,
            "seconds": round(time.perf_counter() - started, 2)}
