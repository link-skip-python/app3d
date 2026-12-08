// Simulation solvers (all TODO). Python classes in src/easy3d/sim/ reference these by name.
#pragma once

#include <string>
#include <vector>

#include "easy3d/math.hpp"

namespace easy3d {

struct SimEvent {          // emitted by solvers, consumed by fracture / sound maker
    std::string type;      // "impact", "gunshot", "footstep", ...
    int frame = 0;
    Vec3 position;
    Vec3 normal;
    double energy = 0.0;
};

class Solver {
public:
    virtual ~Solver() = default;
    virtual std::string name() const = 0;
    virtual void reset() {}
    virtual void step(double /*dt*/) {}           // TODO(impl) in each solver
    std::vector<SimEvent> events;                 // filled during step()
};

class RigidBodySolver : public Solver {
public:
    std::string name() const override { return "Rigid Body"; }
};

class ClothSolver : public Solver {
public:
    std::string name() const override { return "Cloth"; }
};

class FluidSolver : public Solver {
public:
    std::string name() const override { return "Fluid"; }
};

class BallisticsSolver : public Solver {
public:
    std::string name() const override { return "Ballistics"; }
    Vec3 origin, direction{1, 0, 0};
    double muzzle_velocity = 900.0;
    // TODO(impl): integrate projectile with drag + gravity, ray-cast for impacts
};

class RagdollSolver : public Solver {
public:
    std::string name() const override { return "Ragdoll"; }
};

}  // namespace easy3d
