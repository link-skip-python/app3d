#version 450
// Supersampling resolve: box-filter each output pixel from scale x scale internal pixels.
layout(set = 0, binding = 0) uniform sampler2D hiTex;
layout(push_constant) uniform Push { int scale; } pc;
layout(location = 0) out vec4 outColor;

void main() {
    ivec2 base = ivec2(gl_FragCoord.xy) * pc.scale;
    vec4 sum = vec4(0.0);
    for (int y = 0; y < pc.scale; ++y)
        for (int x = 0; x < pc.scale; ++x)
            sum += texelFetch(hiTex, base + ivec2(x, y), 0);
    outColor = sum / float(pc.scale * pc.scale);
}
