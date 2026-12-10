// Smoke and fire: an Eulerian gas solver on a uniform MAC grid (sim/smoke.py drives it).
//
// Each step: emitters write density / heat / fuel (and optionally velocity) into the cells their
// meshes cover; fuel above the ignition temperature burns into flame, heat and smoke; hot gas rises
// and dense smoke sinks (buoyancy along -gravity); vorticity confinement puts back the small swirls
// the grid smears out; velocities are advected semi-Lagrangian (RK2 back-trace) and the scalars
// with clamped MacCormack; a pressure solve (red-black SOR, warm-started) makes the flow
// divergence free around obstacles. Domain walls are open (gas leaves) unless closed.
// CPU, multithreaded; the grids come out in read_vdb's form for the path tracer.
#pragma once

#include <array>
#include <memory>
#include <vector>

#include "easy3d/vdb.hpp"

namespace easy3d {

struct GasSettings {
    std::array<double, 3> gravity{0, 0, -9.81};
    double smoke_buoyancy = 0.0;   // dense smoke sinks by this much (m/s^2 per unit density)
    double heat_buoyancy = 1.5;    // hot gas rises by this much (m/s^2 per unit heat)
    double vorticity = 0.25;       // confinement strength
    double dissipation = 0.0;      // smoke fades: fraction lost per second
    double cooling = 0.8;          // heat lost per second (fraction)
    double burn_rate = 2.5;        // fuel burnt per second (fraction)
    double ignition = 0.6;         // heat at which fuel burns
    double flame_smoke = 0.6;      // smoke made per unit fuel burnt
    double flame_heat = 2.0;       // heat made per unit fuel burnt
    double flame_decay = 12.0;     // flame field fades per second once the fuel is gone
    double emit_noise = 0.6;       // emitters flicker: each cell emits 1 - noise..1 of its amount, per step
    int pressure_iterations = 60;
    bool closed_walls = false;     // walls stop gas instead of letting it out
    double max_cfl = 2.5;          // cells a step may move gas; longer steps are split
};

class GasSim {
public:
    // Cells nx x ny x nz of `voxel` metres; `origin` is the domain's minimum corner (world).
    GasSim(int nx, int ny, int nz, double voxel, std::array<double, 3> origin);
    ~GasSim();
    GasSim(const GasSim&) = delete;
    GasSim& operator=(const GasSim&) = delete;

    GasSettings settings;

    // Emitter `id` covers the cells inside a closed mesh (or, for planes and open meshes, the cells
    // their surface passes through). verts: world xyz flat; tris: indices. Inflow keeps its cells topped up with
    // density / heat / fuel and (if use_velocity) pushes the gas at `velocity`; outflow empties them.
    // Call again to move it (an animated emitter); clear_emitter to stop it.
    void set_emitter(int id, const std::vector<double>& verts, const std::vector<int>& tris, double density,
                     double heat, double fuel, const std::array<double, 3>& velocity, bool use_velocity,
                     bool outflow = false);
    void clear_emitter(int id);
    // Obstacle `id`: solid cells the gas flows around (moving at `velocity`).
    void set_obstacle(int id, const std::vector<double>& verts, const std::vector<int>& tris,
                      const std::array<double, 3>& velocity);
    void clear_obstacle(int id);

    // Advance by dt seconds (split into steps that keep the flow within max_cfl cells).
    // Returns the number of steps taken.
    int step(double dt);

    // "density", "heat", "fuel", "flame" or "speed" as a dense block (x fastest) in read_vdb's form.
    VdbVolume grid(const std::string& name) const;
    int nx() const;
    int ny() const;
    int nz() const;
    double voxel() const;
    // The cells an emitter / obstacle covers (tests and debugging).
    int emitter_cells(int id) const;
    int obstacle_cells() const;
    // Total smoke (sum of density x cell volume) and the largest speed (m/s).
    double total_density() const;
    double max_speed() const;
    // Velocity at a world point (trilinear on the faces).
    std::array<double, 3> velocity_at(const std::array<double, 3>& p) const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// Cells (x fastest, nx x ny x nz grid of `voxel` at `origin`) whose centres are inside a closed
// mesh; when none are (open meshes, planes, things thinner than a cell), the cells its surface
// passes through. Exposed for tests.
std::vector<int> voxelize_mesh(const std::vector<double>& verts, const std::vector<int>& tris, int nx, int ny, int nz,
                               double voxel, const std::array<double, 3>& origin);

}  // namespace easy3d
