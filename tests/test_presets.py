"""The preset library (presets/): ~300 recipes, every one of which runs."""

import pytest

from easy3d import presets
from easy3d.core import operators


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def test_library_is_big_unique_and_categorised():
    ps = presets.all_presets()
    assert len(ps) >= 300
    ids = [p["id"] for p in ps]
    assert len(ids) == len(set(ids))
    assert {p["category"] for p in ps} <= set(presets.CATEGORIES)
    assert all(p.get("description") and p.get("steps") for p in ps)
    assert [p["id"] for p in presets.search("gold")][:2] == ["mat_gold", "mat_polished_gold"]
    assert all(p["category"] == "Lighting" for p in presets.search(category="lighting"))
    with pytest.raises(ValueError, match="Did you mean"):
        presets.get("mat_goldd")


@pytest.mark.parametrize("pid", [p["id"] for p in presets.all_presets()])
def test_every_preset_runs(ctx, pid):
    call("object.add", kind="CAMERA", name="Cam", location=[0, -8, 2])
    call("object.add", kind="CUBE", name="Subject")
    p = presets.get(pid)
    if presets.missing(p, ctx.scene):
        pytest.skip(presets.missing(p, ctx.scene))
    before = len(ctx.scene.objects)
    call("preset.apply", preset=pid)
    if any(s["op"] == "object.add" for s in p["steps"]):
        assert len(ctx.scene.objects) > before


def test_needs_are_explained(ctx):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.active = None
    with pytest.raises(ValueError, match="active object"):
        call("preset.apply", preset="mat_gold")
    with pytest.raises(ValueError, match="camera"):
        call("preset.apply", preset="lens_85")
    assert presets.missing({"needs": ["hdri:no_such_sky"]}) == "the HDRI 'no_such_sky' is not installed"


def test_settings_operators(ctx):
    call("object.add", kind="LIGHT_SPOT", name="Spot")
    out = call("light.set", object="Spot", power=500, color=[1, 0.5, 0.25], spot_size=30)
    assert out["power"] == 500 and out["color"] == [1, 0.5, 0.25] and out["spot_size"] == 30
    call("object.add", kind="CAMERA", name="Cam")
    assert call("camera.set", lens=85, dof=True, active=True)["lens"] == 85 and ctx.scene.camera.name == "Cam"
    r = call("render.settings", samples=64, resolution_x=1080, resolution_y=1920, view_transform="Standard")
    assert (r["samples"], r["resolution_x"], r["view_transform"]) == (64, 1080, "Standard")
    w = call("world.set", color=[0.1, 0.2, 0.3], strength=2)
    assert w["color"] == [0.1, 0.2, 0.3] and ctx.scene.world.strength == 2
    with pytest.raises(ValueError):
        call("world.set", hdri="definitely not a sky 123")


def test_motions(ctx):
    from easy3d.core import anim
    cube = call("object.add", kind="CUBE", location=[1, 2, 0])
    call("anim.motion", motion="BOUNCE", frame_start=1, frame_end=25, amount=2)
    z = [anim.matrix_at(cube, f).transform3((0, 0, 0)).z for f in (1, 13, 25, 37)]
    assert z == pytest.approx([0, 2, 0, 2], abs=1e-6)       # loops
    call("anim.clear")
    assert not anim.modifiers(cube)                           # the loop went with the keys
    call("anim.motion", motion="SPIN", frame_start=1, frame_end=25)
    call("scene.frame_set", frame=13)
    assert cube.rotation.z == pytest.approx(180, abs=1e-6)
