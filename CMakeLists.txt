cmake_minimum_required(VERSION 3.20)
project(easy3d_core LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)
find_package(pybind11 CONFIG REQUIRED)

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
foreach(SRC gbuffer.vert gbuffer.frag composite.vert composite.frag downsample.frag)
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

# --- The Python module ---------------------------------------------------------------------------
pybind11_add_module(_core
    cpp/bindings/module.cpp
    cpp/src/math.cpp
    cpp/src/mesh.cpp
    cpp/src/render_engine.cpp
    cpp/src/synth.cpp
    cpp/src/vk/vk_viewport.cpp
)
add_dependencies(_core easy3d_shaders)
target_include_directories(_core PRIVATE cpp/include ${CMAKE_CURRENT_BINARY_DIR}/generated)
target_link_libraries(_core PRIVATE easy3d_vk)

if(MSVC)
    target_compile_options(_core PRIVATE /W4 /permissive- /external:W0)
else()
    target_compile_options(_core PRIVATE -Wall -Wextra)
endif()

# scikit-build-core installs into the wheel root; the module lands next to easy3d/
install(TARGETS _core LIBRARY DESTINATION easy3d)
