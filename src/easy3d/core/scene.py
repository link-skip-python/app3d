"""Scene data: meshes, objects and the scene itself."""

from . import events
from .mathutils import Mat4, Vec3

# Object types. Non-mesh types are drawn as wire "glyphs" in the viewport.
OBJECT_TYPES = (
    "MESH", "CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER", "HUMAN", "GUN", "CURVE",
)


class Mesh:
    def __init__(self, verts=None, faces=None, name="Mesh"):
        self.name = name
        self.verts = [Vec3(*v) for v in (verts or [])]
        self.faces = [tuple(f) for f in (faces or [])]
        self.uvs = None                 # per face: ((u, v) per corner), parallel to faces (core/uvs.py)
        self.selected_verts: set[int] = set()   # Edit Mode selection
        self.selected_faces: set[int] = set()   # Face select (explicit: see core/editmesh.py)
        self.vertex_colors = None       # Vertex Paint: (r, g, b, a) sRGB per vertex, or None
        self.face_material = None       # material slot per face, or None: the active one (core/matslots.py)
        self.vertex_groups = {}         # Weight Paint: group name -> weight (0..1) per vertex
        self.active_group = None        # the group Weight Paint draws into
        self.version = 0                # bump with touch() after editing verts/faces (GPU re-upload)
        # Shading: faces meeting at less than this angle (degrees) are smoothed; 0 = flat,
        # 180 = fully smooth. Auto smooth by default so curved shapes never look faceted.
        self.smooth_angle = 30.0

    def touch(self):
        """Mark the geometry as changed so the GPU viewport re-uploads it."""
        self.version += 1

    def edges(self):
        seen = set()
        for face in self.faces:
            for i in range(len(face)):
                a, b = face[i], face[(i + 1) % len(face)]
                seen.add((a, b) if a < b else (b, a))
        return sorted(seen)

    def copy(self):
        m = Mesh(self.verts, self.faces, self.name)
        m.smooth_angle = self.smooth_angle
        m.uvs = list(self.uvs) if self.uvs is not None else None
        m.vertex_colors = list(self.vertex_colors) if self.vertex_colors is not None else None
        m.face_material = list(self.face_material) if self.face_material is not None else None
        m.vertex_groups = {k: list(v) for k, v in self.vertex_groups.items()}
        m.active_group = self.active_group
        return m

    def colors_valid(self):
        return self.vertex_colors is not None and len(self.vertex_colors) == len(self.verts)


class Object:
    def __init__(self, name, type="MESH", data=None):
        assert type in OBJECT_TYPES, type
        self.name = name
        self.type = type
        self.data = data                # Mesh for MESH objects
        self.location = Vec3()
        self.rotation = Vec3()          # Euler XYZ, degrees
        self.scale = Vec3(1, 1, 1)
        self.visible = True
        self.materials = []             # list[Material]
        self.active_material = 0
        self.modifiers = []             # list[dict] - TODO(impl): modifier stack
        self.constraints = []           # TODO(impl)
        self.simulations = {}           # idname -> Simulation instance
        self.props = {}                 # type specific (light power, camera lens...)
        self.parent = None              # TODO(impl): parenting

    def matrix_world(self) -> Mat4:
        return Mat4.compose(self.location, self.rotation, self.scale)

    def material(self):
        if 0 <= self.active_material < len(self.materials):
            return self.materials[self.active_material]
        return None

    def copy(self, name):
        o = Object(name, self.type, self.data.copy() if isinstance(self.data, Mesh) else self.data)
        o.location, o.rotation, o.scale = self.location.copy(), self.rotation.copy(), self.scale.copy()
        o.materials = list(self.materials)
        o.props = dict(self.props)
        return o


class RenderSettings:
    def __init__(self):
        self.engine = "RAYTRACE"         # Ray Tracing (default) | PATHTRACER (experimental) | RASTER
        self.resolution_x = 1920
        self.resolution_y = 1080
        self.resolution_percent = 50
        self.samples = 128               # final render (F12)
        self.preview_samples = 512       # Rendered viewport shading
        self.use_adaptive = True         # stop pixels whose noise is below the threshold
        self.adaptive_threshold = 0.01
        self.use_denoising = True        # final render: Open Image Denoise when available
        self.use_denoising_viewport = True   # Rendered viewport, once it has converged
        self.max_bounces = 8
        # Ray Tracing engine: few bounces and samples, denoised straight away (fast, clean)
        self.rt_samples = 64             # final render
        self.rt_preview_samples = 16     # Rendered viewport
        self.rt_max_bounces = 3
        self.clamp_indirect = 10.0       # 0 = off; tames fireflies
        self.film_transparent = False
        self.view_transform = "AgX"      # or "Standard"
        self.use_motion_blur = False     # final render: animated objects / camera smear over the shutter
        self.motion_blur_shutter = 0.5   # frames the shutter stays open, centred on the frame
        self.exposure = 0.0              # stops
        self.output_path = "//render/"
        self.file_format = "PNG"


