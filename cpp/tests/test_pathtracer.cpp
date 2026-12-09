// Path tracer (Phase 4): HDR loading and sampling tables run everywhere; the rendering tests need a
// GPU with ray queries and are skipped without one (they check radiometry against closed forms).
#include <catch_amalgamated.hpp>

#include <cmath>
#include <memory>
#include <stdexcept>
#include <string>

#include "easy3d/hdr.hpp"
#include "easy3d/math.hpp"
#include "easy3d/vk_viewport.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

std::vector<unsigned char> hdr_bytes(const std::string& header, const std::vector<unsigned char>& pixels) {
    std::vector<unsigned char> out(header.begin(), header.end());
    out.insert(out.end(), pixels.begin(), pixels.end());
    return out;
}

VulkanViewport* rt_viewport() {
    static std::unique_ptr<VulkanViewport> vp;
    static bool tried = false;
    if (!tried) {
        tried = true;
        try {
            vp = std::make_unique<VulkanViewport>();
        } catch (const std::exception& e) {
            WARN("No Vulkan device: " << e.what());
        }
    }
    return vp && vp->ray_tracing_supported() ? vp.get() : nullptr;
}

double srgb_to_linear(double c) { return c <= 0.04045 ? c / 12.92 : std::pow((c + 0.055) / 1.055, 2.4); }

double pixel_linear(const PathTraceResult& r, int w, int x, int y, int c = 0) {
    return srgb_to_linear(r.rgba[(static_cast<size_t>(y) * w + x) * 4 + c] / 255.0);
}

// Average linear value of channel c over a centred square of (2k+1)^2 pixels.
double centre_linear(const PathTraceResult& r, int w, int h, int k = 2, int c = 0) {
    double sum = 0;
    for (int y = h / 2 - k; y <= h / 2 + k; ++y)
        for (int x = w / 2 - k; x <= w / 2 + k; ++x) sum += pixel_linear(r, w, x, y, c);
    return sum / ((2 * k + 1) * (2 * k + 1));
}

// A 20 m x 20 m floor at z = 0 seen from straight above.
void floor_scene(VulkanViewport& vp, std::vector<DrawItem>& items, Mat4& view, Mat4& proj, Vec3 color) {
    vp.upload_mesh(900, {{-10, -10, 0}, {10, -10, 0}, {10, 10, 0}, {-10, 10, 0}}, {{0, 1, 2, 3}}, 0.0);
    DrawItem it;
    it.mesh_key = 900;
    it.object_id = 1;
    it.color = color;
    it.roughness = 1.0;
    items = {it};
    view = Mat4::look_at({0, 0, 5}, {0, 0, 0}, {0, 1, 0});
    proj = Mat4::perspective(30, 1.0, 0.1, 100);
}

PathTraceSettings standard(int samples) {
    PathTraceSettings s;
    s.samples = samples;
    s.max_samples = 100000;
    s.view_transform = 0;   // Standard: pixel = sRGB(radiance)
    s.adaptive_threshold = 0.0;
    s.clamp_indirect = 0.0;
    s.outline = false;
    s.world_color = {0, 0, 0};
    return s;
}

}  // namespace

TEST_CASE("HDR files decode (flat and RLE scanlines)", "[hdr]") {
    // 2 x 1 flat: (1, 0.5, 0.25) and black. RGBE: mantissas 128/64/32 with exponent 129.
    auto img = decode_hdr(hdr_bytes("#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 1 +X 2\n",
                                    {128, 64, 32, 129, 0, 0, 0, 0}));
    REQUIRE(img.width == 2);
    REQUIRE(img.height == 1);
    CHECK(img.rgb[0] == Approx(1.0).epsilon(0.01));
    CHECK(img.rgb[1] == Approx(0.5).epsilon(0.01));
    CHECK(img.rgb[2] == Approx(0.25).epsilon(0.02));
    CHECK(img.rgb[3] == 0.0f);

    // 8 x 1 new-style RLE: each channel is one run of 8.
    std::vector<unsigned char> rle = {2, 2, 0, 8};
    for (unsigned char v : {128, 128, 128, 130}) {
        rle.push_back(128 + 8);
        rle.push_back(v);
    }
    auto img2 = decode_hdr(hdr_bytes("#?RADIANCE\n\n-Y 1 +X 8\n", rle));
    REQUIRE(img2.rgb.size() == 24u);
    for (float v : img2.rgb) CHECK(v == Approx(2.0).epsilon(0.01));

    CHECK_THROWS(decode_hdr(hdr_bytes("#?RADIANCE\n\n+Y 1 +X 2\n", {0, 0, 0, 0, 0, 0, 0, 0})));
    CHECK_THROWS(decode_hdr(hdr_bytes("#?RADIANCE\n\n-Y 1 +X 2\n", {1, 2, 3})));
    CHECK_THROWS(decode_hdr(hdr_bytes("P6\n", {})));
}

