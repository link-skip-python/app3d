// Easy3D C++ math core. Mirrors src/easy3d/core/mathutils.py.
// Conventions: Z up, right-handed, row-major matrices multiplying column vectors.
#pragma once

#include <array>
#include <cmath>

namespace easy3d {

struct Vec3 {
    double x = 0, y = 0, z = 0;
    Vec3() = default;
    Vec3(double x_, double y_, double z_) : x(x_), y(y_), z(z_) {}

    Vec3 operator+(const Vec3& o) const { return {x + o.x, y + o.y, z + o.z}; }
    Vec3 operator-(const Vec3& o) const { return {x - o.x, y - o.y, z - o.z}; }
    Vec3 operator*(double s) const { return {x * s, y * s, z * s}; }
    Vec3 operator-() const { return {-x, -y, -z}; }

    double dot(const Vec3& o) const { return x * o.x + y * o.y + z * o.z; }
    Vec3 cross(const Vec3& o) const { return {y * o.z - z * o.y, z * o.x - x * o.z, x * o.y - y * o.x}; }
    double length() const { return std::sqrt(dot(*this)); }
    Vec3 normalized() const {
        double l = length();
        return l > 1e-12 ? (*this) * (1.0 / l) : Vec3();
    }
};

struct Mat4 {
    std::array<double, 16> m{1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};

    static Mat4 identity() { return Mat4(); }
    static Mat4 translation(const Vec3& v);
    static Mat4 scale(const Vec3& v);
    static Mat4 rotation_euler_deg(double rx, double ry, double rz);
    static Mat4 compose(const Vec3& loc, const Vec3& rot_deg, const Vec3& scl);
    static Mat4 perspective(double fov_deg, double aspect, double near_, double far_);
    static Mat4 orthographic(double half_w, double half_h, double near_, double far_);
    static Mat4 look_at(const Vec3& eye, const Vec3& target, const Vec3& up);

    Mat4 operator*(const Mat4& o) const;
    Vec3 transform_point(const Vec3& p) const;     // assumes affine (w = 1)
    Vec3 transform_dir(const Vec3& d) const;
    Mat4 inverted() const;                          // general 4x4 inverse
    Mat4 transposed() const;
};

}  // namespace easy3d
