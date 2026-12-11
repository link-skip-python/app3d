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
//
// Path tracing (Phase 4, decision #12): on GPUs with VK_KHR_ray_query, every uploaded mesh also
// gets a BLAS; path_trace() builds a TLAS from the draw items and accumulates samples
// progressively in a compute shader (cpp/shaders/pathtrace.comp).
#pragma once

#include <array>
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
    double alpha = 1.0;          // path tracer: opacity (stochastic transparency)
    uint32_t material = 0xFFFFFFFFu;   // path tracer: index into path_trace()'s materials; none = the
                                       // flat values above
    uint32_t texture = 0xFFFFFFFFu;    // raster view: image texture slot multiplying the base colour
                                       // (needs ray tracing support, which brings bindless textures)
    bool cutout = false;               // raster view: drop pixels where the texture's alpha is under 0.5
                                       // (hair cards, eyelashes, leaves)
};

// A path tracer material: the flat Principled values plus an optional node program (compiled by
// materials/compiler.py, interpreted by pathtrace.comp). Closure layout, 6 x vec4:
//   0 base colour (linear) rgb, metallic   1 emission rgb, roughness
//   2 ior, transmission, alpha, subsurface weight   3 subsurface radius rgb, subsurface scale
//   4 coat weight, coat roughness, -, -    5 -
struct PTMaterial {
    std::array<float, 24> closure{0.8f, 0.8f, 0.8f, 0.0f, 0, 0, 0, 0.5f, 1.5f, 0, 1.0f, 0,
                                  1.0f, 0.2f, 0.1f, 0.05f, 0, 0.03f, 0, 0, 0, 0, 0, 0};
    std::vector<uint32_t> program;   // 8 words per instruction; empty = flat closure
    bool alpha_program = false;      // the program computes alpha (textured cut-outs)
    // Volume inside the mesh: scattering rgb (1/m), anisotropy g | absorption rgb (1/m), flags (1 = has
    // a volume, 2 = no surface: the mesh only bounds it) | emission rgb, - | grid box min (object
    // space), density grid slot (-1 = homogeneous) | grid box max, emission grid slot (-1 = none) |
    // density majorant (the grid's max value), emission grid scale, -, -. Coefficients are per unit
    // density; grids (set_volume_grid) multiply them.
    std::array<float, 24> volume{0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -1, 1, 1, 1, -1, 1, 1, 0, 0};
};

enum class LightType : int { Point = 0, Sun = 1, Spot = 2, Area = 3 };

// A light in Blender's units. The path tracer converts them: point / spot intensity = power / 4pi
// W/sr, area radiance = power / (pi * area), sun irradiance = power (W/m^2).
struct Light {
    int type = 0;                     // LightType
    Vec3 position{0, 0, 0};
    Vec3 direction{0, 0, -1};         // where the light points (sun, spot, area); unit
    Vec3 color{1, 1, 1};              // linear
    double power = 1000.0;            // W; sun: strength in W/m^2
    double radius = 0.1;              // point / spot: soft shadow radius (m)
    double angle = 0.526;             // sun: angular diameter (degrees)
    double spot_size = 45.0;          // spot: full cone angle (degrees)
    double spot_blend = 0.15;
    Vec3 axis_u{1, 0, 0}, axis_v{0, 1, 0};   // area: unit edge directions
    double size_x = 1.0, size_y = 1.0;       // area: rectangle size (m)
};

struct PathTraceSettings {
    int samples = 1;                  // samples per pixel to add in this call
    int max_samples = 1024;           // stop accumulating at this count
    int max_bounces = 8;
    double clamp_indirect = 10.0;     // 0 = off
    double exposure = 0.0;            // stops
    int view_transform = 1;           // 0 Standard (sRGB), 1 AgX
    bool transparent = false;         // film: background alpha 0
    double adaptive_threshold = 0.01; // 0 = off
    int adaptive_min_samples = 16;
    double aperture = 0.0;            // depth of field: lens radius (m), 0 = pinhole
    double focus_distance = 10.0;
    Vec3 world_color{0.05, 0.05, 0.05};   // linear, uniform world when no HDRI is loaded
    double env_strength = 1.0;
    double env_rotation = 0.0;        // degrees around Z
    bool outline = true;              // selection outline from the last render()'s ID buffer
    uint32_t seed = 0;
    // With reset: rebuild the scene (e.g. objects moved to the next shutter time for motion
    // blur) but keep adding to the accumulation instead of starting over.
    bool keep_accumulation = false;
};

