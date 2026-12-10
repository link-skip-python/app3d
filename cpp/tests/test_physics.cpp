// Rigid bodies on Jolt: free fall against the closed form, resting contact, restitution, sleeping,
// kinematic pushers, impulses and ray casts.
#include <catch_amalgamated.hpp>

#include <cmath>

#include "easy3d/physics.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

std::vector<double> cube(double h) {   // 8 corners of a cube with half size h
    std::vector<double> v;
    for (int i = 0; i < 8; ++i) {
        v.push_back(i & 1 ? h : -h);
        v.push_back(i & 2 ? h : -h);
        v.push_back(i & 4 ? h : -h);
    }
    return v;
}

BodyDesc ground() {
    BodyDesc g;
    g.shape = BodyShape::Box;
    g.motion = BodyMotion::Static;
    g.verts = {-20, -20, -0.5, 20, 20, 0};   // top face at z = 0
    return g;
}

double z_of(const PhysicsWorld& w, int body) { return w.transforms()[static_cast<size_t>(body) * 7 + 2]; }

}  // namespace

TEST_CASE("physics: free fall follows z0 - g t^2 / 2", "[physics]") {
    PhysicsWorld w(Vec3(0, 0, -9.81));
    BodyDesc b;
    b.shape = BodyShape::Sphere;
    b.verts = cube(0.1);
    b.position = {0, 0, 100};
    b.linear_damping = 0;
    const int id = w.add_body(b);
    for (int i = 0; i < 60; ++i) w.step(1.0 / 60, 1);
    CHECK(z_of(w, id) == Approx(100 - 0.5 * 9.81).margin(0.1));   // semi-implicit Euler: within a few cm
    CHECK(w.linear_velocity(id).z == Approx(-9.81).epsilon(0.01));
}

TEST_CASE("physics: a box lands on the ground, rests and falls asleep", "[physics]") {
    PhysicsWorld w;
    w.add_body(ground());
    BodyDesc b;
    b.shape = BodyShape::ConvexHull;
    b.verts = cube(0.5);
    b.position = {0, 0, 3};
    b.rotation = {0.1, 0.05, 0.0, 1.0};   // lands on an edge and tips flat
    const int id = w.add_body(b);
    for (int i = 0; i < 240; ++i) w.step(1.0 / 60, 2);
    CHECK(z_of(w, id) == Approx(0.5).margin(0.02));
    CHECK(!w.is_active(id));
    // flat on a face: the rotation is a multiple of 90 degrees about some axis -> |q| components
    const auto t = w.transforms();
    const double up = 1 - 2 * (t[7 + 3] * t[7 + 3] + t[7 + 4] * t[7 + 4]);   // R[2][2]: how much local z stays up
    const bool face_down = std::abs(std::abs(up) - 1) < 0.02 || std::abs(up) < 0.02;
    CHECK(face_down);
}

TEST_CASE("physics: restitution bounces, friction stops a slide", "[physics]") {
    PhysicsWorld w;
    BodyDesc g = ground();
    g.restitution = 1.0;
    g.friction = 1.0;
    w.add_body(g);
    BodyDesc ball;
    ball.shape = BodyShape::Sphere;
    ball.verts = cube(0.25);
    ball.position = {0, 0, 2};
    ball.restitution = 0.8;
    ball.linear_damping = 0;
    const int bouncy = w.add_body(ball);
    BodyDesc slider;
    slider.shape = BodyShape::Box;
    slider.verts = cube(0.25);
    slider.position = {5, 0, 0.25};
    slider.friction = 1.0;
    slider.linear_velocity = {4, 0, 0};
    const int slide = w.add_body(slider);
    double peak_after = 0;
    bool hit = false;
    for (int i = 0; i < 180; ++i) {
        w.step(1.0 / 60, 2);
        const double z = z_of(w, bouncy);
        if (z < 0.3) hit = true;
        if (hit) peak_after = std::max(peak_after, z);
    }
    CHECK(hit);
    CHECK(peak_after > 0.25 + 0.4 * 1.75);   // comes back up a good part of the drop
    CHECK(w.linear_velocity(slide).length() < 0.05);
    const double x = w.transforms()[static_cast<size_t>(slide) * 7];
    CHECK(x == Approx(5 + 16 / (2 * 9.81)).margin(0.4));   // v^2 / (2 mu g) with mu = 1
}

