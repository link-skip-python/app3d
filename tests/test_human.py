"""Parametric human: rig, auto-weights, poses (keyed too), motion capture retargeting."""

import math

import pytest

from easy3d.core import anim, humanoid, mocap, models, operators
from easy3d.core.context import ctx
from easy3d.core.scene import Object
from easy3d.core.startup import load_startup_scene


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


@pytest.fixture
def scene():
    load_startup_scene(ctx)
    return ctx.scene


def _new_human(scene, name="Human"):
    call("object.add", kind="HUMAN", name=name)
    return scene.active


def test_rest_pose_is_the_rest_mesh():
    o = Object("H", "HUMAN")
    r = humanoid.rig_of(o)
    parts = models.display_parts(o)
    assert [p.mesh.name for p in parts] == ["Body", "Joints"]
    for sp, part in zip(r.parts, parts):
        flat = [c for v in part.mesh.verts for c in v]
        assert flat == pytest.approx(sp.rest, abs=1e-9)
        assert len(sp.weights) == 3 * sp.count
        for i in range(sp.count):   # weights sum to one
            assert sum(sp.weights[3 * i:3 * i + 3]) == pytest.approx(1.0)
    zs = [v.z for v in parts[0].mesh.verts]
    assert min(zs) == pytest.approx(0.0, abs=0.01) and max(zs) == pytest.approx(1.80, abs=0.02)


def test_proportions_follow_height_and_build():
    small, wide = humanoid.rig(1.5, 1.0), humanoid.rig(1.8, 1.3)
    assert max(small.parts[0].rest[2::3]) == pytest.approx(1.5, abs=0.02)
    assert max(wide.parts[0].rest[0::3]) > 1.25 * max(humanoid.rig().parts[0].rest[0::3])


def test_pose_bends_joints_and_skin_follows():
    o = Object("H", "HUMAN")
    rest = humanoid.joints(o)
    o.props["pose"] = {"thigh.L": [-90, 0, 0], "shin.L": [90, 0, 0]}
    j = humanoid.joints(o)
    assert j["thigh.L"][0] == pytest.approx(rest["thigh.L"][0])            # the hip stays
    assert j["thigh.L"][1][1] < -0.35 and j["thigh.L"][1][2] > 0.85         # knee up in front
    assert j["shin.L"][1][2] < j["shin.L"][0][2] - 0.35                    # shin hangs from it
    assert [c for p in j["foot.R"] for c in p] == pytest.approx([c for p in rest["foot.R"] for c in p])
    verts = models.display_parts(o)[0].mesh.verts
    front = min(v.y for v in verts)
    assert front < -0.45   # the thigh's skin went with it
    # native and Python skinning agree
    r = humanoid.rig_of(o)
    R, t = humanoid.bone_transforms(o)
    from easy3d.core.native import core
    if core is not None and hasattr(core, "skin"):
        sp = r.parts[0]
        native = humanoid.skin(sp, R, t)
        saved = core.skin
        try:
            del core.skin
        except (AttributeError, TypeError):
            pytest.skip("cannot hide the native function")
        try:
            python = humanoid.skin(sp, R, t)
        finally:
            core.skin = saved
        assert python == pytest.approx(native, abs=1e-9)


def test_pose_channels_animate(scene):
    h = _new_human(scene)
    call("scene.frame_set", frame=1)
    call("human.pose", pose={"upper_arm.R": [0, 0, 0]}, keyframe=1)
    call("human.pose", pose={"upper_arm.R": [0, 80, 0]}, keyframe=11)
    assert "pose.upper_arm.R" in anim.curves(h)
    call("scene.frame_set", frame=5)
    call("scene.frame_set", frame=1)
    low = humanoid.joints(h)["upper_arm.R"][1][2]
    call("scene.frame_set", frame=11)
    high = humanoid.joints(h)["upper_arm.R"][1][2]
    assert high > low + 0.2
    assert h.props["pose"]["upper_arm.R"] == pytest.approx([0, 80, 0])
    bones = call("human.bones")["bones"]
    assert bones["forearm.R"]["parent"] == "upper_arm.R"
    with pytest.raises(ValueError):
        call("human.pose", pose={"tail": [0, 0, 0]})
    call("human.pose_reset", clear_keys=True)
    assert not any(p.startswith("pose.") for p in anim.curves(h))


# -- motion capture ------------------------------------------------------------------------------------
ASF = """:version 1.10
:name VICON
:units
  mass 1.0
  length 0.45
  angle deg
:root
   order TX TY TZ RX RY RZ
   axis XYZ
   position 0 0 0
   orientation 0 0 0
:bonedata
"""
_BONES = [  # name, direction, length, dof
    ("lhipjoint", (1, -1, 0), 2.5, ""), ("lfemur", (0.34202, -0.939693, 0), 7.6, "rx ry rz"),
    ("ltibia", (0.34202, -0.939693, 0), 7.3, "rx"), ("lfoot", (0, -0.36, 0.93), 2.2, "rx rz"),
    ("rhipjoint", (-1, -1, 0), 2.5, ""), ("rfemur", (-0.34202, -0.939693, 0), 7.6, "rx ry rz"),
    ("rtibia", (-0.34202, -0.939693, 0), 7.3, "rx"), ("rfoot", (0, -0.36, 0.93), 2.2, "rx rz"),
    ("lowerback", (0, 1, 0), 2.0, "rx ry rz"), ("upperback", (0, 1, 0), 2.0, "rx ry rz"),
    ("thorax", (0, 1, 0), 2.0, "rx ry rz"), ("lowerneck", (0, 1, 0), 1.5, "rx ry rz"),
    ("upperneck", (0, 1, 0), 1.5, "rx ry rz"), ("head", (0, 1, 0), 1.5, "rx ry rz"),
    ("lclavicle", (1, 0, 0), 3.0, "ry rz"), ("lhumerus", (1, 0, 0), 5.0, "rx ry rz"),
    ("lradius", (1, 0, 0), 3.5, "rx"), ("lhand", (1, 0, 0), 1.0, "rx rz"),
    ("rclavicle", (-1, 0, 0), 3.0, "ry rz"), ("rhumerus", (-1, 0, 0), 5.0, "rx ry rz"),
    ("rradius", (-1, 0, 0), 3.5, "rx"), ("rhand", (-1, 0, 0), 1.0, "rx rz"),
]
HIER = """:hierarchy
  begin
    root lhipjoint rhipjoint lowerback
    lhipjoint lfemur
    lfemur ltibia
    ltibia lfoot
    rhipjoint rfemur
    rfemur rtibia
    rtibia rfoot
    lowerback upperback
    upperback thorax
    thorax lowerneck lclavicle rclavicle
    lowerneck upperneck
    upperneck head
    lclavicle lhumerus
    lhumerus lradius
    lradius lhand
    rclavicle rhumerus
    rhumerus rradius
    rradius rhand
  end
"""


