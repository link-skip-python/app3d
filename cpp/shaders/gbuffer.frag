#version 450
layout(location = 0) in vec3 vNormal;

layout(push_constant) uniform Push {
    mat4 mvp;
    vec4 nrm0;
    vec4 nrm1;
    vec4 nrm2;
    vec4 colorId;
} pc;

layout(location = 0) out vec4 outAlbedo;
layout(location = 1) out vec4 outNormal;   // view-space normal
layout(location = 2) out uint outId;       // objectId | flags << 24  (0 = background)

void main() {
    outAlbedo = vec4(pc.colorId.rgb, 1.0);
    outNormal = vec4(normalize(vNormal), 1.0);
    outId = floatBitsToUint(pc.colorId.a);
}
