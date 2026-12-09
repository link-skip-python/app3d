#include "easy3d/geometry.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <map>
#include <memory>
#include <stdexcept>
#include <thread>

#include "manifold/manifold.h"
#include "manifold/polygon.h"
#include "xatlas.h"

namespace easy3d {

namespace {

struct V3 {
    double x, y, z;
};

V3 vert(const PolyMesh& m, int v) { return {m.verts[3 * v], m.verts[3 * v + 1], m.verts[3 * v + 2]}; }

int corner_count(const PolyMesh& m) {
    int n = 0;
    for (int s : m.face_sizes) n += s;
    if (n != static_cast<int>(m.indices.size())) throw std::invalid_argument("face sizes do not add up to the indices");
    return n;
}

const char* status_text(manifold::Manifold::Error e) {
    using E = manifold::Manifold::Error;
    switch (e) {
        case E::NoError: return "no error";
        case E::NonFiniteVertex: return "a vertex is not finite";
        case E::NotManifold: return "it is not a closed manifold solid (holes, or edges shared by more than two faces)";
        case E::VertexOutOfBounds: return "an index is out of range";
        default: return "the mesh is invalid";
    }
}

manifold::MeshGL to_meshgl(const PolyMesh& m, int num_prop, int face_offset) {
    const int corners = corner_count(m);
    manifold::MeshGL g;
    g.numProp = static_cast<uint32_t>(num_prop);
    g.vertProperties.resize(static_cast<size_t>(corners) * num_prop, 0.0f);
    const bool uvs = m.corner_uvs.size() == static_cast<size_t>(corners) * 2;
    const int nverts = static_cast<int>(m.verts.size() / 3);
    std::vector<int> first(nverts, -1);
    for (int c = 0; c < corners; ++c) {   // one vertex per corner, merged back by position
        const int v = m.indices[c];
        if (v < 0 || v >= nverts) throw std::invalid_argument("vertex index out of range");
        float* p = &g.vertProperties[static_cast<size_t>(c) * num_prop];
        p[0] = static_cast<float>(m.verts[3 * v]);
        p[1] = static_cast<float>(m.verts[3 * v + 1]);
        p[2] = static_cast<float>(m.verts[3 * v + 2]);
        if (num_prop >= 5 && uvs) {
            p[3] = static_cast<float>(m.corner_uvs[2 * c]);
            p[4] = static_cast<float>(m.corner_uvs[2 * c + 1]);
        }
        if (first[v] < 0) {
            first[v] = c;
        } else {
            g.mergeFromVert.push_back(static_cast<uint32_t>(c));
            g.mergeToVert.push_back(static_cast<uint32_t>(first[v]));
        }
    }
    std::vector<int> tri_face;
    const std::vector<int> tris = triangulate_faces(m, tri_face);
    g.triVerts.assign(tris.begin(), tris.end());
    g.faceID.resize(tri_face.size());
    for (size_t t = 0; t < tri_face.size(); ++t) g.faceID[t] = static_cast<uint32_t>(tri_face[t] + face_offset);
    return g;
}

BooleanResult to_result(const manifold::MeshGL& g, bool uvs);

}  // namespace

std::vector<int> triangulate_faces(const PolyMesh& m, std::vector<int>& tri_face) {
    corner_count(m);
    std::vector<int> out;
    tri_face.clear();
    int base = 0;
    for (size_t f = 0; f < m.face_sizes.size(); ++f) {
        const int n = m.face_sizes[f];
        if (n == 3) {
            out.insert(out.end(), {base, base + 1, base + 2});
            tri_face.push_back(static_cast<int>(f));
        } else if (n > 3) {
            // Newell normal -> a 2D basis in the face's plane (counter-clockwise stays counter-clockwise)
            double nx = 0, ny = 0, nz = 0;
            for (int i = 0; i < n; ++i) {
                const V3 a = vert(m, m.indices[base + i]), b = vert(m, m.indices[base + (i + 1) % n]);
                nx += (a.y - b.y) * (a.z + b.z);
                ny += (a.z - b.z) * (a.x + b.x);
                nz += (a.x - b.x) * (a.y + b.y);
            }
            const double ln = std::sqrt(nx * nx + ny * ny + nz * nz);
            std::vector<int> tris;
            if (ln > 1e-30) {
                nx /= ln, ny /= ln, nz /= ln;
                V3 u = std::abs(nx) < 0.9 ? V3{1, 0, 0} : V3{0, 1, 0};
                const double d = u.x * nx + u.y * ny + u.z * nz;
                u = {u.x - nx * d, u.y - ny * d, u.z - nz * d};
                const double lu = std::sqrt(u.x * u.x + u.y * u.y + u.z * u.z);
                u = {u.x / lu, u.y / lu, u.z / lu};
                const V3 w{ny * u.z - nz * u.y, nz * u.x - nx * u.z, nx * u.y - ny * u.x};
                manifold::SimplePolygonIdx poly;
                for (int i = 0; i < n; ++i) {
                    const V3 p = vert(m, m.indices[base + i]);
                    poly.push_back({manifold::vec2(p.x * u.x + p.y * u.y + p.z * u.z, p.x * w.x + p.y * w.y + p.z * w.z),
                                    base + i});
                }
                try {
                    for (const manifold::ivec3& t : manifold::TriangulateIdx({poly}, -1, true))
                        tris.insert(tris.end(), {t.x, t.y, t.z});
                } catch (const std::exception&) {
                    tris.clear();
                }
            }
            if (tris.size() != static_cast<size_t>(3 * (n - 2))) {   // degenerate: a fan
                tris.clear();
                for (int i = 1; i + 1 < n; ++i) tris.insert(tris.end(), {base, base + i, base + i + 1});
            }
            out.insert(out.end(), tris.begin(), tris.end());
            for (size_t t = 0; t < tris.size() / 3; ++t) tri_face.push_back(static_cast<int>(f));
        }
        base += n;
    }
    return out;
}

BooleanResult mesh_boolean(const PolyMesh& a, const PolyMesh& b, BooleanOp op) {
    const bool uvs = !a.corner_uvs.empty() || !b.corner_uvs.empty();
    const int num_prop = uvs ? 5 : 3;
    manifold::Manifold ma(to_meshgl(a, num_prop, 0));
    if (ma.Status() != manifold::Manifold::Error::NoError)
        throw std::runtime_error(std::string("the first object cannot be used: ") + status_text(ma.Status()));
    manifold::Manifold mb(to_meshgl(b, num_prop, static_cast<int>(a.face_sizes.size())));
    if (mb.Status() != manifold::Manifold::Error::NoError)
        throw std::runtime_error(std::string("the cutter cannot be used: ") + status_text(mb.Status()));
    const manifold::OpType kind = op == BooleanOp::Union        ? manifold::OpType::Add
                               : op == BooleanOp::Difference ? manifold::OpType::Subtract
                                                             : manifold::OpType::Intersect;
    manifold::Manifold r = ma.Boolean(mb, kind);
    if (r.Status() != manifold::Manifold::Error::NoError)
        throw std::runtime_error(std::string("the boolean failed: ") + status_text(r.Status()));
    return to_result(r.GetMeshGL(), uvs);
}

namespace {

BooleanResult to_result(const manifold::MeshGL& g, bool uvs) {
    const size_t nv = g.NumVert();
    // vertices split for UV seams share a position: map them to one
    std::vector<uint32_t> canon(nv);
    for (size_t i = 0; i < nv; ++i) canon[i] = static_cast<uint32_t>(i);
    for (size_t k = 0; k < g.mergeFromVert.size(); ++k) canon[g.mergeFromVert[k]] = g.mergeToVert[k];
    std::vector<int> index(nv, -1);
    BooleanResult out;
    for (size_t i = 0; i < nv; ++i) {
        const uint32_t c = canon[i];
        if (index[c] < 0) {
            index[c] = static_cast<int>(out.verts.size() / 3);
            for (int k = 0; k < 3; ++k) out.verts.push_back(g.vertProperties[c * g.numProp + k]);
        }
        index[i] = index[c];
    }
    const size_t nt = g.NumTri();
    out.tris.reserve(nt * 3);
    for (size_t t = 0; t < nt; ++t) {
        for (int k = 0; k < 3; ++k) {
            const uint32_t v = g.triVerts[3 * t + k];
            out.tris.push_back(index[v]);
            if (uvs) {
                out.tri_uvs.push_back(g.vertProperties[v * g.numProp + 3]);
                out.tri_uvs.push_back(g.vertProperties[v * g.numProp + 4]);
            }
        }
        out.face_ids.push_back(t < g.faceID.size() ? static_cast<int>(g.faceID[t]) : -1);
    }
    return out;
}

}  // namespace

std::vector<BooleanResult> voronoi_fracture(const PolyMesh& m, const std::vector<double>& seeds, int threads) {
    const bool uvs = !m.corner_uvs.empty();
    const int num_prop = uvs ? 5 : 3;
    const manifold::MeshGL source = to_meshgl(m, num_prop, 0);
    const uint32_t surface_id = manifold::Manifold::ReserveIDs(1);
    manifold::Manifold probe = manifold::Manifold(source);
    if (probe.Status() != manifold::Manifold::Error::NoError)
        throw std::runtime_error(std::string("the object cannot be fractured: ") + status_text(probe.Status()));
    const manifold::Box box = probe.BoundingBox();
    const manifold::vec3 pad = (box.max - box.min) * 0.05 + manifold::vec3(1e-3);
    const manifold::vec3 lo = box.min - pad, hi = box.max + pad;
    const size_t n = seeds.size() / 3;
    auto seed = [&](size_t i) { return manifold::vec3(seeds[3 * i], seeds[3 * i + 1], seeds[3 * i + 2]); };

    std::vector<BooleanResult> cells(n);
    std::atomic<size_t> next{0};
    auto work = [&] {
        // each thread its own copy: Manifold's lazy CSG nodes are not shared across threads
        const manifold::Manifold solid = manifold::Manifold(source).AsOriginal(static_cast<int>(surface_id));
        std::vector<std::pair<double, size_t>> order;
        for (size_t i; (i = next.fetch_add(1)) < n;) {
            const manifold::vec3 si = seed(i);
            order.clear();
            for (size_t j = 0; j < n; ++j)
                if (j != i) order.push_back({manifold::la::length2(seed(j) - si), j});
            std::sort(order.begin(), order.end());
            manifold::Manifold cell = manifold::Manifold::Cube(hi - lo).Translate(lo);
            for (const auto& [d2, j] : order) {
                // a bisector farther than the cell's farthest corner cannot cut it
                const manifold::Box b = cell.BoundingBox();
                double reach = 0;
                for (int c = 0; c < 8; ++c) {
                    const manifold::vec3 corner((c & 1) ? b.max.x : b.min.x, (c & 2) ? b.max.y : b.min.y,
                                                (c & 4) ? b.max.z : b.min.z);
                    reach = std::max(reach, manifold::la::length2(corner - si));
                }
                if (d2 > 4.0 * reach) break;
                const manifold::vec3 sj = seed(j), nrm = si - sj;
                if (manifold::la::length2(nrm) < 1e-20) continue;   // duplicate seed: first one wins
                cell = cell.TrimByPlane(nrm, manifold::la::dot(manifold::la::normalize(nrm), (si + sj) * 0.5));
                if (cell.IsEmpty()) break;
            }
            if (cell.IsEmpty()) continue;
            const manifold::Manifold piece = solid ^ cell;
            if (piece.Status() != manifold::Manifold::Error::NoError || piece.IsEmpty()) continue;
            const manifold::MeshGL g = piece.GetMeshGL();
            BooleanResult r = to_result(g, uvs);
            for (size_t run = 0; run < g.runOriginalID.size(); ++run) {
                const bool surface = g.runOriginalID[run] == surface_id;
                for (uint32_t t = g.runIndex[run] / 3; t < g.runIndex[run + 1] / 3; ++t)
                    r.face_ids[t] = surface ? std::max(r.face_ids[t], 0) : -1;
            }
            cells[i] = std::move(r);
        }
    };
    const int count = std::max(1, std::min<int>(threads > 0 ? threads : static_cast<int>(std::thread::hardware_concurrency()),
                                                static_cast<int>(n)));
    std::vector<std::thread> pool;
    for (int t = 1; t < count; ++t) pool.emplace_back(work);
    work();
    for (auto& t : pool) t.join();
    return cells;
}

UnwrapResult uv_unwrap(const PolyMesh& m, int padding, int resolution) {
    const int corners = corner_count(m);
    std::vector<float> pos(m.verts.size());
    std::transform(m.verts.begin(), m.verts.end(), pos.begin(), [](double x) { return static_cast<float>(x); });
    std::vector<uint32_t> idx(m.indices.begin(), m.indices.end());
    std::vector<uint8_t> counts;
    for (int s : m.face_sizes) {
        if (s < 3 || s > 255) throw std::invalid_argument("faces must have 3 to 255 corners to unwrap");
        counts.push_back(static_cast<uint8_t>(s));
    }
    struct Del {
        void operator()(xatlas::Atlas* a) const { xatlas::Destroy(a); }
    };
    std::unique_ptr<xatlas::Atlas, Del> atlas(xatlas::Create());
    xatlas::MeshDecl decl;
    decl.vertexPositionData = pos.data();
    decl.vertexCount = static_cast<uint32_t>(pos.size() / 3);
    decl.vertexPositionStride = sizeof(float) * 3;
    decl.indexData = idx.data();
    decl.indexCount = static_cast<uint32_t>(idx.size());
    decl.indexFormat = xatlas::IndexFormat::UInt32;
    decl.faceVertexCount = counts.data();
    decl.faceCount = static_cast<uint32_t>(counts.size());
    if (xatlas::AddMesh(atlas.get(), decl) != xatlas::AddMeshError::Success)
        throw std::runtime_error("xatlas rejected the mesh");
    xatlas::ChartOptions co;
    xatlas::PackOptions po;
    po.padding = static_cast<uint32_t>(std::max(0, padding));
    po.resolution = static_cast<uint32_t>(std::max(0, resolution));
    po.bilinear = true;
    xatlas::Generate(atlas.get(), co, po);
    UnwrapResult out;
    out.width = static_cast<int>(atlas->width);
    out.height = static_cast<int>(atlas->height);
    out.charts = static_cast<int>(atlas->chartCount);
    out.corner_uvs.assign(static_cast<size_t>(corners) * 2, 0.0);
    if (atlas->meshCount < 1 || out.width <= 0 || out.height <= 0) return out;
    const xatlas::Mesh& om = atlas->meshes[0];
    for (int c = 0; c < corners && c < static_cast<int>(om.indexCount); ++c) {
        const xatlas::Vertex& v = om.vertexArray[om.indexArray[c]];
        out.corner_uvs[2 * c] = v.uv[0] / out.width;
        out.corner_uvs[2 * c + 1] = 1.0 - v.uv[1] / out.height;
    }
    return out;
}

}  // namespace easy3d

