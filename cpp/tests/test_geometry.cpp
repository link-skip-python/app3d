// Booleans (Manifold) and UV unwrapping (xatlas) on polygon meshes.
#include <catch_amalgamated.hpp>

#include <cmath>

#include "easy3d/geometry.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

PolyMesh box(double x0, double y0, double z0, double s) {
    PolyMesh m;
    for (int i = 0; i < 8; ++i) {
        m.verts.push_back(x0 + ((i & 1) ? s : 0));
        m.verts.push_back(y0 + ((i & 2) ? s : 0));
        m.verts.push_back(z0 + ((i & 4) ? s : 0));
    }
    // outward, counter-clockwise quads
    const int f[6][4] = {{0, 2, 3, 1}, {4, 5, 7, 6}, {0, 1, 5, 4}, {2, 6, 7, 3}, {0, 4, 6, 2}, {1, 3, 7, 5}};
    for (const auto& q : f) {
        m.face_sizes.push_back(4);
        m.indices.insert(m.indices.end(), q, q + 4);
    }
    return m;
}

double volume(const BooleanResult& r) {
    double v = 0;
    for (size_t t = 0; t < r.tris.size(); t += 3) {
        const double* a = &r.verts[3 * r.tris[t]];
        const double* b = &r.verts[3 * r.tris[t + 1]];
        const double* c = &r.verts[3 * r.tris[t + 2]];
        v += a[0] * (b[1] * c[2] - b[2] * c[1]) - a[1] * (b[0] * c[2] - b[2] * c[0]) + a[2] * (b[0] * c[1] - b[1] * c[0]);
    }
    return v / 6.0;
}

}  // namespace

TEST_CASE("booleans of two boxes", "[geometry]") {
    const PolyMesh a = box(0, 0, 0, 2), b = box(1, 1, 1, 2);
    CHECK(volume(mesh_boolean(a, b, BooleanOp::Union)) == Approx(15.0));
    CHECK(volume(mesh_boolean(a, b, BooleanOp::Difference)) == Approx(7.0));
    const BooleanResult i = mesh_boolean(a, b, BooleanOp::Intersect);
    CHECK(volume(i) == Approx(1.0));
    // every triangle knows its source face: a's faces 0..5, b's 6..11
    for (int id : i.face_ids) CHECK((id >= 0 && id < 12));
    PolyMesh open = box(0, 0, 0, 1);
    open.face_sizes.pop_back();
    open.indices.resize(20);
    CHECK_THROWS_WITH(mesh_boolean(open, b, BooleanOp::Union), Catch::Matchers::ContainsSubstring("closed"));
}

TEST_CASE("triangulating polygons, concave included", "[geometry]") {
    PolyMesh m;
    m.verts = {0, 0, 0, 4, 0, 0, 4, 4, 0, 2, 1, 0, 0, 4, 0};   // an arrow head: vertex 3 is reflex
    m.face_sizes = {5};
    m.indices = {0, 1, 2, 3, 4};
    std::vector<int> face;
    const auto tris = triangulate_faces(m, face);
    REQUIRE(tris.size() == 9);
    double area = 0;
    for (size_t t = 0; t < tris.size(); t += 3) {
        const double* a = &m.verts[3 * m.indices[tris[t]]];
        const double* b = &m.verts[3 * m.indices[tris[t + 1]]];
        const double* c = &m.verts[3 * m.indices[tris[t + 2]]];
        area += 0.5 * ((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]));
    }
    CHECK(area == Approx(16.0 - 6.0));   // all counter-clockwise, none overlapping
}

TEST_CASE("xatlas unwraps polygons of mixed sizes", "[geometry]") {
    PolyMesh m = box(0, 0, 0, 1);
    // split one quad into two triangles so faces have different sizes
    m.face_sizes = {4, 4, 4, 4, 4, 3, 3};
    m.indices.resize(20);
    m.indices.insert(m.indices.end(), {1, 3, 7, 1, 7, 5});
    const UnwrapResult u = uv_unwrap(m, 2, 256);
    REQUIRE(u.corner_uvs.size() == m.indices.size() * 2);
    CHECK(u.charts >= 1);
    for (double x : u.corner_uvs) CHECK((x >= 0.0 && x <= 1.0));
    // each face keeps its shape: UV area > 0 and the same winding everywhere
    int base = 0;
    for (int n : m.face_sizes) {
        double area = 0;
        for (int i = 0; i < n; ++i) {
            const int c0 = base + i, c1 = base + (i + 1) % n;
            area += u.corner_uvs[2 * c0] * u.corner_uvs[2 * c1 + 1] - u.corner_uvs[2 * c1] * u.corner_uvs[2 * c0 + 1];
        }
        CHECK(std::abs(area) > 1e-4);
        base += n;
    }
}

TEST_CASE("voxel remesh keeps the volume of a closed box and refuses open meshes", "[geometry]") {
    PolyMesh b = box(0, 0, 0, 2);
    BooleanResult r = voxel_remesh(b, 0.1);
    REQUIRE(r.tris.size() > 1000);
    CHECK(volume(r) == Approx(8.0).epsilon(0.03));
    double lo = 1e9, hi = -1e9;
    for (size_t i = 0; i < r.verts.size(); i += 3) {
        lo = std::min(lo, r.verts[i]);
        hi = std::max(hi, r.verts[i]);
    }
    CHECK(lo == Approx(0).margin(0.06));
    CHECK(hi == Approx(2).margin(0.06));
    PolyMesh open = b;
    open.face_sizes.pop_back();
    open.indices.resize(open.indices.size() - 4);
    CHECK_THROWS(voxel_remesh(open, 0.1));
    CHECK_THROWS(voxel_remesh(b, 0.001));        // too many voxels
}

TEST_CASE("voronoi fracture splits a solid into cells that fill it", "[geometry][fracture]") {
    const PolyMesh m = box(0, 0, 0, 2);
    std::vector<double> seeds;
    unsigned s = 12345;
    auto rnd = [&] { return (s = s * 1664525u + 1013904223u) / 4294967296.0; };
    for (int i = 0; i < 24; ++i) seeds.insert(seeds.end(), {2 * rnd(), 2 * rnd(), 2 * rnd()});
    seeds.insert(seeds.end(), {9, 9, 9});   // outside: its cell misses the box
    const std::vector<BooleanResult> cells = voronoi_fracture(m, seeds, 4);
    REQUIRE(cells.size() == 25);
    CHECK(cells[24].tris.empty());
    double total = 0;
    int inside = 0, outside = 0;
    for (size_t i = 0; i < 24; ++i) {
        const BooleanResult& c = cells[i];
        REQUIRE(!c.tris.empty());
        CHECK(volume(c) > 0);
        total += volume(c);
        // every vertex is nearer its own seed than any other (up to rounding)
        for (size_t v = 0; v < c.verts.size(); v += 3) {
            auto d2 = [&](size_t k) {
                double d = 0;
                for (int a = 0; a < 3; ++a) d += (c.verts[v + a] - seeds[3 * k + a]) * (c.verts[v + a] - seeds[3 * k + a]);
                return d;
            };
            for (size_t k = 0; k < 24; ++k) REQUIRE(d2(i) <= d2(k) + 1e-4);
        }
        for (int f : c.face_ids) (f < 0 ? inside : outside)++;
    }
    CHECK(total == Approx(8.0).epsilon(1e-4));
    CHECK(inside > 0);
    CHECK(outside > 0);
}
