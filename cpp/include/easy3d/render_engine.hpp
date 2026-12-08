// Render engines. RasterEngine = small OpenGL stub used now; PathTracerEngine = future RT.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "easy3d/math.hpp"
#include "easy3d/mesh.hpp"

namespace easy3d {

struct RenderSettings {
    int width = 1920;
    int height = 1080;
    int samples = 64;
};

struct Image {
    int width = 0;
    int height = 0;
    std::vector<std::uint8_t> rgba;  // width * height * 4, top row first
};

struct SceneData {
    std::vector<Mesh> meshes;
    std::vector<Mat4> transforms;  // object -> world, one per mesh
    void add(const Mesh& mesh, const Mat4& xform) {
        meshes.push_back(mesh);
        transforms.push_back(xform);
    }
};

class RenderEngine {
public:
    virtual ~RenderEngine() = default;
    virtual std::string name() const = 0;
    // Final render to an image.
    virtual Image render(const RenderSettings& settings, const Mat4& view, const Mat4& proj,
                         const SceneData& scene) = 0;
    // Draw into the currently bound GL context (viewport "Rendered" shading).
    virtual void view_draw(const Mat4& /*view*/, const Mat4& /*proj*/, const SceneData& /*scene*/) {}
};

class RasterEngine : public RenderEngine {
public:
    std::string name() const override { return "Raster (OpenGL)"; }
    Image render(const RenderSettings& settings, const Mat4& view, const Mat4& proj,
                 const SceneData& scene) override;
    void view_draw(const Mat4& view, const Mat4& proj, const SceneData& scene) override;
};

class PathTracerEngine : public RenderEngine {
public:
    std::string name() const override { return "Path Tracer (RT)"; }
    Image render(const RenderSettings& settings, const Mat4& view, const Mat4& proj,
                 const SceneData& scene) override;
};

}  // namespace easy3d
