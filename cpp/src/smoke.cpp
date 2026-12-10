// Smoke and fire gas solver (see smoke.hpp).
#include "easy3d/smoke.hpp"

#include <algorithm>
#include <atomic>
#include <cmath>
#include <condition_variable>
#include <functional>
#include <map>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>

namespace easy3d {

namespace {

// A few worker threads kept for the life of a simulation: parallel_for splits [0, n) into chunks.
class Pool {
public:
    Pool() {
        const int count = std::max(0, std::min(15, static_cast<int>(std::thread::hardware_concurrency()) - 1));
        for (int i = 0; i < count; ++i) workers_.emplace_back([this] { run(); });
    }
    ~Pool() {
        {
            std::lock_guard<std::mutex> lock(m_);
            quit_ = true;
        }
        wake_.notify_all();
        for (std::thread& t : workers_) t.join();
    }

    void parallel_for(int n, const std::function<void(int, int)>& fn) {
        if (n <= 0) return;
        if (workers_.empty() || n < 2) {
            fn(0, n);
            return;
        }
        const int parts = std::min(n, static_cast<int>(workers_.size()) + 1);
        {
            std::lock_guard<std::mutex> lock(m_);
            fn_ = &fn;
            n_ = n;
            parts_ = parts;
            next_.store(0);
            pending_ = parts;
            ++generation_;
        }
        wake_.notify_all();
        work();
        std::unique_lock<std::mutex> lock(m_);
        done_.wait(lock, [this] { return pending_ == 0; });
        fn_ = nullptr;
    }

private:
    void work() {
        for (;;) {
            const int p = next_.fetch_add(1);
            if (p >= parts_) return;
            const int a = static_cast<int>(int64_t(n_) * p / parts_), b = static_cast<int>(int64_t(n_) * (p + 1) / parts_);
            (*fn_)(a, b);
            std::lock_guard<std::mutex> lock(m_);
            if (--pending_ == 0) done_.notify_all();
        }
    }
    void run() {
        uint64_t seen = 0;
        for (;;) {
            {
                std::unique_lock<std::mutex> lock(m_);
                wake_.wait(lock, [&] { return quit_ || generation_ != seen; });
                if (quit_) return;
                seen = generation_;
            }
            work();
        }
    }

