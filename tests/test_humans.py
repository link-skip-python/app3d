"""Real bodies: the FBX reader, Rocketbox avatars on our rig, the blank parametric body, the human
operators and the Human Editor. Uses only the base avatars that ship in assets/humans/base (no
network: nothing here downloads)."""

import math

import pytest

from easy3d.core import humanoid as H
from easy3d.core import operators
from easy3d.humans import measure, rocketbox, shape


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise OSError("tests do not download")
    monkeypatch.setattr(rocketbox, "_download", refuse)


def test_fbx_reader_reads_a_rocketbox_avatar():
    from easy3d.io import fbx
    sc = fbx.Scene(rocketbox.find_fbx("Sports_Male_01"))
    assert sc.up_axis == 1
    bones = {b.name for b in sc.bones()}
    assert {"Bip01 Pelvis", "Bip01 L Forearm", "Bip01 R Toe0"} <= bones
    mesh = max(sc.meshes.values(), key=lambda m: len(m.positions))
    assert len(mesh.positions) > 3000 and mesh.materials
    assert len(mesh.uvs) == sum(len(p) for p in mesh.polygons)
    assert len(mesh.skin) >= 60
    # every vertex's weights sum to 1
    total = [0.0] * len(mesh.positions)
    for idx, w in mesh.skin.values():
        for i, x in zip(idx, w):
            total[i] += x
    assert min(total) > 0.99 and max(total) < 1.01
    # bind matrices are row-major world matrices: the pelvis sits about 0.9 m up (Y up, cm)
    assert 80 < mesh.bind["Bip01 Pelvis"][1][3] < 100


def test_catalog_and_names():
    assert len(rocketbox.NAMES) == len(set(rocketbox.NAMES)) == 115
    assert rocketbox.info("Police_Female_01")["profession"] == "Police"
    assert rocketbox.info("Male_Child_02")["age"] == "child"
    assert all(rocketbox.find_fbx(n) for n in shape.BASES.values())
    found = rocketbox.search("fire", sex="female")
    assert [i["name"] for i in found] == ["Fire_Female_01", "Fire_Female_02", "Fire_Female_03"]
    from easy3d.humans.ops import _avatar
    assert _avatar("police female 1") == "Police_Female_01"
    assert _avatar("rocketbox:Male_Adult_04") == "Male_Adult_04"
    with pytest.raises(ValueError, match="Did you mean"):
        _avatar("polise femal 01")


def test_body_stands_on_our_rig():
    b = rocketbox.load("Sports_Female_01")
    I = H.INDEX
    assert 1.6 < b.height < 1.85
    assert abs(min(v[2] for v in b.verts)) < 1e-6                   # on the ground
    assert len(b.faces) == len(b.uvs) == len(b.face_slot)
    assert all(len(f) == 3 for f in b.faces)
    w = b.weights
    for i in range(0, len(w), 3):
        assert abs(w[i] + w[i + 1] + w[i + 2] - 1.0) < 1e-6
    # left at +X, facing -Y, joints in order down the leg
    assert b.head[I["upper_arm.L"]][0] > 0.1 and b.head[I["upper_arm.R"]][0] < -0.1
    assert b.head[I["thigh.L"]][2] > b.head[I["shin.L"]][2] > b.head[I["foot.L"]][2] > b.tail[I["foot.L"]][2]
    assert b.tail[I["foot.L"]][1] < b.head[I["foot.L"]][1]           # toes point forward (-Y)
    # the arms were swung down from the A-pose onto our rest directions
    for bone in ("upper_arm.L", "forearm.R"):
        d = H._norm(H._sub(b.tail[I[bone]], b.head[I[bone]]))
        rest = H._norm(H._sub(H._REST[I[bone]][3], H._REST[I[bone]][2]))
        assert H._dot(d, rest) > 0.999


def test_human_wears_an_avatar_and_poses(ctx):
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN")
    res = operators.call("human.wear", raise_errors=True, body="Sports_Male_01", fetch=False)
    assert res["body"] == "rocketbox:Sports_Male_01" and 1.7 < res["height"] < 1.9
    r = H.rig_of(obj)
    assert r.body is rocketbox.load("Sports_Male_01")
    parts = H.display_parts(obj)
    assert parts and all(p.mesh.uvs is not None and len(p.mesh.uvs) == len(p.mesh.faces) for p in parts)
    rest = [tuple(v) for v in parts[0].mesh.verts]
    top = max(v[2] for p in parts for v in p.mesh.verts)
    assert abs(top - obj.props["height"]) < 0.02
    operators.call("human.pose", raise_errors=True, pose={"upper_arm.L": [0, -80, 0]})
    posed = [tuple(v) for v in H.display_parts(obj)[0].mesh.verts]
    assert max(v[0] for v in posed) > max(v[0] for v in rest) + 0.3   # the left arm reaches out sideways
    assert "head" in H.joints(obj)
    # back to the mannequin
    operators.call("human.wear", raise_errors=True, body="mannequin")
    assert H.rig_of(obj).body is None
    assert ctx.scene.active is obj


