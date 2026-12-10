// Path tracer materials (Phase 4): node programs, image textures, glass and subsurface
// scattering. Needs a GPU with ray queries; skipped without one. The furnace tests check that
// lossless materials under a uniform sky give the sky back (energy conservation).
#include <catch_amalgamated.hpp>
#include <array>
#include <cmath>
#include <string>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <vector>

#include "easy3d/denoise.hpp"
#include "easy3d/math.hpp"
#include "easy3d/vk_viewport.hpp"

using namespace easy3d;
using Catch::Approx;

namespace {

VulkanViewport* rt_vp() {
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

double lin(const PathTraceResult& r, int w, int x, int y, int c) {
    const double v = r.rgba[(static_cast<size_t>(y) * w + x) * 4 + c] / 255.0;
    return v <= 0.04045 ? v / 12.92 : std::pow((v + 0.055) / 1.055, 2.4);
}

double centre(const PathTraceResult& r, int w, int h, int c = 0, int k = 2) {
    double s = 0;
    for (int y = h / 2 - k; y <= h / 2 + k; ++y)
        for (int x = w / 2 - k; x <= w / 2 + k; ++x) s += lin(r, w, x, y, c);
    return s / ((2 * k + 1) * (2 * k + 1));
}

// Instruction builder matching materials/compiler.py.
struct Prog {
    std::vector<uint32_t> w;
    void op(uint32_t code, uint32_t mode, uint32_t dst, std::array<uint32_t, 4> src = {},
            std::array<uint32_t, 3> par = {}) {
        w.push_back(code | mode << 8 | dst << 16);
        for (uint32_t s : src) w.push_back(s);
        for (uint32_t p : par) w.push_back(p);
    }
    void constant(uint32_t dst, float a, float b, float c, float d) {
        w.push_back(1u | dst << 16);
        for (int i = 0; i < 3; ++i) w.push_back(0);
        for (float f : {a, b, c, d}) {
            uint32_t u;
            std::memcpy(&u, &f, 4);
            w.push_back(u);
        }
    }
};

PathTraceSettings furnace(int samples, double sky) {
    PathTraceSettings s;
    s.samples = samples;
    s.max_samples = 100000;
    s.max_bounces = 64;
    s.view_transform = 0;
    s.adaptive_threshold = 0.0;
    s.clamp_indirect = 0.0;
    s.outline = false;
    s.world_color = {sky, sky, sky};
    return s;
}

void cube(VulkanViewport& vp, uint32_t key) {
    vp.upload_mesh(key,
                   {{-1, -1, -1}, {1, -1, -1}, {1, 1, -1}, {-1, 1, -1}, {-1, -1, 1}, {1, -1, 1}, {1, 1, 1}, {-1, 1, 1}},
                   {{0, 3, 2, 1}, {4, 5, 6, 7}, {0, 1, 5, 4}, {2, 3, 7, 6}, {0, 4, 7, 3}, {1, 2, 6, 5}}, 0.0);
}

Mat4 top_view() { return Mat4::look_at({0, 0, 6}, {0, 0, 0}, {0, 1, 0}); }

}  // namespace

TEST_CASE("materials: clear glass under a uniform sky gives the sky back", "[pathtracer][materials]") {
    VulkanViewport* vp = rt_vp();
    if (!vp) SKIP("no GPU with ray queries");
    cube(*vp, 950);
    PTMaterial glass;
    glass.closure[0] = glass.closure[1] = glass.closure[2] = 1.0f;   // white tint
    glass.closure[7] = 0.0f;                                          // roughness
    glass.closure[9] = 1.0f;                                          // transmission
    DrawItem it;
    it.mesh_key = 950;
    it.object_id = 1;
    it.material = 0;
    const int W = 24, H = 24;
    auto r = vp->path_trace(W, H, top_view(), Mat4::perspective(20, 1.0, 0.1, 100), {it}, {}, furnace(1024, 0.5),
                            true, {glass});
    CHECK(centre(r, W, H) == Approx(0.5).epsilon(0.05));

    // a tinted glass absorbs: red passes, green and blue are mostly gone
    glass.closure[1] = glass.closure[2] = 0.1f;
    r = vp->path_trace(W, H, top_view(), Mat4::perspective(20, 1.0, 0.1, 100), {it}, {}, furnace(512, 0.5), true,
                       {glass});
    CHECK(centre(r, W, H, 0) == Approx(0.5).epsilon(0.08));
    CHECK(centre(r, W, H, 1) < 0.12);
}

TEST_CASE("materials: white subsurface scattering conserves energy", "[pathtracer][materials]") {
    VulkanViewport* vp = rt_vp();
    if (!vp) SKIP("no GPU with ray queries");
    // lavapipe (CI's software Vulkan) kills the process in the random walk about half the time,
    // whatever the sample count; GPUs run it fine.
    if (vp->device_name().find("llvmpipe") != std::string::npos) SKIP("subsurface random walk crashes lavapipe");
    cube(*vp, 951);
    PTMaterial skin;
    for (int c = 0; c < 3; ++c) skin.closure[c] = 1.0f;
    skin.closure[7] = 0.5f;
    skin.closure[11] = 1.0f;    // subsurface weight
    skin.closure[15] = 0.3f;    // scale: radius (1, .2, .1) * 0.3 m
    DrawItem it;
    it.mesh_key = 951;
    it.object_id = 1;
    it.material = 0;
    const int W = 24, H = 24;
    auto r = vp->path_trace(W, H, top_view(), Mat4::perspective(20, 1.0, 0.1, 100), {it}, {}, furnace(256, 0.5),
                            true, {skin});   // 25 pixels x 256: plenty, and light on lavapipe (CI)
    for (int c = 0; c < 3; ++c) CHECK(centre(r, W, H, c) == Approx(0.5).epsilon(0.08));
    // a dark subsurface colour absorbs
    for (int c = 0; c < 3; ++c) skin.closure[c] = 0.05f;
    r = vp->path_trace(W, H, top_view(), Mat4::perspective(20, 1.0, 0.1, 100), {it}, {}, furnace(128, 0.5), true,
                       {skin});
    CHECK(centre(r, W, H) < 0.15);
}

TEST_CASE("materials: node program samples an image texture through the UVs", "[pathtracer][materials]") {
    VulkanViewport* vp = rt_vp();
    if (!vp) SKIP("no GPU with ray queries");
    // floor with UVs 0..1 across it; texture 2 x 1: red | blue (linear data)
    vp->upload_mesh(952, {{-10, -10, 0}, {10, -10, 0}, {10, 10, 0}, {-10, 10, 0}}, {{0, 1, 2, 3}}, 0.0,
                    {0, 0, 1, 0, 1, 1, 0, 1});
    vp->set_texture(7, 2, 1, {255, 0, 0, 255, 0, 0, 255, 255}, false);
    Prog p;
    p.op(2, 0, 0);                              // r0 = uv
    p.op(3, 1, 1, {0, 0, 0, 0}, {7, 0, 0});     // r1 = texture 7 at r0, closest texel
    p.constant(10, 0, 0, 0, 0);                 // base black
    p.constant(2, 1, 0, 0, 0);
    p.op(12, 0, 11, {1 | 0 << 8, 1 | 1 << 8, 1 | 2 << 8, 2 | 0 << 8});   // emission = texture, roughness 1
    p.constant(12, 1.0f, 0, 1, 0);              // ior 1 (no specular), alpha 1
    p.constant(13, 1, 0.2f, 0.1f, 0.05f);
    p.constant(14, 0, 0.03f, 0, 0);
    p.op(2, 3, 15);                             // shading normal
    p.op(19, 0, 0, {10, 0, 0, 0});              // output r10..r15
    PTMaterial m;
    m.program = p.w;
    DrawItem it;
    it.mesh_key = 952;
    it.object_id = 1;
    it.material = 0;
    const int W = 32, H = 16;
    auto r = vp->path_trace(W, H, Mat4::look_at({0, 0, 5}, {0, 0, 0}, {0, 1, 0}),
                            Mat4::perspective(30, 2.0, 0.1, 100), {it}, {}, furnace(16, 0.0), true, {m});
    CHECK(lin(r, W, 8, 8, 0) == Approx(1.0).epsilon(0.02));   // left half (u < 0.5): red
    CHECK(lin(r, W, 8, 8, 2) < 0.02);
    CHECK(lin(r, W, 24, 8, 2) == Approx(1.0).epsilon(0.02));  // right half: blue
    CHECK(lin(r, W, 24, 8, 0) < 0.02);
    vp->remove_texture(7);
    CHECK_THROWS(vp->set_texture(VulkanViewport::MAX_TEXTURES, 1, 1, {0, 0, 0, 0}, true));
    CHECK_THROWS(vp->upload_mesh(953, {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}}, {{0, 1, 2}}, 0.0, {0, 0}));
}