    std::vector<std::thread> workers_;
    std::mutex m_;
    std::condition_variable wake_, done_;
    const std::function<void(int, int)>* fn_ = nullptr;
    int n_ = 0, parts_ = 0, pending_ = 0;
    std::atomic<int> next_{0};
    uint64_t generation_ = 0;
    bool quit_ = false;
};

template <class T>
T clampv(T v, T lo, T hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

}  // namespace

std::vector<int> voxelize_mesh(const std::vector<double>& verts, const std::vector<int>& tris, int nx, int ny, int nz,
                               double voxel, const std::array<double, 3>& origin) {
    std::vector<uint8_t> mark(size_t(nx) * ny * nz, 0);
    const size_t nv = verts.size() / 3;
    auto P = [&](int i) { return std::array<double, 3>{verts[3 * i], verts[3 * i + 1], verts[3 * i + 2]}; };
    auto cell = [&](double x, double y, double z, int& i, int& j, int& k) {
        i = static_cast<int>(std::floor((x - origin[0]) / voxel));
        j = static_cast<int>(std::floor((y - origin[1]) / voxel));
        k = static_cast<int>(std::floor((z - origin[2]) / voxel));
        return i >= 0 && j >= 0 && k >= 0 && i < nx && j < ny && k < nz;
    };
    // Parity along +z through each column's centre (nudged off the lattice so it misses edges).
    std::vector<std::vector<double>> hits(size_t(nx) * ny);
    const double ex = 1.3e-4 * voxel, ey = 0.7e-4 * voxel;
    for (size_t t = 0; t + 2 < tris.size(); t += 3) {
        const int a = tris[t], b = tris[t + 1], c = tris[t + 2];
        if (a < 0 || b < 0 || c < 0 || size_t(std::max({a, b, c})) >= nv) continue;
        const auto A = P(a), B = P(b), C = P(c);
        const double x0 = std::min({A[0], B[0], C[0]}), x1 = std::max({A[0], B[0], C[0]});
        const double y0 = std::min({A[1], B[1], C[1]}), y1 = std::max({A[1], B[1], C[1]});
        const int i0 = std::max(0, static_cast<int>(std::floor((x0 - origin[0]) / voxel - 0.5)));
        const int i1 = std::min(nx - 1, static_cast<int>(std::ceil((x1 - origin[0]) / voxel - 0.5)));
        const int j0 = std::max(0, static_cast<int>(std::floor((y0 - origin[1]) / voxel - 0.5)));
        const int j1 = std::min(ny - 1, static_cast<int>(std::ceil((y1 - origin[1]) / voxel - 0.5)));
        const double d = (B[0] - A[0]) * (C[1] - A[1]) - (C[0] - A[0]) * (B[1] - A[1]);
        if (std::abs(d) < 1e-20) continue;   // edge-on from above
        for (int j = j0; j <= j1; ++j)
            for (int i = i0; i <= i1; ++i) {
                const double px = origin[0] + (i + 0.5) * voxel + ex, py = origin[1] + (j + 0.5) * voxel + ey;
                const double u = ((B[0] - px) * (C[1] - py) - (C[0] - px) * (B[1] - py)) / d;
                const double v = ((C[0] - px) * (A[1] - py) - (A[0] - px) * (C[1] - py)) / d;
                const double w = 1.0 - u - v;
                if (u < 0 || v < 0 || w < 0) continue;
                hits[size_t(j) * nx + i].push_back(u * A[2] + v * B[2] + w * C[2]);
            }
    }
    for (int j = 0; j < ny; ++j)
        for (int i = 0; i < nx; ++i) {
            auto& h = hits[size_t(j) * nx + i];
            if (h.size() < 2) continue;
            std::sort(h.begin(), h.end());
            for (size_t q = 0; q + 1 < h.size(); q += 2) {
                const int k0 = std::max(0, static_cast<int>(std::ceil((h[q] - origin[2]) / voxel - 0.5)));
                const int k1 = std::min(nz - 1, static_cast<int>(std::floor((h[q + 1] - origin[2]) / voxel - 0.5)));
                for (int k = k0; k <= k1; ++k) mark[(size_t(k) * ny + j) * nx + i] = 1;
            }
        }
    // The surface itself, sampled finer than a cell.
    for (size_t t = 0; t + 2 < tris.size(); t += 3) {
        const int a = tris[t], b = tris[t + 1], c = tris[t + 2];
        if (a < 0 || b < 0 || c < 0 || size_t(std::max({a, b, c})) >= nv) continue;
        const auto A = P(a), B = P(b), C = P(c);
        auto len = [](const std::array<double, 3>& p, const std::array<double, 3>& q) {
            return std::sqrt((p[0] - q[0]) * (p[0] - q[0]) + (p[1] - q[1]) * (p[1] - q[1]) + (p[2] - q[2]) * (p[2] - q[2]));
        };
        const double longest = std::max({len(A, B), len(B, C), len(C, A)});
        const int n = std::clamp(static_cast<int>(std::ceil(longest / (0.5 * voxel))), 1, 4096);
        for (int s = 0; s <= n; ++s)
            for (int r = 0; r <= n - s; ++r) {
                const double u = double(s) / n, v = double(r) / n, w = 1.0 - u - v;
                int i, j, k;
                if (cell(u * A[0] + v * B[0] + w * C[0], u * A[1] + v * B[1] + w * C[1], u * A[2] + v * B[2] + w * C[2], i, j,
                         k))
                    mark[(size_t(k) * ny + j) * nx + i] = 1;
            }
    }
    std::vector<int> out;
    for (size_t c = 0; c < mark.size(); ++c)
        if (mark[c]) out.push_back(static_cast<int>(c));
    return out;
}

struct GasSim::Impl {
    int nx, ny, nz;
    double h;
    std::array<double, 3> origin;
    std::vector<float> u, v, w;                       // face velocities (MAC)
    std::vector<float> density, heat, fuel, flame;    // cell centred
    std::vector<float> pressure, div;
    std::vector<uint8_t> solid;
    std::vector<std::array<float, 3>> solid_vel;
    std::vector<float> tmp_a, tmp_b, tmp_c, tmp_u, tmp_v, tmp_w;
    std::vector<std::array<float, 3>> force;
    struct Emitter {
        std::vector<int> cells;
        float density, heat, fuel;
        std::array<float, 3> velocity;
        bool use_velocity, outflow;
    };
    struct Obstacle {
        std::vector<int> cells;
        std::array<float, 3> velocity;
    };
    std::map<int, Emitter> emitters;
    std::map<int, Obstacle> obstacles;
    bool solid_dirty = false;
    Pool pool;

