"""Render engine interface (mirrors cpp/include/easy3d/render_engine.hpp)."""

from collections import OrderedDict
from dataclasses import dataclass


@dataclass
class RenderResult:
    width: int
    height: int
    rgba: bytes             # width*height*4 bytes, top row first
    engine: str
    time_ms: float
    message: str = ""
    placeholder: bool = False   # stub output: the render window labels it
    passes: dict = None         # path tracer: linear float32 bytes per pass (see render.output)


class RenderEngine:
    idname = "BASE"
    label = "Base"
    is_placeholder = False

    def render(self, scene, view_matrix, proj_matrix, width, height):
        """Render a final image. Return RenderResult or None."""
        raise NotImplementedError

    def view_draw(self, scene, view_matrix, proj_matrix, width, height):
        """Draw into the current GL context for 'Rendered' viewport shading.

        TODO(impl): called from the viewport once it is backed by the C++ GL renderer.
        """


REGISTRY: "OrderedDict[str, RenderEngine]" = OrderedDict()


def register(engine_cls):
    REGISTRY[engine_cls.idname] = engine_cls()
    return engine_cls


def get_engine(idname):
    return REGISTRY.get(idname) or next(iter(REGISTRY.values()))
