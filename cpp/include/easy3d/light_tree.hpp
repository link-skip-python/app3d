// Light BVH for many-light sampling in the path tracer (after pbrt-v4's BVHLightSampler).
//
// Every point, spot and area light gets bounds: a box, its power, and a cone of the directions it
// emits along (axis w, spread theta_o, plus theta_e beyond which nothing is emitted). Nodes merge
// their children's bounds. At a shading point the shader walks from the root, choosing a child
// in proportion to an importance that never undercounts what the lights below can deliver
// (distance to the box, the angle the box subtends, the emission cone, the receiver's normal), so
// thousands of lights cost a few steps per sample. Each light's path from the root ("bit trail",
// bit k = the child taken at depth k) lets the shader recompute the probability of picking it for
// MIS. Suns and the environment are not in the tree: they are picked beside its root.
#pragma once

#include <cstdint>
#include <vector>

#include "easy3d/math.hpp"
#include "easy3d/vk_viewport.hpp"

namespace easy3d {

struct LightBounds {
    Vec3 lo{0, 0, 0}, hi{0, 0, 0};
    double phi = 0;          // power (luminance-weighted watts)
    Vec3 w{0, 0, 1};         // emission cone axis
    double cos_o = 1;        // cos(theta_o): spread of the emitters' normals around w
    double cos_e = 0;        // cos(theta_e): how far past theta_o emission reaches
    bool two_sided = false;
};

struct LightTreeNode {
    LightBounds b;
    int child[2] = {-1, -1};
    int light = -1;          // >= 0 at a leaf: index into the light list
};

struct LightTree {
    std::vector<LightTreeNode> nodes;   // nodes[0] is the root; empty without finite lights
    std::vector<uint32_t> trail;         // per light (index into the input list); suns: 0
    int depth = 0;
};

// Bounds of a point / spot / area light (suns: phi 0). Power matches the GPU packing: luminance of
// the colour times the light's power.
LightBounds light_bounds(const Light& l);
LightBounds merge(const LightBounds& a, const LightBounds& b);

// Builds over the non-sun lights (balanced median splits along the widest centroid axis, so the
// depth stays below 32 for any light count the GPU can hold).
LightTree build_light_tree(const std::vector<Light>& lights);

// The importance of a node's bounds for a point p with receiver normal n (n = 0: a volume point).
// Mirrors importance() in pathtrace.comp.
double light_importance(const LightBounds& b, const Vec3& p, const Vec3& n);

// Probability that the tree walk from the root picks light `index` at p (CPU reference for tests).
double light_tree_pmf(const LightTree& t, int index, const Vec3& p, const Vec3& n);

}  // namespace easy3d