TEST_CASE("environment sampling tables", "[hdr]") {
    const int w = 16, h = 8;
    std::vector<float> rgb(static_cast<size_t>(w) * h * 3, 0.1f);
    for (int c = 0; c < 3; ++c) rgb[(3 * w + 5) * 3 + c] = 100.0f;   // a "sun"
    EnvSampling s = build_env_sampling(w, h, rgb);
    REQUIRE(s.marginal.size() == static_cast<size_t>(h + 1));
    REQUIRE(s.conditional.size() == static_cast<size_t>(h * (w + 1)));
    CHECK(s.marginal.front() == 0.0f);
    CHECK(s.marginal.back() == 1.0f);
    double total = 0;
    for (float p : s.pdf) total += p;
    CHECK(total / (w * h) == Approx(1.0).epsilon(1e-4));   // pdf integrates to 1 over (u, v)
    const float sun = s.pdf[3 * w + 5];
    for (float p : s.pdf) CHECK(p <= sun);
    // The 3x3 neighbourhood shares the sun's weight (it covers the bilinear fringe).
    CHECK(s.pdf[3 * w + 6] == Approx(sun));
    CHECK(s.pdf[2 * w + 5] == Approx(sun * std::sin(3.14159265 * 2.5 / h) / std::sin(3.14159265 * 3.5 / h)));
    CHECK(s.pdf[6 * w + 12] < sun * 0.01);
    for (int y = 0; y < h; ++y)
        for (int x = 0; x < w; ++x) CHECK(s.conditional[y * (w + 1) + x] <= s.conditional[y * (w + 1) + x + 1]);
    CHECK_THROWS(build_env_sampling(w, h, std::vector<float>(5)));
}

TEST_CASE("path tracer: uniform world is seen unchanged", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    PathTraceSettings s = standard(4);
    s.world_color = {0.5, 0.25, 0.125};
    Mat4 view = Mat4::look_at({0, 0, 5}, {0, 0, 0}, {0, 1, 0});
    Mat4 proj = Mat4::perspective(30, 1.0, 0.1, 100);
    auto r = vp->path_trace(32, 32, view, proj, {}, {}, s, true);
    REQUIRE(r.rgba.size() == 32u * 32u * 4u);
    CHECK(r.samples == 4);
    CHECK(pixel_linear(r, 32, 7, 9, 0) == Approx(0.5).margin(0.01));
    CHECK(pixel_linear(r, 32, 7, 9, 1) == Approx(0.25).margin(0.01));
    CHECK(pixel_linear(r, 32, 7, 9, 2) == Approx(0.125).margin(0.01));
    CHECK(r.rgba[3] == 255);

    s.transparent = true;
    r = vp->path_trace(32, 32, view, proj, {}, {}, s, true);
    CHECK(r.rgba[3] == 0);   // film transparent: background alpha 0
}

TEST_CASE("path tracer: diffuse floor under a uniform sky reflects its albedo", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.8, 0.8, 0.8});
    PathTraceSettings s = standard(256);
    s.world_color = {1, 1, 1};
    auto r = vp->path_trace(48, 48, view, proj, items, {}, s, true);
    // Lambert under L = 1 from the whole hemisphere: L_out = albedo (+ a little specular, - Fresnel)
    const double albedo = srgb_to_linear(0.8);
    CHECK(centre_linear(r, 48, 48) == Approx(albedo).epsilon(0.08));
}

