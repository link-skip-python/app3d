import glob
import json
import math
import os
import random

import pytest

from easy3d.core import files, operators
from easy3d.core.mathutils import Mat4, Vec3
from easy3d.core.undo import stack
from easy3d.io import gltf_io, meshutil, obj_io, usd_io

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def world_points(obj):
    m = obj.matrix_world()
    return sorted(tuple(round(c, 4) for c in m.transform3(v)) for v in obj.data.verts)


def close(a, b, tol=1e-4):
    return all(abs(x - y) <= tol for x, y in zip(a, b))


# -- helpers -----------------------------------------------------------------------------------

def test_decompose_roundtrip():
    rnd = random.Random(4)
    for _ in range(200):
        loc = Vec3(*(rnd.uniform(-5, 5) for _ in range(3)))
        rot = Vec3(rnd.uniform(-179, 179), rnd.uniform(-89, 89), rnd.uniform(-179, 179))
        scl = Vec3(*(rnd.uniform(0.2, 3) for _ in range(3)))
        l2, r2, s2 = meshutil.decompose(Mat4.compose(loc, rot, scl))
        assert close(Mat4.compose(l2, r2, s2).m, Mat4.compose(loc, rot, scl).m, 1e-6)


def test_triangulate_concave():
    l_shape = [(0, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0), (1, 2, 0), (0, 2, 0)]
    tris = meshutil.triangulate_face(l_shape)
    area = sum(abs(meshutil.newell([l_shape[i] for i in t])[2]) / 2 for t in tris)
    assert len(tris) == 4 and math.isclose(area, 3.0)


def test_corner_normals_flat_and_smooth():
    verts = [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0), (1, 0, 1), (1, 1, 1)]
    faces = [(0, 1, 2, 3), (1, 2, 5, 4)]          # 90 degree fold: +Z face and +X face
    flat = meshutil.corner_normals(verts, faces, 30)
    assert all(close(n, (0, 0, 1)) for n in flat[0])
    smooth = meshutil.corner_normals(verts, faces, 180)
    shared = smooth[0][1]                          # vertex 1 is on both faces
    assert close(shared, (math.sqrt(0.5), 0, math.sqrt(0.5)))


# -- native USD ---------------------------------------------------------------------------------

def _rich_scene():
    cube = call("object.add", kind="CUBE", name="Box", location=[1, 2, 0.5])
    call("object.transform_set", rotation=[10, 20, 30], scale=[1, 2, 3])
    call("material.set", base_color=[0.9, 0.1, 0.2], metallic=1.0, roughness=0.3)
    cube.data.smooth_angle = 45.0
    call("object.add", kind="CAMERA", location=[0, -10, 3])
    call("object.add", kind="LIGHT_SPOT")
    gun = call("object.add", kind="GUN", name="Pistol 1")
    call("sim.set", object=gun.name, sim="ballistics", settings={"muzzle_velocity": 321})
    gun.props["tint"] = (0.1, 0.2, 0.3)
    call("object.hide")
    call("scene.frame_range_set", start=5, end=99, fps=30)
    return cube, gun


@pytest.mark.parametrize("ext", [".usda", ".usdc"])
def test_native_roundtrip(ctx, tmp_path, ext):
    cube, gun = _rich_scene()
    before = {o.name: (o.type, world_points(o) if o.type == "MESH" else None, tuple(o.location),
                       tuple(o.rotation), tuple(o.scale), o.visible, dict(o.props)) for o in ctx.scene.objects}
    path = str(tmp_path / f"scene{ext}")
    call("wm.save_as", filepath=path)
    assert not stack.dirty
    call("wm.open", filepath=path)
    after = {o.name: (o.type, world_points(o) if o.type == "MESH" else None, tuple(o.location),
                      tuple(o.rotation), tuple(o.scale), o.visible, dict(o.props)) for o in ctx.scene.objects}
    assert list(after) == list(before)
    for name in before:
        b, a = before[name], after[name]
        assert a[0] == b[0] and a[1] == b[1] and a[5] == b[5] and a[6] == b[6], name
        for x, y in zip(a[2:5], b[2:5]):
            assert close(x, y, 1e-5), name
    s = ctx.scene
    assert (s.frame_start, s.frame_end, s.fps) == (5, 99, 30)
    box = next(o for o in s.objects if o.name == "Box")
    assert box.data.smooth_angle == 45.0
    m = box.material()
    assert close(m.base_color, (0.9, 0.1, 0.2)) and m.metallic == 1.0 and m.roughness == 0.3
    pistol = next(o for o in s.objects if o.name == "Pistol 1")
    assert pistol.simulations["ballistics"].settings["muzzle_velocity"] == 321
    assert pistol.props["tint"] == (0.1, 0.2, 0.3)          # tuples survive
    assert ctx.filepath == path and not stack.dirty and stack.index == 0


def test_native_file_is_plain_usd(ctx, tmp_path):
    from pxr import Usd, UsdGeom, UsdShade
    _rich_scene()
    path = str(tmp_path / "scene.usda")
    files.save_file(ctx, path)
    stage = Usd.Stage.Open(path)
    assert UsdGeom.GetStageUpAxis(stage) == "Z"
    box = stage.GetPrimAtPath("/World/Box")
    assert box.IsA(UsdGeom.Mesh)
    assert stage.GetPrimAtPath("/World/Camera").IsA(UsdGeom.Camera)
    mat = UsdShade.MaterialBindingAPI(box).ComputeBoundMaterial()[0]
    assert mat and mat.ComputeSurfaceSource()[0].GetIdAttr().Get() == "UsdPreviewSurface"


