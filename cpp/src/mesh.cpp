#include "easy3d/mesh.hpp"

namespace easy3d {

std::vector<Vec3> Mesh::face_normals() const {
    std::vector<Vec3> out;
    out.reserve(faces.size());
    for (const auto& f : faces) {
        if (f.size() < 3) {
            out.emplace_back();
            continue;
        }
        const Vec3& a = verts[f[0]];
        const Vec3& b = verts[f[1]];
        const Vec3& c = verts[f[2]];
        out.push_back((b - a).cross(c - a).normalized());
    }
    return out;
}

Mesh make_plane(double size) {
    const double h = size / 2;
    Mesh m;
    m.verts = {{-h, -h, 0}, {h, -h, 0}, {h, h, 0}, {-h, h, 0}};
    m.faces = {{0, 1, 2, 3}};
    return m;
}

Mesh make_cube(double size) {
    const double h = size / 2;
    Mesh m;
    m.verts = {{-h, -h, -h}, {h, -h, -h}, {h, h, -h}, {-h, h, -h},
               {-h, -h, h},  {h, -h, h},  {h, h, h},  {-h, h, h}};
    m.faces = {{0, 3, 2, 1}, {4, 5, 6, 7}, {0, 1, 5, 4}, {1, 2, 6, 5}, {2, 3, 7, 6}, {3, 0, 4, 7}};
    return m;
}

Mesh make_uv_sphere(int /*segments*/, int /*rings*/, double radius) {
    // TODO(impl): port make_uv_sphere from src/easy3d/core/primitives.py
    return make_cube(radius * 2);
}

}  // namespace easy3d