class WorldSettings:
    def __init__(self):
        self.color = (0.05, 0.05, 0.05)
        self.strength = 1.0
        self.hdri = ""                   # .hdr environment (path tracer); "" = uniform colour
        self.hdri_rotation = 0.0         # degrees around Z


class Scene:
    def __init__(self, name="Scene"):
        self.name = name
        self.objects: list[Object] = []
        self.active: Object | None = None
        self.selected: list[Object] = []
        self.frame_current = 1
        self.frame_start = 1
        self.frame_end = 250
        self.fps = 24
        self.cursor = Vec3()            # 3D cursor - new objects are added here
        self.gravity = Vec3(0, 0, -9.81)
        self.time_scale = 1.0           # physics seconds per real second: 0.01 = bullets in slow motion
        self.unit_system = "Metric"
        self.render = RenderSettings()
        self.world = WorldSettings()
        self.sequencer = None           # audio.sequencer.Sequencer, set at startup
        self.sound = {}                 # scene sound settings (audio/scene_audio.py SETTINGS)
        self.markers = []               # [{frame, name, camera}]: shots (core/edit.py)
        self.strips = []                # titles, fades and images over the render (core/edit.py)
        self.node_trees = {}            # non-material trees: "GEOMETRY", "SOUND", ...

    # -- objects --------------------------------------------------------------
    def unique_name(self, base):
        names = {o.name for o in self.objects}
        if base not in names:
            return base
        i = 1
        while f"{base}.{i:03d}" in names:
            i += 1
        return f"{base}.{i:03d}"

    def link(self, obj, select=True):
        obj.name = self.unique_name(obj.name)
        self.objects.append(obj)
        events.emit("scene")
        if select:
            self.select(obj)
        return obj

    def unlink(self, obj):
        if obj in self.objects:
            self.objects.remove(obj)
        if obj in self.selected:
            self.selected.remove(obj)
        if self.active is obj:
            self.active = self.selected[-1] if self.selected else None
        events.emit("scene")
        events.emit("selection")

    def rename(self, obj, name):
        if name and name != obj.name:
            obj.name = self.unique_name(name)
            events.emit("scene")

    # -- selection ------------------------------------------------------------
    def is_selected(self, obj):
        return obj in self.selected

    def select(self, obj, extend=False, toggle=False):
        if obj is None:
            return
        if toggle and obj in self.selected and self.active is obj:
            self.selected.remove(obj)
            self.active = self.selected[-1] if self.selected else None
        else:
            if not extend:
                self.selected = []
            if obj not in self.selected:
                self.selected.append(obj)
            self.active = obj
        events.emit("selection")

    def select_many(self, objs, extend=False):
        if not extend:
            self.selected = []
        for o in objs:
            if o not in self.selected:
                self.selected.append(o)
        if objs:
            self.active = objs[-1]
        events.emit("selection")

    def deselect_all(self):
        self.selected = []
        events.emit("selection")

    def select_all(self):
        self.selected = [o for o in self.objects if o.visible]
        if self.active not in self.selected:
            self.active = self.selected[-1] if self.selected else None
        events.emit("selection")

    # -- time -----------------------------------------------------------------
    def set_frame(self, frame):
        from . import anim
        frame = int(frame)
        if frame != self.frame_current:
            self.frame_current = frame
            anim.evaluate_scene(self, frame)
            events.emit("frame", frame)

    # -- info -----------------------------------------------------------------
    def stats(self):
        verts = faces = 0
        for o in self.objects:
            if isinstance(o.data, Mesh) and o.visible:
                verts += len(o.data.verts)
                faces += len(o.data.faces)
        return {
            "objects": len(self.objects),
            "selected": len(self.selected),
            "verts": verts,
            "faces": faces,
        }
