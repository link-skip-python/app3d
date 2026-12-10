// FLIP liquid solver (see flip.hpp).
#include "easy3d/flip.hpp"

#include <algorithm>
#include <cmath>
#include <map>
#include <mutex>
#include <stdexcept>
#include <string>

#include "manifold/manifold.h"

#include "easy3d/smoke.hpp"   // voxelize_mesh
#include "thread_pool.hpp"

namespace easy3d {

namespace {

template <class T>
T clampv(T v, T lo, T hi) {
    return v < lo ? lo : (v > hi ? hi : v);
}

struct Particle {
    float p[3];   // position in cells (cell i spans [i, i + 1))
    float v[3];   // velocity, m/s
};

enum : uint8_t { AIR = 0, LIQUID = 1, SOLID = 2 };

}  // namespace

LiquidMesh mesh_level_set(const std::vector<float>& phi, int nx, int ny, int nz, double voxel,
                          const std::array<double, 3>& origin) {
    LiquidMesh out;
    if (nx < 2 || ny < 2 || nz < 2 || phi.size() < size_t(nx) * ny * nz) return out;
    bool any = false;
    for (float f : phi)
        if (f < 0) {
            any = true;
            break;
        }
    if (!any) return out;
    auto at = [&](int i, int j, int k) { return phi[(size_t(k) * ny + j) * nx + i]; };
    auto sdf = [&](manifold::vec3 p) -> double {
        const double f[3] = {(p.x - origin[0]) / voxel, (p.y - origin[1]) / voxel, (p.z - origin[2]) / voxel};
        const int n[3] = {nx, ny, nz};
        int c0[3];
        double w[3];
        for (int a = 0; a < 3; ++a) {
            const double g = clampv(f[a], 0.0, double(n[a] - 1) - 1e-9);
            c0[a] = static_cast<int>(g);
            w[a] = g - c0[a];
        }
        double s = 0;
        for (int dz = 0; dz < 2; ++dz)
            for (int dy = 0; dy < 2; ++dy)
                for (int dx = 0; dx < 2; ++dx)
                    s += (dx ? w[0] : 1 - w[0]) * (dy ? w[1] : 1 - w[1]) * (dz ? w[2] : 1 - w[2]) *
                         at(std::min(c0[0] + dx, nx - 1), std::min(c0[1] + dy, ny - 1), std::min(c0[2] + dz, nz - 1));
        return -s;   // Manifold: positive inside
    };
    const manifold::Box box(manifold::vec3(origin[0], origin[1], origin[2]),
                            manifold::vec3(origin[0] + (nx - 1) * voxel, origin[1] + (ny - 1) * voxel,
                                           origin[2] + (nz - 1) * voxel));
    const manifold::Manifold r = manifold::Manifold::LevelSet(sdf, box, voxel, 0.0, -1, false);
    if (r.Status() != manifold::Manifold::Error::NoError) return out;
    const manifold::MeshGL g = r.GetMeshGL();
    std::vector<uint32_t> canon(g.NumVert());
    for (size_t i = 0; i < canon.size(); ++i) canon[i] = static_cast<uint32_t>(i);
    for (size_t k = 0; k < g.mergeFromVert.size(); ++k) canon[g.mergeFromVert[k]] = g.mergeToVert[k];
    std::vector<int> index(canon.size(), -1);
    for (size_t i = 0; i < canon.size(); ++i) {
        const uint32_t c = canon[i];
        if (index[c] < 0) {
            index[c] = static_cast<int>(out.verts.size() / 3);
            for (int k = 0; k < 3; ++k) out.verts.push_back(g.vertProperties[c * g.numProp + static_cast<uint32_t>(k)]);
        }
        index[i] = index[c];
    }
    out.tris.reserve(g.triVerts.size());
    for (uint32_t v : g.triVerts) out.tris.push_back(index[v]);
    return out;
}

void smooth_mesh(LiquidMesh& m, int passes) {
    const size_t nv = m.verts.size() / 3;
    if (passes <= 0 || nv == 0) return;
    std::vector<std::vector<int>> nb(nv);
    for (size_t t = 0; t + 2 < m.tris.size(); t += 3)
        for (int e = 0; e < 3; ++e) {
            const int a = m.tris[t + e], b = m.tris[t + (e + 1) % 3];
            nb[a].push_back(b);
            nb[b].push_back(a);
        }
    for (auto& l : nb) {
        std::sort(l.begin(), l.end());
        l.erase(std::unique(l.begin(), l.end()), l.end());
    }
    std::vector<double> next(m.verts.size());
    for (int pass = 0; pass < 2 * passes; ++pass) {
        const double f = pass % 2 == 0 ? 0.5 : -0.53;
        for (size_t v = 0; v < nv; ++v) {
            double avg[3] = {0, 0, 0};
            for (int o : nb[v])
                for (int a = 0; a < 3; ++a) avg[a] += m.verts[3 * size_t(o) + a];
            for (int a = 0; a < 3; ++a) {
                const double p = m.verts[3 * v + a];
                next[3 * v + a] = nb[v].empty() ? p : p + f * (avg[a] / nb[v].size() - p);
            }
        }
        m.verts.swap(next);
    }
}

struct FlipSim::Impl {
    int nx, ny, nz;
    double h;
    std::array<double, 3> origin;
    std::vector<Particle> parts;
    std::vector<float> u, v, w, u_old, v_old, w_old;
    std::vector<uint8_t> valid_u, valid_v, valid_w;
    std::vector<uint8_t> cell;            // AIR / LIQUID / SOLID
    std::vector<uint8_t> solid;
    std::vector<std::array<float, 3>> solid_vel;
    std::vector<int> cell_start, order;   // particles bucketed by cell
    struct Emitter {
        std::vector<int> cells;
        std::array<float, 3> velocity;
        bool outflow;
    };
    struct Obstacle {
        std::vector<int> cells;
        std::array<float, 3> velocity;
    };
    std::map<int, Emitter> emitters;
    std::map<int, Obstacle> obstacles;
    bool solid_dirty = false;
    uint64_t rng = 0x9E3779B97F4A7C15ull;
    Pool pool;
    std::mutex sum_m;

