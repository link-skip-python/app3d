// Humans: skinning and crowd avoidance (see human.hpp).
#include "easy3d/human.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <unordered_map>

namespace easy3d {

std::vector<double> skin_lbs(const std::vector<double>& rest, const std::vector<int>& bones,
                             const std::vector<double>& weights, int influences, const std::vector<double>& mats) {
    if (influences < 1) throw std::invalid_argument("skin_lbs: influences must be at least 1");
    const size_t n = rest.size() / 3;
    const size_t nb = mats.size() / 12;
    if (bones.size() != n * influences || weights.size() != n * influences)
        throw std::invalid_argument("skin_lbs: bones and weights need `influences` entries per vertex");
    std::vector<double> out(n * 3, 0.0);
    for (size_t i = 0; i < n; ++i) {
        const double x = rest[3 * i], y = rest[3 * i + 1], z = rest[3 * i + 2];
        double ox = 0, oy = 0, oz = 0, wsum = 0;
        for (int k = 0; k < influences; ++k) {
            const double w = weights[i * influences + k];
            const int b = bones[i * influences + k];
            if (w <= 0.0 || b < 0 || static_cast<size_t>(b) >= nb) continue;
            const double* m = &mats[12 * b];
            ox += w * (m[0] * x + m[1] * y + m[2] * z + m[3]);
            oy += w * (m[4] * x + m[5] * y + m[6] * z + m[7]);
            oz += w * (m[8] * x + m[9] * y + m[10] * z + m[11]);
            wsum += w;
        }
        if (wsum <= 0.0) {
            ox = x, oy = y, oz = z;
        } else if (wsum != 1.0) {
            ox /= wsum, oy /= wsum, oz /= wsum;
        }
        out[3 * i] = ox, out[3 * i + 1] = oy, out[3 * i + 2] = oz;
    }
    return out;
}

void preserve_volume(std::vector<double>& posed, const Correctives& c, const std::vector<double>& mats, double strength) {
    const size_t n = posed.size() / 3;
    const size_t nb = mats.size() / 12;
    if (c.pair.size() != 2 * n || c.amount.size() != n || c.pivot.size() != 3 * n || c.pivot_bone.size() != n ||
        c.axis.size() != 3 * n)
        throw std::invalid_argument("preserve_volume: corrective data does not match the vertices");
    auto rot = [&](int b, const double* v, double* out) {
        const double* m = &mats[12 * b];
        out[0] = m[0] * v[0] + m[1] * v[1] + m[2] * v[2];
        out[1] = m[4] * v[0] + m[5] * v[1] + m[6] * v[2];
        out[2] = m[8] * v[0] + m[9] * v[1] + m[10] * v[2];
    };
    for (size_t i = 0; i < n; ++i) {
        const int a = c.pair[2 * i], b = c.pair[2 * i + 1], p = c.pivot_bone[i];
        const double amt = c.amount[i] * strength;
        if (a < 0 || b < 0 || p < 0 || amt <= 0.0 || static_cast<size_t>(std::max({a, b, p})) >= nb) continue;
        const double* A = &mats[12 * a];
        const double* B = &mats[12 * b];
        double tr = 0;   // trace(Ra^T Rb)
        for (int r = 0; r < 3; ++r)
            for (int k = 0; k < 3; ++k) tr += A[4 * r + k] * B[4 * r + k];
        const double cos_bend = std::clamp((tr - 1.0) * 0.5, -1.0, 1.0);
        const double half = std::sqrt(std::max(0.0, (1.0 + cos_bend) * 0.5));   // cos(bend / 2)
        if (half > 0.9999) continue;
        const double grow = 1.0 + amt * (1.0 / std::max(half, 0.62) - 1.0);
        const double* pv = &c.pivot[3 * i];
        double pp[3];
        rot(p, pv, pp);
        const double* M = &mats[12 * p];
        pp[0] += M[3], pp[1] += M[7], pp[2] += M[11];
        double da[3], db[3];
        rot(a, &c.axis[3 * i], da);
        rot(b, &c.axis[3 * i], db);
        double d[3] = {da[0] + db[0], da[1] + db[1], da[2] + db[2]};
        const double dl = std::sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
        if (dl < 1e-9) continue;
        d[0] /= dl, d[1] /= dl, d[2] /= dl;
        double off[3] = {posed[3 * i] - pp[0], posed[3 * i + 1] - pp[1], posed[3 * i + 2] - pp[2]};
        const double along = off[0] * d[0] + off[1] * d[1] + off[2] * d[2];
        for (int k = 0; k < 3; ++k) posed[3 * i + k] = pp[k] + along * d[k] + (off[k] - along * d[k]) * grow;
    }
}

}  // namespace easy3d

