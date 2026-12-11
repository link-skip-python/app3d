"""Render output (Phase 4): OpenEXR files, render passes, render.write, the worker thread and
golden images (path tracer tests need a GPU with ray queries and are skipped without one)."""

import os
import struct
import zlib
from array import array

import pytest

from easy3d.core import operators
from easy3d.core.mathutils import Mat4, Vec3
from easy3d.io import exr
from easy3d.render import output, pathtracer
from easy3d.render.engine import RenderResult

GOLDEN = os.path.join(os.path.dirname(__file__), "golden")
rt = pytest.mark.skipif(not pathtracer.available(), reason="no GPU with hardware ray tracing")


# -- EXR ------------------------------------------------------------------------------------------
def test_exr_roundtrip_float_and_half(tmp_path):
    w, h = 37, 21   # odd sizes: a partial last ZIP block
    r = array("f", [(i % 97) / 7.0 for i in range(w * h)])
    a = array("f", [1.0 if i % 3 else 0.0 for i in range(w * h)])
    p = str(tmp_path / "t.exr")
    exr.write(p, w, h, {"R": r, "G": r, "B": r, "A": a, "Albedo.R": a})
    W, H, ch = exr.read(p)
    assert (W, H) == (w, h) and sorted(ch) == ["A", "Albedo.R", "B", "G", "R"]
    assert list(ch["R"]) == list(r)
    exr.write(p, w, h, {"Y": r}, half=True)
    _, _, ch = exr.read(p)
    assert max(abs(x - y) for x, y in zip(ch["Y"], r)) < 0.01


def test_exr_header_is_standard(tmp_path):
    p = str(tmp_path / "h.exr")
    exr.write(p, 2, 2, {"R": [0, 1, 2, 3]})
    data = open(p, "rb").read()
    assert struct.unpack_from("<ii", data) == (20000630, 2)
    for attr in (b"channels\0chlist", b"compression\0compression", b"dataWindow\0box2i",
                 b"displayWindow\0box2i", b"lineOrder\0lineOrder", b"pixelAspectRatio\0float",
                 b"screenWindowCenter\0v2f", b"screenWindowWidth\0float"):
        assert attr in data


def test_zip_predictor_matches_the_reference():
    raw = bytes((i * 37 + (i >> 3)) & 0xFF for i in range(999))
    t = bytearray(raw[0::2] + raw[1::2])
    ref = bytearray(t)
    for i in range(1, len(t)):
        ref[i] = (t[i] - t[i - 1] + 384) & 0xFF
    assert exr._predict(raw) == bytes(ref)
    assert exr._unpredict(bytes(ref)) == raw
    assert zlib.decompress(zlib.compress(bytes(ref))) == bytes(ref)


def test_raster_results_save_as_linear_exr(tmp_path):
    rgba = bytes([255, 128, 0, 255] * 4)
    res = RenderResult(2, 2, rgba, "Raster", 1.0)
    p = output.save(res, str(tmp_path / "r.exr"))
    _, _, ch = exr.read(p)
    assert ch["R"][0] == pytest.approx(1.0) and ch["G"][0] == pytest.approx(0.2158, abs=1e-3)
    assert ch["B"][0] == 0.0 and ch["A"][0] == 1.0
    png = output.save(res, str(tmp_path / "sub" / "r.png"))
    assert os.path.getsize(png) > 0


def test_output_paths(tmp_path):
    blend = str(tmp_path / "shots" / "a.usda")
    assert output.resolve_path("//render/", blend, "render", "OpenEXR") == \
        os.path.join(str(tmp_path), "shots", "render", "render.exr")
    assert output.resolve_path(str(tmp_path / "x.png")) == str(tmp_path / "x.png")
    assert output.format_for("a.EXR") == "OpenEXR" and output.format_for("a.jpeg") == "JPEG"


# -- path tracer ----------------------------------------------------------------------------------
def _scene(ctx):
    for o in list(ctx.scene.objects):
        if o.type in ("MESH", "LIGHT"):
            ctx.scene.unlink(o)
    operators.call("object.add", kind="PLANE")
    ctx.scene.active.scale = Vec3(4, 4, 1)
    operators.call("object.add", kind="UV_SPHERE", location=[0, 0, 1])
    operators.call("object.add", kind="LIGHT_AREA", location=[1, -1, 3])
    ctx.scene.world.color = (0.05, 0.05, 0.05)
    r = ctx.scene.render
    r.view_transform, r.exposure, r.use_adaptive = "Standard", -2.0, False


