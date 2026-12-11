"""Properties editor: vertical tabs (Render, Output, Scene, World, Object, Modifiers,
Particles, Physics, Constraints, Data, Material, Texture) like Blender."""

import os

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QMenu, QMessageBox, QPushButton, QScrollArea, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from ...core import events, operators
from ...core.context import TOOLS
from ...core.mathutils import Vec3
from ...core.scene import Mesh
from ...core.stub import not_implemented
from ...render import REGISTRY as ENGINES, pathtracer
from ...sim import REGISTRY as SIMS, add_simulation, by_category, remove_simulation
from ..widgets import CollapsiblePanel, ColorButton, FloatField, IntField, Vec3Field, build_schema_form

PAGES = [
    ("tool", "⚒", "Tool"),
    ("render", "◫", "Render"),
    ("output", "⎙", "Output"),
    ("scene", "⌂", "Scene"),
    ("world", "◍", "World"),
    ("object", "▣", "Object"),
    ("modifiers", "⚙", "Modifiers"),
    ("particles", "∴", "Particles"),
    ("physics", "◉", "Physics"),
    ("constraints", "⊸", "Object Constraints"),
    ("data", "△", "Object Data"),
    ("material", "●", "Material"),
    ("texture", "▦", "Texture"),
]

MODIFIER_CHOICES = {   # settings shown as drop-downs
    "operation": ["DIFFERENCE", "UNION", "INTERSECT"],
}


def _label(text, dim=True):
    lab = QLabel(text)
    lab.setWordWrap(True)
    if dim:
        lab.setProperty("dim", True)
    return lab


