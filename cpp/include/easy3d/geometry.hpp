// Mesh algorithms backed by vendored libraries: exact-ish booleans (Manifold) and automatic UV
// unwrapping (xatlas). Meshes cross the boundary as polygon soups so Easy3D's n-gons and per-corner
// UVs survive.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace easy3d {

struct PolyMesh {
    std::vector<double> verts;        // x, y, z per vertex
    std::vector<int> face_sizes;      // corners per face
    std::vector<int> indices;         // vertex index per corner, faces one after another
    std::vector<double> corner_uvs;   // u, v per corner (empty: no UVs)
};

struct BooleanResult {
    std::vector<double> verts;        // x, y, z (vertices at one position are shared)
    std::vector<int> tris;            // 3 per triangle
    std::vector<double> tri_uvs;      // u, v per triangle corner (empty without UVs)
    std::vector<int> face_ids;        // per triangle: the source face (b's faces after a's)
};

enum class BooleanOp { Union = 0, Difference = 1, Intersect = 2 };

// Triangles (corner indices into m.indices) of every face; `tri_face` gets each one's face.
std::vector<int> triangulate_faces(const PolyMesh& m, std::vector<int>& tri_face);

// a op b. Throws std::runtime_error if an input is not a closed manifold solid.
BooleanResult mesh_boolean(const PolyMesh& a, const PolyMesh& b, BooleanOp op);

// Voronoi pre-fracture: the solid split into the cells around `seeds` (x, y, z each). One result per
// seed, in seed order (empty where the cell misses the solid); face_ids is -1 on the new inside faces and the source
// face (or 0 when unknown) elsewhere. `threads` 0 = one per core. Throws if the mesh is not a closed solid.
std::vector<BooleanResult> voronoi_fracture(const PolyMesh& m, const std::vector<double>& seeds, int threads = 0);

struct UnwrapResult {
    std::vector<double> corner_uvs;   // u, v per corner of the input, in [0, 1]
    int charts = 0;
    int width = 0, height = 0;        // atlas size in texels
};

// Charts + packing (xatlas). `padding` in texels, `resolution` 0 = automatic.
UnwrapResult uv_unwrap(const PolyMesh& m, int padding = 2, int resolution = 1024);

// Voxel remesh: the solid enclosed by a closed mesh, rebuilt as an even triangle mesh with edges
// about `voxel` long (signed distance on a grid, meshed by Manifold's level set). Result: verts and
// tris of a BooleanResult (no UVs). Throws if the grid would be too large.
BooleanResult voxel_remesh(const PolyMesh& m, double voxel, double adaptivity = 0.0);

}  // namespace easy3d