TEST_CASE("path tracer: point light follows the inverse square law", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    Light l;
    l.type = static_cast<int>(LightType::Point);
    l.position = {0, 0, 2};
    l.power = 100.0;
    l.radius = 0.0;
    PathTraceSettings s = standard(64);
    s.max_bounces = 0;
    auto r = vp->path_trace(48, 48, view, proj, items, {l}, s, true);
    const double kPi = 3.14159265358979;
    const double E = l.power / (4 * kPi) / 4.0;          // intensity / d^2
    const double expected = srgb_to_linear(0.5) / kPi * E;   // Lambert
    CHECK(centre_linear(r, 48, 48, 1) == Approx(expected).epsilon(0.1));

    // Soft (radius 0.25) lights deliver nearly the same irradiance from 2 m away.
    l.radius = 0.25;
    r = vp->path_trace(48, 48, view, proj, items, {l}, s, true);
    CHECK(centre_linear(r, 48, 48, 1) == Approx(expected).epsilon(0.1));
}

TEST_CASE("path tracer: many lights are picked by what they deliver", "[pathtracer]") {
    // One lamp 2 m above the floor and 40 dim ones 50 m away. Picking uniformly, 40 of 41 shadow rays
    // would go to lights that barely matter and 4 samples would leave the floor speckled; picked by
    // estimated contribution, every pixel is close to the exact irradiance already.
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    const double kPi = 3.14159265358979;
    std::vector<Light> lights;
    Light near_lamp;
    near_lamp.type = static_cast<int>(LightType::Point);
    near_lamp.position = {0, 0, 2};
    near_lamp.power = 100.0;
    lights.push_back(near_lamp);
    double E = near_lamp.power / (4 * kPi) / 4.0;
    for (int i = 0; i < 40; ++i) {
        Light l = near_lamp;
        const double a = 2 * kPi * i / 40;
        l.position = {50 * std::cos(a), 50 * std::sin(a), 2};
        l.power = 50.0;
        lights.push_back(l);
        const double d2 = 2500.0 + 4.0;
        E += l.power / (4 * kPi) / d2 * (2.0 / std::sqrt(d2));
    }
    PathTraceSettings s = standard(4);
    s.max_bounces = 0;
    auto r = vp->path_trace(48, 48, view, proj, items, lights, s, true);
    const double expected = srgb_to_linear(0.5) / kPi * E;
    int off = 0;
    for (int y = 22; y <= 26; ++y)
        for (int x = 22; x <= 26; ++x)
            if (std::abs(pixel_linear(r, 48, x, y) - expected) > 0.06 * expected) ++off;
    CHECK(off == 0);
    CHECK(centre_linear(r, 48, 48, 2) == Approx(expected).epsilon(0.05));
}

TEST_CASE("path tracer: sun and area lights", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    const double kPi = 3.14159265358979;
    const double rho = srgb_to_linear(0.5);
    PathTraceSettings s = standard(64);
    s.max_bounces = 0;

    Light sun;
    sun.type = static_cast<int>(LightType::Sun);
    sun.direction = {0, 0, -1};
    sun.power = 2.0;
    auto r = vp->path_trace(48, 48, view, proj, items, {sun}, s, true);
    CHECK(centre_linear(r, 48, 48) == Approx(rho / kPi * 2.0).epsilon(0.1));

    // 2 m x 2 m area light 1 m above, radiance 0.5. On-axis form factor of a rectangle from four
    // corner rectangles with x = y = 1: F = 4 / (2 pi) * 2 * x / sqrt(1 + x^2) * atan(y / sqrt(1 + x^2)).
    Light area;
    area.type = static_cast<int>(LightType::Area);
    area.position = {0, 0, 1};
    area.direction = {0, 0, -1};
    area.size_x = area.size_y = 2.0;
    area.power = 4.0 * kPi * 0.5;   // radiance = power / (pi * area) = 0.5
    const double F = 4.0 / (2 * kPi) * 2.0 * (1 / std::sqrt(2.0)) * std::atan(1 / std::sqrt(2.0));
    s.samples = 256;
    // The camera looks through the light: lights are invisible to camera rays.
    r = vp->path_trace(48, 48, view, proj, items, {area}, s, true);
    CHECK(centre_linear(r, 48, 48) == Approx(rho * 0.5 * F).epsilon(0.1));
}

