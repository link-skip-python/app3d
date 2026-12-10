cmake_minimum_required(VERSION 3.20)
project(easy3d_core LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

option(EASY3D_BUILD_MODULE "Build the Python module (_core)" ON)
option(EASY3D_BUILD_TESTS "Build the Catch2 C++ tests (easy3d_tests, run with ctest)" OFF)

if(EASY3D_BUILD_MODULE)
    find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
    find_package(pybind11 CONFIG REQUIRED)
endif()

set(TP ${CMAKE_CURRENT_SOURCE_DIR}/cpp/third_party)

# --- Shaders: GLSL -> SPIR-V at build time, embedded as uint32 arrays (decision #6) ---------------
file(GLOB _SDK_BINS "C:/VulkanSDK/*/Bin")
list(SORT _SDK_BINS ORDER DESCENDING)   # newest SDK first
find_program(GLSLANG glslangValidator
    HINTS $ENV{VULKAN_SDK}/Bin $ENV{VULKAN_SDK}/bin ${_SDK_BINS}
    REQUIRED)
set(SHADER_OUT ${CMAKE_CURRENT_BINARY_DIR}/generated/shaders)
file(MAKE_DIRECTORY ${SHADER_OUT})
set(SHADER_HEADERS)
foreach(SRC gbuffer.vert gbuffer.frag gbuffer_tex.frag composite.vert composite.frag downsample.frag pathtrace.comp)
    string(REPLACE "." "_" VAR ${SRC})
    set(OUT ${SHADER_OUT}/${VAR}.h)
    add_custom_command(
        OUTPUT ${OUT}
        COMMAND ${GLSLANG} -V --target-env vulkan1.3 --vn ${VAR} -o ${OUT} ${CMAKE_CURRENT_SOURCE_DIR}/cpp/shaders/${SRC}
        DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/cpp/shaders/${SRC}
        COMMENT "glslang ${SRC}")
    list(APPEND SHADER_HEADERS ${OUT})
endforeach()
add_custom_target(easy3d_shaders DEPENDS ${SHADER_HEADERS})

# --- Vendored third-party code (decision #4), built without our warning flags --------------------
add_library(easy3d_vk STATIC
    ${TP}/volk/volk.c
    ${TP}/vk-bootstrap/VkBootstrap.cpp
    cpp/src/vk/vma_impl.cpp)
target_include_directories(easy3d_vk SYSTEM PUBLIC
    ${TP}/Vulkan-Headers/include ${TP}/volk ${TP}/vma ${TP}/vk-bootstrap ${TP}/glm)
target_compile_definitions(easy3d_vk PUBLIC VK_NO_PROTOTYPES NOMINMAX WIN32_LEAN_AND_MEAN)
set_target_properties(easy3d_vk PROPERTIES POSITION_INDEPENDENT_CODE ON)
if(MSVC)
    target_compile_options(easy3d_vk PRIVATE /W0)
else()
    target_compile_options(easy3d_vk PRIVATE -w)
    target_link_libraries(easy3d_vk PUBLIC ${CMAKE_DL_LIBS})
endif()

# Basis Universal transcoder (KTX2 textures of the asset library)
add_library(easy3d_basisu STATIC
    ${TP}/basisu/transcoder/basisu_transcoder.cpp
    ${TP}/basisu/zstd/zstddeclib.c)
target_include_directories(easy3d_basisu SYSTEM PUBLIC ${TP}/basisu/transcoder)
set_target_properties(easy3d_basisu PROPERTIES POSITION_INDEPENDENT_CODE ON)
if(MSVC)
    target_compile_options(easy3d_basisu PRIVATE /W0)
else()
    target_compile_options(easy3d_basisu PRIVATE -w)
endif()

# Manifold (booleans) and xatlas (UV unwrapping), Phase 5 modeling
file(GLOB MANIFOLD_SRCS ${TP}/manifold/src/*.cpp)
add_library(easy3d_geom STATIC ${MANIFOLD_SRCS} ${TP}/xatlas/xatlas.cpp)
target_include_directories(easy3d_geom SYSTEM PUBLIC ${TP}/manifold/include ${TP}/xatlas)
target_compile_definitions(easy3d_geom PUBLIC MANIFOLD_PAR=-1)
set_target_properties(easy3d_geom PROPERTIES POSITION_INDEPENDENT_CODE ON)
if(MSVC)
    target_compile_options(easy3d_geom PRIVATE /W0 /bigobj)
else()
    target_compile_options(easy3d_geom PRIVATE -w)
endif()

# --- Engine code shared by the module and the tests ------------------------------------------------
# --- Jolt Physics (rigid bodies, decision #61): its own Jolt.cmake, no GPU compute backends, no
# debug renderer / profiler; the default instruction set (SSE2 on MSVC + Ninja) so it runs anywhere.
set(PHYSICS_REPO_ROOT ${TP}/jolt)
set(JPH_USE_DX12 OFF)
set(JPH_USE_VK OFF)
set(JPH_USE_MTL OFF)
set(JPH_USE_CPU_COMPUTE OFF)
set(JPH_BUILD_SHARED_LIBS OFF)
set(DEBUG_RENDERER_IN_DEBUG_AND_RELEASE OFF)
set(PROFILER_IN_DEBUG_AND_RELEASE OFF)
set(ENABLE_OBJECT_STREAM OFF)
set(FLOATING_POINT_EXCEPTIONS_ENABLED OFF)
set(GENERATE_DEBUG_SYMBOLS OFF)
include(${TP}/jolt/Jolt/Jolt.cmake)
set(CMAKE_CXX_STANDARD 20)   # Jolt.cmake sets 17 for everything after it
set_target_properties(Jolt PROPERTIES POSITION_INDEPENDENT_CODE ON)

add_library(easy3d_engine STATIC
    cpp/src/denoise.cpp
    cpp/src/flip.cpp
    cpp/src/geometry.cpp
    cpp/src/hdr.cpp
    cpp/src/light_tree.cpp
    cpp/src/physics.cpp
    cpp/src/ktx2.cpp
    cpp/src/vdb.cpp
    cpp/src/vdb_write.cpp
    cpp/src/volume_splat.cpp
    cpp/src/math.cpp
    cpp/src/mesh.cpp
    cpp/src/render_engine.cpp
    cpp/src/sculpt.cpp
    cpp/src/smoke.cpp
    cpp/src/human.cpp
    cpp/src/audio.cpp
    cpp/src/vk/vk_viewport.cpp)
add_dependencies(easy3d_engine easy3d_shaders)
target_link_libraries(easy3d_engine PRIVATE Jolt)
target_include_directories(easy3d_engine PUBLIC cpp/include PRIVATE ${CMAKE_CURRENT_BINARY_DIR}/generated)
target_link_libraries(easy3d_engine PUBLIC easy3d_vk PRIVATE easy3d_basisu easy3d_geom)
target_include_directories(easy3d_engine SYSTEM PRIVATE ${TP}/oidn/include)   # header only: the DLL loads at runtime
set_target_properties(easy3d_engine PROPERTIES POSITION_INDEPENDENT_CODE ON)

if(MSVC)
    set(EASY3D_WARNINGS /W4 /permissive- /external:W0)
else()
    set(EASY3D_WARNINGS -Wall -Wextra)
endif()
target_compile_options(easy3d_engine PRIVATE ${EASY3D_WARNINGS})

# --- The Python module ---------------------------------------------------------------------------
if(EASY3D_BUILD_MODULE)
    pybind11_add_module(_core cpp/bindings/module.cpp)
    target_link_libraries(_core PRIVATE easy3d_engine)
    target_compile_options(_core PRIVATE ${EASY3D_WARNINGS})
    # scikit-build-core installs into the wheel root; the module lands next to easy3d/
    install(TARGETS _core LIBRARY DESTINATION easy3d)
endif()

# --- C++ tests (decision #89): Catch2, vendored amalgamated --------------------------------------------
if(EASY3D_BUILD_TESTS)
    enable_testing()
    add_executable(easy3d_tests
        cpp/tests/test_math.cpp
        cpp/tests/test_vk_viewport.cpp
        cpp/tests/test_pathtracer.cpp cpp/tests/test_materials.cpp cpp/tests/test_vdb.cpp cpp/tests/test_geometry.cpp cpp/tests/test_sculpt.cpp cpp/tests/test_light_tree.cpp cpp/tests/test_physics.cpp cpp/tests/test_smoke.cpp cpp/tests/test_flip.cpp cpp/tests/test_human.cpp cpp/tests/test_audio.cpp
        ${TP}/catch2/catch_amalgamated.cpp)
    target_include_directories(easy3d_tests SYSTEM PRIVATE ${TP}/catch2)
    target_link_libraries(easy3d_tests PRIVATE easy3d_engine)
    target_compile_definitions(easy3d_tests PRIVATE EASY3D_OIDN_DIR="${TP}/oidn/bin"
                                                    EASY3D_SOURCE_DIR="${CMAKE_CURRENT_SOURCE_DIR}")
    add_test(NAME easy3d_tests COMMAND easy3d_tests --reporter console)
    set_tests_properties(easy3d_tests PROPERTIES SKIP_RETURN_CODE 4)
endif()
