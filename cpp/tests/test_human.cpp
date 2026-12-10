// Humans: skinning and crowd avoidance (ORCA).
#include <catch_amalgamated.hpp>

#include <cmath>

#include "easy3d/human.hpp"

using namespace easy3d;
using Catch::Approx;

TEST_CASE("human: linear blend skinning mixes bone transforms", "[human]") {
    // one vertex at (1, 0, 0): half on an identity bone, half on a bone moved +2 in z
    const std::vector<double> mats = {1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0,
                                      1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 2};
    const std::vector<double> out = skin_lbs({1, 0, 0}, {0, 1}, {0.5, 0.5}, 2, mats);
    CHECK(out[0] == Approx(1.0));
    CHECK(out[2] == Approx(1.0));
}

namespace {
double min_gap(const Crowd& c, double r) {
    const std::vector<double> p = c.positions();
    double best = 1e9;
    for (size_t i = 0; i < p.size() / 2; ++i)
        for (size_t j = i + 1; j < p.size() / 2; ++j)
            best = std::min(best, std::hypot(p[2 * i] - p[2 * j], p[2 * i + 1] - p[2 * j + 1]) - 2 * r);
    return best;
}

void steer(Crowd& c, const std::vector<double>& goals, double speed) {
    const std::vector<double> p = c.positions();
    for (int i = 0; i < c.agent_count(); ++i) {
        double dx = goals[2 * i] - p[2 * i], dy = goals[2 * i + 1] - p[2 * i + 1];
        const double d = std::hypot(dx, dy);
        const double s = d > speed ? speed / d : 1.0;
        c.set_preferred(i, dx * s, dy * s);
    }
}
}  // namespace

TEST_CASE("human: crowd agents swap places in a circle without touching", "[human]") {
    Crowd c;
    const int n = 16;
    const double r = 0.3, R = 6.0;
    std::vector<double> goals;
    for (int i = 0; i < n; ++i) {
        const double a = 2 * 3.14159265358979 * i / n;
        c.add_agent(R * std::cos(a), R * std::sin(a), r, 1.4);
        goals.insert(goals.end(), {-R * std::cos(a), -R * std::sin(a)});
    }
    double worst = 1e9;
    for (int s = 0; s < 600; ++s) {
        steer(c, goals, 1.4);
        c.step(0.05);
        worst = std::min(worst, min_gap(c, r));
    }
    CHECK(worst > -0.05);   // never (more than barely) overlapping
    const std::vector<double> p = c.positions();
    for (int i = 0; i < n; ++i) CHECK(std::hypot(p[2 * i] - goals[2 * i], p[2 * i + 1] - goals[2 * i + 1]) < 0.3);
}

TEST_CASE("human: crowd agents walk around a wall", "[human]") {
    Crowd c;
    c.add_agent(-4, 0.1, 0.3, 1.4);
    c.add_obstacle({-1, -1.5, 1, -1.5, 1, 1.5, -1, 1.5});   // a 2 x 3 m block in the way
    bool entered = false;
    for (int s = 0; s < 400; ++s) {
        const std::vector<double> p0 = c.positions();
        const std::vector<double> way = c.plan(p0[0], p0[1], 4, 0, 0.35);
        REQUIRE(way.size() >= 2);
        if (way.size() > 2) {   // a corner on the way: full speed past it, slow down only at the goal
            const double dx = way[0] - p0[0], dy = way[1] - p0[1], d = std::max(std::hypot(dx, dy), 1e-9);
            c.set_preferred(0, dx / d * 1.4, dy / d * 1.4);
        } else {
            steer(c, {way[0], way[1]}, 1.4);
        }
        c.step(0.05);
        const std::vector<double> p = c.positions();
        if (std::abs(p[0]) < 1.0 + 0.25 && std::abs(p[1]) < 1.5 + 0.25) entered = true;
    }
    CHECK_FALSE(entered);
    const std::vector<double> p = c.positions();
    CHECK(p[0] == Approx(4).margin(0.2));
    const std::vector<double> v = c.velocities();
    CHECK(std::hypot(v[0], v[1]) <= 1.4 + 1e-6);
}