TEST_CASE("path tracer: emission, accumulation, adaptive stop and reset", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0, 0, 0});
    items[0].emission = {0.6, 0.3, 0.0};
    PathTraceSettings s = standard(2);
    auto r = vp->path_trace(32, 32, view, proj, items, {}, s, true);
    CHECK(centre_linear(r, 32, 32, 2, 0) == Approx(0.6).margin(0.02));
    CHECK(centre_linear(r, 32, 32, 2, 1) == Approx(0.3).margin(0.02));
    r = vp->path_trace(32, 32, view, proj, items, {}, s, false);
    CHECK(r.samples == 4);
    CHECK(r.active_pixels == 32u * 32u);

    // A noise-free image converges after the minimum sample count.
    s.adaptive_threshold = 0.01;
    s.adaptive_min_samples = 8;
    s.samples = 16;
    r = vp->path_trace(32, 32, view, proj, items, {}, s, true);
    r = vp->path_trace(32, 32, view, proj, items, {}, s, false);
    CHECK(r.active_pixels == 0u);

    s.max_samples = 3;
    r = vp->path_trace(32, 32, view, proj, items, {}, s, true);
    CHECK(r.samples == 3);
}

TEST_CASE("path tracer: a rebuilt scene can keep the accumulation (motion blur)", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0, 0, 0});
    items[0].emission = {1.0, 0.0, 0.0};
    PathTraceSettings s = standard(4);
    auto r = vp->path_trace(32, 32, view, proj, items, {}, s, true);
    // the "next shutter time": the floor glows green instead; half the samples see each
    items[0].emission = {0.0, 1.0, 0.0};
    s.keep_accumulation = true;
    r = vp->path_trace(32, 32, view, proj, items, {}, s, true);
    CHECK(r.samples == 8);
    CHECK(centre_linear(r, 32, 32, 2, 0) == Approx(0.5).margin(0.02));
    CHECK(centre_linear(r, 32, 32, 2, 1) == Approx(0.5).margin(0.02));
    s.keep_accumulation = false;   // a plain reset still starts over
    r = vp->path_trace(32, 32, view, proj, items, {}, s, true);
    CHECK(r.samples == 4);
    CHECK(centre_linear(r, 32, 32, 2, 0) == Approx(0.0).margin(0.02));
}

TEST_CASE("path tracer: HDRI environment", "[pathtracer]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    // Upper half white (L = 1), lower half black: a floor sees the full upper hemisphere.
    const int w = 64, h = 32;
    std::vector<float> rgb(static_cast<size_t>(w) * h * 3, 0.0f);
    for (int y = 0; y < h / 2; ++y)
        for (int x = 0; x < w * 3; ++x) rgb[static_cast<size_t>(y) * w * 3 + x] = 1.0f;
    vp->set_environment(w, h, rgb);
    REQUIRE(vp->has_environment());
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.8, 0.8, 0.8});
    PathTraceSettings s = standard(256);
    s.env_strength = 1.0;
    auto r = vp->path_trace(48, 48, view, proj, items, {}, s, true);
    CHECK(centre_linear(r, 48, 48) == Approx(srgb_to_linear(0.8)).epsilon(0.08));
    vp->clear_environment();
    CHECK_FALSE(vp->has_environment());
}

namespace {
// Axis-aligned box from lo to hi, faces counter-clockwise seen from outside.
void upload_box(VulkanViewport& vp, uint64_t key, Vec3 lo, Vec3 hi) {
    std::vector<Vec3> v = {{lo.x, lo.y, lo.z}, {hi.x, lo.y, lo.z}, {hi.x, hi.y, lo.z}, {lo.x, hi.y, lo.z},
                           {lo.x, lo.y, hi.z}, {hi.x, lo.y, hi.z}, {hi.x, hi.y, hi.z}, {lo.x, hi.y, hi.z}};
    vp.upload_mesh(key, v, {{0, 3, 2, 1}, {4, 5, 6, 7}, {0, 1, 5, 4}, {2, 3, 7, 6}, {3, 0, 4, 7}, {1, 2, 6, 5}}, 0.0);
}

PTMaterial fog(Vec3 scatter, Vec3 absorb, double g = 0.0) {
    PTMaterial m;   // the grid fields keep their defaults: homogeneous
    const float v[8] = {static_cast<float>(scatter.x), static_cast<float>(scatter.y), static_cast<float>(scatter.z),
                        static_cast<float>(g), static_cast<float>(absorb.x), static_cast<float>(absorb.y),
                        static_cast<float>(absorb.z), 3.0f};
    std::copy(v, v + 8, m.volume.begin());
    return m;
}

// The same medium scaled by density grid `slot` covering the object-space box lo..hi.
PTMaterial gridded(PTMaterial m, uint32_t slot, Vec3 lo, Vec3 hi, float majorant) {
    m.volume[12] = static_cast<float>(lo.x);
    m.volume[13] = static_cast<float>(lo.y);
    m.volume[14] = static_cast<float>(lo.z);
    m.volume[15] = static_cast<float>(slot);
    m.volume[16] = static_cast<float>(hi.x);
    m.volume[17] = static_cast<float>(hi.y);
    m.volume[18] = static_cast<float>(hi.z);
    m.volume[20] = majorant;
    return m;
}
}  // namespace

