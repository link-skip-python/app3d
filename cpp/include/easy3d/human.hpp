// Humans (src/easy3d/core/humanoid.py, sim/crowd.py): linear blend skinning of the mannequin and
// the crowd solver's avoidance.
#pragma once

#include <vector>

namespace easy3d {

// Linear blend skinning. rest: xyz per vertex; bones / weights: `influences` per vertex; mats: a
// row-major 3x4 matrix (rotation | translation) per bone. Returns the posed xyz per vertex.
std::vector<double> skin_lbs(const std::vector<double>& rest, const std::vector<int>& bones,
                             const std::vector<double>& weights, int influences, const std::vector<double>& mats);

}  // namespace easy3d
