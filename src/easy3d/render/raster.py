"""Raster engine - the small stub renderer used until the RT engine exists.

With the C++ core built, rendering is delegated to ``_core.RasterEngine``
(cpp/src/render_engine.cpp). Without it, a Python placeholder produces a
gradient image so the whole render pipeline (F12 -> window) can be exercised.
"""

import time

from ..core import modifiers
from ..core.native import HAS_NATIVE, core
from ..core.scene import Mesh
from .engine import RenderEngine, RenderResult, register


@register
class RasterEngine(RenderEngine):
    idname = "RASTER"
    label = "Raster (OpenGL)"

    def render(self, scene, view_matrix, proj_matrix, width, height):
        t0 = time.perf_counter()
        if HAS_NATIVE:
            return self._render_native(scene, view_matrix, proj_matrix, width, height, t0)
        return self._render_fallback(scene, width, height, t0)

    def _render_native(self, scene, view, proj, width, height, t0):
        data = core.SceneData()
        for obj in scene.objects:
            if obj.visible and isinstance(obj.data, Mesh):
                m = core.Mesh()
                mesh = modifiers.evaluated(obj, scene, render=True)
                m.verts = [tuple(v) for v in mesh.verts]
                m.faces = [list(f) for f in mesh.faces]
                data.add(m, core.Mat4(obj.matrix_world().to_list()))
        settings = core.RenderSettings()
        settings.width, settings.height = width, height
        settings.samples = scene.render.samples
        img = core.RasterEngine().render(settings, core.Mat4(view.to_list()), core.Mat4(proj.to_list()), data)
        return RenderResult(img.width, img.height, bytes(img.rgba), self.label,
                            (time.perf_counter() - t0) * 1000, "C++ raster engine (stub output)", placeholder=True)

    def _render_fallback(self, scene, width, height, t0):
        # TODO(impl): real rasterization. Placeholder: vertical world-colour gradient.
        r0, g0, b0 = (min(255, int(c * 255) + 40) for c in scene.world.color)
        rows = []
        for y in range(height):
            t = y / max(1, height - 1)
            px = bytes((int(r0 + 50 * (1 - t)), int(g0 + 50 * (1 - t)), int(b0 + 60 * (1 - t)), 255))
            rows.append(px * width)
        return RenderResult(width, height, b"".join(rows), self.label,
                            (time.perf_counter() - t0) * 1000,
                            "Python placeholder - build the C++ core for the GL raster stub", placeholder=True)
