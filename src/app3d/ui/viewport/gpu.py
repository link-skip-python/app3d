"""Bridge between the Qt viewport and the native Vulkan renderer (Phase 2).

PySide6 has no QVulkanWindow, so ``_core.VulkanViewport`` renders offscreen and returns RGBA bytes.
The viewport paints them as a QImage, then draws its 2D overlays (gizmo, nav gizmo, HUD) on top.

Mesh sync is dirty-flag based (decision #26): a mesh is uploaded once and re-uploaded only when its
``version`` or its vertex/face counts change. GPU memory for meshes that left the scene is freed.

Set ``APP3D_VIEWPORT=painter`` to force the pure-Python QPainter fallback.
"""

import os

from PySide6.QtGui import QColor, QImage

from ...core import log
from ...core.native import HAS_NATIVE, core
from ...core.scene import Mesh
from .. import theme


def _rgb(hex_color):
    c = QColor(hex_color)
    return (c.redF(), c.greenF(), c.blueF())


class GpuRenderer:
    def __init__(self):
        self.vp = None
        self._meshes = {}      # id(Mesh) -> (key, signature, Mesh)   (Mesh kept alive so ids stay unique)
        self._next_key = 1
        self._objects = []     # object_id - 1 -> Object, for picking
        self._frame = None     # bytes backing the last QImage
        self._dpr = 1.0
        if os.environ.get("APP3D_VIEWPORT", "").lower() == "painter":
            log.info("Viewport: QPainter fallback (APP3D_VIEWPORT=painter)")
            return
        if not HAS_NATIVE or not hasattr(core, "VulkanViewport"):
            log.warn("Viewport: native core missing, using the QPainter fallback")
            return
        try:
            self.vp = core.VulkanViewport()
        except RuntimeError as exc:
            log.warn(f"Viewport: Vulkan unavailable ({exc}); using the QPainter fallback")
            return
        rt = "hardware RT available" if self.vp.ray_tracing_supported else "no hardware RT"
        log.info(f"Viewport: Vulkan on {self.vp.device_name} ({rt})")

    @property
    def active(self):
        return self.vp is not None

    # -- scene sync ------------------------------------------------------------------------------
    def _mesh_key(self, mesh):
        sig = (mesh.version, len(mesh.verts), len(mesh.faces))
        entry = self._meshes.get(id(mesh))
        if entry is None or entry[1] != sig:
            key = entry[0] if entry else self._next_key
            if entry is None:
                self._next_key += 1
            self.vp.upload_mesh(key, [tuple(v) for v in mesh.verts], [list(f) for f in mesh.faces])
            self._meshes[id(mesh)] = (key, sig, mesh)
            return key
        return entry[0]

    def _collect_garbage(self, live):
        for mid in [m for m in self._meshes if m not in live]:
            self.vp.remove_mesh(self._meshes.pop(mid)[0])

    # -- frame -----------------------------------------------------------------------------------
    def render(self, viewport):
        """Render the scene for ``viewport`` and return a QImage (device-pixel sized)."""
        ctx, scene = viewport.ctx, viewport.ctx.scene
        dpr = viewport.devicePixelRatioF()
        w, h = max(1, round(viewport.width() * dpr)), max(1, round(viewport.height() * dpr))
        V, P = viewport.view_matrices()

        items, live, self._objects = [], set(), []
        for obj in scene.objects:
            if not obj.visible or not isinstance(obj.data, Mesh) or not obj.data.faces:
                continue
            key = self._mesh_key(obj.data)
            live.add(id(obj.data))
            self._objects.append(obj)
            flags = 0
            in_edit = ctx.mode == "EDIT" and obj is scene.active   # Edit Mode draws its own wire overlay
            if obj in scene.selected and not in_edit:
                flags |= core.FLAG_SELECTED
                if obj is scene.active:
                    flags |= core.FLAG_ACTIVE
            items.append((key, list(obj.matrix_world().m), tuple(viewport._object_color(obj)),
                          len(self._objects), flags))
        self._collect_garbage(live)

        s = core.ViewportSettings()
        s.show_grid = bool(ctx.show_overlays)
        s.show_overlays = True
        s.grid_fade = max(60.0, viewport.cam.distance * 6.0)
        # Anti-aliasing by supersampling: 3x3 samples per pixel, 2x2 on very large (4K) viewports
        # to bound GPU memory. APP3D_SSAA=1..4 overrides.
        ssaa = os.environ.get("APP3D_SSAA", "")
        s.supersample = int(ssaa) if ssaa.isdigit() else (3 if w * h <= 2_100_000 else 2)
        if ctx.shading == "RENDERED":
            wc = [min(1.0, c + 0.12) for c in scene.world.color]
            s.bg_top = core.Vec3(*[min(1.0, c * 1.3) for c in wc])
            s.bg_bottom = core.Vec3(*wc)
        else:
            s.bg_top = core.Vec3(*_rgb(theme.VP_BG_TOP))
            s.bg_bottom = core.Vec3(*_rgb(theme.VP_BG_BOTTOM))

        self._frame = self.vp.render(w, h, list(V.m), list(P.m), items, s)
        self._dpr = dpr
        img = QImage(self._frame, w, h, w * 4, QImage.Format.Format_RGBA8888)
        img.setDevicePixelRatio(dpr)
        return img

    def pick(self, pos):
        """Object under a widget-space QPointF in the last frame, or None."""
        value = self.vp.pick(int(pos.x() * self._dpr), int(pos.y() * self._dpr))
        oid = value & 0xFFFFFF
        return self._objects[oid - 1] if 0 < oid <= len(self._objects) else None
