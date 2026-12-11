"""Path tracer glue (Phase 4): scene -> lights / items / settings, the scene camera, and (on a GPU
with ray queries) real renders through the engine and the progressive job."""

import math

import pytest

from easy3d.core import operators
from easy3d.core.mathutils import Vec3
from easy3d.render import device, pathtracer


@pytest.fixture(autouse=True)
def _path_tracing(ctx):
    """These tests check the full path tracer (many bounces), not the default Ray Tracing engine."""
    ctx.scene.render.engine = "PATHTRACER"


def _add(kind):
    operators.call("object.add", kind=kind)


def test_lights_follow_blender_conventions(ctx):
    for o in list(ctx.scene.objects):
        if o.type == "LIGHT":
            ctx.scene.unlink(o)
    _add("LIGHT_SUN")
    sun = ctx.scene.active
    sun.rotation = Vec3(0, 0, 0)            # points straight down its local -Z
    _add("LIGHT_AREA")
    area = ctx.scene.active
    area.scale = Vec3(2, 3, 1)
    area.props.update(size=1.5, size_y=1.5)
    _add("LIGHT_SPOT")
    params = pathtracer.light_params(ctx.scene)
    assert [p[0] for p in params] == [1, 3, 2]
    kind, pos, d, color, power, *_ = params[0]
    assert d == pytest.approx((0, 0, -1))
    assert power == 3.0 and color == pytest.approx((1, 1, 1))
    sx, sy = params[1][11], params[1][12]
    assert (sx, sy) == pytest.approx((3.0, 4.5))   # size x object scale
    assert params[2][7] == 45.0 and params[2][8] == 0.15
    sun.visible = False
    assert [p[0] for p in pathtracer.light_params(ctx.scene)] == [3, 2]


def test_settings_world_and_samples(ctx):
    r, w = ctx.scene.render, ctx.scene.world
    r.samples, r.preview_samples = 77, 33
    w.color, w.strength = (1.0, 0.5, 0.0), 2.0
    final = pathtracer.settings_params(ctx.scene, preview=False)
    preview = pathtracer.settings_params(ctx.scene, preview=True)
    assert final[0] == 77 and preview[0] == 33
    assert final[7] == pytest.approx((2.0, 2.0 * pathtracer.srgb_to_linear(0.5), 0.0))
    r.film_transparent = True
    assert pathtracer.settings_params(ctx.scene, preview=False)[5] is True
    assert pathtracer.settings_params(ctx.scene, preview=True)[5] is False   # viewport never transparent
    r.use_adaptive = False
    assert pathtracer.settings_params(ctx.scene, preview=False)[6] == 0.0


def test_camera_view_and_depth_of_field(ctx):
    _add("CAMERA")
    cam = ctx.scene.active
    cam.location, cam.rotation = Vec3(0, -10, 0), Vec3(90, 0, 0)   # looks along +Y
    assert pathtracer.scene_camera(ctx.scene) is cam
    V, P, aperture, focus = pathtracer.camera_view(cam, 1920, 1080)
    # the origin is straight ahead, 10 m in front: view space (0, 0, -10)
    x, y, z, _ = V.transform((0, 0, 0))
    assert (x, y, z) == pytest.approx((0, 0, -10), abs=1e-9)
    # horizontal field of view from a 36 mm sensor and 50 mm lens
    half_x = math.atan(18 / 50)
    assert P.m[0] == pytest.approx(1 / math.tan(half_x))
    assert aperture == 0.0
    cam.props.update(dof=True, fstop=2.0, focus_distance=4.0)
    _, _, aperture, focus = pathtracer.camera_view(cam, 1920, 1080)
    assert aperture == pytest.approx(0.05 / 4) and focus == 4.0


def test_helpers_are_not_rendered(ctx):
    if device.get() is None:
        pytest.skip("no Vulkan device")
    _add("CAMERA")
    _add("LIGHT_POINT")
    _add("EMPTY")
    meshes = [o for o in ctx.scene.objects if o.visible and o.type == "MESH" and o.data.faces]
    assert len(pathtracer.scene_items(ctx.scene)) == len(meshes)


rt = pytest.mark.skipif(not pathtracer.available(), reason="no GPU with hardware ray tracing")


@rt
def test_engine_renders_progressively(ctx):
    _add("LIGHT_SUN")
    _add("UV_SPHERE")
    ctx.scene.active.location = Vec3(0, 0, 1)
    ctx.scene.render.samples = 16
    eng = pathtracer.PathTracerEngine()
    _add("CAMERA")
    cam = ctx.scene.active
    cam.location, cam.rotation = Vec3(7.36, -6.93, 4.96), Vec3(63.6, 0, 46.7)
    V, P, a, f = pathtracer.camera_view(cam, 96, 64)
    job = eng.start(ctx.scene, V, P, 96, 64, a, f)
    assert pathtracer.job_running()
    while not job.done:
        job.step()
    assert not pathtracer.job_running()
    assert job.samples <= 16 and len(job.rgba) == 96 * 64 * 4
    res = eng.render(ctx.scene, V, P, 96, 64)
    assert res.width == 96 and not res.placeholder
    px = set(res.rgba[i:i + 3] for i in range(0, len(res.rgba), 4 * 97))
    assert len(px) > 5            # an image, not a flat colour