TEST_CASE("physics: kinematic pushers, impulses, ray casts and mesh colliders", "[physics]") {
    PhysicsWorld w(Vec3(0, 0, 0));
    BodyDesc plate;
    plate.shape = BodyShape::Mesh;
    plate.motion = BodyMotion::Static;
    plate.verts = {-5, -5, 0, 5, -5, 0, 5, 5, 0, -5, 5, 0};
    plate.tris = {0, 1, 2, 0, 2, 3};
    const int floor = w.add_body(plate);
    BodyDesc b;
    b.shape = BodyShape::Box;
    b.verts = cube(0.5);
    b.position = {0, 0, 2};
    const int box = w.add_body(b);
    w.add_impulse(box, Vec3(2, 0, 0), Vec3(0, 0, 2));   // 1 kg: 2 m/s along x
    w.step(0.5, 1);
    CHECK(w.transforms()[static_cast<size_t>(box) * 7] == Approx(1.0).margin(0.02));
    RayHit h = w.raycast(Vec3(1, 0, 10), Vec3(0, 0, -1), 100);
    CHECK(h.body == box);
    CHECK(h.position.z == Approx(2.5).margin(0.02));
    CHECK(h.normal.z == Approx(1.0).margin(1e-3));
    h = w.raycast(Vec3(3, 3, 10), Vec3(0, 0, -1), 100);
    CHECK(h.body == floor);
    CHECK(h.t == Approx(10.0).margin(1e-3));
    CHECK(w.raycast(Vec3(30, 0, 10), Vec3(0, 0, -1), 100).body == -1);
    BodyDesc k;
    k.shape = BodyShape::Box;
    k.motion = BodyMotion::Kinematic;
    k.verts = cube(0.5);
    k.position = {-3, 0, 4};
    const int pusher = w.add_body(k);
    for (int i = 0; i < 30; ++i) {
        w.move_kinematic(pusher, Vec3(-3 + 0.1 * (i + 1), 0, 4), {0, 0, 0, 1}, 1.0 / 30);
        w.step(1.0 / 30, 1);
    }
    CHECK(w.transforms()[static_cast<size_t>(pusher) * 7] == Approx(0.0).margin(1e-3));
    CHECK(w.linear_velocity(pusher).x == Approx(3.0).margin(0.01));
}

TEST_CASE("physics: ray-only scenery is hit by rays but not by bodies", "[physics]") {
    PhysicsWorld w(Vec3(0, 0, -9.81));
    BodyDesc floor = ground();
    floor.ray_only = true;
    const int f = w.add_body(floor);
    BodyDesc b;
    b.shape = BodyShape::Box;
    b.verts = cube(0.5);
    b.position = {0, 0, 2};
    const int id = w.add_body(b);
    for (int i = 0; i < 60; ++i) w.step(1.0 / 60, 2);
    CHECK(z_of(w, id) < -1.0);                       // fell straight through
    const RayHit hit = w.raycast(Vec3(5, 5, 10), Vec3(0, 0, -1), 100);
    CHECK(hit.body == f);
    CHECK(hit.position.z == Approx(0).margin(1e-3));
    CHECK(hit.normal.z == Approx(1).margin(1e-3));
}