@rt
def test_render_write_exr_with_passes(ctx, tmp_path):
    _scene(ctx)
    ctx.scene.render.film_transparent = True
    out = operators.call("render.write", filepath=str(tmp_path / "shot.exr"), samples=4, width=48, height=32,
                         raise_errors=True)
    assert out["filepath"].endswith("shot.exr") and out["width"] == 48
    w, h, ch = exr.read(out["filepath"])
    assert (w, h) == (48, 32)
    names = set(ch)
    assert {"R", "G", "B", "A", "Albedo.R", "Normal.X", "Normal.Z"} <= names
    if "denoised" in out["info"]:
        assert "Noisy.R" in names
    assert min(ch["A"]) == 0.0 and max(ch["A"]) == 1.0          # transparent film: sky has no alpha
    assert max(ch["Normal.Z"]) > 0.9                            # the floor faces up
    with pytest.raises(ValueError):
        operators.call("render.write", filepath=out["filepath"], samples=1, width=8, height=8, raise_errors=True)
    operators.call("render.write", filepath=out["filepath"], samples=1, width=8, height=8, overwrite=True,
                   raise_errors=True)


@rt
def test_render_job_runs_on_a_worker_thread(ctx):
    _scene(ctx)
    ctx.scene.render.samples = 64
    view = Mat4.look_at(Vec3(0, -4, 2), Vec3(0, 0, 0.5), Vec3(0, 0, 1))
    proj = Mat4.perspective(40, 1.0, 0.1, 100)
    job = pathtracer.PathTracerEngine().start(ctx.scene, view, proj, 64, 64)
    job.start_thread()
    assert job.wait(120) and job.error is None
    assert job.samples == 64 and job.passes and job.rgba is not None
    res = job.result()
    assert res.passes["width"] == 64 and len(res.passes["albedo"]) == 64 * 64 * 12

    job = pathtracer.PathTracerEngine().start(ctx.scene, view, proj, 64, 64)
    ctx.scene.render.samples = 100000
    job.target = 100000
    job.start_thread()
    job.cancel()
    assert job.wait(60) and job.cancelled and job.samples < 100000


# -- golden images --------------------------------------------------------------------------------
def _golden_scenes():
    def materials(ctx):
        _scene(ctx)
        sphere = next(o for o in ctx.scene.objects if o.type == "MESH" and o.location.z > 0.5)
        ctx.scene.active = sphere
        operators.call("material.set_surface", transmission=1.0, roughness=0.05, ior=1.45)
        operators.call("object.add", kind="CUBE", location=[1.6, 0.6, 0.5])
        operators.call("material.set_surface", subsurface_weight=1.0, base_color=[0.9, 0.6, 0.5])
        operators.call("object.add", kind="UV_SPHERE", location=[-1.6, 0.4, 0.7])
        operators.call("material.set_surface", metallic=1.0, roughness=0.25, base_color=[0.9, 0.7, 0.3])

    def checker(ctx):
        _scene(ctx)
        floor = next(o for o in ctx.scene.objects if o.type == "MESH")
        ctx.scene.active = floor
        nid = operators.call("material.node_add", node="checker_texture",
                             values={"Scale": 6.0, "Color1": [0.8, 0.8, 0.8], "Color2": [0.1, 0.2, 0.6]})
        bsdf = next(n for n in floor.material().node_tree.nodes if n.type.idname == "principled_bsdf")
        operators.call("material.node_link", from_node=nid, from_socket="Color", to_node=bsdf.id,
                       to_socket="Base Color")

    return {"spheres": _scene, "materials": materials, "checker": checker}


def _png_pixels(path):
    from PySide6.QtGui import QImage
    img = QImage(path).convertToFormat(QImage.Format.Format_RGBA8888)
    return img.width(), img.height(), bytes(img.constBits())[:img.width() * img.height() * 4]


@rt
@pytest.mark.parametrize("name", ["spheres", "materials", "checker"])
def test_golden_images(ctx, name, tmp_path):
    """Renders against tests/golden/*.png. Set EASY3D_UPDATE_GOLDEN=1 to rewrite them after an
    intended change (then look at the new images before committing them)."""
    _golden_scenes()[name](ctx)
    ctx.scene.render.engine = "PATHTRACER"      # the golden images are path traced
    ctx.scene.render.samples = 256
    ctx.scene.render.use_denoising = False
    view = Mat4.look_at(Vec3(0, -5, 2.5), Vec3(0, 0, 0.6), Vec3(0, 0, 1))
    proj = Mat4.perspective(40, 4 / 3, 0.1, 100)
    res = pathtracer.PathTracerEngine().render(ctx.scene, view, proj, 96, 72)
    path = os.path.join(GOLDEN, f"{name}.png")
    if os.environ.get("EASY3D_UPDATE_GOLDEN") or not os.path.exists(path):
        os.makedirs(GOLDEN, exist_ok=True)
        output.save(res, path)
        pytest.skip(f"wrote golden image {path}")
    w, h, ref = _png_pixels(path)
    assert (w, h) == (96, 72)
    diffs = [abs(a - b) for i, (a, b) in enumerate(zip(res.rgba, ref)) if i % 4 != 3]
    mean = sum(diffs) / len(diffs)
    far = sum(1 for d in diffs if d > 24) / len(diffs)
    if mean > 2.0 or far > 0.01:
        output.save(res, str(tmp_path / f"{name}_actual.png"))
    assert mean <= 2.0, f"mean difference {mean:.2f} levels (actual image in {tmp_path})"
    assert far <= 0.01, f"{far:.1%} of values differ by more than 24 levels"
