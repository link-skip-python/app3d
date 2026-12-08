// Math core: same conventions as src/easy3d/core/mathutils.py (Z up, row-major, column vectors,
// Euler XYZ in degrees applied X then Y then Z).
#include <catch_amalgamated.hpp>

#include "easy3d/math.hpp"
#include "easy3d/mesh.hpp"

using namespace easy3d;
using Catch::Approx;

static void require_vec(const Vec3& a, const Vec3& b, double eps = 1e-9) {
    REQUIRE(a.x == Approx(b.x).margin(eps));
    REQUIRE(a.y == Approx(b.y).margin(eps));
    REQUIRE(a.z == Approx(b.z).margin(eps));
}

TEST_CASE("vector basics", "[math]") {
    Vec3 x{1, 0, 0}, y{0, 1, 0};
    require_vec(x.cross(y), {0, 0, 1});   // right-handed
    REQUIRE(Vec3(3, 4, 0).length() == Approx(5));
    require_vec(Vec3().normalized(), {0, 0, 0});
}

TEST_CASE("euler rotation order is X, then Y, then Z", "[math]") {
    // +90 about Z turns +X into +Y
    require_vec(Mat4::rotation_euler_deg(0, 0, 90).transform_point({1, 0, 0}), {0, 1, 0});
    // X first, then Z: +Y --X90--> +Z --Z90--> +Z
    require_vec(Mat4::rotation_euler_deg(90, 0, 90).transform_point({0, 1, 0}), {0, 0, 1});
    // matches composing the single rotations by hand: Rz * Ry * Rx
    Mat4 r = Mat4::rotation_euler_deg(10, 20, 30);
    Mat4 manual = Mat4::rotation_euler_deg(0, 0, 30) * Mat4::rotation_euler_deg(0, 20, 0) *
                  Mat4::rotation_euler_deg(10, 0, 0);
    for (int i = 0; i < 16; ++i) REQUIRE(r.m[i] == Approx(manual.m[i]).margin(1e-12));
}

TEST_CASE("compose is translate * rotate * scale", "[math]") {
    Mat4 m = Mat4::compose({1, 2, 3}, {0, 0, 90}, {2, 2, 2});
    require_vec(m.transform_point({1, 0, 0}), {1, 4, 3});   // scale, rotate to +Y, then move
    require_vec(m.transform_dir({1, 0, 0}), {0, 2, 0});
}

TEST_CASE("inverse", "[math]") {
    Mat4 m = Mat4::compose({1, -2, 3}, {15, -40, 70}, {0.5, 2, 3});
    Mat4 id = m * m.inverted();
    for (int r = 0; r < 4; ++r)
        for (int c = 0; c < 4; ++c) REQUIRE(id.m[r * 4 + c] == Approx(r == c ? 1.0 : 0.0).margin(1e-9));
    Mat4 p = Mat4::perspective(50, 1.6, 0.1, 100);
    Mat4 pid = p * p.inverted();
    REQUIRE(pid.m[0] == Approx(1).margin(1e-9));
    REQUIRE(pid.m[15] == Approx(1).margin(1e-9));
}

TEST_CASE("look_at puts the target in front (-Z)", "[math]") {
    Mat4 v = Mat4::look_at({0, -10, 0}, {0, 0, 0}, {0, 0, 1});
    Vec3 t = v.transform_point({0, 0, 0});
    REQUIRE(t.z == Approx(-10).margin(1e-9));
    REQUIRE(t.x == Approx(0).margin(1e-9));
}

TEST_CASE("primitive meshes", "[mesh]") {
    Mesh cube = make_cube(2.0);
    REQUIRE(cube.verts.size() == 8);
    REQUIRE(cube.faces.size() == 6);
    for (const Vec3& v : cube.verts) {
        REQUIRE(std::abs(v.x) == Approx(1.0));
        REQUIRE(std::abs(v.z) == Approx(1.0));
    }
    // outward normals: each face normal points away from the centre
    auto normals = cube.face_normals();
    for (size_t f = 0; f < cube.faces.size(); ++f) {
        Vec3 c;
        for (int i : cube.faces[f]) c = c + cube.verts[i];
        c = c * (1.0 / cube.faces[f].size());
        REQUIRE(normals[f].dot(c) > 0.0);
    }
}
