// Humans (src/easy3d/core/humanoid.py, sim/crowd.py): linear blend skinning of the mannequin and
// the crowd solver's avoidance.
#pragma once

#include <vector>

namespace easy3d {

// Linear blend skinning. rest: xyz per vertex; bones / weights: `influences` per vertex; mats: a
// row-major 3x4 matrix (rotation | translation) per bone. Returns the posed xyz per vertex.
std::vector<double> skin_lbs(const std::vector<double>& rest, const std::vector<int>& bones,
                             const std::vector<double>& weights, int influences, const std::vector<double>& mats);

// Joint correctives after skinning: a vertex blended between bones a and b (amount = how much of
// the blend it sits in, 0..1) moves away from the joint's axis by 1 / cos(bend / 2), undoing the
// way linear blending pinches a bent elbow or knee. Per vertex: pair (a, b; -1 = none), amount,
// rest pivot xyz, the bone whose transform moves the pivot, and the rest limb axis xyz.
struct Correctives {
    std::vector<int> pair;
    std::vector<double> amount;
    std::vector<double> pivot;
    std::vector<int> pivot_bone;
    std::vector<double> axis;
};
void preserve_volume(std::vector<double>& posed, const Correctives& c, const std::vector<double>& mats, double strength);

}  // namespace easy3d
