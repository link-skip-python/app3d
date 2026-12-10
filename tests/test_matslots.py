"""Material slots per face (core/matslots.py): assign, render parts, edits, undo, files, fracture."""

import pytest

from easy3d.core import editmesh as em
from easy3d.core import matslots, operators
from easy3d.render import device, pathtracer


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _two_tone(ctx):
    """A cube: red, then black on its top face (slot 1)."""
    cube = call("object.add", kind="CUBE")
    call("material.new", name="Red", base_color=[0.8, 0.05, 0.05])
    call("material.new", name="Black", base_color=[0.02, 0.02, 0.02])
    top = max(range(len(cube.data.faces)), key=lambda i: em.face_center(cube.data.verts, cube.data.faces[i]).z)
    res = call("material.assign", faces=[top])
    assert res == {"object": cube.name, "slot": 1, "faces": 1, "slots_used": [0, 1]}
    return cube, top


def test_assign_draws_one_part_per_slot(ctx):
    cube, top = _two_tone(ctx)
    assert cube.data.face_material == [1 if i == top else 0 for i in range(6)]
    parts = matslots.parts(cube, cube.data)
    assert [(m.name, len(sub.faces), len(sub.verts)) for m, sub in parts] == [("Red", 5, 8), ("Black", 1, 4)]
    assert matslots.parts(cube, cube.data)[0][1] is parts[0][1]   # cached: uploads once
    if device.get() is None:
        return   # scene_items uploads the meshes
    items = [i for i in pathtracer.scene_items(ctx.scene) if i[1] == list(cube.matrix_world().m)]
    assert sorted(round(i[2][0], 2) for i in items) == [0.02, 0.8]


def test_slots_survive_edits_undo_and_modifiers(ctx):
    from easy3d.core import modifiers
    cube, top = _two_tone(ctx)
    em.select(cube.data, faces=[top])
    em.extrude_region(cube.data, distance=1.0)                 # 4 new sides take the top's slot
    assert matslots.valid(cube.data)
    assert sorted(cube.data.face_material) == [0] * 5 + [1] * 5
    call("ed.undo")
    call("ed.undo")
    assert cube.data.face_material is None                     # before the assignment
    call("ed.redo")
    assert cube.data.face_material.count(1) == 1
    assert modifiers.evaluated(cube, ctx.scene).face_material == cube.data.face_material


def test_removing_a_slot_moves_its_faces_to_slot_0(ctx):
    cube, top = _two_tone(ctx)
    call("material.new", name="Blue", base_color=[0, 0, 1])
    call("material.assign", slot=2, faces=[0])
    call("material.slot_remove", slot=1)
    assert [m.name for m in cube.materials] == ["Red", "Blue"]
    assert cube.data.face_material[top] == 0 and cube.data.face_material[0] == 1


@pytest.mark.parametrize("ext", [".usda", ".usdc"])
def test_slots_are_saved(ctx, tmp_path, ext):
    pytest.importorskip("pxr")
    cube, top = _two_tone(ctx)
    path = str(tmp_path / f"slots{ext}")
    call("wm.save_as", filepath=path)
    call("wm.open", filepath=path)
    cube = next(o for o in ctx.scene.objects if o.name == cube.name)
    assert [m.name for m in cube.materials] == ["Red", "Black"]
    assert cube.data.face_material == [1 if i == top else 0 for i in range(6)]
    from pxr import Usd, UsdGeom, UsdShade
    stage = Usd.Stage.Open(path)
    subsets = [s for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)
               for s in UsdGeom.Subset.GetGeomSubsets(UsdGeom.Mesh(p))]
    assert len(subsets) == 2 and all(UsdShade.MaterialBindingAPI(s.GetPrim()).GetDirectBinding().GetMaterial()
                                     for s in subsets)


def test_fracture_pieces_have_an_interior_material(ctx):
    from easy3d.sim import rigid
    if not rigid.available():
        pytest.skip("no native core")
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    call("object.add", kind="CUBE")
    call("material.set", base_color=[0.2, 0.4, 0.9], roughness=0.3)
    res = call("rigidbody.fracture", pieces=6, seed=1, rigid=False)
    inside = res["interior_material"]
    for name in res["pieces"]:
        o = next(p for p in ctx.scene.objects if p.name == name)
        assert [m.name for m in o.materials][-1] == inside
        cut = set(o.props["fracture_interior_faces"])
        assert cut and [i for i, s in enumerate(o.data.face_material) if s == 1] == sorted(cut)
    m = o.materials[1]
    assert m.roughness >= 0.8 and m.base_color[2] == pytest.approx(0.9 * 0.82)
    res = call("rigidbody.fracture", object=res["pieces"][0], pieces=2, seed=0, rigid=False,
               interior_color=[1, 0.5, 0])
    piece = next(p for p in ctx.scene.objects if p.name == res["pieces"][0])
    assert piece.materials[-1].base_color == (1.0, 0.5, 0.0)
