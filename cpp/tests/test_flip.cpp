// Liquids (FLIP): a dam break settles and keeps its volume, inflow fills, obstacles hold water,
// and the level set meshes into a closed surface.
#include <catch_amalgamated.hpp>

#include <cmath>

#include "easy3d/flip.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {
void box(const std::array<double, 3>& lo, const std::array<double, 3>& hi, std::vector<double>& v, std::vector<int>& t) {
    v.clear();
    t.clear();
    for (int c = 0; c < 8; ++c) {
        v.push_back(c & 1 ? hi[0] : lo[0]);
        v.push_back(c & 2 ? hi[1] : lo[1]);
        v.push_back(c & 4 ? hi[2] : lo[2]);
    }
    const int q[6][4] = {{0, 2, 3, 1}, {4, 5, 7, 6}, {0, 1, 5, 4}, {2, 6, 7, 3}, {0, 4, 6, 2}, {1, 3, 7, 5}};
    for (auto& f : q) t.insert(t.end(), {f[0], f[1], f[2], f[0], f[2], f[3]});
}
}  // namespace

TEST_CASE("flip: a dam break spreads across the floor and keeps its volume", "[flip]") {
    FlipSim f(32, 12, 16, 0.05, {0, 0, 0});   // 1.6 x 0.6 x 0.8 m tank
    std::vector<double> v;
    std::vector<int> t;
    box({0.0, 0.0, 0.0}, {0.4, 0.6, 0.6}, v, t);   // a column of water at one end
    const int n = f.add_liquid(v, t, {0, 0, 0});
    CHECK(n == f.particle_count());
    CHECK(n >= 8 * 8 * 12 * 12);
    const double v0 = f.volume();
    const auto m0 = f.mean_position();
    for (int i = 0; i < 48; ++i) f.step(1.0 / 24);   // 2 s
    const auto m1 = f.mean_position();
    CHECK(m1[0] > m0[0] + 0.25);   // it ran along the tank
    CHECK(m1[2] < m0[2] - 0.12);   // and fell
    CHECK(f.volume() == Approx(v0).epsilon(0.3));   // FLIP keeps roughly its volume
    CHECK(f.particle_count() == n);
    CHECK(f.max_speed() < 6.0);
    // mostly low and spread out (a little splashes up the far wall)
    const auto p = f.particles();
    int high = 0;
    for (size_t i = 2; i < p.size(); i += 3) high += p[i] > 0.45;
    CHECK(high < n / 20);
}

TEST_CASE("flip: inflow fills, outflow drains, obstacles hold water", "[flip]") {
    FlipSim f(16, 16, 24, 0.05, {0, 0, 0});
    std::vector<double> v;
    std::vector<int> t;
    box({0.3, 0.3, 1.0}, {0.5, 0.5, 1.1}, v, t);
    f.set_emitter(0, v, t, {0, 0, -1.0});
    for (int i = 0; i < 12; ++i) f.step(1.0 / 24);
    const int filled = f.particle_count();
    CHECK(filled > 200);
    // a cup under the spout: liquid that lands in it stays above its floor
    FlipSim g(16, 16, 16, 0.05, {0, 0, 0});
    box({0.1, 0.1, 0.0}, {0.7, 0.7, 0.2}, v, t);   // a solid block, liquid poured on top
    g.set_obstacle(1, v, t, {0, 0, 0});
    box({0.2, 0.2, 0.4}, {0.6, 0.6, 0.6}, v, t);
    g.add_liquid(v, t, {0, 0, 0});
    for (int i = 0; i < 24; ++i) g.step(1.0 / 24);
    const auto p = g.particles();
    int inside = 0;
    for (size_t i = 0; i < p.size(); i += 3)
        if (p[i] > 0.1 && p[i] < 0.7 && p[i + 1] > 0.1 && p[i + 1] < 0.7 && p[i + 2] < 0.19) ++inside;
    CHECK(inside == 0);
    // outflow at the floor drains a tank
    FlipSim d(12, 12, 12, 0.05, {0, 0, 0});
    box({0, 0, 0}, {0.6, 0.6, 0.3}, v, t);
    d.add_liquid(v, t, {0, 0, 0});
    const int full = d.particle_count();
    box({0.2, 0.2, -0.01}, {0.4, 0.4, 0.06}, v, t);
    d.set_emitter(2, v, t, {0, 0, 0}, true);
    for (int i = 0; i < 24; ++i) d.step(1.0 / 24);
    CHECK(d.particle_count() < full * 3 / 4);
}

TEST_CASE("flip: the level set meshes into a closed surface around the liquid", "[flip]") {
    FlipSim f(16, 16, 16, 0.05, {0, 0, 0});
    std::vector<double> v;
    std::vector<int> t;
    box({0.2, 0.2, 0.2}, {0.6, 0.6, 0.6}, v, t);
    f.add_liquid(v, t, {0, 0, 0});
    const LiquidMesh m = f.mesh(1, 0.5);
    REQUIRE(!m.tris.empty());
    double lo[3] = {1e9, 1e9, 1e9}, hi[3] = {-1e9, -1e9, -1e9};
    for (size_t i = 0; i < m.verts.size(); i += 3)
        for (int a = 0; a < 3; ++a) {
            lo[a] = std::min(lo[a], m.verts[i + a]);
            hi[a] = std::max(hi[a], m.verts[i + a]);
        }
    for (int a = 0; a < 3; ++a) {
        CHECK(lo[a] == Approx(0.2).margin(0.03));
        CHECK(hi[a] == Approx(0.6).margin(0.03));
    }
    // closed: every edge is shared by exactly two triangles
    std::map<std::pair<int, int>, int> edges;
    for (size_t i = 0; i < m.tris.size(); i += 3)
        for (int e = 0; e < 3; ++e) {
            int a = m.tris[i + e], b = m.tris[i + (e + 1) % 3];
            if (a > b) std::swap(a, b);
            ++edges[{a, b}];
        }
    bool closed = true;
    for (auto& [k, c] : edges) closed = closed && c == 2;
    CHECK(closed);
    const LiquidMesh fine = f.mesh(2, 0.5);
    CHECK(fine.tris.size() > m.tris.size());
}
