#version 450
// Composite pass.
//   Solid (decision #12): view-relative studio lighting on the base colour.
//   Material Preview / Rendered (decision #21): GGX + Lambert PBR, a procedural studio sky as the
//   environment (stand-in for an HDRI), ACES tone mapping. Rendered uses the World colour as
//   environment until the path tracer (Phase 4) takes over.
// Then: depth-aware ground grid and axes, selection outline from the object-ID buffer (#22).
layout(set = 0, binding = 0) uniform sampler2D albedoTex;
layout(set = 0, binding = 1) uniform sampler2D normalTex;
layout(set = 0, binding = 2) uniform usampler2D idTex;
layout(set = 0, binding = 3) uniform sampler2D depthTex;
layout(set = 0, binding = 4) uniform sampler2D emissionTex;

layout(set = 0, binding = 5, std140) uniform Frame {
    mat4 invViewProj;   // Vulkan clip -> world
    vec4 params;        // x = show grid, y = grid fade distance, z = show overlays, w = supersample factor
    vec4 shading;       // x = mode (0 solid, 1 material, 2 rendered), y = exposure, z = environment background
    vec4 bgTop;
    vec4 bgBottom;
    vec4 keyDir;        // world space (view-relative studio light for Solid)
    vec4 fillDir;
    vec4 sunDir;        // world space, w = strength
    vec4 skyZenith;
    vec4 skyHorizon;
    vec4 groundColor;
} u;

layout(location = 0) in vec2 vUv;
layout(location = 0) out vec4 outColor;

const float PI = 3.14159265;
const uint FLAG_SELECTED = 1u;
const uint FLAG_ACTIVE = 2u;
const vec3 SEL_OBJECT = vec3(1.0, 0.604, 0.180);   // #ff9a2e
const vec3 SEL_ACTIVE = vec3(1.0, 0.812, 0.420);   // #ffcf6b
const vec3 AXIS_X = vec3(0.831, 0.263, 0.310);
const vec3 AXIS_Y = vec3(0.514, 0.722, 0.188);

vec3 worldAt(vec2 uv, float depth) {
    vec4 w = u.invViewProj * vec4(uv * 2.0 - 1.0, depth, 1.0);
    return w.xyz / w.w;
}

float gridLine(vec2 coord, vec2 width) {
    vec2 g = abs(fract(coord - 0.5) - 0.5) / max(width, vec2(1e-6));
    return 1.0 - min(min(g.x, g.y), 1.0);
}

vec3 toLinear(vec3 c) { return pow(max(c, vec3(0.0)), vec3(2.2)); }
vec3 toDisplay(vec3 c) { return pow(clamp(c, 0.0, 1.0), vec3(1.0 / 2.2)); }

vec3 aces(vec3 x) {   // Narkowicz fit
    return clamp((x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14), 0.0, 1.0);
}

vec3 sky(vec3 d) {
    float h = d.z;
    if (h >= 0.0) return mix(u.skyHorizon.rgb, u.skyZenith.rgb, pow(h, 0.6));
    return mix(u.skyHorizon.rgb * 0.55, u.groundColor.rgb, pow(-h, 0.35));
}

vec3 irradiance(vec3 n) {   // cosine-convolved sky, cheap approximation
    vec3 up = mix(u.skyHorizon.rgb, u.skyZenith.rgb, 0.45);
    vec3 down = mix(u.skyHorizon.rgb * 0.55, u.groundColor.rgb, 0.6);
    return mix(down, up, n.z * 0.5 + 0.5);
}

vec2 envBRDF(float roughness, float NoV) {   // Karis' analytic split-sum fit
    const vec4 c0 = vec4(-1.0, -0.0275, -0.572, 0.022);
    const vec4 c1 = vec4(1.0, 0.0425, 1.04, -0.04);
    vec4 r = roughness * c0 + c1;
    float a004 = min(r.x * r.x, exp2(-9.28 * NoV)) * r.x + r.y;
    return vec2(-1.04, 1.04) * a004 + r.zw;
}

