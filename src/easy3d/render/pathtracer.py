"""Path tracer (Phase 4): progressive GPU path tracing with hardware ray queries.

The renderer itself lives in C++ (``VulkanViewport.path_trace``, cpp/shaders/pathtrace.comp). This
module turns a scene into what it needs:

* ``scene_items``: renderable geometry (meshes, guns, humans) with Principled BSDF inputs. Helper
  objects (cameras, lights, empties, force fields, speakers) are not rendered.
* ``scene_lights``: light objects in Blender units (W, W/m^2 for the sun).
* ``trace_settings``: sampling, film and colour management from ``scene.render``, the world colour
  or the HDRI from ``scene.world``.
* ``camera_view``: the scene camera with its lens and depth of field (F12).

``RenderJob`` renders an image progressively in short GPU chunks (each well under the Windows GPU
watchdog), so the render window can show it refining and stay responsive; ``render()`` runs a job
to completion for agents and scripts.
"""

import math
import os
import threading
import time

from ..core import log, matslots, models, modifiers
from ..core import busy
from ..core.mathutils import Mat4, Vec3
from ..core.native import core
from ..core.scene import Mesh
from ..materials import compiler
from . import device, textures, volumes
from .engine import REGISTRY, RenderEngine, RenderResult, register

HELPERS = {"CAMERA", "LIGHT", "EMPTY", "FORCE_FIELD", "SPEAKER"}
LIGHT_TYPES = {"Point": 0, "Sun": 1, "Spot": 2, "Area": 3}
VIEW_TRANSFORMS = {"Standard": 0, "AgX": 1}

# The accumulation buffer is shared: whoever path traced last owns it. Anyone else must reset.
_owner = None
_active_job = None
# Held around every use of that buffer (trace, read passes, denoise, display), so a background
# render (Render Animation's worker thread) and the UI thread never interleave inside one.
_device_lock = threading.RLock()


def wait_for_background_render():
    """Let a render running on a worker thread finish its current frame before another render
    takes the shared buffer (an agent's render_preview during Render Animation used to make the
    animation frame fail with "display needs width*height*3 floats")."""
    job = _active_job
    if job is not None and not job.done and job.thread is not None and job.thread.is_alive():
        job.wait()


def _painted_versions():
    """Versions of the images being texture-painted: a dab restarts the accumulation."""
    from ..core import texpaint
    return tuple(img.version for img in texpaint.images())


def srgb_to_linear(c):
    c = min(max(float(c), 0.0), 1.0)
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def available():
    return device.ray_tracing()


def job_running():
    return _active_job is not None


# =============================================================================
# Scene -> renderer
# =============================================================================
def material_values(obj, mat=False):
    """(base colour sRGB, [metallic, roughness, emit r, g, b, alpha]) of a mesh object (or of `mat`,
    one of its slots)."""
    mat = obj.material() if mat is False else mat
    if mat is None:
        return (0.8, 0.8, 0.8), [0.0, 0.5, 0.0, 0.0, 0.0, 1.0]
    em = [c * mat.emission_strength for c in mat.emission]
    color = compiler.preview_color(mat, textures.average_color)
    return tuple(color), [mat.metallic, mat.roughness, *em, float(getattr(mat, "alpha", 1.0))]


_compiled = {}   # id(Material) -> (signature, Material, Compiled)


def _mesh_bounds(mesh):
    if not mesh.verts:
        return None
    lo = [min(v[k] for v in mesh.verts) for k in range(3)]
    hi = [max(v[k] for v in mesh.verts) for k in range(3)]
    return tuple(lo), tuple(h - l for h, l in zip(hi, lo))


def compiled_material(mat, mesh=None):
    """The material's node program (cached until the material changes)."""
    sig = repr(mat.to_dict())
    entry = _compiled.get(id(mat))
    if entry is None or entry[0] != sig or entry[1] is not mat:
        comp = compiler.compile_material(mat, textures.slot, grid_slot=volumes.slot)
        if comp.error:
            log.warn(f"Material {mat.name}: {comp.error}; rendering its flat values")
        entry = (sig, mat, comp)
        _compiled[id(mat)] = entry
    comp = entry[2]
    if comp.uses_generated and mesh is not None:
        # Generated coordinates follow each mesh's bounds: a variant per mesh
        bounds = _mesh_bounds(mesh)
        key = (id(mat), bounds)
        entry = _compiled.get(key)
        if entry is None or entry[0] != sig:
            entry = (sig, mat, compiler.compile_material(mat, textures.slot, bounds, grid_slot=volumes.slot))
            _compiled[key] = entry
        comp = entry[2]
    return comp