    Impl(int x, int y, int z, double voxel, std::array<double, 3> o) : nx(x), ny(y), nz(z), h(voxel), origin(o) {
        const size_t n = size_t(nx) * ny * nz;
        u.assign(size_t(nx + 1) * ny * nz, 0.f);
        v.assign(size_t(nx) * (ny + 1) * nz, 0.f);
        w.assign(size_t(nx) * ny * (nz + 1), 0.f);
        cell.assign(n, AIR);
        solid.assign(n, 0);
        solid_vel.assign(n, {0.f, 0.f, 0.f});
    }

    size_t C(int i, int j, int k) const { return (size_t(k) * ny + j) * nx + i; }
    size_t U(int i, int j, int k) const { return (size_t(k) * ny + j) * (nx + 1) + i; }
    size_t V(int i, int j, int k) const { return (size_t(k) * (ny + 1) + j) * nx + i; }
    size_t W(int i, int j, int k) const { return (size_t(k) * ny + j) * nx + i; }
    size_t cells() const { return size_t(nx) * ny * nz; }

    float rand01() {
        rng ^= rng << 13;
        rng ^= rng >> 7;
        rng ^= rng << 17;
        return static_cast<float>((rng >> 40) * (1.0 / 16777216.0));
    }

    bool is_solid(int i, int j, int k) const {
        if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) return true;   // the walls
        return solid[C(i, j, k)] != 0;
    }

    int cell_of(const Particle& q) const {
        const int i = clampv(static_cast<int>(q.p[0]), 0, nx - 1), j = clampv(static_cast<int>(q.p[1]), 0, ny - 1);
        const int k = clampv(static_cast<int>(q.p[2]), 0, nz - 1);
        return static_cast<int>(C(i, j, k));
    }

