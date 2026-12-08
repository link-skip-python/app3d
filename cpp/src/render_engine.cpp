#include "easy3d/render_engine.hpp"

namespace easy3d {

namespace {
Image gradient(int w, int h, std::uint8_t r, std::uint8_t g, std::uint8_t b) {
    Image img;
    img.width = w;
    img.height = h;
    img.rgba.resize(static_cast<size_t>(w) * h * 4);
    for (int y = 0; y < h; ++y) {
        const double t = h > 1 ? double(y) / (h - 1) : 0.0;
        for (int x = 0; x < w; ++x) {
            const size_t i = (static_cast<size_t>(y) * w + x) * 4;
            img.rgba[i + 0] = static_cast<std::uint8_t>(r * (1.0 - 0.5 * t));
            img.rgba[i + 1] = static_cast<std::uint8_t>(g * (1.0 - 0.5 * t));
            img.rgba[i + 2] = static_cast<std::uint8_t>(b * (1.0 - 0.5 * t));
            img.rgba[i + 3] = 255;
        }
    }
    return img;
}
}  // namespace

Image RasterEngine::render(const RenderSettings& s, const Mat4& /*view*/, const Mat4& /*proj*/,
                           const SceneData& /*scene*/) {
    // TODO(impl): create an offscreen GL context + FBO, upload meshes, draw with a
    //             simple Lambert shader, glReadPixels into the image.
    return gradient(s.width, s.height, 90, 96, 110);
}

void RasterEngine::view_draw(const Mat4& /*view*/, const Mat4& /*proj*/, const SceneData& /*scene*/) {
    // TODO(impl): draw into the viewport's QOpenGLWidget context (needs a GL loader, e.g. glad).
}

Image PathTracerEngine::render(const RenderSettings& s, const Mat4& /*view*/, const Mat4& /*proj*/,
                               const SceneData& /*scene*/) {
    // TODO(impl): BVH, camera rays, BSDF sampling, lights, accumulation, denoise.
    return gradient(s.width, s.height, 20, 20, 20);
}

}  // namespace easy3d
