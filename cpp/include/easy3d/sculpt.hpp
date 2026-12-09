// Sculpting: brush dabs on a polygon mesh's vertices, plus ray / closest-point queries to place them.
// The mesh's topology is fixed for the life of a SculptMesh; only positions (and the mask) change.
#pragma once

#include <cstdint>
#include <vector>

#include "easy3d/geometry.hpp"
#include "easy3d/math.hpp"

namespace easy3d {

enum class SculptBrush {
    Draw = 0,     // push along the area normal
    Clay,         // build up towards a plane above the surface
    Crease,       // draw + pinch: sharp grooves (inverted: ridges)
    Smooth,       // relax towards the neighbours' average
    Flatten,      // pull onto the area plane
    Grab,         // drag what was under the brush when the stroke began (grab_begin / grab_update)
    Inflate,      // push along each vertex's own normal
    SnakeHook,    // drag along the stroke, picking up what the brush passes over (snake)
    Mask,         // paint the mask (1 = frozen); inverted clears it
    Pinch,        // pull towards the brush centre, in the area plane
    Scrape,       // flatten only what sticks out above the plane
    Fill,         // flatten only what lies below the plane
};

struct SculptHit {
    bool hit = false;
    double t = 0;
    Vec3 position, normal;
    int face = -1;                     // source polygon
};

class SculptMesh {
public:
    explicit SculptMesh(const PolyMesh& m);

    int vertex_count() const { return static_cast<int>(p_.size()); }
    SculptHit raycast(const Vec3& origin, const Vec3& dir) const;
    SculptHit closest_point(const Vec3& q) const;   // t = distance

    // One dab of `brush` at `center`; returns the indices of vertices that moved (or whose mask changed).
    std::vector<int> dab(SculptBrush brush, const Vec3& center, double radius, double strength, bool invert);
    void grab_begin(const Vec3& center, double radius);
    std::vector<int> grab_update(const Vec3& delta, double strength);   // delta from the begin centre
    std::vector<int> snake(const Vec3& from, const Vec3& to, double radius, double strength);

    // Vertices within `radius` of `center` and their falloff (1 at the centre, 0 at the rim; mask ignored).
    void brush_weights(const Vec3& center, double radius, std::vector<int>& idx, std::vector<double>& w) const;

    // Texture painting. set_uvs: u, v per polygon corner (as in the PolyMesh given to the constructor).
    // paint_texture paints the RGBA8 image (top row first, w x h) where the surface lies within
    // `radius` of `center`: texels are found by rasterising each triangle in UV space (one texel of
    // dilation hides seams) and weighted by the falloff of their 3D distance. blend: 0 mix, 1 add,
    // 2 subtract, 3 multiply, 4 lighten, 5 darken; soften blurs instead of painting `rgba`.
    // Returns the number of texels changed.
    void set_uvs(const std::vector<double>& corner_uvs);
    bool has_uvs() const { return !uv_.empty(); }
    int paint_texture(const Vec3& center, double radius, const double rgba[4], double strength, int blend,
                      bool soften, uint8_t* pixels, int w, int h) const;

    std::vector<double> positions(const std::vector<int>& idx) const;   // xyz per index; all if empty
    void set_positions(const std::vector<int>& idx, const std::vector<double>& xyz);
    std::vector<float>& mask() { return mask_; }

    Vec3 vertex_normal(int v) const;

private:
    struct Area {
        std::vector<int> idx;
        std::vector<double> w;          // falloff * (1 - mask)
        Vec3 center, normal;
    };
    Area gather(const Vec3& c, double radius) const;
    Vec3 tri_normal(int t) const;

    std::vector<Vec3> p_;
    std::vector<int> tris_;              // 3 per triangle
    std::vector<int> tri_face_;
    std::vector<int> tri_corner_;        // polygon corner of each triangle vertex
    std::vector<double> uv_;             // u, v per polygon corner (texture painting)
    std::vector<int> vt_start_, vt_;     // vertex -> triangles (CSR)
    std::vector<int> nb_start_, nb_;     // vertex -> polygon-edge neighbours (CSR)
    std::vector<float> mask_;

    std::vector<int> grab_idx_;
    std::vector<double> grab_w_;
    std::vector<Vec3> grab_orig_;
};

}  // namespace easy3d
