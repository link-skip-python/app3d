// Rigid body physics on Jolt Physics (decision #61). A PhysicsWorld holds bodies made from simple
// shapes (box, sphere, capsule, convex hull) or triangle meshes (static / kinematic only, as Jolt
// does not collide two meshes); Python steps it frame by frame and caches the transforms
// (src/easy3d/sim/rigid.py). Jolt's headers stay in physics.cpp.
#pragma once

#include <array>
#include <memory>
#include <string>
#include <utility>
#include <vector>

#include "easy3d/math.hpp"

namespace easy3d {

enum class BodyShape : int { Box = 0, Sphere = 1, Capsule = 2, ConvexHull = 3, Mesh = 4 };
enum class BodyMotion : int { Static = 0, Dynamic = 1, Kinematic = 2 };

struct BodyDesc {
    BodyShape shape = BodyShape::ConvexHull;
    BodyMotion motion = BodyMotion::Dynamic;
    // Geometry in the body's frame, object scale already applied: vertices (xyz) and, for Mesh,
    // triangles (3 indices each). Box / sphere / capsule are fitted to the vertices' bounds.
    std::vector<double> verts;
    std::vector<int> tris;
    Vec3 position{0, 0, 0};
    std::array<double, 4> rotation{0, 0, 0, 1};   // quaternion x, y, z, w
    double mass = 1.0;                             // kg (dynamic)
    double friction = 0.5;
    double restitution = 0.0;
    double linear_damping = 0.04;
    double angular_damping = 0.1;
    Vec3 linear_velocity{0, 0, 0};
    Vec3 angular_velocity{0, 0, 0};                // rad/s
    bool start_asleep = false;                     // sleeping until something hits it (pre-fractured walls)
    bool ray_only = false;                         // static scenery for raycasts only: bodies pass through
    bool cloth_collider = false;                   // static / kinematic, only cloth meets it (Collision sim)
    bool ragdoll = false;                          // a ragdoll bone: switches kinematic <-> dynamic, meets
                                                   // Collision objects and cloth too
    bool ragdoll_collider = false;                 // static scenery only ragdolls meet
};

// Ragdoll joints (sim/ragdoll.py). Axes and pivot in world space at creation, when the two bodies
// are in the pose the limits are measured from. Angles in radians.
enum class JointKind : int { SwingTwist = 0, Hinge = 1 };
struct JointDesc {
    JointKind kind = JointKind::SwingTwist;
    int a = -1, b = -1;                 // parent body, child body
    Vec3 pivot{0, 0, 0};
    Vec3 twist_axis{0, 0, 1};           // swing-twist: along the child bone; hinge: the hinge axis
    Vec3 plane_axis{1, 0, 0};           // perpendicular to twist_axis
    double normal_half_cone = 0.5;      // swing-twist: swing about the normal (twist x plane) axis
    double plane_half_cone = 0.5;       // swing-twist: swing about plane_axis
    double twist_min = -0.5, twist_max = 0.5;   // swing-twist: twist; hinge: the hinge range
    double friction_torque = 0.0;       // N m resisting motion when no motor drives it
};

// Cloth: a Jolt soft body (XPBD edge, shear and bend constraints made from the faces). Vertices
// are in world space; inv_mass 0 pins a vertex (move it with move_cloth_pins).
struct ClothDesc {
    std::vector<double> verts;
    std::vector<int> tris;
    std::vector<double> inv_mass;   // per vertex (1 / kg); missing = 1
    double edge_compliance = 1e-5;  // m/N: 0 = inextensible
    double shear_compliance = 1e-4;
    double bend_compliance = 1.0;   // large = floppy (0.01 is card)
    int iterations = 10;
    double damping = 0.1;           // linear, 1/s
    double friction = 0.5;
    double pressure = 0.0;          // n R T for closed meshes (balloons)
    double thickness = 0.01;        // m: vertices keep this far from what they touch
    double gravity_factor = 1.0;
};

struct RayHit {
    int body = -1;
    double t = 0;
    Vec3 position{0, 0, 0};
    Vec3 normal{0, 0, 0};
};

class PhysicsWorld {
public:
    explicit PhysicsWorld(Vec3 gravity = Vec3(0, 0, -9.81), int max_bodies = 65536);
    ~PhysicsWorld();
    PhysicsWorld(const PhysicsWorld&) = delete;
    PhysicsWorld& operator=(const PhysicsWorld&) = delete;

    // Adds a body; returns its index (0, 1, 2... in order of adding). Throws on unusable geometry.
    int add_body(const BodyDesc& desc);
    int body_count() const;

    // Advances by dt seconds in `substeps` collision steps (at least 1).
    void step(double dt, int substeps = 1);

    // Position + rotation per body: px py pz qx qy qz qw (7 per body).
    std::vector<double> transforms() const;
    Vec3 linear_velocity(int body) const;
    Vec3 angular_velocity(int body) const;
    bool is_active(int body) const;

    // Kinematic bodies move to a target over the next step (velocities follow from it).
    void move_kinematic(int body, const Vec3& position, const std::array<double, 4>& rotation, double dt);
    void set_velocity(int body, const Vec3& linear, const Vec3& angular);
    void add_impulse(int body, const Vec3& impulse, const Vec3& point);
    void set_gravity(const Vec3& g);

    // Cloth bodies take indices like any other body.
    int add_cloth(const ClothDesc& desc);
    std::vector<double> cloth_positions(int body) const;   // world space, xyz per vertex
    // Pinned vertices (inv_mass 0) go to `positions` (world, xyz for every vertex; others ignored)
    // over the next step of dt seconds.
    void move_cloth_pins(int body, const std::vector<double>& positions, double dt);

    // Glue: holds two bodies in their current relative pose (a fixed constraint) until, in some step,
    // it has to pull harder than break_force (N) or twist harder than break_torque (N m); then it
    // breaks for good. <= 0: unbreakable. Returns the glue's index.
    int add_glue(int a, int b, double break_force, double break_torque);
    int glue_count() const;
    std::vector<int> broken_glue() const;   // indices, in the order they broke

    // Ragdolls: joints with limits, motors driving them to a target, bodies switching between
    // kinematic (following animation) and dynamic, and no collisions between listed pairs.
    int add_joint(const JointDesc& desc);
    // Drives a joint toward `target`: body b's rotation relative to body a's (R_b = R_a * target),
    // as a spring of `frequency` Hz (<= 0 turns the motor off) and damping ratio, up to max_torque N m.
    void set_joint_motor(int joint, const std::array<double, 4>& target, double frequency, double damping,
                         double max_torque);
    void set_motion(int body, BodyMotion motion);   // ragdoll bodies only
    void teleport(int body, const Vec3& position, const std::array<double, 4>& rotation);   // no velocity
    // The bodies form one collision group in which the listed pairs (indices into `bodies`, two per
    // pair) never collide.
    void no_collide(const std::vector<int>& bodies, const std::vector<int>& pairs);
    // Bodies to report contacts for; contacts() gives (body, fastest approach speed m/s) for each that
    // something else (not of its own collision group) touched since the last call.
    void watch_contacts(int body);
    std::vector<std::pair<int, double>> contacts();

    // Closest body hit by a ray from origin along dir (any length) up to max_t. With only_body >= 0,
    // that body alone, seen from inside too (back faces count, convex shapes are hollow): a ray from
    // just past where a bullet entered finds where it would come out.
    RayHit raycast(const Vec3& origin, const Vec3& dir, double max_t, int only_body = -1) const;

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace easy3d
