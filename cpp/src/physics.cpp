// Rigid body world on Jolt Physics (see physics.hpp).
#include "easy3d/physics.hpp"

#include <Jolt/Jolt.h>

#include <Jolt/Core/Factory.h>
#include <Jolt/Core/JobSystemThreadPool.h>
#include <Jolt/Core/TempAllocator.h>
#include <Jolt/Physics/Body/BodyCreationSettings.h>
#include <Jolt/Physics/Collision/CastResult.h>
#include <Jolt/Physics/Collision/CollisionCollectorImpl.h>
#include <Jolt/Physics/Collision/RayCast.h>
#include <Jolt/Physics/Collision/Shape/BoxShape.h>
#include <Jolt/Physics/Collision/Shape/CapsuleShape.h>
#include <Jolt/Physics/Collision/Shape/ConvexHullShape.h>
#include <Jolt/Physics/Collision/Shape/MeshShape.h>
#include <Jolt/Physics/Collision/Shape/RotatedTranslatedShape.h>
#include <Jolt/Physics/Collision/Shape/SphereShape.h>
#include <Jolt/Physics/Body/BodyLock.h>
#include <Jolt/Physics/Collision/ContactListener.h>
#include <Jolt/Physics/Collision/GroupFilterTable.h>
#include <Jolt/Physics/Constraints/FixedConstraint.h>
#include <Jolt/Physics/Constraints/HingeConstraint.h>
#include <Jolt/Physics/Constraints/SwingTwistConstraint.h>
#include <Jolt/Physics/PhysicsSettings.h>
#include <Jolt/Physics/SoftBody/SoftBodyCreationSettings.h>
#include <Jolt/Physics/SoftBody/SoftBodyMotionProperties.h>
#include <Jolt/Physics/SoftBody/SoftBodySharedSettings.h>
#include <Jolt/Physics/PhysicsSystem.h>
#include <Jolt/RegisterTypes.h>

#include <algorithm>
#include <cmath>
#include <cstdarg>
#include <mutex>
#include <stdexcept>
#include <thread>
#include <unordered_map>

