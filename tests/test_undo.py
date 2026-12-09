from easy3d.core import operators
from easy3d.core.mathutils import Vec3
from easy3d.core.undo import stack


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def names(ctx):
    return [o.name for o in ctx.scene.objects]


def test_add_undo_redo(ctx):
    call("object.add", kind="CUBE")
    assert "Cube" in names(ctx)
    assert stack.steps[-1].label == "Add Object"
    call("ed.undo")
    assert "Cube" not in names(ctx)
    call("ed.redo")
    assert "Cube" in names(ctx)


def test_redo_keeps_object_identity(ctx):
    cube = call("object.add", kind="CUBE")
    call("ed.undo")
    call("ed.redo")
    assert ctx.scene.objects[-1] is cube   # editors holding references stay valid


def test_transform_and_selection(ctx):
    cube = call("object.add", kind="CUBE")
    call("object.transform_set", location=[1, 2, 3])
    call("object.select_all", action="DESELECT")
    assert ctx.scene.selected == []
    call("ed.undo")                       # selection is undoable (decision #40)
    assert ctx.scene.selected == [cube]
    call("ed.undo")
    assert tuple(cube.location) != (1.0, 2.0, 3.0)


def test_view_changes_are_not_steps(ctx):
    before = len(stack.steps)
    call("view.shading_set", shading="MATERIAL")
    call("scene.frame_set", frame=40)
    assert len(stack.steps) == before


def test_delete_restores_object(ctx):
    call("object.add", kind="UV_SPHERE")
    call("object.delete")
    assert "Sphere" not in names(ctx)
    call("ed.undo")
    assert "Sphere" in names(ctx)


def test_mesh_edit_undo(ctx):
    cube = call("object.add", kind="CUBE")
    original = [tuple(v) for v in cube.data.verts]
    cube.data.verts[0] = Vec3(9, 9, 9)
    cube.data.touch()
    stack.checkpoint("Move Vertex")
    call("ed.undo")
    assert [tuple(v) for v in cube.data.verts] == original
    call("ed.redo")
    assert tuple(cube.data.verts[0]) == (9.0, 9.0, 9.0)


def test_unchanged_mesh_is_shared_between_steps(ctx):
    cube = call("object.add", kind="CUBE")
    call("object.transform_set", location=[1, 0, 0])
    call("object.transform_set", location=[2, 0, 0])
    geoms = [dict(s.state["objects"])[cube]["geometry"] for s in stack.steps[-3:]]
    assert geoms[0].verts is geoms[1].verts is geoms[2].verts


def test_material_and_sim_settings(ctx):
    gun = call("object.add", kind="GUN")
    call("material.set", base_color=[1, 0, 0], roughness=0.2)
    call("sim.set", sim="ballistics", settings={"muzzle_velocity": 123})
    call("ed.undo")
    assert gun.simulations["ballistics"].settings["muzzle_velocity"] != 123
    call("ed.undo")
    assert not gun.materials or gun.materials[0].roughness != 0.2


def test_preset_is_one_step(ctx):
    before = stack.index
    call("preset.apply", preset="vfx_gunshot_range")
    assert stack.index == before + 1
    assert stack.steps[-1].label == "Apply Preset"
    call("ed.undo")
    assert names(ctx) == ["Baseplate"]


def test_unrecorded_edit_is_kept_by_undo(ctx):
    cube = call("object.add", kind="CUBE")
    cube.location = Vec3(5, 5, 5)          # e.g. a UI field that has not checkpointed yet
    call("ed.undo")                         # first undo step: that edit
    assert tuple(cube.location) != (5.0, 5.0, 5.0)
    assert "Cube" in names(ctx)


def test_merge_key_collapses_typing(ctx):
    cube = call("object.add", kind="CUBE")
    n = len(stack.steps)
    for x in (1, 1.5, 1.55):
        cube.location = Vec3(x, 0, 0)
        stack.checkpoint("Properties", merge="loc-field")
    assert len(stack.steps) == n + 1


def test_limit(ctx):
    stack.limit = 5
    try:
        for i in range(10):
            call("object.transform_set", name="Baseplate", location=[i, 0, 0])
        assert len(stack.steps) == 6
    finally:
        stack.limit = 32


def test_dirty_flag(ctx):
    assert not stack.dirty
    call("object.add", kind="CUBE")
    assert stack.dirty
    call("ed.undo")
    assert not stack.dirty                  # back at the saved state


def test_history_jump(ctx):
    call("object.add", kind="CUBE")
    call("object.add", kind="CONE")
    hist = call("ed.undo_history")
    assert any("Add Object" in h for h in hist)
    call("ed.undo_history", step=0)
    assert names(ctx) == ["Baseplate"]


def test_consecutive_geometry_undos(ctx):
    """Restoring geometry must not count as a new edit (the next undo used to get stuck)."""
    cube = call("object.add", kind="CUBE")
    call("uv.project", mode="SPHERE")
    call("uv.project", mode="BOX")
    call("uv.clear")
    for label in ("Clear UVs", "Project UVs", "Project UVs", "Add Object"):
        assert call("ed.undo") == f"undid {label}"
    assert cube not in ctx.scene.objects