    Impl(int x, int y, int z, double voxel, std::array<double, 3> o) : nx(x), ny(y), nz(z), h(voxel), origin(o) {
        const size_t n = size_t(nx) * ny * nz;
        u.assign(size_t(nx + 1) * ny * nz, 0.f);
        v.assign(size_t(nx) * (ny + 1) * nz, 0.f);
        w.assign(size_t(nx) * ny * (nz + 1), 0.f);
        density.assign(n, 0.f);
        heat.assign(n, 0.f);
        fuel.assign(n, 0.f);
        flame.assign(n, 0.f);
        pressure.assign(n, 0.f);
        div.assign(n, 0.f);
        solid.assign(n, 0);
        solid_vel.assign(n, {0.f, 0.f, 0.f});
        force.assign(n, {0.f, 0.f, 0.f});
    }

    size_t C(int i, int j, int k) const { return (size_t(k) * ny + j) * nx + i; }
    size_t U(int i, int j, int k) const { return (size_t(k) * ny + j) * (nx + 1) + i; }
    size_t V(int i, int j, int k) const { return (size_t(k) * (ny + 1) + j) * nx + i; }
    size_t W(int i, int j, int k) const { return (size_t(k) * ny + j) * nx + i; }
    size_t cells() const { return size_t(nx) * ny * nz; }

    // Trilinear sample of a grid of sx x sy x sz values at grid coordinates (gx, gy, gz).
    static float sample(const std::vector<float>& f, int sx, int sy, int sz, double gx, double gy, double gz,
                        float* lo = nullptr, float* hi = nullptr) {
        gx = clampv(gx, 0.0, double(sx - 1));
        gy = clampv(gy, 0.0, double(sy - 1));
        gz = clampv(gz, 0.0, double(sz - 1));
        const int i = std::min(static_cast<int>(gx), sx - 2 < 0 ? 0 : sx - 2);
        const int j = std::min(static_cast<int>(gy), sy - 2 < 0 ? 0 : sy - 2);
        const int k = std::min(static_cast<int>(gz), sz - 2 < 0 ? 0 : sz - 2);
        const double fx = sx > 1 ? gx - i : 0.0, fy = sy > 1 ? gy - j : 0.0, fz = sz > 1 ? gz - k : 0.0;
        const int i1 = std::min(i + 1, sx - 1), j1 = std::min(j + 1, sy - 1), k1 = std::min(k + 1, sz - 1);
        auto at = [&](int a, int b, int c) { return f[(size_t(c) * sy + b) * sx + a]; };
        const float c000 = at(i, j, k), c100 = at(i1, j, k), c010 = at(i, j1, k), c110 = at(i1, j1, k);
        const float c001 = at(i, j, k1), c101 = at(i1, j, k1), c011 = at(i, j1, k1), c111 = at(i1, j1, k1);
        if (lo) {
            *lo = std::min({c000, c100, c010, c110, c001, c101, c011, c111});
            *hi = std::max({c000, c100, c010, c110, c001, c101, c011, c111});
        }
        const double x00 = c000 + (c100 - c000) * fx, x10 = c010 + (c110 - c010) * fx;
        const double x01 = c001 + (c101 - c001) * fx, x11 = c011 + (c111 - c011) * fx;
        const double y0 = x00 + (x10 - x00) * fy, y1 = x01 + (x11 - x01) * fy;
        return static_cast<float>(y0 + (y1 - y0) * fz);
    }

    // Velocity at a point in cell units (cell centre i at i + 0.5).
    std::array<double, 3> vel(const std::vector<float>& U_, const std::vector<float>& V_, const std::vector<float>& W_,
                              double x, double y, double z) const {
        return {sample(U_, nx + 1, ny, nz, x, y - 0.5, z - 0.5), sample(V_, nx, ny + 1, nz, x - 0.5, y, z - 0.5),
                sample(W_, nx, ny, nz + 1, x - 0.5, y - 0.5, z)};
    }

    // Where the gas at (x, y, z) (cell units) came from dt ago: RK2.
    std::array<double, 3> back(double x, double y, double z, double dt) const {
        const double s = dt / h;
        const auto v0 = vel(u, v, w, x, y, z);
        const double mx = x - 0.5 * s * v0[0], my = y - 0.5 * s * v0[1], mz = z - 0.5 * s * v0[2];
        const auto v1 = vel(u, v, w, mx, my, mz);
        return {x - s * v1[0], y - s * v1[1], z - s * v1[2]};
    }

    void rebuild_solid() {
        std::fill(solid.begin(), solid.end(), 0);
        for (auto& [id, o] : obstacles)
            for (int c : o.cells) {
                solid[c] = 1;
                solid_vel[c] = o.velocity;
            }
        solid_dirty = false;
    }

