"""Render operators for agents and scripts (F12 itself lives in the main window)."""

import math
import os

from ..core import log
from ..core.mathutils import Mat4, Vec3
from ..core.operators import INTEGER, STRING, described, enum, operator, schema
from . import output, pathtracer
from .engine import get_engine

BOOLEAN = {"type": "boolean"}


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
    output.save(result, path, file_format)
    log.info(f"render.write: {w}x{h} {engine.label} -> {path}")
    return {"filepath": path, "width": w, "height": h, "engine": engine.label, "info": result.message}
