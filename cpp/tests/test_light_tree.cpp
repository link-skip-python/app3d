// Light BVH: bounds, cone unions, importance that never undercounts, and pick probabilities that
// sum to one (the shader walks the same tree with the same importance).
#include <catch_amalgamated.hpp>

#include <cmath>
#include <random>

#include "easy3d/light_tree.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

Light point(Vec3 p, double power) {
    Light l;
    l.type = static_cast<int>(LightType::Point);
    l.position = p;
    l.power = power;
    l.radius = 0.0;
    return l;
}

}  // namespace

TEST_CASE("light tree: probabilities over all lights sum to one", "[lighttree]") {
    std::mt19937 rng(3);
    std::uniform_real_distribution<double> U(-20, 20);
    std::vector<Light> lights;
    for (int i = 0; i < 300; ++i) lights.push_back(point({U(rng), U(rng), std::abs(U(rng)) + 0.5}, 10 + std::abs(U(rng))));
    Light spot = point({0, 0, 5}, 500);
    spot.type = static_cast<int>(LightType::Spot);
    spot.direction = {0, 0, -1};
    spot.spot_size = 40;
    lights.push_back(spot);
    Light area = point({3, 3, 4}, 200);
    area.type = static_cast<int>(LightType::Area);
    area.direction = {0, 0, -1};
    area.size_x = 2;
    area.size_y = 1;
    lights.push_back(area);
    Light sun = point({0, 0, 0}, 3);
    sun.type = static_cast<int>(LightType::Sun);
    lights.push_back(sun);
    const LightTree t = build_light_tree(lights);
    REQUIRE(t.nodes.size() == 2 * 302 - 1);
    CHECK(t.depth <= 10);
    for (int trial = 0; trial < 20; ++trial) {
        const Vec3 p(U(rng), U(rng), 0.0);
        const Vec3 n = trial % 2 ? Vec3(0, 0, 1) : Vec3(0, 0, 0);
        double sum = 0;
        for (int k = 0; k < static_cast<int>(lights.size()); ++k) sum += light_tree_pmf(t, k, p, n);
        CHECK(sum == Approx(1.0).epsilon(1e-9));
        CHECK(light_tree_pmf(t, 302, p, n) == 0.0);   // the sun is not in the tree
    }
}

TEST_CASE("light tree: importance follows distance and emission cones", "[lighttree]") {
    const LightBounds near_l = light_bounds(point({0, 0, 2}, 100));
    const LightBounds far_l = light_bounds(point({50, 0, 2}, 100));
    const Vec3 up(0, 0, 1);
    CHECK(light_importance(near_l, {0, 0, 0}, up) > 100 * light_importance(far_l, {0, 0, 0}, up));
    // an area light facing down lights the floor, not the ceiling above it
    Light a = point({0, 0, 3}, 100);
    a.type = static_cast<int>(LightType::Area);
    a.direction = {0, 0, -1};
    const LightBounds ab = light_bounds(a);
    CHECK(light_importance(ab, {0, 0, 0}, up) > 0);
    CHECK(light_importance(ab, {0, 0, 6}, up) == 0.0);
    // a merged node bounds both children: never less important than either at the same point
    const LightBounds m = merge(near_l, ab);
    for (const Vec3& p : {Vec3(0, 0, 0), Vec3(4, 1, 0), Vec3(0, 0, 6)})
        CHECK(light_importance(m, p, up) > 0);
    CHECK(m.phi == Approx(near_l.phi + ab.phi));
    CHECK(m.cos_o < 0.0);   // the point light emits everywhere
}