    bool is_solid(int i, int j, int k) const {
        if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) return false;
        return solid[C(i, j, k)] != 0;
    }

    uint32_t tick = 0;

    // 0..1 from a cell and a step (no state: the same run gives the same smoke).
    static float hash01(uint32_t a, uint32_t b) {
        uint32_t x = a * 0x9E3779B1u ^ (b + 0x7F4A7C15u) * 0x85EBCA77u;
        x ^= x >> 15;
        x *= 0x2C1B3C6Du;
        x ^= x >> 12;
        x *= 0x297A2D39u;
        x ^= x >> 15;
        return (x >> 8) * (1.0f / 16777216.0f);
    }

    void emit(const GasSettings& s, double dt) {
        ++tick;
        const float noise = static_cast<float>(clampv(s.emit_noise, 0.0, 1.0));
        for (auto& [id, e] : emitters) {
            for (int c : e.cells) {
                if (solid[c]) continue;
                if (e.outflow) {
                    density[c] = heat[c] = fuel[c] = flame[c] = 0.f;
                    continue;
                }
                // coarse (2-cell) blotches that change every few steps: flicker, not salt and pepper
                const int i = c % nx, j = (c / nx) % ny, k = c / (nx * ny);
                const uint32_t blot = uint32_t(i / 2) + 7919u * uint32_t(j / 2) + 104729u * uint32_t(k / 2);
                const float f = 1.f - noise * hash01(blot, tick / 3 + 131u * uint32_t(id));
                density[c] = std::max(density[c], e.density * f);
                heat[c] = std::max(heat[c], e.heat * f);
                fuel[c] = std::max(fuel[c], e.fuel * f);
            }
            if (!e.outflow && e.use_velocity)
                for (int c : e.cells) {
                    const int i = c % nx, j = (c / nx) % ny, k = c / (nx * ny);
                    u[U(i, j, k)] = u[U(i + 1, j, k)] = e.velocity[0];
                    v[V(i, j, k)] = v[V(i, j + 1, k)] = e.velocity[1];
                    w[W(i, j, k)] = w[W(i, j, k + 1)] = e.velocity[2];
                }
        }
        (void)dt;
    }

    void burn(const GasSettings& s, double dt) {
        const float keep = static_cast<float>(std::exp(-s.burn_rate * dt));
        const float fade = static_cast<float>(std::exp(-s.flame_decay * dt));
        const float ign = static_cast<float>(s.ignition), fs = static_cast<float>(s.flame_smoke);
        const float fh = static_cast<float>(s.flame_heat);
        const float inv = static_cast<float>(1.0 / std::max(1e-9, 1.0 - std::exp(-s.burn_rate * dt)));
        pool.parallel_for(static_cast<int>(cells()), [&](int a, int b) {
            for (int c = a; c < b; ++c) {
                float f = flame[c] * fade;
                if (fuel[c] > 1e-5f && heat[c] >= ign) {
                    const float burnt = fuel[c] * (1.f - keep);
                    fuel[c] -= burnt;
                    heat[c] += burnt * fh;
                    density[c] += burnt * fs;
                    f = std::max(f, std::min(1.f, burnt * inv));
                }
                flame[c] = f;
            }
        });
    }

