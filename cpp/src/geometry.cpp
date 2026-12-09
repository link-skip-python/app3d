#include "easy3d/geometry.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <memory>
#include <stdexcept>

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
    const manifold::MeshGL g = r.GetMeshGL();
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
