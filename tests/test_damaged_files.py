"""Damaged files and runaway numbers give plain errors, never internal ones (the crash audit)."""

import json
import os

import pytest

from easy3d.core import files, operators
from easy3d.core import ops_builtin  # noqa: F401  (registers the operators)
from easy3d.core.context import ctx
from easy3d.core.params import ParamsError
from easy3d.core.scene import Mesh
from easy3d.core.startup import load_startup_scene
from easy3d.io.meshutil import sanitize


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def scene(tmp_path):
    load_startup_scene(ctx)
    call("object.add", kind="CUBE", name="Box", location=[0, 0, 1])
    return tmp_path


def test_an_empty_file_says_so(scene):
    for ext in (".usdc", ".usda"):
        p = scene / ("empty" + ext)
        p.write_bytes(b"")
        with pytest.raises(ValueError, match="empty"):
            files.open_file(ctx, str(p), remember=False)
    p = scene / "empty.glb"
    p.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        files.import_file(ctx, str(p))


@pytest.mark.parametrize("ext,kind", [(".glb", "gltf"), (".usdc", "usd"), (".usda", "usd")])
def test_cut_off_files_are_called_damaged(scene, ext, kind):
    good = scene / ("good" + ext)
    files.export_file(ctx, str(good), kind)
    data = good.read_bytes()
    bad = scene / ("bad" + ext)
    bad.write_bytes(data[: len(data) * 3 // 10])
    with pytest.raises(ValueError):
        files.import_file(ctx, str(bad))


def test_gltf_with_missing_parts_is_called_damaged(scene):
    good = scene / "good.gltf"
    files.export_file(ctx, str(good), "gltf")
    doc = json.loads(good.read_text())
    for acc in doc.get("accessors", []):
        acc.pop("componentType", None)
    bad = scene / "good_bad.gltf"
    bad.write_text(json.dumps(doc))
    for f in os.listdir(scene):
        if f.endswith(".bin"):
            (scene / f.replace("good", "good_bad")).write_bytes((scene / f).read_bytes())
    with pytest.raises(ValueError, match="damaged"):
        files.import_file(ctx, str(bad))


def test_sanitize_drops_faces_that_point_nowhere():
    m = Mesh([(0, 0, 0), (1, 0, 0), (0, 1, 0), (float("nan"), 0, 0)], [(0, 1, 2), (0, 1, 9), (0, 0, 1), (1, 2)])
    m.uvs = [((0, 0), (1, 0), (0, 1))] * 4
    m.vertex_colors = [(1, 1, 1, 1)] * 3          # wrong length
    assert sanitize(m) == 3
    assert m.faces == [(0, 1, 2)] and len(m.uvs) == 1
    assert m.vertex_colors is None and m.verts[3].x == 0.0


def test_a_gun_cannot_have_a_billion_rounds(scene):
    call("object.add", kind="GUN", name="P")
    with pytest.raises(ParamsError):
        operators.check_args(operators.get("ballistics.add"), {"rounds": 10 ** 9})
    from easy3d.sim import ballistics
    assert ballistics.MAX_ROUNDS <= 1000


def test_an_orbit_cannot_turn_forever(scene):
    call("object.add", kind="CAMERA", name="Cam", location=[0, -5, 2])
    with pytest.raises(ValueError, match="at most"):
        call("camera.orbit", object="Cam", degrees=1e9)
    assert call("camera.orbit", object="Cam", degrees=720)["keys"] > 2
