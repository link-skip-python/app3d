// Offscreen Vulkan viewport renderer (Phase 2, decisions #1, #12, #21, #22, #23).
//
// PySide6 ships no QVulkanInstance / QVulkanWindow, so instead of presenting to a Qt surface the
// viewport renders offscreen and reads the final image back; Python draws it as a QImage and
// paints the 2D overlays (gizmo, nav gizmo, HUD) on top. Agent screenshots keep working because
// the frame ends up in the widget like any other paint.
//
// Pipeline: G-buffer pass (albedo+metallic, world normal+roughness, emission, object ID, depth),
// then a fullscreen composite pass (Solid studio lighting or Material Preview PBR, background,
// depth-aware grid, selection outline from the ID buffer), then a supersample resolve.
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "easy3d/math.hpp"

namespace easy3d {

enum DrawFlags : uint32_t { FLAG_SELECTED = 1, FLAG_ACTIVE = 2 };

enum class ShadingMode : int { Solid = 0, Material = 1, Rendered = 2 };

struct DrawItem {
    uint32_t mesh_key = 0;
    Mat4 model;
    Vec3 color{0.8, 0.8, 0.8};   // display-space (sRGB) base colour
    double metallic = 0.0;
    double roughness = 0.5;
    Vec3 emission{0, 0, 0};      // linear, already multiplied by strength
    uint32_t object_id = 0;      // 1..0xFFFFFF, 0 = background
    uint32_t flags = 0;          // DrawFlags
};

struct ViewportSettings {
    bool show_grid = true;
    bool show_overlays = true;
    double grid_fade = 60.0;            // metres from the camera where the grid fades out
    int supersample = 2;                // anti-aliasing: render N x N samples per pixel (1 = off, max 4)
    int shading = 0;                    // ShadingMode
    Vec3 bg_top{0.235, 0.235, 0.235};   // Solid / Rendered background gradient (display space)
    Vec3 bg_bottom{0.165, 0.165, 0.165};
    // Material Preview / Rendered lighting (linear). Stand-in for an HDRI until EXR loading exists.
    double exposure = 1.0;
    Vec3 sun_dir{0.45, -0.35, 0.82};    // world space, towards the light
    double sun_strength = 2.6;
    Vec3 sky_zenith{0.36, 0.45, 0.62};
    Vec3 sky_horizon{0.78, 0.80, 0.82};
    Vec3 ground{0.20, 0.19, 0.18};
    bool show_environment = true;       // Material Preview: environment as background
};

struct PassImage {
    int width = 0, height = 0;
    std::vector<uint8_t> rgba;   // visualised, RGBA8, top row first
    double min_value = 0.0, max_value = 0.0;   // depth: distance range in metres
};

class VulkanViewport {
public:
    VulkanViewport();   // throws std::runtime_error when no Vulkan 1.3 device is available
    ~VulkanViewport();
    VulkanViewport(const VulkanViewport&) = delete;
    VulkanViewport& operator=(const VulkanViewport&) = delete;

    std::string device_name() const;
    bool ray_tracing_supported() const;

    // smooth_angle_deg <= 0: flat; otherwise faces meeting at less than this angle share smooth
    // normals (auto smooth; 180 = fully smooth). Polygons are fan-triangulated.
    void upload_mesh(uint32_t key, const std::vector<Vec3>& verts, const std::vector<std::vector<int>>& faces,
                     double smooth_angle_deg = 0.0);
    void remove_mesh(uint32_t key);
    bool has_mesh(uint32_t key) const;
    void clear_meshes();

    // view/proj use the Python conventions (row-major, column vectors, OpenGL clip space).
    // Writes width*height*4 RGBA8 bytes, top row first.
    void render(int width, int height, const Mat4& view, const Mat4& proj, const std::vector<DrawItem>& items,
                const ViewportSettings& settings, std::vector<uint8_t>& out);

    // Raw ID-buffer value (object_id | flags << 24) of the last rendered frame; 0 = nothing.
    uint32_t pick(int x, int y);

    // A G-buffer pass of the last frame, at the internal (supersampled) resolution, visualised:
    // "depth" (near = white), "normal" (world, 0.5 + 0.5 n), "albedo", "id" (id_color per object),
    // "material" (r = metallic, g = roughness, b = emission).
    PassImage read_pass(const std::string& name);

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

// Stable display colour for an object ID in the "id" pass.
void id_color(uint32_t id, uint8_t rgb[3]);

}  // namespace easy3d
