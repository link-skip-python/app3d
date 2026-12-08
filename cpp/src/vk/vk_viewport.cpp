// Offscreen Vulkan deferred viewport. See vk_viewport.hpp for the design.
#include "app3d/vk_viewport.hpp"

#include <volk.h>

#define VMA_STATIC_VULKAN_FUNCTIONS 0
#define VMA_DYNAMIC_VULKAN_FUNCTIONS 0
#include <vk_mem_alloc.h>

#include <VkBootstrap.h>

#include <algorithm>
#include <array>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <stdexcept>
#include <unordered_map>

#include "shaders/composite_frag.h"
#include "shaders/composite_vert.h"
#include "shaders/downsample_frag.h"
#include "shaders/gbuffer_frag.h"
#include "shaders/gbuffer_vert.h"

namespace app3d {

namespace {

void check(VkResult r, const char* what) {
    if (r != VK_SUCCESS) throw std::runtime_error(std::string("Vulkan: ") + what + " failed (" + std::to_string(r) + ")");
}

constexpr VkFormat FMT_ALBEDO = VK_FORMAT_R8G8B8A8_UNORM;
constexpr VkFormat FMT_NORMAL = VK_FORMAT_R16G16B16A16_SFLOAT;
constexpr VkFormat FMT_ID = VK_FORMAT_R32_UINT;
constexpr VkFormat FMT_DEPTH = VK_FORMAT_D32_SFLOAT;
constexpr VkFormat FMT_OUT = VK_FORMAT_R8G8B8A8_UNORM;

// Python matrices are row-major for column vectors; GLSL wants column-major storage.
void to_gl(const Mat4& a, float* out) {
    for (int r = 0; r < 4; ++r)
        for (int c = 0; c < 4; ++c) out[c * 4 + r] = static_cast<float>(a.m[r * 4 + c]);
}

// OpenGL clip space (y up, z -1..1) -> Vulkan clip space (y down, z 0..1).
Mat4 gl_to_vk() {
    Mat4 c;
    c.m = {1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 0.5, 0.5, 0, 0, 0, 1};
    return c;
}

struct GBufferPush {   // 128 bytes, matches gbuffer.vert/.frag
    float mvp[16];
    float n0[4], n1[4], n2[4];
    float color[3];
    uint32_t id_bits;
};
static_assert(sizeof(GBufferPush) == 128);

struct CompositePush {   // matches composite.frag
    float inv_view_proj[16];
    float params[4];
    float bg_top[4];
    float bg_bottom[4];
};
static_assert(sizeof(CompositePush) == 112);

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

}  // namespace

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

    int width = 0, height = 0;     // internal (supersampled) size
    int out_w = 0, out_h = 0;      // output size
    int scale = 1;
    Image albedo, normal, id, depth, color_hi, output;
    Buffer readback, pick_buf;
    bool have_frame = false;

    std::unordered_map<uint32_t, GpuMesh> meshes;
    mutable std::mutex mutex;

    // ---------------------------------------------------------------------------------------------
    void init() {
        check(volkInitialize(), "volkInitialize (is a Vulkan driver installed?)");

        vkb::InstanceBuilder ib(vkGetInstanceProcAddr);
        ib.set_app_name("App3D").set_engine_name("App3D").require_api_version(1, 3, 0).set_headless(true);
        const char* val = std::getenv("APP3D_VK_VALIDATION");   // decision #92: validation in dev builds
        if (val && val[0] == '1') ib.request_validation_layers(true).use_default_debug_messenger();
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

        create_pipelines();
        pick_buf = create_buffer(4, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                 VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);
    }