    void forces(const GasSettings& s, double dt) {
        const double g = std::sqrt(s.gravity[0] * s.gravity[0] + s.gravity[1] * s.gravity[1] + s.gravity[2] * s.gravity[2]);
        std::array<double, 3> up{0, 0, 1};
        if (g > 1e-9) up = {-s.gravity[0] / g, -s.gravity[1] / g, -s.gravity[2] / g};
        const double gscale = g / 9.81;
        const float vort = static_cast<float>(s.vorticity);
        // Cell-centred velocity and vorticity.
        std::vector<std::array<float, 3>> omega(cells());
        tmp_a.assign(cells(), 0.f);   // |omega|
        pool.parallel_for(nz, [&](int k0, int k1) {
            auto cv = [&](int i, int j, int k) {
                i = clampv(i, 0, nx - 1), j = clampv(j, 0, ny - 1), k = clampv(k, 0, nz - 1);
                return std::array<float, 3>{0.5f * (u[U(i, j, k)] + u[U(i + 1, j, k)]), 0.5f * (v[V(i, j, k)] + v[V(i, j + 1, k)]),
                                            0.5f * (w[W(i, j, k)] + w[W(i, j, k + 1)])};
            };
            const float inv2h = static_cast<float>(0.5 / h);
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const auto xp = cv(i + 1, j, k), xm = cv(i - 1, j, k), yp = cv(i, j + 1, k), ym = cv(i, j - 1, k);
                        const auto zp = cv(i, j, k + 1), zm = cv(i, j, k - 1);
                        const std::array<float, 3> o{((yp[2] - ym[2]) - (zp[1] - zm[1])) * inv2h,
                                                     ((zp[0] - zm[0]) - (xp[2] - xm[2])) * inv2h,
                                                     ((xp[1] - xm[1]) - (yp[0] - ym[0])) * inv2h};
                        omega[C(i, j, k)] = o;
                        tmp_a[C(i, j, k)] = std::sqrt(o[0] * o[0] + o[1] * o[1] + o[2] * o[2]);
                    }
        });
        pool.parallel_for(nz, [&](int k0, int k1) {
            auto mag = [&](int i, int j, int k) {
                return tmp_a[C(clampv(i, 0, nx - 1), clampv(j, 0, ny - 1), clampv(k, 0, nz - 1))];
            };
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const size_t c = C(i, j, k);
                        std::array<float, 3> f{0.f, 0.f, 0.f};
                        const float b = static_cast<float>(gscale * (s.heat_buoyancy * heat[c] - s.smoke_buoyancy * density[c]));
                        for (int a = 0; a < 3; ++a) f[a] = b * static_cast<float>(up[a]);
                        if (vort > 0.f) {
                            float n[3] = {mag(i + 1, j, k) - mag(i - 1, j, k), mag(i, j + 1, k) - mag(i, j - 1, k),
                                          mag(i, j, k + 1) - mag(i, j, k - 1)};
                            const float len = std::sqrt(n[0] * n[0] + n[1] * n[1] + n[2] * n[2]);
                            if (len > 1e-6f) {
                                for (float& x : n) x /= len;
                                const auto& o = omega[c];
                                const float e = vort * static_cast<float>(h);
                                f[0] += e * (n[1] * o[2] - n[2] * o[1]);
                                f[1] += e * (n[2] * o[0] - n[0] * o[2]);
                                f[2] += e * (n[0] * o[1] - n[1] * o[0]);
                            }
                        }
                        force[c] = f;
                    }
        });
        const float fdt = static_cast<float>(dt);
        pool.parallel_for(nz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const auto& f = force[C(i, j, k)];
                        if (i > 0) u[U(i, j, k)] += 0.5f * fdt * (f[0] + force[C(i - 1, j, k)][0]);
                        if (j > 0) v[V(i, j, k)] += 0.5f * fdt * (f[1] + force[C(i, j - 1, k)][1]);
                        if (k > 0) w[W(i, j, k)] += 0.5f * fdt * (f[2] + force[C(i, j, k - 1)][2]);
                    }
        });
    }

    void advect_velocity(double dt) {
        tmp_u.resize(u.size());
        tmp_v.resize(v.size());
        tmp_w.resize(w.size());
        pool.parallel_for(nz + 1, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j <= ny; ++j)
                    for (int i = 0; i <= nx; ++i) {
                        if (k < nz && j < ny) {
                            const auto p = back(i, j + 0.5, k + 0.5, dt);
                            tmp_u[U(i, j, k)] = sample(u, nx + 1, ny, nz, p[0], p[1] - 0.5, p[2] - 0.5);
                        }
                        if (k < nz && i < nx) {
                            const auto p = back(i + 0.5, j, k + 0.5, dt);
                            tmp_v[V(i, j, k)] = sample(v, nx, ny + 1, nz, p[0] - 0.5, p[1], p[2] - 0.5);
                        }
                        if (j < ny && i < nx) {
                            const auto p = back(i + 0.5, j + 0.5, k, dt);
                            tmp_w[W(i, j, k)] = sample(w, nx, ny, nz + 1, p[0] - 0.5, p[1] - 0.5, p[2]);
                        }
                    }
        });
        u.swap(tmp_u);
        v.swap(tmp_v);
        w.swap(tmp_w);
    }

    // Clamped MacCormack on a cell-centred field (uses the velocity before it was advected).
    void advect_scalar(std::vector<float>& f, double dt, const std::vector<float>& U_, const std::vector<float>& V_,
                       const std::vector<float>& W_) {
        tmp_b.resize(f.size());
        tmp_c.resize(f.size());
        const double s = dt / h;
        auto trace = [&](double x, double y, double z, double sign) {
            const auto v0 = vel(U_, V_, W_, x, y, z);
            const double mx = x - 0.5 * sign * s * v0[0], my = y - 0.5 * sign * s * v0[1], mz = z - 0.5 * sign * s * v0[2];
            const auto v1 = vel(U_, V_, W_, mx, my, mz);
            return std::array<double, 3>{x - sign * s * v1[0], y - sign * s * v1[1], z - sign * s * v1[2]};
        };
        // forward: phi_hat (and the bounds of where it came from)
        tmp_a.resize(f.size());
        std::vector<float>& lo = tmp_a;
        std::vector<float> hi(f.size());
        pool.parallel_for(nz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const auto p = trace(i + 0.5, j + 0.5, k + 0.5, 1.0);
                        const size_t c = C(i, j, k);
                        tmp_b[c] = sample(f, nx, ny, nz, p[0] - 0.5, p[1] - 0.5, p[2] - 0.5, &lo[c], &hi[c]);
                    }
        });
        // backward from phi_hat, then correct by half the round-trip error, clamped
        pool.parallel_for(nz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const auto p = trace(i + 0.5, j + 0.5, k + 0.5, -1.0);
                        const size_t c = C(i, j, k);
                        const float round = sample(tmp_b, nx, ny, nz, p[0] - 0.5, p[1] - 0.5, p[2] - 0.5);
                        const float r = tmp_b[c] + 0.5f * (f[c] - round);
                        tmp_c[c] = clampv(r, lo[c], hi[c]);
                    }
        });
        f.swap(tmp_c);
    }

    void set_solid_faces() {
        // faces touching a solid cell move with it; closed walls stop flow through them
        pool.parallel_for(nz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i <= nx; ++i) {
                        const bool a = is_solid(i - 1, j, k), b = is_solid(i, j, k);
                        if (a || b) u[U(i, j, k)] = (a ? solid_vel[C(i - 1, j, k)][0] : solid_vel[C(i, j, k)][0]);
                    }
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j <= ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const bool a = is_solid(i, j - 1, k), b = is_solid(i, j, k);
                        if (a || b) v[V(i, j, k)] = (a ? solid_vel[C(i, j - 1, k)][1] : solid_vel[C(i, j, k)][1]);
                    }
            for (int k = k0; k < std::min(k1 + (k1 == nz ? 1 : 0), nz + 1); ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const bool a = is_solid(i, j, k - 1), b = is_solid(i, j, k);
                        if (a || b) w[W(i, j, k)] = (a ? solid_vel[C(i, j, k - 1)][2] : solid_vel[C(i, j, k)][2]);
                    }
        });
    }

    void close_walls() {
        for (int k = 0; k < nz; ++k)
            for (int j = 0; j < ny; ++j) u[U(0, j, k)] = u[U(nx, j, k)] = 0.f;
        for (int k = 0; k < nz; ++k)
            for (int i = 0; i < nx; ++i) v[V(i, 0, k)] = v[V(i, ny, k)] = 0.f;
        for (int j = 0; j < ny; ++j)
            for (int i = 0; i < nx; ++i) w[W(i, j, 0)] = w[W(i, j, nz)] = 0.f;
    }

    void project(const GasSettings& s) {
        set_solid_faces();
        if (s.closed_walls) close_walls();
        pool.parallel_for(nz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i) {
                        const size_t c = C(i, j, k);
                        div[c] = solid[c] ? 0.f
                                          : static_cast<float>(h * ((u[U(i + 1, j, k)] - u[U(i, j, k)]) + (v[V(i, j + 1, k)] - v[V(i, j, k)]) +
                                                                    (w[W(i, j, k + 1)] - w[W(i, j, k)])));
                    }
        });
        // sum(q_nb) - n q = h * div  (q = p dt / rho); open walls: q = 0 outside; solid / closed: no flux
        const bool closed = s.closed_walls;
        auto nb = [&](int i, int j, int k, float& sum, int& n) {
            if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) {
                if (!closed) ++n;
                return;
            }
            const size_t c = C(i, j, k);
            if (solid[c]) return;
            sum += pressure[c];
            ++n;
        };
        const float omega = 1.7f;
        for (int it = 0; it < std::max(1, s.pressure_iterations); ++it)
            for (int colour = 0; colour < 2; ++colour)
                pool.parallel_for(nz, [&](int k0, int k1) {
                    for (int k = k0; k < k1; ++k)
                        for (int j = 0; j < ny; ++j)
                            for (int i = (j + k + colour) & 1; i < nx; i += 2) {
                                const size_t c = C(i, j, k);
                                if (solid[c]) continue;
                                float sum = 0.f;
                                int n = 0;
                                nb(i - 1, j, k, sum, n);
                                nb(i + 1, j, k, sum, n);
                                nb(i, j - 1, k, sum, n);
                                nb(i, j + 1, k, sum, n);
                                nb(i, j, k - 1, sum, n);
                                nb(i, j, k + 1, sum, n);
                                if (n == 0) continue;
                                const float q = (sum - div[c]) / n;
                                pressure[c] += omega * (q - pressure[c]);
                            }
                });
        const float inv = static_cast<float>(1.0 / h);
        auto q = [&](int i, int j, int k) -> float {
            if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) return 0.f;
            return pressure[C(i, j, k)];
        };
        pool.parallel_for(nz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i <= nx; ++i)
                        if (!is_solid(i - 1, j, k) && !is_solid(i, j, k) && (!closed || (i > 0 && i < nx)))
                            u[U(i, j, k)] -= (q(i, j, k) - q(i - 1, j, k)) * inv;
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j <= ny; ++j)
                    for (int i = 0; i < nx; ++i)
                        if (!is_solid(i, j - 1, k) && !is_solid(i, j, k) && (!closed || (j > 0 && j < ny)))
                            v[V(i, j, k)] -= (q(i, j, k) - q(i, j - 1, k)) * inv;
        });
        pool.parallel_for(nz + 1, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < ny; ++j)
                    for (int i = 0; i < nx; ++i)
                        if (!is_solid(i, j, k - 1) && !is_solid(i, j, k) && (!closed || (k > 0 && k < nz)))
                            w[W(i, j, k)] -= (q(i, j, k) - q(i, j, k - 1)) * inv;
        });
    }

    void decay(const GasSettings& s, double dt) {
        const float kd = static_cast<float>(std::exp(-std::max(0.0, s.dissipation) * dt));
        const float kh = static_cast<float>(std::exp(-std::max(0.0, s.cooling) * dt));
        pool.parallel_for(static_cast<int>(cells()), [&](int a, int b) {
            for (int c = a; c < b; ++c) {
                density[c] *= kd;
                heat[c] *= kh;
                if (solid[c]) density[c] = heat[c] = fuel[c] = flame[c] = 0.f;
            }
        });
    }

    double max_speed() const {
        double m = 0;
        for (int k = 0; k < nz; ++k)
            for (int j = 0; j < ny; ++j)
                for (int i = 0; i < nx; ++i) {
                    const double a = 0.5 * (u[U(i, j, k)] + u[U(i + 1, j, k)]), b = 0.5 * (v[V(i, j, k)] + v[V(i, j + 1, k)]);
                    const double c = 0.5 * (w[W(i, j, k)] + w[W(i, j, k + 1)]);
                    m = std::max(m, a * a + b * b + c * c);
                }
        return std::sqrt(m);
    }

    void substep(const GasSettings& s, double dt) {
        emit(s, dt);
        burn(s, dt);
        forces(s, dt);
        project(s);
        advect_scalar(density, dt, u, v, w);   // by the divergence-free flow, before it moves itself
        advect_scalar(heat, dt, u, v, w);
        advect_scalar(fuel, dt, u, v, w);
        advect_scalar(flame, dt, u, v, w);
        advect_velocity(dt);
        decay(s, dt);
    }
};