def test_missing_avatar_is_drawn_as_the_mannequin(ctx, monkeypatch):
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN")
    obj.props["body"] = "rocketbox:Wood_Male_01"
    monkeypatch.setattr(rocketbox, "find_fbx", lambda name: None)
    rocketbox._loaded.pop("Wood_Male_01", None)
    assert H.rig_of(obj).body is None and H.display_parts(obj)
    with pytest.raises(ValueError, match="not downloaded"):
        operators.call("human.wear", raise_errors=True, body="Wood_Male_01", fetch=False)


def test_measurements_are_tape_like():
    m = measure.measurements(rocketbox.load("Sports_Female_01"))
    assert 80 < m["chest"] < 100 and 55 < m["waist"] < 75 and 85 < m["hips"] < 105
    assert m["waist"] < m["chest"] and m["waist"] < m["hips"]
    assert 150 < m["height"] < 190


def test_blank_body_sliders():
    base = shape.build({"base": "female"})
    src = rocketbox.load("Sports_Female_01")
    assert all(math.dist(a, b) < 1e-9 for a, b in zip(base.verts, src.verts))   # all sliders 0: the base
    m0 = measure.measurements(base)
    heavy = measure.measurements(shape.build({"base": "female", "weight": 1}))
    thin = measure.measurements(shape.build({"base": "female", "weight": -1}))
    assert thin["waist"] < m0["waist"] < heavy["waist"]
    assert heavy["thigh"] > m0["thigh"]
    assert measure.measurements(shape.build({"base": "female", "belly": 1}))["waist"] > m0["waist"]
    long_legs = shape.build({"base": "female", "leg_length": 1})
    assert long_legs.height > base.height + 0.08
    wide = shape.build({"base": "female", "shoulders": 1})
    I = H.INDEX
    assert wide.head[I["upper_arm.L"]][0] > base.head[I["upper_arm.L"]][0] + 0.02
    big_head = shape.build({"base": "male", "head_size": 1})
    assert big_head.tail[I["head"]][2] - big_head.head[I["head"]][2] > 1.1 * (
        shape.build({"base": "male"}).tail[I["head"]][2] - shape.build({"base": "male"}).head[I["head"]][2])
    assert shape.clean({"weight": 5, "nope": 1, "base": "alien"}) == {"base": "female", "weight": 1.0}


def test_statistics_and_look_like():
    st = measure.stats()
    assert st is not None, "assets/humans/rocketbox_shapes.json is missing (measure.build_stats makes it)"
    assert set(st["groups"]) == {"female", "male", "child"}
    assert len(st["avatars"]) == 115
    assert len(st["groups"]["male"]["components"]) == 6
    s = shape.like("Police_Female_01")
    assert s["base"] == "female" and s["average"] == 1.0 and "pc1" in s
    assert shape.like("Male_Child_01")["base"] == "boy"
    near = shape.closest(s)
    assert near[0][0] == "Police_Female_01"


def test_shape_operator_and_undo(ctx):
    from easy3d.core.undo import stack
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN")
    res = operators.call("human.shape", raise_errors=True, values={"weight": 0.5})
    assert obj.props["body"] == "blank" and obj.props["shape"] == {"base": "female", "weight": 0.5}
    assert res["measurements_cm"]["waist"] > 60 and res["closest_avatars"]
    h0 = obj.props["height"]
    operators.call("human.set", raise_errors=True, height=1.60)
    operators.call("human.shape", raise_errors=True, values={"leg_length": 1})
    assert obj.props["height"] > 1.60 + 0.08                          # height follows the proportions
    stack.undo()
    assert obj.props["height"] == pytest.approx(1.60) and "leg_length" not in obj.props["shape"]
    assert h0 > 1.6
    with pytest.raises(ValueError, match="Unknown slider"):
        operators.call("human.shape", raise_errors=True, values={"wings": 1})
    m = operators.call("human.measure", raise_errors=True)
    assert m["measurements_cm"]["height"] == pytest.approx(160, abs=0.5)
    assert m["rocketbox_average_cm"]["chest"] > 80
    sliders = operators.call("human.shape_sliders", raise_errors=True)
    assert {s["key"] for s in sliders["sliders"]} >= {"weight", "muscle", "leg_length", "pc1"}


def test_avatar_operators_list_and_add(ctx):
    res = operators.call("human.avatars", raise_errors=True, query="sports", sex="male")
    assert res["count"] == 4 and res["library"] == 115
    added = operators.call("human.avatar_add", raise_errors=True, name="Sports_Female_01", textures=False)
    assert added["avatar"] == "Sports_Female_01"


def test_body_renders_through_the_path_tracer_items(ctx):
    from easy3d.render import pathtracer
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN")
    operators.call("human.shape", raise_errors=True, object=obj.name, base="male")
    parts = H.display_parts(obj)
    assert parts and all(p.mesh.faces for p in parts)
    try:
        items = pathtracer.scene_items(ctx.scene)
    except RuntimeError:   # no Vulkan device (CI): the parts are what matters
        return
    assert len(items) >= len(parts)


