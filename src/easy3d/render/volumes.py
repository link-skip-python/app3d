"""Volume grids on the GPU: an OpenVDB file's float grid -> a dense block -> a slot of the path
tracer's grid array.

Materials refer to grids as ``"path/file.vdb#density"`` (no ``#``: the first float grid), set on a
Principled Volume node as ``density_grid`` / ``emission_grid``. The grid's box is in its index space,
which is the object space of the mesh the importer makes (the object's transform is the file's).
"""

import os

from ..core import log
from ..core.native import HAS_NATIVE, core
from . import device

MAX_RESOLUTION = 256      # per axis on the GPU (R16F: 32 MB at most per grid)

_grids = {}               # (abs path, mtime, grid name) -> Grid
_free = []
_next = 0


class Grid:
    """What a material needs about an uploaded grid."""
    __slots__ = ("slot", "box_min", "box_max", "max_value", "index_to_world", "shape", "name", "block")

    def __init__(self, slot, data):
        self.slot = slot
        self.name = data["name"]
        self.block = (tuple(data["index_min"]), tuple(data["index_max"]), int(data["step"]))
        # Voxel ijk sits at index coordinate ijk: its cell spans ijk -/+ 0.5.
        self.box_min = tuple(v - 0.5 for v in data["index_min"])
        self.box_max = tuple(v - 0.5 for v in data["index_max"])
        self.max_value = float(data["max_value"])
        self.index_to_world = list(data["index_to_world"])
        self.shape = (data["nx"], data["ny"], data["nz"])

    def like(self):
        """The block description core.read_vdb(like=...) resamples other grids onto."""
        return {"index_min": list(self.block[0]), "index_max": list(self.block[1]), "step": self.block[2]}


def split(ref):
    """(file, grid name or '') of a grid reference."""
    if "#" in ref:
        f, _, g = ref.rpartition("#")
        return f, g
    return ref, ""


def resolve(path):
    from .pathtracer import resolve_hdri   # absolute, or relative to the app / assets root
    return resolve_hdri(path)


def available():
    return HAS_NATIVE and hasattr(core, "read_vdb")


def grids(path):
    """Grids of a .vdb file: [{name, type, readable}]."""
    if not available():
        raise RuntimeError("reading OpenVDB files needs the native core")
    return core.vdb_grids(resolve(path))


def read(ref, max_resolution=MAX_RESOLUTION):
    """The dense grid dict of core.read_vdb for a reference (no GPU involved)."""
    if not available():
        raise RuntimeError("reading OpenVDB files needs the native core")
    f, g = split(ref)
    return core.read_vdb(resolve(f), g, int(max_resolution))


def slot(ref, like=None):
    """Grid for a reference, uploaded on first use; None when it cannot be loaded or there is no
    path-tracing GPU. `like` (a Grid): resample onto its block, so both share one box."""
    global _next
    f, g = split(ref)
    full = resolve(f)
    if not full or not os.path.isfile(full):
        return None
    key = (os.path.normcase(full), os.path.getmtime(full), g, like.block if like is not None else None)
    if key in _grids:
        return _grids[key]
    vp = device.get()
    if vp is None or not device.ray_tracing() or not available():
        return None
    try:
        data = core.read_vdb(full, g, MAX_RESOLUTION, like.like() if like is not None else None)
    except (RuntimeError, ValueError) as exc:
        log.warn(f"Volume grid {ref}: {exc}")
        return None
    if _free:
        s = _free.pop()
    elif _next < vp.max_grids:
        s = _next
        _next += 1
    else:
        log.warn(f"Volume grid {ref}: all {vp.max_grids} grid slots are in use")
        return None
    vp.set_volume_grid(s, data["nx"], data["ny"], data["nz"], data["values"])
    grid = Grid(s, data)
    _grids[key] = grid
    log.info(f"Volume grid {os.path.basename(full)}#{grid.name}: {grid.shape[0]}x{grid.shape[1]}x{grid.shape[2]}"
             f" (step {data['step']}), max {grid.max_value:.3g}")
    return grid


def release_unused(used_refs):
    """Free the slots of grids no material refers to any more."""
    keep = set()
    for ref in used_refs:
        f, g = split(ref)
        full = resolve(f)
        if full:
            keep.add((os.path.normcase(full), g))
    vp = device.get()
    for key in list(_grids):
        if (key[0], key[2]) not in keep:
            grid = _grids.pop(key)
            if vp is not None:
                vp.remove_volume_grid(grid.slot)
            _free.append(grid.slot)


def forget():
    """The device went away: every slot is gone with it."""
    global _next
    _grids.clear()
    _free.clear()
    _next = 0