GasSim::GasSim(int nx, int ny, int nz, double voxel, std::array<double, 3> origin) {
    if (nx < 2 || ny < 2 || nz < 2 || nx > 1024 || ny > 1024 || nz > 1024)
        throw std::invalid_argument("gas grid: 2..1024 cells per axis");
    if (size_t(nx) * ny * nz > size_t(64) << 20) throw std::invalid_argument("gas grid: at most 64M cells");
    if (!(voxel > 0)) throw std::invalid_argument("gas grid: voxel must be > 0");
    impl_ = std::make_unique<Impl>(nx, ny, nz, voxel, origin);
}

GasSim::~GasSim() = default;

void GasSim::set_emitter(int id, const std::vector<double>& verts, const std::vector<int>& tris, double density,
                         double heat, double fuel, const std::array<double, 3>& velocity, bool use_velocity, bool outflow) {
    Impl::Emitter e;
    e.cells = voxelize_mesh(verts, tris, impl_->nx, impl_->ny, impl_->nz, impl_->h, impl_->origin);
    e.density = static_cast<float>(std::max(0.0, density));
    e.heat = static_cast<float>(std::max(0.0, heat));
    e.fuel = static_cast<float>(std::max(0.0, fuel));
    e.velocity = {static_cast<float>(velocity[0]), static_cast<float>(velocity[1]), static_cast<float>(velocity[2])};
    e.use_velocity = use_velocity;
    e.outflow = outflow;
    impl_->emitters[id] = std::move(e);
}

