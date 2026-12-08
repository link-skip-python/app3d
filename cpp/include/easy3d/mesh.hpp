#pragma once

#include <vector>

#include "easy3d/math.hpp"

namespace easy3d {

struct Mesh {
    std::vector<Vec3> verts;
    std::vector<std::vector<int>> faces;

    std::vector<Vec3> face_normals() const;
    // TODO(impl): half-edge / BMesh-like topology for Edit Mode operators
    // TODO(impl): UVs, vertex colours, vertex groups, custom normals
};

Mesh make_plane(double size);
Mesh make_cube(double size);
Mesh make_uv_sphere(int segments, int rings, double radius);  // TODO(impl)

}  // namespace easy3d
