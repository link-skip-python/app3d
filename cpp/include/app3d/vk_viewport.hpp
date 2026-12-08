// Offscreen Vulkan viewport renderer (Phase 2, decisions #1, #21, #22, #23).
//
// PySide6 ships no QVulkanInstance / QVulkanWindow, so instead of presenting to a Qt surface the
// viewport renders offscreen and reads the final image back; Python draws it as a QImage and
// paints the 2D overlays (gizmo, nav gizmo, HUD) on top. Agent screenshots keep working because
// the frame ends up in the widget like any other paint.
//
// Pipeline: G-buffer pass (albedo, view-space normal, object ID, depth) then a fullscreen composite
// pass (studio lighting, background, depth-aware grid, selection outline from the ID buffer).
#pragma once

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

#include "app3d/math.hpp"

namespace app3d {

enum DrawFlags : uint32_t { FLAG_SELECTED = 1, FLAG_ACTIVE = 2 };

struct DrawItem {
    uint32_t mesh_key = 0;
    Mat4 model;
    Vec3 color{0.8, 0.8, 0.8};
    uint32_t object_id = 0;   // 1..0xFFFFFF, 0 = background
    uint32_t flags = 0;       // DrawFlags
};

struct ViewportSettings {
    bool show_grid = true;
    bool show_overlays = true;
    double grid_fade = 60.0;            // metres from the camera where the grid fades out
    int supersample = 2;                // anti-aliasing: render N x N samples per pixel (1 = off, max 4)
    Vec3 bg_top{0.235, 0.235, 0.235};
    Vec3 bg_bottom{0.165, 0.165, 0.165};
};

class VulkanViewport {
public:
    VulkanViewport();   // throws std::runtime_error when no Vulkan 1.3 device is available
    ~VulkanViewport();
    VulkanViewport(const VulkanViewport&) = delete;
    VulkanViewport& operator=(const VulkanViewport&) = delete;

    std::string device_name() const;
    bool ray_tracing_supported() const;

    // Flat-shaded upload; polygons are fan-triangulated.
    void upload_mesh(uint32_t key, const std::vector<Vec3>& verts, const std::vector<std::vector<int>>& faces);
    void remove_mesh(uint32_t key);
    bool has_mesh(uint32_t key) const;
    void clear_meshes();

    // view/proj use the Python conventions (row-major, column vectors, OpenGL clip space).
    // Writes width*height*4 RGBA8 bytes, top row first.
    void render(int width, int height, const Mat4& view, const Mat4& proj, const std::vector<DrawItem>& items,
                const ViewportSettings& settings, std::vector<uint8_t>& out);

    // Raw ID-buffer value (object_id | flags << 24) of the last rendered frame; 0 = nothing.
    uint32_t pick(int x, int y);

private:
    struct Impl;
    std::unique_ptr<Impl> impl_;
};

}  // namespace app3d