def test_face_shapes_ship_for_the_bases():
    from easy3d.humans import face
    assert face.our_name("blendShape1.AK_25_JawOpen") == "jawOpen"
    assert face.our_name("blendShape1.AA_VI_05_KK") == "viseme_kk"
    assert face.our_name("blendShape1.SR_21_Jaw_Open") is None
    for name in shape.BASES.values():
        shapes = face.shapes_for(name)
        assert set(shapes) == set(face.NAMES)
        assert len(shapes["jawOpen"]) > 100


def test_facial_expressions_move_the_face_and_animate(ctx):
    from easy3d.core import anim
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN")
    with pytest.raises(ValueError, match="mannequin"):
        operators.call("human.face", raise_errors=True, expression="smile")
    operators.call("human.shape", raise_errors=True, base="male")
    rest = [[tuple(v) for v in p.mesh.verts] for p in H.display_parts(obj)]
    res = operators.call("human.face", raise_errors=True, expression="surprise")
    assert res["has_shapes"] and res["face"]["jawOpen"] == pytest.approx(0.4)
    moved = [[tuple(v) for v in p.mesh.verts] for p in H.display_parts(obj)]
    shift = max(math.dist(a, b) for pa, pb in zip(rest, moved) for a, b in zip(pa, pb))
    assert 0.003 < shift < 0.05                                 # the jaw drops a few millimetres
    # only the head region moves
    head_z = H.rig_of(obj).head[H.INDEX["neck"]][2]
    for pa, pb in zip(rest, moved):
        for a, b in zip(pa, pb):
            if math.dist(a, b) > 1e-6:
                assert a[2] > head_z - 0.05
    with pytest.raises(ValueError, match="Unknown expression"):
        operators.call("human.face", raise_errors=True, expression="smirk")
    # keyed: neutral at 1, smile at 11
    operators.call("human.face", raise_errors=True, expression="neutral", keyframe=1)
    operators.call("human.face", raise_errors=True, expression="smile", keyframe=11)
    assert "face.mouthSmileLeft" in anim.curves(obj)
    anim.evaluate(obj, 1)
    assert (obj.props.get("face") or {}).get("mouthSmileLeft", 0.0) == pytest.approx(0.0)
    anim.evaluate(obj, 11)
    assert obj.props["face"]["mouthSmileLeft"] == pytest.approx(1.0)
    anim.evaluate(obj, 6)
    assert 0.2 < obj.props["face"]["mouthSmileLeft"] < 0.8
    names = operators.call("human.face_shapes", raise_errors=True)
    assert len(names["shapes"]) == 67 and "laugh" in names["expressions"]


def test_crowds_wear_real_bodies(ctx, monkeypatch):
    from easy3d.sim import crowd as C
    operators.call("object.add", raise_errors=True, kind="CROWD", name="Crowd")
    res = operators.call("crowd.set", raise_errors=True, object="Crowd", agent_count=8, bodies="PEOPLE", seed=2)
    agents = [o for o in ctx.scene.objects if o.name in res["agents"]]
    assert all(o.props["body"] == "blank" and o.props["shape"]["base"] in ("female", "male") for o in agents)
    assert len({repr(sorted(o.props["shape"].items())) for o in agents}) == 8      # all different
    assert all(1.45 <= o.props["height"] <= 2.05 for o in agents)
    # avatars: only what is downloaded (here: the shipped bases, minus the swimwear ones)
    monkeypatch.setattr(C, "_avatar_pool", lambda: ["Female_Child_01"])
    operators.call("crowd.set", raise_errors=True, object="Crowd", bodies="AVATARS")
    emitter = next(o for o in ctx.scene.objects if o.name == "Crowd")
    assert {o.props["body"] for o in C.agents(ctx.scene, emitter)} == {"rocketbox:Female_Child_01"}
    operators.call("crowd.set", raise_errors=True, object="Crowd", bodies="MANNEQUINS")
    assert not any(o.props.get("body") for o in ctx.scene.objects if o.props.get("crowd") == "Crowd")
    operators.call("scene.frame_set", raise_errors=True, frame=20)
    assert all(H.display_parts(o) for o in ctx.scene.objects if o.props.get("crowd") == "Crowd")


def test_any_avatar_can_be_reshaped(ctx):
    obj = operators.call("object.add", raise_errors=True, kind="HUMAN")
    res = operators.call("human.shape", raise_errors=True, base="male child 01", values={"weight": 1})
    assert obj.props["shape"]["base"] == "Male_Child_01" and obj.props["body"] == "blank"
    assert shape.group_of("Male_Child_01") == "child"
    plain = measure.measurements(shape.build({"base": "Male_Child_01"}))
    assert res["measurements_cm"]["waist"] > plain["waist"] + 3        # weight does not change the height
    assert H.rig_of(obj).body.source == "Male_Child_01"
    assert shape.clean({"base": "Nobody_01"})["base"] == "female"