    void bucket() {
        cell_start.assign(cells() + 1, 0);
        for (const Particle& q : parts) ++cell_start[cell_of(q) + 1];
        for (size_t c = 0; c < cells(); ++c) cell_start[c + 1] += cell_start[c];
        order.resize(parts.size());
        std::vector<int> fill(cell_start.begin(), cell_start.end() - 1);
        for (size_t p = 0; p < parts.size(); ++p) order[fill[cell_of(parts[p])]++] = static_cast<int>(p);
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

    void seed(int c, int count, const std::array<float, 3>& vel) {
        const int i = c % nx, j = (c / nx) % ny, k = c / (nx * ny);
        for (int s = 0; s < count; ++s) {
            Particle q;
            const int sx = s & 1, sy = (s >> 1) & 1, sz = (s >> 2) & 1;   // 2 x 2 x 2 strata, jittered
            q.p[0] = i + (sx + rand01()) * 0.5f;
            q.p[1] = j + (sy + rand01()) * 0.5f;
            q.p[2] = k + (sz + rand01()) * 0.5f;
            q.v[0] = vel[0];
            q.v[1] = vel[1];
            q.v[2] = vel[2];
            parts.push_back(q);
        }
    }

    void emit(const LiquidSettings& s) {
        if (emitters.empty()) return;
        bucket();
        std::vector<uint8_t> remove(parts.size(), 0);
        bool any_remove = false;
        const size_t before = parts.size();
        for (auto& [id, e] : emitters)
            for (int c : e.cells) {
                if (solid[c]) continue;
                const int have = cell_start[c + 1] - cell_start[c];
                if (e.outflow) {
                    for (int q = cell_start[c]; q < cell_start[c + 1]; ++q) remove[order[q]] = 1;
                    any_remove = any_remove || have > 0;
                } else {
                    for (int q = cell_start[c]; q < cell_start[c + 1]; ++q) {   // keep the inflow's speed
                        Particle& p = parts[order[q]];
                        for (int a = 0; a < 3; ++a) p.v[a] = e.velocity[a];
                    }
                    if (have < s.particles_per_cell) seed(c, s.particles_per_cell - have, e.velocity);
                }
            }
        if (any_remove) {
            size_t out = 0;
            for (size_t p = 0; p < parts.size(); ++p)
                if (p >= before || !remove[p]) parts[out++] = parts[p];
            parts.resize(out);
        }
    }

    // Particle velocities onto the faces (trilinear weights), gathered per face.
    void to_grid() {
        bucket();
        valid_u.assign(u.size(), 0);
        valid_v.assign(v.size(), 0);
        valid_w.assign(w.size(), 0);
        auto gather = [&](int axis, int i, int j, int k, float& out) -> bool {
            const double fx = axis == 0 ? i : i + 0.5, fy = axis == 1 ? j : j + 0.5, fz = axis == 2 ? k : k + 0.5;
            double sw = 0, sv = 0;
            for (int c = k - 1; c <= k + (axis == 2 ? 0 : 1); ++c) {
                if (c < 0 || c >= nz) continue;
                for (int b = j - 1; b <= j + (axis == 1 ? 0 : 1); ++b) {
                    if (b < 0 || b >= ny) continue;
                    for (int a = i - 1; a <= i + (axis == 0 ? 0 : 1); ++a) {
                        if (a < 0 || a >= nx) continue;
                        const size_t cc = C(a, b, c);
                        for (int q = cell_start[cc]; q < cell_start[cc + 1]; ++q) {
                            const Particle& p = parts[order[q]];
                            const double wx = 1.0 - std::abs(p.p[0] - fx), wy = 1.0 - std::abs(p.p[1] - fy);
                            const double wz = 1.0 - std::abs(p.p[2] - fz);
                            if (wx <= 0 || wy <= 0 || wz <= 0) continue;
                            const double wt = wx * wy * wz;
                            sw += wt;
                            sv += wt * p.v[axis];
                        }
                    }
                }
            }
            if (sw <= 1e-9) return false;
            out = static_cast<float>(sv / sw);
            return true;
        };
        pool.parallel_for(nz + 1, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j <= ny; ++j)
                    for (int i = 0; i <= nx; ++i) {
                        if (k < nz && j < ny) {
                            float x = 0.f;
                            valid_u[U(i, j, k)] = gather(0, i, j, k, x);
                            u[U(i, j, k)] = x;
                        }
                        if (k < nz && i < nx) {
                            float x = 0.f;
                            valid_v[V(i, j, k)] = gather(1, i, j, k, x);
                            v[V(i, j, k)] = x;
                        }
                        if (j < ny && i < nx) {
                            float x = 0.f;
                            valid_w[W(i, j, k)] = gather(2, i, j, k, x);
                            w[W(i, j, k)] = x;
                        }
                    }
        });
        for (size_t c = 0; c < cells(); ++c)
            cell[c] = solid[c] ? SOLID : (cell_start[c + 1] > cell_start[c] ? LIQUID : AIR);
    }

    // Fill faces without particles from valid neighbours, `layers` deep (so sampling near the
    // surface sees sensible velocities).
    void extrapolate(std::vector<float>& f, std::vector<uint8_t>& valid, int sx, int sy, int sz, int layers) {
        std::vector<uint8_t> next;
        std::vector<float> g;
        for (int layer = 0; layer < layers; ++layer) {
            next = valid;
            g = f;
            pool.parallel_for(sz, [&](int k0, int k1) {
                for (int k = k0; k < k1; ++k)
                    for (int j = 0; j < sy; ++j)
                        for (int i = 0; i < sx; ++i) {
                            const size_t c = (size_t(k) * sy + j) * sx + i;
                            if (valid[c]) continue;
                            float s = 0.f;
                            int n = 0;
                            const int nb[6][3] = {{-1, 0, 0}, {1, 0, 0}, {0, -1, 0}, {0, 1, 0}, {0, 0, -1}, {0, 0, 1}};
                            for (auto& d : nb) {
                                const int a = i + d[0], b = j + d[1], e = k + d[2];
                                if (a < 0 || b < 0 || e < 0 || a >= sx || b >= sy || e >= sz) continue;
                                const size_t o = (size_t(e) * sy + b) * sx + a;
                                if (!valid[o]) continue;
                                s += f[o];
                                ++n;
                            }
                            if (n) {
                                g[c] = s / n;
                                next[c] = 1;
                            }
                        }
            });
            f.swap(g);
            valid.swap(next);
        }
    }

    void boundaries() {
        // faces into solids and walls move with them (normal component)
        pool.parallel_for(nz + 1, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j <= ny; ++j)
                    for (int i = 0; i <= nx; ++i) {
                        if (k < nz && j < ny) {
                            const bool a = is_solid(i - 1, j, k), b = is_solid(i, j, k);
                            if (a || b) {
                                const bool wall = i == 0 || i == nx;
                                u[U(i, j, k)] = wall ? 0.f : (a ? solid_vel[C(i - 1, j, k)][0] : solid_vel[C(i, j, k)][0]);
                            }
                        }
                        if (k < nz && i < nx) {
                            const bool a = is_solid(i, j - 1, k), b = is_solid(i, j, k);
                            if (a || b) {
                                const bool wall = j == 0 || j == ny;
                                v[V(i, j, k)] = wall ? 0.f : (a ? solid_vel[C(i, j - 1, k)][1] : solid_vel[C(i, j, k)][1]);
                            }
                        }
                        if (j < ny && i < nx) {
                            const bool a = is_solid(i, j, k - 1), b = is_solid(i, j, k);
                            if (a || b) {
                                const bool wall = k == 0 || k == nz;
                                w[W(i, j, k)] = wall ? 0.f : (a ? solid_vel[C(i, j, k - 1)][2] : solid_vel[C(i, j, k)][2]);
                            }
                        }
                    }
        });
    }

    double dot(const std::vector<double>& a, const std::vector<double>& b) {
        double total = 0;
        pool.parallel_for(static_cast<int>(a.size()), [&](int s, int e) {
            double part = 0;
            for (int i = s; i < e; ++i) part += a[i] * b[i];
            std::lock_guard<std::mutex> lock(sum_m);
            total += part;
        });
        return total;
    }

    void project(const LiquidSettings& s) {
        // rows: liquid cells
        std::vector<int> row(cells(), -1);
        std::vector<int> rows;
        for (size_t c = 0; c < cells(); ++c)
            if (cell[c] == LIQUID) {
                row[c] = static_cast<int>(rows.size());
                rows.push_back(static_cast<int>(c));
            }
        const int n = static_cast<int>(rows.size());
        if (n == 0) return;
        std::vector<std::array<int, 6>> nbr(n);
        std::vector<double> diag(n), rhs(n);
        pool.parallel_for(n, [&](int a, int b) {
            for (int r = a; r < b; ++r) {
                const int c = rows[r];
                const int i = c % nx, j = (c / nx) % ny, k = c / (nx * ny);
                const int d[6][3] = {{-1, 0, 0}, {1, 0, 0}, {0, -1, 0}, {0, 1, 0}, {0, 0, -1}, {0, 0, 1}};
                int count = 0;
                for (int q = 0; q < 6; ++q) {
                    const int x = i + d[q][0], y = j + d[q][1], z = k + d[q][2];
                    nbr[r][q] = -1;
                    if (is_solid(x, y, z)) continue;
                    ++count;
                    nbr[r][q] = row[C(x, y, z)];   // -1 for air (p = 0)
                }
                diag[r] = count;
                const double out = (u[U(i + 1, j, k)] - u[U(i, j, k)]) + (v[V(i, j + 1, k)] - v[V(i, j, k)]) +
                                   (w[W(i, j, k + 1)] - w[W(i, j, k)]);
                rhs[r] = -out;
            }
        });
        // Jacobi-preconditioned CG: (n q_c - sum q_nb) = -outflow
        std::vector<double> x(n, 0.0), r = rhs, z(n), p(n), Ap(n);
        auto apply = [&](const std::vector<double>& in, std::vector<double>& out) {
            pool.parallel_for(n, [&](int a, int b) {
                for (int q = a; q < b; ++q) {
                    double sum = diag[q] * in[q];
                    for (int e : nbr[q])
                        if (e >= 0) sum -= in[e];
                    out[q] = sum;
                }
            });
        };
        auto precond = [&](const std::vector<double>& in, std::vector<double>& out) {
            pool.parallel_for(n, [&](int a, int b) {
                for (int q = a; q < b; ++q) out[q] = diag[q] > 0 ? in[q] / diag[q] : in[q];
            });
        };
        precond(r, z);
        p = z;
        double rz = dot(r, z);
        const double r0 = std::sqrt(dot(r, r));
        if (r0 > 1e-12) {
            for (int it = 0; it < std::max(1, s.pressure_iterations); ++it) {
                apply(p, Ap);
                const double pAp = dot(p, Ap);
                if (std::abs(pAp) < 1e-30) break;
                const double alpha = rz / pAp;
                pool.parallel_for(n, [&](int a, int b) {
                    for (int q = a; q < b; ++q) {
                        x[q] += alpha * p[q];
                        r[q] -= alpha * Ap[q];
                    }
                });
                if (std::sqrt(dot(r, r)) <= s.pressure_tolerance * r0) break;
                precond(r, z);
                const double rz_new = dot(r, z);
                const double beta = rz_new / rz;
                rz = rz_new;
                pool.parallel_for(n, [&](int a, int b) {
                    for (int q = a; q < b; ++q) p[q] = z[q] + beta * p[q];
                });
            }
        }
        auto q = [&](int i, int j, int k) -> double {
            if (i < 0 || j < 0 || k < 0 || i >= nx || j >= ny || k >= nz) return 0.0;
            const int rr = row[C(i, j, k)];
            return rr >= 0 ? x[rr] : 0.0;
        };
        auto liquid = [&](int i, int j, int k) {
            return i >= 0 && j >= 0 && k >= 0 && i < nx && j < ny && k < nz && cell[C(i, j, k)] == LIQUID;
        };
        pool.parallel_for(nz + 1, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j <= ny; ++j)
                    for (int i = 0; i <= nx; ++i) {
                        if (k < nz && j < ny && !is_solid(i - 1, j, k) && !is_solid(i, j, k) &&
                            (liquid(i - 1, j, k) || liquid(i, j, k))) {
                            u[U(i, j, k)] -= static_cast<float>(q(i, j, k) - q(i - 1, j, k));
                            valid_u[U(i, j, k)] = 1;
                        }
                        if (k < nz && i < nx && !is_solid(i, j - 1, k) && !is_solid(i, j, k) &&
                            (liquid(i, j - 1, k) || liquid(i, j, k))) {
                            v[V(i, j, k)] -= static_cast<float>(q(i, j, k) - q(i, j - 1, k));
                            valid_v[V(i, j, k)] = 1;
                        }
                        if (j < ny && i < nx && !is_solid(i, j, k - 1) && !is_solid(i, j, k) &&
                            (liquid(i, j, k - 1) || liquid(i, j, k))) {
                            w[W(i, j, k)] -= static_cast<float>(q(i, j, k) - q(i, j, k - 1));
                            valid_w[W(i, j, k)] = 1;
                        }
                    }
        });
    }

    static float sample(const std::vector<float>& f, int sx, int sy, int sz, double gx, double gy, double gz) {
        gx = clampv(gx, 0.0, double(sx - 1));
        gy = clampv(gy, 0.0, double(sy - 1));
        gz = clampv(gz, 0.0, double(sz - 1));
        const int i = std::min(static_cast<int>(gx), std::max(0, sx - 2));
        const int j = std::min(static_cast<int>(gy), std::max(0, sy - 2));
        const int k = std::min(static_cast<int>(gz), std::max(0, sz - 2));
        const double fx = gx - i, fy = gy - j, fz = gz - k;
        const int i1 = std::min(i + 1, sx - 1), j1 = std::min(j + 1, sy - 1), k1 = std::min(k + 1, sz - 1);
        auto at = [&](int a, int b, int c) { return double(f[(size_t(c) * sy + b) * sx + a]); };
        const double x00 = at(i, j, k) + (at(i1, j, k) - at(i, j, k)) * fx;
        const double x10 = at(i, j1, k) + (at(i1, j1, k) - at(i, j1, k)) * fx;
        const double x01 = at(i, j, k1) + (at(i1, j, k1) - at(i, j, k1)) * fx;
        const double x11 = at(i, j1, k1) + (at(i1, j1, k1) - at(i, j1, k1)) * fx;
        const double y0 = x00 + (x10 - x00) * fy, y1 = x01 + (x11 - x01) * fy;
        return static_cast<float>(y0 + (y1 - y0) * fz);
    }

    std::array<double, 3> vel(const std::vector<float>& U_, const std::vector<float>& V_, const std::vector<float>& W_,
                              double x, double y, double z) const {
        return {sample(U_, nx + 1, ny, nz, x, y - 0.5, z - 0.5), sample(V_, nx, ny + 1, nz, x - 0.5, y, z - 0.5),
                sample(W_, nx, ny, nz + 1, x - 0.5, y - 0.5, z)};
    }

    void to_particles(const LiquidSettings& s, double dt) {
        const float flip = static_cast<float>(clampv(s.flip_ratio, 0.0, 1.0));
        const double scale = dt / h;
        pool.parallel_for(static_cast<int>(parts.size()), [&](int a, int b) {
            for (int q = a; q < b; ++q) {
                Particle& p = parts[q];
                const auto vn = vel(u, v, w, p.p[0], p.p[1], p.p[2]);
                const auto vo = vel(u_old, v_old, w_old, p.p[0], p.p[1], p.p[2]);
                for (int e = 0; e < 3; ++e)
                    p.v[e] = flip * static_cast<float>(p.v[e] + vn[e] - vo[e]) + (1.f - flip) * static_cast<float>(vn[e]);
                // RK2 through the new field
                const float old[3] = {p.p[0], p.p[1], p.p[2]};
                const double mx = p.p[0] + 0.5 * scale * vn[0], my = p.p[1] + 0.5 * scale * vn[1];
                const double mz = p.p[2] + 0.5 * scale * vn[2];
                const auto vm = vel(u, v, w, mx, my, mz);
                p.p[0] = static_cast<float>(clampv(p.p[0] + scale * vm[0], 1e-3, nx - 1e-3));
                p.p[1] = static_cast<float>(clampv(p.p[1] + scale * vm[1], 1e-3, ny - 1e-3));
                p.p[2] = static_cast<float>(clampv(p.p[2] + scale * vm[2], 1e-3, nz - 1e-3));
                const int i = static_cast<int>(p.p[0]), j = static_cast<int>(p.p[1]), k = static_cast<int>(p.p[2]);
                if (solid[C(i, j, k)]) {   // pushed into an obstacle: back out, moving with it
                    p.p[0] = old[0];
                    p.p[1] = old[1];
                    p.p[2] = old[2];
                    const auto& sv = solid_vel[C(i, j, k)];
                    for (int e = 0; e < 3; ++e) p.v[e] = sv[e];
                }
            }
        });
    }

    double max_speed() const {
        double m = 0;
        for (const Particle& p : parts) m = std::max(m, double(p.v[0] * p.v[0] + p.v[1] * p.v[1] + p.v[2] * p.v[2]));
        return std::sqrt(m);
    }

    void substep(const LiquidSettings& s, double dt) {
        emit(s);
        to_grid();
        extrapolate(u, valid_u, nx + 1, ny, nz, 2);
        extrapolate(v, valid_v, nx, ny + 1, nz, 2);
        extrapolate(w, valid_w, nx, ny, nz + 1, 2);
        u_old = u;
        v_old = v;
        w_old = w;
        const float g[3] = {static_cast<float>(s.gravity[0] * dt), static_cast<float>(s.gravity[1] * dt),
                            static_cast<float>(s.gravity[2] * dt)};
        for (float& x : u) x += g[0];
        for (float& x : v) x += g[1];
        for (float& x : w) x += g[2];
        boundaries();
        project(s);
        extrapolate(u, valid_u, nx + 1, ny, nz, 3);
        extrapolate(v, valid_v, nx, ny + 1, nz, 3);
        extrapolate(w, valid_w, nx, ny, nz + 1, 3);
        boundaries();
        to_particles(s, dt);
    }

    std::vector<float> phi(int sub, double radius) const {
        // Zhu & Bridson: distance to the weighted mean of nearby particles, minus the radius.
        const int mx = nx * sub + 1, my = ny * sub + 1, mz = nz * sub + 1;
        std::vector<float> out(size_t(mx) * my * mz);
        const double r = radius, R = 2.0 * r;   // in cells
        const int reach = static_cast<int>(std::ceil(R));
        const_cast<Impl*>(this)->pool.parallel_for(mz, [&](int k0, int k1) {
            for (int k = k0; k < k1; ++k)
                for (int j = 0; j < my; ++j)
                    for (int i = 0; i < mx; ++i) {
                        const double x = double(i) / sub, y = double(j) / sub, z = double(k) / sub;
                        double sw = 0, sx = 0, sy = 0, sz = 0;
                        const int ci = static_cast<int>(x), cj = static_cast<int>(y), ck = static_cast<int>(z);
                        for (int c = std::max(0, ck - reach); c <= std::min(nz - 1, ck + reach); ++c)
                            for (int b = std::max(0, cj - reach); b <= std::min(ny - 1, cj + reach); ++b)
                                for (int a = std::max(0, ci - reach); a <= std::min(nx - 1, ci + reach); ++a) {
                                    const size_t cc = C(a, b, c);
                                    for (int q = cell_start[cc]; q < cell_start[cc + 1]; ++q) {
                                        const Particle& p = parts[order[q]];
                                        const double dx = p.p[0] - x, dy = p.p[1] - y, dz = p.p[2] - z;
                                        const double s2 = (dx * dx + dy * dy + dz * dz) / (R * R);
                                        if (s2 >= 1.0) continue;
                                        const double t = 1.0 - s2, wt = t * t * t;
                                        sw += wt;
                                        sx += wt * p.p[0];
                                        sy += wt * p.p[1];
                                        sz += wt * p.p[2];
                                    }
                                }
                        double d = R;
                        if (sw > 0) {
                            const double ax = sx / sw - x, ay = sy / sw - y, az = sz / sw - z;
                            d = std::sqrt(ax * ax + ay * ay + az * az) - r;
                        }
                        out[(size_t(k) * my + j) * mx + i] = static_cast<float>(d * h);
                    }
        });
        return out;
    }
};

