#version 450
// G-buffer pass (decision #21). Push constants: 144 bytes (checked against the device limit).
layout(location = 0) in vec3 inPos;
layout(location = 1) in vec3 inNormal;
layout(location = 2) in vec4 inColor;   // colour attribute (sRGB), white without one
layout(location = 3) in vec2 inUV;

layout(push_constant) uniform Push {
    mat4 mvp;        // Vulkan clip space (y down, z 0..1)
    vec4 nrm0;       // world-space normal matrix columns; w = metallic, roughness, unused
    vec4 nrm1;
    vec4 nrm2;
    vec4 colorId;    // rgb = base colour (sRGB), a = uintBitsToFloat(objectId | flags << 24)
    vec4 emission;   // rgb = linear emission (colour * strength)
} pc;

layout(location = 0) out vec3 vNormal;
layout(location = 1) out vec4 vColor;
layout(location = 2) out vec2 vUV;

void main() {
    gl_Position = pc.mvp * vec4(inPos, 1.0);
    vNormal = mat3(pc.nrm0.xyz, pc.nrm1.xyz, pc.nrm2.xyz) * inNormal;
    vColor = inColor;
    vUV = inUV;
}
