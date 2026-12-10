// Humans: skinning and crowd avoidance (see human.hpp).
#include "easy3d/human.hpp"

#include <algorithm>
#include <cmath>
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

void preserve_volume(std::vector<double>& posed, const Correctives& c, const std::vector<double>& mats, double strength) {
    const size_t n = posed.size() / 3;
    const size_t nb = mats.size() / 12;
    if (c.pair.size() != 2 * n || c.amount.size() != n || c.pivot.size() != 3 * n || c.pivot_bone.size() != n ||
        c.axis.size() != 3 * n)
        throw std::invalid_argument("preserve_volume: corrective data does not match the vertices");
    auto rot = [&](int b, const double* v, double* out) {
        const double* m = &mats[12 * b];
        out[0] = m[0] * v[0] + m[1] * v[1] + m[2] * v[2];
        out[1] = m[4] * v[0] + m[5] * v[1] + m[6] * v[2];
        out[2] = m[8] * v[0] + m[9] * v[1] + m[10] * v[2];
    };
    for (size_t i = 0; i < n; ++i) {
        const int a = c.pair[2 * i], b = c.pair[2 * i + 1], p = c.pivot_bone[i];
        const double amt = c.amount[i] * strength;
        if (a < 0 || b < 0 || p < 0 || amt <= 0.0 || static_cast<size_t>(std::max({a, b, p})) >= nb) continue;
        const double* A = &mats[12 * a];
        const double* B = &mats[12 * b];
        double tr = 0;   // trace(Ra^T Rb)
        for (int r = 0; r < 3; ++r)
            for (int k = 0; k < 3; ++k) tr += A[4 * r + k] * B[4 * r + k];
        const double cos_bend = std::clamp((tr - 1.0) * 0.5, -1.0, 1.0);
        const double half = std::sqrt(std::max(0.0, (1.0 + cos_bend) * 0.5));   // cos(bend / 2)
        if (half > 0.9999) continue;
        const double grow = 1.0 + amt * (1.0 / std::max(half, 0.62) - 1.0);
        const double* pv = &c.pivot[3 * i];
        double pp[3];
        rot(p, pv, pp);
        const double* M = &mats[12 * p];
        pp[0] += M[3], pp[1] += M[7], pp[2] += M[11];
        double da[3], db[3];
        rot(a, &c.axis[3 * i], da);
        rot(b, &c.axis[3 * i], db);
        double d[3] = {da[0] + db[0], da[1] + db[1], da[2] + db[2]};
        const double dl = std::sqrt(d[0] * d[0] + d[1] * d[1] + d[2] * d[2]);
        if (dl < 1e-9) continue;
        d[0] /= dl, d[1] /= dl, d[2] /= dl;
        double off[3] = {posed[3 * i] - pp[0], posed[3 * i + 1] - pp[1], posed[3 * i + 2] - pp[2]};
        const double along = off[0] * d[0] + off[1] * d[1] + off[2] * d[2];
        for (int k = 0; k < 3; ++k) posed[3 * i + k] = pp[k] + along * d[k] + (off[k] - along * d[k]) * grow;
    }
}

}  // namespace easy3d