class PropertiesEditor(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._pending = False
        self._xform = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        self.tabs.setTabPosition(QTabWidget.TabPosition.West)
        self.tabs.setDocumentMode(True)
        self.pages = {}
        for pid, glyph, label in PAGES:
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QScrollArea.Shape.NoFrame)
            idx = self.tabs.addTab(scroll, glyph)
            self.tabs.setTabToolTip(idx, label)
            self.pages[pid] = scroll
        self.tabs.setCurrentIndex([p[0] for p in PAGES].index("object"))
        self.tabs.currentChanged.connect(lambda *_: self.schedule_rebuild())
        lay.addWidget(self.tabs)

        for topic in ("selection", "scene", "simulation", "material", "mode", "tool"):
            events.subscribe(topic, lambda *_: self.schedule_rebuild())
        events.subscribe("transform", lambda *_: self._sync_transform())
        self.rebuild()

    # ---------------------------------------------------------------------
    def set_pages(self, pages=None):
        """Show only these page ids (None: all of them)."""
        for i, (pid, _glyph, _label) in enumerate(PAGES):
            self.tabs.setTabVisible(i, pages is None or pid in pages)
        if not self.tabs.isTabVisible(self.tabs.currentIndex()):
            self.tabs.setCurrentIndex([p[0] for p in PAGES].index("object"))

    def schedule_rebuild(self):
        if not self._pending:
            self._pending = True
            QTimer.singleShot(0, self.rebuild)

    def rebuild(self):
        self._pending = False
        self._xform = None
        pid = PAGES[self.tabs.currentIndex()][0]
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)
        title = QLabel(f"<b>{PAGES[self.tabs.currentIndex()][2]}</b>")
        lay.addWidget(title)
        getattr(self, f"_page_{pid}")(lay)
        lay.addStretch(1)
        old = self.pages[pid].takeWidget()
        if old is not None:
            old.deleteLater()
        self.pages[pid].setWidget(page)

    def _need_object(self, lay):
        obj = self.ctx.active_object
        if obj is None:
            lay.addWidget(_label("No active object. Click an object in the viewport or outliner."))
        return obj

    # -- Tool ------------------------------------------------------------------
    def _page_tool(self, lay):
        tools = {t[0]: t for t in TOOLS.get(self.ctx.mode, [])}
        tid, glyph, label, implemented = tools.get(self.ctx.tool, (self.ctx.tool, "", self.ctx.tool, False))
        p = CollapsiblePanel(f"{glyph}  {label}")
        p.add_row("Mode", _label(self.ctx.mode.title().replace("_", " "), False))
        p.add_row("Status", _label("Implemented" if implemented else "Placeholder - settings TODO", False))
        if self.ctx.mode == "SCULPT":
            from ...core import sculpt
            st = sculpt.settings
            rad = FloatField(st["radius_px"], 1.0, 0, 2, 800, " px")
            rad.valueChanged.connect(lambda v: st.__setitem__("radius_px", float(v)))
            p.add_row("Radius", rad)
            strength = FloatField(st["strength"], 0.05, 2, 0, 1)
            strength.valueChanged.connect(lambda v: st.__setitem__("strength", float(v)))
            p.add_row("Strength", strength)
            sym = QWidget()
            h = QHBoxLayout(sym)
            h.setContentsMargins(0, 0, 0, 0)
            for i, axis in enumerate("XYZ"):
                c = QCheckBox(axis)
                c.setChecked(bool(st["symmetry"][i]))
                c.toggled.connect(lambda v, i=i: st["symmetry"].__setitem__(i, bool(v)))
                h.addWidget(c)
            p.add_row("Symmetry", sym)
            p.add_row("", _label("Drag on the mesh. Ctrl inverts, Shift smooths, [ ] radius, Shift [ ] strength. "
                                 "Sculpting needs vertices: subdivide or add a Subdivision modifier and apply it."))
        elif self.ctx.mode in ("VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT"):
            from ...core import paint
            st = paint.settings
            rad = FloatField(st["radius_px"], 1.0, 0, 2, 800, " px")
            rad.valueChanged.connect(lambda v: st.__setitem__("radius_px", float(v)))
            p.add_row("Radius", rad)
            strength = FloatField(st["strength"], 0.05, 2, 0, 1)
            strength.valueChanged.connect(lambda v: st.__setitem__("strength", float(v)))
            p.add_row("Strength", strength)
            if self.ctx.mode in ("VERTEX_PAINT", "TEXTURE_PAINT"):
                col = ColorButton(st["color"])
                col.colorChanged.connect(lambda v: st.__setitem__("color", tuple(v)))
                p.add_row("Colour", col)
            else:
                wt = FloatField(st["weight"], 0.05, 3, 0, 1)
                wt.valueChanged.connect(lambda v: st.__setitem__("weight", float(v)))
                p.add_row("Weight", wt)
            blend = self._combo(paint.BLENDS)
            blend.setCurrentText(st["blend"])
            blend.currentTextChanged.connect(lambda v: st.__setitem__("blend", v))
            p.add_row("Blend", blend)
            sym = QWidget()
            h = QHBoxLayout(sym)
            h.setContentsMargins(0, 0, 0, 0)
            for i, axis in enumerate("XYZ"):
                c = QCheckBox(axis)
                c.setChecked(bool(st["symmetry"][i]))
                c.toggled.connect(lambda v, i=i: st["symmetry"].__setitem__(i, bool(v)))
                h.addWidget(c)
            p.add_row("Symmetry", sym)
            obj = self.ctx.scene.active
            if self.ctx.mode == "WEIGHT_PAINT" and obj is not None and isinstance(obj.data, Mesh):
                lay.addWidget(p)
                self._vertex_groups_panel(lay, obj)
                return
            if self.ctx.mode == "TEXTURE_PAINT" and obj is not None and isinstance(obj.data, Mesh):
                from ...core import texpaint
                mat = obj.material()
                node = texpaint._base_color_image(mat) if mat is not None else None
                image = node.values["image"] if node is not None else None
                p.add_row("Image", _label(image or "None: the first stroke makes one (1024 px, UVs unwrapped)"))
                new = QPushButton("New Texture")
                new.clicked.connect(lambda: self._mod_op("paint.texture_new", obj))
                p.add_row("", new)
                p.add_row("", _label("Drag on the mesh. Ctrl inverts, Shift softens, Fill tool fills the image. "
                                     "Shows in Material Preview (needs a ray-tracing GPU)."))
        lay.addWidget(p)

    # -- Render ----------------------------------------------------------------
    def _page_render(self, lay):
        r = self.ctx.scene.render
        engine = QComboBox()
        for eid, eng in ENGINES.items():
            engine.addItem(eng.label + ("  (placeholder)" if eng.is_placeholder else ""), eid)
        engine.setCurrentIndex(max(0, engine.findData(r.engine)))
        engine.currentIndexChanged.connect(lambda i: (setattr(r, "engine", engine.itemData(i)),
                                                      events.emit("redraw"), self.schedule_rebuild()))
        top = CollapsiblePanel("Render Engine")
        top.add_row("Engine", engine)
        rt = r.engine == "RAYTRACE"
        if r.engine == "PATHTRACER":
            top.add_row("", _label("Experimental: full path tracing is slow to clear up. Ray Tracing gives a clean "
                                   "image much faster."))
        lay.addWidget(top)

        def setter(name, redraw=True):
            return lambda v: (setattr(r, name, v), events.emit("redraw") if redraw else None)

        sampling = CollapsiblePanel("Sampling")
        vkey, skey, bkey = (("rt_preview_samples", "rt_samples", "rt_max_bounces") if rt
                            else ("preview_samples", "samples", "max_bounces"))
        vs = IntField(getattr(r, vkey, 16 if rt else 512), 1, 65536)
        vs.valueChanged.connect(setter(vkey))
        sampling.add_row("Viewport Samples", vs)
        s = IntField(getattr(r, skey, 64 if rt else 128), 1, 65536)
        s.valueChanged.connect(setter(skey, False))
        sampling.add_row("Render Samples", s)
        ad = QCheckBox()
        ad.setChecked(bool(getattr(r, "use_adaptive", True)))
        ad.toggled.connect(setter("use_adaptive"))
        sampling.add_row("Adaptive Sampling", ad)
        th = FloatField(getattr(r, "adaptive_threshold", 0.01), 0.005, 3, 0.001, 1.0)
        th.valueChanged.connect(setter("adaptive_threshold"))
        sampling.add_row("Noise Threshold", th)
        dn = QCheckBox()
        dn.setChecked(bool(getattr(r, "use_denoising", True)))
        dn.toggled.connect(setter("use_denoising", False))
        sampling.add_row("Denoise Render", dn)
        dv = QCheckBox()
        dv.setChecked(bool(getattr(r, "use_denoising_viewport", True)))
        dv.toggled.connect(setter("use_denoising_viewport"))
        sampling.add_row("Denoise Viewport", dv)
        lay.addWidget(sampling)

        blur = CollapsiblePanel("Motion Blur")
        mbo = QCheckBox()
        mbo.setChecked(bool(getattr(r, "use_motion_blur", False)))
        mbo.toggled.connect(setter("use_motion_blur", False))
        blur.add_row("Motion Blur", mbo)
        sh = FloatField(getattr(r, "motion_blur_shutter", 0.5), 0.05, 2, 0.0, 10.0)
        sh.valueChanged.connect(setter("motion_blur_shutter", False))
        blur.add_row("Shutter (frames)", sh)
        lay.addWidget(blur)

        paths = CollapsiblePanel("Light Paths")
        mb = IntField(getattr(r, bkey, 3 if rt else 8), 0, 1024)
        mb.valueChanged.connect(setter(bkey))
        paths.add_row("Max Bounces", mb)
        cl = FloatField(getattr(r, "clamp_indirect", 10.0), 1.0, 1, 0.0, 1e6)
        cl.valueChanged.connect(setter("clamp_indirect"))
        paths.add_row("Clamp Indirect", cl)
        lay.addWidget(paths)

        film = CollapsiblePanel("Film & Colour")
        tr = QCheckBox()
        tr.setChecked(bool(getattr(r, "film_transparent", False)))
        tr.toggled.connect(setter("film_transparent", False))
        film.add_row("Transparent", tr)
        film.add_row("View Transform", self._combo(["AgX", "Standard"], getattr(r, "view_transform", "AgX"),
                                                    setter("view_transform")))
        ex = FloatField(getattr(r, "exposure", 0.0), 0.1, 2, -32, 32)
        ex.valueChanged.connect(setter("exposure"))
        film.add_row("Exposure", ex)
        lay.addWidget(film)

        fmt = CollapsiblePanel("Format")
        # users pick Low or High; exact sizes and the frame rate are for agents (render.settings)
        from ...core.settings_ops import quality_of
        res_row = QWidget()
        rl = QHBoxLayout(res_row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        group = QButtonGroup(res_row)
        for q, pct in (("LOW", 50), ("HIGH", 100)):
            w, h = max(4, r.resolution_x * pct // 100), max(4, r.resolution_y * pct // 100)
            b = QPushButton(f"{'Low' if q == 'LOW' else 'High'}  ({w}×{h})")
            b.setCheckable(True)
            b.setChecked(quality_of(r) == q)
            b.setToolTip("Quick renders and previews: half size" if q == "LOW" else
                         "Final quality: full size (renders take about four times longer)")
            b.clicked.connect(lambda _=False, qq=q: operators.call("render.settings", quality=qq))
            group.addButton(b)
            rl.addWidget(b)
        fmt.add_row("Resolution", res_row)
        lay.addWidget(fmt)

        btns = QHBoxLayout()
        b1 = QPushButton("◫  Render Image  (F12)")
        b1.clicked.connect(lambda: operators.call("render.render"))
        b2 = QPushButton("Render Animation")
        b2.clicked.connect(lambda: operators.call("render.animation_window"))
        b3 = QPushButton("🎞  Render Video")
        b3.setToolTip("One video file with the scene's sound (.mp4 needs FFmpeg; .avi always works)")
        b3.clicked.connect(lambda: operators.call("render.video_window"))
        btns.addWidget(b1)
        btns.addWidget(b2)
        btns.addWidget(b3)
        lay.addLayout(btns)

    # -- Output ------------------------------------------------------------------
    def _page_output(self, lay):
        scene, r = self.ctx.scene, self.ctx.scene.render
        p = CollapsiblePanel("Frame Range")
        fs, fe = IntField(scene.frame_start, 0, 10**6), IntField(scene.frame_end, 0, 10**6)
        fs.valueChanged.connect(lambda v: (setattr(scene, "frame_start", v), events.emit("frame", scene.frame_current)))
        fe.valueChanged.connect(lambda v: (setattr(scene, "frame_end", v), events.emit("frame", scene.frame_current)))
        p.add_row("Frame Start", fs)
        p.add_row("End", fe)
        lay.addWidget(p)
        o = CollapsiblePanel("Output")
        path = QLineEdit(r.output_path)
        path.editingFinished.connect(lambda: setattr(r, "output_path", path.text()))
        o.add_row("Path", path)
        o.add_row("File Format", self._combo(["PNG", "JPEG", "OpenEXR", "TIFF", "FFmpeg Video"], r.file_format,
                                              lambda v: setattr(r, "file_format", v)))
        lay.addWidget(o)

    # -- Scene -----------------------------------------------------------------------
    def _page_scene(self, lay):
        scene = self.ctx.scene
        p = CollapsiblePanel("Scene")
        p.add_row("Camera", _label("(none) - active camera TODO", False))
        p.add_row("Units", self._combo(["Metric", "Imperial", "None"], scene.unit_system,
                                       lambda v: setattr(scene, "unit_system", v)))
        lay.addWidget(p)
        g = CollapsiblePanel("Physics")
        grav = Vec3Field(tuple(scene.gravity))
        grav.valueChanged.connect(lambda v: setattr(scene, "gravity", Vec3(*v)))
        g.add_row("Gravity", grav)
        ts = FloatField(scene.time_scale, 0.01, 4, 0.0001, 10)
        ts.setToolTip("Physics seconds per second of animation: 1 = real time, 0.01 = 100x slow motion "
                      "(bullets, rigid bodies)")
        ts.valueChanged.connect(lambda v: setattr(scene, "time_scale", float(v)))
        g.add_row("Time Scale", ts)
        lay.addWidget(g)
        a = CollapsiblePanel("Audio")
        a.add_row("Sample Rate", self._combo(["44100 Hz", "48000 Hz", "96000 Hz"], "48000 Hz"))
        a.add_row("Volume", FloatField(1.0, 0.05, 2, 0, 100))
        lay.addWidget(a)

    # -- World -----------------------------------------------------------------------
    def _page_world(self, lay):
        world = self.ctx.scene.world
        p = CollapsiblePanel("Surface")
        c = ColorButton(world.color)
        c.colorChanged.connect(lambda v: (setattr(world, "color", v), events.emit("redraw")))
        p.add_row("Colour", c)
        st = FloatField(world.strength, 0.1, 3, 0, 1000)
        st.valueChanged.connect(lambda v: (setattr(world, "strength", v), events.emit("redraw")))
        p.add_row("Strength", st)
        lay.addWidget(p)

        env = CollapsiblePanel("HDRI Environment")
        name = os.path.basename(getattr(world, "hdri", "") or "") or "(none - uniform colour)"
        env.add_row("Image", _label(name, False))
        row = QHBoxLayout()
        load = QPushButton("Load HDRI…")
        load.clicked.connect(lambda: self._load_hdri(world))
        clear = QPushButton("Clear")
        clear.clicked.connect(lambda: self._set_hdri(world, ""))
        row.addWidget(load)
        row.addWidget(clear)
        box = QWidget()
        box.setLayout(row)
        env.add_row("", box)
        rot = FloatField(getattr(world, "hdri_rotation", 0.0), 5.0, 1, -360, 360, "°")
        rot.valueChanged.connect(lambda v: (setattr(world, "hdri_rotation", v), events.emit("redraw")))
        env.add_row("Rotation", rot)
        env.add_row("", _label("Used by the Path Tracer (Rendered shading, F12).", False))
        lay.addWidget(env)

    def _load_hdri(self, world):
        start = pathtracer.resolve_hdri("assets/hdris/polyhaven")
        path, _ = QFileDialog.getOpenFileName(self, "Load HDRI", start, "Radiance HDR (*.hdr);;All files (*)")
        if path:
            self._set_hdri(world, path)

    def _set_hdri(self, world, path):
        world.hdri = path
        events.emit("redraw")
        events.emit("scene")

    # -- Object -------------------------------------------------------------------------
    def _page_object(self, lay):
        obj = self._need_object(lay)
        if obj is None:
            return
        name = QLineEdit(obj.name)
        name.editingFinished.connect(lambda: self.ctx.scene.rename(obj, name.text()))
        lay.addWidget(name)
        p = CollapsiblePanel("Transform")
        loc = Vec3Field(tuple(obj.location), 0.1, " m")
        rot = Vec3Field(tuple(obj.rotation), 1.0, "°")
        scl = Vec3Field(tuple(obj.scale), 0.1)
        loc.valueChanged.connect(lambda v: self._set_xform(obj, "location", v))
        rot.valueChanged.connect(lambda v: self._set_xform(obj, "rotation", v))
        scl.valueChanged.connect(lambda v: self._set_xform(obj, "scale", v))
        p.add_row("Location", loc)
        p.add_row("Rotation", rot)
        p.add_row("Scale", scl)
        self._xform = (obj, loc, rot, scl)
        lay.addWidget(p)
        rel = CollapsiblePanel("Relations", expanded=False)
        rel.add_row("Parent", _label("TODO(impl): parenting", False))
        lay.addWidget(rel)
        vis = CollapsiblePanel("Visibility")
        cb = QCheckBox("Show in Viewport")
        cb.setChecked(obj.visible)
        cb.toggled.connect(lambda v: (setattr(obj, "visible", v), events.emit("scene")))
        vis.add_row("", cb)
        rc = QCheckBox("Show in Renders")
        rc.setChecked(True)
        vis.add_row("", rc)
        lay.addWidget(vis)

    def _set_xform(self, obj, attr, value):
        setattr(obj, attr, Vec3(*value))
        events.emit("redraw")

    def _sync_transform(self):
        if not self._xform:
            return
        obj, loc, rot, scl = self._xform
        loc.set_quiet(tuple(obj.location))
        rot.set_quiet(tuple(obj.rotation))
        scl.set_quiet(tuple(obj.scale))

    # -- Modifiers ---------------------------------------------------------------------
    def _page_modifiers(self, lay):
        from ...core import modifiers as mods
        obj = self._need_object(lay)
        if obj is None:
            return
        if not isinstance(obj.data, Mesh):
            lay.addWidget(_label("Modifiers work on mesh objects."))
            return
        add = QToolButton()
        add.setText("+  Add Modifier")
        add.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(add)
        for t, (label, _, _) in mods.TYPES.items():
            menu.addAction(label).triggered.connect(lambda _=False, t=t: self._mod_op("object.modifier_add", obj, type=t))
        add.setMenu(menu)
        lay.addWidget(add)
        if not obj.modifiers:
            lay.addWidget(_label("No modifiers. They change the mesh non-destructively; Apply bakes one in."))
            return
        ev = mods.evaluated(obj)
        lay.addWidget(_label(f"Result: {len(ev.verts)} vertices, {len(ev.faces)} faces"))
        for i, mod in enumerate(obj.modifiers):
            label = mods.TYPES.get(mod.get("type"), (mod.get("type"),))[0]
            p = CollapsiblePanel(f"⚙  {mod.get('name', label)}")
            vis = QWidget()
            h = QHBoxLayout(vis)
            h.setContentsMargins(0, 0, 0, 0)
            for key, text in (("show_viewport", "Viewport"), ("show_render", "Render")):
                c = QCheckBox(text)
                c.setChecked(bool(mod.get(key, True)))
                c.toggled.connect(lambda v, k=key, i=i: self._mod_set(obj, i, k, v))
                h.addWidget(c)
            p.add_row("Show", vis)
            defaults = mods.TYPES.get(mod.get("type"), (None, {}))[1]
            for key, default in defaults.items():
                p.add_row(key.replace("_", " ").title(), self._mod_field(obj, i, key, default, mod.get(key, default)))
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            for text, op, kw in (("Apply", "object.modifier_apply", {}),
                                 ("▲", "object.modifier_move", {"direction": "UP"}),
                                 ("▼", "object.modifier_move", {"direction": "DOWN"}),
                                 ("Remove", "object.modifier_remove", {})):
                b = QPushButton(text)
                b.clicked.connect(lambda _=False, op=op, kw=kw, i=i: self._mod_op(op, obj, modifier=i, **kw))
                h.addWidget(b)
            p.add_row("", row)
            lay.addWidget(p)

    def _mod_field(self, obj, i, key, default, value):
        from PySide6.QtWidgets import QComboBox
        set_ = lambda v, k=key: self._mod_set(obj, i, k, v)  # noqa: E731
        if key in MODIFIER_CHOICES:
            w = QComboBox()
            w.addItems(MODIFIER_CHOICES[key])
            w.setCurrentText(str(value))
            w.currentTextChanged.connect(set_)
        elif key == "object":
            w = QComboBox()
            w.addItems([""] + [o.name for o in self.ctx.scene.objects if o is not obj and isinstance(o.data, Mesh)])
            w.setCurrentText(str(value))
            w.currentTextChanged.connect(set_)
        elif isinstance(default, list) and default and isinstance(default[0], bool):
            w = QWidget()
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            boxes = []
            for axis, on in zip("XYZ", value):
                c = QCheckBox(axis)
                c.setChecked(bool(on))
                c.toggled.connect(lambda _v: set_([b.isChecked() for b in boxes]))
                boxes.append(c)
                h.addWidget(c)
        elif isinstance(default, list) and len(default) == 3:
            w = Vec3Field(tuple(value))
            w.valueChanged.connect(lambda v: set_(list(v)))
        elif isinstance(default, bool):
            w = QCheckBox()
            w.setChecked(bool(value))
            w.toggled.connect(set_)
        elif isinstance(default, int):
            w = IntField(int(value))
            w.valueChanged.connect(set_)
        else:
            w = FloatField(float(value))
            w.valueChanged.connect(set_)
        return w

    def _mod_set(self, obj, i, key, value):
        try:
            operators.call("object.modifier_set", object=obj.name, modifier=i, settings={key: value})
        except Exception as exc:  # noqa: BLE001 - shown, not fatal
            from ...core import log
            log.warn(str(exc))

    def _mod_op(self, op, obj, **kw):
        try:
            operators.call(op, object=obj.name, **kw)
        except Exception as exc:  # noqa: BLE001
            from ...core import log
            log.warn(str(exc))
        self.schedule_rebuild()

    def _vertex_groups_panel(self, lay, obj):
        m = obj.data
        p = CollapsiblePanel("Vertex Groups", expanded=bool(m.vertex_groups) or self.ctx.mode == "WEIGHT_PAINT")
        lst = QListWidget()
        lst.setMaximumHeight(110)
        names = list(m.vertex_groups)
        lst.addItems(names)
        if m.active_group in names:
            lst.setCurrentRow(names.index(m.active_group))
        lst.currentTextChanged.connect(
            lambda t: t and t != m.active_group and self._mod_op("object.vertex_group_set_active", obj, name=t))
        p.add_row("", lst)
        row = QWidget()
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        add = QPushButton("+")
        add.clicked.connect(lambda: self._mod_op("object.vertex_group_add", obj))
        rm = QPushButton("−")
        rm.clicked.connect(lambda: m.vertex_groups and self._mod_op("object.vertex_group_remove", obj))
        assign = QPushButton("Assign Selected")
        assign.setToolTip("Edit Mode: give the selected vertices weight 1 in the active group")
        assign.clicked.connect(lambda: self._mod_op("object.vertex_group_assign", obj))
        for b in (add, rm, assign):
            h.addWidget(b)
        p.add_row("", row)
        lay.addWidget(p)

    # -- Particles / Physics -------------------------------------------------------------
    def _page_particles(self, lay):
        obj = self._need_object(lay)
        if obj is None:
            return
        self._sim_buttons(lay, obj, ["Particles"])
        self._sim_panels(lay, obj, ["Particles"])

    def _page_physics(self, lay):
        obj = self._need_object(lay)
        if obj is None:
            return
        cats = ["Physics", "Fluids", "Gunshot", "Human"]
        self._sim_buttons(lay, obj, cats)
        self._sim_panels(lay, obj, cats)

    def _sim_buttons(self, lay, obj, categories):
        groups = by_category()
        for cat in categories:
            lay.addWidget(_label(cat.upper()))
            grid = QGridLayout()
            grid.setSpacing(4)
            for i, cls in enumerate(groups.get(cat, [])):
                on = cls.idname in obj.simulations
                b = QPushButton(("✕  " if on else "+  ") + cls.label)
                b.setCheckable(True)
                b.setChecked(on)
                b.setToolTip(cls.description)
                b.clicked.connect(lambda _=False, sid=cls.idname: self._toggle_sim(obj, sid))
                grid.addWidget(b, i // 2, i % 2)
            lay.addLayout(grid)

    def _toggle_sim(self, obj, sid):
        if sid in obj.simulations:
            remove_simulation(obj, sid)
        else:
            add_simulation(obj, sid)

    def _sim_panels(self, lay, obj, categories):
        for sid, sim in obj.simulations.items():
            if SIMS[sid].category not in categories:
                continue
            p = CollapsiblePanel(f"≈  {sim.label}")
            build_schema_form(p, sim.settings_schema, sim.settings)
            status = "Baked" if sim.baked else "Not baked"
            p.add_row("Cache", _label(status, False))
            row = QWidget()
            h = QHBoxLayout(row)
            h.setContentsMargins(0, 0, 0, 0)
            bake = QPushButton("Bake")
            bake.clicked.connect(lambda _=False, s=sim: s.bake(self.ctx.scene))
            free = QPushButton("Free Bake")
            free.clicked.connect(lambda _=False, s=sim: s.free_bake())
            h.addWidget(bake)
            h.addWidget(free)
            p.add_row("", row)
            lay.addWidget(p)

    # -- Constraints -----------------------------------------------------------------------
    def _page_constraints(self, lay):
        obj = self._need_object(lay)
        if obj is None:
            return
        b = QPushButton("+  Add Object Constraint  •")
        b.clicked.connect(lambda: operators.call("object.constraint_add"))
        lay.addWidget(b)
        lay.addWidget(_label("Copy Location / Track To / Child Of / IK ... TODO(impl)"))

    # -- Data --------------------------------------------------------------------------------
    def _page_data(self, lay):
        obj = self._need_object(lay)
        if obj is None:
            return
        if isinstance(obj.data, Mesh):
            p = CollapsiblePanel(f"△  {obj.data.name}")
            p.add_row("Vertices", _label(str(len(obj.data.verts)), False))
            p.add_row("Edges", _label(str(len(obj.data.edges())), False))
            p.add_row("Faces", _label(str(len(obj.data.faces)), False))
            lay.addWidget(p)
            self._vertex_groups_panel(lay, obj)
            m = obj.data
            uvp = CollapsiblePanel("UV Maps", expanded=False)
            uvp.add_row("UVs", _label("UVMap" if m.uvs is not None else "None (U unwraps in Edit Mode)", False))
            lay.addWidget(uvp)
            cp = CollapsiblePanel("Color Attributes", expanded=m.colors_valid())
            cp.add_row("Colors", _label("Painted (Vertex Paint)" if m.colors_valid() else "None", False))
            use = QPushButton("Use in Material")
            use.clicked.connect(lambda: self._mod_op("material.use_vertex_colors", obj))
            cp.add_row("", use)
            lay.addWidget(cp)
            for title in ("Shape Keys", "Normals"):
                sub = CollapsiblePanel(title, expanded=False)
                sub.add_row("", _label("TODO(impl)"))
                lay.addWidget(sub)
            return
        p = CollapsiblePanel(obj.type.title().replace("_", " "))
        if not obj.props:
            p.add_row("", _label("No data settings for this object type yet."))
        for key, value in obj.props.items():
            if isinstance(value, bool):
                w = QCheckBox()
                w.setChecked(value)
                w.toggled.connect(lambda v, k=key: obj.props.__setitem__(k, v))
            elif isinstance(value, float):
                w = FloatField(value)
                w.valueChanged.connect(lambda v, k=key: obj.props.__setitem__(k, v))
            elif isinstance(value, tuple) and len(value) == 3:
                w = ColorButton(value)
                w.colorChanged.connect(lambda v, k=key: obj.props.__setitem__(k, v))
            else:
                w = QLineEdit(str(value))
                w.editingFinished.connect(lambda k=key, e=w: obj.props.__setitem__(k, e.text()))
            p.add_row(key.replace("_", " ").title(), w)
        lay.addWidget(p)

    # -- Material -------------------------------------------------------------------------
    def _page_material(self, lay):
        obj = self._need_object(lay)
        if obj is None:
            return
        slots = QListWidget()
        slots.setMaximumHeight(110)
        for m in obj.materials:
            slots.addItem(f"●  {m.name}")
        if obj.materials:
            slots.setCurrentRow(obj.active_material)
        slots.currentRowChanged.connect(lambda i: (setattr(obj, "active_material", i), events.emit("redraw")))
        lay.addWidget(slots)
        row = QHBoxLayout()
        new = QPushButton("+  New")
        new.clicked.connect(lambda: operators.call("material.new"))
        rem = QPushButton("−  Remove Slot")
        rem.clicked.connect(lambda: self._remove_slot(obj))
        row.addWidget(new)
        row.addWidget(rem)
        if self.ctx.mode == "EDIT":
            assign = QPushButton("Assign")
            assign.setToolTip("Put the selected faces in this material slot")
            assign.clicked.connect(lambda: operators.call("material.assign", object=obj.name))
            row.addWidget(assign)
        lay.addLayout(row)
        mat = obj.material()
        if mat is None:
            return
        p = CollapsiblePanel("Surface")
        name = QLineEdit(mat.name)
        name.editingFinished.connect(lambda: (setattr(mat, "name", name.text()), events.emit("material")))
        p.add_row("Name", name)
        p.add_row("Surface", _label("Principled BSDF", False))
        col = ColorButton(mat.base_color)
        col.colorChanged.connect(lambda v: (setattr(mat, "base_color", v), events.emit("redraw")))
        p.add_row("Base Colour", col)
        def field(panel, attr, lo, hi, step=0.05, label=None):
            f = FloatField(getattr(mat, attr), step, 3, lo, hi)
            f.valueChanged.connect(lambda v, a=attr: (setattr(mat, a, v), events.emit("redraw")))
            panel.add_row(label or attr.replace("_", " ").title(), f)

        for attr, lo, hi in (("metallic", 0, 1), ("roughness", 0, 1), ("ior", 1, 4), ("alpha", 0, 1)):
            field(p, attr, lo, hi, label="IOR" if attr == "ior" else None)
        img = QPushButton("Image…")
        img.setToolTip("Use an image file for the base colour")
        img.clicked.connect(lambda: self._pick_image(obj))
        lib = QPushButton("Library…")
        lib.setToolTip("Pick a texture set from the bundled Poly Haven / ambientCG library")
        lib.clicked.connect(lambda: self._pick_library(obj))
        row2 = QHBoxLayout()
        row2.addWidget(img)
        row2.addWidget(lib)
        p.add_row("Textures", row2)
        nodes = QPushButton("Edit in Node Editor")
        nodes.clicked.connect(lambda: events.emit("show_editor", "NODES"))
        p.add_row("", nodes)
        lay.addWidget(p)
        tr = CollapsiblePanel("Transmission", expanded=mat.transmission > 0)
        field(tr, "transmission", 0, 1, label="Weight")
        prio = FloatField(float(getattr(mat, "nested_priority", 0)), 1.0, 0, 0, 100)
        prio.setToolTip("Nested media: where this mesh overlaps another (water in a glass), the higher "
                        "priority wins. 0 = not nested")
        prio.valueChanged.connect(lambda v: (setattr(mat, "nested_priority", int(v)), events.emit("material")))
        tr.add_row("Nested Priority", prio)
        lay.addWidget(tr)
        sss = CollapsiblePanel("Subsurface", expanded=mat.subsurface_weight > 0)
        field(sss, "subsurface_weight", 0, 1, label="Weight")
        field(sss, "subsurface_scale", 0, 10, 0.01, label="Scale (m)")
        rad = ColorButton(tuple(min(1.0, c) for c in mat.subsurface_radius))
        rad.colorChanged.connect(lambda v: (setattr(mat, "subsurface_radius", tuple(v)), events.emit("redraw")))
        sss.add_row("Radius", rad)
        lay.addWidget(sss)
        coat = CollapsiblePanel("Coat", expanded=mat.coat_weight > 0)
        field(coat, "coat_weight", 0, 1, label="Weight")
        field(coat, "coat_roughness", 0, 1, label="Roughness")
        lay.addWidget(coat)
        em = CollapsiblePanel("Emission", expanded=mat.emission_strength > 0)
        ecol = ColorButton(mat.emission)
        ecol.colorChanged.connect(lambda v: (setattr(mat, "emission", v), events.emit("redraw")))
        em.add_row("Colour", ecol)
        field(em, "emission_strength", 0, 1000, 0.1, label="Strength")
        lay.addWidget(em)
        settings = CollapsiblePanel("Settings", expanded=False)
        settings.add_row("Blend Mode", self._combo(["Opaque", "Alpha Clip", "Alpha Blend"]))
        settings.add_row("Backface Culling", QCheckBox())
        lay.addWidget(settings)

    def _pick_image(self, obj):
        path, _ = QFileDialog.getOpenFileName(self, "Base Colour Image", "",
                                              "Images (*.png *.jpg *.jpeg *.tga *.bmp *.webp *.tif *.tiff)")
        if path:
            operators.call("material.image", filepath=path, object=obj.name, input="Base Color")
            events.emit("material")

    def _pick_library(self, obj):
        from PySide6.QtWidgets import QInputDialog
        from ...materials import library
        found = library.search("", 5000)
        if not found:
            QMessageBox.information(self, "Material Library", "No library materials are installed.")
            return
        names = [f"{e.get('name')}  ({e['id']})" for e in found]
        choice, ok = QInputDialog.getItem(self, "Material Library", "Material:", names, 0, False)
        if ok and choice:
            asset = found[names.index(choice)]["id"]
            operators.call("material.library_apply", asset=asset, object=obj.name)
            events.emit("material")

    def _remove_slot(self, obj):
        if obj.materials:
            operators.call("material.slot_remove", object=obj.name)

    # -- Texture ---------------------------------------------------------------------------
    def _page_texture(self, lay):
        b = QPushButton("+  New Texture  •")
        b.clicked.connect(lambda: not_implemented("Texture data blocks"))
        lay.addWidget(b)
        lay.addWidget(_label("Brush / displacement / particle textures - TODO(impl)"))

    # ---------------------------------------------------------------------------------------
    @staticmethod
    def _combo(items, current=None, on_change=None):
        c = QComboBox()
        c.addItems(items)
        if current:
            c.setCurrentText(current)
        if on_change:
            c.currentTextChanged.connect(on_change)
        return c