TEST_CASE("materials: a program can cut out alpha", "[pathtracer][materials]") {
    VulkanViewport* vp = rt_vp();
    if (!vp) SKIP("no GPU with ray queries");
    vp->upload_mesh(954, {{-10, -10, 0}, {10, -10, 0}, {10, 10, 0}, {-10, 10, 0}}, {{0, 1, 2, 3}}, 0.0,
                    {0, 0, 1, 0, 1, 1, 0, 1});
    // alpha = 1 where u < 0.5 (math "less than"), emission white
    Prog p;
    p.op(2, 0, 0);                              // r0 = uv
    p.constant(1, 0.5f, 0, 0, 0);
    p.op(8, 10, 2, {0, 1, 0, 0});               // r2 = u < 0.5
    p.constant(10, 0, 0, 0, 0);
    p.constant(11, 1, 1, 1, 1);
    p.constant(3, 1.0f, 0, 0, 0);
    p.op(12, 0, 12, {3 | 0 << 8, 3 | 1 << 8, 2 | 0 << 8, 3 | 1 << 8});   // ior 1, transmission 0, alpha, sss 0
    p.constant(13, 1, 0.2f, 0.1f, 0.05f);
    p.constant(14, 0, 0.03f, 0, 0);
    p.op(2, 3, 15);
    p.op(19, 0, 0, {10, 0, 0, 0});
    PTMaterial m;
    m.program = p.w;
    m.alpha_program = true;
    DrawItem it;
    it.mesh_key = 954;
    it.object_id = 1;
    it.material = 0;
    const int W = 32, H = 16;
    PathTraceSettings s = furnace(16, 0.0);
    s.transparent = true;
    auto r = vp->path_trace(W, H, Mat4::look_at({0, 0, 5}, {0, 0, 0}, {0, 1, 0}),
                            Mat4::perspective(30, 2.0, 0.1, 100), {it}, {}, s, true, {m});
    CHECK(r.rgba[(8 * W + 8) * 4 + 3] == 255);   // left: opaque
    CHECK(r.rgba[(8 * W + 24) * 4 + 3] == 0);    // right: cut away
}