// -- crowd avoidance (ORCA, after van den Berg, Guy, Lin and Manocha 2011) ------------------------------
namespace easy3d {
namespace {

struct V2 {
    double x = 0, y = 0;
    V2() = default;
    V2(double a, double b) : x(a), y(b) {}
    V2 operator+(V2 o) const { return {x + o.x, y + o.y}; }
    V2 operator-(V2 o) const { return {x - o.x, y - o.y}; }
    V2 operator*(double s) const { return {x * s, y * s}; }
    V2 operator-() const { return {-x, -y}; }
};
double dot(V2 a, V2 b) { return a.x * b.x + a.y * b.y; }
double det(V2 a, V2 b) { return a.x * b.y - a.y * b.x; }
double abs_sq(V2 a) { return dot(a, a); }
V2 normalized(V2 a) {
    const double l = std::sqrt(abs_sq(a));
    return l > 1e-12 ? a * (1.0 / l) : V2(0, 0);
}
constexpr double EPS = 1e-9;

// A half-plane of allowed velocities: left of `direction` through `point`.
struct Line {
    V2 point, direction;
};

bool lp1(const std::vector<Line>& lines, size_t no, double radius, V2 opt, bool dir_opt, V2& result) {
    const double d = dot(lines[no].point, lines[no].direction);
    const double disc = d * d + radius * radius - abs_sq(lines[no].point);
    if (disc < 0) return false;
    const double sq = std::sqrt(disc);
    double t_left = -d - sq, t_right = -d + sq;
    for (size_t i = 0; i < no; ++i) {
        const double denom = det(lines[no].direction, lines[i].direction);
        const double numer = det(lines[i].direction, lines[no].point - lines[i].point);
        if (std::abs(denom) <= EPS) {   // parallel
            if (numer < 0) return false;
            continue;
        }
        const double t = numer / denom;
        if (denom >= 0) t_right = std::min(t_right, t);
        else t_left = std::max(t_left, t);
        if (t_left > t_right) return false;
    }
    if (dir_opt) {
        result = lines[no].point + lines[no].direction * (dot(opt, lines[no].direction) > 0 ? t_right : t_left);
    } else {
        const double t = std::clamp(dot(lines[no].direction, opt - lines[no].point), t_left, t_right);
        result = lines[no].point + lines[no].direction * t;
    }
    return true;
}

size_t lp2(const std::vector<Line>& lines, double radius, V2 opt, bool dir_opt, V2& result) {
    if (dir_opt) result = opt * radius;
    else if (abs_sq(opt) > radius * radius) result = normalized(opt) * radius;
    else result = opt;
    for (size_t i = 0; i < lines.size(); ++i) {
        if (det(lines[i].direction, lines[i].point - result) > 0) {
            const V2 keep = result;
            if (!lp1(lines, i, radius, opt, dir_opt, result)) {
                result = keep;
                return i;
            }
        }
    }
    return lines.size();
}

// Infeasible: the velocity that breaks the agent constraints least (obstacle lines stay hard).
void lp3(const std::vector<Line>& lines, size_t hard, size_t begin, double radius, V2& result) {
    double distance = 0;
    for (size_t i = begin; i < lines.size(); ++i) {
        if (det(lines[i].direction, lines[i].point - result) <= distance) continue;
        std::vector<Line> proj(lines.begin(), lines.begin() + static_cast<long>(hard));
        for (size_t j = hard; j < i; ++j) {
            Line l;
            const double d = det(lines[i].direction, lines[j].direction);
            if (std::abs(d) <= EPS) {
                if (dot(lines[i].direction, lines[j].direction) > 0) continue;
                l.point = (lines[i].point + lines[j].point) * 0.5;
            } else {
                l.point = lines[i].point + lines[i].direction * (det(lines[j].direction, lines[i].point - lines[j].point) / d);
            }
            l.direction = normalized(lines[j].direction - lines[i].direction);
            proj.push_back(l);
        }
        const V2 keep = result;
        if (lp2(proj, radius, V2(-lines[i].direction.y, lines[i].direction.x), true, result) < proj.size()) result = keep;
        distance = det(lines[i].direction, lines[i].point - result);
    }
}

// The ORCA half-plane for avoiding something at rel_pos moving at -rel_vel relative to us;
// `share` of the avoidance is ours (0.5 between agents, 1 against walls).
Line orca_line(V2 vel, V2 rel_pos, V2 rel_vel, double r, double horizon, double dt, double share) {
    const double dist_sq = abs_sq(rel_pos);
    const double r_sq = r * r;
    Line line;
    V2 u;
    if (dist_sq > r_sq) {
        const double inv = 1.0 / horizon;
        const V2 w = rel_vel - rel_pos * inv;   // from the cut-off circle's centre
        const double w_sq = abs_sq(w);
        const double d1 = dot(w, rel_pos);
        if (d1 < 0 && d1 * d1 > r_sq * w_sq) {   // closest to the cut-off circle
            const double wl = std::sqrt(w_sq);
            const V2 unit = w * (1.0 / wl);
            line.direction = V2(unit.y, -unit.x);
            u = unit * (r * inv - wl);
        } else {   // closest to a leg of the cone
            const double leg = std::sqrt(dist_sq - r_sq);
            if (det(rel_pos, w) > 0)
                line.direction = V2(rel_pos.x * leg - rel_pos.y * r, rel_pos.x * r + rel_pos.y * leg) * (1.0 / dist_sq);
            else
                line.direction = -V2(rel_pos.x * leg + rel_pos.y * r, -rel_pos.x * r + rel_pos.y * leg) * (1.0 / dist_sq);
            u = line.direction * dot(rel_vel, line.direction) - rel_vel;
        }
    } else {   // already overlapping: get apart within this step
        const double inv = 1.0 / dt;
        const V2 w = rel_vel - rel_pos * inv;
        const double wl = std::sqrt(abs_sq(w));
        const V2 unit = wl > 1e-12 ? w * (1.0 / wl) : V2(1, 0);
        line.direction = V2(unit.y, -unit.x);
        u = unit * (r * inv - wl);
    }
    line.point = vel + u * share;
    return line;
}

V2 closest_on_segment(V2 a, V2 b, V2 p) {
    const V2 ab = b - a;
    const double l = abs_sq(ab);
    const double t = l < 1e-12 ? 0.0 : std::clamp(dot(p - a, ab) / l, 0.0, 1.0);
    return a + ab * t;
}

bool inside(const std::vector<std::array<double, 2>>& poly, V2 p) {
    bool in = false;
    for (size_t i = 0, j = poly.size() - 1; i < poly.size(); j = i++) {
        const double xi = poly[i][0], yi = poly[i][1], xj = poly[j][0], yj = poly[j][1];
        if ((yi > p.y) != (yj > p.y) && p.x < (xj - xi) * (p.y - yi) / (yj - yi) + xi) in = !in;
    }
    return in;
}

}  // namespace

int Crowd::add_agent(double x, double y, double radius, double max_speed) {
    Agent a;
    a.x = x, a.y = y, a.radius = std::max(radius, 0.01), a.max_speed = std::max(max_speed, 0.0);
    agents_.push_back(a);
    return static_cast<int>(agents_.size()) - 1;
}

void Crowd::set_preferred(int i, double vx, double vy) {
    Agent& a = agents_.at(static_cast<size_t>(i));
    a.px = vx, a.py = vy;
}

void Crowd::set_position(int i, double x, double y) {
    Agent& a = agents_.at(static_cast<size_t>(i));
    a.x = x, a.y = y;
}

void Crowd::set_max_speed(int i, double s) { agents_.at(static_cast<size_t>(i)).max_speed = std::max(s, 0.0); }

void Crowd::add_obstacle(const std::vector<double>& xy) {
    std::vector<std::array<double, 2>> poly;
    for (size_t i = 0; i + 1 < xy.size(); i += 2) poly.push_back({xy[i], xy[i + 1]});
    if (poly.size() >= 2) obstacles_.push_back(std::move(poly));
}

void Crowd::step(double dt) {
    if (dt <= 0 || agents_.empty()) return;
    const size_t n = agents_.size();
    // neighbours by a uniform grid
    const double cell = std::max(neighbor_dist, 0.5);
    std::unordered_map<long long, std::vector<int>> grid;
    auto key = [&](double x, double y) {
        const long long cx = static_cast<long long>(std::floor(x / cell)), cy = static_cast<long long>(std::floor(y / cell));
        return (cx << 32) ^ (cy & 0xffffffffLL);
    };
    for (size_t i = 0; i < n; ++i) grid[key(agents_[i].x, agents_[i].y)].push_back(static_cast<int>(i));
    std::vector<V2> next(n);
    for (size_t i = 0; i < n; ++i) {
        const Agent& a = agents_[i];
        const V2 p(a.x, a.y), v(a.vx, a.vy);
        std::vector<Line> lines;
        // walls first: hard constraints
        for (const auto& poly : obstacles_) {
            for (size_t e = 0; e < poly.size(); ++e) {
                const V2 s0(poly[e][0], poly[e][1]), s1(poly[(e + 1) % poly.size()][0], poly[(e + 1) % poly.size()][1]);
                const V2 c = closest_on_segment(s0, s1, p);
                const V2 rel = c - p;
                const double reach = a.radius + a.max_speed * obstacle_horizon;
                if (abs_sq(rel) > reach * reach) continue;
                if (inside(poly, p)) continue;   // stuck inside: let the push-out below handle it
                lines.push_back(orca_line(v, rel, v, a.radius, obstacle_horizon, dt, 1.0));
            }
        }
        const size_t hard = lines.size();
        // nearest agents
        std::vector<std::pair<double, int>> near;
        const long long cx = static_cast<long long>(std::floor(a.x / cell)), cy = static_cast<long long>(std::floor(a.y / cell));
        for (long long gx = cx - 1; gx <= cx + 1; ++gx)
            for (long long gy = cy - 1; gy <= cy + 1; ++gy) {
                auto it = grid.find((gx << 32) ^ (gy & 0xffffffffLL));
                if (it == grid.end()) continue;
                for (int j : it->second) {
                    if (static_cast<size_t>(j) == i) continue;
                    const double d = abs_sq(V2(agents_[j].x, agents_[j].y) - p);
                    if (d < neighbor_dist * neighbor_dist) near.emplace_back(d, j);
                }
            }
        std::sort(near.begin(), near.end());
        if (near.size() > static_cast<size_t>(max_neighbors)) near.resize(static_cast<size_t>(max_neighbors));
        for (const auto& [d, j] : near) {
            const Agent& b = agents_[static_cast<size_t>(j)];
            lines.push_back(orca_line(v, V2(b.x, b.y) - p, v - V2(b.vx, b.vy), a.radius + b.radius, time_horizon, dt, 0.5));
        }
        // a tiny nudge per agent breaks perfectly symmetric standoffs (head-on, circles)
        double jitter = (static_cast<double>((i * 2654435761u + static_cast<size_t>(steps_) * 40503u) % 1000) / 1000.0 - 0.5) * 0.06;
        // blocked (much slower than it wants): lean right, as people pass each other on the right
        const double want = std::sqrt(a.px * a.px + a.py * a.py), have = std::sqrt(a.vx * a.vx + a.vy * a.vy);
        if (want > 1e-6 && have < 0.6 * want) jitter -= keep_right * (1.0 - have / (0.6 * want));
        const V2 pref(a.px * std::cos(jitter) - a.py * std::sin(jitter), a.px * std::sin(jitter) + a.py * std::cos(jitter));
        V2 result;
        const size_t fail = lp2(lines, a.max_speed, pref, false, result);
        if (fail < lines.size()) lp3(lines, hard, fail, a.max_speed, result);
        next[i] = result;
    }
    ++steps_;
    for (size_t i = 0; i < n; ++i) {
        Agent& a = agents_[i];
        a.vx = next[i].x, a.vy = next[i].y;
        a.x += a.vx * dt, a.y += a.vy * dt;
        for (const auto& poly : obstacles_) {   // never end a step inside a wall
            V2 p(a.x, a.y);
            if (!inside(poly, p)) continue;
            V2 best = p;
            double bd = 1e300;
            for (size_t e = 0; e < poly.size(); ++e) {
                const V2 c = closest_on_segment(V2(poly[e][0], poly[e][1]),
                                                V2(poly[(e + 1) % poly.size()][0], poly[(e + 1) % poly.size()][1]), p);
                if (abs_sq(c - p) < bd) bd = abs_sq(c - p), best = c;
            }
            const V2 out = normalized(best - p);
            a.x = best.x + out.x * a.radius, a.y = best.y + out.y * a.radius;
        }
    }
}

std::vector<double> Crowd::plan(double x0, double y0, double x1, double y1, double clearance) const {
    const V2 from(x0, y0), to(x1, y1);
    auto seg_dist_sq = [](V2 a, V2 b, V2 c, V2 d) {   // segments ab, cd
        auto cross = [](V2 o, V2 p, V2 q) { return det(p - o, q - o); };
        const double d1 = cross(c, d, a), d2 = cross(c, d, b), d3 = cross(a, b, c), d4 = cross(a, b, d);
        if (((d1 > 0) != (d2 > 0)) && ((d3 > 0) != (d4 > 0))) return 0.0;
        return std::min({abs_sq(closest_on_segment(c, d, a) - a), abs_sq(closest_on_segment(c, d, b) - b),
                         abs_sq(closest_on_segment(a, b, c) - c), abs_sq(closest_on_segment(a, b, d) - d)});
    };
    // how close an end already is to a wall: legs from it may pass that close (an agent pressed
    // against a wall can still leave it), every other leg keeps the clearance
    auto gap = [&](V2 p) {
        double g = 1e300;
        for (const auto& poly : obstacles_)
            for (size_t e = 0; e < poly.size(); ++e) {
                const V2 c(poly[e][0], poly[e][1]), d(poly[(e + 1) % poly.size()][0], poly[(e + 1) % poly.size()][1]);
                g = std::min(g, abs_sq(closest_on_segment(c, d, p) - p));
            }
        return std::sqrt(g);
    };
    const double keep = clearance * 0.95;
    const double keep_from = std::min(keep, 0.9 * gap(from)), keep_to = std::min(keep, 0.9 * gap(to));
    auto clear = [&](V2 a, V2 b, double k) {
        for (const auto& poly : obstacles_) {
            if (inside(poly, (a + b) * 0.5)) return false;
            for (size_t e = 0; e < poly.size(); ++e) {
                const V2 c(poly[e][0], poly[e][1]), d(poly[(e + 1) % poly.size()][0], poly[(e + 1) % poly.size()][1]);
                if (seg_dist_sq(a, b, c, d) < k * k) return false;
            }
        }
        return true;
    };
    auto leg = [&](size_t u, size_t k, const std::vector<V2>& nodes) {
        double kk = keep;
        if (u == 0 || k == 0) kk = std::min(kk, keep_from);
        if (u == 1 || k == 1) kk = std::min(kk, keep_to);
        return clear(nodes[u], nodes[k], kk);
    };
    if (clear(from, to, std::min(keep_from, keep_to))) return {x1, y1};
    // nodes: start, goal, every obstacle corner pushed out along its bisector
    std::vector<V2> nodes = {from, to};
    for (const auto& poly : obstacles_) {
        double area = 0;
        for (size_t e = 0; e < poly.size(); ++e) {
            const auto& p = poly[e];
            const auto& q = poly[(e + 1) % poly.size()];
            area += p[0] * q[1] - q[0] * p[1];
        }
        const double out = area > 0 ? 1.0 : -1.0;   // ccw: outward normal is (dy, -dx)
        for (size_t e = 0; e < poly.size(); ++e) {
            const auto& pv = poly[(e + poly.size() - 1) % poly.size()];
            const auto& pc = poly[e];
            const auto& pn = poly[(e + 1) % poly.size()];
            const V2 e0 = normalized(V2(pc[0] - pv[0], pc[1] - pv[1])), e1 = normalized(V2(pn[0] - pc[0], pn[1] - pc[1]));
            const V2 n0 = V2(e0.y, -e0.x) * out, n1 = V2(e1.y, -e1.x) * out;
            const V2 bis = normalized(n0 + n1);
            const double c = std::max(0.3, dot(bis, n0));
            nodes.push_back(V2(pc[0], pc[1]) + bis * (clearance * 1.3 / c));
        }
    }
    const size_t m = nodes.size();
    std::vector<double> dist(m, 1e300);
    std::vector<int> prev(m, -1);
    std::vector<bool> done(m, false);
    dist[0] = 0;
    for (size_t it = 0; it < m; ++it) {
        size_t u = m;
        for (size_t k = 0; k < m; ++k)
            if (!done[k] && (u == m || dist[k] < dist[u])) u = k;
        if (u == m || dist[u] >= 1e299) break;
        done[u] = true;
        if (u == 1) break;
        for (size_t k = 0; k < m; ++k) {
            if (done[k] || !leg(u, k, nodes)) continue;
            const double d = dist[u] + std::sqrt(abs_sq(nodes[k] - nodes[u]));
            if (d < dist[k]) dist[k] = d, prev[k] = static_cast<int>(u);
        }
    }
    if (prev[1] < 0) return {x1, y1};   // no way round: head straight for it
    std::vector<V2> path;
    for (int k = 1; k > 0; k = prev[static_cast<size_t>(k)]) path.push_back(nodes[static_cast<size_t>(k)]);
    std::vector<double> out;
    for (auto it = path.rbegin(); it != path.rend(); ++it) out.insert(out.end(), {it->x, it->y});
    return out;
}

std::vector<double> Crowd::positions() const {
    std::vector<double> out;
    out.reserve(agents_.size() * 2);
    for (const Agent& a : agents_) out.insert(out.end(), {a.x, a.y});
    return out;
}

std::vector<double> Crowd::velocities() const {
    std::vector<double> out;
    out.reserve(agents_.size() * 2);
    for (const Agent& a : agents_) out.insert(out.end(), {a.vx, a.vy});
    return out;
}

}  // namespace easy3d