FlipSim::FlipSim(int nx, int ny, int nz, double voxel, std::array<double, 3> origin) {
    if (nx < 2 || ny < 2 || nz < 2 || nx > 1024 || ny > 1024 || nz > 1024)
        throw std::invalid_argument("liquid grid: 2..1024 cells per axis");
    if (size_t(nx) * ny * nz > size_t(32) << 20) throw std::invalid_argument("liquid grid: at most 32M cells");
    if (!(voxel > 0)) throw std::invalid_argument("liquid grid: voxel must be > 0");
    impl_ = std::make_unique<Impl>(nx, ny, nz, voxel, origin);
}

FlipSim::~FlipSim() = default;

int FlipSim::add_liquid(const std::vector<double>& verts, const std::vector<int>& tris, const std::array<double, 3>& velocity) {
    Impl& m = *impl_;
    if (m.solid_dirty) m.rebuild_solid();
    const auto cells = voxelize_mesh(verts, tris, m.nx, m.ny, m.nz, m.h, m.origin);
    const size_t before = m.parts.size();
    const std::array<float, 3> vel{static_cast<float>(velocity[0]), static_cast<float>(velocity[1]),
                                   static_cast<float>(velocity[2])};
    for (int c : cells)
        if (!m.solid[c]) m.seed(c, settings.particles_per_cell, vel);
    return static_cast<int>(m.parts.size() - before);
}