void GasSim::clear_emitter(int id) { impl_->emitters.erase(id); }

void GasSim::set_obstacle(int id, const std::vector<double>& verts, const std::vector<int>& tris,
                          const std::array<double, 3>& velocity) {
    Impl::Obstacle o;
    o.cells = voxelize_mesh(verts, tris, impl_->nx, impl_->ny, impl_->nz, impl_->h, impl_->origin);
    o.velocity = {static_cast<float>(velocity[0]), static_cast<float>(velocity[1]), static_cast<float>(velocity[2])};
    impl_->obstacles[id] = std::move(o);
    impl_->solid_dirty = true;
}

void GasSim::clear_obstacle(int id) {
    if (impl_->obstacles.erase(id)) impl_->solid_dirty = true;
}

int GasSim::step(double dt) {
    if (!(dt > 0)) return 0;
    if (impl_->solid_dirty) impl_->rebuild_solid();
    int steps = 0;
    double left = dt;
    while (left > 1e-9 && steps < 64) {
        const double speed = std::max(impl_->max_speed(), 1e-6);
        double h = std::min(left, settings.max_cfl * impl_->h / speed);
        if (left - h < 0.1 * h) h = left;   // no sliver steps
        impl_->substep(settings, h);
        left -= h;
        ++steps;
    }
    return steps;
}

