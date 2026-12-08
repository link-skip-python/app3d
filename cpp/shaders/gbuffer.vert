#version 450
// G-buffer pass (decision #21). Push constants are exactly 128 bytes (the guaranteed minimum).
layout(location = 0) in vec3 inPos;
layout(location = 1) in vec3 inNormal;

layout(push_constant) uniform Push {
    mat4 mvp;        // Vulkan clip space (y down, z 0..1)
    vec4 nrm0;       // view-space normal matrix columns
    vec4 nrm1;
    vec4 nrm2;
    vec4 colorId;    // rgb = albedo, a = uintBitsToFloat(objectId | flags << 24)
} pc;

layout(location = 0) out vec3 vNormal;

void main() {
    gl_Position = pc.mvp * vec4(inPos, 1.0);
    vNormal = mat3(pc.nrm0.xyz, pc.nrm1.xyz, pc.nrm2.xyz) * inNormal;
}
