// Sculpt brushes and surface queries.
#include <catch_amalgamated.hpp>

#include <cmath>

#include "easy3d/sculpt.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

// n x n quad grid on z = 0 spanning [-1, 1]^2
PolyMesh grid(int n) {
    PolyMesh m;
    for (int j = 0; j <= n; ++j)
        for (int i = 0; i <= n; ++i) {
            m.verts.push_back(-1.0 + 2.0 * i / n);
            m.verts.push_back(-1.0 + 2.0 * j / n);
            m.verts.push_back(0.0);
        }
    for (int j = 0; j < n; ++j)
        for (int i = 0; i < n; ++i) {
            int a = j * (n + 1) + i;
            m.face_sizes.push_back(4);
            m.indices.insert(m.indices.end(), {a, a + 1, a + n + 2, a + n + 1});
        }
    return m;
}

double z_at(const SculptMesh& s, int v) { return s.positions({v})[2]; }

}  // namespace

TEST_CASE("sculpt: raycast and closest point", "[sculpt]") {
    SculptMesh s(grid(8));
    auto h = s.raycast({0.3, -0.2, 5}, {0, 0, -1});
    REQUIRE(h.hit);
    CHECK(h.t == Approx(5));
    CHECK(h.position.x == Approx(0.3));
    CHECK(h.normal.z == Approx(1));
    CHECK_FALSE(s.raycast({3, 0, 5}, {0, 0, -1}).hit);
    auto c = s.closest_point({2, 0, 1});
    CHECK(c.position.x == Approx(1));
    CHECK(c.t == Approx(std::sqrt(2.0)));
}

TEST_CASE("sculpt: draw raises the centre most, inverted lowers", "[sculpt]") {
    SculptMesh s(grid(16));
    const int centre = 8 * 17 + 8, edge = 8 * 17 + 12;
    auto moved = s.dab(SculptBrush::Draw, {0, 0, 0}, 0.6, 1.0, false);
    CHECK(moved.size() > 4);
    CHECK(z_at(s, centre) == Approx(0.12));          // radius * 0.2 * strength at the centre
    CHECK(z_at(s, centre) > z_at(s, edge));
    CHECK(z_at(s, 0) == 0.0);                         // outside the radius
    s.dab(SculptBrush::Draw, {0, 0, 0.12}, 0.6, 1.0, true);
    CHECK(z_at(s, centre) == Approx(0).margin(0.02));
}

TEST_CASE("sculpt: smooth and flatten level a bump; mask freezes", "[sculpt]") {
    SculptMesh s(grid(16));
    const int centre = 8 * 17 + 8;
    for (int i = 0; i < 4; ++i) s.dab(SculptBrush::Draw, {0, 0, 0}, 0.5, 1.0, false);
    double bump = z_at(s, centre);
    REQUIRE(bump > 0.2);
    for (int i = 0; i < 10; ++i) s.dab(SculptBrush::Smooth, {0, 0, bump}, 0.8, 1.0, false);
    double smoothed = z_at(s, centre);
    CHECK(smoothed < bump * 0.8);
    for (int i = 0; i < 20; ++i) s.dab(SculptBrush::Flatten, {0, 0, 0}, 0.9, 1.0, false);
    double lo = 1e9, hi = -1e9;
    for (int j = 6; j <= 10; ++j)
        for (int i = 6; i <= 10; ++i) {
            lo = std::min(lo, z_at(s, j * 17 + i));
            hi = std::max(hi, z_at(s, j * 17 + i));
        }
    CHECK(hi - lo < 0.25 * smoothed);
    // a fully masked area does not move
    SculptMesh m(grid(16));
    m.dab(SculptBrush::Mask, {0, 0, 0}, 0.5, 10.0, false);
    m.dab(SculptBrush::Draw, {0, 0, 0}, 0.3, 1.0, false);
    CHECK(z_at(m, centre) == 0.0);
}

TEST_CASE("sculpt: grab drags the captured region, clay builds up", "[sculpt]") {
    SculptMesh s(grid(16));
    const int centre = 8 * 17 + 8;
    s.grab_begin({0, 0, 0}, 0.5);
    s.grab_update({0, 0, 0.3}, 1.0);
    s.grab_update({0, 0, 0.6}, 1.0);                  // relative to the start, not cumulative
    CHECK(z_at(s, centre) == Approx(0.6));
    SculptMesh c(grid(16));
    for (int i = 0; i < 5; ++i) c.dab(SculptBrush::Clay, {0, 0, 0}, 0.5, 1.0, false);
    CHECK(z_at(c, centre) > 0.05);
    CHECK(z_at(c, centre) < 0.6);
    SculptMesh p(grid(16));
    const int right = 8 * 17 + 10;
    double x0 = p.positions({right})[0];
    p.dab(SculptBrush::Pinch, {0, 0, 0}, 0.6, 1.0, false);
    CHECK(p.positions({right})[0] < x0);
}

TEST_CASE("sculpt: texture painting through UVs", "[sculpt]") {
    PolyMesh g = grid(4);
    // planar UVs: u = (x + 1) / 2, v = (y + 1) / 2
    for (size_t k = 0; k < g.indices.size(); ++k) {
        const size_t v = static_cast<size_t>(g.indices[k]);
        g.corner_uvs.push_back((g.verts[3 * v] + 1) / 2);
        g.corner_uvs.push_back((g.verts[3 * v + 1] + 1) / 2);
    }
    SculptMesh s(g);
    s.set_uvs(g.corner_uvs);
    const int W = 64, H = 64;
    std::vector<uint8_t> img(W * H * 4, 255);
    const double red[4] = {1, 0, 0, 1};
    int n = s.paint_texture({0.5, 0.5, 0}, 0.3, red, 1.0, 0, false, img.data(), W, H);
    CHECK(n > 50);
    auto at = [&](double x, double y, int ch) {   // world (x, y) on the plane -> texel channel
        int px = static_cast<int>((x + 1) / 2 * W), py = static_cast<int>((1 - (y + 1) / 2) * H);
        return img[(static_cast<size_t>(py) * W + px) * 4 + ch];
    };
    CHECK(at(0.5, 0.5, 0) == 255);
    CHECK(at(0.5, 0.5, 1) < 10);                     // the centre is red (top row first: y flips)
    CHECK(at(-0.5, -0.5, 1) == 255);                 // far away: untouched
    // soften blurs a checkerboard towards grey where the brush touches
    for (int y = 0; y < H; ++y)
        for (int x = 0; x < W; ++x)
            for (int ch = 0; ch < 4; ++ch)
                img[(static_cast<size_t>(y) * W + x) * 4 + ch] = ((x + y) % 2) ? 255 : 0;
    s.paint_texture({-0.5, 0.5, 0}, 0.3, red, 1.0, 0, true, img.data(), W, H);
    const int grey = at(-0.5, 0.5, 1);
    CHECK(grey > 40);
    CHECK(grey < 215);
    const int far = at(0.5, -0.5, 1);
    CHECK((far == 0 || far == 255));
}