VdbVolume GasSim::grid(const std::string& name) const {
    const Impl& m = *impl_;
    VdbVolume out;
    out.name = name;
    out.nx = m.nx;
    out.ny = m.ny;
    out.nz = m.nz;
    out.index_min = {0, 0, 0};
    out.index_max = {m.nx, m.ny, m.nz};
    out.step = 1;
    out.index_to_world = {m.h, 0, 0, m.origin[0] + 0.5 * m.h, 0, m.h, 0, m.origin[1] + 0.5 * m.h,
                          0, 0, m.h, m.origin[2] + 0.5 * m.h, 0, 0, 0, 1};
    if (name == "density") out.values = m.density;
    else if (name == "heat") out.values = m.heat;
    else if (name == "fuel") out.values = m.fuel;
    else if (name == "flame") out.values = m.flame;
    else if (name == "speed") {
        out.values.resize(m.cells());
        for (int k = 0; k < m.nz; ++k)
            for (int j = 0; j < m.ny; ++j)
                for (int i = 0; i < m.nx; ++i) {
                    const auto vv = m.vel(m.u, m.v, m.w, i + 0.5, j + 0.5, k + 0.5);
                    out.values[m.C(i, j, k)] = static_cast<float>(std::sqrt(vv[0] * vv[0] + vv[1] * vv[1] + vv[2] * vv[2]));
                }
    } else {
        throw std::invalid_argument("gas grids: density, heat, fuel, flame, speed");
    }
    float mx = 0.f;
    for (float x : out.values) mx = std::max(mx, x);
    out.max_value = mx;
    return out;
}

int GasSim::nx() const { return impl_->nx; }
int GasSim::ny() const { return impl_->ny; }
int GasSim::nz() const { return impl_->nz; }
double GasSim::voxel() const { return impl_->h; }

int GasSim::emitter_cells(int id) const {
    auto it = impl_->emitters.find(id);
    return it == impl_->emitters.end() ? 0 : static_cast<int>(it->second.cells.size());
}

int GasSim::obstacle_cells() const {
    if (impl_->solid_dirty) impl_->rebuild_solid();
    return static_cast<int>(std::count(impl_->solid.begin(), impl_->solid.end(), uint8_t(1)));
}

double GasSim::total_density() const {
    double s = 0;
    for (float d : impl_->density) s += d;
    return s * impl_->h * impl_->h * impl_->h;
}

double GasSim::max_speed() const { return impl_->max_speed(); }

std::array<double, 3> GasSim::velocity_at(const std::array<double, 3>& p) const {
    const Impl& m = *impl_;
    return m.vel(m.u, m.v, m.w, (p[0] - m.origin[0]) / m.h, (p[1] - m.origin[1]) / m.h, (p[2] - m.origin[2]) / m.h);
}

}  // namespace easy3d