void FlipSim::set_emitter(int id, const std::vector<double>& verts, const std::vector<int>& tris,
                          const std::array<double, 3>& velocity, bool outflow) {
    Impl::Emitter e;
    e.cells = voxelize_mesh(verts, tris, impl_->nx, impl_->ny, impl_->nz, impl_->h, impl_->origin);
    e.velocity = {static_cast<float>(velocity[0]), static_cast<float>(velocity[1]), static_cast<float>(velocity[2])};
    e.outflow = outflow;
    impl_->emitters[id] = std::move(e);
}

void FlipSim::clear_emitter(int id) { impl_->emitters.erase(id); }

void FlipSim::set_obstacle(int id, const std::vector<double>& verts, const std::vector<int>& tris,
                           const std::array<double, 3>& velocity) {
    Impl::Obstacle o;
    o.cells = voxelize_mesh(verts, tris, impl_->nx, impl_->ny, impl_->nz, impl_->h, impl_->origin);
    o.velocity = {static_cast<float>(velocity[0]), static_cast<float>(velocity[1]), static_cast<float>(velocity[2])};
    impl_->obstacles[id] = std::move(o);
    impl_->solid_dirty = true;
}

void FlipSim::clear_obstacle(int id) {
    if (impl_->obstacles.erase(id)) impl_->solid_dirty = true;
}

