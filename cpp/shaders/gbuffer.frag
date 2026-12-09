#version 450
layout(location = 0) in vec3 vNormal;
layout(location = 1) in vec4 vColor;

layout(push_constant) uniform Push {
    mat4 mvp;
    vec4 nrm0;
    vec4 nrm1;
    vec4 nrm2;
    vec4 colorId;
    vec4 emission;
} pc;

layout(location = 0) out vec4 outAlbedo;     // rgb = base colour (sRGB), a = metallic
layout(location = 1) out vec4 outNormal;     // xyz = world normal, a = roughness
layout(location = 2) out uint outId;         // objectId | flags << 24  (0 = background)
layout(location = 3) out vec4 outEmission;   // rgb = linear emission

void main() {
    outAlbedo = vec4(pc.colorId.rgb * vColor.rgb, pc.nrm0.w);
    outNormal = vec4(normalize(vNormal), pc.nrm1.w);
    outId = floatBitsToUint(pc.colorId.a);
    outEmission = vec4(pc.emission.rgb, 1.0);
}