    void shutdown() {
        if (device) vkDeviceWaitIdle(device);
        for (auto& [k, m] : meshes) destroy_buffer(m.vb);
        meshes.clear();
        destroy_targets();
        destroy_buffer(pick_buf);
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
        destroy_image(albedo);
        destroy_image(normal);
        destroy_image(id);
        destroy_image(depth);
        destroy_image(color_hi);
        destroy_image(output);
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
        const auto color = VK_IMAGE_ASPECT_COLOR_BIT;
        albedo = create_image(FMT_ALBEDO, att | sampled, color, width, height);
        normal = create_image(FMT_NORMAL, att | sampled, color, width, height);
        id = create_image(FMT_ID, att | sampled | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, color, width, height);
        depth = create_image(FMT_DEPTH, VK_IMAGE_USAGE_DEPTH_STENCIL_ATTACHMENT_BIT | sampled, VK_IMAGE_ASPECT_DEPTH_BIT,
                             width, height);
        color_hi = create_image(FMT_OUT, att | sampled, color, width, height);
        output = create_image(FMT_OUT, att | VK_IMAGE_USAGE_TRANSFER_SRC_BIT, color, w, h);
        readback = create_buffer(static_cast<VkDeviceSize>(w) * h * 4, VK_BUFFER_USAGE_TRANSFER_DST_BIT,
                                 VMA_ALLOCATION_CREATE_HOST_ACCESS_RANDOM_BIT | VMA_ALLOCATION_CREATE_MAPPED_BIT);

        VkDescriptorImageInfo hi{sampler, color_hi.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        VkWriteDescriptorSet hw{VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET};
        hw.dstSet = ds_set;
        hw.dstBinding = 0;
        hw.descriptorCount = 1;
        hw.descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
        hw.pImageInfo = &hi;
        vkUpdateDescriptorSets(device, 1, &hw, 0, nullptr);

        std::array<VkDescriptorImageInfo, 4> infos{};
        infos[0] = {sampler, albedo.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        infos[1] = {sampler, normal.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        infos[2] = {sampler, id.view, VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL};
        infos[3] = {sampler, depth.view, VK_IMAGE_LAYOUT_DEPTH_STENCIL_READ_ONLY_OPTIMAL};
        std::array<VkWriteDescriptorSet, 4> writes{};
        for (uint32_t i = 0; i < 4; ++i) {
            writes[i].sType = VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET;
            writes[i].dstSet = desc_set;
            writes[i].dstBinding = i;
            writes[i].descriptorCount = 1;
            writes[i].descriptorType = VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
            writes[i].pImageInfo = &infos[i];
        }
        vkUpdateDescriptorSets(device, 4, writes.data(), 0, nullptr);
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

    void create_pipelines() {
        // G-buffer
        VkPushConstantRange gpr{VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(GBufferPush)};
        VkPipelineLayoutCreateInfo lci{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        lci.pushConstantRangeCount = 1;
        lci.pPushConstantRanges = &gpr;
        check(vkCreatePipelineLayout(device, &lci, nullptr, &gb_layout), "vkCreatePipelineLayout");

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
        gb_pipeline = build_pipeline(gvs, gfs, gb_layout, vin, {FMT_ALBEDO, FMT_NORMAL, FMT_ID}, true);
        vkDestroyShaderModule(device, gvs, nullptr);
        vkDestroyShaderModule(device, gfs, nullptr);

        // Composite
        std::array<VkDescriptorSetLayoutBinding, 4> binds{};
        for (uint32_t i = 0; i < 4; ++i)
            binds[i] = {i, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_FRAGMENT_BIT, nullptr};
        VkDescriptorSetLayoutCreateInfo dci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        dci.bindingCount = 4;
        dci.pBindings = binds.data();
        check(vkCreateDescriptorSetLayout(device, &dci, nullptr, &comp_set_layout), "vkCreateDescriptorSetLayout");

        VkPushConstantRange cpr{VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(CompositePush)};
        VkPipelineLayoutCreateInfo cli{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        cli.setLayoutCount = 1;
        cli.pSetLayouts = &comp_set_layout;
        cli.pushConstantRangeCount = 1;
        cli.pPushConstantRanges = &cpr;
        check(vkCreatePipelineLayout(device, &cli, nullptr, &comp_layout), "vkCreatePipelineLayout");

        VkPipelineVertexInputStateCreateInfo empty{VK_STRUCTURE_TYPE_PIPELINE_VERTEX_INPUT_STATE_CREATE_INFO};
        VkShaderModule cvs = module(composite_vert, sizeof(composite_vert));
        VkShaderModule cfs = module(composite_frag, sizeof(composite_frag));
        comp_pipeline = build_pipeline(cvs, cfs, comp_layout, empty, {FMT_OUT}, false);

        // Supersample resolve (reuses the fullscreen-triangle vertex shader)
        VkDescriptorSetLayoutBinding hb{0, VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 1, VK_SHADER_STAGE_FRAGMENT_BIT,
                                        nullptr};
        VkDescriptorSetLayoutCreateInfo hdci{VK_STRUCTURE_TYPE_DESCRIPTOR_SET_LAYOUT_CREATE_INFO};
        hdci.bindingCount = 1;
        hdci.pBindings = &hb;
        check(vkCreateDescriptorSetLayout(device, &hdci, nullptr, &ds_set_layout), "vkCreateDescriptorSetLayout");
        VkPushConstantRange dpr{VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(int32_t)};
        VkPipelineLayoutCreateInfo dli{VK_STRUCTURE_TYPE_PIPELINE_LAYOUT_CREATE_INFO};
        dli.setLayoutCount = 1;
        dli.pSetLayouts = &ds_set_layout;
        dli.pushConstantRangeCount = 1;
        dli.pPushConstantRanges = &dpr;
        check(vkCreatePipelineLayout(device, &dli, nullptr, &ds_layout), "vkCreatePipelineLayout");
        VkShaderModule dfs = module(downsample_frag, sizeof(downsample_frag));
        ds_pipeline = build_pipeline(cvs, dfs, ds_layout, empty, {FMT_OUT}, false);
        vkDestroyShaderModule(device, dfs, nullptr);
        vkDestroyShaderModule(device, cvs, nullptr);
        vkDestroyShaderModule(device, cfs, nullptr);

        VkDescriptorPoolSize ps{VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER, 5};
        VkDescriptorPoolCreateInfo pci{VK_STRUCTURE_TYPE_DESCRIPTOR_POOL_CREATE_INFO};
        pci.maxSets = 2;
        pci.poolSizeCount = 1;
        pci.pPoolSizes = &ps;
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

    // ---------------------------------------------------------------------------------------------
    void render(int w, int h, const Mat4& view, const Mat4& proj, const std::vector<DrawItem>& items,
                const ViewportSettings& st, std::vector<uint8_t>& out) {
        if (w <= 0 || h <= 0) throw std::invalid_argument("render size must be positive");
        int s = std::clamp(st.supersample, 1, 4);
        while (s > 1 && (static_cast<int64_t>(w) * s > 16384 || static_cast<int64_t>(h) * s > 16384)) --s;
        ensure_targets(w, h, s);
        const int iw = width, ih = height;   // internal (supersampled) size
        const Mat4 view_proj = gl_to_vk() * proj * view;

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
            barrier(depth.image, VK_IMAGE_ASPECT_DEPTH_BIT, UNDEF, VK_IMAGE_LAYOUT_DEPTH_ATTACHMENT_OPTIMAL, TOP, 0,
                    DEPTH_TESTS, DEPTH_RW),
        });
        VkClearValue zero{};
        std::array<VkRenderingAttachmentInfo, 3> gatts = {color_att(albedo.view, zero), color_att(normal.view, zero),
                                                          color_att(id.view, zero)};
        VkRenderingAttachmentInfo datt{VK_STRUCTURE_TYPE_RENDERING_ATTACHMENT_INFO};
        datt.imageView = depth.view;
        datt.imageLayout = VK_IMAGE_LAYOUT_DEPTH_ATTACHMENT_OPTIMAL;
        datt.loadOp = VK_ATTACHMENT_LOAD_OP_CLEAR;
        datt.storeOp = VK_ATTACHMENT_STORE_OP_STORE;
        datt.clearValue.depthStencil = {1.0f, 0};
        VkRenderingInfo ri{VK_STRUCTURE_TYPE_RENDERING_INFO};
        ri.renderArea = {{0, 0}, {static_cast<uint32_t>(iw), static_cast<uint32_t>(ih)}};
        ri.layerCount = 1;
        ri.colorAttachmentCount = 3;
        ri.pColorAttachments = gatts.data();
        ri.pDepthAttachment = &datt;
        vkCmdBeginRendering(cmd, &ri);
        vkCmdBindPipeline(cmd, VK_PIPELINE_BIND_POINT_GRAPHICS, gb_pipeline);
        set_viewport(iw, ih);
        for (const DrawItem& it : items) {
            auto found = meshes.find(it.mesh_key);
            if (found == meshes.end() || found->second.vertex_count == 0) continue;
            const Mat4 model_view = view * it.model;
            const Mat4 nrm = model_view.inverted().transposed();
            GBufferPush p{};
            to_gl(view_proj * it.model, p.mvp);
            float* cols[3] = {p.n0, p.n1, p.n2};
            for (int c = 0; c < 3; ++c)
                for (int r = 0; r < 3; ++r) cols[c][r] = static_cast<float>(nrm.m[r * 4 + c]);
            p.color[0] = static_cast<float>(it.color.x);
            p.color[1] = static_cast<float>(it.color.y);
            p.color[2] = static_cast<float>(it.color.z);
            p.id_bits = (it.object_id & 0xFFFFFFu) | (it.flags << 24);
            vkCmdPushConstants(cmd, gb_layout, VK_SHADER_STAGE_VERTEX_BIT | VK_SHADER_STAGE_FRAGMENT_BIT, 0,
                               sizeof(p), &p);
            VkDeviceSize off = 0;
            vkCmdBindVertexBuffers(cmd, 0, 1, &found->second.vb.buffer, &off);
            vkCmdDraw(cmd, found->second.vertex_count, 1, 0, 0);
        }
        vkCmdEndRendering(cmd);

        // 2. Composite
        barriers({
            barrier(albedo.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(normal.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
            barrier(id.image, COLOR, ATT, SRO, COLOR_OUT, COLOR_W, FRAG, READ),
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
        CompositePush cp{};
        to_gl(view_proj.inverted(), cp.inv_view_proj);
        cp.params[0] = st.show_grid ? 1.0f : 0.0f;
        cp.params[1] = static_cast<float>(st.grid_fade);
        cp.params[2] = st.show_overlays ? 1.0f : 0.0f;
        cp.params[3] = static_cast<float>(s);
        cp.bg_top[0] = static_cast<float>(st.bg_top.x);
        cp.bg_top[1] = static_cast<float>(st.bg_top.y);
        cp.bg_top[2] = static_cast<float>(st.bg_top.z);
        cp.bg_bottom[0] = static_cast<float>(st.bg_bottom.x);
        cp.bg_bottom[1] = static_cast<float>(st.bg_bottom.y);
        cp.bg_bottom[2] = static_cast<float>(st.bg_bottom.z);
        vkCmdPushConstants(cmd, comp_layout, VK_SHADER_STAGE_FRAGMENT_BIT, 0, sizeof(cp), &cp);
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
        VkBufferMemoryBarrier2 host{VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER_2};
        host.srcStageMask = VK_PIPELINE_STAGE_2_COPY_BIT;
        host.srcAccessMask = VK_ACCESS_2_TRANSFER_WRITE_BIT;
        host.dstStageMask = VK_PIPELINE_STAGE_2_HOST_BIT;
        host.dstAccessMask = VK_ACCESS_2_HOST_READ_BIT;
        host.srcQueueFamilyIndex = host.dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED;
        host.buffer = readback.buffer;
        host.size = VK_WHOLE_SIZE;
        barriers({}, &host);
        submit_and_wait();

        vmaInvalidateAllocation(allocator, readback.alloc, 0, VK_WHOLE_SIZE);
        out.resize(static_cast<size_t>(w) * h * 4);
        std::memcpy(out.data(), readback.mapped, out.size());
        have_frame = true;
    }

    uint32_t pick(int x, int y) {
        if (!have_frame || x < 0 || y < 0 || x >= out_w || y >= out_h) return 0;
        // Sample the centre of the s x s block that makes up this output pixel.
        x = x * scale + scale / 2;
        y = y * scale + scale / 2;
        begin();
        constexpr auto SRO = VK_IMAGE_LAYOUT_SHADER_READ_ONLY_OPTIMAL;
        constexpr auto SRC = VK_IMAGE_LAYOUT_TRANSFER_SRC_OPTIMAL;
        barriers({barrier(id.image, VK_IMAGE_ASPECT_COLOR_BIT, SRO, SRC, VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, 0,
                          VK_PIPELINE_STAGE_2_COPY_BIT, VK_ACCESS_2_TRANSFER_READ_BIT)});
        VkBufferImageCopy region{};
        region.imageSubresource = {VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1};
        region.imageOffset = {x, y, 0};
        region.imageExtent = {1, 1, 1};
        vkCmdCopyImageToBuffer(cmd, id.image, SRC, pick_buf.buffer, 1, &region);
        barriers({barrier(id.image, VK_IMAGE_ASPECT_COLOR_BIT, SRC, SRO, VK_PIPELINE_STAGE_2_COPY_BIT, 0,
                          VK_PIPELINE_STAGE_2_FRAGMENT_SHADER_BIT, VK_ACCESS_2_SHADER_SAMPLED_READ_BIT)});
        submit_and_wait();
        vmaInvalidateAllocation(allocator, pick_buf.alloc, 0, VK_WHOLE_SIZE);
        uint32_t v = 0;
        std::memcpy(&v, pick_buf.mapped, 4);
        return v;
    }

    void upload(uint32_t key, const std::vector<Vec3>& verts, const std::vector<std::vector<int>>& faces) {
        std::vector<Vertex> tris;
        const int nv = static_cast<int>(verts.size());
        for (const auto& f : faces) {
            if (f.size() < 3) continue;
            bool valid = true;
            for (int i : f) valid = valid && i >= 0 && i < nv;
            if (!valid) throw std::out_of_range("face references a missing vertex");
            Vec3 n;   // Newell normal: robust for non-planar polygons
            for (size_t i = 0; i < f.size(); ++i) {
                const Vec3& a = verts[f[i]];
                const Vec3& b = verts[f[(i + 1) % f.size()]];
                n.x += (a.y - b.y) * (a.z + b.z);
                n.y += (a.z - b.z) * (a.x + b.x);
                n.z += (a.x - b.x) * (a.y + b.y);
            }
            n = n.normalized();
            auto vtx = [&](int i) {
                const Vec3& p = verts[i];
                return Vertex{{static_cast<float>(p.x), static_cast<float>(p.y), static_cast<float>(p.z)},
                              {static_cast<float>(n.x), static_cast<float>(n.y), static_cast<float>(n.z)}};
            };
            for (size_t i = 1; i + 1 < f.size(); ++i) {
                tris.push_back(vtx(f[0]));
                tris.push_back(vtx(f[i]));
                tris.push_back(vtx(f[i + 1]));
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
                                 const std::vector<std::vector<int>>& faces) {
    std::lock_guard lock(impl_->mutex);
    impl_->upload(key, verts, faces);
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

}  // namespace app3d