TEST_CASE("physics: a ray cast against one body only measures its thickness", "[physics]") {
    PhysicsWorld w(Vec3(0, 0, 0));
    BodyDesc front;   // a 0.2 m thick wall in front of a 1 m block
    front.shape = BodyShape::Box;
    front.motion = BodyMotion::Static;
    front.verts = {};
    for (int i = 0; i < 8; ++i) {
        front.verts.push_back(i & 1 ? 0.1 : -0.1);
        front.verts.push_back(i & 2 ? 2.0 : -2.0);
        front.verts.push_back(i & 4 ? 2.0 : -2.0);
    }
    front.position = {1.1, 0, 0};
    const int wall = w.add_body(front);
    BodyDesc back;
    back.shape = BodyShape::Box;
    back.motion = BodyMotion::Static;
    back.verts = cube(0.5);
    back.position = {2.0, 0, 0};
    const int block = w.add_body(back);
    // from just inside the wall's front face (x = 1.0): any body -> it counts as solid, hit at once
    RayHit any = w.raycast(Vec3(1.001, 0, 0), Vec3(1, 0, 0), 5.0);
    CHECK(any.body == wall);
    CHECK(any.t == Approx(0).margin(1e-6));
    RayHit exit = w.raycast(Vec3(1.001, 0, 0), Vec3(1, 0, 0), 5.0, wall);   // that body only: its far side
    CHECK(exit.body == wall);
    CHECK(exit.position.x == Approx(1.2).margin(1e-4));
    CHECK(exit.t == Approx(0.199).margin(1e-4));
    RayHit past = w.raycast(Vec3(1.3, 0, 0), Vec3(1, 0, 0), 5.0, wall);     // beyond it: nothing (the block is ignored)
    CHECK(past.body == -1);
    CHECK(w.raycast(Vec3(1.3, 0, 0), Vec3(1, 0, 0), 5.0).body == block);
    CHECK_THROWS(w.raycast(Vec3(0, 0, 0), Vec3(1, 0, 0), 1.0, 99));
}

TEST_CASE("physics: glue holds a cantilever until it is overloaded", "[physics]") {
    for (const double strength : {0.0, 5000.0, 50.0}) {   // unbreakable, strong, weak
        PhysicsWorld w(Vec3(0, 0, -9.81));
        BodyDesc wall;   // a fixed block, and a 1 kg cube glued to its side, sticking out over nothing
        wall.shape = BodyShape::Box;
        wall.motion = BodyMotion::Static;
        wall.verts = cube(0.5);
        const int a = w.add_body(wall);
        BodyDesc arm;
        arm.shape = BodyShape::Box;
        arm.verts = cube(0.5);
        arm.position = {1.0, 0, 0};
        arm.mass = 1.0;
        const int b = w.add_body(arm);
        const int g = w.add_glue(a, b, strength, strength);
        for (int i = 0; i < 120; ++i) w.step(1.0 / 120, 1);
        const double z = w.transforms()[7 * b + 2];
        if (strength == 50.0) {   // ~10 N of weight is fine; a 5 kg-m/s knock is not
            CHECK(z == Approx(0).margin(0.02));
            w.add_impulse(b, Vec3(0, 0, -5), Vec3(1.5, 0, 0));
            for (int i = 0; i < 120; ++i) w.step(1.0 / 120, 1);
            CHECK(w.broken_glue() == std::vector<int>{g});
            CHECK(w.transforms()[7 * b + 2] < -1.0);      // fell away
        } else {
            CHECK(z == Approx(0).margin(0.02));             // held
            CHECK(w.broken_glue().empty());
        }
    }
}

namespace {
ClothDesc sheet(int n, double size, double z) {   // an n x n grid of quads, flat at height z
    ClothDesc c;
    for (int j = 0; j <= n; ++j)
        for (int i = 0; i <= n; ++i) {
            c.verts.push_back(-size / 2 + size * i / n);
            c.verts.push_back(-size / 2 + size * j / n);
            c.verts.push_back(z);
        }
    auto at = [n](int i, int j) { return j * (n + 1) + i; };
    for (int j = 0; j < n; ++j)
        for (int i = 0; i < n; ++i) {
            c.tris.insert(c.tris.end(), {at(i, j), at(i + 1, j), at(i + 1, j + 1)});
            c.tris.insert(c.tris.end(), {at(i, j), at(i + 1, j + 1), at(i, j + 1)});
        }
    return c;
}
}  // namespace

