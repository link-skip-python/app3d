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
        result = self._render_vulkan(scene, view_matrix, proj_matrix, width, height, t0)
        if result is not None:
            return result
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

    def _render_vulkan(self, scene, view, proj, width, height, t0):
        """Any Vulkan 1.3 GPU (no ray tracing needed): the viewport's renderer in Rendered shading,
        lit by the World and the scene's sun, 3x3 supersampled. None when there is no Vulkan device."""
        from . import device, pathtracer
        vp = device.get()
        if vp is None:
            return None
        try:
            items = [it[:3] + (i + 1, 0, it[5]) for i, it in enumerate(pathtracer.scene_items(scene, render=True))]
            s = core.ViewportSettings()
            s.show_grid = False
            s.show_overlays = False
            s.shading = 2
            s.supersample = 3 if width * height <= 2_100_000 else 2
            wc = [min(1.0, c + 0.12) for c in scene.world.color]
            s.bg_top = core.Vec3(*[min(1.0, c * 1.3) for c in wc])
            s.bg_bottom = core.Vec3(*wc)
            lin = [c ** 2.2 * 1.6 for c in wc]
            s.sky_zenith = core.Vec3(*lin)
            s.sky_horizon = core.Vec3(*lin)
            s.ground = core.Vec3(*[c * 0.5 for c in lin])
            sun = next((o for o in scene.objects if o.visible and o.type == "LIGHT"
                        and str(o.props.get("light_type", o.props.get("type", ""))).upper() == "SUN"), None)
            if sun is not None:
                m = sun.matrix_world().m
                s.sun_dir = core.Vec3(m[2], m[6], m[10])     # towards the sun: the light's local +Z
            with pathtracer._device_lock:
                rgba = vp.render(width, height, list(view.m), list(proj.m), items, s)
        except Exception as exc:   # noqa: BLE001 - fall back to the stub rather than fail the render
            from ..core import log
            log.warn(f"Raster render on the GPU failed ({exc}); using the fallback")
            return None
        return RenderResult(width, height, bytes(rgba), self.label, (time.perf_counter() - t0) * 1000,
                            "GPU raster (no ray tracing needed)")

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
