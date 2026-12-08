// Headless Vulkan viewport: renders a real frame, so this needs a Vulkan 1.3 device. On machines
// without one (CI without lavapipe) the tests are skipped, not failed.
#include <catch_amalgamated.hpp>

#include <stdexcept>

#include "easy3d/math.hpp"
#include "easy3d/vk_viewport.hpp"

using namespace easy3d;

namespace {
VulkanViewport* viewport() {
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
    return vp.get();
}

void cube_scene(VulkanViewport& vp, std::vector<DrawItem>& items, Mat4& view, Mat4& proj) {
    std::vector<Vec3> v{{-1, -1, -1}, {1, -1, -1}, {1, 1, -1}, {-1, 1, -1},
                        {-1, -1, 1},  {1, -1, 1},  {1, 1, 1},  {-1, 1, 1}};
    std::vector<std::vector<int>> f{{0, 3, 2, 1}, {4, 5, 6, 7}, {0, 1, 5, 4},
                                    {1, 2, 6, 5}, {2, 3, 7, 6}, {3, 0, 4, 7}};
    vp.upload_mesh(7, v, f, 30.0);
    DrawItem it;
    it.mesh_key = 7;
    it.object_id = 42;
    it.flags = FLAG_SELECTED | FLAG_ACTIVE;
    it.color = {0.8, 0.2, 0.2};
    items = {it};
    view = Mat4::look_at({4, -6, 3}, {0, 0, 0}, {0, 0, 1});
    proj = Mat4::perspective(40, 4.0 / 3.0, 0.1, 100);
}
}  // namespace

TEST_CASE("render and pick", "[vulkan]") {
    VulkanViewport* vp = viewport();
    if (!vp) SKIP("no Vulkan 1.3 device");
    std::vector<DrawItem> items;
    Mat4 view, proj;
    cube_scene(*vp, items, view, proj);
    ViewportSettings s;
    s.supersample = 2;
    std::vector<uint8_t> rgba;
    vp->render(160, 120, view, proj, items, s, rgba);
    REQUIRE(rgba.size() == 160u * 120u * 4u);

    uint32_t centre = vp->pick(80, 60);
    REQUIRE((centre & 0xFFFFFFu) == 42u);
    REQUIRE((centre >> 24) == (FLAG_SELECTED | FLAG_ACTIVE));
    REQUIRE(vp->pick(2, 2) == 0u);              // background corner

    // the cube is red-ish in the middle, the background grey in the corner
    const uint8_t* mid = &rgba[(60 * 160 + 80) * 4];
    const uint8_t* corner = &rgba[(2 * 160 + 2) * 4];
    REQUIRE(int(mid[0]) > int(mid[1]) + 20);
    REQUIRE(std::abs(int(corner[0]) - int(corner[1])) < 8);
}

TEST_CASE("depth pass reports metres", "[vulkan]") {
    VulkanViewport* vp = viewport();
    if (!vp) SKIP("no Vulkan 1.3 device");
    std::vector<DrawItem> items;
    Mat4 view, proj;
    cube_scene(*vp, items, view, proj);
    std::vector<uint8_t> rgba;
    vp->render(160, 120, view, proj, items, ViewportSettings{}, rgba);
    PassImage depth = vp->read_pass("depth");
    // camera is ~7.8 m from the cube centre: nearest corner a bit over 6 m away
    REQUIRE(depth.min_value > 5.0);
    REQUIRE(depth.min_value < 7.8);
    REQUIRE_THROWS(vp->read_pass("nonsense"));
}

TEST_CASE("mesh cache", "[vulkan]") {
    VulkanViewport* vp = viewport();
    if (!vp) SKIP("no Vulkan 1.3 device");
    vp->upload_mesh(99, {{0, 0, 0}, {1, 0, 0}, {0, 1, 0}}, {{0, 1, 2}});
    REQUIRE(vp->has_mesh(99));
    vp->remove_mesh(99);
    REQUIRE_FALSE(vp->has_mesh(99));
}
