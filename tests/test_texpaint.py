"""Texture Paint: new image, strokes through UVs, soften, fill, sample, undo and the PNG on disk."""

import os

import pytest

from easy3d.core import operators, sculpt, texpaint, uvs

pytestmark = pytest.mark.skipif(not sculpt.available(), reason="native core missing")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def plane(ctx, tmp_path):
    texpaint.forget()
    obj = call("object.add", kind="PLANE")
    out = call("paint.texture_new", object=obj.name, filepath=str(tmp_path / "paint.png"), size=128)
    assert out["size"] == [128, 128] and os.path.isfile(out["image"])
    yield obj
    texpaint.forget()


def _pixel_at(obj, img, x, y):
    hit = call("paint.texture_sample", object=obj.name, point=[x, y, obj.location.z])
    return hit["color"]


def test_new_texture_links_base_color_and_has_uvs(plane):
    mat = plane.material()
    node = texpaint._base_color_image(mat)
    assert node is not None and node.values["image"].endswith("paint.png")
    assert uvs.valid(plane.data)
    img = texpaint.target(None, plane)
    assert (img.width, img.height) == (128, 128)
    assert img.pixel(5, 5) == (255, 255, 255, 255)


def test_stroke_paints_under_the_brush_only(plane, tmp_path):
    img = texpaint.target(None, plane)
    z = plane.location.z
    out = call("paint.texture_stroke", object=plane.name, points=[[0.3, 0.3, z]], radius=0.2, color=[1, 0, 0])
    assert out["texels_painted"] > 20
    assert _pixel_at(plane, img, 0.3, 0.3)[:3] == pytest.approx((1, 0, 0), abs=0.02)
    assert _pixel_at(plane, img, -0.6, -0.6)[:3] == pytest.approx((1, 1, 1))
    # the PNG on disk has the paint
    from PySide6.QtGui import QImage
    q = QImage(img.path)
    assert not q.isNull()
    assert q.width() == 128


def test_blend_invert_soften_and_fill(plane):
    img = texpaint.target(None, plane)
    z = plane.location.z
    call("paint.texture_stroke", object=plane.name, points=[[0, 0, z]], radius=0.3, color=[0.5, 0.5, 0.5])
    call("paint.texture_stroke", object=plane.name, points=[[0, 0, z]], radius=0.3, color=[0.5, 0.5, 0.5],
         blend="MULTIPLY")
    assert _pixel_at(plane, img, 0, 0)[0] == pytest.approx(0.25, abs=0.02)
    call("paint.texture_stroke", object=plane.name, points=[[0, 0, z]], radius=0.3, color=[1, 1, 1], invert=True)
    assert _pixel_at(plane, img, 0, 0)[:3] == pytest.approx((0, 0, 0), abs=0.01)
    # soften blurs a checkerboard under the brush, and only there
    img.pixels[:] = b"".join(bytes((255, 255, 255, 255)) if (x + y) % 2 else bytes((0, 0, 0, 255))
                             for y in range(img.height) for x in range(img.width))
    img.changed()
    call("paint.texture_stroke", object=plane.name, points=[[0, 0, z]], radius=0.3, brush="SOFTEN")
    mid = img.width // 2
    assert 40 < img.pixel(mid, mid)[0] < 215
    assert img.pixel(2, 2)[0] in (0, 255)
    call("paint.texture_fill", object=plane.name, color=[0, 0, 1])
    assert img.pixel(3, 3) == (0, 0, 255, 255)


def test_undo_restores_pixels(plane):
    img = texpaint.target(None, plane)
    z = plane.location.z
    call("paint.texture_stroke", object=plane.name, points=[[0, 0, z]], radius=0.3, color=[0, 1, 0])
    assert _pixel_at(plane, img, 0, 0)[:3] == pytest.approx((0, 1, 0), abs=0.02)
    call("ed.undo")
    assert _pixel_at(plane, img, 0, 0)[:3] == pytest.approx((1, 1, 1))
    call("ed.redo")
    assert _pixel_at(plane, img, 0, 0)[:3] == pytest.approx((0, 1, 0), abs=0.02)


def test_stroke_without_texture_makes_one(ctx, tmp_path, monkeypatch):
    texpaint.forget()
    monkeypatch.setattr(texpaint, "_default_path", lambda c, o: str(tmp_path / f"{o.name}.png"))
    obj = call("object.add", kind="CUBE")
    out = call("paint.texture_stroke", object=obj.name, points=[[0, 0, obj.location.z + 1]], radius=0.4,
               color=[1, 0, 1])
    assert out["texels_painted"] > 0 and os.path.isfile(out["image"])
    texpaint.forget()


def test_errors(ctx):
    texpaint.forget()
    obj = call("object.add", kind="PLANE")
    with pytest.raises(ValueError):
        texpaint.target(ctx, obj)
    with pytest.raises(ValueError):
        call("paint.texture_stroke", object=obj.name, points=[[0, 0, 0]], brush="SMUDGE")
