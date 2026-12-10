// Procedural volumes: soft puffs (dust, smoke) splatted into a dense block, in the same form as an
// OpenVDB read (easy3d/vdb.hpp), so the path tracer's grid volumes render them unchanged.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <stdexcept>
#include <thread>

#include "easy3d/vdb.hpp"

namespace easy3d {

namespace {

uint32_t hash3(int x, int y, int z, uint32_t seed) {
    uint32_t h = seed * 0x9E3779B1u;
    h ^= static_cast<uint32_t>(x) * 0x85EBCA77u;
    h = (h << 13) | (h >> 19);
    h ^= static_cast<uint32_t>(y) * 0xC2B2AE3Du;
    h = (h << 13) | (h >> 19);
    h ^= static_cast<uint32_t>(z) * 0x27D4EB2Fu;
    h ^= h >> 15;
    h *= 0x2C1B3C6Du;
    h ^= h >> 12;
    h *= 0x297A2D39u;
    h ^= h >> 15;
    return h;
}

double lattice(int x, int y, int z, uint32_t seed) { return (hash3(x, y, z, seed) & 0xFFFFFF) / double(0xFFFFFF); }

double smooth(double t) { return t * t * t * (t * (t * 6 - 15) + 10); }

// Value noise in [0, 1], quintic-smoothed trilinear.
double value_noise(double x, double y, double z, uint32_t seed) {
    const double fx = std::floor(x), fy = std::floor(y), fz = std::floor(z);
    const int ix = int(fx), iy = int(fy), iz = int(fz);
    const double tx = smooth(x - fx), ty = smooth(y - fy), tz = smooth(z - fz);
    double c[2][2];
    for (int dz = 0; dz < 2; ++dz)
        for (int dy = 0; dy < 2; ++dy) {
            const double a = lattice(ix, iy + dy, iz + dz, seed), b = lattice(ix + 1, iy + dy, iz + dz, seed);
            c[dz][dy] = a + (b - a) * tx;
        }
    const double lo = c[0][0] + (c[0][1] - c[0][0]) * ty, hi = c[1][0] + (c[1][1] - c[1][0]) * ty;
    return lo + (hi - lo) * tz;
}

double fbm(double x, double y, double z, uint32_t seed) {
    double sum = 0.0, amp = 0.5, norm = 0.0;
    for (int o = 0; o < 4; ++o) {
        sum += amp * value_noise(x, y, z, seed + uint32_t(o) * 101u);
        norm += amp;
        x *= 2.03;
        y *= 2.03;
        z *= 2.03;
        amp *= 0.5;
    }
    return sum / norm;
}

}  // namespace

VdbVolume splat_puffs(const std::vector<double>& puffs, double voxel, double noise, uint32_t seed, int max_resolution,
                      double noise_scale) {
    if (puffs.size() % 5 != 0) throw std::invalid_argument("puffs: x, y, z, radius, density per puff");
    if (!(voxel > 0.0)) throw std::invalid_argument("voxel must be above 0");
    VdbVolume v;
    v.name = "density";
    const size_t n = puffs.size() / 5;
    double lo[3] = {1e300, 1e300, 1e300}, hi[3] = {-1e300, -1e300, -1e300};
    for (size_t i = 0; i < n; ++i) {
        const double r = puffs[5 * i + 3];
        if (!(r > 0.0) || !(puffs[5 * i + 4] > 0.0)) continue;
        for (int k = 0; k < 3; ++k) {
            lo[k] = std::min(lo[k], puffs[5 * i + k] - r);
            hi[k] = std::max(hi[k], puffs[5 * i + k] + r);
        }
    }
    if (lo[0] > hi[0]) {   // nothing: one empty voxel
        v.nx = v.ny = v.nz = 1;
        v.index_max = {1, 1, 1};
        v.values.assign(1, 0.0f);
        v.index_to_world = {voxel, 0, 0, 0, 0, voxel, 0, 0, 0, 0, voxel, 0, 0, 0, 0, 1};
        return v;
    }
    max_resolution = std::max(4, max_resolution);
    double extent = 0.0;
    for (int k = 0; k < 3; ++k) extent = std::max(extent, hi[k] - lo[k]);
    voxel = std::max(voxel, extent / (max_resolution - 3));   // keep within the cap (1 voxel margin each side)
    int dims[3];
    double origin[3];
    for (int k = 0; k < 3; ++k) {
        dims[k] = std::min(max_resolution, int(std::ceil((hi[k] - lo[k]) / voxel)) + 3);
        origin[k] = 0.5 * (lo[k] + hi[k]) - 0.5 * (dims[k] - 1) * voxel;   // voxel centres, centred on the puffs
    }
    v.nx = dims[0];
    v.ny = dims[1];
    v.nz = dims[2];
    v.index_max = {dims[0], dims[1], dims[2]};
    v.index_to_world = {voxel, 0, 0, origin[0], 0, voxel, 0, origin[1], 0, 0, voxel, origin[2], 0, 0, 0, 1};
    v.values.assign(size_t(dims[0]) * dims[1] * dims[2], 0.0f);

    for (size_t i = 0; i < n; ++i) {   // each puff: density at its middle, smoothly to 0 at its radius
        const double cx = puffs[5 * i], cy = puffs[5 * i + 1], cz = puffs[5 * i + 2];
        double r = puffs[5 * i + 3], d = puffs[5 * i + 4];
        if (!(r > 0.0) || !(d > 0.0)) continue;
        if (r < 1.5 * voxel) {   // smaller than the voxels: spread it over a few, keeping its mass
            const double big = 1.5 * voxel;
            d *= (r / big) * (r / big) * (r / big);
            r = big;
        }
        int a[3], b[3];
        const double c[3] = {cx, cy, cz};
        for (int k = 0; k < 3; ++k) {
            a[k] = std::max(0, int(std::floor((c[k] - r - origin[k]) / voxel)));
            b[k] = std::min(dims[k] - 1, int(std::ceil((c[k] + r - origin[k]) / voxel)));
        }
        const double inv_r2 = 1.0 / (r * r);
        for (int z = a[2]; z <= b[2]; ++z)
            for (int y = a[1]; y <= b[1]; ++y)
                for (int x = a[0]; x <= b[0]; ++x) {
                    const double px = origin[0] + x * voxel - cx, py = origin[1] + y * voxel - cy,
                                 pz = origin[2] + z * voxel - cz;
                    const double q = (px * px + py * py + pz * pz) * inv_r2;
                    if (q >= 1.0) continue;
                    const double f = (1.0 - q) * (1.0 - q);
                    v.values[(size_t(z) * dims[1] + y) * dims[0] + x] += float(d * f);
                }
    }

    if (noise > 0.0) {   // break the balls up into billows, in world space so it holds still
        const double freq = 1.0 / std::max(noise_scale, 1e-9);
        const int threads = std::max(1, std::min(8, int(std::thread::hardware_concurrency())));
        std::vector<std::thread> pool;
        for (int t = 0; t < threads; ++t)
            pool.emplace_back([&, t] {
                for (int z = t; z < dims[2]; z += threads)
                    for (int y = 0; y < dims[1]; ++y)
                        for (int x = 0; x < dims[0]; ++x) {
                            float& val = v.values[(size_t(z) * dims[1] + y) * dims[0] + x];
                            if (val <= 0.0f) continue;
                            const double wx = (origin[0] + x * voxel) * freq, wy = (origin[1] + y * voxel) * freq,
                                         wz = (origin[2] + z * voxel) * freq;
                            const double m = std::clamp(1.0 - noise + noise * 2.0 * (fbm(wx, wy, wz, seed) - 0.25), 0.0, 2.0);
                            val = float(val * m);
                        }
            });
        for (auto& th : pool) th.join();
    }
    float mx = 0.0f;
    for (float x : v.values) mx = std::max(mx, x);
    v.max_value = mx;
    return v;
}

}  // namespace easy3d
