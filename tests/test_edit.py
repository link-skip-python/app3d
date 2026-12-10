"""Film editing (core/edit.py): camera markers cut between shots; titles, fades and images go over
the rendered picture."""

import pytest

from easy3d.core import edit, operators
from easy3d.core.undo import stack


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=72):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end = 1, end
    ctx.scene.markers, ctx.scene.strips = [], []
    call("scene.frame_set", frame=1)


def _px(rgba, w, x, y):
    i = 4 * (y * w + x)
    return tuple(rgba[i:i + 3])


def test_camera_markers_cut_between_shots(ctx):
    _scene(ctx)
    call("object.add", kind="CAMERA", name="Wide", location=[0, -10, 3])
    call("object.add", kind="CAMERA", name="Close", location=[0, -2, 1.5])
    call("marker.add", frame=1, camera="Wide")
    out = call("marker.add", frame=30, camera="Close")
    assert out["shots"] == [("Wide", 1, 29), ("Close", 30, 72)]
    call("marker.add", frame=50, name="Beat")                       # a plain marker: no cut
    for f, cam in ((10, "Wide"), (30, "Close"), (60, "Close")):
        call("scene.frame_set", frame=f)
        assert ctx.scene.camera.name == cam
    stack.checkpoint("markers")
    call("marker.remove", frame=30)
    call("scene.frame_set", frame=40)
    assert ctx.scene.camera.name == "Wide"
    operators.call("ed.undo")
    assert [m["frame"] for m in ctx.scene.markers] == [1.0, 30.0, 50.0]
    with pytest.raises(ValueError):
        call("marker.add", frame=5, camera="Nope")


def test_title_and_fades_over_the_picture(ctx):
    _scene(ctx, 48)
    w, h = 160, 90
    grey = bytes([100, 100, 100, 255]) * (w * h)
    call("edit.title", text="EASY3D", frame_start=10, frame_end=30, fade_in=4, fade_out=4, size=0.3)
    call("edit.fade", mode="IN")                                    # frames 1..25 from black
    call("edit.fade", mode="OUT", color=[1, 1, 1])                  # last second to white
    assert edit.composite(ctx.scene, 0, grey, w, h) is grey         # nothing on frame 0
    start = edit.composite(ctx.scene, 1, grey, w, h)
    assert _px(start, w, 5, 5) == (0, 0, 0)                         # black at the very start
    mid = edit.composite(ctx.scene, 20, grey, w, h)
    corner = _px(mid, w, 2, 2)
    assert 15 < corner[0] < 100                                     # fading in
    changed = sum(1 for y in range(h // 3, 2 * h // 3) for x in range(w)
                  if _px(mid, w, x, y)[0] > 150)
    assert changed > 50                                             # white letters in the middle
    end = edit.composite(ctx.scene, 48, grey, w, h)
    assert _px(end, w, 5, 5) == (255, 255, 255)
    strips = call("edit.strips")["strips"]
    assert [s["type"] for s in strips] == ["TITLE", "FADE", "FADE"]
    call("edit.strip_remove", index=0)
    assert len(ctx.scene.strips) == 2
    call("edit.strip_remove", all=True)
    assert edit.composite(ctx.scene, 1, grey, w, h) is grey


def test_rendered_video_carries_the_fade(ctx, tmp_path):
    from PySide6.QtGui import QImage
    from easy3d.render import video
    _scene(ctx, 4)
    ctx.scene.render.engine = "RASTER"
    call("object.add", kind="CUBE")
    call("edit.fade", mode="IN", frame_start=1, frame_end=3)
    try:
        call("render.video", filepath=str(tmp_path / "fade.avi"), width=48, height=32, sound=False)
    except RuntimeError as exc:
        pytest.skip(str(exc))
    first = QImage.fromData(video.read_avi(str(tmp_path / "fade.avi"))["jpeg"])
    assert max(first.pixelColor(x, y).value() for x in range(0, 48, 4) for y in range(0, 32, 4)) < 12
