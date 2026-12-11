// Offscreen Vulkan deferred viewport. See vk_viewport.hpp for the design.
#include "easy3d/vk_viewport.hpp"

#include "easy3d/hdr.hpp"
#include "easy3d/light_tree.hpp"

#include <volk.h>

#define VMA_STATIC_VULKAN_FUNCTIONS 0
#define VMA_DYNAMIC_VULKAN_FUNCTIONS 0
#include <vk_mem_alloc.h>

#include <VkBootstrap.h>

#include <algorithm>
#include <array>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <unordered_map>

#include "shaders/composite_frag.h"
#include "shaders/composite_vert.h"
#include "shaders/downsample_frag.h"
#include "shaders/gbuffer_frag.h"
#include "shaders/gbuffer_tex_frag.h"
#include "shaders/gbuffer_vert.h"
#include "shaders/pathtrace_comp.h"

namespace easy3d {

namespace {

void check(VkResult r, const char* what) {
    if (r != VK_SUCCESS) throw std::runtime_error(std::string("Vulkan: ") + what + " failed (" + std::to_string(r) + ")");
}

constexpr VkFormat FMT_ALBEDO = VK_FORMAT_R8G8B8A8_UNORM;         // rgb base colour, a metallic
constexpr VkFormat FMT_NORMAL = VK_FORMAT_R16G16B16A16_SFLOAT;    // xyz world normal, a roughness
constexpr VkFormat FMT_ID = VK_FORMAT_R32_UINT;
constexpr VkFormat FMT_EMISSION = VK_FORMAT_R16G16B16A16_SFLOAT;  // rgb linear emission
constexpr VkFormat FMT_DEPTH = VK_FORMAT_D32_SFLOAT;
constexpr VkFormat FMT_OUT = VK_FORMAT_R8G8B8A8_UNORM;

// Python matrices are row-major for column vectors; GLSL wants column-major storage.
void to_gl(const Mat4& a, float* out) {
    for (int r = 0; r < 4; ++r)
        for (int c = 0; c < 4; ++c) out[c * 4 + r] = static_cast<float>(a.m[r * 4 + c]);
}

void put3(float* dst, const Vec3& v, float w = 0.0f) {
    dst[0] = static_cast<float>(v.x);
    dst[1] = static_cast<float>(v.y);
    dst[2] = static_cast<float>(v.z);
    dst[3] = w;
}

// OpenGL clip space (y up, z -1..1) -> Vulkan clip space (y down, z 0..1).
Mat4 gl_to_vk() {
    Mat4 c;
    c.m = {1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0.5, 0.5, 0, 0, 0, 1};
    return c;
}

float half_to_float(uint16_t h) {
    const uint32_t sign = (h & 0x8000u) << 16;
    uint32_t exp = (h >> 10) & 0x1Fu;
    uint32_t mant = h & 0x3FFu;
    uint32_t bits;
    if (exp == 0) {
        if (mant == 0) {
            bits = sign;
        } else {   // subnormal
            exp = 127 - 15 + 1;
            while (!(mant & 0x400u)) {
                mant <<= 1;
                --exp;
            }
            bits = sign | (exp << 23) | ((mant & 0x3FFu) << 13);
        }
    } else if (exp == 31) {
        bits = sign | 0x7F800000u | (mant << 13);
    } else {
        bits = sign | ((exp + 127 - 15) << 23) | (mant << 13);
    }
    float f;
    std::memcpy(&f, &bits, 4);
    return f;
}

uint8_t to_byte(double v) { return static_cast<uint8_t>(std::clamp(v, 0.0, 1.0) * 255.0 + 0.5); }

struct GBufferPush {   // matches gbuffer.vert/.frag
    float mvp[16];
    float n0[4], n1[4], n2[4];   // w: metallic, roughness, cut out by the texture's alpha (textured pass)
    float color[3];
    uint32_t id_bits;
    float emission[4];
};
static_assert(sizeof(GBufferPush) == 144);

struct FrameUniforms {   // std140, matches composite.frag
    float inv_view_proj[16];
    float params[4];
    float shading[4];
    float bg_top[4];
    float bg_bottom[4];
    float key_dir[4];
    float fill_dir[4];
    float sun_dir[4];
    float sky_zenith[4];
    float sky_horizon[4];
    float ground[4];
};
static_assert(sizeof(FrameUniforms) == 224);

struct Vertex {
    float pos[3];
    float normal[3];
    float uv[2];
    float color[4];   // colour attribute (sRGB, alpha); white when the mesh has none
};
static_assert(sizeof(Vertex) == 48);   // pathtrace.comp reads 12 floats per vertex

struct Image {
    VkImage image = VK_NULL_HANDLE;
    VkImageView view = VK_NULL_HANDLE;
    VmaAllocation alloc = nullptr;
};

struct Buffer {
    VkBuffer buffer = VK_NULL_HANDLE;
    VmaAllocation alloc = nullptr;
    void* mapped = nullptr;
    VkDeviceSize size = 0;
};

struct Accel {
    VkAccelerationStructureKHR as = VK_NULL_HANDLE;
    Buffer buf;
    VkDeviceAddress addr = 0;
};

struct GpuMesh {
    Buffer vb;
    uint32_t vertex_count = 0;
    Accel blas;   // path tracer, built lazily
};

// -- path tracer GPU structs (match pathtrace.comp) ---------------------------------------------
struct PTParams {   // std140
    float inv_view_proj[16];
    float cam_to_world[16];
    float world[4];
    float env[4];
    float dof[4];
    int32_t frame[4];
    float film[4];
    float adaptive[4];
    float sampling[4];   // x: mean HDRI luminance (light selection)
};
static_assert(sizeof(PTParams) == 240);

struct PTInst {   // std430
    uint32_t vaddr[2];
    uint32_t id_bits;
    uint32_t material;
};
static_assert(sizeof(PTInst) == 16);

struct PTMat {   // std430
    float closure[24];
    uint32_t prog[4];   // x: first instruction, y: count, z: 1 = program computes alpha
    float volume[24];   // see PTMaterial::volume
};
static_assert(sizeof(PTMat) == 208);

struct PTLight {   // std430
    float pos_type[4];
    float dir[4];
    float color[4];
    float params[4];
    float axis_u[4];
    float axis_v[4];
};
static_assert(sizeof(PTLight) == 96);

constexpr double PI = 3.14159265358979323846;

bool env_flag(const char* name) {
#ifdef _MSC_VER
    char* val = nullptr;
    size_t len = 0;
    if (_dupenv_s(&val, &len, name) != 0) val = nullptr;
    const bool on = val && val[0] == '1';
    std::free(val);
    return on;
#else
    const char* val = std::getenv(name);
    return val && val[0] == '1';
#endif
}

uint16_t float_to_half(float f) {
    uint32_t x;
    std::memcpy(&x, &f, 4);
    const uint32_t sign = (x >> 16) & 0x8000u;
    const int32_t exp = static_cast<int32_t>((x >> 23) & 0xFFu) - 127 + 15;
    uint32_t mant = x & 0x7FFFFFu;
    if (((x >> 23) & 0xFFu) == 0xFFu) return static_cast<uint16_t>(sign | 0x7C00u | (mant ? 0x200u : 0u));
    if (exp >= 31) return static_cast<uint16_t>(sign | 0x7BFFu);   // clamp to the largest half
    if (exp <= 0) {
        if (exp < -10) return static_cast<uint16_t>(sign);
        mant |= 0x800000u;
        return static_cast<uint16_t>(sign | (mant >> (14 - exp)));
    }
    return static_cast<uint16_t>(sign | (static_cast<uint32_t>(exp) << 10) | (mant >> 13));
}

double srgb_to_linear(double c) {
    c = std::clamp(c, 0.0, 1.0);
    return c <= 0.04045 ? c / 12.92 : std::pow((c + 0.055) / 1.055, 2.4);
}

constexpr uint32_t COMPOSITE_SAMPLERS = 5;   // albedo, normal, id, depth, emission

}  // namespace

void id_color(uint32_t id, uint8_t rgb[3]) {
    if (id == 0) {
        rgb[0] = rgb[1] = rgb[2] = 0;
        return;
    }
    // Golden-ratio hue walk: neighbouring IDs get clearly different colours.
    const double h = std::fmod(id * 0.618033988749895, 1.0) * 6.0;
    const double s = 0.65, v = 0.95;
    const int i = static_cast<int>(h);
    const double f = h - i, p = v * (1 - s), q = v * (1 - s * f), t = v * (1 - s * (1 - f));
    double r, g, b;
    switch (i % 6) {
        case 0: r = v, g = t, b = p; break;
        case 1: r = q, g = v, b = p; break;
        case 2: r = p, g = v, b = t; break;
        case 3: r = p, g = q, b = v; break;
        case 4: r = t, g = p, b = v; break;
        default: r = v, g = p, b = q; break;
    }
    rgb[0] = to_byte(r);
    rgb[1] = to_byte(g);
    rgb[2] = to_byte(b);
}

struct VulkanViewport::Impl {
    vkb::Instance vkb_instance;
    vkb::Device vkb_device;
    VkDevice device = VK_NULL_HANDLE;
    VkQueue queue = VK_NULL_HANDLE;
    uint32_t queue_family = 0;
    VmaAllocator allocator = nullptr;
    VkPhysicalDevice physical = VK_NULL_HANDLE;
    std::string name;
    bool rt = false;   // path tracer available (ray query + acceleration structures enabled)

    VkCommandPool pool = VK_NULL_HANDLE;
    VkCommandBuffer cmd = VK_NULL_HANDLE;
    VkFence fence = VK_NULL_HANDLE;
    VkSampler sampler = VK_NULL_HANDLE;

    VkPipelineLayout gb_layout = VK_NULL_HANDLE;
    VkPipeline gb_pipeline = VK_NULL_HANDLE;
    // textured G-buffer variant (made with the path tracer: it samples the same bindless images)
    VkDescriptorSetLayout gbt_set_layout = VK_NULL_HANDLE;
    VkDescriptorPool gbt_pool = VK_NULL_HANDLE;
    VkDescriptorSet gbt_set = VK_NULL_HANDLE;
    VkPipelineLayout gbt_layout = VK_NULL_HANDLE;
    VkPipeline gbt_pipeline = VK_NULL_HANDLE;
    VkDescriptorSetLayout comp_set_layout = VK_NULL_HANDLE;
    VkPipelineLayout comp_layout = VK_NULL_HANDLE;
    VkPipeline comp_pipeline = VK_NULL_HANDLE;
    VkDescriptorPool desc_pool = VK_NULL_HANDLE;
    VkDescriptorSet desc_set = VK_NULL_HANDLE;
    VkDescriptorSetLayout ds_set_layout = VK_NULL_HANDLE;   // supersample resolve
    VkPipelineLayout ds_layout = VK_NULL_HANDLE;
    VkPipeline ds_pipeline = VK_NULL_HANDLE;
    VkDescriptorSet ds_set = VK_NULL_HANDLE;
    Buffer frame_ubo;

    int width = 0, height = 0;     // internal (supersampled) size
    int out_w = 0, out_h = 0;      // output size
    int scale = 1;
    Image albedo, normal, id, emission, depth, color_hi, output;
    Buffer readback, pick_buf;
    bool have_frame = false;
    Mat4 last_inv_view_proj;
    Vec3 last_cam_pos;

    std::unordered_map<uint32_t, GpuMesh> meshes;
    mutable std::mutex mutex;

    // ---------------------------------------------------------------------------------------------
    void init() {
        check(volkInitialize(), "volkInitialize (is a Vulkan driver installed?)");

        vkb::InstanceBuilder ib(vkGetInstanceProcAddr);
        ib.set_app_name("Easy3D").set_engine_name("Easy3D").require_api_version(1, 3, 0).set_headless(true);
        // decision #92: validation layers in dev builds via EASY3D_VK_VALIDATION=1
        const bool validation = env_flag("EASY3D_VK_VALIDATION");
        if (validation) ib.request_validation_layers(true).use_default_debug_messenger();
        auto inst = ib.build();
        if (!inst) throw std::runtime_error("Vulkan instance: " + inst.error().message());
        vkb_instance = inst.value();
        volkLoadInstance(vkb_instance.instance);

        VkPhysicalDeviceVulkan13Features f13{};
        f13.sType = VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_3_FEATURES;
        f13.dynamicRendering = VK_TRUE;
        f13.synchronization2 = VK_TRUE;
        vkb::PhysicalDeviceSelector sel(vkb_instance);
        auto phys = sel.set_minimum_version(1, 3)
                        .set_required_features_13(f13)
                        .prefer_gpu_device_type(vkb::PreferredDeviceType::discrete)
                        .select();
        if (!phys) throw std::runtime_error("No Vulkan 1.3 GPU: " + phys.error().message());
        vkb::PhysicalDevice pd = phys.value();
        name = pd.name;
        if (pd.properties.limits.maxPushConstantsSize < sizeof(GBufferPush))
            throw std::runtime_error("GPU allows too few push constant bytes");

        // Path tracer: ray queries need these extensions and features. Select again with them
        // required; keep the first device when that one lacks them (EASY3D_NO_RT=1 forces off).
        const std::vector<const char*> rt_exts = {VK_KHR_ACCELERATION_STRUCTURE_EXTENSION_NAME,
                                                  VK_KHR_RAY_QUERY_EXTENSION_NAME,
                                                  VK_KHR_DEFERRED_HOST_OPERATIONS_EXTENSION_NAME};
        bool has_rt_exts = !env_flag("EASY3D_NO_RT");
        for (const char* e : rt_exts) has_rt_exts = has_rt_exts && pd.is_extension_present(e);
        if (has_rt_exts) {
            VkPhysicalDeviceVulkan12Features f12{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_VULKAN_1_2_FEATURES};
            f12.bufferDeviceAddress = VK_TRUE;
            f12.descriptorIndexing = VK_TRUE;   // bindless image textures for node programs
            f12.shaderSampledImageArrayNonUniformIndexing = VK_TRUE;
            f12.runtimeDescriptorArray = VK_TRUE;
            f12.descriptorBindingPartiallyBound = VK_TRUE;
            VkPhysicalDeviceAccelerationStructureFeaturesKHR asf{
                VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_FEATURES_KHR};
            asf.accelerationStructure = VK_TRUE;
            VkPhysicalDeviceRayQueryFeaturesKHR rqf{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_RAY_QUERY_FEATURES_KHR};
            rqf.rayQuery = VK_TRUE;
            vkb::PhysicalDeviceSelector sel_rt(vkb_instance);
            auto phys_rt = sel_rt.set_minimum_version(1, 3)
                               .set_required_features_13(f13)
                               .set_required_features_12(f12)
                               .add_required_extensions(rt_exts)
                               .add_required_extension_features(asf)
                               .add_required_extension_features(rqf)
                               .prefer_gpu_device_type(vkb::PreferredDeviceType::discrete)
                               .select();
            if (phys_rt && phys_rt.value().name == pd.name) {
                pd = phys_rt.value();
                rt = true;
            }
        }
        physical = pd.physical_device;

        auto dev = vkb::DeviceBuilder(pd).build();
        if (!dev) throw std::runtime_error("Vulkan device: " + dev.error().message());
        vkb_device = dev.value();
        device = vkb_device.device;
        volkLoadDevice(device);
        auto q = vkb_device.get_queue(vkb::QueueType::graphics);
        auto qi = vkb_device.get_queue_index(vkb::QueueType::graphics);
        if (!q || !qi) throw std::runtime_error("Vulkan: no graphics queue");
        queue = q.value();
        queue_family = qi.value();

        VmaAllocatorCreateInfo aci{};
        aci.physicalDevice = physical;
        if (rt) aci.flags |= VMA_ALLOCATOR_CREATE_BUFFER_DEVICE_ADDRESS_BIT;
        aci.device = device;
        aci.instance = vkb_instance.instance;
        aci.vulkanApiVersion = VK_API_VERSION_1_3;
        VmaVulkanFunctions fns{};
        check(vmaImportVulkanFunctionsFromVolk(&aci, &fns), "vmaImportVulkanFunctionsFromVolk");
        aci.pVulkanFunctions = &fns;
        check(vmaCreateAllocator(&aci, &allocator), "vmaCreateAllocator");

        VkCommandPoolCreateInfo pci{VK_STRUCTURE_TYPE_COMMAND_POOL_CREATE_INFO};
        pci.flags = VK_COMMAND_POOL_CREATE_RESET_COMMAND_BUFFER_BIT;
        pci.queueFamilyIndex = queue_family;
        check(vkCreateCommandPool(device, &pci, nullptr, &pool), "vkCreateCommandPool");
        VkCommandBufferAllocateInfo cai{VK_STRUCTURE_TYPE_COMMAND_BUFFER_ALLOCATE_INFO};
        cai.commandPool = pool;
        cai.level = VK_COMMAND_BUFFER_LEVEL_PRIMARY;
        cai.commandBufferCount = 1;
        check(vkAllocateCommandBuffers(device, &cai, &cmd), "vkAllocateCommandBuffers");
        VkFenceCreateInfo fci{VK_STRUCTURE_TYPE_FENCE_CREATE_INFO};
        check(vkCreateFence(device, &fci, nullptr, &fence), "vkCreateFence");

        VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        sci.magFilter = sci.minFilter = VK_FILTER_NEAREST;
        sci.addressModeU = sci.addressModeV = sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        check(vkCreateSampler(device, &sci, nullptr, &sampler), "vkCreateSampler");

        const auto host = VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT;
        frame_ubo = create_buffer(sizeof(FrameUniforms), VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT, host);
        pick_buf = create_buffer(4, VK_BUFFER_USAGE_TRANSFER_DST_BIT, host);
        create_pipelines();
        if (rt) {
            try {
                init_pathtracer();
                create_textured_gbuffer();
            } catch (const std::exception&) {   // keep the raster viewport working without it
                vkDeviceWaitIdle(device);
                shutdown_pathtracer();
                rt = false;
            }
        }
    }