def scene_items(scene, materials=None, render=False):
    """Draw items for every visible renderable object (see module docstring). With a list in
    `materials`, mesh objects get compiled node materials appended to it (item field 6 indexes it)."""
    items = []
    index = {}
    for obj in scene.objects:
        if not obj.visible or obj.type in HELPERS or obj.props.get("display") == "BOUNDS":
            continue   # BOUNDS: a fluid domain, only its box is drawn (in the viewport)
        if isinstance(obj.data, Mesh):
            mesh = modifiers.evaluated(obj, scene, render)   # the modifier stack's result
            if not mesh.faces:
                continue
            parts = [(sub, *material_values(obj, mat), mat) for mat, sub in matslots.parts(obj, mesh)]
        elif models.has_model(obj):
            parts = [(p.mesh, *material_values(obj, p.material), p.material) if p.material is not None
                     else (p.mesh, p.color, [p.metallic, p.roughness, *p.emission, 1.0], None)
                     for p in models.display_parts(obj)]
        else:
            continue
        model = list(obj.matrix_world().m)
        for mesh, color, material, mat in parts:
            mat_index = None
            if materials is not None and mat is not None:
                comp = compiled_material(mat, obj.data)
                if comp.program or comp.closure:
                    key = id(comp)
                    if key not in index:
                        index[key] = len(materials)
                        materials.append(comp)
                    mat_index = index[key]
            items.append((device.mesh_key(mesh), model, tuple(color), 0, 0, material, mat_index))
    return items


def scene_materials(scene, render=True):
    """(items, [Compiled]) for a render; frees image textures no material uses any more."""
    mats = []
    items = scene_items(scene, mats, render=render)
    textures.collect([t for m in mats for t in m.textures])
    return items, mats


def light_params(scene):
    """Plain-data lights (hashable for change detection); see ``to_core_lights``."""
    out = []
    for obj in scene.objects:
        if not obj.visible or obj.type != "LIGHT":
            continue
        p = obj.props
        kind = p.get("light_type", "Point")
        M = obj.matrix_world()
        d = M.transform_dir((0, 0, -1)).normalized()
        u, v = M.transform_dir((1, 0, 0)), M.transform_dir((0, 1, 0))
        size = float(p.get("size", 1.0))
        out.append((
            LIGHT_TYPES.get(kind, 0),
            tuple(obj.location), (d.x, d.y, d.z),
            tuple(srgb_to_linear(c) for c in p.get("color", (1.0, 1.0, 1.0))),
            float(p.get("power", 3.0 if kind == "Sun" else 1000.0)),
            float(p.get("radius", 0.1)),
            float(p.get("angle", 0.526)),
            float(p.get("spot_size", 45.0)), float(p.get("spot_blend", 0.15)),
            (u.x, u.y, u.z), (v.x, v.y, v.z),
            size * u.length(), float(p.get("size_y", size)) * v.length(),
        ))
    return out


def to_core_lights(params):
    lights = []
    for (kind, pos, d, color, power, radius, angle, spot, blend, u, v, sx, sy) in params:
        light = core.Light()
        light.type = kind
        light.position = core.Vec3(*pos)
        light.direction = core.Vec3(*d)
        light.color = core.Vec3(*color)
        light.power = power
        light.radius = radius
        light.angle = angle
        light.spot_size = spot
        light.spot_blend = blend
        light.axis_u = core.Vec3(*u)
        light.axis_v = core.Vec3(*v)
        light.size_x = sx
        light.size_y = sy
        lights.append(light)
    return lights


TRACED = ("RAYTRACE", "PATHTRACER")      # engines that run on the GPU ray tracer