// =============================================================================================
// Voxel remesh
// =============================================================================================
namespace easy3d {
namespace {

struct P3 {
    double x, y, z;
};
P3 sub3(P3 a, P3 b) { return {a.x - b.x, a.y - b.y, a.z - b.z}; }
double dot3(P3 a, P3 b) { return a.x * b.x + a.y * b.y + a.z * b.z; }
P3 mad3(P3 a, P3 b, double s) { return {a.x + b.x * s, a.y + b.y * s, a.z + b.z * s}; }

// Squared distance from q to triangle abc (Ericson 5.1.5)
double tri_dist2(P3 q, P3 a, P3 b, P3 c) {
    P3 ab = sub3(b, a), ac = sub3(c, a), ap = sub3(q, a), pt;
    double d1 = dot3(ab, ap), d2 = dot3(ac, ap);
    if (d1 <= 0 && d2 <= 0) {
        pt = a;
    } else {
        P3 bp = sub3(q, b);
        double d3 = dot3(ab, bp), d4 = dot3(ac, bp);
        if (d3 >= 0 && d4 <= d3) {
            pt = b;
        } else {
            double vc = d1 * d4 - d3 * d2;
            if (vc <= 0 && d1 >= 0 && d3 <= 0) {
                pt = mad3(a, ab, d1 / (d1 - d3));
            } else {
                P3 cp = sub3(q, c);
                double d5 = dot3(ab, cp), d6 = dot3(ac, cp);
                if (d6 >= 0 && d5 <= d6) {
                    pt = c;
                } else {
                    double vb = d5 * d2 - d1 * d6;
                    if (vb <= 0 && d2 >= 0 && d6 <= 0) {
                        pt = mad3(a, ac, d2 / (d2 - d6));
                    } else {
                        double va = d3 * d6 - d5 * d4;
                        if (va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0) {
                            pt = mad3(b, sub3(c, b), (d4 - d3) / ((d4 - d3) + (d5 - d6)));
                        } else {
                            double den = 1.0 / (va + vb + vc);
                            pt = mad3(mad3(a, ab, vb * den), ac, vc * den);
                        }
                    }
                }
            }
        }
    }
    P3 d = sub3(q, pt);
    return dot3(d, d);
}

}  // namespace

BooleanResult voxel_remesh(const PolyMesh& m, double voxel, double /*adaptivity*/) {
    if (!(voxel > 0)) throw std::invalid_argument("voxel size must be positive");
    std::vector<int> tri_face;
    const std::vector<int> corner_tris = triangulate_faces(m, tri_face);
    const size_t nt = corner_tris.size() / 3;
    if (nt == 0) throw std::invalid_argument("the mesh has no faces");
    auto vert = [&](size_t t, int k) {
        const size_t v = static_cast<size_t>(m.indices[static_cast<size_t>(corner_tris[3 * t + static_cast<size_t>(k)])]);
        return P3{m.verts[3 * v], m.verts[3 * v + 1], m.verts[3 * v + 2]};
    };
    // closed check: every edge used by exactly two triangles, in opposite directions
    {
        std::vector<std::pair<long long, int>> edges;
        edges.reserve(nt * 3);
        for (size_t t = 0; t < nt; ++t)
            for (int k = 0; k < 3; ++k) {
                long long a = m.indices[static_cast<size_t>(corner_tris[3 * t + static_cast<size_t>(k)])];
                long long b = m.indices[static_cast<size_t>(corner_tris[3 * t + static_cast<size_t>((k + 1) % 3)])];
                edges.push_back({std::min(a, b) * 4000000000LL + std::max(a, b), a < b ? 1 : -1});
            }
        std::sort(edges.begin(), edges.end());
        for (size_t i = 0; i < edges.size();) {
            size_t j = i;
            int sum = 0;
            while (j < edges.size() && edges[j].first == edges[i].first) sum += edges[j++].second;
            if (j - i != 2 || sum != 0)
                throw std::runtime_error("voxel remesh needs a closed mesh (no holes or loose edges)");
            i = j;
        }
    }
    double lo[3] = {1e300, 1e300, 1e300}, hi[3] = {-1e300, -1e300, -1e300};
    for (size_t i = 0; i + 2 < m.verts.size(); i += 3)
        for (int k = 0; k < 3; ++k) {
            lo[k] = std::min(lo[k], m.verts[i + static_cast<size_t>(k)]);
            hi[k] = std::max(hi[k], m.verts[i + static_cast<size_t>(k)]);
        }
    int n[3];
    double total = 1;
    for (int k = 0; k < 3; ++k) {
        lo[k] -= 2 * voxel;
        hi[k] += 2 * voxel;
        n[k] = static_cast<int>(std::ceil((hi[k] - lo[k]) / voxel)) + 1;
        hi[k] = lo[k] + (n[k] - 1) * voxel;
        total *= n[k];
    }
    if (total > 300.0 * 300.0 * 300.0)
        throw std::runtime_error("voxel size too small for this object (over 27 million voxels); use a larger one");
    const size_t nx = static_cast<size_t>(n[0]), ny = static_cast<size_t>(n[1]), nz = static_cast<size_t>(n[2]);
    auto at = [&](size_t i, size_t j, size_t k) { return (k * ny + j) * nx + i; };
    const double band = 2.0 * voxel;
    std::vector<float> dist(nx * ny * nz, static_cast<float>(band));
    // narrow band of exact distances
    for (size_t t = 0; t < nt; ++t) {
        P3 a = vert(t, 0), b = vert(t, 1), c = vert(t, 2);
        int r0[3], r1[3];
        const double pa[3] = {a.x, a.y, a.z}, pb[3] = {b.x, b.y, b.z}, pc[3] = {c.x, c.y, c.z};
        for (int k = 0; k < 3; ++k) {
            double mn = std::min({pa[k], pb[k], pc[k]}) - band, mx = std::max({pa[k], pb[k], pc[k]}) + band;
            r0[k] = std::max(0, static_cast<int>(std::floor((mn - lo[k]) / voxel)));
            r1[k] = std::min(n[k] - 1, static_cast<int>(std::ceil((mx - lo[k]) / voxel)));
        }
        for (int k = r0[2]; k <= r1[2]; ++k)
            for (int j = r0[1]; j <= r1[1]; ++j)
                for (int i = r0[0]; i <= r1[0]; ++i) {
                    P3 q{lo[0] + i * voxel, lo[1] + j * voxel, lo[2] + k * voxel};
                    float d = static_cast<float>(std::sqrt(tri_dist2(q, a, b, c)));
                    float& cell = dist[at(static_cast<size_t>(i), static_cast<size_t>(j), static_cast<size_t>(k))];
                    if (d < cell) cell = d;
                }
    }
    // inside / outside: crossings of a vertical line through each column (parity)
    std::vector<std::vector<int>> bins(nx * ny);
    for (size_t t = 0; t < nt; ++t) {
        P3 a = vert(t, 0), b = vert(t, 1), c = vert(t, 2);
        int i0 = std::max(0, static_cast<int>(std::floor((std::min({a.x, b.x, c.x}) - lo[0]) / voxel)));
        int i1 = std::min(n[0] - 1, static_cast<int>(std::ceil((std::max({a.x, b.x, c.x}) - lo[0]) / voxel)));
        int j0 = std::max(0, static_cast<int>(std::floor((std::min({a.y, b.y, c.y}) - lo[1]) / voxel)));
        int j1 = std::min(n[1] - 1, static_cast<int>(std::ceil((std::max({a.y, b.y, c.y}) - lo[1]) / voxel)));
        for (int j = j0; j <= j1; ++j)
            for (int i = i0; i <= i1; ++i) bins[static_cast<size_t>(j) * nx + static_cast<size_t>(i)].push_back(static_cast<int>(t));
    }
    const double jx = voxel * 1.3e-5, jy = voxel * 2.7e-5;   // dodge edges and vertices exactly on a column
    std::vector<double> zs;
    for (size_t j = 0; j < ny; ++j)
        for (size_t i = 0; i < nx; ++i) {
            const double x = lo[0] + static_cast<double>(i) * voxel + jx, y = lo[1] + static_cast<double>(j) * voxel + jy;
            zs.clear();
            for (int t : bins[j * nx + i]) {
                P3 a = vert(static_cast<size_t>(t), 0), b = vert(static_cast<size_t>(t), 1), c = vert(static_cast<size_t>(t), 2);
                double d = (b.x - a.x) * (c.y - a.y) - (c.x - a.x) * (b.y - a.y);
                if (std::abs(d) < 1e-30) continue;
                double u = ((b.x - x) * (c.y - y) - (c.x - x) * (b.y - y)) / d;
                double v = ((c.x - x) * (a.y - y) - (a.x - x) * (c.y - y)) / d;
                double w = 1.0 - u - v;
                if (u < 0 || v < 0 || w < 0) continue;
                zs.push_back(u * a.z + v * b.z + w * c.z);
            }
            std::sort(zs.begin(), zs.end());
            size_t below = 0;
            for (size_t k = 0; k < nz; ++k) {
                const double z = lo[2] + static_cast<double>(k) * voxel;
                while (below < zs.size() && zs[below] < z) ++below;
                if (below % 2 == 1) dist[at(i, j, k)] = -dist[at(i, j, k)];   // negative = inside here
            }
        }
    auto sdf = [&](manifold::vec3 p) -> double {
        double f[3] = {(p.x - lo[0]) / voxel, (p.y - lo[1]) / voxel, (p.z - lo[2]) / voxel};
        size_t c0[3];
        double w[3];
        for (int k = 0; k < 3; ++k) {
            double g = std::clamp(f[k], 0.0, static_cast<double>(n[k] - 1) - 1e-9);
            c0[k] = static_cast<size_t>(g);
            w[k] = g - static_cast<double>(c0[k]);
        }
        double s = 0;
        for (int dz = 0; dz < 2; ++dz)
            for (int dy = 0; dy < 2; ++dy)
                for (int dx = 0; dx < 2; ++dx) {
                    size_t i = std::min(c0[0] + static_cast<size_t>(dx), nx - 1);
                    size_t j = std::min(c0[1] + static_cast<size_t>(dy), ny - 1);
                    size_t k = std::min(c0[2] + static_cast<size_t>(dz), nz - 1);
                    s += (dx ? w[0] : 1 - w[0]) * (dy ? w[1] : 1 - w[1]) * (dz ? w[2] : 1 - w[2]) * dist[at(i, j, k)];
                }
        return -s;   // Manifold: positive inside
    };
    manifold::Box box(manifold::vec3(lo[0], lo[1], lo[2]), manifold::vec3(hi[0], hi[1], hi[2]));
    manifold::Manifold r = manifold::Manifold::LevelSet(sdf, box, voxel, 0.0, -1, false);
    if (r.Status() != manifold::Manifold::Error::NoError)
        throw std::runtime_error(std::string("voxel remesh failed: ") + status_text(r.Status()));
    const manifold::MeshGL g = r.GetMeshGL();
    BooleanResult out;
    std::vector<uint32_t> canon(g.NumVert());
    for (size_t i = 0; i < canon.size(); ++i) canon[i] = static_cast<uint32_t>(i);
    for (size_t k = 0; k < g.mergeFromVert.size(); ++k) canon[g.mergeFromVert[k]] = g.mergeToVert[k];
    std::vector<int> index(canon.size(), -1);
    for (size_t i = 0; i < canon.size(); ++i) {
        const uint32_t c = canon[i];
        if (index[c] < 0) {
            index[c] = static_cast<int>(out.verts.size() / 3);
            for (int k = 0; k < 3; ++k) out.verts.push_back(g.vertProperties[c * g.numProp + static_cast<uint32_t>(k)]);
        }
        index[i] = index[c];
    }
    out.tris.reserve(g.triVerts.size());
    for (uint32_t v : g.triVerts) out.tris.push_back(index[v]);
    return out;
}

}  // namespace easy3d