    void shutdown() {
        if (device) vkDeviceWaitIdle(device);
        for (auto& [k, m] : meshes) {
            destroy_accel(m.blas);
            destroy_buffer(m.vb);
        }
        meshes.clear();
        destroy_targets();
        shutdown_pathtracer();
        destroy_buffer(pick_buf);
        destroy_buffer(frame_ubo);
        if (device) {
            vkDestroyPipeline(device, gb_pipeline, nullptr);
            vkDestroyPipeline(device, comp_pipeline, nullptr);
            vkDestroyPipeline(device, ds_pipeline, nullptr);
            vkDestroyPipelineLayout(device, gb_layout, nullptr);
            vkDestroyPipelineLayout(device, comp_layout, nullptr);
            vkDestroyPipelineLayout(device, ds_layout, nullptr);
            vkDestroyDescriptorPool(device, desc_pool, nullptr);
            vkDestroyDescriptorSetLayout(device, comp_set_layout, nullptr);
            vkDestroyDescriptorSetLayout(device, ds_set_layout, nullptr);
            vkDestroySampler(device, sampler, nullptr);
            vkDestroyFence(device, fence, nullptr);
            vkDestroyCommandPool(device, pool, nullptr);
        }
        if (allocator) vmaDestroyAllocator(allocator);
        if (device) vkb::destroy_device(vkb_device);
        if (vkb_instance.instance) vkb::destroy_instance(vkb_instance);
        device = VK_NULL_HANDLE;
        allocator = nullptr;
    }

    // -- resources ---------------------------------------------------------------------------------
    Buffer create_buffer(VkDeviceSize size, VkBufferUsageFlags usage, VmaAllocationCreateFlags flags,
                         VkDeviceSize alignment = 0) {
        Buffer b;
        b.size = size;
        VkBufferCreateInfo bci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bci.size = size;
        bci.usage = usage;
        VmaAllocationCreateInfo aci{};
        aci.usage = VMA_MEMORY_USAGE_AUTO;
        aci.flags = flags;
        VmaAllocationInfo info{};
        if (alignment)
            check(vmaCreateBufferWithAlignment(allocator, &bci, &aci, alignment, &b.buffer, &b.alloc, &info),
                  "vmaCreateBufferWithAlignment");
        else
            check(vmaCreateBuffer(allocator, &bci, &aci, &b.buffer, &b.alloc, &info), "vmaCreateBuffer");
        b.mapped = info.pMappedData;
        return b;
    }

    void destroy_buffer(Buffer& b) {
        if (b.buffer) vmaDestroyBuffer(allocator, b.buffer, b.alloc);
        b = Buffer{};
    }

