// Light BVH: bounds, merging, building and the importance used to walk it (see light_tree.hpp).
#include "easy3d/light_tree.hpp"

#include <algorithm>
#include <cmath>
#include <numeric>

namespace easy3d {

namespace {

constexpr double PI = 3.14159265358979323846;

double luminance(const Vec3& c) { return 0.2126 * c.x + 0.7152 * c.y + 0.0722 * c.z; }
double safe_sqrt(double x) { return std::sqrt(std::max(x, 0.0)); }
double safe_acos(double x) { return std::acos(std::clamp(x, -1.0, 1.0)); }

Vec3 rotate(const Vec3& v, const Vec3& axis, double angle) {   // Rodrigues
    const Vec3 k = axis.normalized();
    const double c = std::cos(angle), s = std::sin(angle);
    return v * c + k.cross(v) * s + k * (k.dot(v) * (1 - c));
}

// Union of two direction cones (pbrt-v4 DirectionCone::Union).
void cone_union(const Vec3& wa, double cos_a, const Vec3& wb, double cos_b, Vec3& w, double& cos_o) {
    const double ta = safe_acos(cos_a), tb = safe_acos(cos_b);
    const double td = safe_acos(wa.dot(wb));
    if (std::min(td + tb, PI) <= ta) {
        w = wa;
        cos_o = cos_a;
        return;
    }
    if (std::min(td + ta, PI) <= tb) {
        w = wb;
        cos_o = cos_b;
        return;
    }
    const double to = (ta + td + tb) / 2;
    if (to >= PI) {
        w = wa;
        cos_o = -1;
        return;
    }
    const Vec3 axis = wa.cross(wb);
    if (axis.dot(axis) < 1e-20) {
        w = wa;
        cos_o = -1;
        return;
    }
    w = rotate(wa, axis, to - ta).normalized();
    cos_o = std::cos(to);
}

double cos_sub_clamped(double sin_a, double cos_a, double sin_b, double cos_b) {
    return cos_a > cos_b ? 1.0 : cos_a * cos_b + sin_a * sin_b;   // cos(max(0, a - b))
}
double sin_sub_clamped(double sin_a, double cos_a, double sin_b, double cos_b) {
    return cos_a > cos_b ? 0.0 : sin_a * cos_b - cos_a * sin_b;
}

Vec3 centroid(const LightBounds& b) { return (b.lo + b.hi) * 0.5; }

}  // namespace

LightBounds light_bounds(const Light& l) {
    LightBounds b;
    const Vec3 col(std::max(l.color.x, 0.0), std::max(l.color.y, 0.0), std::max(l.color.z, 0.0));
    b.phi = std::max(l.power, 0.0) * luminance(col);
    Vec3 dir = l.direction.normalized();
    if (dir.length() < 0.5) dir = Vec3(0, 0, -1);
    switch (static_cast<LightType>(std::clamp(l.type, 0, 3))) {
        case LightType::Sun:
            b.phi = 0;
            break;
        case LightType::Area: {
            const Vec3 u = l.axis_u.normalized() * (std::max(l.size_x, 1e-4) / 2);
            const Vec3 v = l.axis_v.normalized() * (std::max(l.size_y, 1e-4) / 2);
            const Vec3 corners[4] = {l.position - u - v, l.position + u - v, l.position - u + v, l.position + u + v};
            b.lo = b.hi = corners[0];
            for (const Vec3& c : corners) {
                b.lo = Vec3(std::min(b.lo.x, c.x), std::min(b.lo.y, c.y), std::min(b.lo.z, c.z));
                b.hi = Vec3(std::max(b.hi.x, c.x), std::max(b.hi.y, c.y), std::max(b.hi.z, c.z));
            }
            b.w = dir;
            b.cos_o = 1;          // every point emits around the one normal
            b.cos_e = 0;          // Lambertian: up to 90 degrees from it
            break;
        }
        case LightType::Spot: {
            const double r = std::max(l.radius, 0.0);
            b.lo = l.position - Vec3(r, r, r);
            b.hi = l.position + Vec3(r, r, r);
            b.w = dir;
            b.cos_o = std::cos(std::clamp(l.spot_size, 1.0, 180.0) * PI / 360.0);   // the outer cone
            b.cos_e = std::cos(PI / 2);   // conservative: a soft radius widens what the cone reaches
            break;
        }
        default: {   // point: all directions
            const double r = std::max(l.radius, 0.0);
            b.lo = l.position - Vec3(r, r, r);
            b.hi = l.position + Vec3(r, r, r);
            b.w = Vec3(0, 0, 1);
            b.cos_o = -1;
            b.cos_e = std::cos(PI / 2);
            break;
        }
    }
    return b;
}

LightBounds merge(const LightBounds& a, const LightBounds& b) {
    if (a.phi <= 0) return b;
    if (b.phi <= 0) return a;
    LightBounds m;
    m.lo = Vec3(std::min(a.lo.x, b.lo.x), std::min(a.lo.y, b.lo.y), std::min(a.lo.z, b.lo.z));
    m.hi = Vec3(std::max(a.hi.x, b.hi.x), std::max(a.hi.y, b.hi.y), std::max(a.hi.z, b.hi.z));
    m.phi = a.phi + b.phi;
    cone_union(a.w, a.cos_o, b.w, b.cos_o, m.w, m.cos_o);
    m.cos_e = std::min(a.cos_e, b.cos_e);
    m.two_sided = a.two_sided || b.two_sided;
    return m;
}

LightTree build_light_tree(const std::vector<Light>& lights) {
    LightTree t;
    t.trail.assign(lights.size(), 0);
    std::vector<int> idx;
    std::vector<LightBounds> bounds(lights.size());
    for (size_t i = 0; i < lights.size(); ++i) {
        bounds[i] = light_bounds(lights[i]);
        if (lights[i].type != static_cast<int>(LightType::Sun) && bounds[i].phi > 0) idx.push_back(static_cast<int>(i));
    }
    if (idx.empty()) return t;
    t.nodes.reserve(idx.size() * 2);
    // recursive build over idx[lo, hi): returns the node index
    auto build = [&](auto&& self, int lo, int hi, uint32_t trail, int depth) -> int {
        const int node = static_cast<int>(t.nodes.size());
        t.nodes.emplace_back();
        t.depth = std::max(t.depth, depth);
        if (hi - lo == 1) {
            const int li = idx[static_cast<size_t>(lo)];
            t.nodes[static_cast<size_t>(node)].b = bounds[static_cast<size_t>(li)];
            t.nodes[static_cast<size_t>(node)].light = li;
            t.trail[static_cast<size_t>(li)] = trail;
            return node;
        }
        Vec3 clo(1e300, 1e300, 1e300), chi(-1e300, -1e300, -1e300);
        for (int k = lo; k < hi; ++k) {
            const Vec3 c = centroid(bounds[static_cast<size_t>(idx[static_cast<size_t>(k)])]);
            clo = Vec3(std::min(clo.x, c.x), std::min(clo.y, c.y), std::min(clo.z, c.z));
            chi = Vec3(std::max(chi.x, c.x), std::max(chi.y, c.y), std::max(chi.z, c.z));
        }
        const Vec3 ext = chi - clo;
        const int axis = ext.x >= ext.y && ext.x >= ext.z ? 0 : (ext.y >= ext.z ? 1 : 2);
        const int mid = (lo + hi) / 2;
        auto key = [&](int li) {
            const Vec3 c = centroid(bounds[static_cast<size_t>(li)]);
            return axis == 0 ? c.x : axis == 1 ? c.y : c.z;
        };
        std::nth_element(idx.begin() + lo, idx.begin() + mid, idx.begin() + hi,
                         [&](int a, int b) { return key(a) < key(b); });
        const int c0 = self(self, lo, mid, trail, depth + 1);
        const int c1 = self(self, mid, hi, trail | (1u << depth), depth + 1);
        LightTreeNode& n = t.nodes[static_cast<size_t>(node)];
        n.child[0] = c0;
        n.child[1] = c1;
        n.b = merge(t.nodes[static_cast<size_t>(c0)].b, t.nodes[static_cast<size_t>(c1)].b);
        return node;
    };
    build(build, 0, static_cast<int>(idx.size()), 0u, 0);
    return t;
}

double light_importance(const LightBounds& b, const Vec3& p, const Vec3& n) {
    if (b.phi <= 0) return 0;
    const Vec3 pc = centroid(b);
    const Vec3 diag = b.hi - b.lo;
    const double r = diag.length() / 2;
    const Vec3 dp = p - pc;
    double d2 = dp.dot(dp);
    d2 = std::max(d2, std::max(r * r, 1e-8));
    // the angle the bounds subtend from p (bounding sphere)
    double cos_b = -1;
    const bool inside = p.x >= b.lo.x && p.y >= b.lo.y && p.z >= b.lo.z && p.x <= b.hi.x && p.y <= b.hi.y &&
                        p.z <= b.hi.z;
    const double dist2 = dp.dot(dp);
    if (!inside && dist2 > r * r) cos_b = safe_sqrt(1 - r * r / dist2);
    const double sin_b = safe_sqrt(1 - cos_b * cos_b);
    const Vec3 wi = dist2 > 0 ? dp * (1 / std::sqrt(dist2)) : Vec3(0, 0, 1);   // from the lights to p
    double cos_w = b.w.dot(wi);
    if (b.two_sided) cos_w = std::abs(cos_w);
    const double sin_w = safe_sqrt(1 - cos_w * cos_w);
    const double sin_o = safe_sqrt(1 - b.cos_o * b.cos_o);
    const double cos_x = cos_sub_clamped(sin_w, cos_w, sin_o, b.cos_o);
    const double sin_x = sin_sub_clamped(sin_w, cos_w, sin_o, b.cos_o);
    const double cos_p = cos_sub_clamped(sin_x, cos_x, sin_b, cos_b);
    if (cos_p <= b.cos_e) return 0;
    double imp = b.phi * cos_p / d2;
    if (n.dot(n) > 0) {
        const double cos_i = std::abs(wi.dot(n));
        const double sin_i = safe_sqrt(1 - cos_i * cos_i);
        imp *= cos_sub_clamped(sin_i, cos_i, sin_b, cos_b);
    }
    return std::max(imp, 0.0);
}

double light_tree_pmf(const LightTree& t, int index, const Vec3& p, const Vec3& n) {
    if (t.nodes.empty() || index < 0 || static_cast<size_t>(index) >= t.trail.size()) return 0;
    uint32_t trail = t.trail[static_cast<size_t>(index)];
    int node = 0;
    double pmf = 1;
    while (t.nodes[static_cast<size_t>(node)].light < 0) {
        const auto& nd = t.nodes[static_cast<size_t>(node)];
        const double i0 = light_importance(t.nodes[static_cast<size_t>(nd.child[0])].b, p, n);
        const double i1 = light_importance(t.nodes[static_cast<size_t>(nd.child[1])].b, p, n);
        if (i0 + i1 <= 0) return 0;
        const int c = static_cast<int>(trail & 1u);
        pmf *= (c ? i1 : i0) / (i0 + i1);
        trail >>= 1;
        node = nd.child[c];
    }
    return t.nodes[static_cast<size_t>(node)].light == index ? pmf : 0;
}

}  // namespace easy3d
