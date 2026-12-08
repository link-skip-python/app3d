// pybind11 bindings -> Python module app3d._core
#include <pybind11/pybind11.h>
#include <pybind11/stl.h>

#include <string>
#include <tuple>
#include <vector>

#include "app3d/math.hpp"
#include "app3d/mesh.hpp"
#include "app3d/render_engine.hpp"
#include "app3d/solvers.hpp"
#include "app3d/vk_viewport.hpp"

namespace py = pybind11;
using namespace app3d;

namespace app3d {
std::vector<float> synth_generate(const std::string& preset, int sample_rate, double duration);
}

PYBIND11_MODULE(_core, m) {
    m.doc() = "App3D native core: math, meshes, render engines, solvers, audio";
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

    m.def("synth_generate", &synth_generate, py::arg("preset"), py::arg("sample_rate"), py::arg("duration"));

    // -- Vulkan viewport (Phase 2) ----------------------------------------------------------------
    py::class_<ViewportSettings>(m, "ViewportSettings")
        .def(py::init<>())
        .def_readwrite("show_grid", &ViewportSettings::show_grid)
        .def_readwrite("show_overlays", &ViewportSettings::show_overlays)
        .def_readwrite("grid_fade", &ViewportSettings::grid_fade)
        .def_readwrite("supersample", &ViewportSettings::supersample)
        .def_readwrite("bg_top", &ViewportSettings::bg_top)
        .def_readwrite("bg_bottom", &ViewportSettings::bg_bottom);

    m.attr("FLAG_SELECTED") = static_cast<uint32_t>(FLAG_SELECTED);
    m.attr("FLAG_ACTIVE") = static_cast<uint32_t>(FLAG_ACTIVE);

    using Tuple3 = std::tuple<double, double, double>;
    auto mat_from = [](const std::vector<double>& v) {
        if (v.size() != 16) throw py::value_error("matrix needs 16 values");
        Mat4 r;
        for (int i = 0; i < 16; ++i) r.m[i] = v[i];
        return r;
    };

    py::class_<VulkanViewport>(m, "VulkanViewport",
                               "Offscreen Vulkan deferred viewport. Raises RuntimeError without a Vulkan 1.3 GPU.")
        .def(py::init<>())
        .def_property_readonly("device_name", &VulkanViewport::device_name)
        .def_property_readonly("ray_tracing_supported", &VulkanViewport::ray_tracing_supported)
        .def("upload_mesh",
             [](VulkanViewport& vp, uint32_t key, const std::vector<Tuple3>& verts,
                const std::vector<std::vector<int>>& faces) {
                 std::vector<Vec3> vs;
                 vs.reserve(verts.size());
                 for (const auto& [x, y, z] : verts) vs.emplace_back(x, y, z);
                 py::gil_scoped_release release;
                 vp.upload_mesh(key, vs, faces);
             },
             py::arg("key"), py::arg("verts"), py::arg("faces"))
        .def("remove_mesh", &VulkanViewport::remove_mesh)
        .def("has_mesh", &VulkanViewport::has_mesh)
        .def("clear_meshes", &VulkanViewport::clear_meshes)
        .def("render",
             [mat_from](VulkanViewport& vp, int w, int h, const std::vector<double>& view,
                        const std::vector<double>& proj,
                        const std::vector<std::tuple<uint32_t, std::vector<double>, Tuple3, uint32_t, uint32_t>>& items,
                        const ViewportSettings& settings) {
                 // items: (mesh_key, model[16] row-major, (r, g, b), object_id, flags)
                 std::vector<DrawItem> draw;
                 draw.reserve(items.size());
                 for (const auto& [key, model, col, oid, flags] : items) {
                     DrawItem d;
                     d.mesh_key = key;
                     d.model = mat_from(model);
                     d.color = Vec3(std::get<0>(col), std::get<1>(col), std::get<2>(col));
                     d.object_id = oid;
                     d.flags = flags;
                     draw.push_back(d);
                 }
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
             "Raw ID value under the pixel in the last frame: object_id | flags << 24 (0 = nothing).");
}