namespace easy3d {

namespace {

using JPH::uint;

// Object layers: things that never move, everything else (dynamic and kinematic), ray-only
// scenery that bullets hit but bodies pass through (sim/ballistics.py), cloth, and static
// colliders only cloth meets (the Collision simulation).
namespace layers {
constexpr JPH::ObjectLayer STATIC = 0;
constexpr JPH::ObjectLayer MOVING = 1;
constexpr JPH::ObjectLayer RAY_ONLY = 2;
constexpr JPH::ObjectLayer SOFT = 3;
constexpr JPH::ObjectLayer COLLIDER = 4;
constexpr JPH::ObjectLayer RAGDOLL = 5;   // moving, and also meets COLLIDER
constexpr JPH::ObjectLayer RAGDOLL_ONLY = 6;   // static scenery only ragdolls stand on
constexpr JPH::ObjectLayer COUNT = 7;
}  // namespace layers

namespace bp {
constexpr JPH::BroadPhaseLayer STATIC(0);
constexpr JPH::BroadPhaseLayer MOVING(1);
constexpr uint COUNT = 2;
}  // namespace bp

class PairFilter final : public JPH::ObjectLayerPairFilter {
public:
    bool ShouldCollide(JPH::ObjectLayer a, JPH::ObjectLayer b) const override {
        if (a == layers::RAY_ONLY || b == layers::RAY_ONLY) return false;
        if (a == layers::RAGDOLL_ONLY || b == layers::RAGDOLL_ONLY) return a == layers::RAGDOLL || b == layers::RAGDOLL;
        if (a == layers::COLLIDER || b == layers::COLLIDER) {
            const JPH::ObjectLayer o = a == layers::COLLIDER ? b : a;
            return o == layers::SOFT || o == layers::RAGDOLL;
        }
        if (a == layers::RAGDOLL) a = layers::MOVING;
        if (b == layers::RAGDOLL) b = layers::MOVING;
        if (a == layers::SOFT || b == layers::SOFT) return a != b;   // Jolt: no cloth against cloth
        return a == layers::MOVING || b == layers::MOVING;
    }
};

class BroadPhaseLayers final : public JPH::BroadPhaseLayerInterface {
public:
    uint GetNumBroadPhaseLayers() const override { return bp::COUNT; }
    JPH::BroadPhaseLayer GetBroadPhaseLayer(JPH::ObjectLayer l) const override {
        return l == layers::MOVING || l == layers::SOFT || l == layers::RAGDOLL ? bp::MOVING : bp::STATIC;
    }
#if defined(JPH_EXTERNAL_PROFILE) || defined(JPH_PROFILE_ENABLED)
    const char* GetBroadPhaseLayerName(JPH::BroadPhaseLayer l) const override {
        return l == bp::STATIC ? "static" : "moving";
    }
#endif
};

class ObjectVsBroadPhase final : public JPH::ObjectVsBroadPhaseLayerFilter {
public:
    bool ShouldCollide(JPH::ObjectLayer l, JPH::BroadPhaseLayer b) const override {
        if (l == layers::RAY_ONLY) return false;
        return l == layers::MOVING || l == layers::SOFT || l == layers::RAGDOLL || b == bp::MOVING;
    }
};

void trace_silent(const char*, ...) {}

void jolt_init() {
    static std::once_flag once;
    std::call_once(once, [] {
        JPH::RegisterDefaultAllocator();
        JPH::Trace = trace_silent;
        JPH::Factory::sInstance = new JPH::Factory();
        JPH::RegisterTypes();
    });
}

JPH::Vec3 jv(const Vec3& v) { return JPH::Vec3(static_cast<float>(v.x), static_cast<float>(v.y), static_cast<float>(v.z)); }
JPH::RVec3 jr(const Vec3& v) { return JPH::RVec3(static_cast<JPH::Real>(v.x), static_cast<JPH::Real>(v.y), static_cast<JPH::Real>(v.z)); }
Vec3 ev(JPH::Vec3Arg v) { return Vec3(v.GetX(), v.GetY(), v.GetZ()); }
JPH::Quat jq(const std::array<double, 4>& q) {
    JPH::Quat r(static_cast<float>(q[0]), static_cast<float>(q[1]), static_cast<float>(q[2]), static_cast<float>(q[3]));
    return r.LengthSq() > 1e-12f ? r.Normalized() : JPH::Quat::sIdentity();
}

JPH::RefConst<JPH::Shape> build(const JPH::ShapeSettings& s) {
    JPH::ShapeSettings::ShapeResult r = s.Create();
    if (r.HasError()) return nullptr;
    return r.Get();
}

// Box / sphere / capsule fitted to the vertices' bounds, centred where the bounds are.
JPH::RefConst<JPH::Shape> primitive(BodyShape kind, const Vec3& lo, const Vec3& hi) {
    const Vec3 c = (lo + hi) * 0.5;
    Vec3 half = (hi - lo) * 0.5;
    const double min_half = 0.005;   // flat meshes (a ground plane) still get some thickness
    half = Vec3(std::max(half.x, min_half), std::max(half.y, min_half), std::max(half.z, min_half));
    JPH::RefConst<JPH::Shape> inner;
    JPH::Quat rot = JPH::Quat::sIdentity();
    if (kind == BodyShape::Sphere) {
        inner = new JPH::SphereShape(static_cast<float>(std::max({half.x, half.y, half.z})));
    } else if (kind == BodyShape::Capsule) {   // along Z; Jolt's capsules run along Y
        const double r = std::max(half.x, half.y);
        const double hh = std::max(half.z - r, 0.001);
        inner = new JPH::CapsuleShape(static_cast<float>(hh), static_cast<float>(r));
        rot = JPH::Quat::sRotation(JPH::Vec3::sAxisX(), 0.5f * JPH::JPH_PI);
    } else {
        const double smallest = std::min({half.x, half.y, half.z});
        const float cr = static_cast<float>(std::min(0.05, smallest * 0.5));
        inner = new JPH::BoxShape(jv(half), cr);
    }
    if (c.dot(c) < 1e-18 && kind != BodyShape::Capsule) return inner;
    return build(JPH::RotatedTranslatedShapeSettings(jv(c), rot, inner));
}

}  // namespace

// Records the fastest approach speed of anything touching a watched body (ragdoll impact activation).
class Contacts final : public JPH::ContactListener {
public:
    std::mutex mutex;
    std::unordered_map<uint32_t, double> watched;   // body id -> fastest since the last read (-1: none)