vec3 shadePBR(vec3 baseSrgb, float metallic, float roughness, vec3 N, vec3 V, vec3 emission) {
    vec3 base = toLinear(baseSrgb);
    roughness = clamp(roughness, 0.045, 1.0);
    if (dot(N, V) < 0.0) N = -N;   // two-sided
    float NoV = max(dot(N, V), 1e-4);
    vec3 F0 = mix(vec3(0.04), base, metallic);

    // Sun: GGX specular + Lambert diffuse
    vec3 L = normalize(u.sunDir.xyz);
    vec3 H = normalize(L + V);
    float NoL = max(dot(N, L), 0.0);
    float NoH = max(dot(N, H), 0.0);
    float VoH = max(dot(V, H), 0.0);
    float a = roughness * roughness;
    float a2 = a * a;
    float dd = NoH * NoH * (a2 - 1.0) + 1.0;
    float D = a2 / (PI * dd * dd);
    float k = (roughness + 1.0) * (roughness + 1.0) / 8.0;
    float G = (NoV / (NoV * (1.0 - k) + k)) * (NoL / (NoL * (1.0 - k) + k));
    vec3 F = F0 + (1.0 - F0) * pow(1.0 - VoH, 5.0);
    vec3 spec = D * G * F / max(4.0 * NoV * NoL, 1e-4);
    vec3 kd = (1.0 - F) * (1.0 - metallic);
    vec3 direct = (kd * base / PI + spec) * NoL * u.sunDir.w * vec3(1.0, 0.97, 0.92);

    // Environment: diffuse irradiance + prefiltered-ish specular
    vec3 R = reflect(-V, N);
    vec2 ab = envBRDF(roughness, NoV);
    vec3 prefiltered = mix(sky(R), irradiance(R), smoothstep(0.0, 0.8, roughness));
    vec3 ambient = irradiance(N) * base * (1.0 - metallic) + prefiltered * (F0 * ab.x + ab.y);

    return direct + ambient + emission;
}

void main() {
    ivec2 size = textureSize(idTex, 0);
    ivec2 px = clamp(ivec2(vUv * vec2(size)), ivec2(0), size - 1);
    float depth = texelFetch(depthTex, px, 0).r;
    uint idv = texelFetch(idTex, px, 0).r;
    int mode = int(u.shading.x + 0.5);

    vec3 rayO = worldAt(vUv, 0.0);
    vec3 rayD = normalize(worldAt(vUv, 1.0) - rayO);

    // -- surface / background -------------------------------------------------------
    vec3 color;
    if (depth < 1.0) {
        vec4 alb = texelFetch(albedoTex, px, 0);
        vec4 nr = texelFetch(normalTex, px, 0);
        vec3 n = normalize(nr.xyz);
        if (mode == 0) {
            vec3 key = normalize(u.keyDir.xyz);
            vec3 fill = normalize(u.fillDir.xyz);
            float shade = 0.30 + 0.62 * abs(dot(n, key)) + 0.10 * max(dot(n, fill), 0.0);
            color = alb.rgb * shade;
        } else {
            vec3 emission = texelFetch(emissionTex, px, 0).rgb;
            color = toDisplay(aces(shadePBR(alb.rgb, alb.a, nr.a, n, -rayD, emission) * u.shading.y));
        }
    } else if (mode == 1 && u.shading.z > 0.5) {
        // Environment behind the scene, softened like Blender's blurred HDRI background
        color = toDisplay(aces(mix(sky(rayD), irradiance(rayD), 0.35) * u.shading.y));
    } else {
        color = mix(u.bgTop.rgb, u.bgBottom.rgb, vUv.y);
    }

    // -- ground grid on z = 0 (derivatives computed in uniform control flow) ---------
    float t = (abs(rayD.z) > 1e-6) ? -rayO.z / rayD.z : -1.0;
    vec3 hit = rayO + rayD * max(t, 0.0);
    // Line widths are in output pixels, so scale by the supersample factor.
    vec2 w1 = fwidth(hit.xy) * u.params.w;
    vec2 w10 = fwidth(hit.xy * 0.1) * u.params.w;
    float minor = gridLine(hit.xy, w1);
    float major = gridLine(hit.xy * 0.1, w10);
    float axisX = 1.0 - min(abs(hit.y) / max(w1.y, 1e-6), 1.0);
    float axisY = 1.0 - min(abs(hit.x) / max(w1.x, 1e-6), 1.0);

    if (u.params.x > 0.5 && t > 0.0) {
        float sceneT = 1e30;
        if (depth < 1.0) {
            sceneT = dot(worldAt(vUv, depth) - rayO, rayD);
        }
        if (t <= sceneT * 1.0005 + 1e-3) {
            float fade = 1.0 - smoothstep(u.params.y * 0.35, u.params.y, t);
            float strength = mode == 0 ? 1.0 : 0.55;   // subtler over lit surfaces
            vec3 lineCol = mix(vec3(0.29), vec3(0.345), major);
            color = mix(color, lineCol, max(minor * 0.85, major) * fade * strength);
            color = mix(color, AXIS_X, axisX * fade);
            color = mix(color, AXIS_Y, axisY * fade);
        }
    }

    // -- selection outline (~2 output px, from the ID buffer) -------------------------
    // The search radius grows with the supersample factor so the outline keeps its width
    // and gets smooth edges after the downsample pass.
    int r = max(1, int(u.params.w + 0.5));
    if (u.params.z > 0.5) {
        uint myObj = idv & 0xFFFFFFu;
        uint myFlags = idv >> 24;
        bool outline = false;
        bool isActive = false;
        for (int dy = -r; dy <= r; ++dy) {
            for (int dx = -r; dx <= r; ++dx) {
                if (dx * dx + dy * dy > r * r + 1) continue;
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
