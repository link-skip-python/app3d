// Offscreen Vulkan deferred viewport. See vk_viewport.hpp for the design.
#include "easy3d/vk_viewport.hpp"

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
#include "shaders/gbuffer_vert.h"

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
    float n0[4], n1[4], n2[4];   // w: metallic, roughness, unused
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
};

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

struct GpuMesh {
    Buffer vb;
    uint32_t vertex_count = 0;
};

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
    std::string name;
    bool rt = false;

    VkCommandPool pool = VK_NULL_HANDLE;
    VkCommandBuffer cmd = VK_NULL_HANDLE;
    VkFence fence = VK_NULL_HANDLE;
    VkSampler sampler = VK_NULL_HANDLE;

    VkPipelineLayout gb_layout = VK_NULL_HANDLE;
    VkPipeline gb_pipeline = VK_NULL_HANDLE;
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
        char* val = nullptr;   // decision #92: validation layers in dev builds via EASY3D_VK_VALIDATION=1
        size_t len = 0;
#ifdef _MSC_VER
        if (_dupenv_s(&val, &len, "EASY3D_VK_VALIDATION") != 0) val = nullptr;
        const bool validation = val && val[0] == '1';
        std::free(val);
#else
        val = std::getenv("EASY3D_VK_VALIDATION");
        const bool validation = val && val[0] == '1';
        (void)len;
#endif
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
        name = phys.value().name;
        if (phys.value().properties.limits.maxPushConstantsSize < sizeof(GBufferPush))
            throw std::runtime_error("GPU allows too few push constant bytes");
        rt = phys.value().is_extension_present(VK_KHR_RAY_TRACING_PIPELINE_EXTENSION_NAME) &&
             phys.value().is_extension_present(VK_KHR_ACCELERATION_STRUCTURE_EXTENSION_NAME);

        auto dev = vkb::DeviceBuilder(phys.value()).build();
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
        aci.physicalDevice = phys.value().physical_device;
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
    }

    void shutdown() {
        if (device) vkDeviceWaitIdle(device);
        for (auto& [k, m] : meshes) destroy_buffer(m.vb);
        meshes.clear();
        destroy_targets();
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
    Buffer create_buffer(VkDeviceSize size, VkBufferUsageFlags usage, VmaAllocationCreateFlags flags) {
        Buffer b;
        b.size = size;
        VkBufferCreateInfo bci{VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO};
        bci.size = size;
        bci.usage = usage;
        VmaAllocationCreateInfo aci{};
        aci.usage = VMA_MEMORY_USAGE_AUTO;
        aci.flags = flags;
        VmaAllocationInfo info{};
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

    VkDescriptorSetLayout make_set_layout(const std::vector<VkDescriptorSetLayoutBinding>& binds) {
        VkDescriptorSetLayoutCreateInfo dci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        dci.bindingCount = static_cast<uint32_t>(binds.size());
        dci.pBindings = binds.data();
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
        VkVertexInputAttributeDescription attrs[2] = {
            {0, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, pos)},
            {1, 0, VK_FORMAT_R32G32B32_SFLOAT, offsetof(Vertex, normal)},
        };
        VkPipelineVertexInputStateCreateInfo vin{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        vin.vertexBindingDescriptionCount = 1;
        vin.pVertexBindingDescriptions = &bind;
        vin.vertexAttributeDescriptionCount = 2;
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
        for (const DrawItem& it : items) {
            auto found = meshes.find(it.mesh_key);
            if (found == meshes.end() || found->second.vertex_count == 0) continue;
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
            vkCmdPushConstants(cmd, gb_layout, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0,
                               sizeof(p), &p);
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

    // -- meshes ------------------------------------------------------------------------------------
    void upload(uint32_t key, const std::vector<Vec3>& verts, const std::vector<std::vector<int>>& faces,
                double smooth_angle_deg) {
        const int nv = static_cast<int>(verts.size());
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
        for (size_t fi = 0; fi < faces.size(); ++fi) {
            const auto& f = faces[fi];
            if (f.size() < 3) continue;
            std::vector<Vertex> corners;
            corners.reserve(f.size());
            for (int v : f) {
                const Vec3& p = verts[v];
                const Vec3 n = corner_normal(fi, v);
                corners.push_back({{static_cast<float>(p.x), static_cast<float>(p.y), static_cast<float>(p.z)},
                                   {static_cast<float>(n.x), static_cast<float>(n.y), static_cast<float>(n.z)}});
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
            m.vb = create_buffer(bytes, VK_BUFFER_USAGE_VERTEX_BUFFER_BIT,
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
                                 const std::vector<std::vector<int>>& faces, double smooth_angle_deg) {
    std::lock_guard lock(impl_->mutex);
    impl_->upload(key, verts, faces, smooth_angle_deg);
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
    for (auto& [k, m] : impl_->meshes) impl_->destroy_buffer(m.vb);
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

}  // namespace easy3d