TEST_CASE("path tracer: volumes absorb along camera and shadow rays (Beer-Lambert)", "[pathtracer][volume]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    upload_box(*vp, 901, {-10, -10, 1}, {10, 10, 2});   // 1 m slab between the camera and the floor
    DrawItem slab;
    slab.mesh_key = 901;
    slab.object_id = 2;
    slab.material = 0;
    items.push_back(slab);
    Light sun;
    sun.type = static_cast<int>(LightType::Sun);
    sun.direction = {0, 0, -1};
    sun.power = 2.0;
    PathTraceSettings s = standard(512);
    s.max_bounces = 0;
    const double kPi = 3.14159265358979;
    const double sigma = 0.7;
    auto r = vp->path_trace(48, 48, view, proj, items, {sun}, s, true,
                            {fog({0, 0, 0}, {sigma, sigma, sigma})});
    // camera ray and sun ray each cross 1 m
    const double expected = srgb_to_linear(0.5) / kPi * 2.0 * std::exp(-2 * sigma);
    CHECK(centre_linear(r, 48, 48, 3) == Approx(expected).epsilon(0.08));

    // chromatic absorption: red passes, blue is absorbed
    r = vp->path_trace(48, 48, view, proj, items, {sun}, s, true, {fog({0, 0, 0}, {0.0, 0.5, 2.0})});
    const double base = srgb_to_linear(0.5) / kPi * 2.0;
    CHECK(centre_linear(r, 48, 48, 3, 0) == Approx(base).epsilon(0.08));
    CHECK(centre_linear(r, 48, 48, 3, 1) == Approx(base * std::exp(-1.0)).epsilon(0.1));
    CHECK(centre_linear(r, 48, 48, 3, 2) < base * 0.05);
}

TEST_CASE("path tracer: a scattering-only medium under a uniform sky is invisible", "[pathtracer][volume]") {
    // White furnace for volumes: without absorption every path leaves the medium and sees the sky.
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    upload_box(*vp, 902, {-1, -1, -1}, {1, 1, 1});
    DrawItem box;
    box.mesh_key = 902;
    box.object_id = 1;
    box.material = 0;
    Mat4 view = Mat4::look_at({0, -6, 0}, {0, 0, 0}, {0, 0, 1});
    Mat4 proj = Mat4::perspective(20, 1.0, 0.1, 100);
    PathTraceSettings s = standard(256);
    s.world_color = {0.5, 0.5, 0.5};
    s.max_bounces = 256;
    for (double g : {0.0, 0.7}) {
        auto r = vp->path_trace(32, 32, view, proj, {box}, {}, s, true, {fog({3, 3, 3}, {0, 0, 0}, g)});
        CHECK(centre_linear(r, 32, 32, 3) == Approx(0.5).epsilon(0.05));
    }
    // with absorption the box goes dark
    auto r = vp->path_trace(32, 32, view, proj, {box}, {}, s, true, {fog({1, 1, 1}, {2, 2, 2})});
    CHECK(centre_linear(r, 32, 32, 3) < 0.25);
}

