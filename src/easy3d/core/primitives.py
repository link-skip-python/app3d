"""Mesh primitive generators (Add > Mesh).

Uses the C++ core when it is built, otherwise the Python versions below.
"""

import math

from .native import HAS_NATIVE, core
from .scene import Mesh
from .stub import not_implemented


def _from_native(m, name):
    return Mesh([tuple(v) for v in m.verts], [tuple(f) for f in m.faces], name)


def make_plane(size=2.0):
    if HAS_NATIVE:
        return _from_native(core.make_plane(size), "Plane")
    h = size / 2
    return Mesh([(-h, -h, 0), (h, -h, 0), (h, h, 0), (-h, h, 0)], [(0, 1, 2, 3)], "Plane")


def make_box(sx, sy, sz, name="Cube"):
    x, y, z = sx / 2, sy / 2, sz / 2
    verts = [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z),
             (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]
    faces = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
             (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
    return Mesh(verts, faces, name)


def make_cube(size=2.0):
    if HAS_NATIVE:
        return _from_native(core.make_cube(size), "Cube")
    return make_box(size, size, size)


def make_uv_sphere(segments=24, rings=12, radius=1.0):
    verts = [(0, 0, radius)]
    for r in range(1, rings):
        phi = math.pi * r / rings
        for s in range(segments):
            theta = 2 * math.pi * s / segments
            verts.append((radius * math.sin(phi) * math.cos(theta),
                          radius * math.sin(phi) * math.sin(theta),
                          radius * math.cos(phi)))
    verts.append((0, 0, -radius))
    bottom = len(verts) - 1
    faces = []
    for s in range(segments):
        faces.append((0, 1 + s, 1 + (s + 1) % segments))
    for r in range(rings - 2):
        a0 = 1 + r * segments
        b0 = a0 + segments
        for s in range(segments):
            s1 = (s + 1) % segments
            faces.append((a0 + s, b0 + s, b0 + s1, a0 + s1))
    last = 1 + (rings - 2) * segments
    for s in range(segments):
        faces.append((last + (s + 1) % segments, last + s, bottom))
    return Mesh(verts, faces, "Sphere")


def make_cylinder(vertices=24, radius=1.0, depth=2.0):
    h = depth / 2
    verts = []
    for i in range(vertices):
        a = 2 * math.pi * i / vertices
        verts.append((radius * math.cos(a), radius * math.sin(a), -h))
        verts.append((radius * math.cos(a), radius * math.sin(a), h))
    faces = []
    for i in range(vertices):
        j = (i + 1) % vertices
        faces.append((2 * i, 2 * j, 2 * j + 1, 2 * i + 1))
    faces.append(tuple(2 * i for i in reversed(range(vertices))))
    faces.append(tuple(2 * i + 1 for i in range(vertices)))
    return Mesh(verts, faces, "Cylinder")


def make_cone(vertices=32, radius=1.0, depth=2.0):
    from . import meshkit as mk
    verts, faces = mk.lathe([(radius, -depth / 2), (0.0, depth / 2)], vertices)
    return Mesh(verts, faces, "Cone")


def make_torus(major_radius=1.0, minor_radius=0.25, major_segments=48, minor_segments=12):
    from . import meshkit as mk
    verts, faces = mk.torus(major_radius, minor_radius, major_segments, minor_segments)
    return Mesh(verts, faces, "Torus")


def make_ico_sphere(subdivisions=2, radius=1.0):
    """Icosahedron subdivided `subdivisions` times and projected onto the sphere."""
    t = (1 + math.sqrt(5)) / 2
    verts = [(-1, t, 0), (1, t, 0), (-1, -t, 0), (1, -t, 0), (0, -1, t), (0, 1, t), (0, -1, -t), (0, 1, -t),
             (t, 0, -1), (t, 0, 1), (-t, 0, -1), (-t, 0, 1)]
    faces = [(0, 11, 5), (0, 5, 1), (0, 1, 7), (0, 7, 10), (0, 10, 11), (1, 5, 9), (5, 11, 4), (11, 10, 2),
             (10, 7, 6), (7, 1, 8), (3, 9, 4), (3, 4, 2), (3, 2, 6), (3, 6, 8), (3, 8, 9), (4, 9, 5),
             (2, 4, 11), (6, 2, 10), (8, 6, 7), (9, 8, 1)]

    def unit(v):
        length = math.sqrt(v[0] ** 2 + v[1] ** 2 + v[2] ** 2)
        return (v[0] / length, v[1] / length, v[2] / length)

    verts = [unit(v) for v in verts]
    for _ in range(max(0, int(subdivisions))):
        cache, new_faces = {}, []

        def mid(a, b):
            key = (min(a, b), max(a, b))
            if key not in cache:
                va, vb = verts[a], verts[b]
                verts.append(unit(((va[0] + vb[0]) / 2, (va[1] + vb[1]) / 2, (va[2] + vb[2]) / 2)))
                cache[key] = len(verts) - 1
            return cache[key]

        for a, b, c in faces:
            ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
            new_faces += [(a, ab, ca), (b, bc, ab), (c, ca, bc), (ab, bc, ca)]
        faces = new_faces
    mesh = Mesh([(x * radius, y * radius, z * radius) for x, y, z in verts], faces, "Icosphere")
    return mesh


def make_grid(x_subdivisions=10, y_subdivisions=10, size=2.0):
    h = size / 2
    nx, ny = max(1, x_subdivisions), max(1, y_subdivisions)
    verts = [(-h + size * i / nx, -h + size * j / ny, 0.0) for j in range(ny + 1) for i in range(nx + 1)]
    faces = [(j * (nx + 1) + i, j * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i + 1, (j + 1) * (nx + 1) + i)
             for j in range(ny) for i in range(nx)]
    return Mesh(verts, faces, "Grid")


def make_placeholder(kind):
    """Primitives that are not written yet fall back to a cube."""
    not_implemented(f"{kind} primitive (using a cube placeholder)")  # TODO(impl)
    mesh = make_cube()
    mesh.name = kind
    return mesh


# -- default UV maps ----------------------------------------------------------------------------
def _with_uvs(fn, mode):
    def make(*args, **kwargs):
        from . import uvs
        return uvs.project(fn(*args, **kwargs), mode)
    make.__name__, make.__doc__ = fn.__name__, fn.__doc__
    return make


make_plane = _with_uvs(make_plane, "PLANAR")
make_grid = _with_uvs(make_grid, "PLANAR")
make_box = _with_uvs(make_box, "BOX")
make_cube = _with_uvs(make_cube, "BOX")
make_uv_sphere = _with_uvs(make_uv_sphere, "SPHERE")
make_ico_sphere = _with_uvs(make_ico_sphere, "SPHERE")
make_cylinder = _with_uvs(make_cylinder, "CYLINDER")
make_cone = _with_uvs(make_cone, "CYLINDER")
make_torus = _with_uvs(make_torus, "TORUS")
