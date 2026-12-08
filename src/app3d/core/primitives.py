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


def make_placeholder(kind):
    """Primitives that are not written yet fall back to a cube."""
    not_implemented(f"{kind} primitive (using a cube placeholder)")  # TODO(impl)
    mesh = make_cube()
    mesh.name = kind
    return mesh