TEST_CASE("physics: cloth drapes over a box, hangs from pins, ignores rigid-only colliders", "[physics]") {
    {   // a 2 m sheet dropped on a 1 m box: the middle rests on top, the edges hang down
        PhysicsWorld w(Vec3(0, 0, -9.81));
        BodyDesc box;
        box.shape = BodyShape::Box;
        box.motion = BodyMotion::Static;
        box.verts = cube(0.5);
        box.position = {0, 0, 0.5};
        w.add_body(box);
        ClothDesc d = sheet(20, 2.0, 1.2);
        d.damping = 1.0;   // settle instead of swinging
        const int c = w.add_cloth(d);
        for (int i = 0; i < 240; ++i) w.step(1.0 / 60, 2);
        const auto p = w.cloth_positions(c);
        REQUIRE(p.size() == 21 * 21 * 3);
        const size_t mid = (10 * 21 + 10) * 3, edge = (10 * 21) * 3;   // the middle; the middle of the x = -1 edge
        CHECK(p[mid + 2] == Approx(1.0 + 0.01).margin(0.03));   // on the box (plus thickness)
        CHECK(p[edge + 2] < 0.65);                                // hangs down the side
        CHECK(p[edge] > -0.6);                                    // against it, not sticking out
    }
    {   // pinned by two corners: it hangs; moving the pins drags it along
        PhysicsWorld w(Vec3(0, 0, -9.81));
        ClothDesc d = sheet(10, 1.0, 2.0);
        d.inv_mass.assign(121, 1.0);
        d.inv_mass[0] = d.inv_mass[10] = 0.0;   // the corners at y = -0.5
        d.damping = 1.0;
        const int c = w.add_cloth(d);
        for (int i = 0; i < 240; ++i) w.step(1.0 / 60, 2);
        auto p = w.cloth_positions(c);
        CHECK(p[2] == Approx(2.0).margin(1e-4));                  // pins stay put
        CHECK(p[(120) * 3 + 2] < 1.2);                            // the far edge hangs below them
        std::vector<double> target = p;
        target[0] += 0.5;
        target[30] += 0.5;
        for (int i = 0; i < 60; ++i) {
            w.move_cloth_pins(c, target, 1.0 / 60);
            w.step(1.0 / 60, 2);
        }
        p = w.cloth_positions(c);
        CHECK(p[0] == Approx(target[0]).margin(1e-3));
    }
    {   // a Collision-only object catches cloth but not rigid bodies
        PhysicsWorld w(Vec3(0, 0, -9.81));
        BodyDesc floor;
        floor.shape = BodyShape::Box;
        floor.motion = BodyMotion::Static;
        floor.verts = cube(5.0);
        floor.position = {0, 0, -5.0};
        floor.cloth_collider = true;
        w.add_body(floor);
        BodyDesc ball;
        ball.shape = BodyShape::Sphere;
        ball.verts = cube(0.2);
        ball.position = {3, 3, 1};
        const int b = w.add_body(ball);
        const int c = w.add_cloth(sheet(6, 1.0, 1.0));
        for (int i = 0; i < 90; ++i) w.step(1.0 / 60, 2);
        CHECK(w.transforms()[7 * b + 2] < -1.0);                  // fell through
        CHECK(w.cloth_positions(c)[2] == Approx(0.01).margin(0.03));   // lies on it
    }
}

namespace {
BodyDesc bone(Vec3 pos, double hx, double hy, double hz, BodyMotion motion) {
    BodyDesc b;
    b.shape = BodyShape::Box;
    b.motion = motion;
    b.ragdoll = true;
    b.verts = {-hx, -hy, -hz, hx, hy, hz};
    b.position = pos;
    b.mass = 1.0;
    b.linear_damping = 0.0;
    b.angular_damping = 0.0;
    return b;
}
Vec3 pos_of(const PhysicsWorld& w, int body) {
    const std::vector<double> t = w.transforms();
    return Vec3(t[7 * body], t[7 * body + 1], t[7 * body + 2]);
}
}  // namespace

