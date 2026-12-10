// Humans: skinning and crowd avoidance (see human.hpp).
#include "easy3d/human.hpp"

#include <stdexcept>

namespace easy3d {

std::vector<double> skin_lbs(const std::vector<double>& rest, const std::vector<int>& bones,
                             const std::vector<double>& weights, int influences, const std::vector<double>& mats) {
    if (influences < 1) throw std::invalid_argument("skin_lbs: influences must be at least 1");
    const size_t n = rest.size() / 3;
    const size_t nb = mats.size() / 12;
    if (bones.size() != n * influences || weights.size() != n * influences)
        throw std::invalid_argument("skin_lbs: bones and weights need `influences` entries per vertex");
    std::vector<double> out(n * 3, 0.0);
    for (size_t i = 0; i < n; ++i) {
        const double x = rest[3 * i], y = rest[3 * i + 1], z = rest[3 * i + 2];
        double ox = 0, oy = 0, oz = 0, wsum = 0;
        for (int k = 0; k < influences; ++k) {
            const double w = weights[i * influences + k];
            const int b = bones[i * influences + k];
            if (w <= 0.0 || b < 0 || static_cast<size_t>(b) >= nb) continue;
            const double* m = &mats[12 * b];
            ox += w * (m[0] * x + m[1] * y + m[2] * z + m[3]);
            oy += w * (m[4] * x + m[5] * y + m[6] * z + m[7]);
            oz += w * (m[8] * x + m[9] * y + m[10] * z + m[11]);
            wsum += w;
        }
        if (wsum <= 0.0) {
            ox = x, oy = y, oz = z;
        } else if (wsum != 1.0) {
            ox /= wsum, oy /= wsum, oz /= wsum;
        }
        out[3 * i] = ox, out[3 * i + 1] = oy, out[3 * i + 2] = oz;
    }
    return out;
}

}  // namespace easy3d