TEST_CASE("path tracer: density grids (delta and ratio tracking)", "[pathtracer][volume]") {
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    upload_box(*vp, 903, {-10, -10, 1}, {10, 10, 2});
    DrawItem slab;
    slab.mesh_key = 903;
    slab.object_id = 2;
    slab.material = 0;
    items.push_back(slab);
    Light sun;
    sun.type = static_cast<int>(LightType::Sun);
    sun.direction = {0, 0, -1};
    sun.power = 2.0;
    PathTraceSettings s = standard(512);
    s.max_bounces = 0;
    const double kPi = 3.14159265358979;
    const double base = srgb_to_linear(0.5) / kPi * 2.0;

    // a constant 0.5 grid with coefficient 1.4 = the homogeneous 0.7 slab
    vp->set_volume_grid(0, 4, 4, 4, std::vector<float>(64, 0.5f));
    auto r = vp->path_trace(48, 48, view, proj, items, {sun}, s, true,
                            {gridded(fog({0, 0, 0}, {1.4, 1.4, 1.4}), 0, {-10, -10, 1}, {10, 10, 2}, 0.5f)});
    CHECK(centre_linear(r, 48, 48, 3) == Approx(base * std::exp(-1.4)).epsilon(0.08));

    // left half empty, right half dense: the floor is lit and visible only on the left
    std::vector<float> half(64 * 4 * 4);
    for (size_t i = 0; i < half.size(); ++i) half[i] = (i % 64) >= 32 ? 3.0f : 0.0f;   // x >= 0 dense
    vp->set_volume_grid(1, 64, 4, 4, half);
    r = vp->path_trace(48, 48, view, proj, items, {sun}, s, true,
                       {gridded(fog({0, 0, 0}, {2, 2, 2}), 1, {-10, -10, 1}, {10, 10, 2}, 3.0f)});
    // the camera looks down with +x to the right: columns left of the centre see the empty half
    double left = 0, right = 0;
    for (int y = 20; y < 28; ++y) {
        left += pixel_linear(r, 48, 6, y);    // x ~ -0.7 m in the slab: 2+ texels from the split
        right += pixel_linear(r, 48, 42, y);
    }
    CHECK(left / 8 == Approx(base).epsilon(0.08));
    CHECK(right / 8 < base * 0.01);
    vp->remove_volume_grid(0);
    vp->remove_volume_grid(1);
}

TEST_CASE("path tracer: thousands of lights through the light BVH", "[pathtracer]") {
    // 40 x 40 lamps on a 3 m high ceiling grid, 0.5 m apart: past MAX_WEIGHTED the picks walk the
    // light tree. The floor's irradiance is summed exactly; 16 spp must already be close.
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    const double kPi = 3.14159265358979;
    std::vector<Light> lights;
    double E = 0;
    for (int i = 0; i < 40; ++i)
        for (int j = 0; j < 40; ++j) {
            Light l;
            l.type = static_cast<int>(LightType::Point);
            l.position = {(i - 19.5) * 0.5, (j - 19.5) * 0.5, 3.0};
            l.power = 2.0;
            l.radius = 0.02;
            lights.push_back(l);
            const double d2 = l.position.x * l.position.x + l.position.y * l.position.y + 9.0;
            E += l.power / (4 * kPi) / d2 * (3.0 / std::sqrt(d2));
        }
    PathTraceSettings s = standard(16);
    s.max_bounces = 0;
    auto r = vp->path_trace(48, 48, view, proj, items, lights, s, true);
    const double expected = srgb_to_linear(0.5) / kPi * E;
    CHECK(centre_linear(r, 48, 48, 4) == Approx(expected).epsilon(0.05));
}

TEST_CASE("path tracer: a big near area light is sampled by solid angle", "[pathtracer]") {
    // 4 m x 4 m at 0.5 m: area sampling would be noisy from the 1 / d^2 near the floor; by solid
    // angle only the receiver's cosine varies, and 4 spp over a few pixels land within 3%.
    VulkanViewport* vp = rt_viewport();
    if (!vp) SKIP("no Vulkan device with ray queries");
    vp->clear_environment();
    std::vector<DrawItem> items;
    Mat4 view, proj;
    floor_scene(*vp, items, view, proj, {0.5, 0.5, 0.5});
    const double kPi = 3.14159265358979;
    Light area;
    area.type = static_cast<int>(LightType::Area);
    area.position = {0, 0, 0.5};
    area.direction = {0, 0, -1};
    area.size_x = area.size_y = 4.0;
    area.power = 16.0 * kPi * 0.5;   // radiance 0.5
    // form factor from a point under the centre: four 2 x 2 corner rectangles at h = 0.5 (x = y = 4)
    const double x = 4.0, a = x / std::sqrt(1 + x * x);
    const double F = 4.0 / (2 * kPi) * 2.0 * a * std::atan(x / std::sqrt(1 + x * x));
    PathTraceSettings s = standard(4);
    s.max_bounces = 0;
    auto r = vp->path_trace(48, 48, view, proj, items, {area}, s, true);
    const double expected = srgb_to_linear(0.5) * 0.5 * F;
    CHECK(centre_linear(r, 48, 48) == Approx(expected).epsilon(0.03));
}