    void OnContactAdded(const JPH::Body& b1, const JPH::Body& b2, const JPH::ContactManifold& m,
                        JPH::ContactSettings&) override { record(b1, b2, m); }
    void OnContactPersisted(const JPH::Body& b1, const JPH::Body& b2, const JPH::ContactManifold& m,
                            JPH::ContactSettings&) override { record(b1, b2, m); }

private:
    void record(const JPH::Body& b1, const JPH::Body& b2, const JPH::ContactManifold& m) {
        if (watched.empty()) return;
        const uint32_t i1 = b1.GetID().GetIndexAndSequenceNumber(), i2 = b2.GetID().GetIndexAndSequenceNumber();
        const bool w1 = watched.count(i1) != 0, w2 = watched.count(i2) != 0;
        if (!w1 && !w2) return;
        if (b1.GetCollisionGroup().GetGroupID() != JPH::CollisionGroup::cInvalidGroup &&
            b1.GetCollisionGroup().GetGroupID() == b2.GetCollisionGroup().GetGroupID())
            return;   // its own ragdoll
        const JPH::RVec3 p = m.GetWorldSpaceContactPointOn1(0);
        const JPH::Vec3 rel = b2.GetPointVelocity(p) - b1.GetPointVelocity(p);
        const double speed = std::abs(static_cast<double>(rel.Dot(m.mWorldSpaceNormal)));
        std::lock_guard<std::mutex> lock(mutex);
        if (w1) watched[i1] = std::max(watched[i1], speed);
        if (w2) watched[i2] = std::max(watched[i2], speed);
    }
};

struct PhysicsWorld::Impl {
    Contacts contacts;
    struct Joint {
        JPH::Ref<JPH::TwoBodyConstraint> constraint;
        JointKind kind;
        JPH::Vec3 hinge_axis1;   // hinge: axis in body a's space
        JPH::Quat rest;          // hinge: body b's rotation relative to body a's at creation
    };
    std::vector<Joint> joints;
    uint32_t next_group = 1;
    void wake(const Joint& j) {
        JPH::BodyInterface& bi = system.GetBodyInterface();
        bi.ActivateBody(j.constraint->GetBody1()->GetID());
        bi.ActivateBody(j.constraint->GetBody2()->GetID());
    }
    BroadPhaseLayers bpl;
    ObjectVsBroadPhase ovb;
    PairFilter pairs;
    std::unique_ptr<JPH::TempAllocatorImpl> temp;
    std::unique_ptr<JPH::JobSystemThreadPool> jobs;
    JPH::PhysicsSystem system;
    std::vector<JPH::BodyID> bodies;
    std::unordered_map<uint32_t, int> index_of;
    struct Glue {
        JPH::Ref<JPH::FixedConstraint> constraint;
        double break_force, break_torque;
        bool broken = false;
    };
    std::vector<Glue> glue;
    std::vector<int> broken;

