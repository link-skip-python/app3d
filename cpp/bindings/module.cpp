// pybind11 bindings -> Python module easy3d._core
#include <array>
#include <cstring>
#include <memory>
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <string>
#include <tuple>
#include <vector>

#include "easy3d/audio.hpp"
#include "easy3d/denoise.hpp"
#include "easy3d/flip.hpp"
#include "easy3d/human.hpp"
#include "easy3d/geometry.hpp"
#include "easy3d/ktx2.hpp"
#include "easy3d/vdb.hpp"
#include "easy3d/math.hpp"
#include "easy3d/mesh.hpp"
#include "easy3d/physics.hpp"
#include "easy3d/render_engine.hpp"
#include "easy3d/sculpt.hpp"
#include "easy3d/smoke.hpp"
#include "easy3d/solvers.hpp"
#include "easy3d/vk_viewport.hpp"

namespace py = pybind11;
using namespace easy3d;

namespace easy3d {
}

PYBIND11_MODULE(_core, m) {
    m.doc() = "Easy3D native core: math, meshes, render engines, solvers, audio";
    m.attr("__version__") = "0.0.1";

    py::class_<Vec3>(m, "Vec3")
        .def(py::init<>())
        .def(py::init<double, double, double>())
        .def_readwrite("x", &Vec3::x)
        .def_readwrite("y", &Vec3::y)
        .def_readwrite("z", &Vec3::z)
        .def("dot", &Vec3::dot)
        .def("cross", &Vec3::cross)
        .def("length", &Vec3::length)
        .def("normalized", &Vec3::normalized)
        .def("__add__", &Vec3::operator+)
        .def("__sub__", py::overload_cast<const Vec3&>(&Vec3::operator-, py::const_))
        .def("__mul__", &Vec3::operator*)
        .def("__iter__", [](const Vec3& v) { return py::iter(py::make_tuple(v.x, v.y, v.z)); })
        .def("__repr__", [](const Vec3& v) {
            return "Vec3(" + std::to_string(v.x) + ", " + std::to_string(v.y) + ", " + std::to_string(v.z) + ")";
        });

    py::class_<Mat4>(m, "Mat4")
        .def(py::init<>())
        .def(py::init([](const std::vector<double>& values) {
            if (values.size() != 16) throw py::value_error("Mat4 needs 16 values");
            Mat4 r;
            for (int i = 0; i < 16; ++i) r.m[i] = values[i];
            return r;
        }))
        .def_static("translation", &Mat4::translation)
        .def_static("scale", &Mat4::scale)
        .def_static("rotation_euler", &Mat4::rotation_euler_deg)
        .def_static("compose", &Mat4::compose)
        .def_static("perspective", &Mat4::perspective)
        .def_static("orthographic", &Mat4::orthographic)
        .def_static("look_at", &Mat4::look_at)
        .def("__matmul__", &Mat4::operator*)
        .def("transform_point", &Mat4::transform_point)
        .def("transform_dir", &Mat4::transform_dir)
        .def("inverted", &Mat4::inverted)
        .def("transposed", &Mat4::transposed)
        .def("to_list", [](const Mat4& a) { return std::vector<double>(a.m.begin(), a.m.end()); });

    py::class_<Mesh>(m, "Mesh")
        .def(py::init<>())
        .def_property(
            "verts",
            [](const Mesh& me) {
                std::vector<std::tuple<double, double, double>> out;
                for (const auto& v : me.verts) out.emplace_back(v.x, v.y, v.z);
                return out;
            },
            [](Mesh& me, const std::vector<std::tuple<double, double, double>>& vs) {
                me.verts.clear();
                for (const auto& [x, y, z] : vs) me.verts.emplace_back(x, y, z);
            })
        .def_readwrite("faces", &Mesh::faces)
        .def("face_normals", &Mesh::face_normals);

    m.def("make_plane", &make_plane, py::arg("size") = 2.0);
    m.def("make_cube", &make_cube, py::arg("size") = 2.0);
    m.def("make_uv_sphere", &make_uv_sphere, py::arg("segments") = 24, py::arg("rings") = 12, py::arg("radius") = 1.0);

    py::class_<RenderSettings>(m, "RenderSettings")
        .def(py::init<>())
        .def_readwrite("width", &RenderSettings::width)
        .def_readwrite("height", &RenderSettings::height)
        .def_readwrite("samples", &RenderSettings::samples);

    py::class_<Image>(m, "Image")
        .def_readonly("width", &Image::width)
        .def_readonly("height", &Image::height)
        .def_property_readonly("rgba", [](const Image& img) {
            return py::bytes(reinterpret_cast<const char*>(img.rgba.data()), img.rgba.size());
        });

    py::class_<SceneData>(m, "SceneData").def(py::init<>()).def("add", &SceneData::add);

    py::class_<RenderEngine>(m, "RenderEngine")
        .def("name", &RenderEngine::name)
        .def("render", &RenderEngine::render)
        .def("view_draw", &RenderEngine::view_draw);
    py::class_<RasterEngine, RenderEngine>(m, "RasterEngine").def(py::init<>());
    py::class_<PathTracerEngine, RenderEngine>(m, "PathTracerEngine").def(py::init<>());

    py::class_<SimEvent>(m, "SimEvent")
        .def(py::init<>())
        .def_readwrite("type", &SimEvent::type)
        .def_readwrite("frame", &SimEvent::frame)
        .def_readwrite("position", &SimEvent::position)
        .def_readwrite("normal", &SimEvent::normal)
        .def_readwrite("energy", &SimEvent::energy);

    py::class_<Solver>(m, "Solver")
        .def("name", &Solver::name)
        .def("reset", &Solver::reset)
        .def("step", &Solver::step)
        .def_readonly("events", &Solver::events);
    py::class_<RigidBodySolver, Solver>(m, "RigidBodySolver").def(py::init<>());
    py::class_<ClothSolver, Solver>(m, "ClothSolver").def(py::init<>());
    py::class_<FluidSolver, Solver>(m, "FluidSolver").def(py::init<>());
    py::class_<BallisticsSolver, Solver>(m, "BallisticsSolver")
        .def(py::init<>())
        .def_readwrite("origin", &BallisticsSolver::origin)
        .def_readwrite("direction", &BallisticsSolver::direction)
        .def_readwrite("muzzle_velocity", &BallisticsSolver::muzzle_velocity);
    py::class_<RagdollSolver, Solver>(m, "RagdollSolver").def(py::init<>());


    // -- Vulkan viewport (Phase 2) ----------------------------------------------------------------
    py::class_<ViewportSettings>(m, "ViewportSettings")
        .def(py::init<>())
        .def_readwrite("show_grid", &ViewportSettings::show_grid)
        .def_readwrite("show_overlays", &ViewportSettings::show_overlays)
        .def_readwrite("grid_fade", &ViewportSettings::grid_fade)
        .def_readwrite("supersample", &ViewportSettings::supersample)
        .def_readwrite("shading", &ViewportSettings::shading, "0 Solid, 1 Material Preview, 2 Rendered")
        .def_readwrite("bg_top", &ViewportSettings::bg_top)
        .def_readwrite("bg_bottom", &ViewportSettings::bg_bottom)
        .def_readwrite("exposure", &ViewportSettings::exposure)
        .def_readwrite("sun_dir", &ViewportSettings::sun_dir)
        .def_readwrite("sun_strength", &ViewportSettings::sun_strength)
        .def_readwrite("sky_zenith", &ViewportSettings::sky_zenith)
        .def_readwrite("sky_horizon", &ViewportSettings::sky_horizon)
        .def_readwrite("ground", &ViewportSettings::ground)
        .def_readwrite("show_environment", &ViewportSettings::show_environment);

    m.attr("FLAG_SELECTED") = static_cast<uint32_t>(FLAG_SELECTED);
    m.attr("FLAG_ACTIVE") = static_cast<uint32_t>(FLAG_ACTIVE);
    m.def("id_color", [](uint32_t id) {
        uint8_t c[3];
        id_color(id, c);
        return std::make_tuple(c[0], c[1], c[2]);
    }, py::arg("object_id"), "RGB (0-255) used for an object in the 'id' render pass.");

    using Tuple3 = std::tuple<double, double, double>;
    auto mat_from = [](const std::vector<double>& v) {
        if (v.size() != 16) throw py::value_error("matrix needs 16 values");
        Mat4 r;
        for (int i = 0; i < 16; ++i) r.m[i] = v[i];
        return r;
    };

    // items: (mesh_key, model[16] row-major, (r, g, b), object_id, flags
    //         [, (metallic, roughness, emit_r, emit_g, emit_b[, alpha])[, material index]])
    auto parse_items = [mat_from](const py::list& items) {
        std::vector<DrawItem> draw;
        draw.reserve(items.size());
        for (const auto& obj : items) {
            auto t = obj.cast<py::tuple>();
            if (t.size() < 5) throw py::value_error("draw item needs at least 5 fields");
            DrawItem d;
            d.mesh_key = t[0].cast<uint32_t>();
            d.model = mat_from(t[1].cast<std::vector<double>>());
            auto col = t[2].cast<std::tuple<double, double, double>>();
            d.color = Vec3(std::get<0>(col), std::get<1>(col), std::get<2>(col));
            d.object_id = t[3].cast<uint32_t>();
            d.flags = t[4].cast<uint32_t>();
            if (t.size() > 5) {
                auto mat = t[5].cast<std::vector<double>>();
                if (mat.size() != 5 && mat.size() != 6) throw py::value_error("material needs 5 or 6 values");
                d.metallic = mat[0];
                d.roughness = mat[1];
                d.emission = Vec3(mat[2], mat[3], mat[4]);
                if (mat.size() == 6) d.alpha = mat[5];
            }
            if (t.size() > 6 && !t[6].is_none()) d.material = t[6].cast<uint32_t>();
            if (t.size() > 7 && !t[7].is_none()) d.texture = t[7].cast<uint32_t>();
            if (t.size() > 8 && !t[8].is_none()) d.cutout = t[8].cast<bool>();
            draw.push_back(d);
        }
        return draw;
    };

    m.def(
        "decode_ktx2",
        [](const py::bytes& data) {
            std::string s = data;
            Ktx2Image img;
            {
                py::gil_scoped_release release;
                img = decode_ktx2(reinterpret_cast<const uint8_t*>(s.data()), s.size());
            }
            py::dict d;
            d["width"] = img.width;
            d["height"] = img.height;
            d["srgb"] = img.srgb;
            d["rgba"] = py::bytes(reinterpret_cast<const char*>(img.rgba.data()), img.rgba.size());
            return d;
        },
        py::arg("data"), "Decode a KTX2 (Basis Universal) texture to RGBA8: {width, height, srgb, rgba}.");

    // -- modeling: booleans (Manifold), UV unwrap (xatlas) --------------------------------------
    // Meshes are (verts [(x, y, z)], faces [[v, ...]], corner_uvs [(u, v)] per corner or None).
    auto to_poly = [](const std::vector<std::array<double, 3>>& verts, const std::vector<std::vector<int>>& faces,
                      const py::object& uvs) {
        PolyMesh p;
        for (const auto& v : verts) p.verts.insert(p.verts.end(), v.begin(), v.end());
        for (const auto& f : faces) {
            p.face_sizes.push_back(static_cast<int>(f.size()));
            p.indices.insert(p.indices.end(), f.begin(), f.end());
        }
        if (!uvs.is_none()) {
            for (const auto& uv : uvs.cast<std::vector<std::array<double, 2>>>()) p.corner_uvs.insert(p.corner_uvs.end(), uv.begin(), uv.end());
            if (p.corner_uvs.size() != p.indices.size() * 2) throw std::invalid_argument("one UV per face corner");
        }
        return p;
    };
    m.def(
        "mesh_boolean",
        [to_poly](const std::vector<std::array<double, 3>>& av, const std::vector<std::vector<int>>& af,
                  const py::object& auv, const std::vector<std::array<double, 3>>& bv,
                  const std::vector<std::vector<int>>& bf, const py::object& buv, int op) {
            PolyMesh a = to_poly(av, af, auv), b = to_poly(bv, bf, buv);
            BooleanResult r;
            {
                py::gil_scoped_release release;
                r = mesh_boolean(a, b, static_cast<BooleanOp>(op));
            }
            py::dict d;
            d["verts"] = r.verts;
            d["tris"] = r.tris;
            d["tri_uvs"] = r.tri_uvs;
            d["face_ids"] = r.face_ids;
            return d;
        },
        py::arg("a_verts"), py::arg("a_faces"), py::arg("a_uvs"), py::arg("b_verts"), py::arg("b_faces"),
        py::arg("b_uvs"), py::arg("op"),
        "a op b (0 union, 1 difference, 2 intersect) of closed meshes: {verts (flat xyz), tris (flat), "
        "tri_uvs (flat uv per triangle corner), face_ids (source face per triangle; b's after a's)}.");
    m.def(
        "voronoi_fracture",
        [to_poly](const std::vector<std::array<double, 3>>& verts, const std::vector<std::vector<int>>& faces,
                  const py::object& uvs, const std::vector<std::array<double, 3>>& seeds, int threads) {
            PolyMesh p = to_poly(verts, faces, uvs);
            std::vector<double> flat;
            for (const auto& q : seeds) flat.insert(flat.end(), q.begin(), q.end());
            std::vector<BooleanResult> cells;
            {
                py::gil_scoped_release release;
                cells = voronoi_fracture(p, flat, threads);
            }
            py::list out;
            for (const BooleanResult& r : cells) {
                if (r.tris.empty()) {
                    out.append(py::none());
                    continue;
                }
                py::dict d;
                d["verts"] = r.verts;
                d["tris"] = r.tris;
                d["tri_uvs"] = r.tri_uvs;
                d["face_ids"] = r.face_ids;
                out.append(d);
            }
            return out;
        },
        py::arg("verts"), py::arg("faces"), py::arg("uvs"), py::arg("seeds"), py::arg("threads") = 0,
        "Split a closed mesh into the Voronoi cells around seeds: one dict per seed like mesh_boolean's "
        "(face_ids -1 on the new inside faces), or None where the cell misses the solid.");
    m.def(
        "uv_unwrap",
        [to_poly](const std::vector<std::array<double, 3>>& verts, const std::vector<std::vector<int>>& faces,
                  int padding, int resolution) {
            PolyMesh p = to_poly(verts, faces, py::none());
            UnwrapResult r;
            {
                py::gil_scoped_release release;
                r = uv_unwrap(p, padding, resolution);
            }
            py::dict d;
            d["uvs"] = r.corner_uvs;
            d["charts"] = r.charts;
            d["width"] = r.width;
            d["height"] = r.height;
            return d;
        },
        py::arg("verts"), py::arg("faces"), py::arg("padding") = 2, py::arg("resolution") = 1024,
        "Charts and packing (xatlas): {uvs (flat uv per corner), charts, width, height}.");

    m.def(
        "voxel_remesh",
        [to_poly](const std::vector<std::array<double, 3>>& verts, const std::vector<std::vector<int>>& faces, double voxel) {
            PolyMesh p = to_poly(verts, faces, py::none());
            BooleanResult r;
            {
                py::gil_scoped_release release;
                r = voxel_remesh(p, voxel);
            }
            py::dict d;
            d["verts"] = r.verts;
            d["tris"] = r.tris;
            return d;
        },
        py::arg("verts"), py::arg("faces"), py::arg("voxel"),
        "The solid inside a closed mesh, rebuilt as an even triangle mesh: {verts (flat xyz), tris (flat)}.");

    // -- sculpting -------------------------------------------------------------------------------
    py::enum_<SculptBrush>(m, "SculptBrush")
        .value("DRAW", SculptBrush::Draw).value("CLAY", SculptBrush::Clay).value("CREASE", SculptBrush::Crease)
        .value("SMOOTH", SculptBrush::Smooth).value("FLATTEN", SculptBrush::Flatten).value("GRAB", SculptBrush::Grab)
        .value("INFLATE", SculptBrush::Inflate).value("SNAKE_HOOK", SculptBrush::SnakeHook)
        .value("MASK", SculptBrush::Mask).value("PINCH", SculptBrush::Pinch).value("SCRAPE", SculptBrush::Scrape)
        .value("FILL", SculptBrush::Fill);
    auto hit_dict = [](const SculptHit& h) -> py::object {
        if (!h.hit) return py::none();
        py::dict d;
        d["t"] = h.t;
        d["position"] = py::make_tuple(h.position.x, h.position.y, h.position.z);
        d["normal"] = py::make_tuple(h.normal.x, h.normal.y, h.normal.z);
        d["face"] = h.face;
        return d;
    };
    auto v3 = [](const std::array<double, 3>& a) { return Vec3(a[0], a[1], a[2]); };
    // -- rigid bodies (Jolt) --------------------------------------------------------------------
    auto quat = [](const std::array<double, 4>& q) { return q; };
    py::class_<PhysicsWorld>(m, "PhysicsWorld",
                             "Rigid body world on Jolt Physics. Bodies are numbered in the order they are added.")
        .def(py::init([v3](const std::array<double, 3>& g, int max_bodies) {
                 return std::make_unique<PhysicsWorld>(v3(g), max_bodies);
             }),
             py::arg("gravity") = std::array<double, 3>{0, 0, -9.81}, py::arg("max_bodies") = 65536)
        .def("add_body",
             [v3, quat](PhysicsWorld& w, const std::string& shape, const std::string& motion,
                        const std::vector<double>& verts, const std::vector<int>& tris,
                        const std::array<double, 3>& position, const std::array<double, 4>& rotation, double mass,
                        double friction, double restitution, double linear_damping, double angular_damping,
                        const std::array<double, 3>& linear_velocity, const std::array<double, 3>& angular_velocity,
                        bool start_asleep, bool ray_only, bool cloth_collider, bool ragdoll,
                        bool ragdoll_collider) {
                 BodyDesc d;
                 static const std::pair<const char*, BodyShape> shapes[] = {
                     {"BOX", BodyShape::Box}, {"SPHERE", BodyShape::Sphere}, {"CAPSULE", BodyShape::Capsule},
                     {"CONVEX_HULL", BodyShape::ConvexHull}, {"MESH", BodyShape::Mesh}};
                 bool found = false;
                 for (const auto& [name, k] : shapes)
                     if (shape == name) {
                         d.shape = k;
                         found = true;
                     }
                 if (!found) throw py::value_error("shape: BOX, SPHERE, CAPSULE, CONVEX_HULL or MESH");
                 if (motion == "STATIC") d.motion = BodyMotion::Static;
                 else if (motion == "KINEMATIC") d.motion = BodyMotion::Kinematic;
                 else if (motion == "DYNAMIC") d.motion = BodyMotion::Dynamic;
                 else throw py::value_error("motion: STATIC, DYNAMIC or KINEMATIC");
                 d.verts = verts;
                 d.tris = tris;
                 d.position = v3(position);
                 d.rotation = quat(rotation);
                 d.mass = mass;
                 d.friction = friction;
                 d.restitution = restitution;
                 d.linear_damping = linear_damping;
                 d.angular_damping = angular_damping;
                 d.linear_velocity = v3(linear_velocity);
                 d.angular_velocity = v3(angular_velocity);
                 d.start_asleep = start_asleep;
                 d.ray_only = ray_only;
                 d.cloth_collider = cloth_collider;
                 d.ragdoll = ragdoll;
                 d.ragdoll_collider = ragdoll_collider;
                 if (ragdoll_collider) d.motion = BodyMotion::Static;
                 if (ray_only || (cloth_collider && d.motion == BodyMotion::Dynamic)) d.motion = BodyMotion::Static;
                 return w.add_body(d);
             },
             py::arg("shape"), py::arg("motion"), py::arg("verts"), py::arg("tris") = std::vector<int>{},
             py::arg("position") = std::array<double, 3>{0, 0, 0},
             py::arg("rotation") = std::array<double, 4>{0, 0, 0, 1}, py::arg("mass") = 1.0,
             py::arg("friction") = 0.5, py::arg("restitution") = 0.0, py::arg("linear_damping") = 0.04,
             py::arg("angular_damping") = 0.1, py::arg("linear_velocity") = std::array<double, 3>{0, 0, 0},
             py::arg("angular_velocity") = std::array<double, 3>{0, 0, 0}, py::arg("start_asleep") = false, py::arg("ray_only") = false,
             py::arg("cloth_collider") = false, py::arg("ragdoll") = false, py::arg("ragdoll_collider") = false,
             "Add a body (verts: flat xyz in the body's frame, scale applied; tris for MESH). Returns its index. "
             "cloth_collider: static or kinematic, and only cloth collides with it. ragdoll: a ragdoll bone (set_motion "
             "switches it between KINEMATIC and DYNAMIC; Collision objects meet it).")
        .def("add_cloth",
             [](PhysicsWorld& w, const std::vector<double>& verts, const std::vector<int>& tris,
                const std::vector<double>& inv_mass, double edge_compliance, double shear_compliance,
                double bend_compliance, int iterations, double damping, double friction, double pressure,
                double thickness, double gravity_factor) {
                 ClothDesc d;
                 d.verts = verts;
                 d.tris = tris;
                 d.inv_mass = inv_mass;
                 d.edge_compliance = edge_compliance;
                 d.shear_compliance = shear_compliance;
                 d.bend_compliance = bend_compliance;
                 d.iterations = iterations;
                 d.damping = damping;
                 d.friction = friction;
                 d.pressure = pressure;
                 d.thickness = thickness;
                 d.gravity_factor = gravity_factor;
                 return w.add_cloth(d);
             },
             py::arg("verts"), py::arg("tris"), py::arg("inv_mass") = std::vector<double>{},
             py::arg("edge_compliance") = 1e-5, py::arg("shear_compliance") = 1e-4, py::arg("bend_compliance") = 1.0,
             py::arg("iterations") = 10, py::arg("damping") = 0.1, py::arg("friction") = 0.5, py::arg("pressure") = 0.0,
             py::arg("thickness") = 0.01, py::arg("gravity_factor") = 1.0,
             "Cloth (an XPBD soft body): world-space verts (flat xyz), triangles, 1/kg per vertex (0 pins it). "
             "Returns its body index.")
        .def("cloth_positions", &PhysicsWorld::cloth_positions, py::arg("body"), "World xyz per vertex (flat).")
        .def("move_cloth_pins", &PhysicsWorld::move_cloth_pins, py::arg("body"), py::arg("positions"), py::arg("dt"),
             "Move the pinned vertices to positions (world xyz for every vertex) over the next dt seconds.")
        .def_property_readonly("body_count", &PhysicsWorld::body_count)
        .def("step", &PhysicsWorld::step, py::arg("dt"), py::arg("substeps") = 1,
             py::call_guard<py::gil_scoped_release>())
        .def("transforms", &PhysicsWorld::transforms, "px py pz qx qy qz qw per body (flat).")
        .def("linear_velocity", [](const PhysicsWorld& w, int b) {
                 Vec3 v = w.linear_velocity(b);
                 return std::array<double, 3>{v.x, v.y, v.z};
             }, py::arg("body"))
        .def("angular_velocity", [](const PhysicsWorld& w, int b) {
                 Vec3 v = w.angular_velocity(b);
                 return std::array<double, 3>{v.x, v.y, v.z};
             }, py::arg("body"))
        .def("is_active", &PhysicsWorld::is_active, py::arg("body"))
        .def("move_kinematic", [v3](PhysicsWorld& w, int b, const std::array<double, 3>& p, const std::array<double, 4>& q,
                                    double dt) { w.move_kinematic(b, v3(p), q, dt); },
             py::arg("body"), py::arg("position"), py::arg("rotation"), py::arg("dt"))
        .def("set_velocity", [v3](PhysicsWorld& w, int b, const std::array<double, 3>& lin, const std::array<double, 3>& ang) {
                 w.set_velocity(b, v3(lin), v3(ang));
             }, py::arg("body"), py::arg("linear"), py::arg("angular") = std::array<double, 3>{0, 0, 0})
        .def("add_impulse", [v3](PhysicsWorld& w, int b, const std::array<double, 3>& j, const std::array<double, 3>& p) {
                 w.add_impulse(b, v3(j), v3(p));
             }, py::arg("body"), py::arg("impulse"), py::arg("point"))
        .def("set_gravity", [v3](PhysicsWorld& w, const std::array<double, 3>& g) { w.set_gravity(v3(g)); }, py::arg("gravity"))
        .def("add_glue", &PhysicsWorld::add_glue, py::arg("a"), py::arg("b"), py::arg("break_force") = 0.0,
             py::arg("break_torque") = 0.0,
             "Hold two bodies as they are now until it takes more than break_force N (or break_torque N m) to; "
             "<= 0 never breaks. Returns the glue index.")
        .def("glue_count", &PhysicsWorld::glue_count)
        .def(
            "add_joint",
            [v3](PhysicsWorld& w, const std::string& kind, int a, int b, const std::array<double, 3>& pivot,
                 const std::array<double, 3>& twist_axis, const std::array<double, 3>& plane_axis,
                 double normal_half_cone, double plane_half_cone, double twist_min, double twist_max,
                 double friction_torque) {
                JointDesc d;
                if (kind == "HINGE") d.kind = JointKind::Hinge;
                else if (kind == "SWING_TWIST") d.kind = JointKind::SwingTwist;
                else throw py::value_error("kind: SWING_TWIST or HINGE");
                d.a = a, d.b = b;
                d.pivot = v3(pivot), d.twist_axis = v3(twist_axis), d.plane_axis = v3(plane_axis);
                d.normal_half_cone = normal_half_cone, d.plane_half_cone = plane_half_cone;
                d.twist_min = twist_min, d.twist_max = twist_max, d.friction_torque = friction_torque;
                return w.add_joint(d);
            },
            py::arg("kind"), py::arg("a"), py::arg("b"), py::arg("pivot"), py::arg("twist_axis"), py::arg("plane_axis"),
            py::arg("normal_half_cone") = 0.5, py::arg("plane_half_cone") = 0.5, py::arg("twist_min") = -0.5,
            py::arg("twist_max") = 0.5, py::arg("friction_torque") = 0.0,
            "Ragdoll joint between parent body a and child b at a world pivot (bodies as they are now = the "
            "reference pose). SWING_TWIST: cone limits about the normal and plane axes, twist range about "
            "twist_axis. HINGE: turns about twist_axis within [twist_min, twist_max]. Radians. Returns its index.")
        .def("set_joint_motor", &PhysicsWorld::set_joint_motor, py::arg("joint"), py::arg("target"),
             py::arg("frequency"), py::arg("damping") = 1.0, py::arg("max_torque") = 1e9,
             "Drive a joint toward body b's rotation relative to a's (quaternion xyzw) as a spring; frequency "
             "<= 0 turns the motor off.")
        .def(
            "set_motion",
            [](PhysicsWorld& w, int body, const std::string& motion) {
                if (motion == "KINEMATIC") w.set_motion(body, BodyMotion::Kinematic);
                else if (motion == "DYNAMIC") w.set_motion(body, BodyMotion::Dynamic);
                else throw py::value_error("motion: KINEMATIC or DYNAMIC");
            },
            py::arg("body"), py::arg("motion"), "Switch a ragdoll body between KINEMATIC and DYNAMIC.")
        .def(
            "teleport",
            [v3, quat](PhysicsWorld& w, int body, const std::array<double, 3>& position, const std::array<double, 4>& rotation) {
                w.teleport(body, v3(position), quat(rotation));
            },
            py::arg("body"), py::arg("position"), py::arg("rotation"), "Put a body somewhere at once (no velocity).")
        .def("no_collide", &PhysicsWorld::no_collide, py::arg("bodies"), py::arg("pairs"),
             "Put bodies in one collision group where the listed pairs (flat indices into bodies) never collide.")
        .def("watch_contacts", &PhysicsWorld::watch_contacts, py::arg("body"))
        .def("contacts", &PhysicsWorld::contacts,
             "[(body, fastest approach speed m/s)] for watched bodies something touched since the last call.")
        .def("broken_glue", &PhysicsWorld::broken_glue, "Indices of the glue that has broken, in order.")
        .def("raycast", [v3](const PhysicsWorld& w, const std::array<double, 3>& o, const std::array<double, 3>& d, double max_t, int body) -> py::object {
                 RayHit h = w.raycast(v3(o), v3(d), max_t, body);
                 if (h.body < 0) return py::none();
                 py::dict r;
                 r["body"] = h.body;
                 r["t"] = h.t;
                 r["position"] = py::make_tuple(h.position.x, h.position.y, h.position.z);
                 r["normal"] = py::make_tuple(h.normal.x, h.normal.y, h.normal.z);
                 return r;
             }, py::arg("origin"), py::arg("direction"), py::arg("max_distance") = 1e4, py::arg("body") = -1,
             "Closest body along the ray: {body, t, position, normal} or None; body >= 0: that body only, seen "
             "from inside too (back faces count, convex shapes are hollow), e.g. where a bullet would come out.");

    py::class_<SculptMesh>(m, "SculptMesh")
        .def(py::init([to_poly](const std::vector<std::array<double, 3>>& verts, const std::vector<std::vector<int>>& faces) {
                 return SculptMesh(to_poly(verts, faces, py::none()));
             }),
             py::arg("verts"), py::arg("faces"))
        .def_property_readonly("vertex_count", &SculptMesh::vertex_count)
        .def("raycast", [hit_dict, v3](const SculptMesh& s, const std::array<double, 3>& o, const std::array<double, 3>& d) {
                 return hit_dict(s.raycast(v3(o), v3(d)));
             }, py::arg("origin"), py::arg("direction"), "First hit {t, position, normal, face} or None.")
        .def("closest_point", [hit_dict, v3](const SculptMesh& s, const std::array<double, 3>& q) {
                 return hit_dict(s.closest_point(v3(q)));
             }, py::arg("point"), "Nearest surface point {t (distance), position, normal, face} or None.")
        .def("dab", [v3](SculptMesh& s, SculptBrush b, const std::array<double, 3>& c, double radius, double strength, bool invert) {
                 py::gil_scoped_release release;
                 return s.dab(b, v3(c), radius, strength, invert);
             }, py::arg("brush"), py::arg("center"), py::arg("radius"), py::arg("strength") = 0.5, py::arg("invert") = false,
             "One brush dab; returns the changed vertex indices.")
        .def("grab_begin", [v3](SculptMesh& s, const std::array<double, 3>& c, double r) { s.grab_begin(v3(c), r); },
             py::arg("center"), py::arg("radius"))
        .def("grab_update", [v3](SculptMesh& s, const std::array<double, 3>& d, double k) { return s.grab_update(v3(d), k); },
             py::arg("delta"), py::arg("strength") = 1.0)
        .def("snake", [v3](SculptMesh& s, const std::array<double, 3>& a, const std::array<double, 3>& b, double r, double k) {
                 return s.snake(v3(a), v3(b), r, k);
             }, py::arg("from_"), py::arg("to"), py::arg("radius"), py::arg("strength") = 1.0)
        .def("brush_weights", [v3](const SculptMesh& s, const std::array<double, 3>& c, double r) {
                 std::vector<int> idx;
                 std::vector<double> w;
                 s.brush_weights(v3(c), r, idx, w);
                 return py::make_tuple(idx, w);
             }, py::arg("center"), py::arg("radius"), "(indices, falloff weights) of the vertices under a brush.")
        .def("set_uvs", &SculptMesh::set_uvs, py::arg("corner_uvs"), "u, v per polygon corner (flat).")
        .def_property_readonly("has_uvs", &SculptMesh::has_uvs)
        .def("paint_texture",
             [v3](const SculptMesh& s, const std::array<double, 3>& c, double radius, const std::array<double, 4>& rgba,
                  double strength, int blend, bool soften, py::buffer image, int w, int h) {
                 py::buffer_info info = image.request(true);
                 if (info.readonly) throw py::value_error("the image must be writable (a bytearray)");
                 if (info.size * info.itemsize != static_cast<py::ssize_t>(w) * h * 4)
                     throw py::value_error("the image needs width*height*4 bytes");
                 auto* px = static_cast<uint8_t*>(info.ptr);
                 py::gil_scoped_release release;
                 return s.paint_texture(v3(c), radius, rgba.data(), strength, blend, soften, px, w, h);
             },
             py::arg("center"), py::arg("radius"), py::arg("rgba"), py::arg("strength"), py::arg("blend"),
             py::arg("soften"), py::arg("image"), py::arg("width"), py::arg("height"),
             "Paint an RGBA8 image (bytearray, top row first) through the mesh's UVs; returns texels changed.")
        .def("positions", &SculptMesh::positions, py::arg("indices") = std::vector<int>{},
             "Flat xyz of the given vertices (all when empty).")
        .def("set_positions", &SculptMesh::set_positions, py::arg("indices"), py::arg("xyz"))
        .def("get_mask", [](SculptMesh& s) { return s.mask(); })
        .def("set_mask", [](SculptMesh& s, const std::vector<float>& mk) {
                 if (mk.size() != s.mask().size()) throw std::invalid_argument("one mask value per vertex");
                 s.mask() = mk;
             });

    m.def(
        "vdb_grids",
        [](const std::string& path) {
            std::vector<VdbGridInfo> grids;
            {
                py::gil_scoped_release release;
                grids = vdb_grids(path);
            }
            py::list out;
            for (const auto& g : grids) {
                py::dict d;
                d["name"] = g.name;
                d["type"] = g.type;
                d["readable"] = g.readable;
                out.append(d);
            }
            return out;
        },
        py::arg("path"), "Grids of an OpenVDB file: [{name, type, readable}].");
    m.def(
        "skin",
        [](const std::vector<double>& rest, const std::vector<int>& bones, const std::vector<double>& weights,
           int influences, const std::vector<double>& mats) {
            py::gil_scoped_release release;
            return skin_lbs(rest, bones, weights, influences, mats);
        },
        py::arg("rest"), py::arg("bones"), py::arg("weights"), py::arg("influences"), py::arg("mats"),
        "Linear blend skinning: flat xyz rest vertices, `influences` bone indices and weights per vertex, a "
        "row-major 3x4 matrix per bone. Returns flat posed xyz.");
    m.def(
        "preserve_volume",
        [](std::vector<double> posed, const std::vector<int>& pair, const std::vector<double>& amount,
           const std::vector<double>& pivot, const std::vector<int>& pivot_bone, const std::vector<double>& axis,
           const std::vector<double>& mats, double strength) {
            py::gil_scoped_release release;
            preserve_volume(posed, Correctives{pair, amount, pivot, pivot_bone, axis}, mats, strength);
            return posed;
        },
        py::arg("posed"), py::arg("pair"), py::arg("amount"), py::arg("pivot"), py::arg("pivot_bone"), py::arg("axis"),
        py::arg("mats"), py::arg("strength") = 1.0,
        "Joint correctives on skinned vertices (see human.hpp): returns the corrected flat xyz.");
    py::class_<Crowd>(m, "Crowd",
                      "Crowd avoidance on the ground plane (ORCA): agents take the velocity nearest their preferred "
                      "one that avoids each other and polygon obstacles (sim/crowd.py).")
        .def(py::init<>())
        .def_readwrite("time_horizon", &Crowd::time_horizon)
        .def_readwrite("obstacle_horizon", &Crowd::obstacle_horizon)
        .def_readwrite("neighbor_dist", &Crowd::neighbor_dist)
        .def_readwrite("max_neighbors", &Crowd::max_neighbors)
        .def_readwrite("keep_right", &Crowd::keep_right)
        .def("add_agent", &Crowd::add_agent, py::arg("x"), py::arg("y"), py::arg("radius"), py::arg("max_speed"))
        .def_property_readonly("agent_count", &Crowd::agent_count)
        .def("set_preferred", &Crowd::set_preferred, py::arg("agent"), py::arg("vx"), py::arg("vy"))
        .def("set_position", &Crowd::set_position, py::arg("agent"), py::arg("x"), py::arg("y"))
        .def("set_max_speed", &Crowd::set_max_speed, py::arg("agent"), py::arg("max_speed"))
        .def("add_obstacle", &Crowd::add_obstacle, py::arg("xy"), "A closed polygon: x, y pairs.")
        .def("step", &Crowd::step, py::arg("dt"), py::call_guard<py::gil_scoped_release>())
        .def("plan", &Crowd::plan, py::arg("x0"), py::arg("y0"), py::arg("x1"), py::arg("y1"), py::arg("clearance"),
             "Waypoints (x, y flat, goal last) around the obstacles keeping `clearance`.")
        .def("positions", &Crowd::positions)
        .def("velocities", &Crowd::velocities);

    // -- sound (src/easy3d/audio) --------------------------------------------------------------------
    using audio::Mixer;
    using audio::SynthParams;
    py::class_<SynthParams>(m, "SynthParams", "Layers of a procedural sound effect (see cpp/include/easy3d/audio.hpp).")
        .def(py::init<>())
        .def_readwrite("duration", &SynthParams::duration)
        .def_readwrite("pitch", &SynthParams::pitch)
        .def_readwrite("gain", &SynthParams::gain)
        .def_readwrite("noise", &SynthParams::noise)
        .def_readwrite("noise_attack", &SynthParams::noise_attack)
        .def_readwrite("noise_decay", &SynthParams::noise_decay)
        .def_readwrite("brightness", &SynthParams::brightness)
        .def_readwrite("resonance", &SynthParams::resonance)
        .def_readwrite("punch", &SynthParams::punch)
        .def_readwrite("punch_freq", &SynthParams::punch_freq)
        .def_readwrite("punch_decay", &SynthParams::punch_decay)
        .def_readwrite("click", &SynthParams::click)
        .def_readwrite("sweep", &SynthParams::sweep)
        .def_readwrite("sweep_from", &SynthParams::sweep_from)
        .def_readwrite("sweep_to", &SynthParams::sweep_to)
        .def_readwrite("vibrato", &SynthParams::vibrato)
        .def_readwrite("whoosh", &SynthParams::whoosh)
        .def_readwrite("crackle", &SynthParams::crackle)
        .def_readwrite("crackle_rate", &SynthParams::crackle_rate)
        .def_readwrite("shards", &SynthParams::shards)
        .def_readwrite("shard_count", &SynthParams::shard_count)
        .def_readwrite("shard_freq", &SynthParams::shard_freq)
        .def_readwrite("shard_spread", &SynthParams::shard_spread)
        .def_readwrite("drive", &SynthParams::drive)
        .def_readwrite("seed", &SynthParams::seed)
        .def_property(
            "modes",
            [](const SynthParams& p) {
                std::vector<std::tuple<double, double, double>> out;
                for (const auto& md : p.modes) out.emplace_back(md.freq, md.t60, md.amp);
                return out;
            },
            [](SynthParams& p, const std::vector<std::tuple<double, double, double>>& v) {
                p.modes.clear();
                for (const auto& [f, t, a] : v) p.modes.push_back({f, t, a});
            },
            "[(freq Hz, t60 s, amplitude)]");
    py::class_<Mixer>(m, "Mixer",
                      "Sounds placed in time and space, rendered as heard by a listener moving along a path: "
                      "distance delay (343 m/s), falloff, air absorption, panning and reverb buses.")
        .def(py::init<int>(), py::arg("rate") = 48000)
        .def_property_readonly("rate", &Mixer::rate)
        .def_readwrite("ref_distance", &Mixer::ref_distance)
        .def_readwrite("speed_of_sound", &Mixer::speed_of_sound)
        .def_readwrite("air_absorption", &Mixer::air_absorption)
        .def_readwrite("master", &Mixer::master)
        .def("synth", &Mixer::synth, py::arg("params"), py::call_guard<py::gil_scoped_release>(),
             "Synthesize a sound effect; returns its sound id.")
        .def("add_sound", [](Mixer& mx, const py::bytes& f32) {
                 const std::string b = f32;
                 std::vector<float> v(b.size() / 4);
                 std::memcpy(v.data(), b.data(), v.size() * 4);
                 return mx.add_sound(std::move(v));
             }, py::arg("float32"), "Mono float32 samples (bytes) at the mixer's rate; returns a sound id.")
        .def("add_pcm", [](Mixer& mx, const py::bytes& data, int channels, int rate, int width, bool is_float) {
                 const std::string b = data;
                 py::gil_scoped_release release;
                 return mx.add_pcm(b, channels, rate, width, is_float);
             }, py::arg("data"), py::arg("channels"), py::arg("rate"), py::arg("width"), py::arg("is_float") = false,
             "Interleaved little-endian PCM (a WAV file's data), mixed to mono and resampled; returns a sound id.")
        .def("sound_bytes", [](const Mixer& mx, int id) {
                 const auto& v = mx.sound(id);
                 return py::bytes(reinterpret_cast<const char*>(v.data()), v.size() * 4);
             }, py::arg("sound"), "A sound's mono float32 samples as bytes.")
        .def("sound_length", [](const Mixer& mx, int id) { return static_cast<double>(mx.sound(id).size()) / mx.rate(); },
             py::arg("sound"), "Seconds.")
        .def_property_readonly("sound_count", &Mixer::sound_count)
        .def("add_bus", &Mixer::add_bus, py::arg("room") = 0.5, py::arg("damping") = 0.5, py::arg("wet") = 0.3,
             py::arg("width") = 1.0, "A reverb bus (Freeverb); returns its id.")
        .def("add_event", &Mixer::add_event, py::arg("sound"), py::arg("time"), py::arg("x") = 0.0, py::arg("y") = 0.0,
             py::arg("z") = 0.0, py::arg("gain") = 1.0, py::arg("pitch") = 1.0, py::arg("bus") = -1,
             py::arg("send") = 0.0, py::arg("spatial") = true)
        .def("set_listener", &Mixer::set_listener, py::arg("times"), py::arg("positions"), py::arg("rights"))
        .def("render_pcm16", [](const Mixer& mx, double duration, bool normalize) {
                 double peak = 0;
                 std::string pcm;
                 {
                     py::gil_scoped_release release;
                     pcm = mx.render_pcm16(duration, &peak, normalize);
                 }
                 return py::make_tuple(py::bytes(pcm), peak);
             }, py::arg("duration"), py::arg("normalize") = false,
             "(interleaved stereo 16-bit PCM bytes, peak before limiting); normalize turns a mix louder than "
             "full scale down to fit")
        .def("render_float", [](const Mixer& mx, double duration) {
                 std::vector<float> f;
                 {
                     py::gil_scoped_release release;
                     f = mx.render(duration);
                 }
                 return py::bytes(reinterpret_cast<const char*>(f.data()), f.size() * 4);
             }, py::arg("duration"), "Interleaved stereo float32 bytes.");
    m.def("synthesize", [](const SynthParams& p, int rate) {
              std::vector<float> f;
              {
                  py::gil_scoped_release release;
                  f = audio::synthesize(p, rate);
              }
              return py::bytes(reinterpret_cast<const char*>(f.data()), f.size() * 4);
          }, py::arg("params"), py::arg("rate") = 48000, "Mono float32 samples (bytes) of a sound effect.");
    m.def("render_sound_graph", [](const py::list& nodes, double duration, int rate, double impulse) {
              // nodes: [(kind, mode, hold, seed, [value | (node, socket), ...]), ...] in dependency order
              std::vector<audio::GraphNode> g;
              for (const auto& item : nodes) {
                  const auto t = item.cast<py::tuple>();
                  audio::GraphNode node;
                  node.kind = t[0].cast<std::string>();
                  node.mode = t[1].cast<std::string>();
                  node.hold = t[2].cast<double>();
                  node.seed = t[3].cast<std::uint32_t>();
                  for (const auto& in : t[4].cast<py::list>()) {
                      audio::GraphInput gi;
                      if (py::isinstance<py::tuple>(in)) {
                          const auto link = in.cast<py::tuple>();
                          gi.node = link[0].cast<int>();
                          gi.socket = link[1].cast<int>();
                      } else {
                          gi.value = in.cast<double>();
                      }
                      node.inputs.push_back(gi);
                  }
                  g.push_back(std::move(node));
              }
              std::vector<float> f;
              {
                  py::gil_scoped_release release;
                  f = audio::render_graph(g, duration, rate, impulse);
              }
              return py::bytes(reinterpret_cast<const char*>(f.data()), f.size() * 4);
          }, py::arg("nodes"), py::arg("duration"), py::arg("rate") = 48000, py::arg("impulse") = 1.0,
          "Mono float32 samples (bytes) of a sound node graph (see audio.hpp render_graph).");
    py::class_<LiquidSettings>(m, "LiquidSettings", "Liquid (FLIP) solver settings (see flip.hpp).")
        .def_readwrite("gravity", &LiquidSettings::gravity)
        .def_readwrite("flip_ratio", &LiquidSettings::flip_ratio)
        .def_readwrite("particles_per_cell", &LiquidSettings::particles_per_cell)
        .def_readwrite("pressure_iterations", &LiquidSettings::pressure_iterations)
        .def_readwrite("pressure_tolerance", &LiquidSettings::pressure_tolerance)
        .def_readwrite("max_cfl", &LiquidSettings::max_cfl);
    py::class_<FlipSim>(m, "FlipSim",
                        "Liquid on a uniform grid (sim/liquid.py): FLIP particles, obstacles, inflow / outflow, a "
                        "level-set surface mesh. Multithreaded.")
        .def(py::init<int, int, int, double, std::array<double, 3>>(), py::arg("nx"), py::arg("ny"), py::arg("nz"),
             py::arg("voxel"), py::arg("origin"))
        .def_property_readonly("settings", [](FlipSim& f) -> LiquidSettings& { return f.settings; },
                               py::return_value_policy::reference_internal)
        .def("add_liquid", &FlipSim::add_liquid, py::arg("verts"), py::arg("tris"),
             py::arg("velocity") = std::array<double, 3>{0, 0, 0}, "Fill a closed world-space mesh with liquid now.")
        .def("set_emitter", &FlipSim::set_emitter, py::arg("id"), py::arg("verts"), py::arg("tris"),
             py::arg("velocity") = std::array<double, 3>{0, 0, 0}, py::arg("outflow") = false)
        .def("clear_emitter", &FlipSim::clear_emitter, py::arg("id"))
        .def("set_obstacle", &FlipSim::set_obstacle, py::arg("id"), py::arg("verts"), py::arg("tris"),
             py::arg("velocity") = std::array<double, 3>{0, 0, 0})
        .def("clear_obstacle", &FlipSim::clear_obstacle, py::arg("id"))
        .def("step", [](FlipSim& f, double dt) {
            py::gil_scoped_release release;
            return f.step(dt);
        }, py::arg("dt"))
        .def("mesh", [](const FlipSim& f, int subdivide, double radius, int smooth) {
            LiquidMesh mesh;
            {
                py::gil_scoped_release release;
                mesh = f.mesh(subdivide, radius, smooth);
            }
            return py::make_tuple(mesh.verts, mesh.tris);
        }, py::arg("subdivide") = 1, py::arg("radius") = 0.5, py::arg("smooth") = 3,
             "The surface: (flat world xyz, triangle indices).")
        .def_property_readonly("particle_count", &FlipSim::particle_count)
        .def("particles", [](const FlipSim& f) {
            const auto p = f.particles();
            return py::bytes(reinterpret_cast<const char*>(p.data()), p.size() * sizeof(float));
        }, "World xyz per particle (float32 bytes).")
        .def("max_speed", &FlipSim::max_speed)
        .def("mean_position", &FlipSim::mean_position)
        .def("volume", &FlipSim::volume)
        .def_property_readonly("shape", [](const FlipSim& f) { return py::make_tuple(f.nx(), f.ny(), f.nz()); })
        .def_property_readonly("voxel", &FlipSim::voxel);
    py::class_<GasSettings>(m, "GasSettings", "Smoke / fire solver settings (see smoke.hpp).")
        .def_readwrite("gravity", &GasSettings::gravity)
        .def_readwrite("smoke_buoyancy", &GasSettings::smoke_buoyancy)
        .def_readwrite("heat_buoyancy", &GasSettings::heat_buoyancy)
        .def_readwrite("vorticity", &GasSettings::vorticity)
        .def_readwrite("dissipation", &GasSettings::dissipation)
        .def_readwrite("cooling", &GasSettings::cooling)
        .def_readwrite("burn_rate", &GasSettings::burn_rate)
        .def_readwrite("ignition", &GasSettings::ignition)
        .def_readwrite("flame_smoke", &GasSettings::flame_smoke)
        .def_readwrite("flame_heat", &GasSettings::flame_heat)
        .def_readwrite("flame_decay", &GasSettings::flame_decay)
        .def_readwrite("emit_noise", &GasSettings::emit_noise)
        .def_readwrite("pressure_iterations", &GasSettings::pressure_iterations)
        .def_readwrite("closed_walls", &GasSettings::closed_walls)
        .def_readwrite("max_cfl", &GasSettings::max_cfl);
    py::class_<GasSim>(m, "GasSim",
                       "Smoke and fire on a uniform grid (sim/smoke.py): emitters, obstacles, buoyancy, vorticity, "
                       "combustion, pressure projection. Multithreaded.")
        .def(py::init<int, int, int, double, std::array<double, 3>>(), py::arg("nx"), py::arg("ny"), py::arg("nz"),
             py::arg("voxel"), py::arg("origin"))
        .def_property_readonly("settings", [](GasSim& g) -> GasSettings& { return g.settings; },
                               py::return_value_policy::reference_internal)
        .def("set_emitter", &GasSim::set_emitter, py::arg("id"), py::arg("verts"), py::arg("tris"), py::arg("density"),
             py::arg("heat"), py::arg("fuel"), py::arg("velocity") = std::array<double, 3>{0, 0, 0},
             py::arg("use_velocity") = false, py::arg("outflow") = false,
             "Emit into the cells a world-space mesh covers (inside and around its surface).")
        .def("clear_emitter", &GasSim::clear_emitter, py::arg("id"))
        .def("set_obstacle", &GasSim::set_obstacle, py::arg("id"), py::arg("verts"), py::arg("tris"),
             py::arg("velocity") = std::array<double, 3>{0, 0, 0})
        .def("clear_obstacle", &GasSim::clear_obstacle, py::arg("id"))
        .def("step", [](GasSim& g, double dt) {
            py::gil_scoped_release release;
            return g.step(dt);
        }, py::arg("dt"), "Advance dt seconds; returns the steps taken (CFL).")
        .def("grid", [](const GasSim& g, const std::string& name) {
            VdbVolume v = g.grid(name);
            py::dict d;
            d["name"] = v.name;
            d["nx"] = v.nx;
            d["ny"] = v.ny;
            d["nz"] = v.nz;
            d["index_min"] = py::make_tuple(v.index_min[0], v.index_min[1], v.index_min[2]);
            d["index_max"] = py::make_tuple(v.index_max[0], v.index_max[1], v.index_max[2]);
            d["step"] = v.step;
            d["index_to_world"] = std::vector<double>(v.index_to_world.begin(), v.index_to_world.end());
            d["max_value"] = v.max_value;
            d["values"] = py::bytes(reinterpret_cast<const char*>(v.values.data()), v.values.size() * sizeof(float));
            return d;
        }, py::arg("name"), "density / heat / fuel / flame / speed in read_vdb's form.")
        .def_property_readonly("shape", [](const GasSim& g) { return py::make_tuple(g.nx(), g.ny(), g.nz()); })
        .def_property_readonly("voxel", &GasSim::voxel)
        .def("emitter_cells", &GasSim::emitter_cells, py::arg("id"))
        .def("obstacle_cells", &GasSim::obstacle_cells)
        .def("total_density", &GasSim::total_density)
        .def("max_speed", &GasSim::max_speed)
        .def("velocity_at", &GasSim::velocity_at, py::arg("point"));
    m.def(
        "splat_puffs",
        [](const std::vector<double>& puffs, double voxel, double noise, uint32_t seed, int max_resolution,
           double noise_scale) {
            VdbVolume v;
            {
                py::gil_scoped_release release;
                v = splat_puffs(puffs, voxel, noise, seed, max_resolution, noise_scale);
            }
            py::dict d;
            d["name"] = v.name;
            d["nx"] = v.nx;
            d["ny"] = v.ny;
            d["nz"] = v.nz;
            d["index_min"] = py::make_tuple(v.index_min[0], v.index_min[1], v.index_min[2]);
            d["index_max"] = py::make_tuple(v.index_max[0], v.index_max[1], v.index_max[2]);
            d["step"] = v.step;
            d["index_to_world"] = std::vector<double>(v.index_to_world.begin(), v.index_to_world.end());
            d["max_value"] = v.max_value;
            d["values"] = py::bytes(reinterpret_cast<const char*>(v.values.data()), v.values.size() * sizeof(float));
            return d;
        },
        py::arg("puffs"), py::arg("voxel"), py::arg("noise") = 0.5, py::arg("seed") = 0,
        py::arg("max_resolution") = 96, py::arg("noise_scale") = 0.05,
        "Soft puffs (flat x, y, z, radius, density per puff) splatted into a dense block with fractal noise, in "
        "read_vdb's form: {name, nx, ny, nz, index_min, index_max, step, index_to_world, max_value, values}.");
    m.def(
        "write_vdb",
        [](const std::string& path, const py::list& grids, float threshold) {
            std::vector<VdbVolume> vols;
            for (const auto& item : grids) {
                const auto d = item.cast<py::dict>();
                VdbVolume v;
                v.name = d.contains("name") ? d["name"].cast<std::string>() : std::string("density");
                v.nx = d["nx"].cast<int>();
                v.ny = d["ny"].cast<int>();
                v.nz = d["nz"].cast<int>();
                if (d.contains("index_min")) {
                    const auto mn = d["index_min"].cast<std::vector<int>>();
                    if (mn.size() == 3) std::copy(mn.begin(), mn.end(), v.index_min.begin());
                }
                v.step = d.contains("step") ? d["step"].cast<int>() : 1;
                const auto t = d["index_to_world"].cast<std::vector<double>>();
                if (t.size() != 16) throw py::value_error("index_to_world needs 16 values");
                std::copy(t.begin(), t.end(), v.index_to_world.begin());
                const std::string bytes = d["values"].cast<std::string>();
                if (bytes.size() != size_t(v.nx) * v.ny * v.nz * sizeof(float))
                    throw py::value_error("values: nx * ny * nz float32 expected");
                v.values.resize(size_t(v.nx) * v.ny * v.nz);
                std::memcpy(v.values.data(), bytes.data(), bytes.size());
                vols.push_back(std::move(v));
            }
            py::gil_scoped_release release;
            write_vdb(path, vols, threshold);
        },
        py::arg("path"), py::arg("grids"), py::arg("threshold") = 1e-4f,
        "Write grids in read_vdb's form (a list of dicts: name, nx, ny, nz, index_to_world, values; index_min, "
        "step optional) as sparse float grids in one OpenVDB file.");
    m.def(
        "read_vdb",
        [](const std::string& path, const std::string& grid, int max_resolution, const py::object& like) {
            VdbVolume v, box;
            if (!like.is_none()) {   // resample onto another grid's block
                auto d = like.cast<py::dict>();
                auto mn = d["index_min"].cast<std::vector<int>>(), mx = d["index_max"].cast<std::vector<int>>();
                if (mn.size() != 3 || mx.size() != 3) throw py::value_error("like needs index_min / index_max");
                std::copy(mn.begin(), mn.end(), box.index_min.begin());
                std::copy(mx.begin(), mx.end(), box.index_max.begin());
                box.step = d["step"].cast<int>();
            }
            {
                py::gil_scoped_release release;
                v = like.is_none() ? read_vdb(path, grid, max_resolution) : read_vdb_like(path, grid, box);
            }
            py::dict d;
            d["name"] = v.name;
            d["nx"] = v.nx;
            d["ny"] = v.ny;
            d["nz"] = v.nz;
            d["index_min"] = py::make_tuple(v.index_min[0], v.index_min[1], v.index_min[2]);
            d["index_max"] = py::make_tuple(v.index_max[0], v.index_max[1], v.index_max[2]);
            d["step"] = v.step;
            d["index_to_world"] = std::vector<double>(v.index_to_world.begin(), v.index_to_world.end());
            d["max_value"] = v.max_value;
            d["background"] = v.background;
            d["leaf_count"] = v.leaf_count;
            d["tile_count"] = v.tile_count;
            d["values"] = py::bytes(reinterpret_cast<const char*>(v.values.data()), v.values.size() * sizeof(float));
            return d;
        },
        py::arg("path"), py::arg("grid") = "", py::arg("max_resolution") = 256, py::arg("like") = py::none(),
        "Load a float grid of an OpenVDB file as a dense block (x fastest), downsampled by an integer step so no "
        "axis exceeds max_resolution: {name, nx, ny, nz, index_min, index_max, step, index_to_world (row-major), "
        "max_value, background, leaf_count, tile_count, values (float32 bytes)}. like: the result of another read: "
        "resample onto its block (index_min, index_max, step).");

    auto floats = [](const py::object& o, size_t n, const char* what) {
        std::string s = o.cast<std::string>();
        if (s.size() != n * 4) throw py::value_error(std::string(what) + " needs width*height*3 float32 values");
        std::vector<float> v(n);
        std::memcpy(v.data(), s.data(), s.size());
        return v;
    };
    auto float_bytes = [](const std::vector<float>& v) {
        return py::bytes(reinterpret_cast<const char*>(v.data()), v.size() * sizeof(float));
    };

    py::class_<Denoiser>(m, "Denoiser", "Intel Open Image Denoise, loaded from a folder at runtime.")
        .def(py::init<const std::string&>(), py::arg("folder"))
        .def_property_readonly("device", &Denoiser::device)
        .def("denoise",
             [floats, float_bytes](const Denoiser& d, int w, int h, const py::bytes& color, const py::object& albedo,
                                   const py::object& normal, int quality) {
                 const size_t n = static_cast<size_t>(w) * h * 3;
                 std::vector<float> c = floats(color, n, "color"), a, nr;
                 if (!albedo.is_none()) a = floats(albedo, n, "albedo");
                 if (!normal.is_none()) nr = floats(normal, n, "normal");
                 std::vector<float> out;
                 {
                     py::gil_scoped_release release;
                     out = d.denoise(w, h, c, a, nr, quality);
                 }
                 return float_bytes(out);
             },
             py::arg("width"), py::arg("height"), py::arg("color"), py::arg("albedo") = py::none(),
             py::arg("normal") = py::none(), py::arg("quality") = 2,
             "float32 rgb bytes in and out. quality: 0 fast, 1 balanced, 2 high.");

    py::class_<Light>(m, "Light", "A light for the path tracer, in Blender's units.")
        .def(py::init<>())
        .def_readwrite("type", &Light::type, "0 point, 1 sun, 2 spot, 3 area")
        .def_readwrite("position", &Light::position)
        .def_readwrite("direction", &Light::direction)
        .def_readwrite("color", &Light::color, "linear RGB")
        .def_readwrite("power", &Light::power, "W (sun: W/m^2)")
        .def_readwrite("radius", &Light::radius)
        .def_readwrite("angle", &Light::angle, "sun angular diameter, degrees")
        .def_readwrite("spot_size", &Light::spot_size)
        .def_readwrite("spot_blend", &Light::spot_blend)
        .def_readwrite("axis_u", &Light::axis_u)
        .def_readwrite("axis_v", &Light::axis_v)
        .def_readwrite("size_x", &Light::size_x)
        .def_readwrite("size_y", &Light::size_y);

    py::class_<PathTraceSettings>(m, "PathTraceSettings")
        .def(py::init<>())
        .def_readwrite("samples", &PathTraceSettings::samples, "samples per pixel to add in this call")
        .def_readwrite("max_samples", &PathTraceSettings::max_samples)
        .def_readwrite("max_bounces", &PathTraceSettings::max_bounces)
        .def_readwrite("clamp_indirect", &PathTraceSettings::clamp_indirect)
        .def_readwrite("exposure", &PathTraceSettings::exposure)
        .def_readwrite("view_transform", &PathTraceSettings::view_transform, "0 Standard, 1 AgX")
        .def_readwrite("transparent", &PathTraceSettings::transparent)
        .def_readwrite("adaptive_threshold", &PathTraceSettings::adaptive_threshold)
        .def_readwrite("adaptive_min_samples", &PathTraceSettings::adaptive_min_samples)
        .def_readwrite("aperture", &PathTraceSettings::aperture, "lens radius in metres (0 = no depth of field)")
        .def_readwrite("focus_distance", &PathTraceSettings::focus_distance)
        .def_readwrite("world_color", &PathTraceSettings::world_color)
        .def_readwrite("env_strength", &PathTraceSettings::env_strength)
        .def_readwrite("env_rotation", &PathTraceSettings::env_rotation)
        .def_readwrite("outline", &PathTraceSettings::outline)
        .def_readwrite("seed", &PathTraceSettings::seed)
        .def_readwrite("keep_accumulation", &PathTraceSettings::keep_accumulation);

    py::class_<VulkanViewport>(m, "VulkanViewport",
                               "Offscreen Vulkan deferred viewport. Raises RuntimeError without a Vulkan 1.3 GPU.")
        .def(py::init<>())
        .def_property_readonly("device_name", &VulkanViewport::device_name)
        .def_property_readonly("ray_tracing_supported", &VulkanViewport::ray_tracing_supported)
        .def("upload_mesh",
             [](VulkanViewport& vp, uint32_t key, const std::vector<Tuple3>& verts,
                const std::vector<std::vector<int>>& faces, double smooth_angle, const py::object& uvs,
                const py::object& colors) {
                 std::vector<Vec3> vs;
                 vs.reserve(verts.size());
                 for (const auto& [x, y, z] : verts) vs.emplace_back(x, y, z);
                 std::vector<float> uv, col;
                 if (!uvs.is_none()) uv = uvs.cast<std::vector<float>>();
                 if (!colors.is_none()) col = colors.cast<std::vector<float>>();
                 py::gil_scoped_release release;
                 vp.upload_mesh(key, vs, faces, smooth_angle, uv, col);
             },
             py::arg("key"), py::arg("verts"), py::arg("faces"), py::arg("smooth_angle") = 0.0,
             py::arg("uvs") = py::none(), py::arg("colors") = py::none(),
             "smooth_angle <= 0: flat shading; otherwise auto smooth up to that angle in degrees (180 = smooth). "
             "uvs: flat list, 2 floats per face corner in face order. colors: 4 floats (sRGB, alpha) per face corner.")
        .def("remove_mesh", &VulkanViewport::remove_mesh)
        .def("has_mesh", &VulkanViewport::has_mesh)
        .def("clear_meshes", &VulkanViewport::clear_meshes)
        .def("render",
             [mat_from, parse_items](VulkanViewport& vp, int w, int h, const std::vector<double>& view,
                                     const std::vector<double>& proj, const py::list& items,
                                     const ViewportSettings& settings) {
                 std::vector<DrawItem> draw = parse_items(items);
                 Mat4 v = mat_from(view), p = mat_from(proj);
                 std::vector<uint8_t> out;
                 {
                     py::gil_scoped_release release;
                     vp.render(w, h, v, p, draw, settings, out);
                 }
                 return py::bytes(reinterpret_cast<const char*>(out.data()), out.size());
             },
             py::arg("width"), py::arg("height"), py::arg("view"), py::arg("proj"), py::arg("items"),
             py::arg("settings"), "Returns width*height*4 RGBA8 bytes, top row first.")
        .def("pick", &VulkanViewport::pick, py::arg("x"), py::arg("y"),
             "Raw ID value under the pixel in the last frame: object_id | flags << 24 (0 = nothing).")
        .def("read_pass",
             [](VulkanViewport& vp, const std::string& name) {
                 PassImage img;
                 {
                     py::gil_scoped_release release;
                     img = vp.read_pass(name);
                 }
                 py::dict d;
                 d["width"] = img.width;
                 d["height"] = img.height;
                 d["rgba"] = py::bytes(reinterpret_cast<const char*>(img.rgba.data()), img.rgba.size());
                 d["min"] = img.min_value;
                 d["max"] = img.max_value;
                 return d;
             },
             py::arg("name"),
             "Visualised G-buffer pass of the last frame: depth, normal, albedo, id or material. "
             "Returns {width, height, rgba, min, max}; min/max are the depth range in metres.")
        .def("path_trace",
             [mat_from, parse_items](VulkanViewport& vp, int w, int h, const std::vector<double>& view,
                                     const std::vector<double>& proj, const py::list& items,
                                     const std::vector<Light>& lights, const PathTraceSettings& settings,
                                     bool reset, const py::list& materials) {
                 std::vector<DrawItem> draw = parse_items(items);
                 Mat4 v = mat_from(view), p = mat_from(proj);
                 std::vector<PTMaterial> mats;
                 mats.reserve(materials.size());
                 for (const auto& obj : materials) {
                     auto t = obj.cast<py::tuple>();
                     if (t.size() != 3 && t.size() != 4)
                         throw py::value_error("material needs (closure[24], program bytes, alpha_program[, volume[12]])");
                     PTMaterial m;
                     auto cl = t[0].cast<std::vector<float>>();
                     if (cl.size() != 24) throw py::value_error("closure needs 24 floats");
                     std::copy(cl.begin(), cl.end(), m.closure.begin());
                     std::string prog = t[1].cast<std::string>();
                     if (prog.size() % 32 != 0) throw py::value_error("program needs 32 bytes per instruction");
                     m.program.resize(prog.size() / 4);
                     std::memcpy(m.program.data(), prog.data(), prog.size());
                     m.alpha_program = t[2].cast<bool>();
                     if (t.size() == 4 && !t[3].is_none()) {
                         auto vol = t[3].cast<std::vector<float>>();
                         if (vol.size() != 12 && vol.size() != 24) throw py::value_error("volume needs 24 floats");
                         std::copy(vol.begin(), vol.end(), m.volume.begin());   // 12: homogeneous only
                     }
                     mats.push_back(std::move(m));
                 }
                 PathTraceResult r;
                 {
                     py::gil_scoped_release release;
                     r = vp.path_trace(w, h, v, p, draw, lights, settings, reset, mats);
                 }
                 py::dict d;
                 d["rgba"] = py::bytes(reinterpret_cast<const char*>(r.rgba.data()), r.rgba.size());
                 d["samples"] = r.samples;
                 d["active_pixels"] = r.active_pixels;
                 return d;
             },
             py::arg("width"), py::arg("height"), py::arg("view"), py::arg("proj"), py::arg("items"),
             py::arg("lights"), py::arg("settings"), py::arg("reset"), py::arg("materials") = py::list(),
             "Add settings.samples samples per pixel (reset = start over). Returns {rgba, samples, "
             "active_pixels}; active_pixels == 0 means adaptive sampling has converged everywhere.")
        .def("load_environment",
             [](VulkanViewport& vp, const std::string& path) {
                 py::gil_scoped_release release;
                 vp.load_environment(path);
             },
             py::arg("path"), "Load a Radiance .hdr equirectangular HDRI as the world.")
        .def("set_environment",
             [](VulkanViewport& vp, int w, int h, const std::vector<float>& rgb) {
                 py::gil_scoped_release release;
                 vp.set_environment(w, h, rgb);
             },
             py::arg("width"), py::arg("height"), py::arg("rgb"))
        .def("read_aovs",
             [float_bytes](VulkanViewport& vp) {
                 PathTraceAovs a;
                 {
                     py::gil_scoped_release release;
                     a = vp.read_aovs();
                 }
                 py::dict d;
                 d["width"] = a.width;
                 d["height"] = a.height;
                 d["samples"] = a.samples;
                 d["color"] = float_bytes(a.color);
                 d["albedo"] = float_bytes(a.albedo);
                 d["normal"] = float_bytes(a.normal);
                 d["alpha"] = float_bytes(a.alpha);
                 return d;
             },
             "The path tracer's accumulation as float32 bytes: {width, height, samples, color, albedo, normal (rgb), alpha}.")
        .def("display",
             [](VulkanViewport& vp, const py::bytes& rgb, const PathTraceSettings& settings) {
                 std::string s = rgb;
                 std::vector<float> v(s.size() / 4);
                 std::memcpy(v.data(), s.data(), v.size() * 4);
                 PathTraceResult r;
                 {
                     py::gil_scoped_release release;
                     r = vp.display(v, settings);
                 }
                 return py::bytes(reinterpret_cast<const char*>(r.rgba.data()), r.rgba.size());
             },
             py::arg("rgb"), py::arg("settings"),
             "RGBA8 bytes of a float32 rgb image (e.g. denoised) through the view transform and film settings.")
        .def("set_texture",
             [](VulkanViewport& vp, uint32_t slot, int w, int h, const py::bytes& rgba, bool srgb) {
                 std::string s = rgba;
                 std::vector<uint8_t> data(s.begin(), s.end());
                 py::gil_scoped_release release;
                 vp.set_texture(slot, w, h, data, srgb);
             },
             py::arg("slot"), py::arg("width"), py::arg("height"), py::arg("rgba"), py::arg("srgb") = true,
             "Image texture for material programs: RGBA8 bytes, top row first. srgb = colour data.")
        .def("remove_texture", &VulkanViewport::remove_texture, py::arg("slot"))
        .def("set_volume_grid",
             [](VulkanViewport& vp, uint32_t slot, int nx, int ny, int nz, const py::bytes& values) {
                 std::string s = values;
                 std::vector<float> v(s.size() / 4);
                 std::memcpy(v.data(), s.data(), v.size() * 4);
                 py::gil_scoped_release release;
                 vp.set_volume_grid(slot, nx, ny, nz, v);
             },
             py::arg("slot"), py::arg("nx"), py::arg("ny"), py::arg("nz"), py::arg("values"),
             "Volume grid for volume materials: float32 bytes, x fastest.")
        .def("remove_volume_grid", &VulkanViewport::remove_volume_grid, py::arg("slot"))
        .def_property_readonly_static("max_grids", [](py::object) { return VulkanViewport::MAX_GRIDS; })
        .def_property_readonly_static("max_textures", [](py::object) { return VulkanViewport::MAX_TEXTURES; })
        .def("clear_environment", &VulkanViewport::clear_environment)
        .def_property_readonly("has_environment", &VulkanViewport::has_environment);
}
