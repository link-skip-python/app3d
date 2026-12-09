"""Image textures on the GPU: file -> RGBA8 -> a slot of the path tracer's bindless array.

Images are decoded with Qt's QImage (PNG, JPEG, TGA, BMP, WebP... whatever plugins are present),
limited to MAX_SIZE on the long side, and kept while a material uses them. Paths are resolved
like the HDRI paths (absolute, or relative to the assets folder).
"""

import os

from ..core import log
from . import device

MAX_SIZE = 8192
KTX2_MAGIC = bytes([0xAB, 0x4B, 0x54, 0x58, 0x20, 0x32, 0x30, 0xBB, 0x0D, 0x0A, 0x1A, 0x0A])

_slots = {}        # (abs path, mtime, srgb) -> slot
_free = []
_next = 0
_averages = {}     # abs path -> average sRGB colour (material preview)
_uploaded = {}     # slot -> version of an in-memory (Texture Paint) image last uploaded


def split(path):
    """(file, image index or None): ``scene.glb#image=3`` names an image inside a glTF."""
    if "#image=" in path:
        f, _, idx = path.rpartition("#image=")
        try:
            return f, int(idx)
        except ValueError:
            return path, None
    return path, None


def resolve(path):
    from .pathtracer import resolve_hdri   # same search rules as HDRIs
    f, idx = split(path)
    full = resolve_hdri(f)
    return full if idx is None else f"{full}#image={idx}"


def _qimage(path):
    """QImage of a file or of an image inside a glTF (KTX2 decoded by the native core)."""
    from PySide6.QtGui import QImage

    f, idx = split(path)
    if idx is None:
        return QImage(f)
    from ..io.gltf_io import read_image
    data, mime = read_image(f, idx)
    if mime == "image/ktx2" or data[:12] == KTX2_MAGIC:
        from ..core.native import core
        d = core.decode_ktx2(data)
        img = QImage(d["rgba"], d["width"], d["height"], d["width"] * 4, QImage.Format_RGBA8888)
        return img.copy()   # own the pixels (the bytes object goes away)
    img = QImage()
    img.loadFromData(data)
    return img


def _load_rgba(path):
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage

    img = _qimage(path)
    if img.isNull():
        return None
    if max(img.width(), img.height()) > MAX_SIZE:
        img = img.scaled(MAX_SIZE, MAX_SIZE, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    img = img.convertToFormat(QImage.Format_RGBA8888)
    w, h = img.width(), img.height()
    stride = img.bytesPerLine()
    raw = bytes(img.constBits())[:stride * h]
    if stride != w * 4:
        raw = b"".join(raw[y * stride:y * stride + w * 4] for y in range(h))
    return w, h, raw


def slot(path, srgb=True):
    """GPU slot for an image file, loading it on first use. None if it cannot be loaded."""
    full = resolve(path)
    if full and split(full)[1] is None:
        from ..core import texpaint
        img = texpaint.find(full)
        if img is not None:   # being painted: upload the pixels in memory (again when they change)
            return _memory_slot(full, img, srgb)
    if not full or not os.path.isfile(split(full)[0]):
        return None
    key = (os.path.normcase(full), os.path.getmtime(split(full)[0]), bool(srgb))
    if key in _slots:
        return _slots[key]
    vp = device.get()
    if vp is None or not device.ray_tracing():
        return None
    try:
        data = _load_rgba(full)
    except Exception as exc:   # a broken file must not stop the render
        log.warn(f"Image {full}: {exc}")
        data = None
    if data is None:
        return None
    s = _allocate(vp)
    if s is None:
        return None
    w, h, raw = data
    vp.set_texture(s, w, h, raw, bool(srgb))
    _slots[key] = s
    return s


def _allocate(vp):
    global _next
    if _free:
        return _free.pop()
    if _next < vp.max_textures:
        _next += 1
        return _next - 1
    log.warn("Too many image textures loaded (4096)")
    return None


def _memory_slot(full, img, srgb):
    vp = device.get()
    if vp is None or not device.ray_tracing():
        return None
    norm = os.path.normcase(full)
    key = (norm, "memory", bool(srgb))
    s = _slots.get(key)
    if s is None:
        for k in [k for k in _slots if k[0] == norm and k[1] != "memory" and k[2] == bool(srgb)]:
            _free.append(_slots.pop(k))   # the file's slot is replaced by the painted image
            vp.remove_texture(_free[-1])
        s = _allocate(vp)
        if s is None:
            return None
        _slots[key] = s
    if _uploaded.get(s) != img.version:
        vp.set_texture(s, img.width, img.height, bytes(img.pixels), bool(srgb))
        _uploaded[s] = img.version
    return s


def collect(live):
    """Free texture slots whose (path, srgb) is not in `live` (an iterable of (path, srgb))."""
    keep = set()
    for path, srgb in live:
        full = resolve(path)
        if full:
            keep.add((os.path.normcase(full), bool(srgb)))
    vp = device.get()
    for key in [k for k in _slots if (k[0], k[2]) not in keep]:
        s = _slots.pop(key)
        _uploaded.pop(s, None)
        if vp is not None:
            vp.remove_texture(s)
        _free.append(s)


def forget():
    """The device went away: every slot is gone with it."""
    global _next
    _slots.clear()
    _uploaded.clear()
    _free.clear()
    _next = 0


def average_color(path):
    """Average sRGB colour of an image (cached), or None."""
    full = resolve(path)
    if not full or not os.path.isfile(split(full)[0]):
        return None
    key = os.path.normcase(full)
    if key not in _averages:
        try:
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QImage
            img = _qimage(full)
            if img.isNull():
                _averages[key] = None
            else:
                small = img.scaled(32, 32, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                small = small.convertToFormat(QImage.Format_RGBA8888)
                stride, px = small.bytesPerLine(), bytes(small.constBits())
                sums = [0, 0, 0]
                for y in range(32):
                    row = px[y * stride:y * stride + 128]
                    for c in range(3):
                        sums[c] += sum(row[c::4])
                _averages[key] = tuple(v / (32 * 32 * 255.0) for v in sums)
        except Exception:
            _averages[key] = None
    return _averages[key]