    Image create_image(VkFormat fmt, VkImageUsageFlags usage, VkImageAspectFlags aspect, int w, int h) {
        Image img;
        VkImageCreateInfo ici{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ici.imageType = VK_IMAGE_TYPE_2D;
        ici.format = fmt;
        ici.extent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
        ici.mipLevels = 1;
        ici.arrayLayers = 1;
        ici.samples = VK_SAMPLE_COUNT_1_BIT;
        ici.tiling = VK_IMAGE_TILING_OPTIMAL;
        ici.usage = usage;
        ici.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
        VmaAllocationCreateInfo aci{};
        aci.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE;
        check(vmaCreateImage(allocator, &ici, &aci, &img.image, &img.alloc, nullptr), "vmaCreateImage");
        VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vci.image = img.image;
        vci.viewType = VK_IMAGE_VIEW_TYPE_2D;
        vci.format = fmt;
        vci.subresourceRange = {aspect, 0, 1, 0, 1};
        check(vkCreateImageView(device, &vci, nullptr, &img.view), "vkCreateImageView");
        return img;
    }

    void destroy_image(Image& img) {
        if (img.view) vkDestroyImageView(device, img.view, nullptr);
        if (img.image) vmaDestroyImage(allocator, img.image, img.alloc);
        img = Image{};
    }

    void destroy_targets() {
        if (!device) return;
        for (Image* img : {&albedo, &normal, &id, &emission, &depth, &color_hi, &output}) destroy_image(*img);
        destroy_buffer(readback);
        width = height = out_w = out_h = 0;
        have_frame = false;
    }

    void ensure_targets(int w, int h, int s) {
        if (w == out_w && h == out_h && s == scale && output.image) return;
        vkDeviceWaitIdle(device);
        destroy_targets();
        out_w = w;
        out_h = h;
        scale = s;
        width = w * s;
        height = h * s;
        const auto sampled = VK_IMAGE_USAGE_SAMPLED_BIT;
        const auto att = VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT;
        const auto src = VK_IMAGE_USAGE_TRANSFER_SRC_BIT;   // G-buffer images are readable as agent passes
        const auto color = VK_IMAGE_ASPECT_COLOR_BIT;
        albedo = create_image(FMT_ALBEDO, att | sampled | src, color, width, height);
        normal = create_image(FMT_NORMAL, att | sampled | src, color, width, height);
        id = create_image(FMT_ID, att | sampled | src, color, width, height);
        emission = create_image(FMT_EMISSION, att | sampled | src, color, width, height);
        depth = create_image(FMT_DEPTH, VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT | sampled | src,
                             VK_IMAGE_ASPECT_DEPTH_BIT, width, height);
        color_hi = create_image(FMT_OUT, att | sampled, color, width, height);
        output = create_image(FMT_OUT, att | src, color, w, h);
        readback = create_buffer(static_cast<VkDeviceSize>(w) * h * 4, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                 VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);

        std::array<VkDescriptorImageInfo, COMPOSITE_SAMPLERS> infos{};
        infos[0] = {sampler, albedo.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        infos[1] = {sampler, normal.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        infos[2] = {sampler, id.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        infos[3] = {sampler, depth.view, VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL};
        infos[4] = {sampler, emission.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorBufferInfo ubo{frame_ubo.buffer, 0, sizeof(FrameUniforms)};
        VkDescriptorImageInfo hi{sampler, color_hi.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        std::array<VkWriteDescriptorSet, COMPOSITE_SAMPLERS + 2> writes{};
        for (uint32_t i = 0; i < writes.size(); ++i) {
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].descriptorCount = 1;
            writes[i].dstSet = desc_set;
            writes[i].dstBinding = i;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
            if (i < COMPOSITE_SAMPLERS) writes[i].pImageInfo = &infos[i];
        }
        writes[COMPOSITE_SAMPLERS].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
        writes[COMPOSITE_SAMPLERS].pBufferInfo = &ubo;
        writes[COMPOSITE_SAMPLERS + 1].dstSet = ds_set;
        writes[COMPOSITE_SAMPLERS + 1].dstBinding = 0;
        writes[COMPOSITE_SAMPLERS + 1].pImageInfo = &hi;
        vkUpdateDescriptorSets(device, static_cast<uint32_t>(writes.size()), writes.data(), 0, nullptr);
    }

    // -- pipelines ---------------------------------------------------------------------------------
    VkShaderModule module(const uint32_t* code, size_t bytes) {
        VkShaderModuleCreateInfo ci{VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO};
        ci.codeSize = bytes;
        ci.pCode = code;
        VkShaderModule m = VK_NULL_HANDLE;
        check(vkCreateShaderModule(device, &ci, nullptr, &m), "vkCreateShaderModule");
        return m;
    }

    VkPipeline build_pipeline(VkShaderModule vs, VkShaderModule fs, VkPipelineLayout layout,
                              const VkPipelineVertexInputStateCreateInfo& vin, const std::vector<VkFormat>& colors,
                              bool with_depth) {
        VkPipelineShaderStageCreateInfo stages[2]{};
        stages[0] = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO};
        stages[0].stage = VK_SHADER_STAGE_VERTEX_BIT;
        stages[0].module = vs;
        stages[0].pName = "main";
        stages[1] = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO};
        stages[1].stage = VK_SHADER_STAGE_FRAGMENT_BIT;
        stages[1].module = fs;
        stages[1].pName = "main";

        VkPipelineInputAssemblyStateCreateInfo ia{VK_STRUCTURE_TYPE_PIPELINE_INPUT_ASSEMBLY_STATE_CREATE_INFO};
        ia.topology = VK_PRIMITIVE_TOPOLOGY_TRIANGLE_LIST;
        VkPipelineViewportStateCreateInfo vp{VK_STRUCTURE_TYPE_PIPELINE_VIEWPORT_STATE_CREATE_INFO};
        vp.viewportCount = 1;
        vp.scissorCount = 1;
        VkPipelineRasterizationStateCreateInfo rs{VK_STRUCTURE_TYPE_PIPELINE_RASTERIZATION_STATE_CREATE_INFO};
        rs.polygonMode = VK_POLYGON_MODE_FILL;
        rs.cullMode = VK_CULL_MODE_NONE;   // two-sided like the Python viewport
        rs.frontFace = VK_FRONT_FACE_COUNTER_CLOCKWISE;
        rs.lineWidth = 1.0f;
        VkPipelineMultisampleStateCreateInfo ms{VK_STRUCTURE_TYPE_PIPELINE_MULTISAMPLE_STATE_CREATE_INFO};
        ms.rasterizationSamples = VK_SAMPLE_COUNT_1_BIT;
        VkPipelineDepthStencilStateCreateInfo ds{VK_STRUCTURE_TYPE_PIPELINE_DEPTH_STENCIL_STATE_CREATE_INFO};
        ds.depthTestEnable = with_depth;
        ds.depthWriteEnable = with_depth;
        ds.depthCompareOp = VK_COMPARE_OP_LESS;
        std::vector<VkPipelineColorBlendAttachmentState> blends(colors.size());
        for (auto& b : blends) b.colorWriteMask = 0xF;
        VkPipelineColorBlendStateCreateInfo cb{VK_STRUCTURE_TYPE_PIPELINE_COLOR_BLEND_STATE_CREATE_INFO};
        cb.attachmentCount = static_cast<uint32_t>(blends.size());
        cb.pAttachments = blends.data();
        VkDynamicState dyn[] = {VK_DYNAMIC_STATE_VIEWPORT, VK_DYNAMIC_STATE_SCISSOR};
        VkPipelineDynamicStateCreateInfo dy{VK_STRUCTURE_TYPE_PIPELINE_DYNAMIC_STATE_CREATE_INFO};
        dy.dynamicStateCount = 2;
        dy.pDynamicStates = dyn;

        VkPipelineRenderingCreateInfo rinfo{VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO};
        rinfo.colorAttachmentCount = static_cast<uint32_t>(colors.size());
        rinfo.pColorAttachmentFormats = colors.data();
        rinfo.depthAttachmentFormat = with_depth ? FMT_DEPTH : VK_FORMAT_UNDEFINED;

        VkGraphicsPipelineCreateInfo gci{VK_STRUCTURE_TYPE_GRAPHICS_PIPELINE_CREATE_INFO};
        gci.pNext = &rinfo;
        gci.stageCount = 2;
        gci.pStages = stages;
        gci.pVertexInputState = &vin;
        gci.pInputAssemblyState = &ia;
        gci.pViewportState = &vp;
        gci.pRasterizationState = &rs;
        gci.pMultisampleState = &ms;
        gci.pDepthStencilState = &ds;
        gci.pColorBlendState = &cb;
        gci.pDynamicState = &dy;
        gci.layout = layout;
        VkPipeline p = VK_NULL_HANDLE;
        check(vkCreateGraphicsPipelines(device, VK_NULL_HANDLE, 1, &gci, nullptr, &p), "vkCreateGraphicsPipelines");
        return p;
    }

    // partially_bound: every binding may leave descriptors unwritten (bindless texture arrays).
    VkDescriptorSetLayout make_set_layout(const std::vector<VkDescriptorSetLayoutBinding>& binds,
                                          bool partially_bound = false) {
        VkDescriptorSetLayoutCreateInfo dci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        dci.bindingCount = static_cast<uint32_t>(binds.size());
        dci.pBindings = binds.data();
        std::vector<VkDescriptorBindingFlags> flags(binds.size(), VK_DESCRIPTOR_BINDING_PARTIALLY_BOUND_BIT);
        VkDescriptorSetLayoutBindingFlagsCreateInfo fci{
            VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_BINDING_FLAGS_CREATE_INFO};
        fci.bindingCount = static_cast<uint32_t>(flags.size());
        fci.pBindingFlags = flags.data();
        if (partially_bound) dci.pNext = &fci;
        VkDescriptorSetLayout l = VK_NULL_HANDLE;
        check(vkCreateDescriptorSetLayout(device, &dci, nullptr, &l), "vkCreateDescriptorSetLayout");
        return l;
    }

    VkPipelineLayout make_layout(VkDescriptorSetLayout set, uint32_t push_bytes, VkShaderStageFlags push_stages) {
        VkPushConstantRange pr{push_stages, 0, push_bytes};
        VkPipelineLayoutCreateInfo lci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        lci.setLayoutCount = set ? 1 : 0;
        lci.pSetLayouts = set ? &set : nullptr;
        lci.pushConstantRangeCount = push_bytes ? 1 : 0;
        lci.pPushConstantRanges = push_bytes ? &pr : nullptr;
        VkPipelineLayout l = VK_NULL_HANDLE;
        check(vkCreatePipelineLayout(device, &lci, nullptr, &l), "vkCreatePipelineLayout");
        return l;
    }

    void create_pipelines() {
        const auto FRAG = VK_SHADER_STAGE_FRAGMENT_BIT;
        // G-buffer
        gb_layout = make_layout(VK_NULL_HANDLE, sizeof(GBufferPush), VK_SHADER_STAGE_VERTEX_BIT | FRAG);
        VkVertexInputBindingDescription bind{0, sizeof(Vertex), VK_VERTEX_INPUT_RATE_VERTEX};
        VkVertexInputAttributeDescription attrs[4] = {
            {0, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, pos)},
            {1, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, normal)},
            {2, 0, VK_FORMAT_R32G32B32A32_SFLOAT, offsetof(Vertex, color)},
            {3, 0, VK_FORMAT_R32G32_SFLOAT, offsetof(Vertex, uv)},
        };
        VkPipelineVertexInputStateCreateInfo vin{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        vin.vertexBindingDescriptionCount = 1;
        vin.pVertexBindingDescriptions = &bind;
        vin.vertexAttributeDescriptionCount = 4;
        vin.pVertexAttributeDescriptions = attrs;
        VkShaderModule gvs = module(gbuffer_vert, sizeof(gbuffer_vert));
        VkShaderModule gfs = module(gbuffer_frag, sizeof(gbuffer_frag));
        gb_pipeline = build_pipeline(gvs, gfs, gb_layout, vin, {FMT_ALBEDO, FMT_NORMAL, FMT_ID, FMT_EMISSION}, true);
        vkDestroyShaderModule(device, gvs, nullptr);
        vkDestroyShaderModule(device, gfs, nullptr);

        // Composite: G-buffer samplers + frame uniforms
        std::vector<VkDescriptorSetLayoutBinding> binds;
        for (uint32_t i = 0; i < COMPOSITE_SAMPLERS; ++i)
            binds.push_back({i, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, FRAG, nullptr});
        binds.push_back({COMPOSITE_SAMPLERS, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1, FRAG, nullptr});
        comp_set_layout = make_set_layout(binds);
        comp_layout = make_layout(comp_set_layout, 0, 0);
        VkPipelineVertexInputStateCreateInfo empty{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        VkShaderModule cvs = module(composite_vert, sizeof(composite_vert));
        VkShaderModule cfs = module(composite_frag, sizeof(composite_frag));
        comp_pipeline = build_pipeline(cvs, cfs, comp_layout, empty, {FMT_OUT}, false);

        // Supersample resolve (reuses the fullscreen-triangle vertex shader)
        ds_set_layout = make_set_layout({{0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, FRAG, nullptr}});
        ds_layout = make_layout(ds_set_layout, sizeof(int32_t), FRAG);
        VkShaderModule dfs = module(downsample_frag, sizeof(downsample_frag));
        ds_pipeline = build_pipeline(cvs, dfs, ds_layout, empty, {FMT_OUT}, false);
        vkDestroyShaderModule(device, dfs, nullptr);
        vkDestroyShaderModule(device, cvs, nullptr);
        vkDestroyShaderModule(device, cfs, nullptr);

        VkDescriptorPoolSize ps[2] = {{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, COMPOSITE_SAMPLERS + 1},
                                      {VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1}};
        VkDescriptorPoolCreateInfo pci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pci.maxSets = 2;
        pci.poolSizeCount = 2;
        pci.pPoolSizes = ps;
        check(vkCreateDescriptorPool(device, &pci, nullptr, &desc_pool), "vkCreateDescriptorPool");
        VkDescriptorSetAllocateInfo dai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        dai.descriptorPool = desc_pool;
        dai.descriptorSetCount = 1;
        dai.pSetLayouts = &comp_set_layout;
        check(vkAllocateDescriptorSets(device, &dai, &desc_set), "vkAllocateDescriptorSets");
        dai.pSetLayouts = &ds_set_layout;
        check(vkAllocateDescriptorSets(device, &dai, &ds_set), "vkAllocateDescriptorSets");
    }

    // -- commands ----------------------------------------------------------------------------------
    void begin() {
        check(vkResetCommandBuffer(cmd, 0), "vkResetCommandBuffer");
        VkCommandBufferBeginInfo bi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_BEGIN_INFO};
        bi.flags = VK_COMMAND_BUFFER_USAGE_ONE_TIME_SUBMIT_BIT;
        check(vkBeginCommandBuffer(cmd, &bi), "vkBeginCommandBuffer");
    }

    void submit_and_wait() {
        check(vkEndCommandBuffer(cmd), "vkEndCommandBuffer");
        VkCommandBufferSubmitInfo cbi{VK_STRUCTURE_TYPE_COMMAND_BUFFER_SUBMIT_INFO};
        cbi.commandBuffer = cmd;
        VkSubmitInfo2 si{VK_STRUCTURE_TYPE_SUBMIT_INFO_2};
        si.commandBufferInfoCount = 1;
        si.pCommandBufferInfos = &cbi;
        check(vkQueueSubmit2(queue, 1, &si, fence), "vkQueueSubmit2");
        check(vkWaitForFences(device, 1, &fence, VK_TRUE, UINT64_MAX), "vkWaitForFences");
        check(vkResetFences(device, 1, &fence), "vkResetFences");
    }

    static VkImageMemoryBarrier2 barrier(VkImage img, VkImageAspectFlags aspect, VkImageLayout from, VkImageLayout to,
                                         VkPipelineStageFlags2 src_stage, VkAccessFlags2 src_access,
                                         VkPipelineStageFlags2 dst_stage, VkAccessFlags2 dst_access) {
        VkImageMemoryBarrier2 b{VK_STRUCTURE_TYPE_IMAGE_MEMORY_BARRIER_2};
        b.srcStageMask = src_stage;
        b.srcAccessMask = src_access;
        b.dstStageMask = dst_stage;
        b.dstAccessMask = dst_access;
        b.oldLayout = from;
        b.newLayout = to;
        b.srcQueueFamilyIndex = b.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        b.image = img;
        b.subresourceRange = {aspect, 0, 1, 0, 1};
        return b;
    }

    void barriers(const std::vector<VkImageMemoryBarrier2>& bs, const VkBufferMemoryBarrier2* buf = nullptr) {
        VkDependencyInfo di{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        di.imageMemoryBarrierCount = static_cast<uint32_t>(bs.size());
        di.pImageMemoryBarriers = bs.data();
        if (buf) {
            di.bufferMemoryBarrierCount = 1;
            di.pBufferMemoryBarriers = buf;
        }
        vkCmdPipelineBarrier2(cmd, &di);
    }

    void host_read_barrier(VkBuffer buffer) {
        VkBufferMemoryBarrier2 host{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER_2};
        host.srcStageMask = VK_PIPELINE_STAGE_2_COPY_BIT;
        host.srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
        host.dstStageMask = VK_PIPELINE_STAGE_2_HOST_BIT;
        host.dstAccessMask = VK_ACCESS_2_HOST_READ_BIT;
        host.srcQueueFamilyIndex = host.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        host.buffer = buffer;
        host.size = VK_WHOLE_SIZE;
        barriers({}, &host);
    }

    static VkRenderingAttachmentInfo color_att(VkImageView view, VkClearValue clear) {
        VkRenderingAttachmentInfo a{VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO};
        a.imageView = view;
        a.imageLayout = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        a.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
        a.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        a.clearValue = clear;
        return a;
    }

    void set_viewport(int w, int h) {
        VkViewport v{0, 0, static_cast<float>(w), static_cast<float>(h), 0.0f, 1.0f};
        VkRect2D s{{0, 0}, {static_cast<uint32_t>(w), static_cast<uint32_t>(h)}};
        vkCmdSetViewport(cmd, 0, 1, &v);
        vkCmdSetScissor(cmd, 0, 1, &s);
    }

    void write_frame_uniforms(const Mat4& view, const Mat4& view_proj, const ViewportSettings& st) {
        FrameUniforms fu{};
        to_gl(view_proj.inverted(), fu.inv_view_proj);
        fu.params[0] = st.show_grid ? 1.0f : 0.0f;
        fu.params[1] = static_cast<float>(st.grid_fade);
        fu.params[2] = st.show_overlays ? 1.0f : 0.0f;
        fu.params[3] = static_cast<float>(scale);
        fu.shading[0] = static_cast<float>(std::clamp(st.shading, 0, 2));
        fu.shading[1] = static_cast<float>(st.exposure);
        fu.shading[2] = st.show_environment ? 1.0f : 0.0f;
        put3(fu.bg_top, st.bg_top);
        put3(fu.bg_bottom, st.bg_bottom);
        // Solid's studio lights are fixed relative to the camera: rotate them into world space.
        const Mat4 inv_view = view.inverted();
        put3(fu.key_dir, inv_view.transform_dir(Vec3(0.35, 0.55, 0.75)).normalized());
        put3(fu.fill_dir, inv_view.transform_dir(Vec3(-0.6, 0.25, 0.4)).normalized());
        put3(fu.sun_dir, st.sun_dir.normalized(), static_cast<float>(st.sun_strength));
        put3(fu.sky_zenith, st.sky_zenith);
        put3(fu.sky_horizon, st.sky_horizon);
        put3(fu.ground, st.ground);
        std::memcpy(frame_ubo.mapped, &fu, sizeof(fu));
        vmaFlushAllocation(allocator, frame_ubo.alloc, 0, VK_WHOLE_SIZE);
    }

    // ---------------------------------------------------------------------------------------------
    void render(int w, int h, const Mat4& view, const Mat4& proj, const std::vector<DrawItem>& items,
                const ViewportSettings& st, std::vector<uint8_t>& out) {
        if (w <= 0 || h <= 0) throw std::invalid_argument("render size must be positive");
        int s = std::clamp(st.supersample, 1, 4);
        while (s > 1 && (static_cast<int64_t>(w) * s > 16384 || static_cast<int64_t>(h) * s > 16384)) --s;
        ensure_targets(w, h, s);
        const int iw = width, ih = height;   // internal (supersampled) size
        const Mat4 view_proj = gl_to_vk() * proj * view;
        last_inv_view_proj = view_proj.inverted();
        last_cam_pos = view.inverted().transform_point(Vec3(0, 0, 0));
        write_frame_uniforms(view, view_proj, st);

        begin();
        constexpr auto TOP = VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT;
        constexpr auto COLOR_OUT = VK_PIPELINE_STAGE_2_COLOR_ATTACHMENT_OUTPUT_BIT;
        constexpr auto DEPTH_TESTS =
            VK_PIPELINE_STAGE_2_EARLY_FRAGMENT_TESTS_BIT | VK_PIPELINE_STAGE_2_LATE_FRAGMENT_TESTS_BIT;
        constexpr auto FRAG = VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT;
        constexpr auto COLOR_W = VK_ACCESS_2_COLOR_ATTACHMENT_WRITE_BIT;
        constexpr auto DEPTH_W = VK_ACCESS_2_DEPTH_STENCIL_ATTACHMENT_WRITE_BIT;
        constexpr auto DEPTH_RW = DEPTH_W | VK_ACCESS_2_DEPTH_STENCIL_ATTACHMENT_READ_BIT;
        constexpr auto READ = VK_ACCESS_2_SHADER_SAMPLED_READ_BIT;
        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        constexpr auto UNDEF = VK_IMAGE_LAYOUT_UNDEFINED;
        constexpr auto ATT = VK_IMAGE_LAYOUT_COLOR_ATTACHMENT_OPTIMAL;
        constexpr auto SRO = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;

        // 1. G-buffer
        barriers({
            barrier(albedo.image, COLOR, UNDEF, ATT, TOP, 0, COLOR_OUT, COLOR_W),
            barrier(normal.image, COLOR, UNDEF, ATT, TOP, 0, COLOR_OUT, COLOR_W),
            barrier(id.image, COLOR, UNDEF, ATT, TOP, 0, COLOR_OUT, COLOR_W),
            barrier(emission.image, COLOR, UNDEF, ATT, TOP, 0, COLOR_OUT, COLOR_W),
            barrier(depth.image, VK_IMAGE_ASPECT_DEPTH_BIT, UNDEF, VK_IMAGE_LAYOUT_DEPTH_ATTACHMENT_OPTIMAL, TOP, 0,
                    DEPTH_TESTS, DEPTH_RW),
        });
        VkClearValue zero{};
        std::array<VkRenderingAttachmentInfo, 4> gatts = {color_att(albedo.view, zero), color_att(normal.view, zero),
                                                          color_att(id.view, zero), color_att(emission.view, zero)};
        VkRenderingAttachmentInfo datt{VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO};
        datt.imageView = depth.view;
        datt.imageLayout = VK_IMAGE_LAYOUT_DEPTH_ATTACHMENT_OPTIMAL;
        datt.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
        datt.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        datt.clearValue.depthStencil = {1.0f, 0};
        VkRenderingInfo ri{VK_STRUCTURE_TYPE_RENDERING_INFO};
        ri.renderArea = {{0, 0}, {static_cast<uint32_t>(iw), static_cast<uint32_t>(ih)}};
        ri.layerCount = 1;
        ri.colorAttachmentCount = static_cast<uint32_t>(gatts.size());
        ri.pColorAttachments = gatts.data();
        ri.pDepthAttachment = &datt;
        vkCmdBeginRendering(cmd, &ri);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, gb_pipeline);
        set_viewport(iw, ih);
        bool textured = false;
        for (const DrawItem& it : items) {
            auto found = meshes.find(it.mesh_key);
            if (found == meshes.end() || found->second.vertex_count == 0) continue;
            const bool want_tex = gbt_pipeline && it.texture != 0xFFFFFFFFu && textures.count(it.texture) != 0;
            if (want_tex != textured) {
                textured = want_tex;
                vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, textured ? gbt_pipeline : gb_pipeline);
                if (textured)
                    vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, gbt_layout, 0, 1, &gbt_set, 0, nullptr);
            }
            const Mat4 nrm = it.model.inverted().transposed();   // world-space normal matrix
            GBufferPush p{};
            to_gl(view_proj * it.model, p.mvp);
            float* cols[3] = {p.n0, p.n1, p.n2};
            for (int c = 0; c < 3; ++c)
                for (int r = 0; r < 3; ++r) cols[c][r] = static_cast<float>(nrm.m[r * 4 + c]);
            p.n0[3] = static_cast<float>(std::clamp(it.metallic, 0.0, 1.0));
            p.n1[3] = static_cast<float>(std::clamp(it.roughness, 0.0, 1.0));
            p.color[0] = static_cast<float>(it.color.x);
            p.color[1] = static_cast<float>(it.color.y);
            p.color[2] = static_cast<float>(it.color.z);
            p.id_bits = (it.object_id & 0xFFFFFFu) | (it.flags << 24);
            put3(p.emission, it.emission);
            if (textured) {
                std::memcpy(&p.emission[3], &it.texture, 4);
                p.n2[3] = it.cutout ? 1.0f : 0.0f;
            }
            vkCmdPushConstants(cmd, textured ? gbt_layout : gb_layout,
                               VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(p), &p);
            VkDeviceSize off = 0;
            vkCmdBindVertexBuffers(cmd, 0, 1, &found->second.vb.buffer, &off);
            vkCmdDraw(cmd, found->second.vertex_count, 1, 0, 0);
        }
        vkCmdEndRendering(cmd);

        // 2. Composite (internal resolution)
        barriers({
            barrier(albedo.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(normal.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(id.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(emission.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(depth.image, VK_IMAGE_ASPECT_DEPTH_BIT, VK_IMAGE_LAYOUT_DEPTH_ATTACHMENT_OPTIMAL,
                    VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL, DEPTH_TESTS, DEPTH_W, FRAG, READ),
            barrier(color_hi.image, COLOR, UNDEF, ATT, TOP, 0, COLOR_OUT, COLOR_W),
        });
        VkRenderingAttachmentInfo oatt = color_att(color_hi.view, zero);
        oatt.loadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
        ri.colorAttachmentCount = 1;
        ri.pColorAttachments = &oatt;
        ri.pDepthAttachment = nullptr;
        vkCmdBeginRendering(cmd, &ri);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, comp_pipeline);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, comp_layout, 0, 1, &desc_set, 0, nullptr);
        set_viewport(iw, ih);
        vkCmdDraw(cmd, 3, 1, 0, 0);
        vkCmdEndRendering(cmd);

        // 3. Supersample resolve: box filter s x s internal pixels into each output pixel
        barriers({
            barrier(color_hi.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(output.image, COLOR, UNDEF, ATT, TOP, 0, COLOR_OUT, COLOR_W),
        });
        VkRenderingAttachmentInfo ratt = color_att(output.view, zero);
        ratt.loadOp = VK_ATTACHMENT_LOAD_OP_DONT_CARE;
        ri.renderArea = {{0, 0}, {static_cast<uint32_t>(w), static_cast<uint32_t>(h)}};
        ri.pColorAttachments = &ratt;
        vkCmdBeginRendering(cmd, &ri);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, ds_pipeline);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, ds_layout, 0, 1, &ds_set, 0, nullptr);
        set_viewport(w, h);
        const int32_t scale_pc = s;
        vkCmdPushConstants(cmd, ds_layout, VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(scale_pc), &scale_pc);
        vkCmdDraw(cmd, 3, 1, 0, 0);
        vkCmdEndRendering(cmd);

        // 4. Readback
        barriers({barrier(output.image, COLOR, ATT, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, COLOR_OUT, COLOR_W,
                          VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_READ_BIT)});
        VkBufferImageCopy region{};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        region.imageExtent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
        vkCmdCopyImageToBuffer(cmd, output.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, readback.buffer, 1, &region);
        host_read_barrier(readback.buffer);
        submit_and_wait();

        vmaInvalidateAllocation(allocator, readback.alloc, 0, VK_WHOLE_SIZE);
        out.resize(static_cast<size_t>(w) * h * 4);
        std::memcpy(out.data(), readback.mapped, out.size());
        have_frame = true;
    }

    // Copy a region of a G-buffer image (left in `layout` after rendering) into host memory.
    std::vector<uint8_t> fetch(const Image& img, VkImageAspectFlags aspect, VkImageLayout layout, uint32_t bpp,
                               int x = 0, int y = 0, int w = -1, int h = -1) {
        if (w < 0) w = width;
        if (h < 0) h = height;
        const VkDeviceSize bytes = static_cast<VkDeviceSize>(w) * h * bpp;
        Buffer staging = (bytes <= pick_buf.size) ? pick_buf
                                                  : create_buffer(bytes, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                                                  VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT |
                                                                      VMA_ALLOCATION_CREATE_MAPPED_BIT);
        constexpr auto SRC = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        constexpr auto FRAG = VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT;
        constexpr auto COPY = VK_PIPELINE_STAGE_2_COPY_BIT;
        begin();
        barriers({barrier(img.image, aspect, layout, SRC, FRAG, 0, COPY, VK_ACCESS_2_TRANSFER_READ_BIT)});
        VkBufferImageCopy region{};
        region.imageSubresource = {aspect, 0, 0, 1};
        region.imageOffset = {x, y, 0};
        region.imageExtent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
        vkCmdCopyImageToBuffer(cmd, img.image, SRC, staging.buffer, 1, &region);
        barriers({barrier(img.image, aspect, SRC, layout, COPY, 0, FRAG, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT)});
        host_read_barrier(staging.buffer);
        submit_and_wait();
        vmaInvalidateAllocation(allocator, staging.alloc, 0, VK_WHOLE_SIZE);
        std::vector<uint8_t> out(bytes);
        std::memcpy(out.data(), staging.mapped, bytes);
        if (staging.buffer != pick_buf.buffer) destroy_buffer(staging);
        return out;
    }

    uint32_t pick(int x, int y) {
        if (!have_frame || x < 0 || y < 0 || x >= out_w || y >= out_h) return 0;
        // Sample the centre of the s x s block that makes up this output pixel.
        auto px = fetch(id, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, 4,
                        x * scale + scale / 2, y * scale + scale / 2, 1, 1);
        uint32_t v = 0;
        std::memcpy(&v, px.data(), 4);
        return v;
    }

    PassImage read_pass(const std::string& pass) {
        if (!have_frame) throw std::runtime_error("render a frame before reading passes");
        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        constexpr auto SRO = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        PassImage img;
        img.width = width;
        img.height = height;
        const size_t n = static_cast<size_t>(width) * height;
        img.rgba.assign(n * 4, 255);
        auto set_rgb = [&](size_t i, uint8_t r, uint8_t g, uint8_t b) {
            img.rgba[i * 4] = r;
            img.rgba[i * 4 + 1] = g;
            img.rgba[i * 4 + 2] = b;
        };
        auto halfs = [](const std::vector<uint8_t>& raw, size_t i, int c) {
            uint16_t h;
            std::memcpy(&h, raw.data() + i * 8 + c * 2, 2);
            return half_to_float(h);
        };

        if (pass == "albedo") {
            auto raw = fetch(albedo, COLOR, SRO, 4);
            for (size_t i = 0; i < n; ++i) set_rgb(i, raw[i * 4], raw[i * 4 + 1], raw[i * 4 + 2]);
        } else if (pass == "normal" || pass == "material") {
            auto raw = fetch(normal, COLOR, SRO, 8);
            auto ids = fetch(id, COLOR, SRO, 4);
            std::vector<uint8_t> alb, emi;
            if (pass == "material") {
                alb = fetch(albedo, COLOR, SRO, 4);
                emi = fetch(emission, COLOR, SRO, 8);
            }
            for (size_t i = 0; i < n; ++i) {
                uint32_t idv;
                std::memcpy(&idv, ids.data() + i * 4, 4);
                if ((idv & 0xFFFFFFu) == 0) {
                    set_rgb(i, 0, 0, 0);
                } else if (pass == "normal") {
                    set_rgb(i, to_byte(0.5 + 0.5 * halfs(raw, i, 0)), to_byte(0.5 + 0.5 * halfs(raw, i, 1)),
                            to_byte(0.5 + 0.5 * halfs(raw, i, 2)));
                } else {
                    const double e = (halfs(emi, i, 0) + halfs(emi, i, 1) + halfs(emi, i, 2)) / 3.0;
                    set_rgb(i, alb[i * 4 + 3], to_byte(halfs(raw, i, 3)), to_byte(e));
                }
            }
        } else if (pass == "id") {
            auto ids = fetch(id, COLOR, SRO, 4);
            for (size_t i = 0; i < n; ++i) {
                uint32_t idv;
                std::memcpy(&idv, ids.data() + i * 4, 4);
                uint8_t c[3];
                id_color(idv & 0xFFFFFFu, c);
                set_rgb(i, c[0], c[1], c[2]);
            }
        } else if (pass == "depth") {
            auto raw = fetch(depth, VK_IMAGE_ASPECT_DEPTH_BIT, VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL, 4);
            std::vector<double> dist(n, -1.0);
            double lo = std::numeric_limits<double>::max(), hi = 0.0;
            for (int y = 0; y < height; ++y) {
                for (int x = 0; x < width; ++x) {
                    const size_t i = static_cast<size_t>(y) * width + x;
                    float d;
                    std::memcpy(&d, raw.data() + i * 4, 4);
                    if (d >= 1.0f) continue;
                    const double nx = (x + 0.5) / width * 2.0 - 1.0, ny = (y + 0.5) / height * 2.0 - 1.0;
                    const auto& m = last_inv_view_proj.m;
                    const double wx = m[0] * nx + m[1] * ny + m[2] * d + m[3];
                    const double wy = m[4] * nx + m[5] * ny + m[6] * d + m[7];
                    const double wz = m[8] * nx + m[9] * ny + m[10] * d + m[11];
                    const double ww = m[12] * nx + m[13] * ny + m[14] * d + m[15];
                    const Vec3 p(wx / ww, wy / ww, wz / ww);
                    dist[i] = (p - last_cam_pos).length();
                    lo = std::min(lo, dist[i]);
                    hi = std::max(hi, dist[i]);
                }
            }
            if (hi <= 0.0) lo = hi = 0.0;
            const double span = std::max(hi - lo, 1e-6);
            for (size_t i = 0; i < n; ++i) {
                const uint8_t g = dist[i] < 0 ? 0 : to_byte(1.0 - 0.85 * (dist[i] - lo) / span);
                set_rgb(i, g, g, g);
            }
            img.min_value = lo;
            img.max_value = hi;
        } else {
            throw std::invalid_argument("unknown pass '" + pass + "' (depth, normal, albedo, id, material)");
        }
        return img;
    }

    // =============================================================================================
    // Path tracer (Phase 4)
    // =============================================================================================
    VkDescriptorSetLayout pt_set_layout = VK_NULL_HANDLE;
    VkPipelineLayout pt_layout = VK_NULL_HANDLE;
    VkPipeline pt_pipeline = VK_NULL_HANDLE;
    VkDescriptorPool pt_pool = VK_NULL_HANDLE;
    VkDescriptorSet pt_set = VK_NULL_HANDLE;
    VkSampler env_sampler = VK_NULL_HANDLE;
    VkDeviceSize scratch_align = 256;
    Buffer pt_ubo, pt_stats, inst_buf, light_buf, env_data, tlas_instances, scratch, pt_readback, mat_buf, prog_buf;
    VkSampler tex_sampler = VK_NULL_HANDLE;
    std::unordered_map<uint32_t, Image> textures;
    std::unordered_map<uint32_t, Image> grids;   // volume grids, binding 17
    VkSampler grid_sampler = VK_NULL_HANDLE;
    Accel tlas;
    uint32_t tlas_capacity = 0;
    Image accum, aux, pt_out, env_img, dummy_id, aov_alb, aov_nrm;
    Buffer denoise_buf;
    PTParams last_pp{};
    bool last_ids = false;
    int pt_w = 0, pt_h = 0;
    int env_w = 1, env_h = 1;
    float env_mean = 0.0f;   // mean luminance over the sphere
    bool env_loaded = false;
    bool pt_ready = false;   // accumulation + TLAS hold a valid state
    int pt_samples = 0;
    int light_count = 0;
    int sun_count = 0;    // suns lead the light buffer
    int tree_nodes = 0;   // light BVH nodes after the lights

    VkDeviceAddress address(VkBuffer b) {
        VkBufferDeviceAddressInfo i{VK_STRUCTURE_TYPE_BUFFER_DEVICE_ADDRESS_INFO};
        i.buffer = b;
        return vkGetBufferDeviceAddress(device, &i);
    }

    void destroy_accel(Accel& a) {
        if (a.as) vkDestroyAccelerationStructureKHR(device, a.as, nullptr);
        destroy_buffer(a.buf);
        a = Accel{};
    }

    Accel create_accel(VkAccelerationStructureTypeKHR type, VkDeviceSize size) {
        Accel a;
        a.buf = create_buffer(size,
                              VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_STORAGE_BIT_KHR |
                                  VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT,
                              0);
        VkAccelerationStructureCreateInfoKHR ci{VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_CREATE_INFO_KHR};
        ci.buffer = a.buf.buffer;
        ci.size = size;
        ci.type = type;
        check(vkCreateAccelerationStructureKHR(device, &ci, nullptr, &a.as), "vkCreateAccelerationStructureKHR");
        VkAccelerationStructureDeviceAddressInfoKHR ai{VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_DEVICE_ADDRESS_INFO_KHR};
        ai.accelerationStructure = a.as;
        a.addr = vkGetAccelerationStructureDeviceAddressKHR(device, &ai);
        return a;
    }

    // Host-visible buffer of at least `bytes` (power-of-two capacity), recreated when too small.
    void ensure_host_buffer(Buffer& b, VkDeviceSize bytes, VkBufferUsageFlags usage) {
        bytes = std::max<VkDeviceSize>(bytes, 256);
        if (b.buffer && b.size >= bytes) return;
        destroy_buffer(b);
        VkDeviceSize cap = 256;
        while (cap < bytes) cap *= 2;
        b = create_buffer(cap, usage,
                          VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);
    }

    void ensure_scratch(VkDeviceSize bytes) {
        if (scratch.buffer && scratch.size >= bytes) return;
        destroy_buffer(scratch);
        VkDeviceSize cap = 1 << 16;
        while (cap < bytes) cap *= 2;
        scratch = create_buffer(cap, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT, 0,
                                scratch_align);
    }

    void memory_barrier(VkPipelineStageFlags2 src_stage, VkAccessFlags2 src_access, VkPipelineStageFlags2 dst_stage,
                        VkAccessFlags2 dst_access) {
        VkMemoryBarrier2 mb{VK_STRUCTURE_TYPE_MEMORY_BARRIER_2};
        mb.srcStageMask = src_stage;
        mb.srcAccessMask = src_access;
        mb.dstStageMask = dst_stage;
        mb.dstAccessMask = dst_access;
        VkDependencyInfo di{VK_STRUCTURE_TYPE_DEPENDENCY_INFO};
        di.memoryBarrierCount = 1;
        di.pMemoryBarriers = &mb;
        vkCmdPipelineBarrier2(cmd, &di);
    }

    void init_pathtracer() {
        VkPhysicalDeviceAccelerationStructurePropertiesKHR asp{
            VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_ACCELERATION_STRUCTURE_PROPERTIES_KHR};
        VkPhysicalDeviceProperties2 p2{VK_STRUCTURE_TYPE_PHYSICAL_DEVICE_PROPERTIES_2};
        p2.pNext = &asp;
        vkGetPhysicalDeviceProperties2(physical, &p2);
        scratch_align = std::max<VkDeviceSize>(asp.minAccelerationStructureScratchOffsetAlignment, 1);

        const auto C = VK_SHADER_STAGE_COMPUTE_BIT;
        pt_set_layout = make_set_layout({
            {0, VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR, 1, C, nullptr},
            {1, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, C, nullptr},
            {2, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, C, nullptr},
            {3, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, C, nullptr},
            {4, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {5, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {6, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, C, nullptr},
            {7, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {8, VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1, C, nullptr},
            {9, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {10, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, C, nullptr},
            {11, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {12, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {13, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VulkanViewport::MAX_TEXTURES, C, nullptr},
            {14, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, C, nullptr},
            {15, VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 1, C, nullptr},
            {16, VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 1, C, nullptr},
            {17, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VulkanViewport::MAX_GRIDS, C, nullptr},
        }, true);
        pt_layout = make_layout(pt_set_layout, 0, 0);
        VkShaderModule cs = module(pathtrace_comp, sizeof(pathtrace_comp));
        VkComputePipelineCreateInfo ci{VK_STRUCTURE_TYPE_COMPUTE_PIPELINE_CREATE_INFO};
        ci.stage = {VK_STRUCTURE_TYPE_PIPELINE_SHADER_STAGE_CREATE_INFO};
        ci.stage.stage = C;
        ci.stage.module = cs;
        ci.stage.pName = "main";
        ci.layout = pt_layout;
        const VkResult r = vkCreateComputePipelines(device, VK_NULL_HANDLE, 1, &ci, nullptr, &pt_pipeline);
        vkDestroyShaderModule(device, cs, nullptr);
        check(r, "vkCreateComputePipelines (path tracer)");

        VkDescriptorPoolSize ps[] = {{VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR, 1},
                                     {VK_DESCRIPTOR_TYPE_STORAGE_IMAGE, 5},
                                     {VK_DESCRIPTOR_TYPE_STORAGE_BUFFER, 7},
                                     {VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER,
                                      2 + VulkanViewport::MAX_TEXTURES + VulkanViewport::MAX_GRIDS},
                                     {VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER, 1}};
        VkDescriptorPoolCreateInfo pci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pci.maxSets = 1;
        pci.poolSizeCount = static_cast<uint32_t>(std::size(ps));
        pci.pPoolSizes = ps;
        check(vkCreateDescriptorPool(device, &pci, nullptr, &pt_pool), "vkCreateDescriptorPool (path tracer)");
        VkDescriptorSetAllocateInfo dai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        dai.descriptorPool = pt_pool;
        dai.descriptorSetCount = 1;
        dai.pSetLayouts = &pt_set_layout;
        check(vkAllocateDescriptorSets(device, &dai, &pt_set), "vkAllocateDescriptorSets (path tracer)");

        VkSamplerCreateInfo sci{VK_STRUCTURE_TYPE_SAMPLER_CREATE_INFO};
        sci.magFilter = sci.minFilter = VK_FILTER_LINEAR;
        sci.addressModeU = VK_SAMPLER_ADDRESS_MODE_REPEAT;   // longitude wraps around
        sci.addressModeV = sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        check(vkCreateSampler(device, &sci, nullptr, &env_sampler), "vkCreateSampler (environment)");
        sci.addressModeV = sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_REPEAT;   // image textures tile
        check(vkCreateSampler(device, &sci, nullptr, &tex_sampler), "vkCreateSampler (textures)");
        // Grids are only sampled inside their box (delta / ratio tracking are clipped to it); clamping
        // to the edge keeps the outer half-texel from fading towards a border value.
        sci.addressModeU = sci.addressModeV = sci.addressModeW = VK_SAMPLER_ADDRESS_MODE_CLAMP_TO_EDGE;
        check(vkCreateSampler(device, &sci, nullptr, &grid_sampler), "vkCreateSampler (volume grids)");

        const auto host = VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT;
        pt_ubo = create_buffer(sizeof(PTParams), VK_BUFFER_USAGE_UNIFORM_BUFFER_BIT, host);
        pt_stats = create_buffer(256, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT | VK_BUFFER_USAGE_TRANSFER_DST_BIT, host);
        dummy_id = create_image(FMT_ID, VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                                VK_IMAGE_ASPECT_COLOR_BIT, 1, 1);
        begin();
        barriers({barrier(dummy_id.image, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_UNDEFINED,
                          VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0,
                          VK_PIPELINE_STAGE_2_CLEAR_BIT, VK_ACCESS_2_TRANSFER_WRITE_BIT)});
        VkClearColorValue zero{};
        VkImageSubresourceRange range{VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        vkCmdClearColorImage(cmd, dummy_id.image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, &zero, 1, &range);
        barriers({barrier(dummy_id.image, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_PIPELINE_STAGE_2_CLEAR_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
                          VK_ACCESS_2_SHADER_SAMPLED_READ_BIT)});
        submit_and_wait();
        upload_environment(1, 1, {0.0f, 0.0f, 0.0f});
        env_loaded = false;
    }

    // The raster view's textured G-buffer pipeline: the path tracer's image array, read by the
    // fragment shader (descriptor indexing comes with the ray tracing device features).
    void create_textured_gbuffer() {
        const auto FRAG = VK_SHADER_STAGE_FRAGMENT_BIT;
        gbt_set_layout = make_set_layout(
            {{0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VulkanViewport::MAX_TEXTURES, FRAG, nullptr}}, true);
        VkPushConstantRange pr{VK_SHADER_STAGE_VERTEX_BIT | FRAG, 0, sizeof(GBufferPush)};
        VkPipelineLayoutCreateInfo lci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        lci.setLayoutCount = 1;
        lci.pSetLayouts = &gbt_set_layout;
        lci.pushConstantRangeCount = 1;
        lci.pPushConstantRanges = &pr;
        check(vkCreatePipelineLayout(device, &lci, nullptr, &gbt_layout), "vkCreatePipelineLayout (textured)");
        VkDescriptorPoolSize ps{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, VulkanViewport::MAX_TEXTURES};
        VkDescriptorPoolCreateInfo pci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pci.maxSets = 1;
        pci.poolSizeCount = 1;
        pci.pPoolSizes = &ps;
        check(vkCreateDescriptorPool(device, &pci, nullptr, &gbt_pool), "vkCreateDescriptorPool (textured)");
        VkDescriptorSetAllocateInfo dai{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO};
        dai.descriptorPool = gbt_pool;
        dai.descriptorSetCount = 1;
        dai.pSetLayouts = &gbt_set_layout;
        check(vkAllocateDescriptorSets(device, &dai, &gbt_set), "vkAllocateDescriptorSets (textured)");
        VkVertexInputBindingDescription bind{0, sizeof(Vertex), VK_VERTEX_INPUT_RATE_VERTEX};
        VkVertexInputAttributeDescription attrs[4] = {
            {0, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, pos)},
            {1, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, normal)},
            {2, 0, VK_FORMAT_R32G32B32A32_SFLOAT, offsetof(Vertex, color)},
            {3, 0, VK_FORMAT_R32G32_SFLOAT, offsetof(Vertex, uv)},
        };
        VkPipelineVertexInputStateCreateInfo vin{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        vin.vertexBindingDescriptionCount = 1;
        vin.pVertexBindingDescriptions = &bind;
        vin.vertexAttributeDescriptionCount = 4;
        vin.pVertexAttributeDescriptions = attrs;
        VkShaderModule gvs = module(gbuffer_vert, sizeof(gbuffer_vert));
        VkShaderModule gfs = module(gbuffer_tex_frag, sizeof(gbuffer_tex_frag));
        gbt_pipeline = build_pipeline(gvs, gfs, gbt_layout, vin, {FMT_ALBEDO, FMT_NORMAL, FMT_ID, FMT_EMISSION}, true);
        vkDestroyShaderModule(device, gvs, nullptr);
        vkDestroyShaderModule(device, gfs, nullptr);
    }

    void shutdown_pathtracer() {
        if (!device) return;
        destroy_accel(tlas);
        for (Buffer* b : {&pt_ubo, &pt_stats, &inst_buf, &light_buf, &env_data, &tlas_instances, &scratch, &pt_readback,
                          &mat_buf, &prog_buf})
            destroy_buffer(*b);
        for (auto& [slot, img] : textures) destroy_image(img);
        textures.clear();
        for (auto& [slot, img] : grids) destroy_image(img);
        grids.clear();
        vkDestroySampler(device, tex_sampler, nullptr);
        tex_sampler = VK_NULL_HANDLE;
        vkDestroySampler(device, grid_sampler, nullptr);
        grid_sampler = VK_NULL_HANDLE;
        for (Image* img : {&accum, &aux, &pt_out, &env_img, &dummy_id, &aov_alb, &aov_nrm}) destroy_image(*img);
        destroy_buffer(denoise_buf);
        vkDestroyPipeline(device, gbt_pipeline, nullptr);
        vkDestroyPipelineLayout(device, gbt_layout, nullptr);
        vkDestroyDescriptorPool(device, gbt_pool, nullptr);
        vkDestroyDescriptorSetLayout(device, gbt_set_layout, nullptr);
        gbt_pipeline = VK_NULL_HANDLE;
        gbt_layout = VK_NULL_HANDLE;
        gbt_pool = VK_NULL_HANDLE;
        gbt_set = VK_NULL_HANDLE;
        gbt_set_layout = VK_NULL_HANDLE;
        vkDestroyPipeline(device, pt_pipeline, nullptr);
        vkDestroyPipelineLayout(device, pt_layout, nullptr);
        vkDestroyDescriptorPool(device, pt_pool, nullptr);
        vkDestroyDescriptorSetLayout(device, pt_set_layout, nullptr);
        vkDestroySampler(device, env_sampler, nullptr);
        pt_pipeline = VK_NULL_HANDLE;
        pt_layout = VK_NULL_HANDLE;
        pt_pool = VK_NULL_HANDLE;
        pt_set_layout = VK_NULL_HANDLE;
        env_sampler = VK_NULL_HANDLE;
        tlas_capacity = 0;
    }

    // -- image textures --------------------------------------------------------------------------
    void set_texture(uint32_t slot, int w, int h, const std::vector<uint8_t>& rgba, bool srgb) {
        if (!rt) throw std::runtime_error("the path tracer needs hardware ray tracing");
        if (slot >= VulkanViewport::MAX_TEXTURES) throw std::invalid_argument("texture slot out of range");
        if (w <= 0 || h <= 0 || w > 16384 || h > 16384) throw std::invalid_argument("bad texture size");
        const VkDeviceSize bytes = static_cast<VkDeviceSize>(w) * h * 4;
        if (rgba.size() != bytes) throw std::invalid_argument("texture needs width*height*4 bytes");
        Buffer staging = create_buffer(bytes, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                                       VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT |
                                           VMA_ALLOCATION_CREATE_MAPPED_BIT);
        std::memcpy(staging.mapped, rgba.data(), bytes);
        vmaFlushAllocation(allocator, staging.alloc, 0, VK_WHOLE_SIZE);
        vkDeviceWaitIdle(device);
        auto found = textures.find(slot);
        if (found != textures.end()) destroy_image(found->second);
        Image img = create_image(srgb ? VK_FORMAT_R8G8B8A8_SRGB : VK_FORMAT_R8G8B8A8_UNORM,
                                 VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                                 VK_IMAGE_ASPECT_COLOR_BIT, w, h);
        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        begin();
        barriers({barrier(img.image, COLOR, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT)});
        VkBufferImageCopy region{};
        region.imageSubresource = {COLOR, 0, 0, 1};
        region.imageExtent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
        vkCmdCopyBufferToImage(cmd, staging.buffer, img.image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &region);
        barriers({barrier(img.image, COLOR, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT,
                          VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT | VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT,
                          VK_ACCESS_2_SHADER_SAMPLED_READ_BIT)});
        submit_and_wait();
        destroy_buffer(staging);
        textures[slot] = img;
        VkDescriptorImageInfo ii{tex_sampler, img.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkWriteDescriptorSet wd{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        wd.dstSet = pt_set;
        wd.dstBinding = 13;
        wd.dstArrayElement = slot;
        wd.descriptorCount = 1;
        wd.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        wd.pImageInfo = &ii;
        vkUpdateDescriptorSets(device, 1, &wd, 0, nullptr);
        if (gbt_set) {
            wd.dstSet = gbt_set;
            wd.dstBinding = 0;
            vkUpdateDescriptorSets(device, 1, &wd, 0, nullptr);
        }
        pt_ready = false;
    }

    void remove_texture(uint32_t slot) {
        auto found = textures.find(slot);
        if (found == textures.end()) return;
        vkDeviceWaitIdle(device);
        // The descriptor stays stale: partially bound, and no material refers to the slot any more.
        destroy_image(found->second);
        textures.erase(found);
        pt_ready = false;
    }

    // -- volume grids ----------------------------------------------------------------------------
    void set_volume_grid(uint32_t slot, int nx, int ny, int nz, const std::vector<float>& values) {
        if (!rt) throw std::runtime_error("the path tracer needs hardware ray tracing");
        if (slot >= VulkanViewport::MAX_GRIDS) throw std::invalid_argument("volume grid slot out of range");
        if (nx <= 0 || ny <= 0 || nz <= 0 || nx > 2048 || ny > 2048 || nz > 2048)
            throw std::invalid_argument("bad volume grid size");
        const size_t count = static_cast<size_t>(nx) * ny * nz;
        if (values.size() != count) throw std::invalid_argument("volume grid needs nx*ny*nz floats");
        // Half floats: linear filtering of R16F is guaranteed, R32F's is not.
        Buffer staging = create_buffer(count * 2, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                                       VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT |
                                           VMA_ALLOCATION_CREATE_MAPPED_BIT);
        auto* dst = static_cast<uint16_t*>(staging.mapped);
        for (size_t i = 0; i < count; ++i) dst[i] = float_to_half(values[i]);
        vmaFlushAllocation(allocator, staging.alloc, 0, VK_WHOLE_SIZE);
        vkDeviceWaitIdle(device);
        auto found = grids.find(slot);
        if (found != grids.end()) destroy_image(found->second);
        Image img;
        VkImageCreateInfo ici{VK_STRUCTURE_TYPE_IMAGE_CREATE_INFO};
        ici.imageType = VK_IMAGE_TYPE_3D;
        ici.format = VK_FORMAT_R16_SFLOAT;
        ici.extent = {static_cast<uint32_t>(nx), static_cast<uint32_t>(ny), static_cast<uint32_t>(nz)};
        ici.mipLevels = 1;
        ici.arrayLayers = 1;
        ici.samples = VK_SAMPLE_COUNT_1_BIT;
        ici.tiling = VK_IMAGE_TILING_OPTIMAL;
        ici.usage = VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT;
        ici.initialLayout = VK_IMAGE_LAYOUT_UNDEFINED;
        VmaAllocationCreateInfo aci{};
        aci.usage = VMA_MEMORY_USAGE_AUTO_PREFER_DEVICE;
        check(vmaCreateImage(allocator, &ici, &aci, &img.image, &img.alloc, nullptr), "vmaCreateImage (volume grid)");
        VkImageViewCreateInfo vci{VK_STRUCTURE_TYPE_IMAGE_VIEW_CREATE_INFO};
        vci.image = img.image;
        vci.viewType = VK_IMAGE_VIEW_TYPE_3D;
        vci.format = VK_FORMAT_R16_SFLOAT;
        vci.subresourceRange = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 1, 0, 1};
        check(vkCreateImageView(device, &vci, nullptr, &img.view), "vkCreateImageView (volume grid)");
        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        begin();
        barriers({barrier(img.image, COLOR, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT)});
        VkBufferImageCopy region{};
        region.imageSubresource = {COLOR, 0, 0, 1};
        region.imageExtent = ici.extent;
        vkCmdCopyBufferToImage(cmd, staging.buffer, img.image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &region);
        barriers({barrier(img.image, COLOR, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
                          VK_ACCESS_2_SHADER_SAMPLED_READ_BIT)});
        submit_and_wait();
        destroy_buffer(staging);
        grids[slot] = img;
        VkDescriptorImageInfo ii{grid_sampler, img.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkWriteDescriptorSet wd{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        wd.dstSet = pt_set;
        wd.dstBinding = 17;
        wd.dstArrayElement = slot;
        wd.descriptorCount = 1;
        wd.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        wd.pImageInfo = &ii;
        vkUpdateDescriptorSets(device, 1, &wd, 0, nullptr);
        pt_ready = false;
    }

    void remove_volume_grid(uint32_t slot) {
        auto found = grids.find(slot);
        if (found == grids.end()) return;
        vkDeviceWaitIdle(device);
        destroy_image(found->second);
        grids.erase(found);
        pt_ready = false;
    }

    // -- environment -----------------------------------------------------------------------------
    void upload_environment(int w, int h, const std::vector<float>& rgb) {
        if (!rt) throw std::runtime_error("the path tracer needs hardware ray tracing");
        const EnvSampling smp = build_env_sampling(w, h, rgb);
        // RGBA32F keeps the sun of an HDRI unclipped; fall back to half floats where 32-bit float
        // textures cannot be filtered.
        VkFormatProperties fp{};
        vkGetPhysicalDeviceFormatProperties(physical, VK_FORMAT_R32G32B32A32_SFLOAT, &fp);
        const bool f32 = (fp.optimalTilingFeatures & VK_FORMAT_FEATURE_SAMPLED_IMAGE_FILTER_LINEAR_BIT) != 0;
        const VkFormat fmt = f32 ? VK_FORMAT_R32G32B32A32_SFLOAT : VK_FORMAT_R16G16B16A16_SFLOAT;
        const size_t n = static_cast<size_t>(w) * h;
        const VkDeviceSize bytes = n * (f32 ? 16 : 8);
        Buffer staging = create_buffer(bytes, VK_BUFFER_USAGE_TRANSFER_SRC_BIT,
                                       VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT |
                                           VMA_ALLOCATION_CREATE_MAPPED_BIT);
        if (f32) {
            auto* dst = static_cast<float*>(staging.mapped);
            for (size_t i = 0; i < n; ++i) {
                dst[i * 4] = rgb[i * 3];
                dst[i * 4 + 1] = rgb[i * 3 + 1];
                dst[i * 4 + 2] = rgb[i * 3 + 2];
                dst[i * 4 + 3] = 1.0f;
            }
        } else {
            auto* dst = static_cast<uint16_t*>(staging.mapped);
            for (size_t i = 0; i < n; ++i) {
                for (int c = 0; c < 3; ++c) dst[i * 4 + c] = float_to_half(rgb[i * 3 + c]);
                dst[i * 4 + 3] = float_to_half(1.0f);
            }
        }
        vmaFlushAllocation(allocator, staging.alloc, 0, VK_WHOLE_SIZE);

        vkDeviceWaitIdle(device);
        destroy_image(env_img);
        env_img = create_image(fmt, VK_IMAGE_USAGE_SAMPLED_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT,
                               VK_IMAGE_ASPECT_COLOR_BIT, w, h);
        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        begin();
        barriers({barrier(env_img.image, COLOR, VK_IMAGE_LAYOUT_UNDEFINED, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT, 0, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT)});
        VkBufferImageCopy region{};
        region.imageSubresource = {COLOR, 0, 0, 1};
        region.imageExtent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
        vkCmdCopyBufferToImage(cmd, staging.buffer, env_img.image, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL, 1, &region);
        barriers({barrier(env_img.image, COLOR, VK_IMAGE_LAYOUT_TRANSFER_DST_OPTIMAL,
                          VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_WRITE_BIT, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
                          VK_ACCESS_2_SHADER_SAMPLED_READ_BIT)});
        submit_and_wait();
        destroy_buffer(staging);

        const size_t floats = smp.marginal.size() + smp.conditional.size() + smp.pdf.size();
        destroy_buffer(env_data);
        ensure_host_buffer(env_data, floats * 4, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
        auto* d = static_cast<float*>(env_data.mapped);
        std::memcpy(d, smp.marginal.data(), smp.marginal.size() * 4);
        d += smp.marginal.size();
        std::memcpy(d, smp.conditional.data(), smp.conditional.size() * 4);
        d += smp.conditional.size();
        std::memcpy(d, smp.pdf.data(), smp.pdf.size() * 4);
        vmaFlushAllocation(allocator, env_data.alloc, 0, VK_WHOLE_SIZE);
        env_w = w;
        env_h = h;
        {
            constexpr double PI_D = 3.14159265358979323846;
            double sum = 0.0, weight = 0.0;
            for (int y = 0; y < h; ++y) {
                const double sin_t = std::sin(PI_D * (y + 0.5) / h);
                for (int x = 0; x < w; ++x) {
                    const float* c = &rgb[(static_cast<size_t>(y) * w + x) * 3];
                    sum += sin_t * std::max(0.0, 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]);
                    weight += sin_t;
                }
            }
            env_mean = weight > 0.0 ? static_cast<float>(sum / weight) : 0.0f;
        }
        env_loaded = true;
        pt_ready = false;
    }

    // -- per-call setup ----------------------------------------------------------------------------
    void ensure_pt_targets(int w, int h) {
        if (w == pt_w && h == pt_h && accum.image) return;
        vkDeviceWaitIdle(device);
        for (Image* img : {&accum, &aux, &pt_out, &aov_alb, &aov_nrm}) destroy_image(*img);
        destroy_buffer(pt_readback);
        const auto storage = VK_IMAGE_USAGE_STORAGE_BIT;
        const auto color = VK_IMAGE_ASPECT_COLOR_BIT;
        accum = create_image(VK_FORMAT_R32G32B32A32_SFLOAT,
                             storage | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, color, w, h);
        aux = create_image(VK_FORMAT_R32G32_SFLOAT,
                           storage | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, color, w, h);
        const auto rw = storage | VK_IMAGE_USAGE_TRANSFER_DST_BIT | VK_IMAGE_USAGE_TRANSFER_SRC_BIT;
        aov_alb = create_image(VK_FORMAT_R32G32B32A32_SFLOAT, rw, color, w, h);
        aov_nrm = create_image(VK_FORMAT_R32G32B32A32_SFLOAT, rw, color, w, h);
        destroy_buffer(denoise_buf);
        ensure_host_buffer(denoise_buf, static_cast<VkDeviceSize>(w) * h * 12, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
        pt_out = create_image(FMT_OUT, storage | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, color, w, h);
        pt_readback = create_buffer(static_cast<VkDeviceSize>(w) * h * 4, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                    VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);
        pt_w = w;
        pt_h = h;
        pt_ready = false;
    }

    static void pack_light(const Light& l, PTLight& g) {
        std::memset(&g, 0, sizeof(g));
        const int type = std::clamp(l.type, 0, 3);
        put3(g.pos_type, l.position, static_cast<float>(type));
        Vec3 dir = l.direction.normalized();
        if (dir.length() < 0.5) dir = Vec3(0, 0, -1);
        put3(g.dir, dir);
        const Vec3 col(std::max(l.color.x, 0.0), std::max(l.color.y, 0.0), std::max(l.color.z, 0.0));
        const double power = std::max(l.power, 0.0);
        switch (type) {
            case 1: {   // sun: irradiance
                const double half = std::clamp(l.angle, 0.0, 179.0) * PI / 360.0;
                put3(g.color, col * power);
                g.params[0] = static_cast<float>(std::cos(half));
                g.params[1] = static_cast<float>(2.0 * std::sin(half / 2) * std::sin(half / 2));   // 1 - cos
                break;
            }
            case 3: {   // area: radiance of a one-sided Lambertian emitter
                const double sx = std::max(l.size_x, 1e-4), sy = std::max(l.size_y, 1e-4);
                const double area = sx * sy;
                put3(g.color, col * (power / (PI * area)));
                g.params[0] = static_cast<float>(area);
                put3(g.axis_u, l.axis_u.normalized() * (sx / 2));
                put3(g.axis_v, l.axis_v.normalized() * (sy / 2));
                break;
            }
            default: {   // point, spot: intensity
                put3(g.color, col * (power / (4.0 * PI)));
                g.params[0] = static_cast<float>(std::max(l.radius, 0.0));
                if (type == 2) {
                    const double half = std::clamp(l.spot_size, 1.0, 180.0) * PI / 360.0;
                    const double c = std::cos(half);
                    g.params[1] = static_cast<float>(c);
                    g.params[2] = static_cast<float>((1.0 - c) * std::clamp(l.spot_blend, 0.0, 1.0));
                }
            }
        }
    }

    static void pack_tree_node(const LightTreeNode& n, PTLight& g) {
        std::memset(&g, 0, sizeof(g));
        put3(g.pos_type, n.b.lo, static_cast<float>(n.b.phi));
        put3(g.dir, n.b.hi, static_cast<float>(n.b.cos_o));
        put3(g.color, n.b.w, static_cast<float>(n.b.cos_e));
        const int32_t ints[3] = {n.child[0], n.child[1], n.light};
        std::memcpy(g.params, ints, 12);
        g.params[3] = n.b.two_sided ? 1.0f : 0.0f;
    }

    static VkAccelerationStructureGeometryKHR triangle_geometry(const GpuMesh& m, VkDeviceAddress vaddr) {
        VkAccelerationStructureGeometryKHR geom{VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR};
        geom.geometryType = VK_GEOMETRY_TYPE_TRIANGLES_KHR;
        auto& tri = geom.geometry.triangles;
        tri.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_TRIANGLES_DATA_KHR;
        tri.vertexFormat = VK_FORMAT_R32G32B32_SFLOAT;
        tri.vertexData.deviceAddress = vaddr;
        tri.vertexStride = sizeof(Vertex);
        tri.maxVertex = m.vertex_count - 1;
        tri.indexType = VK_INDEX_TYPE_NONE_KHR;
        return geom;
    }

    static VkAccelerationStructureGeometryKHR instance_geometry(VkDeviceAddress addr) {
        VkAccelerationStructureGeometryKHR geom{VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_KHR};
        geom.geometryType = VK_GEOMETRY_TYPE_INSTANCES_KHR;
        geom.geometry.instances.sType = VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_GEOMETRY_INSTANCES_DATA_KHR;
        geom.geometry.instances.data.deviceAddress = addr;
        return geom;
    }

    static VkAccelerationStructureBuildGeometryInfoKHR build_info(VkAccelerationStructureTypeKHR type,
                                                                  const VkAccelerationStructureGeometryKHR* geom) {
        VkAccelerationStructureBuildGeometryInfoKHR bi{VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_GEOMETRY_INFO_KHR};
        bi.type = type;
        bi.flags = VK_BUILD_ACCELERATION_STRUCTURE_PREFER_FAST_TRACE_BIT_KHR;
        bi.mode = VK_BUILD_ACCELERATION_STRUCTURE_MODE_BUILD_KHR;
        bi.geometryCount = 1;
        bi.pGeometries = geom;
        return bi;
    }

    VkDeviceSize build_size(const VkAccelerationStructureBuildGeometryInfoKHR& bi, uint32_t count,
                            VkDeviceSize& scratch_size) {
        VkAccelerationStructureBuildSizesInfoKHR sz{VK_STRUCTURE_TYPE_ACCELERATION_STRUCTURE_BUILD_SIZES_INFO_KHR};
        vkGetAccelerationStructureBuildSizesKHR(device, VK_ACCELERATION_STRUCTURE_BUILD_TYPE_DEVICE_KHR, &bi, &count,
                                                &sz);
        scratch_size = std::max(scratch_size, sz.buildScratchSize);
        return sz.accelerationStructureSize;
    }

    // Records the BLAS builds of meshes that lack one, then the TLAS build. The command buffer
    // must be recording; prepare_scene() has created every object and written the host buffers.
    void record_acceleration(uint32_t instance_count, const std::vector<GpuMesh*>& new_blas) {
        constexpr auto BUILD = VK_PIPELINE_STAGE_2_ACCELERATION_STRUCTURE_BUILD_BIT_KHR;
        constexpr auto AS_RW = VK_ACCESS_2_ACCELERATION_STRUCTURE_READ_BIT_KHR |
                               VK_ACCESS_2_ACCELERATION_STRUCTURE_WRITE_BIT_KHR;
        const VkDeviceAddress scratch_addr = address(scratch.buffer);
        for (GpuMesh* m : new_blas) {
            const auto geom = triangle_geometry(*m, address(m->vb.buffer));
            auto bi = build_info(VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, &geom);
            bi.dstAccelerationStructure = m->blas.as;
            bi.scratchData.deviceAddress = scratch_addr;
            VkAccelerationStructureBuildRangeInfoKHR range{m->vertex_count / 3, 0, 0, 0};
            const VkAccelerationStructureBuildRangeInfoKHR* ranges = &range;
            vkCmdBuildAccelerationStructuresKHR(cmd, 1, &bi, &ranges);
            memory_barrier(BUILD, AS_RW, BUILD, AS_RW);   // the scratch buffer is reused
        }
        const auto geom = instance_geometry(address(tlas_instances.buffer));
        auto bi = build_info(VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR, &geom);
        bi.dstAccelerationStructure = tlas.as;
        bi.scratchData.deviceAddress = scratch_addr;
        VkAccelerationStructureBuildRangeInfoKHR range{instance_count, 0, 0, 0};
        const VkAccelerationStructureBuildRangeInfoKHR* ranges = &range;
        vkCmdBuildAccelerationStructuresKHR(cmd, 1, &bi, &ranges);
        memory_barrier(BUILD, VK_ACCESS_2_ACCELERATION_STRUCTURE_WRITE_BIT_KHR, VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT,
                       VK_ACCESS_2_ACCELERATION_STRUCTURE_READ_BIT_KHR);
    }

    // Host side of a reset: instance + light buffers, BLAS / TLAS objects. Returns the meshes
    // whose BLAS still has to be built; `count` = TLAS instances.
    std::vector<GpuMesh*> prepare_scene(const std::vector<DrawItem>& items, const std::vector<Light>& lights,
                                        const std::vector<PTMaterial>& materials, uint32_t& count) {
        std::vector<GpuMesh*> new_blas;
        VkDeviceSize scratch_size = 0;
        std::vector<PTInst> insts;
        // Materials: the given ones first, then one flat material per item that has none.
        std::vector<PTMat> mats;
        std::vector<uint32_t> prog;
        mats.reserve(materials.size() + items.size());
        for (const PTMaterial& m : materials) {
            if (m.program.size() % 8 != 0) throw std::invalid_argument("material programs are 8 words per instruction");
            PTMat g{};
            std::copy(m.closure.begin(), m.closure.end(), g.closure);
            g.prog[0] = static_cast<uint32_t>(prog.size() / 8);
            g.prog[1] = static_cast<uint32_t>(m.program.size() / 8);
            g.prog[2] = m.alpha_program ? 1u : 0u;
            std::copy(m.volume.begin(), m.volume.end(), g.volume);
            prog.insert(prog.end(), m.program.begin(), m.program.end());
            mats.push_back(g);
        }
        std::vector<VkAccelerationStructureInstanceKHR> instances;
        for (const DrawItem& it : items) {
            auto found = meshes.find(it.mesh_key);
            if (found == meshes.end() || found->second.vertex_count < 3) continue;
            if (insts.size() >= (1u << 24)) break;
            GpuMesh& m = found->second;
            if (!m.blas.as) {
                const auto geom = triangle_geometry(m, 0);
                const auto bi = build_info(VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, &geom);
                const VkDeviceSize size = build_size(bi, m.vertex_count / 3, scratch_size);
                m.blas = create_accel(VK_ACCELERATION_STRUCTURE_TYPE_BOTTOM_LEVEL_KHR, size);
                new_blas.push_back(&m);
            }
            const uint32_t index = static_cast<uint32_t>(insts.size());
            PTInst g{};
            const VkDeviceAddress va = address(m.vb.buffer);
            g.vaddr[0] = static_cast<uint32_t>(va & 0xFFFFFFFFu);
            g.vaddr[1] = static_cast<uint32_t>(va >> 32);
            g.id_bits = (it.object_id & 0xFFFFFFu) | (it.flags << 24);
            if (it.material < materials.size()) {
                g.material = it.material;
            } else {
                PTMat fm{};
                PTMaterial defaults;
                std::copy(defaults.closure.begin(), defaults.closure.end(), fm.closure);
                put3(fm.closure,
                     Vec3(srgb_to_linear(it.color.x), srgb_to_linear(it.color.y), srgb_to_linear(it.color.z)),
                     static_cast<float>(std::clamp(it.metallic, 0.0, 1.0)));
                put3(fm.closure + 4, it.emission, static_cast<float>(std::clamp(it.roughness, 0.0, 1.0)));
                fm.closure[10] = static_cast<float>(std::clamp(it.alpha, 0.0, 1.0));
                g.material = static_cast<uint32_t>(mats.size());
                mats.push_back(fm);
            }
            const PTMat& mat = mats[g.material];
            // non-opaque: alpha cut-outs, and volume bounds (shadow rays sum their optical depth)
            const bool cutout = mat.closure[10] < 1.0f || mat.prog[2] != 0 || mat.volume[7] >= 2.0f;
            insts.push_back(g);

            VkAccelerationStructureInstanceKHR in{};
            for (int r = 0; r < 3; ++r)
                for (int c = 0; c < 4; ++c) in.transform.matrix[r][c] = static_cast<float>(it.model.m[r * 4 + c]);
            in.instanceCustomIndex = index;
            in.mask = 0xFF;
            in.instanceShaderBindingTableRecordOffset = 0;
            in.flags = VK_GEOMETRY_INSTANCE_TRIANGLE_FACING_CULL_DISABLE_BIT_KHR |
                       (cutout ? VK_GEOMETRY_INSTANCE_FORCE_NO_OPAQUE_BIT_KHR
                               : VK_GEOMETRY_INSTANCE_FORCE_OPAQUE_BIT_KHR);
            in.accelerationStructureReference = m.blas.addr;
            instances.push_back(in);
        }
        count = static_cast<uint32_t>(instances.size());

        ensure_host_buffer(inst_buf, insts.size() * sizeof(PTInst), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
        if (!insts.empty()) std::memcpy(inst_buf.mapped, insts.data(), insts.size() * sizeof(PTInst));
        vmaFlushAllocation(allocator, inst_buf.alloc, 0, VK_WHOLE_SIZE);

        ensure_host_buffer(mat_buf, mats.size() * sizeof(PTMat), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
        if (!mats.empty()) std::memcpy(mat_buf.mapped, mats.data(), mats.size() * sizeof(PTMat));
        vmaFlushAllocation(allocator, mat_buf.alloc, 0, VK_WHOLE_SIZE);
        ensure_host_buffer(prog_buf, prog.size() * 4, VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
        if (!prog.empty()) std::memcpy(prog_buf.mapped, prog.data(), prog.size() * 4);
        vmaFlushAllocation(allocator, prog_buf.alloc, 0, VK_WHOLE_SIZE);

        // Suns first (picked beside the light tree's root), then the rest; the light BVH's nodes
        // follow the lights in the same buffer (see light_tree.hpp, pack_tree_node).
        std::vector<Light> ordered;
        ordered.reserve(lights.size());
        for (const Light& l : lights)
            if (l.type == static_cast<int>(LightType::Sun)) ordered.push_back(l);
        sun_count = static_cast<int>(ordered.size());
        for (const Light& l : lights)
            if (l.type != static_cast<int>(LightType::Sun)) ordered.push_back(l);
        const LightTree tree = build_light_tree(ordered);
        const size_t slots = std::max<size_t>(ordered.size() + tree.nodes.size(), 1);
        ensure_host_buffer(light_buf, slots * sizeof(PTLight), VK_BUFFER_USAGE_STORAGE_BUFFER_BIT);
        auto* lg = static_cast<PTLight*>(light_buf.mapped);
        for (size_t i = 0; i < ordered.size(); ++i) {
            pack_light(ordered[i], lg[i]);
            std::memcpy(&lg[i].axis_u[3], &tree.trail[i], 4);
        }
        for (size_t i = 0; i < tree.nodes.size(); ++i) pack_tree_node(tree.nodes[i], lg[ordered.size() + i]);
        vmaFlushAllocation(allocator, light_buf.alloc, 0, VK_WHOLE_SIZE);
        light_count = static_cast<int>(ordered.size());
        tree_nodes = static_cast<int>(tree.nodes.size());

        ensure_host_buffer(tlas_instances, instances.size() * sizeof(VkAccelerationStructureInstanceKHR),
                           VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR |
                               VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT);
        if (!instances.empty())
            std::memcpy(tlas_instances.mapped, instances.data(),
                        instances.size() * sizeof(VkAccelerationStructureInstanceKHR));
        vmaFlushAllocation(allocator, tlas_instances.alloc, 0, VK_WHOLE_SIZE);

        // TLAS sized for a power-of-two instance capacity, so small scene edits reuse it.
        uint32_t cap = std::max<uint32_t>(tlas_capacity, 16);
        while (cap < count) cap *= 2;
        const auto geom = instance_geometry(0);
        const auto bi = build_info(VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR, &geom);
        const VkDeviceSize tsize = build_size(bi, cap, scratch_size);
        if (!tlas.as || cap != tlas_capacity) {
            destroy_accel(tlas);
            tlas = create_accel(VK_ACCELERATION_STRUCTURE_TYPE_TOP_LEVEL_KHR, tsize);
            tlas_capacity = cap;
        }
        ensure_scratch(scratch_size);
        return new_blas;
    }

    void write_pt_descriptors(bool ids) {
        VkWriteDescriptorSetAccelerationStructureKHR asw{
            VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET_ACCELERATION_STRUCTURE_KHR};
        asw.accelerationStructureCount = 1;
        asw.pAccelerationStructures = &tlas.as;
        VkDescriptorImageInfo acc{VK_NULL_HANDLE, accum.view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorImageInfo ax{VK_NULL_HANDLE, aux.view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorImageInfo out{VK_NULL_HANDLE, pt_out.view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorBufferInfo ib{inst_buf.buffer, 0, VK_WHOLE_SIZE};
        VkDescriptorBufferInfo lb{light_buf.buffer, 0, VK_WHOLE_SIZE};
        VkDescriptorImageInfo env{env_sampler, env_img.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorBufferInfo ed{env_data.buffer, 0, VK_WHOLE_SIZE};
        VkDescriptorBufferInfo ubo{pt_ubo.buffer, 0, sizeof(PTParams)};
        VkDescriptorBufferInfo stats{pt_stats.buffer, 0, VK_WHOLE_SIZE};
        VkDescriptorImageInfo idi{sampler, ids ? id.view : dummy_id.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkDescriptorBufferInfo mb{mat_buf.buffer, 0, VK_WHOLE_SIZE};
        VkDescriptorBufferInfo pb{prog_buf.buffer, 0, VK_WHOLE_SIZE};
        VkDescriptorImageInfo aa{VK_NULL_HANDLE, aov_alb.view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorImageInfo an{VK_NULL_HANDLE, aov_nrm.view, VK_IMAGE_LAYOUT_GENERAL};
        VkDescriptorBufferInfo db{denoise_buf.buffer, 0, VK_WHOLE_SIZE};

        std::array<VkWriteDescriptorSet, 16> w{};
        for (uint32_t i = 0; i < w.size(); ++i) {
            w[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            w[i].dstSet = pt_set;
            w[i].dstBinding = i;
            w[i].descriptorCount = 1;
        }
        w[0].descriptorType = VK_DESCRIPTOR_TYPE_ACCELERATION_STRUCTURE_KHR;
        w[0].pNext = &asw;
        w[1].descriptorType = w[2].descriptorType = w[3].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;
        w[1].pImageInfo = &acc;
        w[2].pImageInfo = &ax;
        w[3].pImageInfo = &out;
        w[4].descriptorType = w[5].descriptorType = w[7].descriptorType = w[9].descriptorType =
            VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        w[4].pBufferInfo = &ib;
        w[5].pBufferInfo = &lb;
        w[7].pBufferInfo = &ed;
        w[9].pBufferInfo = &stats;
        w[11].descriptorType = w[12].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;
        w[11].pBufferInfo = &mb;
        w[12].pBufferInfo = &pb;
        w[13].descriptorType = w[14].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_IMAGE;   // bindings 14, 15
        w[13].dstBinding = 14;
        w[13].pImageInfo = &aa;
        w[14].dstBinding = 15;
        w[14].pImageInfo = &an;
        w[15].descriptorType = VK_DESCRIPTOR_TYPE_STORAGE_BUFFER;                       // binding 16
        w[15].dstBinding = 16;
        w[15].pBufferInfo = &db;
        w[6].descriptorType = w[10].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        w[6].pImageInfo = &env;
        w[10].pImageInfo = &idi;
        w[8].descriptorType = VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
        w[8].pBufferInfo = &ubo;
        vkUpdateDescriptorSets(device, static_cast<uint32_t>(w.size()), w.data(), 0, nullptr);
    }

    PathTraceResult path_trace(int w, int h, const Mat4& view, const Mat4& proj, const std::vector<DrawItem>& items,
                               const std::vector<Light>& lights, const PathTraceSettings& st, bool reset,
                               const std::vector<PTMaterial>& materials) {
        if (!rt) throw std::runtime_error("hardware ray tracing is not available on " + name);
        if (w <= 0 || h <= 0 || w > 16384 || h > 16384) throw std::invalid_argument("bad path trace size");
        ensure_pt_targets(w, h);
        const bool keep = st.keep_accumulation && pt_ready && pt_samples > 0;
        if (!pt_ready) reset = true;

        uint32_t instance_count = 0;
        std::vector<GpuMesh*> new_blas;
        if (reset) {
            vkDeviceWaitIdle(device);
            new_blas = prepare_scene(items, lights, materials, instance_count);
            if (!keep) pt_samples = 0;
        }

        const int max_samples = std::max(st.max_samples, 1);
        const int add = std::clamp(st.samples, 0, std::max(0, max_samples - pt_samples));
        const bool ids = st.outline && id.image && out_w == w && out_h == h;
        PTParams pp{};
        to_gl((proj * view).inverted(), pp.inv_view_proj);
        to_gl(view.inverted(), pp.cam_to_world);
        put3(pp.world, st.world_color, static_cast<float>(std::max(st.env_strength, 0.0)));
        pp.env[0] = env_loaded ? 1.0f : 0.0f;
        pp.env[1] = static_cast<float>(st.env_rotation * PI / 180.0);
        pp.env[2] = static_cast<float>(env_w);
        pp.env[3] = static_cast<float>(env_h);
        const bool ortho = std::abs(proj.m[15]) > 0.5;   // perspective matrices end in (0 0 -1 0)
        pp.dof[0] = static_cast<float>(std::max(st.aperture, 0.0));
        pp.dof[1] = static_cast<float>(std::max(st.focus_distance, 1e-3));
        pp.dof[2] = ortho ? 1.0f : 0.0f;
        pp.dof[3] = static_cast<float>(light_count);
        pp.frame[0] = add;
        pp.frame[1] = std::clamp(st.max_bounces, 0, 1024);
        pp.frame[2] = static_cast<int32_t>(st.seed);
        pp.frame[3] = ids ? scale : 0;
        pp.film[0] = static_cast<float>(std::exp2(st.exposure));
        pp.film[1] = st.view_transform == 1 ? 1.0f : 0.0f;
        pp.film[2] = st.transparent ? 1.0f : 0.0f;
        pp.film[3] = static_cast<float>(std::max(st.clamp_indirect, 0.0));
        pp.adaptive[0] = static_cast<float>(std::max(st.adaptive_threshold, 0.0));
        pp.adaptive[1] = static_cast<float>(std::max(st.adaptive_min_samples, 1));
        pp.adaptive[2] = static_cast<float>(max_samples);
        pp.sampling[0] = env_mean;
        pp.sampling[1] = static_cast<float>(tree_nodes);
        pp.sampling[2] = static_cast<float>(sun_count);
        last_pp = pp;
        last_ids = ids;
        PathTraceResult res = dispatch(w, h, pp, ids, reset, instance_count, new_blas, reset && !keep);
        pt_samples += add;
        res.samples = pt_samples;
        return res;
    }

    // Runs the path tracing shader once with `pp` (samples, or only the display when pp.frame[0]
    // is 0) and reads the RGBA8 image back.
    PathTraceResult dispatch(int w, int h, const PTParams& pp, bool ids, bool reset, uint32_t instance_count,
                             const std::vector<GpuMesh*>& new_blas, bool clear = true) {
        std::memcpy(pt_ubo.mapped, &pp, sizeof(pp));
        vmaFlushAllocation(allocator, pt_ubo.alloc, 0, VK_WHOLE_SIZE);
        write_pt_descriptors(ids);

        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        constexpr auto GENERAL = VK_IMAGE_LAYOUT_GENERAL;
        constexpr auto CS = VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT;
        constexpr auto RW = VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT;
        constexpr auto CLEAR = VK_PIPELINE_STAGE_2_CLEAR_BIT;
        constexpr auto TW = VK_ACCESS_2_TRANSFER_WRITE_BIT;
        begin();
        if (reset) record_acceleration(instance_count, new_blas);
        if (reset && clear) {
            VkClearColorValue zero{};
            VkImageSubresourceRange range{COLOR, 0, 1, 0, 1};
            for (Image* img : {&accum, &aux, &aov_alb, &aov_nrm})
                barriers({barrier(img->image, COLOR, VK_IMAGE_LAYOUT_UNDEFINED, GENERAL, CS, RW, CLEAR, TW)});
            for (Image* img : {&accum, &aux, &aov_alb, &aov_nrm})
                vkCmdClearColorImage(cmd, img->image, GENERAL, &zero, 1, &range);
            for (Image* img : {&accum, &aux, &aov_alb, &aov_nrm})
                barriers({barrier(img->image, COLOR, GENERAL, GENERAL, CLEAR, TW, CS, RW)});
        } else {
            memory_barrier(CS, RW, CS, RW);   // the last call's accumulation is visible to this one
        }
        vkCmdFillBuffer(cmd, pt_stats.buffer, 0, VK_WHOLE_SIZE, 0);
        memory_barrier(CLEAR | VK_PIPELINE_STAGE_2_COPY_BIT, TW, CS, RW);
        barriers({barrier(pt_out.image, COLOR, VK_IMAGE_LAYOUT_UNDEFINED, GENERAL, VK_PIPELINE_STAGE_2_TOP_OF_PIPE_BIT,
                          0, CS, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT)});
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pt_pipeline);
        vkCmdBindDescriptorSets(cmd, VK_PIPELINE_BIND_POINT_COMPUTE, pt_layout, 0, 1, &pt_set, 0, nullptr);
        vkCmdDispatch(cmd, static_cast<uint32_t>((w + 7) / 8), static_cast<uint32_t>((h + 7) / 8), 1);
        barriers({barrier(pt_out.image, COLOR, GENERAL, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, CS,
                          VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT, VK_PIPELINE_STAGE_2_COPY_BIT,
                          VK_ACCESS_2_TRANSFER_READ_BIT)});
        memory_barrier(CS, VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT, VK_PIPELINE_STAGE_2_HOST_BIT,
                       VK_ACCESS_2_HOST_READ_BIT);
        VkBufferImageCopy region{};
        region.imageSubresource = {COLOR, 0, 0, 1};
        region.imageExtent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
        vkCmdCopyImageToBuffer(cmd, pt_out.image, VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL, pt_readback.buffer, 1, &region);
        host_read_barrier(pt_readback.buffer);
        submit_and_wait();
        pt_ready = true;

        PathTraceResult res;
        vmaInvalidateAllocation(allocator, pt_readback.alloc, 0, VK_WHOLE_SIZE);
        res.rgba.resize(static_cast<size_t>(w) * h * 4);
        std::memcpy(res.rgba.data(), pt_readback.mapped, res.rgba.size());
        vmaInvalidateAllocation(allocator, pt_stats.alloc, 0, VK_WHOLE_SIZE);
        std::memcpy(&res.active_pixels, pt_stats.mapped, 4);
        res.samples = pt_samples;
        return res;
    }

    // The accumulation so far as float images (rgb per pixel): colour, and the denoiser's
    // albedo / normal guides, each averaged over the samples.
    PathTraceAovs read_aovs() {
        if (!pt_ready || pt_samples <= 0) throw std::runtime_error("nothing path traced yet");
        const int w = pt_w, h = pt_h;
        const size_t px = static_cast<size_t>(w) * h;
        const VkDeviceSize one = px * 16;
        Buffer staging = create_buffer(one * 3 + px * 8, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                       VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);
        constexpr auto COLOR = VK_IMAGE_ASPECT_COLOR_BIT;
        constexpr auto GENERAL = VK_IMAGE_LAYOUT_GENERAL;
        constexpr auto CS = VK_PIPELINE_STAGE_2_COMPUTE_SHADER_BIT;
        constexpr auto RW = VK_ACCESS_2_SHADER_STORAGE_READ_BIT | VK_ACCESS_2_SHADER_STORAGE_WRITE_BIT;
        begin();
        int k = 0;
        for (Image* img : {&accum, &aov_alb, &aov_nrm, &aux}) {   // aux (RG32F) last: y = alpha sum
            barriers({barrier(img->image, COLOR, GENERAL, GENERAL, CS, RW, VK_PIPELINE_STAGE_2_COPY_BIT,
                              VK_ACCESS_2_TRANSFER_READ_BIT)});
            VkBufferImageCopy region{};
            region.bufferOffset = one * k++;
            region.imageSubresource = {COLOR, 0, 0, 1};
            region.imageExtent = {static_cast<uint32_t>(w), static_cast<uint32_t>(h), 1};
            vkCmdCopyImageToBuffer(cmd, img->image, GENERAL, staging.buffer, 1, &region);
            barriers({barrier(img->image, COLOR, GENERAL, GENERAL, VK_PIPELINE_STAGE_2_COPY_BIT,
                              VK_ACCESS_2_TRANSFER_READ_BIT, CS, RW)});
        }
        host_read_barrier(staging.buffer);
        submit_and_wait();
        vmaInvalidateAllocation(allocator, staging.alloc, 0, VK_WHOLE_SIZE);
        const float* src = static_cast<const float*>(staging.mapped);
        PathTraceAovs out;
        out.width = w;
        out.height = h;
        out.samples = pt_samples;
        out.color.resize(px * 3);
        out.albedo.resize(px * 3);
        out.normal.resize(px * 3);
        out.alpha.resize(px);
        for (size_t i = 0; i < px; ++i) {
            const float n = std::max(src[i * 4 + 3], 1.0f);
            out.alpha[i] = std::clamp(src[px * 12 + i * 2 + 1] / n, 0.0f, 1.0f);
            for (int c = 0; c < 3; ++c) {
                out.color[i * 3 + c] = src[i * 4 + c] / n;
                out.albedo[i * 3 + c] = src[px * 4 + i * 4 + c] / n;
                out.normal[i * 3 + c] = src[px * 8 + i * 4 + c] / n;
            }
        }
        destroy_buffer(staging);
        return out;
    }

    // Shows `rgb` (e.g. denoised read_aovs().color) through the view transform, film settings
    // and selection outline of the last path_trace call. Adds no samples.
    PathTraceResult display(const std::vector<float>& rgb, const PathTraceSettings& st) {
        if (!pt_ready) throw std::runtime_error("nothing path traced yet");
        const size_t n = static_cast<size_t>(pt_w) * pt_h * 3;
        if (rgb.size() != n) throw std::invalid_argument("display needs width*height*3 floats");
        std::memcpy(denoise_buf.mapped, rgb.data(), n * 4);
        vmaFlushAllocation(allocator, denoise_buf.alloc, 0, VK_WHOLE_SIZE);
        PTParams pp = last_pp;
        pp.frame[0] = 0;
        pp.adaptive[3] = 1.0f;
        pp.film[0] = static_cast<float>(std::exp2(st.exposure));
        pp.film[1] = st.view_transform == 1 ? 1.0f : 0.0f;
        pp.film[2] = st.transparent ? 1.0f : 0.0f;
        const bool ids = last_ids && st.outline;
        if (!ids) pp.frame[3] = 0;
        return dispatch(pt_w, pt_h, pp, ids, false, 0, {});
    }

    // -- meshes ------------------------------------------------------------------------------------
    void upload(uint32_t key, const std::vector<Vec3>& verts, const std::vector<std::vector<int>>& faces,
                double smooth_angle_deg, const std::vector<float>& uvs, const std::vector<float>& colors) {
        const int nv = static_cast<int>(verts.size());
        size_t corner_total = 0;
        for (const auto& f : faces) corner_total += f.size();
        if (!uvs.empty() && uvs.size() != corner_total * 2)
            throw std::invalid_argument("uvs need 2 values per face corner");
        if (!colors.empty() && colors.size() != corner_total * 4)
            throw std::invalid_argument("colors need 4 values per face corner");
        std::vector<Vec3> face_area_n(faces.size());   // Newell vector: direction = normal, length = 2 * area
        std::vector<Vec3> face_n(faces.size());
        for (size_t fi = 0; fi < faces.size(); ++fi) {
            const auto& f = faces[fi];
            for (int i : f)
                if (i < 0 || i >= nv) throw std::out_of_range("face references a missing vertex");
            Vec3 n;
            for (size_t i = 0; i < f.size(); ++i) {
                const Vec3& a = verts[f[i]];
                const Vec3& b = verts[f[(i + 1) % f.size()]];
                n.x += (a.y - b.y) * (a.z + b.z);
                n.y += (a.z - b.z) * (a.x + b.x);
                n.z += (a.x - b.x) * (a.y + b.y);
            }
            face_area_n[fi] = n;
            face_n[fi] = n.normalized();
        }

        // Auto smooth: a corner's normal averages the faces around its vertex whose normals are
        // within the angle of this face's normal (area weighted). Hard edges stay hard.
        const bool smooth = smooth_angle_deg > 0.0;
        std::vector<std::vector<uint32_t>> vert_faces;
        const double cos_limit = std::cos(std::min(smooth_angle_deg, 180.0) * 3.14159265358979 / 180.0) - 1e-6;
        if (smooth) {
            vert_faces.resize(nv);
            for (size_t fi = 0; fi < faces.size(); ++fi)
                for (int i : faces[fi]) vert_faces[i].push_back(static_cast<uint32_t>(fi));
        }
        auto corner_normal = [&](size_t fi, int v) {
            if (!smooth) return face_n[fi];
            Vec3 sum;
            for (uint32_t other : vert_faces[v])
                if (face_n[other].dot(face_n[fi]) >= cos_limit) sum = sum + face_area_n[other];
            const Vec3 n = sum.normalized();
            return n.length() > 0.5 ? n : face_n[fi];
        };

        std::vector<Vertex> tris;
        size_t corner = 0;
        for (size_t fi = 0; fi < faces.size(); ++fi) {
            const auto& f = faces[fi];
            const size_t first = corner;
            corner += f.size();
            if (f.size() < 3) continue;
            std::vector<Vertex> corners;
            corners.reserve(f.size());
            for (size_t k = 0; k < f.size(); ++k) {
                const int v = f[k];
                const Vec3& p = verts[v];
                const Vec3 n = corner_normal(fi, v);
                const float u = uvs.empty() ? 0.0f : uvs[(first + k) * 2];
                const float w = uvs.empty() ? 0.0f : uvs[(first + k) * 2 + 1];
                Vertex cv{{static_cast<float>(p.x), static_cast<float>(p.y), static_cast<float>(p.z)},
                          {static_cast<float>(n.x), static_cast<float>(n.y), static_cast<float>(n.z)},
                          {u, w},
                          {1.0f, 1.0f, 1.0f, 1.0f}};
                if (!colors.empty())
                    for (int ch = 0; ch < 4; ++ch) cv.color[ch] = colors[(first + k) * 4 + static_cast<size_t>(ch)];
                corners.push_back(cv);
            }
            for (size_t i = 1; i + 1 < corners.size(); ++i) {
                tris.push_back(corners[0]);
                tris.push_back(corners[i]);
                tris.push_back(corners[i + 1]);
            }
        }
        remove(key);
        GpuMesh m;
        m.vertex_count = static_cast<uint32_t>(tris.size());
        if (!tris.empty()) {
            const VkDeviceSize bytes = tris.size() * sizeof(Vertex);
            VkBufferUsageFlags usage = VK_BUFFER_USAGE_VERTEX_BUFFER_BIT;
            if (rt)   // the path tracer reads vertices by address and builds a BLAS from them
                usage |= VK_BUFFER_USAGE_SHADER_DEVICE_ADDRESS_BIT | VK_BUFFER_USAGE_STORAGE_BUFFER_BIT |
                         VK_BUFFER_USAGE_ACCELERATION_STRUCTURE_BUILD_INPUT_READ_ONLY_BIT_KHR;
            m.vb = create_buffer(bytes, usage,
                                 VMA_ALLOCATION_CREATE_HOST_ACCESS_SEQUENTIAL_WRITE_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);
            std::memcpy(m.vb.mapped, tris.data(), bytes);
            vmaFlushAllocation(allocator, m.vb.alloc, 0, VK_WHOLE_SIZE);
        }
        meshes[key] = m;
    }

    void remove(uint32_t key) {
        auto it = meshes.find(key);
        if (it == meshes.end()) return;
        // Rendering is synchronous (each frame waits on its fence), so the GPU is idle here.
        destroy_accel(it->second.blas);
        destroy_buffer(it->second.vb);
        meshes.erase(it);
    }
};

// -------------------------------------------------------------------------------------------------
VulkanViewport::VulkanViewport() : impl_(std::make_unique<Impl>()) {
    try {
        impl_->init();
    } catch (...) {
        impl_->shutdown();
        throw;
    }
}

VulkanViewport::~VulkanViewport() { impl_->shutdown(); }

std::string VulkanViewport::device_name() const { return impl_->name; }
bool VulkanViewport::ray_tracing_supported() const { return impl_->rt; }

void VulkanViewport::upload_mesh(uint32_t key, const std::vector<Vec3>& verts,
                                 const std::vector<std::vector<int>>& faces, double smooth_angle_deg,
                                 const std::vector<float>& uvs, const std::vector<float>& colors) {
    std::lock_guard lock(impl_->mutex);
    impl_->upload(key, verts, faces, smooth_angle_deg, uvs, colors);
}

void VulkanViewport::remove_mesh(uint32_t key) {
    std::lock_guard lock(impl_->mutex);
    impl_->remove(key);
}

bool VulkanViewport::has_mesh(uint32_t key) const {
    std::lock_guard lock(impl_->mutex);
    return impl_->meshes.count(key) != 0;
}

void VulkanViewport::clear_meshes() {
    std::lock_guard lock(impl_->mutex);
    for (auto& [k, m] : impl_->meshes) {
        impl_->destroy_accel(m.blas);
        impl_->destroy_buffer(m.vb);
    }
    impl_->meshes.clear();
}

void VulkanViewport::render(int width, int height, const Mat4& view, const Mat4& proj,
                            const std::vector<DrawItem>& items, const ViewportSettings& settings,
                            std::vector<uint8_t>& out) {
    std::lock_guard lock(impl_->mutex);
    impl_->render(width, height, view, proj, items, settings, out);
}

uint32_t VulkanViewport::pick(int x, int y) {
    std::lock_guard lock(impl_->mutex);
    return impl_->pick(x, y);
}

PassImage VulkanViewport::read_pass(const std::string& name) {
    std::lock_guard lock(impl_->mutex);
    return impl_->read_pass(name);
}

PathTraceResult VulkanViewport::path_trace(int width, int height, const Mat4& view, const Mat4& proj,
                                           const std::vector<DrawItem>& items, const std::vector<Light>& lights,
                                           const PathTraceSettings& settings, bool reset,
                                           const std::vector<PTMaterial>& materials) {
    std::lock_guard lock(impl_->mutex);
    return impl_->path_trace(width, height, view, proj, items, lights, settings, reset, materials);
}

PathTraceAovs VulkanViewport::read_aovs() {
    std::lock_guard lock(impl_->mutex);
    return impl_->read_aovs();
}

PathTraceResult VulkanViewport::display(const std::vector<float>& rgb, const PathTraceSettings& settings) {
    std::lock_guard lock(impl_->mutex);
    return impl_->display(rgb, settings);
}

void VulkanViewport::set_texture(uint32_t slot, int width, int height, const std::vector<uint8_t>& rgba, bool srgb) {
    std::lock_guard lock(impl_->mutex);
    impl_->set_texture(slot, width, height, rgba, srgb);
}

void VulkanViewport::remove_texture(uint32_t slot) {
    std::lock_guard lock(impl_->mutex);
    impl_->remove_texture(slot);
}

void VulkanViewport::set_volume_grid(uint32_t slot, int nx, int ny, int nz, const std::vector<float>& values) {
    std::lock_guard lock(impl_->mutex);
    impl_->set_volume_grid(slot, nx, ny, nz, values);
}

void VulkanViewport::remove_volume_grid(uint32_t slot) {
    std::lock_guard lock(impl_->mutex);
    impl_->remove_volume_grid(slot);
}

void VulkanViewport::set_environment(int width, int height, const std::vector<float>& rgb) {
    std::lock_guard lock(impl_->mutex);
    impl_->upload_environment(width, height, rgb);
}

void VulkanViewport::load_environment(const std::string& hdr_path) {
    HdrImage img = load_hdr(hdr_path);
    std::lock_guard lock(impl_->mutex);
    impl_->upload_environment(img.width, img.height, img.rgb);
}

void VulkanViewport::clear_environment() {
    std::lock_guard lock(impl_->mutex);
    if (!impl_->rt) return;
    impl_->upload_environment(1, 1, {0.0f, 0.0f, 0.0f});
    impl_->env_loaded = false;
}

bool VulkanViewport::has_environment() const {
    std::lock_guard lock(impl_->mutex);
    return impl_->env_loaded;
}

}  // namespace easy3d
