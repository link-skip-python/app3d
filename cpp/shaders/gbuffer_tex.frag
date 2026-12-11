#version 450
// G-buffer pass for objects whose Base Color is an image texture (devices with bindless textures:
// the same array the path tracer samples). emission.w holds the texture slot's bits.
#extension GL_EXT_nonuniform_qualifier : require
layout(location = 0) in vec3 vNormal;
layout(location = 1) in vec4 vColor;
layout(location = 2) in vec2 vUV;

layout(push_constant) uniform Push {
    mat4 mvp;
    vec4 nrm0;
    vec4 nrm1;
    vec4 nrm2;
    vec4 colorId;
    vec4 emission;
} pc;

layout(set = 0, binding = 0) uniform sampler2D textures[];

layout(location = 0) out vec4 outAlbedo;     // rgb = base colour (sRGB), a = metallic
layout(location = 1) out vec4 outNormal;     // xyz = world normal, a = roughness
layout(location = 2) out uint outId;         // objectId | flags << 24  (0 = background)
layout(location = 3) out vec4 outEmission;   // rgb = linear emission

void main() {
    uint slot = floatBitsToUint(pc.emission.w);
    vec4 texel = texture(textures[slot], vec2(vUV.x, 1.0 - vUV.y));   // images store the top row first
    if (pc.nrm2.w > 0.5 && texel.a < 0.5) discard;                    // cut out (hair cards, leaves)
    vec3 tex = texel.rgb;
    vec3 srgb = pow(max(tex, vec3(0.0)), vec3(1.0 / 2.2));             // sRGB-sampled -> display space
    outAlbedo = vec4(pc.colorId.rgb * vColor.rgb * srgb, pc.nrm0.w);
    outNormal = vec4(normalize(vNormal), pc.nrm1.w);
    outId = floatBitsToUint(pc.colorId.a);
    outEmission = vec4(pc.emission.rgb, 1.0);
}
