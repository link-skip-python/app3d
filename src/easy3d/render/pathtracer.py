"""Path tracer (RT) - placeholder for the future ray-traced engine.

TODO(impl): BVH build, camera rays, Principled BSDF sampling, lights,
            progressive accumulation, denoiser. Lives in cpp/src/render_engine.cpp
            (PathTracerEngine) and is exposed through easy3d._core.
"""

from ..core.stub import not_implemented
from .engine import RenderEngine, register


@register
class PathTracerEngine(RenderEngine):
    idname = "PATHTRACER"
    label = "Path Tracer (RT)"
    is_placeholder = True

    def render(self, scene, view_matrix, proj_matrix, width, height):
        not_implemented("Path Tracer (RT) render")
        return None
