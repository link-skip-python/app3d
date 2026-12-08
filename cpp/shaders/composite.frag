#version 450
// Composite pass: studio lighting (decision #12), background, depth-aware ground grid and axes,
// selection outline from the object-ID buffer (decision #22).
layout(set = 0, binding = 0) uniform sampler2D albedoTex;
layout(set = 0, binding = 1) uniform sampler2D normalTex;
layout(set = 0, binding = 2) uniform usampler2D idTex;
layout(set = 0, binding = 3) uniform sampler2D depthTex;

layout(push_constant) uniform Push {
    mat4 invViewProj;   // Vulkan clip -> world
    vec4 params;        // x = show grid, y = grid fade distance, z = show overlays, w = supersample factor
    vec4 bgTop;
    vec4 bgBottom;
} pc;

layout(location = 0) in vec2 vUv;
layout(location = 0) out vec4 outColor;

const uint FLAG_SELECTED = 1u;
const uint FLAG_ACTIVE = 2u;
const vec3 SEL_OBJECT = vec3(1.0, 0.604, 0.180);   // #ff9a2e
const vec3 SEL_ACTIVE = vec3(1.0, 0.812, 0.420);   // #ffcf6b
const vec3 AXIS_X = vec3(0.831, 0.263, 0.310);
const vec3 AXIS_Y = vec3(0.514, 0.722, 0.188);

vec3 worldAt(vec2 uv, float depth) {
    vec4 w = pc.invViewProj * vec4(uv * 2.0 - 1.0, depth, 1.0);
    return w.xyz / w.w;
}

float gridLine(vec2 coord, vec2 width) {
    vec2 g = abs(fract(coord - 0.5) - 0.5) / max(width, vec2(1e-6));
    return 1.0 - min(min(g.x, g.y), 1.0);
}

void main() {
    ivec2 size = textureSize(idTex, 0);
    ivec2 px = clamp(ivec2(vUv * vec2(size)), ivec2(0), size - 1);
    float depth = texelFetch(depthTex, px, 0).r;
    uint idv = texelFetch(idTex, px, 0).r;

    // -- surface / background -------------------------------------------------------
    vec3 color;
    if (depth < 1.0) {
        vec3 albedo = texelFetch(albedoTex, px, 0).rgb;
        vec3 n = normalize(texelFetch(normalTex, px, 0).xyz);
        vec3 key = normalize(vec3(0.35, 0.55, 0.75));
        vec3 fill = normalize(vec3(-0.6, 0.25, 0.4));
        float shade = 0.30 + 0.62 * abs(dot(n, key)) + 0.10 * max(dot(n, fill), 0.0);
        color = albedo * shade;
    } else {
        color = mix(pc.bgTop.rgb, pc.bgBottom.rgb, vUv.y);
    }

    // -- ground grid on z = 0 (derivatives computed in uniform control flow) ---------
    vec3 rayO = worldAt(vUv, 0.0);
    vec3 rayD = normalize(worldAt(vUv, 1.0) - rayO);
    float t = (abs(rayD.z) > 1e-6) ? -rayO.z / rayD.z : -1.0;
    vec3 hit = rayO + rayD * max(t, 0.0);
    // Line widths are in output pixels, so scale by the supersample factor.
    vec2 w1 = fwidth(hit.xy) * pc.params.w;
    vec2 w10 = fwidth(hit.xy * 0.1) * pc.params.w;
    float minor = gridLine(hit.xy, w1);
    float major = gridLine(hit.xy * 0.1, w10);
    float axisX = 1.0 - min(abs(hit.y) / max(w1.y, 1e-6), 1.0);
    float axisY = 1.0 - min(abs(hit.x) / max(w1.x, 1e-6), 1.0);

    if (pc.params.x > 0.5 && t > 0.0) {
        float sceneT = 1e30;
        if (depth < 1.0) {
            sceneT = dot(worldAt(vUv, depth) - rayO, rayD);
        }
        if (t <= sceneT * 1.0005 + 1e-3) {
            float fade = 1.0 - smoothstep(pc.params.y * 0.35, pc.params.y, t);
            vec3 lineCol = mix(vec3(0.29), vec3(0.345), major);
            color = mix(color, lineCol, max(minor * 0.85, major) * fade);
            color = mix(color, AXIS_X, axisX * fade);
            color = mix(color, AXIS_Y, axisY * fade);
        }
    }

    // -- selection outline (~2 output px, from the ID buffer) -------------------------
    // The search radius grows with the supersample factor so the outline keeps its width
    // and gets smooth edges after the downsample pass.
    int r = max(1, int(pc.params.w + 0.5));
    if (pc.params.z > 0.5) {
        uint myObj = idv & 0xFFFFFFu;
        uint myFlags = idv >> 24;
        bool outline = false;
        bool isActive = false;
        for (int dy = -r; dy <= r; ++dy) {
            for (int dx = -r; dx <= r; ++dx) {
                if (dx * dx + dy * dy > r * r + 1) continue;
                if (dx == 0 && dy == 0) continue;
                uint nv = texelFetch(idTex, clamp(px + ivec2(dx, dy), ivec2(0), size - 1), 0).r;
                uint nObj = nv & 0xFFFFFFu;
                if (nObj == myObj) continue;
                uint nFlags = nv >> 24;
                if ((myFlags & FLAG_SELECTED) != 0u) { outline = true; isActive = isActive || (myFlags & FLAG_ACTIVE) != 0u; }
                if ((nFlags & FLAG_SELECTED) != 0u) { outline = true; isActive = isActive || (nFlags & FLAG_ACTIVE) != 0u; }
            }
        }
        if (outline) {
            color = isActive ? SEL_ACTIVE : SEL_OBJECT;
        }
    }

    outColor = vec4(color, 1.0);
}