TEST_CASE("physics: ragdoll hinge with a motor, swing cone, switching motion, contacts", "[physics]") {
    PhysicsWorld w(Vec3(0, 0, -9.81));
    w.add_body(ground());
    const int upper = w.add_body(bone(Vec3(0, 0, 1.2), 0.05, 0.05, 0.2, BodyMotion::Kinematic));
    const int lower = w.add_body(bone(Vec3(0, 0, 0.8), 0.05, 0.05, 0.2, BodyMotion::Dynamic));
    w.no_collide({upper, lower}, {0, 1});
    const int hinge = w.add_joint({JointKind::Hinge, upper, lower, Vec3(0, 0, 1.0), Vec3(1, 0, 0), Vec3(0, 1, 0), 0, 0,
                                   -0.1, 2.5, 0.0});
    w.add_impulse(lower, Vec3(0.3, 1.0, 0), Vec3(0, 0, 0.6));   // sideways part must not move it off the hinge
    for (int i = 0; i < 60; ++i) w.step(1.0 / 60, 2);
    CHECK(std::abs(pos_of(w, lower).x) < 0.01);
    // a motor lifts the forearm 90 degrees about +X (the elbow bends forward-up in +Y)
    const double h = std::sqrt(0.5);
    w.set_joint_motor(hinge, {h, 0, 0, h}, 4.0, 1.0, 200.0);
    for (int i = 0; i < 180; ++i) w.step(1.0 / 60, 2);
    Vec3 p = pos_of(w, lower);
    CHECK(p.z == Approx(1.0).margin(0.06));
    CHECK(std::abs(p.y) == Approx(0.2).margin(0.04));
    w.set_joint_motor(hinge, {h, 0, 0, h}, 0.0, 1.0, 0.0);   // off: it falls back
    CHECK(w.is_active(lower));   // woken up
    for (int i = 0; i < 120; ++i) w.step(1.0 / 60, 2);
    CHECK(pos_of(w, lower).z < 0.9);

    // swing cone: a horizontal arm droops only as far as its cone allows
    const int shoulder = w.add_body(bone(Vec3(3, 0, 1.5), 0.05, 0.05, 0.05, BodyMotion::Kinematic));
    BodyDesc arm = bone(Vec3(3, 0.25, 1.5), 0.04, 0.2, 0.04, BodyMotion::Dynamic);
    const int a = w.add_body(arm);
    w.no_collide({shoulder, a}, {0, 1});
    w.add_joint({JointKind::SwingTwist, shoulder, a, Vec3(3, 0.05, 1.5), Vec3(0, 1, 0), Vec3(0, 0, 1), 0.3, 0.3, -0.2,
                 0.2, 0.0});
    for (int i = 0; i < 120; ++i) w.step(1.0 / 60, 2);
    p = pos_of(w, a);
    const double droop = std::atan2(1.5 - p.z, p.y - 0.05);
    CHECK(droop > 0.2);
    CHECK(droop < 0.4);

    // the kinematic shoulder lets go and everything drops to the floor
    w.set_motion(shoulder, BodyMotion::Dynamic);
    for (int i = 0; i < 120; ++i) w.step(1.0 / 60, 2);
    CHECK(pos_of(w, shoulder).z < 0.3);
    CHECK_THROWS(w.set_motion(0, BodyMotion::Dynamic));   // the ground is no ragdoll

    // contacts: a ball dropped on a watched bone is reported with its speed
    const int target = w.add_body(bone(Vec3(-3, 0, 0.1), 0.3, 0.3, 0.1, BodyMotion::Kinematic));
    w.watch_contacts(target);
    BodyDesc ball;
    ball.shape = BodyShape::Sphere;
    ball.verts = cube(0.1);
    ball.position = Vec3(-3, 0, 1.5);
    w.add_body(ball);
    w.contacts();
    double fastest = 0;
    for (int i = 0; i < 60; ++i) {
        w.step(1.0 / 60, 2);
        for (const auto& [body, speed] : w.contacts()) {
            CHECK(body == target);
            fastest = std::max(fastest, speed);
        }
    }
    CHECK(fastest > 3.0);
}
