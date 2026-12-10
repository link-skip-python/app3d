// Smoke and fire: voxelizing meshes, buoyant plumes, combustion, obstacles and closed walls.
#include <catch_amalgamated.hpp>

#include <cmath>

#include "easy3d/smoke.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {
// An axis-aligned box as a closed triangle mesh (outward faces).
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

// Density-weighted mean height.
double centroid_z(const GasSim& g) {
    const VdbVolume d = g.grid("density");
    double s = 0, sz = 0;
    for (int k = 0; k < d.nz; ++k)
        for (int j = 0; j < d.ny; ++j)
            for (int i = 0; i < d.nx; ++i) {
                const double x = d.values[(size_t(k) * d.ny + j) * d.nx + i];
                s += x;
                sz += x * k;
            }
    return s > 0 ? sz / s : 0.0;
}
}  // namespace

TEST_CASE("gas: meshes voxelize to the cells inside them and around their surface", "[smoke]") {
    std::vector<double> v;
    std::vector<int> t;
    box({0.2, 0.2, 0.2}, {0.6, 0.6, 0.6}, v, t);   // 0.4 m cube in a 1 m domain of 0.05 m cells
    const auto cells = voxelize_mesh(v, t, 20, 20, 20, 0.05, {0, 0, 0});
    // 8^3 inside; the surface reaches one more cell outward on each side at most
    CHECK(cells.size() >= 8 * 8 * 8);
    CHECK(cells.size() <= 10 * 10 * 10);
    box({0.2, 0.2, 0.3}, {0.6, 0.6, 0.3}, v, t);   // a flat (open) quad still marks its layer
    const auto flat = voxelize_mesh(v, t, 20, 20, 20, 0.05, {0, 0, 0});
    CHECK(flat.size() >= 64);
    CHECK(flat.size() <= 2 * 81);
}

TEST_CASE("gas: hot smoke rises, swirls and leaves through open walls", "[smoke]") {
    GasSim g(24, 24, 48, 0.05, {-0.6, -0.6, 0.0});
    std::vector<double> v;
    std::vector<int> t;
    box({-0.15, -0.15, 0.05}, {0.15, 0.15, 0.2}, v, t);
    g.set_emitter(0, v, t, 1.0, 1.0, 0.0, {0, 0, 0}, false);
    CHECK(g.emitter_cells(0) > 0);
    double z_early = 0;
    for (int f = 0; f < 48; ++f) {
        g.step(1.0 / 24);
        if (f == 11) z_early = centroid_z(g);
    }
    const double z_late = centroid_z(g);
    CHECK(z_late > z_early + 3.0);        // the plume climbs
    CHECK(g.max_speed() > 0.3);
    CHECK(g.max_speed() < 20.0);           // and stays sane
    const auto up = g.velocity_at({0.0, 0.0, 0.8});
    CHECK(up[2] > 0.1);
    // cold dense smoke sinks instead
    GasSim cold(16, 16, 32, 0.05, {-0.4, -0.4, 0.0});
    cold.settings.smoke_buoyancy = 2.0;
    box({-0.1, -0.1, 1.2}, {0.1, 0.1, 1.35}, v, t);
    cold.set_emitter(0, v, t, 1.0, 0.0, 0.0, {0, 0, 0}, false);
    for (int f = 0; f < 24; ++f) cold.step(1.0 / 24);
    CHECK(cold.velocity_at({0.0, 0.0, 0.9})[2] < -0.05);
}

TEST_CASE("gas: fuel burns into flame, heat and smoke", "[smoke]") {
    GasSim g(16, 16, 32, 0.05, {-0.4, -0.4, 0.0});
    std::vector<double> v;
    std::vector<int> t;
    box({-0.1, -0.1, 0.05}, {0.1, 0.1, 0.15}, v, t);
    g.set_emitter(0, v, t, 0.0, 1.0, 1.0, {0, 0, 0}, false);   // fuel at ignition heat
    for (int f = 0; f < 24; ++f) g.step(1.0 / 24);
    CHECK(g.grid("flame").max_value > 0.2);
    CHECK(g.grid("density").max_value > 0.05);   // soot from burning, though the source has none
    // no heat, no fire
    GasSim cold(16, 16, 32, 0.05, {-0.4, -0.4, 0.0});
    cold.set_emitter(0, v, t, 0.0, 0.0, 1.0, {0, 0, 0}, false);
    for (int f = 0; f < 12; ++f) cold.step(1.0 / 24);
    CHECK(cold.grid("flame").max_value == 0.0f);
}

TEST_CASE("gas: obstacles stay empty and turn the flow; closed walls keep the smoke", "[smoke]") {
    GasSim g(24, 24, 32, 0.05, {-0.6, -0.6, 0.0});
    std::vector<double> v;
    std::vector<int> t;
    box({-0.1, -0.1, 0.05}, {0.1, 0.1, 0.15}, v, t);
    g.set_emitter(0, v, t, 1.0, 1.5, 0.0, {0, 0, 0}, false);
    box({-0.3, -0.3, 0.6}, {0.3, 0.3, 0.7}, v, t);   // a slab over the plume
    g.set_obstacle(1, v, t, {0, 0, 0});
    CHECK(g.obstacle_cells() > 100);
    for (int f = 0; f < 36; ++f) g.step(1.0 / 24);
    const VdbVolume d = g.grid("density");
    auto at = [&](int i, int j, int k) { return d.values[(size_t(k) * d.ny + j) * d.nx + i]; };
    CHECK(at(12, 12, 13) == 0.0f);                    // inside the slab
    CHECK(std::abs(g.velocity_at({0.0, 0.0, 0.575})[2]) < 0.6 * g.max_speed());   // stopped under it
    // closed box, no emitter after a while: the smoke stays (MacCormack keeps it to a few %)
    GasSim c(16, 16, 16, 0.05, {0, 0, 0});
    c.settings.closed_walls = true;
    box({0.3, 0.3, 0.1}, {0.5, 0.5, 0.25}, v, t);
    c.set_emitter(0, v, t, 1.0, 1.0, 0.0, {0, 0, 0}, false);
    for (int f = 0; f < 6; ++f) c.step(1.0 / 24);
    c.clear_emitter(0);
    const double before = c.total_density();
    for (int f = 0; f < 24; ++f) c.step(1.0 / 24);
    CHECK(c.total_density() == Approx(before).epsilon(0.15));
}
