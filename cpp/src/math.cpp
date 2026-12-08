#include "easy3d/math.hpp"

#include <utility>

namespace easy3d {

namespace {
constexpr double kPi = 3.14159265358979323846;
double rad(double deg) { return deg * kPi / 180.0; }
}  // namespace

Mat4 Mat4::translation(const Vec3& v) {
    Mat4 r;
    r.m[3] = v.x;
    r.m[7] = v.y;
    r.m[11] = v.z;
    return r;
}

Mat4 Mat4::scale(const Vec3& v) {
    Mat4 r;
    r.m[0] = v.x;
    r.m[5] = v.y;
    r.m[10] = v.z;
    return r;
}

Mat4 Mat4::rotation_euler_deg(double rx, double ry, double rz) {
    const double cx = std::cos(rad(rx)), sx = std::sin(rad(rx));
    const double cy = std::cos(rad(ry)), sy = std::sin(rad(ry));
    const double cz = std::cos(rad(rz)), sz = std::sin(rad(rz));
    Mat4 X, Y, Z;
    X.m = {1, 0, 0, 0, 0, cx, -sx, 0, 0, sx, cx, 0, 0, 0, 0, 1};
    Y.m = {cy, 0, sy, 0, 0, 1, 0, 0, -sy, 0, cy, 0, 0, 0, 0, 1};
    Z.m = {cz, -sz, 0, 0, sz, cz, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1};
    return Z * Y * X;
}

Mat4 Mat4::compose(const Vec3& loc, const Vec3& rot_deg, const Vec3& scl) {
    return translation(loc) * rotation_euler_deg(rot_deg.x, rot_deg.y, rot_deg.z) * scale(scl);
}

Mat4 Mat4::perspective(double fov_deg, double aspect, double n, double f) {
    const double t = 1.0 / std::tan(rad(fov_deg) / 2.0);
    Mat4 r;
    r.m = {t / aspect, 0, 0, 0,
           0, t, 0, 0,
           0, 0, (f + n) / (n - f), 2 * f * n / (n - f),
           0, 0, -1, 0};
    return r;
}

Mat4 Mat4::orthographic(double hw, double hh, double n, double f) {
    Mat4 r;
    r.m = {1 / hw, 0, 0, 0,
           0, 1 / hh, 0, 0,
           0, 0, -2 / (f - n), -(f + n) / (f - n),
           0, 0, 0, 1};
    return r;
}

Mat4 Mat4::look_at(const Vec3& eye, const Vec3& target, const Vec3& up) {
    const Vec3 f = (target - eye).normalized();
    const Vec3 s = f.cross(up).normalized();
    const Vec3 u = s.cross(f);
    Mat4 r;
    r.m = {s.x, s.y, s.z, -s.dot(eye),
           u.x, u.y, u.z, -u.dot(eye),
           -f.x, -f.y, -f.z, f.dot(eye),
           0, 0, 0, 1};
    return r;
}

Mat4 Mat4::operator*(const Mat4& o) const {
    Mat4 r;
    for (int i = 0; i < 4; ++i)
        for (int j = 0; j < 4; ++j) {
            double s = 0;
            for (int k = 0; k < 4; ++k) s += m[i * 4 + k] * o.m[k * 4 + j];
            r.m[i * 4 + j] = s;
        }
    return r;
}

Vec3 Mat4::transform_point(const Vec3& p) const {
    return {m[0] * p.x + m[1] * p.y + m[2] * p.z + m[3],
            m[4] * p.x + m[5] * p.y + m[6] * p.z + m[7],
            m[8] * p.x + m[9] * p.y + m[10] * p.z + m[11]};
}

Vec3 Mat4::transform_dir(const Vec3& d) const {
    return {m[0] * d.x + m[1] * d.y + m[2] * d.z,
            m[4] * d.x + m[5] * d.y + m[6] * d.z,
            m[8] * d.x + m[9] * d.y + m[10] * d.z};
}

Mat4 Mat4::transposed() const {
    Mat4 r;
    for (int i = 0; i < 4; ++i)
        for (int j = 0; j < 4; ++j) r.m[j * 4 + i] = m[i * 4 + j];
    return r;
}

Mat4 Mat4::inverted() const {
    // Gauss-Jordan elimination with partial pivoting.
    double a[4][8];
    for (int i = 0; i < 4; ++i)
        for (int j = 0; j < 8; ++j) a[i][j] = j < 4 ? m[i * 4 + j] : (j - 4 == i ? 1.0 : 0.0);
    for (int c = 0; c < 4; ++c) {
        int piv = c;
        for (int r = c + 1; r < 4; ++r)
            if (std::fabs(a[r][c]) > std::fabs(a[piv][c])) piv = r;
        if (std::fabs(a[piv][c]) < 1e-14) return Mat4();  // singular: TODO(impl) report error
        if (piv != c)
            for (int j = 0; j < 8; ++j) std::swap(a[c][j], a[piv][j]);
        const double d = a[c][c];
        for (int j = 0; j < 8; ++j) a[c][j] /= d;
        for (int r = 0; r < 4; ++r) {
            if (r == c) continue;
            const double f = a[r][c];
            for (int j = 0; j < 8; ++j) a[r][j] -= f * a[c][j];
        }
    }
    Mat4 out;
    for (int i = 0; i < 4; ++i)
        for (int j = 0; j < 4; ++j) out.m[i * 4 + j] = a[i][j + 4];
    return out;
}

}  // namespace easy3d