def test_save_is_atomic(ctx, tmp_path, monkeypatch):
    path = str(tmp_path / "keep.usdc")
    files.save_file(ctx, path)
    good = open(path, "rb").read()
    from pxr import Sdf
    monkeypatch.setattr(Sdf.Layer, "Export", lambda *a, **k: False)
    with pytest.raises(ValueError):
        files.save_file(ctx, path)
    assert open(path, "rb").read() == good


def test_foreign_yup_usd(ctx, tmp_path):
    from pxr import Gf, Usd, UsdGeom
    path = str(tmp_path / "yup.usda")
    stage = Usd.Stage.CreateNew(path)
    UsdGeom.SetStageUpAxis(stage, "Y")
    UsdGeom.SetStageMetersPerUnit(stage, 0.01)          # centimetres
    xf = UsdGeom.Xform.Define(stage, "/Root")
    xf.AddTranslateOp().Set(Gf.Vec3d(0, 100, 0))       # 1 m up (Y)
    tri = UsdGeom.Mesh.Define(stage, "/Root/Tri")
    tri.CreatePointsAttr([(0, 0, 0), (100, 0, 0), (0, 100, 0)])
    tri.CreateFaceVertexCountsAttr([3])
    tri.CreateFaceVertexIndicesAttr([0, 1, 2])
    stage.GetRootLayer().Save()
    objs = call("wm.import_usd", filepath=path)
    assert len(objs) == 1
    pts = world_points(objs[0])
    assert pts == sorted([(0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (0.0, 0.0, 2.0)])


# -- OBJ / glTF --------------------------------------------------------------------------------------

@pytest.mark.parametrize("fmt,ext", [("obj", ".obj"), ("gltf", ".glb"), ("gltf", ".gltf"), ("usd", ".usdc")])
def test_export_import_roundtrip(ctx, tmp_path, fmt, ext):
    cube = call("object.add", kind="CUBE", location=[3, 0, 1])
    call("object.transform_set", rotation=[0, 0, 45], scale=[2, 1, 1])
    call("material.set", base_color=[0.2, 0.6, 0.9], roughness=0.25)
    sphere = call("object.add", kind="UV_SPHERE", location=[-2, 1, 1])
    expected = {cube.name: world_points(cube), sphere.name: world_points(sphere)}
    path = str(tmp_path / f"out{ext}")
    call("object.select_all", action="SELECT")
    call(f"wm.export_{fmt}", filepath=path, selected_only=False)
    load_scene_objs = call(f"wm.import_{fmt}", filepath=path)
    got = {o.name.split(".")[0]: world_points(o) for o in load_scene_objs}
    for name, pts in expected.items():
        assert name in got, (name, list(got))
        assert len(got[name]) == len(pts), name                       # welded back to shared vertices
        assert all(close(a, b, 2e-4) for a, b in zip(got[name], pts)), name
    imported_cube = next(o for o in load_scene_objs if o.name.startswith(cube.name))
    assert close(imported_cube.material().base_color, (0.2, 0.6, 0.9), 2e-3)


def test_obj_negative_indices_and_groups(ctx, tmp_path):
    path = tmp_path / "neg.obj"
    path.write_text("o A\nv 0 0 0\nv 1 0 0\nv 0 1 0\nf -3 -2 -1\ng ignored\no B\nv 0 0 1\nv 1 0 1\nv 0 1 1\nf 4/1/1 5/2/1 6/3/1\n")
    objs, _ = obj_io.load(str(path))
    assert [o.name for o in objs] == ["A", "B"] and all(len(o.data.faces) == 1 for o in objs)


def test_import_is_one_undo_step(ctx, tmp_path):
    call("object.add", kind="CUBE")
    path = str(tmp_path / "c.glb")
    gltf_io.save(path, ctx.scene.selected)
    n = len(ctx.scene.objects)
    call("wm.import_gltf", filepath=path)
    assert len(ctx.scene.objects) == n + 1
    call("ed.undo")
    assert len(ctx.scene.objects) == n


LIBRARY = sorted(glob.glob(os.path.join(ROOT, "assets", "models", "polyhaven", "*.glb")))[:3]


@pytest.mark.skipif(not LIBRARY or not gltf_io.gltfpack_path(), reason="asset library / gltfpack not present")
@pytest.mark.parametrize("path", LIBRARY)
def test_import_compressed_library_asset(ctx, path):
    objs = call("wm.import_gltf", filepath=path)
    assert objs and all(o.data.faces for o in objs)
    zs = [z for o in objs for (_, _, z) in world_points(o)]
    assert max(zs) - min(zs) > 0.005          # converted to Z-up, not flattened


def test_open_rejects_non_usd(ctx, tmp_path):
    p = tmp_path / "x.obj"
    p.write_text("v 0 0 0\n")
    with pytest.raises(ValueError, match="Import"):
        call("wm.open", filepath=str(p))


def test_recent_files(ctx, tmp_path):
    p = str(tmp_path / "a.usdc")
    files.save_file(ctx, p)
    assert files.recent_files()[0] == p
    _ = json