def settings_params(scene, preview):
    """Plain-data trace settings (hashable); see ``to_core_settings``. The Ray Tracing engine
    uses its own short settings (rt_*), the experimental Path Tracer the full ones."""
    r, w = scene.render, scene.world
    strength = float(w.strength)
    world = tuple(srgb_to_linear(c) * strength for c in w.color)
    rt = getattr(r, "engine", "") == "RAYTRACE"
    if rt:
        samples = getattr(r, "rt_preview_samples" if preview else "rt_samples", 16 if preview else 64)
        bounces = getattr(r, "rt_max_bounces", 3)
    else:
        samples = getattr(r, "preview_samples" if preview else "samples", 128)
        bounces = getattr(r, "max_bounces", 8)
    return (
        int(samples),
        int(bounces),
        float(getattr(r, "clamp_indirect", 10.0)),
        float(getattr(r, "exposure", 0.0)),
        VIEW_TRANSFORMS.get(getattr(r, "view_transform", "AgX"), 1),
        bool(getattr(r, "film_transparent", False)) and not preview,
        float(getattr(r, "adaptive_threshold", 0.01)) if getattr(r, "use_adaptive", True) else 0.0,
        world, strength, float(getattr(w, "hdri_rotation", 0.0)),
    )


def to_core_settings(params, samples, aperture=0.0, focus=10.0, outline=False):
    (max_samples, bounces, clamp, exposure, view, transparent, threshold, world, strength, rot) = params
    s = core.PathTraceSettings()
    s.samples = samples
    s.max_samples = max(1, max_samples)
    s.max_bounces = bounces
    s.clamp_indirect = clamp
    s.exposure = exposure
    s.view_transform = view
    s.transparent = transparent
    s.adaptive_threshold = threshold
    s.adaptive_min_samples = max(8, min(64, max_samples // 16))
    s.aperture = aperture
    s.focus_distance = focus
    s.world_color = core.Vec3(*world)
    s.env_strength = strength
    s.env_rotation = rot
    s.outline = outline
    return s


# -- HDRI --------------------------------------------------------------------------------------------
_env_loaded = ""


def resolve_hdri(path):
    """Absolute path of a world HDRI (relative paths are relative to the repository / app root)."""
    if not path:
        return ""
    if os.path.isabs(path):
        return path
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    return os.path.join(root, path)


def ensure_environment(scene):
    """Load / clear the HDRI to match ``scene.world.hdri``. True when it changed."""
    global _env_loaded
    want = resolve_hdri(getattr(scene.world, "hdri", "") or "")
    if want == _env_loaded:
        return False
    vp = device.get()
    _env_loaded = want
    if not want:
        vp.clear_environment()
        return True
    try:
        t0 = time.perf_counter()
        vp.load_environment(want)
        log.info(f"HDRI {os.path.basename(want)} loaded in {(time.perf_counter() - t0) * 1000:.0f} ms")
    except (RuntimeError, ValueError, OSError) as exc:
        log.error(f"Could not load HDRI {want}: {exc}")
        vp.clear_environment()
    return True


# -- camera ------------------------------------------------------------------------------------------
def scene_camera(scene):
    cam = getattr(scene, "camera", None)
    if cam is not None and cam in scene.objects:
        return cam
    return next((o for o in scene.objects if o.type == "CAMERA"), None)


def camera_view(cam, width, height):
    """(view, proj, aperture radius m, focus distance m) for a camera object (Blender conventions:
    looks down its local -Z, sensor width fitted to the larger image side)."""
    p = cam.props
    R = Mat4.rotation_euler(*cam.rotation)
    t = cam.location
    m = R.m
    # view = [R^T | -R^T t]
    rt = [m[0], m[4], m[8], m[1], m[5], m[9], m[2], m[6], m[10]]
    view = Mat4([
        rt[0], rt[1], rt[2], -(rt[0] * t.x + rt[1] * t.y + rt[2] * t.z),
        rt[3], rt[4], rt[5], -(rt[3] * t.x + rt[4] * t.y + rt[5] * t.z),
        rt[6], rt[7], rt[8], -(rt[6] * t.x + rt[7] * t.y + rt[8] * t.z),
        0, 0, 0, 1,
    ])
    lens = max(1.0, float(p.get("lens", 50.0)))
    sensor = max(1.0, float(p.get("sensor", 36.0)))
    aspect = width / max(1, height)
    half = math.atan(sensor / 2.0 / lens)      # along the larger side
    fov_y = 2 * (math.atan(math.tan(half) / aspect) if aspect >= 1 else half)
    proj = Mat4.perspective(math.degrees(fov_y), aspect, float(p.get("clip_start", 0.1)),
                            float(p.get("clip_end", 1000.0)))
    aperture = 0.0
    if p.get("dof", False):
        fstop = max(0.1, float(p.get("fstop", 2.8)))
        aperture = (lens / 1000.0) / (2.0 * fstop)
    return view, proj, aperture, float(p.get("focus_distance", 10.0))


# =============================================================================
# Motion blur
# =============================================================================
MOTION_STEPS = 32   # shutter times per render (each gets an equal share of the samples)


def _shutter_order(n):
    """0..n-1 in radical-inverse order, so a render stopped early has still seen the whole shutter."""
    order, seen, k = [], set(), 0
    while len(order) < n:
        x, f, i = 0.0, 0.5, k
        while i:
            x += f * (i & 1)
            i >>= 1
            f *= 0.5
        j = min(n - 1, int(x * n))
        if j not in seen:
            seen.add(j)
            order.append(j)
        k += 1
        if k > 4 * n:   # (never needed for n <= 2^k, kept as a guard)
            order += [j for j in range(n) if j not in seen]
            break
    return order


def _same_matrix(a, b):
    return all(abs(x - y) < 1e-6 for x, y in zip(a, b))


def motion_slices(scene, view, width, height, base_items, samples):
    """[(time, items, lights, view or None)] over the shutter, or None without motion blur (off,
    zero shutter or nothing animated). Objects and lights are evaluated at sub-frames; the camera
    follows when `view` is the scene camera's. The scene is left as it was."""
    from ..core import anim
    r = scene.render
    shutter = float(getattr(r, "motion_blur_shutter", 0.5))
    if not getattr(r, "use_motion_blur", False) or shutter <= 0.0:
        return None
    if not anim.scene_moves(scene):
        return None
    n = max(1, min(MOTION_STEPS, int(samples)))
    cam = scene_camera(scene)
    follow = (cam is not None and anim.is_animated(cam)
              and _same_matrix(view, camera_view(cam, width, height)[0].m))
    frame = scene.frame_current
    snap = anim.snapshot(scene)
    out = []
    try:
        for i in _shutter_order(n):
            t = frame + shutter * ((i + 0.5) / n - 0.5)
            anim.evaluate_scene(scene, t)
            moved = scene_items(scene, render=True)
            if len(moved) == len(base_items):   # same objects visible: keep materials, take matrices
                items = [b[:1] + (m[1],) + b[2:] for b, m in zip(base_items, moved)]
            else:
                items = base_items
            out.append((t, items, to_core_lights(light_params(scene)),
                        list(camera_view(cam, width, height)[0].m) if follow else None))
    finally:
        anim.restore(snap)
        for ev in anim.EVALUATORS:   # simulation caches back to the current frame
            ev.evaluate(scene, frame)
    return out


# =============================================================================
# Progressive render job
# =============================================================================
class RenderJob:
    """A final render, advanced in chunks by ``step()``."""

    BUDGET_MS = 120.0   # per step: responsive UI, far below the Windows 2 s GPU watchdog

    def __init__(self, scene, view, proj, width, height, aperture=0.0, focus=10.0):
        global _active_job
        if not available():
            raise RuntimeError("The path tracer needs a GPU with hardware ray tracing (Vulkan ray queries).")
        self.width, self.height = width, height
        self.view, self.proj = list(view.m), list(proj.m)
        self.items, mats = scene_materials(scene)
        self.materials = [m.core() for m in mats]
        ensure_environment(scene)
        self.lights = to_core_lights(light_params(scene))
        self.params = settings_params(scene, preview=False)
        self.target = self.params[0]
        self.aperture, self.focus = aperture, focus
        self.motion = motion_slices(scene, self.view, width, height, self.items, self.target)
        if self.motion:
            # every shutter time gets its share of samples: no pixel may stop early (adaptive off)
            self.params = self.params[:6] + (0.0,) + self.params[7:]
            n = len(self.motion)
            self.quota = [self.target // n + (1 if i < self.target % n else 0) for i in range(n)]
            self.slice = -1
        self.denoise = bool(getattr(scene.render, "use_denoising", True))
        eng = REGISTRY.get(getattr(scene.render, "engine", ""))
        self.label = eng.label if eng is not None and getattr(eng, "traced", False) else "Ray Tracing"
        self.denoised = False
        self.passes = None      # read back when the job finishes (render.output writes them)
        self.thread = None
        self.error = None
        self.samples = 0
        self.rgba = None
        self.done = False
        self.cancelled = False
        self.chunk = 1
        self.started = time.perf_counter()
        self.elapsed_ms = 0.0
        self._first = True
        wait_for_background_render()
        _active_job = self

    def step(self):
        global _owner
        if self.done:
            return
        t0 = time.perf_counter()
        settings = to_core_settings(self.params, self.chunk, self.aperture, self.focus)
        items, lights, view = self.items, self.lights, self.view
        reset = self._first or _owner is not self
        if self.motion:
            if reset:   # (re)start: the first shutter time, empty accumulation
                self.slice = 0
                self.quota_left = list(self.quota)
            elif self.quota_left[self.slice] <= 0:   # this time is done: rebuild at the next one
                self.slice += 1
                reset = True
                settings.keep_accumulation = True
            _, items, lights, mview = self.motion[self.slice]
            view = mview or view
            settings.samples = min(self.chunk, self.quota_left[self.slice])
            self.quota_left[self.slice] -= settings.samples
        with _device_lock:
            r = device.get().path_trace(self.width, self.height, view, self.proj, items, lights,
                                        settings, reset, self.materials)
            _owner = self
        self._first = False
        ms = (time.perf_counter() - t0) * 1000.0
        if ms > 0:
            self.chunk = max(1, min(256, int(self.chunk * self.BUDGET_MS / ms)))
        self.rgba, self.samples = r["rgba"], r["samples"]
        self.elapsed_ms = (time.perf_counter() - self.started) * 1000.0
        if self.samples >= self.target or r["active_pixels"] == 0:
            self.finish()

    def cancel(self):
        """Stop early (the samples so far are kept, denoised). With a worker thread running, it
        finishes the job; call ``wait()`` to block until then."""
        self.cancelled = True
        if self.thread is None or not self.thread.is_alive():
            self.finish()

    def finish(self):
        with _device_lock:
            self._finish()

    def _finish(self):
        global _active_job
        if not self.done and self.samples > 0 and _owner is self:
            try:
                a = device.get().read_aovs()
            except RuntimeError as exc:
                log.warn(f"Render passes unavailable ({exc})")
                a = None
            if a is not None:
                self.passes = {k: a[k] for k in ("color", "albedo", "normal", "alpha")}
                if self.denoise:
                    from . import denoise
                    rgb = denoise.denoise_aovs(a)
                    if rgb is not None:
                        out = denoise.show(rgb, to_core_settings(self.params, 0, self.aperture, self.focus))
                        if out is not None:
                            self.rgba, self.denoised = out, True
                            self.passes["denoised"] = rgb
        self.done = True
        if _active_job is self:
            _active_job = None

    # -- worker thread -------------------------------------------------------------------------
    def start_thread(self):
        """Render on a background thread (the GPU calls release the GIL); poll ``done`` /
        ``rgba`` / ``progress`` from the UI. Errors end the job and land in ``error``."""
        import threading

        def run():
            try:
                while not self.done:
                    if self.cancelled:
                        self.finish()
                        break
                    self.step()
            except Exception as exc:   # noqa: BLE001 - device errors end the job, the UI reports them
                self.error = exc
                self.cancelled = True
                self.done = True
                global _active_job
                if _active_job is self:
                    _active_job = None

        self.thread = threading.Thread(target=run, name="easy3d-render", daemon=True)
        self.thread.start()
        return self

    def wait(self, timeout=None):
        if self.thread is not None:
            self.thread.join(timeout)
        return self.done

    @property
    def progress(self):
        return min(1.0, self.samples / max(1, self.target))

    def result(self, label=None):
        label = label or self.label
        note = (f"{self.samples} samples" + (", denoised" if self.denoised else "")
                + (" (stopped)" if self.cancelled else ""))
        passes = dict(self.passes, width=self.width, height=self.height) if self.passes else None
        return RenderResult(self.width, self.height, self.rgba, label, self.elapsed_ms, note, passes=passes)


@register
class PathTracerEngine(RenderEngine):
    """Full path tracing: many bounces and samples. Experimental: slow to converge."""
    idname = "PATHTRACER"
    label = "Path Tracing (Experimental)"
    traced = True

    def available(self):
        return available()

    def start(self, scene, view_matrix, proj_matrix, width, height, aperture=0.0, focus=10.0):
        return RenderJob(scene, view_matrix, proj_matrix, width, height, aperture, focus)

    def render(self, scene, view_matrix, proj_matrix, width, height, aperture=0.0, focus=10.0):
        """Blocking render (agents, scripts). Returns None when ray tracing is unavailable."""
        if not available():
            log.error("Path Tracer: no GPU with hardware ray tracing; use the Raster engine")
            return None
        job = self.start(scene, view_matrix, proj_matrix, width, height, aperture, focus)
        try:
            while not job.done:
                busy.tick(f"{job.samples} / {job.target} samples", job.progress)
                job.step()
        finally:
            job.finish()
        return job.result(self.label)


@register
class RayTraceEngine(PathTracerEngine):
    """The default engine: hardware ray tracing with a few bounces (shadows, reflections, one
    or two bounces of light) and few samples, denoised at once, so a clean image comes fast."""
    idname = "RAYTRACE"
    label = "Ray Tracing"


REGISTRY.move_to_end("PATHTRACER")      # engine menu: Raster, Ray Tracing, Path Tracing (Experimental)


class ViewportTracer:
    """Rendered viewport shading: keeps refining while nothing changes, starts over when the view,
    the scene, the lights or the settings change."""

    FRAME_MS = 40.0

    def __init__(self):
        self.sig = None
        self.samples = 0
        self.target = 0
        self.done = False
        self.chunk = 1
        self.rgba = None
        self.clean = None      # denoised linear RGB of the converged image, or False when not denoised

    def frame(self, scene, w, h, view, proj, outline_changed):
        """RGBA bytes for this paint, or the cached image when converged and unchanged."""
        with _device_lock:
            return self._frame(scene, w, h, view, proj, outline_changed)

    def _frame(self, scene, w, h, view, proj, outline_changed):
        global _owner
        if _active_job is not None and not _active_job.done and self.rgba is not None                 and len(self.rgba) == w * h * 4:
            return self.rgba   # a final render owns the accumulation: keep showing the last image
        env_changed = ensure_environment(scene)
        items, mats = scene_materials(scene, render=False)
        materials = [m.core() for m in mats]
        lights = light_params(scene)
        params = settings_params(scene, preview=True)
        sig = (w, h, tuple(view.m), tuple(proj.m), repr(items), tuple(lights), params,
               getattr(scene.world, "hdri", ""), tuple(id(m) for m in mats), _painted_versions())
        reset = sig != self.sig or env_changed or _owner is not self
        if not reset and self.done and not outline_changed and self.rgba is not None:
            return self.rgba
        if reset:
            self.sig, self.chunk, self.done, self.clean = sig, 1, False, None
        if self.done and self.clean:
            out = self._show(params)
            if out is not None:
                self.rgba = out
                return out
        samples = 0 if self.done else self.chunk
        t0 = time.perf_counter()
        with _device_lock:
            r = device.get().path_trace(w, h, list(view.m), list(proj.m), items, to_core_lights(lights),
                                        to_core_settings(params, samples, outline=True), reset, materials)
            _owner = self
        ms = (time.perf_counter() - t0) * 1000.0
        if samples and ms > 0:
            self.chunk = max(1, min(64, int(samples * self.FRAME_MS / ms)))
        self.rgba, self.samples, self.target = r["rgba"], r["samples"], params[0]
        self.done = self.samples >= self.target or (r["active_pixels"] == 0 and self.samples > 0)
        if self.done and self.clean is None:
            self.clean = False
            if getattr(scene.render, "use_denoising_viewport", True):
                from . import denoise
                d = denoise.denoised_rgb(quality=1)
                if d is not None and d[:2] == (w, h):
                    self.clean = d[2]
                    out = self._show(params)
                    if out is not None:
                        self.rgba = out
        return self.rgba

    def _show(self, params):
        from . import denoise
        return denoise.show(self.clean, to_core_settings(params, 0, outline=True))

    def status(self):
        return f"{self.samples}/{self.target} samples" + (
            (" (denoised)" if self.clean else " (done)") if self.done else "")