int FlipSim::step(double dt) {
    if (!(dt > 0)) return 0;
    Impl& m = *impl_;
    if (m.solid_dirty) m.rebuild_solid();
    int steps = 0;
    double left = dt;
    while (left > 1e-9 && steps < 64) {
        const double g = std::sqrt(settings.gravity[0] * settings.gravity[0] + settings.gravity[1] * settings.gravity[1] +
                                   settings.gravity[2] * settings.gravity[2]);
        const double speed = std::max(m.max_speed() + g * left, 1e-6);   // what it may reach this step
        double h = std::min(left, settings.max_cfl * m.h / speed);
        if (left - h < 0.1 * h) h = left;
        m.substep(settings, h);
        left -= h;
        ++steps;
    }
    m.bucket();   // for mesh(), particles()
    return steps;
}

LiquidMesh FlipSim::mesh(int subdivide, double radius, int smooth) const {
    const Impl& m = *impl_;
    if (m.parts.empty()) return {};
    if (m.cell_start.size() != m.cells() + 1 || m.order.size() != m.parts.size()) const_cast<Impl&>(m).bucket();
    const int sub = clampv(subdivide, 1, 4);
    const auto phi = m.phi(sub, clampv(radius, 0.3, 3.0));
    LiquidMesh out = mesh_level_set(phi, m.nx * sub + 1, m.ny * sub + 1, m.nz * sub + 1, m.h / sub, m.origin);
    smooth_mesh(out, clampv(smooth, 0, 20));
    return out;
}

