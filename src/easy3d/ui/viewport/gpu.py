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

Rendered shading with the Path Tracer engine (Phase 4) path traces progressively on GPUs with
ray queries: the viewport repaints until the preview sample count is reached or adaptive sampling
has converged, and starts over when anything changes. A cheap raster pass still runs whenever the
view or scene changes, so picking and the selection outline keep working.

Set ``EASY3D_VIEWPORT=painter`` to force the pure-Python QPainter fallback.
"""

import os

from PySide6.QtGui import QColor, QImage

from ...core import log, matslots, models, modifiers
from ...core.native import core
from ...core.scene import Mesh
from ...render import device, pathtracer
from .. import theme

SHADING_MODES = {"SOLID": 0, "MATERIAL": 1, "RENDERED": 2}
PASSES = ("depth", "normal", "albedo", "id", "material")


def _rgb(hex_color):
    c = QColor(hex_color)
    return (c.redF(), c.greenF(), c.blueF())


def _alpha_linked(mat):
    """True when the Base Color image's Alpha output drives something (a cut-out material)."""
    from ...core import texpaint
    node = texpaint._base_color_image(mat) if mat is not None else None
    return node is not None and any(l.from_node is node and l.from_socket == 1 for l in mat.node_tree.links)


class GpuRenderer:
    def __init__(self):
        self.vp = None
        self._objects = []     # object_id - 1 -> Object, for picking
        self._frame = None     # bytes backing the last QImage
        self._dpr = 1.0
        self.pt = pathtracer.ViewportTracer()
        self.pt_frame = False      # the last frame was path traced
        self.pt_continue = False   # ... and wants another pass
        self._raster_sig = None
        if device.viewport_disabled():
            log.info("Viewport: QPainter fallback (EASY3D_VIEWPORT=painter)")
            return
        self.vp = device.get()
        if self.vp is None:
            log.warn("Viewport: Vulkan / native core unavailable, using the QPainter fallback")
            return
        rt = "path tracer available" if self.vp.ray_tracing_supported else "no hardware RT"
        log.info(f"Viewport: Vulkan on {self.vp.device_name} ({rt})")

    @property
    def active(self):
        return self.vp is not None

    # -- scene sync ------------------------------------------------------------------------------
    @staticmethod
    def _mesh_key(mesh):
        return device.mesh_key(mesh)

    @staticmethod
    def _collect_garbage(live):
        device.collect_garbage(live)

    @staticmethod
    def _mesh_material(viewport, obj, mat=False):
        mat = obj.material() if mat is False else mat
        if viewport.ctx.shading in ("MATERIAL", "RENDERED") and mat is not None:
            em = tuple(c * mat.emission_strength for c in mat.emission)
            return [mat.metallic, mat.roughness, *em]
        return [0.0, 0.5, 0.0, 0.0, 0.0]

    @staticmethod
    def _base_color_texture(viewport, obj, mesh, mat=False):
        """Texture slot of the image on the material's Base Color, shown in Material Preview (and in
        Solid while texture painting); None without one, without UVs or without a ray-tracing GPU."""
        ctx = viewport.ctx
        painting = ctx.mode == "TEXTURE_PAINT" and obj is ctx.scene.active
        if ctx.shading != "MATERIAL" and not painting:
            return None
        from ...core import texpaint, uvs
        from ...render import device, textures
        if not device.ray_tracing() or not uvs.valid(mesh):
            return None
        mat = obj.material() if mat is False else mat
        node = texpaint._base_color_image(mat) if mat is not None else None
        if node is None:
            return None
        return textures.slot(node.values["image"], node.values.get("colorspace", "sRGB") != "Non-Color")

    def _items(self, viewport):
        ctx, scene = viewport.ctx, viewport.ctx.scene
        items, live, self._objects = [], set(), []
        for obj in scene.objects:
            if not obj.visible or obj.props.get("render_only") or obj.props.get("display") == "BOUNDS":
                continue   # gunshot dust (a volume's box); fluid domains are drawn as their bounds
            mesh = obj.data
            raw = obj is scene.active and ctx.mode in ("EDIT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT")
            if isinstance(mesh, Mesh):
                # Weight Paint shows the active group's weights as a heat map
                weights = ctx.mode == "WEIGHT_PAINT" and obj is scene.active
                mesh.show_weights = (mesh.active_group or "") if weights else None
            if isinstance(mesh, Mesh) and not raw:
                mesh = modifiers.evaluated(obj, scene)   # Edit / paint modes show the mesh being edited
            if isinstance(mesh, Mesh) and mesh.faces:
                parts = []
                # one part per material slot the faces use (Edit / paint modes: the mesh being edited)
                for mat, sub in ([(obj.material(), mesh)] if raw else matslots.parts(obj, mesh)):
                    color = tuple(viewport._object_color(obj, mat))
                    if getattr(mesh, "show_weights", None) is not None or sub.colors_valid():
                        color = (1.0, 1.0, 1.0)   # the colour layer is the colour
                    tex = self._base_color_texture(viewport, obj, sub, mat)
                    if tex is not None:
                        color = (1.0, 1.0, 1.0)   # the image is the colour
                    parts.append((sub, color, self._mesh_material(viewport, obj, mat), tex))
            elif models.has_model(obj):
                parts = []
                for p in models.display_parts(obj):
                    if p.material is None:
                        parts.append((p.mesh, p.color, [p.metallic, p.roughness, *p.emission], None))
                        continue
                    tex = self._base_color_texture(viewport, obj, p.mesh, p.material)
                    cut = _alpha_linked(p.material)
                    if cut and tex is None:
                        continue   # hair cards / eyelashes without their image would be flat planes
                    if tex is not None:
                        color = (1.0, 1.0, 1.0)   # the image is the colour
                    elif viewport.ctx.shading in ("MATERIAL", "RENDERED"):
                        color = tuple(viewport._object_color(obj, p.material))
                    else:
                        color = p.color
                    parts.append((p.mesh, color, self._mesh_material(viewport, obj, p.material), tex, cut))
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
            for mesh, color, material, tex, *cut in parts:
                live.add(id(mesh))
                item = (self._mesh_key(mesh), model, color, oid, flags, material)
                items.append(item if tex is None else item + (None, tex, bool(cut and cut[0])))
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
    def path_tracing(self, viewport):
        ctx = viewport.ctx
        return (ctx.shading == "RENDERED" and ctx.scene.render.engine in pathtracer.TRACED
                and self.vp is not None and self.vp.ray_tracing_supported)

    def render(self, viewport, supersample=None):
        """Render the scene for ``viewport`` and return a QImage (device-pixel sized)."""
        dpr = viewport.devicePixelRatioF() if supersample is None else 1.0
        w, h = max(1, round(viewport.width() * dpr)), max(1, round(viewport.height() * dpr))
        V, P = viewport.view_matrices()
        items = self._items(viewport)
        self.pt_frame = self.pt_continue = False
        if supersample is None and self.path_tracing(viewport):
            self._frame = self._render_pt(viewport, w, h, V, P, items)
        else:
            s = self._settings(viewport, w, h, supersample)
            self._frame = self.vp.render(w, h, list(V.m), list(P.m), items, s)
            self._raster_sig = None
        self._dpr = dpr
        img = QImage(self._frame, w, h, w * 4, QImage.Format.Format_RGBA8888)
        img.setDevicePixelRatio(dpr)
        return img

    def _render_pt(self, viewport, w, h, V, P, items):
        # The raster pass fills the ID buffer (picking, outline); only needed when something moved.
        raster_sig = (w, h, tuple(V.m), tuple(P.m), repr(items))
        outline_changed = raster_sig != self._raster_sig
        if outline_changed:
            s = self._settings(viewport, w, h, supersample=2)
            self.vp.render(w, h, list(V.m), list(P.m), items, s)
            self._raster_sig = raster_sig
        if pathtracer.job_running():   # F12 owns the accumulation buffer: keep the last image
            if self.pt.rgba is not None and len(self.pt.rgba) == w * h * 4:
                self.pt_frame = True
                return self.pt.rgba
            return self.vp.render(w, h, list(V.m), list(P.m), items, self._settings(viewport, w, h))
        rgba = self.pt.frame(viewport.ctx.scene, w, h, V, P, outline_changed)
        self.pt_frame = True
        self.pt_continue = not self.pt.done
        return rgba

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