TEST_CASE("denoiser: AOVs, Open Image Denoise and the display pass", "[pathtracer][denoise]") {
    VulkanViewport* vp = rt_vp();
    if (!vp) SKIP("no GPU with ray queries");
    // a grey diffuse floor under a uniform sky, 2 samples: noisy
    vp->upload_mesh(960, {{-10, -10, 0}, {10, -10, 0}, {10, 10, 0}, {-10, 10, 0}}, {{0, 1, 2, 3}}, 0.0);
    PTMaterial grey;
    for (int c = 0; c < 3; ++c) grey.closure[c] = 0.5f;
    grey.closure[7] = 1.0f;
    DrawItem it;
    it.mesh_key = 960;
    it.object_id = 1;
    it.material = 0;
    // a point light makes per-pixel noise (a uniform sky alone would converge too fast)
    Light l;
    l.type = static_cast<int>(LightType::Point);
    l.position = {0, 0, 2};
    l.power = 300;
    l.radius = 1.5;
    const int W = 64, H = 64;
    PathTraceSettings st = furnace(2, 0.2);
    st.max_bounces = 2;
    vp->path_trace(W, H, top_view(), Mat4::perspective(30, 1.0, 0.1, 100), {it}, {l}, st, true, {grey});
    PathTraceAovs a = vp->read_aovs();
    REQUIRE(a.color.size() == static_cast<size_t>(W * H * 3));
    CHECK(a.samples == 2);
    const size_t mid = (H / 2 * W + W / 2) * 3;
    CHECK(a.albedo[mid] == Approx(0.5).epsilon(0.01));   // first-hit albedo, linear
    CHECK(a.normal[mid + 2] == Approx(1.0).epsilon(0.01));
    REQUIRE(a.alpha.size() == static_cast<size_t>(W * H));
    CHECK(a.alpha[H / 2 * W + W / 2] == Approx(1.0));   // opaque film

    std::unique_ptr<Denoiser> dn;
    try {
        dn = std::make_unique<Denoiser>(EASY3D_OIDN_DIR);
    } catch (const std::exception& e) {
        SKIP(std::string("Open Image Denoise unavailable: ") + e.what());
    }
    auto rough = [&](const std::vector<float>& img) {   // mean |pixel - right neighbour| in the centre
        double d = 0;
        int n = 0;
        for (int y = 16; y < 48; ++y)
            for (int x = 16; x < 47; ++x, ++n) d += std::abs(img[(y * W + x) * 3] - img[(y * W + x + 1) * 3]);
        return d / n;
    };
    auto mean = [&](const std::vector<float>& img) {
        double m = 0;
        for (size_t i = 0; i < img.size(); i += 3) m += img[i];
        return m / (img.size() / 3);
    };
    std::vector<float> out = dn->denoise(W, H, a.color, a.albedo, a.normal, 2);
    CHECK(rough(out) < 0.3 * rough(a.color));
    CHECK(mean(out) == Approx(mean(a.color)).epsilon(0.1));
    PathTraceResult shown = vp->display(out, st);
    CHECK(shown.rgba.size() == static_cast<size_t>(W * H * 4));
    CHECK(shown.samples == 2);
    CHECK_THROWS(vp->display({1.0f}, st));
    WARN("denoiser device: " << dn->device());
}
