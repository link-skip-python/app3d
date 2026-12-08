cmake_minimum_required(VERSION 3.20)
project(app3d_core LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
find_package(pybind11 CONFIG REQUIRED)

pybind11_add_module(_core
    cpp/bindings/module.cpp
    cpp/src/math.cpp
    cpp/src/mesh.cpp
    cpp/src/render_engine.cpp
    cpp/src/synth.cpp
)
target_include_directories(_core PRIVATE cpp/include)

if(MSVC)
    target_compile_options(_core PRIVATE /W4 /permissive-)
else()
    target_compile_options(_core PRIVATE -Wall -Wextra)
endif()

# TODO(impl): when the raster engine draws for real:
#   find_package(OpenGL REQUIRED)
#   add glad (GL loader) and link OpenGL::GL

# scikit-build-core installs into the wheel root; the module lands next to app3d/
install(TARGETS _core LIBRARY DESTINATION app3d)
