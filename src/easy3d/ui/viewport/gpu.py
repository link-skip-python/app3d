"""Bridge between the Qt viewport and the native Vulkan renderer (Phase 2).

PySide6 has no QVulkanWindow, so ``_core.VulkanViewport`` renders offscreen and returns RGBA bytes.
The viewport paints them as a QImage, then draws its 2D overlays (gizmo, nav gizmo, HUD) on top.

What gets drawn:
* MESH objects with their material (Material Preview / Rendered) or the Solid grey.
* Guns, humans, cameras, lights, empties, force fields and speakers as real 3D models made of
  several coloured parts (core/models.py). All parts of an object share its ID, so they are picked
  and outlined together.

Mesh sync is dirty-flag based (decision #26): a mesh is uploaded once and re-uploaded only when its
``version``, vertex/face counts or ``smooth_angle`` change. GPU memory for meshes that left the
scene is freed.

Set ``EASY3D_VIEWPORT=painter`` to force the pure-Python QPainter fallback.
"""

import os

from PySide6.QtGui import QColor, QImage

from ...core import log, models
from ...core.native import HAS_NATIVE, core
from ...core.scene import Mesh
from .. import theme

SHADING_MODES = {"SOLID": 0, "MATERIAL": 1, "RENDERED": 2}
PASSES = ("depth", "normal", "albedo", "id", "material")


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
        if os.environ.get("EASY3D_VIEWPORT", "").lower() == "painter":
            log.info("Viewport: QPainter fallback (EASY3D_VIEWPORT=painter)")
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
        angle = float(getattr(mesh, "smooth_angle", 0.0))
        sig = (mesh.version, len(mesh.verts), len(mesh.faces), angle)
        entry = self._meshes.get(id(mesh))
        if entry is None or entry[1] != sig:
            key = entry[0] if entry else self._next_key
            if entry is None:
                self._next_key += 1
            self.vp.upload_mesh(key, [tuple(v) for v in mesh.verts], [list(f) for f in mesh.faces], angle)
            self._meshes[id(mesh)] = (key, sig, mesh)
            return key
        return entry[0]

    def _collect_garbage(self, live):
        for mid in [m for m in self._meshes if m not in live]:
            self.vp.remove_mesh(self._meshes.pop(mid)[0])

    @staticmethod
    def _mesh_material(viewport, obj):
        mat = obj.material()
        if viewport.ctx.shading in ("MATERIAL", "RENDERED") and mat is not None:
            em = tuple(c * mat.emission_strength for c in mat.emission)
            return [mat.metallic, mat.roughness, *em]
        return [0.0, 0.5, 0.0, 0.0, 0.0]

    def _items(self, viewport):
        ctx, scene = viewport.ctx, viewport.ctx.scene
        items, live, self._objects = [], set(), []
        for obj in scene.objects:
            if not obj.visible:
                continue
            if isinstance(obj.data, Mesh) and obj.data.faces:
                parts = [(obj.data, tuple(viewport._object_color(obj)), self._mesh_material(viewport, obj))]
            elif models.has_model(obj):
                parts = [(p.mesh, p.color, [p.metallic, p.roughness, *p.emission])
                         for p in models.display_parts(obj)]
            else:
                continue
            self._objects.append(obj)
            oid = len(self._objects)
            flags = 0
            in_edit = ctx.mode == "EDIT" and obj is scene.active   # Edit Mode draws its own wire overlay
            if obj in scene.selected and not in_edit:
                flags |= core.FLAG_SELECTED
                if obj is scene.active:
                    flags |= core.FLAG_ACTIVE
            model = list(obj.matrix_world().m)
            for mesh, color, material in parts:
                live.add(id(mesh))
                items.append((self._mesh_key(mesh), model, color, oid, flags, material))
        self._collect_garbage(live)
        return items

    def _settings(self, viewport, w, h, supersample=None):
        ctx, scene = viewport.ctx, viewport.ctx.scene
        s = core.ViewportSettings()
        s.show_grid = bool(ctx.show_overlays)
        s.show_overlays = True
        s.grid_fade = max(60.0, viewport.cam.distance * 6.0)
        s.shading = SHADING_MODES.get(ctx.shading, 0)
        # Anti-aliasing by supersampling: 3x3 samples per pixel, 2x2 on very large (4K) viewports
        # to bound GPU memory. EASY3D_SSAA=1..4 overrides.
        ssaa = os.environ.get("EASY3D_SSAA", "")
        if supersample is not None:
            s.supersample = supersample
        else:
            s.supersample = int(ssaa) if ssaa.isdigit() else (3 if w * h <= 2_100_000 else 2)
        if ctx.shading == "RENDERED":
            # Until the path tracer (Phase 4): lit by the World colour as a uniform environment.
            wc = [min(1.0, c + 0.12) for c in scene.world.color]
            s.bg_top = core.Vec3(*[min(1.0, c * 1.3) for c in wc])
            s.bg_bottom = core.Vec3(*wc)
            lin = [c ** 2.2 * 1.6 for c in wc]
            s.sky_zenith = core.Vec3(*lin)
            s.sky_horizon = core.Vec3(*lin)
            s.ground = core.Vec3(*[c * 0.5 for c in lin])
        else:
            s.bg_top = core.Vec3(*_rgb(theme.VP_BG_TOP))
            s.bg_bottom = core.Vec3(*_rgb(theme.VP_BG_BOTTOM))
        return s

    # -- frame -----------------------------------------------------------------------------------
    def render(self, viewport, supersample=None):
        """Render the scene for ``viewport`` and return a QImage (device-pixel sized)."""
        dpr = viewport.devicePixelRatioF() if supersample is None else 1.0
        w, h = max(1, round(viewport.width() * dpr)), max(1, round(viewport.height() * dpr))
        V, P = viewport.view_matrices()
        items = self._items(viewport)
        s = self._settings(viewport, w, h, supersample)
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

    def render_passes(self, viewport, names):
        """Render once without supersampling and return {name: (QImage, info)} for G-buffer passes."""
        bad = [n for n in names if n not in PASSES]
        if bad:
            raise ValueError(f"Unknown pass(es) {bad}. Valid: {list(PASSES)}")
        self.render(viewport, supersample=1)
        out = {}
        for name in names:
            d = self.vp.read_pass(name)
            img = QImage(d["rgba"], d["width"], d["height"], d["width"] * 4, QImage.Format.Format_RGBA8888).copy()
            info = {}
            if name == "depth":
                info = {"near_m": round(d["min"], 4), "far_m": round(d["max"], 4),
                        "encoding": "white = nearest surface, dark = farthest, black = background"}
            elif name == "id":
                info = {"objects": [{"name": o.name, "id": i + 1, "rgb": list(core.id_color(i + 1))}
                                    for i, o in enumerate(self._objects)],
                        "encoding": "one flat colour per object, black = background"}
            elif name == "normal":
                info = {"encoding": "world-space normal, rgb = 0.5 + 0.5 * (x, y, z), Z up"}
            elif name == "material":
                info = {"encoding": "r = metallic, g = roughness, b = emission"}
            out[name] = (img, info)
        viewport.update()   # repaint the normal supersampled frame
        return out
