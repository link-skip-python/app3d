"""OpenVDB import: a volume object (a box mesh bounding the grid) with a Principled Volume material
that reads the file's density grid, and optionally an emission grid (flame / temperature).

The box is in the grid's index space and the object's transform is the file's index -> world map,
so voxels land where the simulation put them. Houdini, EmberGen and most simulators write Y up;
``y_up`` turns that into Easy3D's Z up.
"""

import math
import os

from ..core.mathutils import Mat4, Vec3
from ..core.scene import Mesh, Object
from ..materials.material import new_material
from ..render import volumes

EMISSION_GRIDS = ("flame", "flames", "heat", "temperature")


def _decompose(m):
    """(location, Euler XYZ degrees, scale) of a row-major affine (rotation and scale only)."""
    cols = [(m[0], m[4], m[8]), (m[1], m[5], m[9]), (m[2], m[6], m[10])]
    scale = [math.sqrt(sum(c * c for c in col)) or 1.0 for col in cols]
    r = [[cols[j][i] / scale[j] for j in range(3)] for i in range(3)]   # r[row][col]
    ry = math.asin(max(-1.0, min(1.0, -r[2][0])))
    if abs(r[2][0]) < 0.99999:
        rx = math.atan2(r[2][1], r[2][2])
        rz = math.atan2(r[1][0], r[0][0])
    else:   # gimbal lock
        rx = math.atan2(-r[1][2], r[1][1])
        rz = 0.0
    return Vec3(m[3], m[7], m[11]), Vec3(*(math.degrees(a) for a in (rx, ry, rz))), Vec3(*scale)


def _box(lo, hi):
    v = [(lo[0], lo[1], lo[2]), (hi[0], lo[1], lo[2]), (hi[0], hi[1], lo[2]), (lo[0], hi[1], lo[2]),
         (lo[0], lo[1], hi[2]), (hi[0], lo[1], hi[2]), (hi[0], hi[1], hi[2]), (lo[0], hi[1], hi[2])]
    f = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (3, 0, 4, 7), (1, 2, 6, 5)]
    return v, f


def load(ctx, filepath, grid="density", emission_grid="auto", density=1.0, emission_strength=None,
         y_up=True, name=None):
    """Add a volume object for an OpenVDB file. Returns the object."""
    path = os.path.abspath(filepath)
    if not os.path.isfile(path):
        raise ValueError(f"No such file: {filepath}")
    infos = volumes.grids(path)
    floats = [g["name"] for g in infos if g["readable"]]
    if not floats:
        raise ValueError(f"{os.path.basename(path)} has no float grid: "
                         f"{', '.join(g['name'] + ' (' + g['type'] + ')' for g in infos)}")
    if grid not in floats:
        if grid != "density":
            raise ValueError(f"No float grid {grid!r}; grids: {', '.join(floats)}")
        grid = floats[0]
    if emission_grid == "auto":
        emission_grid = next((g for g in EMISSION_GRIDS if g in floats), None)
    elif emission_grid and emission_grid not in floats:
        raise ValueError(f"No float grid {emission_grid!r}; grids: {', '.join(floats)}")
    data = volumes.read(f"{path}#{grid}", max_resolution=32)   # the box only: a coarse read is enough

    lo = [v - 0.5 for v in data["index_min"]]
    hi = [v - 0.5 for v in data["index_max"]]
    verts, faces = _box(lo, hi)
    base = name or os.path.splitext(os.path.basename(path))[0]
    mesh = Mesh(verts, faces, name=base)
    mesh.smooth_angle = 0.0
    obj = Object(base, "MESH", mesh)
    m = list(data["index_to_world"])
    if y_up:   # (x, y, z) -> (x, -z, y)
        m = (Mat4([1, 0, 0, 0, 0, 0, -1, 0, 0, 1, 0, 0, 0, 0, 0, 1]) @ Mat4(m)).m
    obj.location, obj.rotation, obj.scale = _decompose(m)
    obj.props["volume_file"] = path

    mat = new_material(f"{base} Volume")
    t = mat.node_tree
    out = next(n for n in t.nodes if n.type.idname == "material_output")
    for link in [l for l in t.links if l.to_node is out and l.to_socket == 0]:
        t.links.remove(link)   # no surface: the box only bounds the volume
    vol = t.add_node("principled_volume", out.x - 260, out.y - 220)
    vol.values.update({"density_grid": f"{path}#{grid}", "Density": float(density)})
    if emission_grid:
        vol.values.update({"emission_grid": f"{path}#{emission_grid}",
                           "Emission Strength": float(5.0 if emission_strength is None else emission_strength),
                           "Emission Color": [1.0, 0.45, 0.12]})
    t.link(vol, 0, out, 1)
    obj.materials.append(mat)
    ctx.scene.link(obj)
    return obj
