"""Denoising path-traced images with Intel Open Image Denoise (loaded at runtime, optional).

The path tracer keeps first-hit albedo and normal next to the colour; OIDN uses them to keep
texture and geometry detail. It runs on the GPU when OIDN supports it (CUDA on NVIDIA), else on
the CPU. Without the library every function here simply returns None and images stay noisy.
"""

import os
import time

from ..core import log
from ..core.native import HAS_NATIVE, core
from . import device

_denoiser = None
_tried = False


def library_folder():
    env = os.environ.get("EASY3D_OIDN")
    if env:
        return env
    here = os.path.dirname(os.path.abspath(__file__))
    for up in (3, 2):   # src/easy3d/render -> repo root (dev checkout); installed: next to the package
        root = here
        for _ in range(up):
            root = os.path.dirname(root)
        for sub in (("cpp", "third_party", "oidn", "bin"), ("oidn",)):
            p = os.path.join(root, *sub)
            if os.path.isfile(os.path.join(p, "OpenImageDenoise.dll" if os.name == "nt" else "libOpenImageDenoise.so.2")):
                return p
    return None


def get():
    """The shared core.Denoiser, or None when Open Image Denoise is not available."""
    global _denoiser, _tried
    if _denoiser is not None or _tried:
        return _denoiser
    _tried = True
    if not HAS_NATIVE or not hasattr(core, "Denoiser") or os.environ.get("EASY3D_NO_DENOISE"):
        return None
    folder = library_folder()
    if folder is None:
        log.warn("Open Image Denoise not found: renders stay noisy")
        return None
    try:
        _denoiser = core.Denoiser(folder)
        log.info(f"Denoiser: Open Image Denoise on {_denoiser.device}")
    except RuntimeError as exc:
        log.warn(f"Open Image Denoise unavailable ({exc})")
    return _denoiser


def available():
    return get() is not None


def denoise_aovs(a, quality=2):
    """Denoised linear RGB (float32 bytes) for a ``read_aovs()`` dict, or None."""
    d = get()
    if d is None or not a.get("samples"):
        return None
    t0 = time.perf_counter()
    try:
        rgb = d.denoise(a["width"], a["height"], a["color"], a["albedo"], a["normal"], quality)
    except (RuntimeError, ValueError) as exc:
        log.warn(f"Denoising failed ({exc})")
        return None
    log.info(f"Denoised {a['width']}x{a['height']} ({a['samples']} samples) on {d.device} in "
             f"{(time.perf_counter() - t0) * 1000:.0f} ms")
    return rgb


def denoised_rgb(quality=2):
    """The path tracer's current accumulation, denoised: (width, height, linear RGB float32 bytes),
    or None without a denoiser."""
    vp = device.get()
    if get() is None or vp is None:
        return None
    try:
        a = vp.read_aovs()
    except RuntimeError as exc:
        log.warn(f"Denoising failed ({exc})")
        return None
    rgb = denoise_aovs(a, quality)
    return None if rgb is None else (a["width"], a["height"], rgb)


def show(rgb, settings):
    """RGBA8 bytes of denoised linear RGB through the view transform of `settings`."""
    vp = device.get()
    if vp is None:
        return None
    try:
        return vp.display(rgb, settings)
    except (RuntimeError, ValueError) as exc:   # e.g. the buffer was resized by another render
        log.warn(f"Denoised display failed ({exc})")
        return None


def denoise_current(settings, quality=2):
    """Denoise the path tracer's current accumulation and return it as RGBA8 bytes through the
    view transform (`settings`: a core.PathTraceSettings like the last path_trace call's), or None."""
    r = denoised_rgb(quality)
    return None if r is None else show(r[2], settings)
