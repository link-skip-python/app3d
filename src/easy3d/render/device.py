"""The one Vulkan device of the app, shared by the viewport and final renders (F12, agents).

Meshes are uploaded once per device and keyed by Python ``Mesh`` identity; a mesh is re-uploaded
only when its ``version``, vertex/face counts or ``smooth_angle`` change (decision #26). The path
tracer builds its BLAS from the same uploads, so a mesh the viewport has already drawn costs
nothing extra in F12.
"""

import os

from ..core import log, uvs
from ..core.native import HAS_NATIVE, core

_vp = None
_tried = False
_meshes = {}        # id(Mesh) -> (key, signature, Mesh)   (Mesh kept alive so ids stay unique)
_next_key = 1


def get():
    """The shared ``_core.VulkanViewport``, or None (no native core / no Vulkan 1.3 GPU)."""
    global _vp, _tried
    if _vp is not None or _tried:
        return _vp
    _tried = True
    if not HAS_NATIVE or not hasattr(core, "VulkanViewport"):
        return None
    try:
        _vp = core.VulkanViewport()
    except RuntimeError as exc:
        log.warn(f"Vulkan unavailable ({exc})")
        _vp = None
    return _vp


def ray_tracing():
    vp = get()
    return bool(vp is not None and vp.ray_tracing_supported)


def lost():
    """Forget the device after a failure (device lost...). The next get() does not retry."""
    global _vp
    _vp = None
    _meshes.clear()
    from . import textures, volumes
    textures.forget()
    volumes.forget()


def mesh_key(mesh):
    """Upload `mesh` if needed and return its key on the device."""
    global _next_key
    angle = float(getattr(mesh, "smooth_angle", 0.0))
    shown = display_colors_key(mesh)
    sig = (mesh.version, len(mesh.verts), len(mesh.faces), angle, uvs.valid(mesh), shown)
    entry = _meshes.get(id(mesh))
    if entry is not None and entry[1] == sig:
        return entry[0]
    vp = get()
    if vp is None:
        raise RuntimeError("no Vulkan device")
    key = entry[0] if entry else _next_key
    if entry is None:
        _next_key += 1
    vp.upload_mesh(key, [tuple(v) for v in mesh.verts], [list(f) for f in mesh.faces], angle, uvs.flat(mesh),
                   display_colors(mesh))
    _meshes[id(mesh)] = (key, sig, mesh)
    return key


def display_colors_key(mesh):
    group = getattr(mesh, "show_weights", None)
    if group is not None:
        return ("weights", group)
    return "colors" if getattr(mesh, "colors_valid", lambda: False)() else None


def heat(w):
    """Weight -> display colour (blue 0, green 0.5, red 1), as Weight Paint shows it."""
    w = max(0.0, min(1.0, w))
    if w < 0.25:
        return (0.0, w * 4.0, 1.0)
    if w < 0.5:
        return (0.0, 1.0, 1.0 - (w - 0.25) * 4.0)
    if w < 0.75:
        return ((w - 0.5) * 4.0, 1.0, 0.0)
    return (1.0, 1.0 - (w - 0.75) * 4.0, 0.0)


def display_colors(mesh):
    """Per-corner colours to upload (flat rgba list), or None: the weights of the group being
    weight-painted, else the vertex colours."""
    group = getattr(mesh, "show_weights", None)
    if group is not None:
        w = mesh.vertex_groups.get(group)
        if w is None or len(w) != len(mesh.verts):
            w = [0.0] * len(mesh.verts)
        per_vert = [(*heat(x), 1.0) for x in w]
    elif getattr(mesh, "colors_valid", lambda: False)():
        per_vert = mesh.vertex_colors
    else:
        return None
    out = []
    for f in mesh.faces:
        for v in f:
            out.extend(per_vert[v])
    return out


def collect_garbage(live):
    """Free meshes whose id(Mesh) is not in `live`."""
    if _vp is None:
        return
    for mid in [m for m in _meshes if m not in live]:
        _vp.remove_mesh(_meshes.pop(mid)[0])


def viewport_disabled():
    return os.environ.get("EASY3D_VIEWPORT", "").lower() == "painter"