struct PathTraceResult {
    std::vector<uint8_t> rgba;        // width*height*4, top row first, display encoded
    int samples = 0;                  // samples per pixel so far (upper bound with adaptive sampling)
    uint32_t active_pixels = 0;       // pixels that still took samples in this call (0 = converged)
};

struct PathTraceAovs {
    int width = 0, height = 0, samples = 0;
    std::vector<float> color, albedo, normal;   // rgb per pixel, top row first
    std::vector<float> alpha;                   // coverage per pixel (0 where the film is transparent)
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
    // uvs: 2 floats per face corner, in face order (empty = no UVs).
    // colors: colour attribute, 4 floats (sRGB rgb, alpha) per face corner (empty = white). The
    // raster view multiplies the base colour by it; the path tracer reads it via OP_COORD mode 6.
    void upload_mesh(uint32_t key, const std::vector<Vec3>& verts, const std::vector<std::vector<int>>& faces,
                     double smooth_angle_deg = 0.0, const std::vector<float>& uvs = {},
                     const std::vector<float>& colors = {});
    void remove_mesh(uint32_t key);
    bool has_mesh(uint32_t key) const;
    void clear_meshes();

    // view/proj use the Python conventions (row-major, column vectors, OpenGL clip space).
    // Writes width*height*4 RGBA8 bytes, top row first.
    void render(int width, int height, const Mat4& view, const Mat4& proj, const std::vector<DrawItem>& items,
                const ViewportSettings& settings, std::vector<uint8_t>& out);

    // Raw ID-buffer value (object_id | flags << 24) of the last rendered frame; 0 = nothing.
    uint32_t pick(int x, int y);

    // -- path tracer (needs ray_tracing_supported()) --------------------------------------------
    // Adds settings.samples samples per pixel to the accumulation and returns the image. reset
    // (or a new size) starts over: pass it whenever the camera, the items, the lights or the
    // world changed. view/proj as for render().
    PathTraceResult path_trace(int width, int height, const Mat4& view, const Mat4& proj,
                               const std::vector<DrawItem>& items, const std::vector<Light>& lights,
                               const PathTraceSettings& settings, bool reset,
                               const std::vector<PTMaterial>& materials = {});
    // The accumulated image and the denoiser guides (first-hit albedo, world normal) as averaged
    // float rgb, and showing a (denoised) float image through the last call's view transform.
    PathTraceAovs read_aovs();
    PathTraceResult display(const std::vector<float>& rgb, const PathTraceSettings& settings);
    // Image textures for node programs, by slot (0..4095). RGBA8, top row first; srgb = colour data.
    void set_texture(uint32_t slot, int width, int height, const std::vector<uint8_t>& rgba, bool srgb);
    void remove_texture(uint32_t slot);
    static constexpr uint32_t MAX_TEXTURES = 4096;
    // Volume grids (OpenVDB density, temperature...): a dense nx*ny*nz block, x fastest, sampled
    // trilinearly inside the material's grid box.
    void set_volume_grid(uint32_t slot, int nx, int ny, int nz, const std::vector<float>& values);
    void remove_volume_grid(uint32_t slot);
    static constexpr uint32_t MAX_GRIDS = 64;
    // Equirectangular HDRI (linear RGB, width*height*3 floats, top row first), importance sampled.
    void set_environment(int width, int height, const std::vector<float>& rgb);
    void load_environment(const std::string& hdr_path);   // Radiance .hdr
    void clear_environment();
    bool has_environment() const;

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
