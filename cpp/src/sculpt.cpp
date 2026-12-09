#include "easy3d/sculpt.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <limits>
#include <unordered_map>
#include <stdexcept>

namespace easy3d {

namespace {

// Smooth falloff: 1 at the centre, 0 at the rim, zero slope at both.
double falloff(double x) {
    if (x >= 1.0) return 0.0;
    if (x <= 0.0) return 1.0;
    return 1.0 - x * x * (3.0 - 2.0 * x);
}

void csr(std::vector<int>& start, std::vector<int>& items, const std::vector<std::vector<int>>& lists) {
    start.assign(lists.size() + 1, 0);
    for (size_t i = 0; i < lists.size(); ++i) start[i + 1] = start[i] + static_cast<int>(lists[i].size());
    items.clear();
    items.reserve(static_cast<size_t>(start.back()));
    for (const auto& l : lists) items.insert(items.end(), l.begin(), l.end());
}

}  // namespace

SculptMesh::SculptMesh(const PolyMesh& m) {
    const size_t nv = m.verts.size() / 3;
    p_.resize(nv);
    for (size_t i = 0; i < nv; ++i) p_[i] = {m.verts[3 * i], m.verts[3 * i + 1], m.verts[3 * i + 2]};
    mask_.assign(nv, 0.0f);
    std::vector<int> corner_tris = triangulate_faces(m, tri_face_);
    tri_corner_ = corner_tris;
    tris_.resize(corner_tris.size());
    for (size_t i = 0; i < corner_tris.size(); ++i) {
        int v = m.indices[static_cast<size_t>(corner_tris[i])];
        if (v < 0 || static_cast<size_t>(v) >= nv) throw std::invalid_argument("face index out of range");
        tris_[i] = v;
    }
    std::vector<std::vector<int>> vt(nv), nb(nv);
    for (size_t t = 0; t < tris_.size() / 3; ++t)
        for (int k = 0; k < 3; ++k) vt[static_cast<size_t>(tris_[3 * t + k])].push_back(static_cast<int>(t));
    size_t c = 0;
    for (int n : m.face_sizes) {
        for (int k = 0; k < n; ++k) {
            int a = m.indices[c + static_cast<size_t>(k)], b = m.indices[c + static_cast<size_t>((k + 1) % n)];
            auto& la = nb[static_cast<size_t>(a)];
            auto& lb = nb[static_cast<size_t>(b)];
            if (std::find(la.begin(), la.end(), b) == la.end()) la.push_back(b);
            if (std::find(lb.begin(), lb.end(), a) == lb.end()) lb.push_back(a);
        }
        c += static_cast<size_t>(n);
    }
    csr(vt_start_, vt_, vt);
    csr(nb_start_, nb_, nb);
}

Vec3 SculptMesh::tri_normal(int t) const {
    const Vec3& a = p_[static_cast<size_t>(tris_[3 * t])];
    const Vec3& b = p_[static_cast<size_t>(tris_[3 * t + 1])];
    const Vec3& c = p_[static_cast<size_t>(tris_[3 * t + 2])];
    return (b - a).cross(c - a);   // area weighted
}

Vec3 SculptMesh::vertex_normal(int v) const {
    Vec3 n;
    for (int i = vt_start_[static_cast<size_t>(v)]; i < vt_start_[static_cast<size_t>(v) + 1]; ++i)
        n = n + tri_normal(vt_[static_cast<size_t>(i)]);
    return n.normalized();
}

SculptHit SculptMesh::raycast(const Vec3& o, const Vec3& dir) const {
    SculptHit best;
    best.t = std::numeric_limits<double>::infinity();
    Vec3 d = dir.normalized();
    for (size_t t = 0; t < tris_.size() / 3; ++t) {
        const Vec3& a = p_[static_cast<size_t>(tris_[3 * t])];
        const Vec3& b = p_[static_cast<size_t>(tris_[3 * t + 1])];
        const Vec3& c = p_[static_cast<size_t>(tris_[3 * t + 2])];
        Vec3 e1 = b - a, e2 = c - a, pv = d.cross(e2);
        double det = e1.dot(pv);
        if (std::abs(det) < 1e-14) continue;
        double inv = 1.0 / det;
        Vec3 tv = o - a;
        double u = tv.dot(pv) * inv;
        if (u < 0 || u > 1) continue;
        Vec3 qv = tv.cross(e1);
        double v = d.dot(qv) * inv;
        if (v < 0 || u + v > 1) continue;
        double tt = e2.dot(qv) * inv;
        if (tt > 1e-9 && tt < best.t) {
            best.hit = true;
            best.t = tt;
            best.position = o + d * tt;
            best.normal = e1.cross(e2).normalized();
            best.face = tri_face_[t];
        }
    }
    if (!best.hit) best.t = 0;
    return best;
}

SculptHit SculptMesh::closest_point(const Vec3& q) const {
    SculptHit best;
    double bd = std::numeric_limits<double>::infinity();
    for (size_t t = 0; t < tris_.size() / 3; ++t) {
        const Vec3& a = p_[static_cast<size_t>(tris_[3 * t])];
        const Vec3& b = p_[static_cast<size_t>(tris_[3 * t + 1])];
        const Vec3& c = p_[static_cast<size_t>(tris_[3 * t + 2])];
        // Ericson, Real-Time Collision Detection 5.1.5
        Vec3 ab = b - a, ac = c - a, ap = q - a, pt;
        double d1 = ab.dot(ap), d2 = ac.dot(ap);
        if (d1 <= 0 && d2 <= 0) {
            pt = a;
        } else {
            Vec3 bp = q - b;
            double d3 = ab.dot(bp), d4 = ac.dot(bp);
            if (d3 >= 0 && d4 <= d3) {
                pt = b;
            } else {
                double vc = d1 * d4 - d3 * d2;
                if (vc <= 0 && d1 >= 0 && d3 <= 0) {
                    pt = a + ab * (d1 / (d1 - d3));
                } else {
                    Vec3 cp = q - c;
                    double d5 = ab.dot(cp), d6 = ac.dot(cp);
                    if (d6 >= 0 && d5 <= d6) {
                        pt = c;
                    } else {
                        double vb = d5 * d2 - d1 * d6;
                        if (vb <= 0 && d2 >= 0 && d6 <= 0) {
                            pt = a + ac * (d2 / (d2 - d6));
                        } else {
                            double va = d3 * d6 - d5 * d4;
                            if (va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0) {
                                pt = b + (c - b) * ((d4 - d3) / ((d4 - d3) + (d5 - d6)));
                            } else {
                                double den = 1.0 / (va + vb + vc);
                                pt = a + ab * (vb * den) + ac * (vc * den);
                            }
                        }
                    }
                }
            }
        }
        double dist = (q - pt).length();
        if (dist < bd) {
            bd = dist;
            best.hit = true;
            best.t = dist;
            best.position = pt;
            best.normal = ab.cross(ac).normalized();
            best.face = tri_face_[t];
        }
    }
    return best;
}

SculptMesh::Area SculptMesh::gather(const Vec3& c, double radius) const {
    Area a;
    double r2 = radius * radius, wsum = 0;
    for (size_t i = 0; i < p_.size(); ++i) {
        Vec3 d = p_[i] - c;
        double l2 = d.dot(d);
        if (l2 >= r2) continue;
        double w = falloff(std::sqrt(l2) / radius) * (1.0 - static_cast<double>(mask_[i]));
        a.idx.push_back(static_cast<int>(i));
        a.w.push_back(w);
        a.center = a.center + p_[i] * w;
        a.normal = a.normal + vertex_normal(static_cast<int>(i)) * w;
        wsum += w;
    }
    a.center = wsum > 0 ? a.center * (1.0 / wsum) : c;
    a.normal = a.normal.normalized();
    return a;
}

std::vector<int> SculptMesh::dab(SculptBrush brush, const Vec3& c, double radius, double strength, bool invert) {
    if (radius <= 0) return {};
    if (brush == SculptBrush::Mask) {
        std::vector<int> out;
        double r2 = radius * radius;
        for (size_t i = 0; i < p_.size(); ++i) {
            Vec3 d = p_[i] - c;
            if (d.dot(d) >= r2) continue;
            double w = falloff(d.length() / radius) * strength;
            double m = mask_[i] + (invert ? -w : w);
            mask_[i] = static_cast<float>(std::clamp(m, 0.0, 1.0));
            out.push_back(static_cast<int>(i));
        }
        return out;
    }
    Area a = gather(c, radius);
    if (a.idx.empty()) return {};
    const double sign = invert ? -1.0 : 1.0;
    const double step = radius * 0.2 * strength;   // full-strength displacement per dab at the centre
    Vec3 n = a.normal;
    std::vector<Vec3> np(a.idx.size());
    for (size_t k = 0; k < a.idx.size(); ++k) {
        const size_t i = static_cast<size_t>(a.idx[k]);
        const double w = a.w[k];
        const Vec3& p = p_[i];
        Vec3 q = p;
        switch (brush) {
            case SculptBrush::Draw: q = p + n * (sign * step * w); break;
            case SculptBrush::Inflate: q = p + vertex_normal(static_cast<int>(i)) * (sign * step * w); break;
            case SculptBrush::Smooth: {
                int s = nb_start_[i], e = nb_start_[i + 1];
                if (e > s) {
                    Vec3 avg;
                    for (int j = s; j < e; ++j) avg = avg + p_[static_cast<size_t>(nb_[static_cast<size_t>(j)])];
                    avg = avg * (1.0 / (e - s));
                    q = p + (avg - p) * std::min(1.0, w * strength);
                }
                break;
            }
            case SculptBrush::Flatten:
            case SculptBrush::Scrape:
            case SculptBrush::Fill:
            case SculptBrush::Clay: {
                // plane through the area centre (Clay: raised by `step` so it builds up)
                Vec3 pn = n * sign;
                Vec3 origin = a.center + (brush == SculptBrush::Clay ? pn * step : Vec3());
                double d = (origin - p).dot(pn);   // > 0: point lies below the plane
                if (brush == SculptBrush::Scrape && d > 0) break;
                if ((brush == SculptBrush::Fill || brush == SculptBrush::Clay) && d < 0) break;
                q = p + pn * (d * std::min(1.0, w * strength));
                break;
            }
            case SculptBrush::Pinch:
            case SculptBrush::Crease: {
                Vec3 to = c - p;
                to = to - n * to.dot(n);
                double pinch = (brush == SculptBrush::Crease ? 0.25 : 0.5) * w * strength;
                q = p + to * (invert && brush == SculptBrush::Pinch ? -pinch : pinch);
                if (brush == SculptBrush::Crease) q = q - n * (sign * step * w);   // groove (inverted: ridge)
                break;
            }
            default: break;
        }
        np[k] = q;
    }
    for (size_t k = 0; k < a.idx.size(); ++k) p_[static_cast<size_t>(a.idx[k])] = np[k];
    return a.idx;
}

void SculptMesh::grab_begin(const Vec3& c, double radius) {
    grab_idx_.clear();
    grab_w_.clear();
    grab_orig_.clear();
    double r2 = radius * radius;
    for (size_t i = 0; i < p_.size(); ++i) {
        Vec3 d = p_[i] - c;
        if (d.dot(d) >= r2) continue;
        grab_idx_.push_back(static_cast<int>(i));
        grab_w_.push_back(falloff(d.length() / radius) * (1.0 - static_cast<double>(mask_[i])));
        grab_orig_.push_back(p_[i]);
    }
}

std::vector<int> SculptMesh::grab_update(const Vec3& delta, double strength) {
    for (size_t k = 0; k < grab_idx_.size(); ++k)
        p_[static_cast<size_t>(grab_idx_[k])] = grab_orig_[k] + delta * (grab_w_[k] * strength);
    return grab_idx_;
}

std::vector<int> SculptMesh::snake(const Vec3& from, const Vec3& to, double radius, double strength) {
    Vec3 delta = to - from;
    Area a = gather(from, radius);
    for (size_t k = 0; k < a.idx.size(); ++k)
        p_[static_cast<size_t>(a.idx[k])] = p_[static_cast<size_t>(a.idx[k])] + delta * std::min(1.0, a.w[k] * strength);
    return a.idx;
}

void SculptMesh::brush_weights(const Vec3& c, double radius, std::vector<int>& idx, std::vector<double>& w) const {
    idx.clear();
    w.clear();
    if (radius <= 0) return;
    const double r2 = radius * radius;
    for (size_t i = 0; i < p_.size(); ++i) {
        Vec3 d = p_[i] - c;
        double l2 = d.dot(d);
        if (l2 >= r2) continue;
        idx.push_back(static_cast<int>(i));
        w.push_back(falloff(std::sqrt(l2) / radius));
    }
}

void SculptMesh::set_uvs(const std::vector<double>& corner_uvs) {
    size_t corners = 0;
    for (int c : tri_corner_) corners = std::max(corners, static_cast<size_t>(c) + 1);
    if (corner_uvs.size() < corners * 2) throw std::invalid_argument("one uv per polygon corner");
    uv_ = corner_uvs;
}

int SculptMesh::paint_texture(const Vec3& c, double radius, const double rgba[4], double strength, int blend,
                              bool soften, uint8_t* px, int w, int h) const {
    if (uv_.empty() || radius <= 0 || w <= 0 || h <= 0) return 0;
    std::unordered_map<int, double> amount;   // texel -> strongest weight this dab
    const double r2 = radius * radius;
    for (size_t t = 0; t < tris_.size() / 3; ++t) {
        const Vec3* p[3];
        double lo[3] = {1e300, 1e300, 1e300}, hi[3] = {-1e300, -1e300, -1e300};
        for (int k = 0; k < 3; ++k) {
            p[k] = &p_[static_cast<size_t>(tris_[3 * t + static_cast<size_t>(k)])];
            const double q[3] = {p[k]->x, p[k]->y, p[k]->z};
            for (int a = 0; a < 3; ++a) {
                lo[a] = std::min(lo[a], q[a]);
                hi[a] = std::max(hi[a], q[a]);
            }
        }
        const double cq[3] = {c.x, c.y, c.z};
        double d2 = 0;
        for (int a = 0; a < 3; ++a) {
            double e = std::max({lo[a] - cq[a], 0.0, cq[a] - hi[a]});
            d2 += e * e;
        }
        if (d2 >= r2) continue;
        // triangle in texel space (pixel centres at +0.5)
        double tx[3], ty[3];
        for (int k = 0; k < 3; ++k) {
            const size_t corner = static_cast<size_t>(tri_corner_[3 * t + static_cast<size_t>(k)]);
            tx[k] = uv_[2 * corner] * w;
            ty[k] = (1.0 - uv_[2 * corner + 1]) * h;
        }
        const double area2 = (tx[1] - tx[0]) * (ty[2] - ty[0]) - (tx[2] - tx[0]) * (ty[1] - ty[0]);
        if (std::abs(area2) < 1e-12) continue;
        double elen[3];
        for (int k = 0; k < 3; ++k) {
            const int a = (k + 1) % 3, b = (k + 2) % 3;   // edge opposite vertex k
            elen[k] = std::hypot(tx[b] - tx[a], ty[b] - ty[a]);
        }
        const int x0 = std::max(0, static_cast<int>(std::floor(std::min({tx[0], tx[1], tx[2]}))) - 1);
        const int x1 = std::min(w - 1, static_cast<int>(std::ceil(std::max({tx[0], tx[1], tx[2]}))) + 1);
        const int y0 = std::max(0, static_cast<int>(std::floor(std::min({ty[0], ty[1], ty[2]}))) - 1);
        const int y1 = std::min(h - 1, static_cast<int>(std::ceil(std::max({ty[0], ty[1], ty[2]}))) + 1);
        for (int y = y0; y <= y1; ++y)
            for (int x = x0; x <= x1; ++x) {
                const double sx = x + 0.5, sy = y + 0.5;
                double b[3];
                b[0] = ((tx[1] - sx) * (ty[2] - sy) - (tx[2] - sx) * (ty[1] - sy)) / area2;
                b[1] = ((tx[2] - sx) * (ty[0] - sy) - (tx[0] - sx) * (ty[2] - sy)) / area2;
                b[2] = 1.0 - b[0] - b[1];
                bool inside = true;
                for (int k = 0; k < 3; ++k)   // signed distance to each edge, in texels: one texel of dilation
                    if (b[k] * std::abs(area2) / std::max(elen[k], 1e-12) < -1.0) inside = false;
                if (!inside) continue;
                double s = 0;
                for (int k = 0; k < 3; ++k) {
                    b[k] = std::max(0.0, b[k]);
                    s += b[k];
                }
                Vec3 q = (*p[0] * b[0] + *p[1] * b[1] + *p[2] * b[2]) * (1.0 / s);
                Vec3 d = q - c;
                const double l2 = d.dot(d);
                if (l2 >= r2) continue;
                const double f = falloff(std::sqrt(l2) / radius) * strength;
                if (f <= 0) continue;
                const int idx = y * w + x;
                auto it = amount.find(idx);
                if (it == amount.end() || it->second < f) amount[idx] = f;
            }
    }
    if (soften) {
        std::vector<std::pair<int, std::array<double, 4>>> out;
        out.reserve(amount.size());
        for (const auto& [idx, f] : amount) {
            const int x = idx % w, y = idx / w;
            std::array<double, 4> sum{0, 0, 0, 0};
            int n = 0;
            for (int dy = -1; dy <= 1; ++dy)
                for (int dx = -1; dx <= 1; ++dx) {
                    const int xx = std::clamp(x + dx, 0, w - 1), yy = std::clamp(y + dy, 0, h - 1);
                    const uint8_t* q = px + 4 * (static_cast<size_t>(yy) * static_cast<size_t>(w) + static_cast<size_t>(xx));
                    for (int ch = 0; ch < 4; ++ch) sum[static_cast<size_t>(ch)] += q[ch];
                    ++n;
                }
            const uint8_t* q = px + 4 * static_cast<size_t>(idx);
            std::array<double, 4> v{};
            for (int ch = 0; ch < 4; ++ch)
                v[static_cast<size_t>(ch)] = q[ch] + (sum[static_cast<size_t>(ch)] / n - q[ch]) * std::min(1.0, f);
            out.push_back({idx, v});
        }
        for (const auto& [idx, v] : out)
            for (int ch = 0; ch < 4; ++ch)
                px[4 * static_cast<size_t>(idx) + static_cast<size_t>(ch)] =
                    static_cast<uint8_t>(std::clamp(v[static_cast<size_t>(ch)] + 0.5, 0.0, 255.0));
        return static_cast<int>(amount.size());
    }
    for (const auto& [idx, f] : amount) {
        uint8_t* q = px + 4 * static_cast<size_t>(idx);
        const double t = std::min(1.0, f);
        for (int ch = 0; ch < 4; ++ch) {
            const double a = q[ch] / 255.0, b = std::clamp(rgba[ch], 0.0, 1.0);
            double target = b;
            if (ch < 3) {
                switch (blend) {
                    case 1: target = a + b; break;
                    case 2: target = a - b; break;
                    case 3: target = a * b; break;
                    case 4: target = std::max(a, b); break;
                    case 5: target = std::min(a, b); break;
                    default: break;
                }
            } else if (blend != 0) {
                target = a;   // only Mix paints alpha
            }
            const double v = std::clamp(a + (target - a) * t, 0.0, 1.0);
            q[ch] = static_cast<uint8_t>(v * 255.0 + 0.5);
        }
    }
    return static_cast<int>(amount.size());
}

std::vector<double> SculptMesh::positions(const std::vector<int>& idx) const {
    std::vector<double> out;
    auto put = [&](size_t i) {
        out.push_back(p_[i].x);
        out.push_back(p_[i].y);
        out.push_back(p_[i].z);
    };
    if (idx.empty()) {
        out.reserve(p_.size() * 3);
        for (size_t i = 0; i < p_.size(); ++i) put(i);
    } else {
        out.reserve(idx.size() * 3);
        for (int i : idx) {
            if (i < 0 || static_cast<size_t>(i) >= p_.size()) throw std::out_of_range("vertex index");
            put(static_cast<size_t>(i));
        }
    }
    return out;
}

void SculptMesh::set_positions(const std::vector<int>& idx, const std::vector<double>& xyz) {
    if (xyz.size() != idx.size() * 3) throw std::invalid_argument("3 coordinates per index");
    for (size_t k = 0; k < idx.size(); ++k) {
        int i = idx[k];
        if (i < 0 || static_cast<size_t>(i) >= p_.size()) throw std::out_of_range("vertex index");
        p_[static_cast<size_t>(i)] = {xyz[3 * k], xyz[3 * k + 1], xyz[3 * k + 2]};
    }
}

}  // namespace easy3d
