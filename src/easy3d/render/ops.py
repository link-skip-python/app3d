"""Render operators for agents and scripts (F12 itself lives in the main window)."""

import math
import os
import re
import time

from ..core import log
from ..core import busy
from ..core.mathutils import Mat4, Vec3
from ..core.operators import INTEGER, STRING, described, enum, operator, schema
from . import output, pathtracer
from .engine import get_engine

BOOLEAN = {"type": "boolean"}


def render_size(scene, width=None, height=None):
    r = scene.render
    return (int(width or max(4, r.resolution_x * r.resolution_percent // 100)),
            int(height or max(4, r.resolution_y * r.resolution_percent // 100)))


def render_view(scene, w, h):
    """(view, projection, aperture, focus) of the scene camera, or Blender's default spot."""
    cam = pathtracer.scene_camera(scene)
    if cam is not None:
        view, proj, aperture, focus = pathtracer.camera_view(cam, w, h)
    else:   # Blender's default camera spot, looking at the origin
        view = Mat4.look_at(Vec3(7.4, -6.5, 5.3), Vec3(0, 0, 0), Vec3(0, 0, 1))
        half = math.atan(18.0 / 50.0)   # 50 mm lens, 36 mm sensor across the larger side
        fov_y = 2 * (math.atan(math.tan(half) * h / w) if w >= h else half)
        proj = Mat4.perspective(math.degrees(fov_y), w / h, 0.1, 1000.0)
        aperture, focus = 0.0, 10.0
    return view, proj, aperture, focus


def render_engine(scene):
    engine = get_engine(scene.render.engine)
    if engine is None or not getattr(engine, "available", lambda: True)():
        engine = get_engine("RASTER")
    return engine


def _render(scene, width=None, height=None, samples=None, denoise=None):
    """Render the scene's current frame from its camera: (RenderResult, engine, width, height)."""
    r = scene.render
    w, h = render_size(scene, width, height)
    view, proj, aperture, focus = render_view(scene, w, h)
    engine = render_engine(scene)
    key = "rt_samples" if engine.idname == "RAYTRACE" else "samples"
    saved = (getattr(r, key, 64), getattr(r, "use_denoising", True))
    try:
        if samples is not None:
            setattr(r, key, max(1, int(samples)))
        if denoise is not None:
            r.use_denoising = bool(denoise)
        if getattr(engine, "traced", False):
            result = engine.render(scene, view, proj, w, h, aperture, focus)
        else:
            result = engine.render(scene, view, proj, w, h)
    finally:
        setattr(r, key, saved[0])
        r.use_denoising = saved[1]
    if result is None:
        raise RuntimeError("the render engine produced no image")
    from ..core import edit
    edit.finish(scene, scene.frame_current, result)   # titles, fades and images over the picture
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
          params=schema(filepath=described(STRING, "Output folder or name pattern; default: render.output_path"),
                        file_format=enum(*output.FORMATS),
                        frame_start=INTEGER, frame_end=INTEGER,
                        frame_step=described(INTEGER, "Render every n-th frame"),
                        samples=INTEGER, width=INTEGER, height=INTEGER, denoise=BOOLEAN, overwrite=BOOLEAN),
          undo=False)
def render_animation(ctx, filepath=None, file_format=None, frame_start=None, frame_end=None, frame_step=1,
                     samples=None, width=None, height=None, denoise=None, overwrite=False):
    scene = ctx.scene
    frames, paths, file_format = animation_plan(ctx, filepath, file_format, frame_start, frame_end, frame_step,
                                                overwrite)
    was = scene.frame_current
    started = time.perf_counter()
    try:
        for n, (f, path) in enumerate(zip(frames, paths)):
            busy.tick(f"Frame {f} ({n + 1} of {len(frames)})", n / len(frames))
            scene.set_frame(f)
            result, engine, w, h = _render(scene, width, height, samples, denoise)
            output.save(result, path, file_format)
            log.info(f"render.render_animation: frame {f} ({n + 1}/{len(frames)}) -> {path}")
    finally:
        scene.set_frame(was)
    return {"frames": len(frames), "first": paths[0], "last": paths[-1], "width": w, "height": h,
            "seconds": round(time.perf_counter() - started, 2)}


@operator("render.video", "Render Video",
          "Render the frame range from the camera into one video file with the scene's soundtrack (gunshots, "
          "impacts, collisions, footsteps, speakers; sound=false leaves it silent). .avi works everywhere "
          "(Motion-JPEG + PCM, no FFmpeg needed); .mp4 / .mov / .mkv (H.264 + AAC) and .webm (VP9 + Opus) need "
          "FFmpeg installed. quality 1..100. Will not replace a file unless overwrite is true.",
          params=schema(["filepath"], filepath=described(STRING, "Output .avi / .mp4 / .mov / .mkv / .webm"),
                        frame_start=INTEGER, frame_end=INTEGER, samples=INTEGER, width=INTEGER, height=INTEGER,
                        denoise=BOOLEAN, sound=BOOLEAN, quality=INTEGER, overwrite=BOOLEAN),
          undo=False)
def render_video(ctx, filepath, frame_start=None, frame_end=None, samples=None, width=None, height=None,
                 denoise=None, sound=True, quality=90, overwrite=False):
    from . import video
    scene = ctx.scene
    path = os.path.abspath(filepath)
    if os.path.splitext(path)[1].lower() not in video.CONTAINERS:
        raise ValueError(f"Video files: {', '.join(video.CONTAINERS)}")
    if os.path.exists(path) and not overwrite:
        raise ValueError(f"{path} exists; pass overwrite=true to replace it")
    first = int(scene.frame_start if frame_start is None else frame_start)
    last = int(scene.frame_end if frame_end is None else frame_end)
    if last < first:
        raise ValueError(f"frame_end {last} is before frame_start {first}")
    w, h = render_size(scene, width, height)
    audio, rate = None, 48000
    if sound:
        from ..audio import scene_audio
        if scene_audio.available():
            pcm, rate = scene_audio.render_pcm(scene)
            a = int((first - scene.frame_start) / scene.fps * rate) * 4   # the soundtrack starts at frame_start
            audio = pcm[max(0, a):max(0, a) + int((last - first + 1) / scene.fps * rate) * 4]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    was = scene.frame_current
    started = time.perf_counter()
    writer = video.open_writer(path, w, h, scene.fps, audio, rate, quality)
    try:
        for n, f in enumerate(range(first, last + 1)):
            busy.tick(f"Frame {f} ({n + 1} of {last - first + 1})", n / (last - first + 1))
            scene.set_frame(f)
            result, _, rw, rh = _render(scene, w, h, samples, denoise)
            video.add_frame(writer, result.rgba, rw, rh, quality)
            log.info(f"render.video: frame {f} ({n + 1}/{last - first + 1})")
    finally:
        writer.close()
        scene.set_frame(was)
    return {"filepath": path, "frames": last - first + 1, "width": w, "height": h, "fps": scene.fps,
            "sound": audio is not None, "bytes": os.path.getsize(path),
            "seconds": round(time.perf_counter() - started, 2)}


def animation_plan(ctx, filepath=None, file_format=None, frame_start=None, frame_end=None, frame_step=1,
                   overwrite=False):
    """(frames, output paths, file format) of an animation render; checks the range and existing files
    and makes the output folder. Shared by the operator and the UI's render window."""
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
    return frames, paths, file_format