int FlipSim::particle_count() const { return static_cast<int>(impl_->parts.size()); }

std::vector<float> FlipSim::particles() const {
    std::vector<float> out;
    out.reserve(impl_->parts.size() * 3);
    for (const Particle& p : impl_->parts)
        for (int a = 0; a < 3; ++a) out.push_back(static_cast<float>(impl_->origin[a] + p.p[a] * impl_->h));
    return out;
}

double FlipSim::max_speed() const { return impl_->max_speed(); }

std::array<double, 3> FlipSim::mean_position() const {
    std::array<double, 3> s{0, 0, 0};
    if (impl_->parts.empty()) return s;
    for (const Particle& p : impl_->parts)
        for (int a = 0; a < 3; ++a) s[a] += p.p[a];
    for (int a = 0; a < 3; ++a) s[a] = impl_->origin[a] + s[a] / impl_->parts.size() * impl_->h;
    return s;
}

double FlipSim::volume() const {
    const Impl& m = *impl_;
    std::vector<uint8_t> occupied(m.cells(), 0);
    for (const Particle& p : m.parts) occupied[m.cell_of(p)] = 1;
    return std::count(occupied.begin(), occupied.end(), uint8_t(1)) * m.h * m.h * m.h;
}

int FlipSim::nx() const { return impl_->nx; }
int FlipSim::ny() const { return impl_->ny; }
int FlipSim::nz() const { return impl_->nz; }
double FlipSim::voxel() const { return impl_->h; }

}  // namespace easy3d
