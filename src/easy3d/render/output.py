"""Saving renders: PNG / JPEG / TIFF (display-referred, what the render window shows) and OpenEXR
(scene-linear floats, with the path tracer's passes as extra layers).

EXR layout, the way compositors (Blender, Nuke, Resolve) read multilayer files:

* ``R G B A``           the image: denoised when the render was, linear, before the view transform
* ``Noisy.R/G/B``       the raw accumulation (only when the image is denoised)
* ``Albedo.R/G/B``      first-hit albedo (the denoiser's guide)
* ``Normal.X/Y/Z``      first-hit world normal
"""

import os
from array import array

from ..core import log
from ..io import exr

FORMATS = {"PNG": ".png", "JPEG": ".jpg", "OpenEXR": ".exr", "TIFF": ".tif"}
EXTENSIONS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".exr": "OpenEXR", ".tif": "TIFF", ".tiff": "TIFF"}


def format_for(path, default="PNG"):
    return EXTENSIONS.get(os.path.splitext(path)[1].lower(), default)


def resolve_path(path, blend_path=None, name="render", file_format="PNG"):
    """Absolute output file for a scene's ``render.output_path`` ('//' = next to the saved scene, or
    the working folder). A folder (trailing slash or existing dir) gets ``name`` + the extension."""
    path = path or "//render/"
    if path.startswith("//"):
        base = os.path.dirname(os.path.abspath(blend_path)) if blend_path else os.getcwd()
        path = os.path.join(base, path[2:])
    path = os.path.abspath(os.path.expanduser(path))
    if path.endswith(("/", "\\")) or os.path.isdir(path) or not os.path.splitext(path)[1]:
        path = os.path.join(path, name + FORMATS.get(file_format, ".png"))
    return path


def _plane(rgb, c, stride=3):
    a = array("f")
    a.frombytes(bytes(rgb))
    return a[c::stride]


def _srgb_to_linear(v):
    v /= 255.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def exr_channels(result):
    """{channel name: float32 plane} for a RenderResult."""
    p = result.passes
    n = result.width * result.height
    if not p:   # raster / placeholder engines: only the 8-bit image, taken back to linear
        lut = [_srgb_to_linear(float(i)) for i in range(256)]
        rgba = result.rgba
        ch = {c: array("f", (lut[v] for v in rgba[i::4])) for i, c in enumerate("RGB")}
        ch["A"] = array("f", (v / 255.0 for v in rgba[3::4]))
        return ch
    image = p.get("denoised") or p["color"]
    ch = {c: _plane(image, i) for i, c in enumerate("RGB")}
    alpha = array("f")
    alpha.frombytes(bytes(p["alpha"])) if p.get("alpha") else alpha.extend([1.0] * n)
    ch["A"] = alpha
    if p.get("denoised"):
        ch.update({f"Noisy.{c}": _plane(p["color"], i) for i, c in enumerate("RGB")})
    ch.update({f"Albedo.{c}": _plane(p["albedo"], i) for i, c in enumerate("RGB")})
    ch.update({f"Normal.{c}": _plane(p["normal"], i) for i, c in enumerate("XYZ")})
    return ch


def save(result, path, file_format=None, half=False):
    """Write a RenderResult to `path` (format from the extension unless given). Returns the path."""
    file_format = file_format or format_for(path)
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    if file_format == "OpenEXR":
        exr.write(path, result.width, result.height, exr_channels(result), half=half)
    else:
        from PySide6.QtGui import QImage
        img = QImage(result.rgba, result.width, result.height, result.width * 4, QImage.Format.Format_RGBA8888)
        if file_format == "JPEG":
            img = img.convertToFormat(QImage.Format.Format_RGB888)
        if not img.save(path, {"PNG": "PNG", "JPEG": "JPG", "TIFF": "TIFF"}.get(file_format, "PNG")):
            raise OSError(f"could not write {path}")
    log.info(f"Saved {path}")
    return path
