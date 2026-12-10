// Liquids: FLIP (fluid-implicit particle) on a MAC grid (sim/liquid.py drives it).
//
// Particles carry the liquid and its velocity; each step they are splatted onto the grid, gravity
// is added, a pressure solve (Jacobi-preconditioned conjugate gradients over the liquid cells, air
// at zero pressure, solids and the domain walls as no-flow) makes the flow incompressible, and the
// particles take back the grid's change in velocity (FLIP, blended with a little PIC to damp noise)
// before moving through it (RK2), pushed out of obstacles. Emitters fill their cells with
// particles; outflows delete them. The surface is a level set built from the particles (Zhu &
// Bridson's smoothed spheres) meshed by Manifold. CPU, multithreaded.
#pragma once

#include <array>
#include <memory>
#include <vector>

namespace easy3d {

struct LiquidSettings {
    std::array<double, 3> gravity{0, 0, -9.81};
    double flip_ratio = 0.95;        // 1 = pure FLIP (lively, noisy), 0 = PIC (smooth, viscous-looking)
    int particles_per_cell = 8;       // emitters seed this many (jittered 2 x 2 x 2)
    int pressure_iterations = 300;    // conjugate gradient cap
    double pressure_tolerance = 1e-5;
    double max_cfl = 1.5;             // cells a particle may move per step
};

struct LiquidMesh {
    std::vector<double> verts;   // x, y, z
    std::vector<int> tris;
};

class FlipSim {
public:
    FlipSim(int nx, int ny, int nz, double voxel, std::array<double, 3> origin);
    ~FlipSim();
    FlipSim(const FlipSim&) = delete;
    FlipSim& operator=(const FlipSim&) = delete;

    LiquidSettings settings;

    // Fill the cells a closed mesh covers with liquid now (moving at `velocity`).
    // Returns the particles added.
    int add_liquid(const std::vector<double>& verts, const std::vector<int>& tris, const std::array<double, 3>& velocity);
    // Inflow `id`: keeps its cells full of liquid moving at `velocity`; outflow: empties them.
    void set_emitter(int id, const std::vector<double>& verts, const std::vector<int>& tris,
                     const std::array<double, 3>& velocity, bool outflow = false);
    void clear_emitter(int id);
    void set_obstacle(int id, const std::vector<double>& verts, const std::vector<int>& tris,
                      const std::array<double, 3>& velocity);
    void clear_obstacle(int id);

    int step(double dt);   // returns the steps taken (CFL)

    // Surface mesh: cells refined `subdivide` times per axis (1 = the sim grid), particle radius in cells,
    // `smooth` Taubin passes (shrink-free smoothing of the particle bumps).
    LiquidMesh mesh(int subdivide = 1, double radius = 0.5, int smooth = 3) const;

    int particle_count() const;
    std::vector<float> particles() const;   // x, y, z per particle
    double max_speed() const;               // of the particles
    std::array<double, 3> mean_position() const;
    double volume() const;                  // liquid cells x cell volume
    int nx() const;
    int ny() const;
    int nz() const;
    double voxel() const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// A closed mesh around where phi < 0 (phi on grid points origin + (i, j, k) * voxel, x fastest).
// Exposed for tests; used by FlipSim::mesh.
LiquidMesh mesh_level_set(const std::vector<float>& phi, int nx, int ny, int nz, double voxel,
                          const std::array<double, 3>& origin);
// Taubin smoothing (lambda / mu passes: smooths without shrinking), in place.
void smooth_mesh(LiquidMesh& m, int passes);

}  // namespace easy3d