def _write_clip(tmp_path, frames=60):
    asf = ASF
    for i, (name, d, length, dof) in enumerate(_BONES):
        asf += f"  begin\n     id {i + 1}\n     name {name}\n     direction {d[0]} {d[1]} {d[2]}\n"
        asf += f"     length {length}\n     axis 0 0 0  XYZ\n"
        if dof:
            asf += f"    dof {dof}\n"
        asf += "  end\n"
    asf += HIER
    amc = ":FULLY-SPECIFIED\n:DEGREES\n"
    for f in range(frames):
        knee = 90.0 * f / (frames - 1)   # the left knee bends over the clip
        amc += f"{f + 1}\nroot 0 17 {f * 0.2} 0 0 0\n"
        for name, _, _, dof in _BONES:
            if not dof:
                continue
            vals = [0.0] * len(dof.split())
            if name == "ltibia":
                vals[0] = knee
            amc += name + " " + " ".join(str(v) for v in vals) + "\n"
    (tmp_path / "99.asf").write_text(asf)
    path = tmp_path / "99_01.amc"
    path.write_text(amc)
    return str(path)


def test_mocap_retargets_onto_the_rig(tmp_path):
    path = _write_clip(tmp_path)
    r = humanoid.rig()
    clip = mocap.clip_for(path, r)
    assert clip.fps == pytest.approx(30.0) and clip.frames == 15   # 120 fps resampled
    # walks forward (-Y) from the origin, feet on the ground
    assert clip.roots[0][0] == pytest.approx(0.0, abs=1e-6) and clip.roots[0][1] == pytest.approx(0.0, abs=1e-6)
    assert clip.roots[-1][1] < -0.2
    o = Object("H", "HUMAN")
    o.props.update(mocap=path, mocap_start=1)
    o._fps = 30
    first, last = humanoid.joints(o, 1), humanoid.joints(o, 15)
    knee, ankle = last["shin.L"]
    assert ankle[1] > knee[1] + 0.25          # the bent knee kicks the shin backwards
    assert first["shin.L"][1][2] < 0.15      # straight at the start, foot down
    ankle = min(first[b][0][2] for b in ("foot.L", "foot.R"))   # feet on the ground
    assert ankle == pytest.approx(r.head[humanoid.INDEX["foot.L"]][2], abs=0.04)
    # arms: unrotated capture arms are a T-pose, and ours follow them out sideways
    head, tail = first["upper_arm.L"]
    assert tail[2] == pytest.approx(head[2], abs=0.05) and tail[0] > head[0] + 0.25


def test_mocap_operators(scene, tmp_path):
    path = _write_clip(tmp_path)
    h = _new_human(scene)
    out = call("human.mocap_apply", clip=path, loop=True)
    assert out["seconds"] == pytest.approx(14 / 30, abs=1e-3)
    call("scene.frame_set", frame=2)
    call("scene.frame_set", frame=1)
    a = humanoid.joints(h)["pelvis"][0]
    call("scene.frame_set", frame=30)   # looped twice: carried forward
    b = humanoid.joints(h)["pelvis"][0]
    assert b[1] < a[1] - 0.5
    call("human.mocap_apply", clip=path, loop=False, root_motion=False)
    call("scene.frame_set", frame=12)
    assert humanoid.joints(h)["pelvis"][0][1] == pytest.approx(0.0, abs=1e-6)
    bent = h.matrix_world().transform3(humanoid.joints(h)["shin.L"][1])
    baked = call("human.mocap_bake", step=1)
    assert baked["keys"] >= 10 and "mocap" not in h.props
    call("scene.frame_set", frame=11)
    call("scene.frame_set", frame=12)
    assert tuple(h.matrix_world().transform3(humanoid.joints(h)["shin.L"][1])) == pytest.approx(tuple(bent), abs=1e-3)
    with pytest.raises(ValueError):
        call("human.mocap_apply", clip="no-such-clip")


def test_library_search():
    assert isinstance(mocap.search("walk", 3), list)
    if not mocap.search("walk", 1):
        pytest.skip("mocap library not downloaded")
    assert all("walk" in (c["name"] + c["subject"]).lower() for c in mocap.search("walk", 5))


def test_set_body(scene):
    h = _new_human(scene)
    call("human.set", height=1.6, build=1.2)
    top = max(v.z for v in models.display_parts(h)[0].mesh.verts)
    assert top == pytest.approx(1.6, abs=0.02)
    assert math.isclose(h.props["build"], 1.2)