    ~Impl() {
        for (Joint& j : joints) system.RemoveConstraint(j.constraint);
        joints.clear();
        for (Glue& g : glue)
            if (!g.broken) system.RemoveConstraint(g.constraint);
        glue.clear();
        JPH::BodyInterface& bi = system.GetBodyInterface();
        for (const JPH::BodyID& id : bodies) {
            if (bi.IsAdded(id)) bi.RemoveBody(id);
            bi.DestroyBody(id);
        }
    }
    const JPH::BodyID& id(int body) const {
        if (body < 0 || static_cast<size_t>(body) >= bodies.size()) throw std::out_of_range("no such body");
        return bodies[static_cast<size_t>(body)];
    }
};

PhysicsWorld::PhysicsWorld(Vec3 gravity, int max_bodies) : impl_(std::make_unique<Impl>()) {
    jolt_init();
    impl_->temp = std::make_unique<JPH::TempAllocatorImpl>(64 * 1024 * 1024);
    const int threads = std::max(1, static_cast<int>(std::thread::hardware_concurrency()) - 1);
    impl_->jobs = std::make_unique<JPH::JobSystemThreadPool>(JPH::cMaxPhysicsJobs, JPH::cMaxPhysicsBarriers, threads);
    const uint n = static_cast<uint>(std::max(16, max_bodies));
    impl_->system.Init(n, 0, n, std::max<uint>(n, 10240), impl_->bpl, impl_->ovb, impl_->pairs);
    impl_->system.SetGravity(jv(gravity));
    impl_->system.SetContactListener(&impl_->contacts);
}

PhysicsWorld::~PhysicsWorld() = default;

int PhysicsWorld::add_body(const BodyDesc& d) {
    const size_t nv = d.verts.size() / 3;
    if (nv == 0) throw std::invalid_argument("a rigid body needs vertices");
    Vec3 lo(1e300, 1e300, 1e300), hi(-1e300, -1e300, -1e300);
    for (size_t i = 0; i < nv; ++i) {
        const Vec3 p(d.verts[3 * i], d.verts[3 * i + 1], d.verts[3 * i + 2]);
        lo = Vec3(std::min(lo.x, p.x), std::min(lo.y, p.y), std::min(lo.z, p.z));
        hi = Vec3(std::max(hi.x, p.x), std::max(hi.y, p.y), std::max(hi.z, p.z));
    }
    BodyShape kind = d.shape;
    if (kind == BodyShape::Mesh && d.motion == BodyMotion::Dynamic) kind = BodyShape::ConvexHull;   // Jolt: no mesh vs mesh
    JPH::RefConst<JPH::Shape> shape;
    if (kind == BodyShape::ConvexHull) {
        JPH::Array<JPH::Vec3> pts;
        const size_t stride = std::max<size_t>(1, nv / 4000);   // the hull builder is O(n log n); thin dense meshes
        for (size_t i = 0; i < nv; i += stride) pts.push_back(JPH::Vec3(static_cast<float>(d.verts[3 * i]),
                                                                          static_cast<float>(d.verts[3 * i + 1]),
                                                                          static_cast<float>(d.verts[3 * i + 2])));
        shape = build(JPH::ConvexHullShapeSettings(pts, 0.01f));
        if (!shape) kind = BodyShape::Box;   // flat or degenerate: a (thin) box
    } else if (kind == BodyShape::Mesh) {
        JPH::VertexList vl;
        vl.reserve(nv);
        for (size_t i = 0; i < nv; ++i)
            vl.push_back(JPH::Float3(static_cast<float>(d.verts[3 * i]), static_cast<float>(d.verts[3 * i + 1]),
                                     static_cast<float>(d.verts[3 * i + 2])));
        JPH::IndexedTriangleList tl;
        for (size_t t = 0; t + 2 < d.tris.size(); t += 3) {
            const int a = d.tris[t], b = d.tris[t + 1], c = d.tris[t + 2];
            if (a < 0 || b < 0 || c < 0 || static_cast<size_t>(std::max({a, b, c})) >= nv) continue;
            tl.push_back(JPH::IndexedTriangle(static_cast<uint32_t>(a), static_cast<uint32_t>(b), static_cast<uint32_t>(c)));
        }
        if (!tl.empty()) shape = build(JPH::MeshShapeSettings(vl, tl));
        if (!shape) kind = BodyShape::Box;
    }
    if (!shape) shape = primitive(kind, lo, hi);
    if (!shape) throw std::runtime_error("could not build a collision shape");

    const JPH::EMotionType motion = d.motion == BodyMotion::Static     ? JPH::EMotionType::Static
                                    : d.motion == BodyMotion::Kinematic ? JPH::EMotionType::Kinematic
                                                                        : JPH::EMotionType::Dynamic;
    JPH::BodyCreationSettings s(shape, jr(d.position), jq(d.rotation), motion,
                                d.ray_only ? layers::RAY_ONLY
                                : d.cloth_collider ? layers::COLLIDER
                                : d.ragdoll ? layers::RAGDOLL
                                : d.ragdoll_collider ? layers::RAGDOLL_ONLY
                                : d.motion == BodyMotion::Static ? layers::STATIC : layers::MOVING);
    if ((d.cloth_collider || d.ragdoll_collider) && motion == JPH::EMotionType::Dynamic) s.mMotionType = JPH::EMotionType::Static;
    s.mFriction = static_cast<float>(std::max(d.friction, 0.0));
    s.mRestitution = static_cast<float>(std::clamp(d.restitution, 0.0, 1.0));
    s.mLinearDamping = static_cast<float>(std::max(d.linear_damping, 0.0));
    s.mAngularDamping = static_cast<float>(std::max(d.angular_damping, 0.0));
    if (d.ragdoll) s.mAllowDynamicOrKinematic = true;
    if (d.motion == BodyMotion::Dynamic || d.ragdoll) {
        s.mOverrideMassProperties = JPH::EOverrideMassProperties::CalculateInertia;
        s.mMassPropertiesOverride.mMass = static_cast<float>(std::max(d.mass, 1e-3));
        s.mMotionQuality = JPH::EMotionQuality::LinearCast;   // fast small things do not tunnel
        s.mLinearVelocity = jv(d.linear_velocity);
        s.mAngularVelocity = jv(d.angular_velocity);
    }
    s.mAllowSleeping = true;
    JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    const bool wake = d.motion != BodyMotion::Static && !d.start_asleep;
    const JPH::BodyID id = bi.CreateAndAddBody(s, wake ? JPH::EActivation::Activate : JPH::EActivation::DontActivate);
    if (id.IsInvalid()) throw std::runtime_error("too many rigid bodies");
    const int index = static_cast<int>(impl_->bodies.size());
    impl_->bodies.push_back(id);
    impl_->index_of[id.GetIndexAndSequenceNumber()] = index;
    return index;
}

int PhysicsWorld::body_count() const { return static_cast<int>(impl_->bodies.size()); }

void PhysicsWorld::step(double dt, int substeps) {
    if (dt <= 0) return;
    impl_->system.OptimizeBroadPhase();
    impl_->system.Update(static_cast<float>(dt), std::max(1, substeps), impl_->temp.get(), impl_->jobs.get());
    // Glue that had to push past its strength in the last collision step lets go.
    const double h = dt / std::max(1, substeps);
    for (size_t i = 0; i < impl_->glue.size(); ++i) {
        auto& g = impl_->glue[i];
        if (g.broken || !g.constraint->GetEnabled()) continue;
        const double f = g.constraint->GetTotalLambdaPosition().Length() / h;
        const double t = g.constraint->GetTotalLambdaRotation().Length() / h;
        if ((g.break_force > 0 && f > g.break_force) || (g.break_torque > 0 && t > g.break_torque)) {
            impl_->system.RemoveConstraint(g.constraint);
            g.broken = true;
            impl_->broken.push_back(static_cast<int>(i));
        }
    }
}

int PhysicsWorld::add_cloth(const ClothDesc& d) {
    const size_t nv = d.verts.size() / 3;
    if (nv < 3 || d.tris.size() < 3) throw std::invalid_argument("cloth needs at least one triangle");
    JPH::Ref<JPH::SoftBodySharedSettings> shared = new JPH::SoftBodySharedSettings;
    shared->mVertices.reserve(nv);
    for (size_t i = 0; i < nv; ++i) {
        const float im = i < d.inv_mass.size() ? static_cast<float>(std::max(d.inv_mass[i], 0.0)) : 1.0f;
        shared->mVertices.emplace_back(JPH::Float3(static_cast<float>(d.verts[3 * i]), static_cast<float>(d.verts[3 * i + 1]),
                                                   static_cast<float>(d.verts[3 * i + 2])),
                                       JPH::Float3(0, 0, 0), im);
    }
    for (size_t t = 0; t + 2 < d.tris.size(); t += 3) {
        const int a = d.tris[t], b = d.tris[t + 1], c = d.tris[t + 2];
        if (a < 0 || b < 0 || c < 0 || static_cast<size_t>(std::max({a, b, c})) >= nv || a == b || b == c || a == c) continue;
        shared->AddFace(JPH::SoftBodySharedSettings::Face(uint32_t(a), uint32_t(b), uint32_t(c)));
    }
    if (shared->mFaces.empty()) throw std::invalid_argument("cloth needs at least one triangle");
    const JPH::SoftBodySharedSettings::VertexAttributes attr(static_cast<float>(std::max(d.edge_compliance, 0.0)),
                                                             static_cast<float>(std::max(d.shear_compliance, 0.0)),
                                                             static_cast<float>(std::max(d.bend_compliance, 0.0)));
    shared->CreateConstraints(&attr, 1, JPH::SoftBodySharedSettings::EBendType::Dihedral);
    shared->Optimize();
    JPH::SoftBodyCreationSettings s(shared, JPH::RVec3::sZero(), JPH::Quat::sIdentity(), layers::SOFT);
    s.mNumIterations = static_cast<uint32_t>(std::clamp(d.iterations, 1, 200));
    s.mLinearDamping = static_cast<float>(std::max(d.damping, 0.0));
    s.mFriction = static_cast<float>(std::max(d.friction, 0.0));
    s.mPressure = static_cast<float>(std::max(d.pressure, 0.0));
    s.mVertexRadius = static_cast<float>(std::max(d.thickness, 0.0));
    s.mGravityFactor = static_cast<float>(d.gravity_factor);
    s.mUpdatePosition = false;   // the body stays at the origin: its vertices are in world space
    s.mFacesDoubleSided = true;
    JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    const JPH::BodyID id = bi.CreateAndAddSoftBody(s, JPH::EActivation::Activate);
    if (id.IsInvalid()) throw std::runtime_error("too many bodies");
    const int index = static_cast<int>(impl_->bodies.size());
    impl_->bodies.push_back(id);
    impl_->index_of[id.GetIndexAndSequenceNumber()] = index;
    return index;
}

std::vector<double> PhysicsWorld::cloth_positions(int body) const {
    std::vector<double> out;
    JPH::BodyLockRead lock(impl_->system.GetBodyLockInterface(), impl_->id(body));
    if (!lock.Succeeded() || !lock.GetBody().IsSoftBody()) throw std::invalid_argument("not a cloth body");
    const JPH::Body& b = lock.GetBody();
    const JPH::RMat44 com = b.GetCenterOfMassTransform();
    const auto* mp = static_cast<const JPH::SoftBodyMotionProperties*>(b.GetMotionProperties());
    out.reserve(mp->GetVertices().size() * 3);
    for (const JPH::SoftBodyVertex& v : mp->GetVertices()) {
        const JPH::RVec3 p = com * v.mPosition;
        out.insert(out.end(), {double(p.GetX()), double(p.GetY()), double(p.GetZ())});
    }
    return out;
}

void PhysicsWorld::move_cloth_pins(int body, const std::vector<double>& positions, double dt) {
    {
        JPH::BodyLockWrite lock(impl_->system.GetBodyLockInterface(), impl_->id(body));
        if (!lock.Succeeded() || !lock.GetBody().IsSoftBody()) throw std::invalid_argument("not a cloth body");
        JPH::Body& b = lock.GetBody();
        const JPH::RMat44 inv = b.GetCenterOfMassTransform().InversedRotationTranslation();
        auto* mp = static_cast<JPH::SoftBodyMotionProperties*>(b.GetMotionProperties());
        auto& verts = mp->GetVertices();
        if (positions.size() < verts.size() * 3) throw std::invalid_argument("move_cloth_pins: xyz for every vertex");
        for (size_t i = 0; i < verts.size(); ++i) {
            if (verts[i].mInvMass > 0.0f) continue;
            const JPH::Vec3 p = JPH::Vec3(inv * JPH::RVec3(positions[3 * i], positions[3 * i + 1], positions[3 * i + 2]));
            if (dt > 0) {   // Jolt moves kinematic vertices by their velocity: arrive at the end of the step
                verts[i].mVelocity = (p - verts[i].mPosition) / static_cast<float>(dt);
            } else {
                verts[i].mPosition = p;
                verts[i].mVelocity = JPH::Vec3::sZero();
            }
        }
    }
    impl_->system.GetBodyInterface().ActivateBody(impl_->id(body));
}

int PhysicsWorld::add_glue(int a, int b, double break_force, double break_torque) {
    if (a == b) throw std::invalid_argument("glue needs two different bodies");
    JPH::FixedConstraintSettings s;
    s.mSpace = JPH::EConstraintSpace::WorldSpace;
    s.mAutoDetectPoint = true;   // hold them as they are now
    JPH::TwoBodyConstraint* c = impl_->system.GetBodyInterface().CreateConstraint(&s, impl_->id(a), impl_->id(b));
    if (c == nullptr) throw std::runtime_error("glue: could not lock the bodies");
    impl_->system.AddConstraint(c);
    impl_->glue.push_back({JPH::Ref<JPH::FixedConstraint>(static_cast<JPH::FixedConstraint*>(c)), break_force, break_torque});
    return static_cast<int>(impl_->glue.size()) - 1;
}

int PhysicsWorld::add_joint(const JointDesc& d) {
    if (d.a == d.b) throw std::invalid_argument("a joint needs two different bodies");
    JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    const JPH::Vec3 twist = jv(d.twist_axis).Normalized();
    JPH::Vec3 plane = jv(d.plane_axis);
    plane = (plane - twist * plane.Dot(twist)).NormalizedOr(twist.GetNormalizedPerpendicular());
    JPH::TwoBodyConstraint* c = nullptr;
    Impl::Joint joint;
    joint.kind = d.kind;
    if (d.kind == JointKind::Hinge) {
        JPH::HingeConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mPoint1 = s.mPoint2 = jr(d.pivot);
        s.mHingeAxis1 = s.mHingeAxis2 = twist;
        s.mNormalAxis1 = s.mNormalAxis2 = plane;
        s.mLimitsMin = static_cast<float>(std::clamp(d.twist_min, -JPH::JPH_PI * 1.0, 0.0));
        s.mLimitsMax = static_cast<float>(std::clamp(d.twist_max, 0.0, JPH::JPH_PI * 1.0));
        s.mMaxFrictionTorque = static_cast<float>(std::max(d.friction_torque, 0.0));
        c = bi.CreateConstraint(&s, impl_->id(d.a), impl_->id(d.b));
        const JPH::Quat ra = bi.GetRotation(impl_->id(d.a)), rb = bi.GetRotation(impl_->id(d.b));
        joint.hinge_axis1 = ra.Conjugated() * twist;
        joint.rest = ra.Conjugated() * rb;
    } else {
        JPH::SwingTwistConstraintSettings s;
        s.mSpace = JPH::EConstraintSpace::WorldSpace;
        s.mPosition1 = s.mPosition2 = jr(d.pivot);
        s.mTwistAxis1 = s.mTwistAxis2 = twist;
        s.mPlaneAxis1 = s.mPlaneAxis2 = plane;
        s.mNormalHalfConeAngle = static_cast<float>(std::clamp(d.normal_half_cone, 0.0, JPH::JPH_PI * 1.0));
        s.mPlaneHalfConeAngle = static_cast<float>(std::clamp(d.plane_half_cone, 0.0, JPH::JPH_PI * 1.0));
        s.mTwistMinAngle = static_cast<float>(std::clamp(d.twist_min, -JPH::JPH_PI * 1.0, JPH::JPH_PI * 1.0));
        s.mTwistMaxAngle = static_cast<float>(std::clamp(d.twist_max, -JPH::JPH_PI * 1.0, JPH::JPH_PI * 1.0));
        if (s.mTwistMinAngle > s.mTwistMaxAngle) std::swap(s.mTwistMinAngle, s.mTwistMaxAngle);
        s.mMaxFrictionTorque = static_cast<float>(std::max(d.friction_torque, 0.0));
        c = bi.CreateConstraint(&s, impl_->id(d.a), impl_->id(d.b));
        joint.rest = JPH::Quat::sIdentity();
    }
    if (c == nullptr) throw std::runtime_error("joint: could not connect the bodies");
    impl_->system.AddConstraint(c);
    joint.constraint = c;
    impl_->joints.push_back(joint);
    return static_cast<int>(impl_->joints.size()) - 1;
}

void PhysicsWorld::set_joint_motor(int joint, const std::array<double, 4>& target, double frequency, double damping,
                                   double max_torque) {
    if (joint < 0 || static_cast<size_t>(joint) >= impl_->joints.size()) throw std::out_of_range("no such joint");
    Impl::Joint& j = impl_->joints[static_cast<size_t>(joint)];
    const bool on = frequency > 0.0 && max_torque > 0.0;
    const float limit = static_cast<float>(std::max(max_torque, 0.0));
    JPH::MotorSettings ms(static_cast<float>(std::max(frequency, 0.0)), static_cast<float>(std::max(damping, 0.0)));
    ms.SetTorqueLimit(limit);
    const JPH::Quat q = jq(target);
    if (j.kind == JointKind::Hinge) {
        auto* h = static_cast<JPH::HingeConstraint*>(j.constraint.GetPtr());
        h->GetMotorSettings() = ms;
        if (!on) {
            h->SetMotorState(JPH::EMotorState::Off);
            impl_->wake(j);
            return;
        }
        const JPH::Quat d = q * j.rest.Conjugated();   // the turn about the hinge axis from rest
        const float angle = 2.0f * std::atan2(d.GetXYZ().Dot(j.hinge_axis1), d.GetW());
        h->SetMotorState(JPH::EMotorState::Position);
        h->SetTargetAngle(std::clamp(angle, h->GetLimitsMin(), h->GetLimitsMax()));
    } else {
        auto* st = static_cast<JPH::SwingTwistConstraint*>(j.constraint.GetPtr());
        st->GetSwingMotorSettings() = ms;
        st->GetTwistMotorSettings() = ms;
        if (!on) {
            st->SetSwingMotorState(JPH::EMotorState::Off);
            st->SetTwistMotorState(JPH::EMotorState::Off);
            impl_->wake(j);
            return;
        }
        st->SetSwingMotorState(JPH::EMotorState::Position);
        st->SetTwistMotorState(JPH::EMotorState::Position);
        st->SetTargetOrientationBS(q);
    }
    impl_->wake(j);
}

void PhysicsWorld::set_motion(int body, BodyMotion motion) {
    JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    const JPH::BodyID& id = impl_->id(body);
    if (bi.GetObjectLayer(id) != layers::RAGDOLL) throw std::invalid_argument("only ragdoll bodies switch motion");
    const JPH::EMotionType m = motion == BodyMotion::Kinematic ? JPH::EMotionType::Kinematic
                               : motion == BodyMotion::Static  ? JPH::EMotionType::Static
                                                               : JPH::EMotionType::Dynamic;
    bi.SetMotionType(id, m, JPH::EActivation::Activate);
}

void PhysicsWorld::teleport(int body, const Vec3& position, const std::array<double, 4>& rotation) {
    impl_->system.GetBodyInterface().SetPositionAndRotation(impl_->id(body), jr(position), jq(rotation),
                                                            JPH::EActivation::Activate);
}

void PhysicsWorld::no_collide(const std::vector<int>& bodies, const std::vector<int>& pairs) {
    if (bodies.empty()) return;
    JPH::Ref<JPH::GroupFilterTable> table = new JPH::GroupFilterTable(static_cast<uint>(bodies.size()));
    for (size_t k = 0; k + 1 < pairs.size(); k += 2) {
        const int i = pairs[k], j = pairs[k + 1];
        if (i < 0 || j < 0 || i == j || static_cast<size_t>(std::max(i, j)) >= bodies.size()) continue;
        table->DisableCollision(static_cast<JPH::CollisionGroup::SubGroupID>(i), static_cast<JPH::CollisionGroup::SubGroupID>(j));
    }
    const uint32_t group = impl_->next_group++;
    const JPH::BodyLockInterface& locks = impl_->system.GetBodyLockInterface();
    for (size_t i = 0; i < bodies.size(); ++i) {
        JPH::BodyLockWrite lock(locks, impl_->id(bodies[i]));
        if (lock.Succeeded())
            lock.GetBody().SetCollisionGroup(JPH::CollisionGroup(table, group, static_cast<JPH::CollisionGroup::SubGroupID>(i)));
    }
}

void PhysicsWorld::watch_contacts(int body) {
    std::lock_guard<std::mutex> lock(impl_->contacts.mutex);
    impl_->contacts.watched[impl_->id(body).GetIndexAndSequenceNumber()] = -1.0;
}

std::vector<std::pair<int, double>> PhysicsWorld::contacts() {
    std::vector<std::pair<int, double>> out;
    std::lock_guard<std::mutex> lock(impl_->contacts.mutex);
    for (auto& [id, speed] : impl_->contacts.watched) {
        if (speed >= 0.0) {
            auto it = impl_->index_of.find(id);
            if (it != impl_->index_of.end()) out.emplace_back(it->second, speed);
        }
        speed = -1.0;
    }
    std::sort(out.begin(), out.end());
    return out;
}

int PhysicsWorld::glue_count() const { return static_cast<int>(impl_->glue.size()); }

std::vector<int> PhysicsWorld::broken_glue() const { return impl_->broken; }

std::vector<double> PhysicsWorld::transforms() const {
    std::vector<double> out;
    out.reserve(impl_->bodies.size() * 7);
    const JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    for (const JPH::BodyID& id : impl_->bodies) {
        JPH::RVec3 p;
        JPH::Quat q;
        bi.GetPositionAndRotation(id, p, q);
        out.insert(out.end(), {static_cast<double>(p.GetX()), static_cast<double>(p.GetY()), static_cast<double>(p.GetZ()),
                               static_cast<double>(q.GetX()), static_cast<double>(q.GetY()), static_cast<double>(q.GetZ()),
                               static_cast<double>(q.GetW())});
    }
    return out;
}

Vec3 PhysicsWorld::linear_velocity(int body) const { return ev(impl_->system.GetBodyInterface().GetLinearVelocity(impl_->id(body))); }
Vec3 PhysicsWorld::angular_velocity(int body) const { return ev(impl_->system.GetBodyInterface().GetAngularVelocity(impl_->id(body))); }
bool PhysicsWorld::is_active(int body) const { return impl_->system.GetBodyInterface().IsActive(impl_->id(body)); }

void PhysicsWorld::move_kinematic(int body, const Vec3& position, const std::array<double, 4>& rotation, double dt) {
    impl_->system.GetBodyInterface().MoveKinematic(impl_->id(body), jr(position), jq(rotation), static_cast<float>(std::max(dt, 1e-6)));
}

void PhysicsWorld::set_velocity(int body, const Vec3& linear, const Vec3& angular) {
    JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    bi.SetLinearAndAngularVelocity(impl_->id(body), jv(linear), jv(angular));
    bi.ActivateBody(impl_->id(body));
}

void PhysicsWorld::add_impulse(int body, const Vec3& impulse, const Vec3& point) {
    JPH::BodyInterface& bi = impl_->system.GetBodyInterface();
    bi.AddImpulse(impl_->id(body), jv(impulse), jr(point));
    bi.ActivateBody(impl_->id(body));
}

void PhysicsWorld::set_gravity(const Vec3& g) { impl_->system.SetGravity(jv(g)); }

namespace {
class OnlyBody final : public JPH::BodyFilter {
public:
    explicit OnlyBody(JPH::BodyID id) : id_(id) {}
    bool ShouldCollide(const JPH::BodyID& id) const override { return id == id_; }
    bool ShouldCollideLocked(const JPH::Body& body) const override { return body.GetID() == id_; }

private:
    JPH::BodyID id_;
};
}  // namespace

RayHit PhysicsWorld::raycast(const Vec3& origin, const Vec3& dir, double max_t, int only_body) const {
    RayHit out;
    const double len = dir.length();
    if (len <= 0 || max_t <= 0) return out;
    const Vec3 d = dir * (1.0 / len);
    JPH::RRayCast ray{jr(origin), jv(d * max_t)};
    JPH::RayCastResult hit;
    if (only_body >= 0) {
        if (only_body >= int(impl_->bodies.size())) throw std::out_of_range("raycast: no such body");
        OnlyBody filter(impl_->id(only_body));
        JPH::RayCastSettings settings;
        settings.SetBackFaceMode(JPH::EBackFaceMode::CollideWithBackFaces);
        settings.mTreatConvexAsSolid = false;
        JPH::ClosestHitCollisionCollector<JPH::CastRayCollector> closest;
        impl_->system.GetNarrowPhaseQuery().CastRay(ray, settings, closest, {}, {}, filter);
        if (!closest.HadHit()) return out;
        hit = closest.mHit;
    } else if (!impl_->system.GetNarrowPhaseQuery().CastRay(ray, hit)) {
        return out;
    }
    auto it = impl_->index_of.find(hit.mBodyID.GetIndexAndSequenceNumber());
    out.body = it == impl_->index_of.end() ? -1 : it->second;
    out.t = hit.mFraction * max_t;
    const JPH::RVec3 p = ray.GetPointOnRay(hit.mFraction);
    out.position = Vec3(p.GetX(), p.GetY(), p.GetZ());
    JPH::BodyLockRead lock(impl_->system.GetBodyLockInterface(), hit.mBodyID);
    if (lock.Succeeded()) out.normal = ev(lock.GetBody().GetWorldSpaceSurfaceNormal(hit.mSubShapeID2, p));
    return out;
}

}  // namespace easy3d
