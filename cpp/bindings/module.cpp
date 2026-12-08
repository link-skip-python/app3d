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
}