@rt
def test_hdri_load_and_clear(ctx, tmp_path):
    # 4 x 2 RGBE file, flat scanlines
    hdr = tmp_path / "sky.hdr"
    hdr.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 2 +X 4\n" + bytes([128, 128, 128, 129]) * 8)
    ctx.scene.world.hdri = str(hdr)
    assert pathtracer.ensure_environment(ctx.scene)
    assert device.get().has_environment
    assert not pathtracer.ensure_environment(ctx.scene)    # unchanged: no reload
    ctx.scene.world.hdri = str(tmp_path / "missing.hdr")
    pathtracer.ensure_environment(ctx.scene)                # logs, falls back to the colour
    assert not device.get().has_environment
    ctx.scene.world.hdri = ""
    pathtracer.ensure_environment(ctx.scene)
    assert not device.get().has_environment


def test_ray_tracing_is_the_default_and_path_tracing_is_experimental():
    from easy3d.core.scene import Scene
    from easy3d.render import REGISTRY, get_engine

    s = Scene()
    assert s.render.engine == "RAYTRACE"
    assert list(REGISTRY)[-2:] == ["RAYTRACE", "PATHTRACER"]
    assert get_engine("RAYTRACE").label == "Ray Tracing"
    assert "Experimental" in get_engine("PATHTRACER").label
    rt_final, rt_preview = pathtracer.settings_params(s, False), pathtracer.settings_params(s, True)
    assert (rt_final[0], rt_final[1], rt_preview[0]) == (64, 3, 16)       # short and denoised
    s.render.engine = "PATHTRACER"
    pt_final = pathtracer.settings_params(s, False)
    assert (pt_final[0], pt_final[1]) == (s.render.samples, s.render.max_bounces)


def test_render_settings_switches_engine(ctx):
    out = operators.call("render.settings", raise_errors=True, engine="PATHTRACER", rt_samples=32)
    assert out["engine"] == "PATHTRACER" and ctx.scene.render.rt_samples == 32
    operators.call("render.settings", raise_errors=True, engine="RAYTRACE")
    assert ctx.scene.render.engine == "RAYTRACE"


@rt
def test_ray_tracing_engine_renders_a_denoised_image_fast(ctx):
    import time

    ctx.scene.render.engine = "RAYTRACE"
    _add("LIGHT_SUN")
    _add("UV_SPHERE")
    ctx.scene.active.location = Vec3(0, 0, 1)
    _add("CAMERA")
    cam = ctx.scene.active
    cam.location, cam.rotation = Vec3(7.36, -6.93, 4.96), Vec3(63.6, 0, 46.7)
    V, P, a, f = pathtracer.camera_view(cam, 160, 90)
    eng = pathtracer.RayTraceEngine()
    t0 = time.perf_counter()
    res = eng.render(ctx.scene, V, P, 160, 90, a, f)
    assert time.perf_counter() - t0 < 20
    assert res.engine == "Ray Tracing" and res.width == 160
    from easy3d.render import denoise
    if denoise.available():
        assert "denoised" in res.message


def test_old_files_with_the_old_default_open_with_ray_tracing():
    from easy3d.core.files import _fresh_scene

    old = _fresh_scene({"render": {"engine": "PATHTRACER", "samples": 128}})        # before rt_* existed
    assert old.render.engine == "RAYTRACE"
    chosen = _fresh_scene({"render": {"engine": "PATHTRACER", "rt_samples": 64}})   # picked on purpose
    assert chosen.render.engine == "PATHTRACER"
    raster = _fresh_scene({"render": {"engine": "RASTER"}})
    assert raster.render.engine == "RASTER"


@rt
def test_a_render_during_a_background_render_does_not_break_it(ctx):
    """Render Animation renders on a worker thread; an agent's render_preview at another size
    used to take the shared buffer mid-frame ("display needs width*height*3 floats")."""
    ctx.scene.render.engine = "RAYTRACE"
    _add("LIGHT_SUN")
    _add("UV_SPHERE")
    _add("CAMERA")
    cam = ctx.scene.active
    cam.location, cam.rotation = Vec3(7.36, -6.93, 4.96), Vec3(63.6, 0, 46.7)
    ctx.scene.render.rt_samples = 256
    V, P, a, f = pathtracer.camera_view(cam, 200, 120)
    eng = pathtracer.RayTraceEngine()
    bg = eng.start(ctx.scene, V, P, 200, 120, a, f)
    bg.start_thread()
    V2, P2, a2, f2 = pathtracer.camera_view(cam, 96, 64)
    ctx.scene.render.rt_samples = 8
    fg = eng.render(ctx.scene, V2, P2, 96, 64, a2, f2)         # waits for the background frame
    assert bg.done and bg.error is None and len(bg.rgba) == 200 * 120 * 4
    assert fg.width == 96 and len(fg.rgba) == 96 * 64 * 4
