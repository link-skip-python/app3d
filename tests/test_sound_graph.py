"""Sound node trees rendered to audio (audio/sound_graph.py)."""

import math

import pytest

from easy3d.audio import scene_audio, sound_graph, synth
from easy3d.core import operators

pytestmark = pytest.mark.skipif(not sound_graph.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _peak_freq(s, lo, hi, step=5, n=8192):
    best, best_f = 0.0, 0.0
    s = s[:n]
    f = lo
    while f <= hi:
        w = 2 * math.pi * f / sound_graph.SAMPLE_RATE
        re = sum(v * math.cos(w * i) for i, v in enumerate(s))
        im = sum(v * math.sin(w * i) for i, v in enumerate(s))
        if re * re + im * im > best:
            best, best_f = re * re + im * im, f
        f += step
    return best_f


def test_default_tree_and_starters_render(ctx):
    tree = ctx.scene.node_trees["SOUND"]
    s = sound_graph.render(tree)
    assert len(s) == sound_graph.SAMPLE_RATE and max(abs(v) for v in s) == pytest.approx(0.9, abs=0.01)
    # a noise hit: loud at the start, silent after the release
    assert synth.loudness(s[:4800]) > synth.loudness(s[-4800:]) + 40
    renders = set()
    for name in sound_graph.STARTERS:
        out = call("sound.graph_new", name=f"S {name}", starter=name)
        assert out["duration"] == sound_graph.STARTERS[name][2]
        r = call("sound.graph_render", tree=f"S {name}")
        assert r["peak"] == pytest.approx(0.9, abs=0.02), name
        renders.add(tuple(sound_graph.render(ctx.scene.node_trees[f"S {name}"], 0.05)[:500]))
    assert len(renders) == len(sound_graph.STARTERS)
    with pytest.raises(ValueError):
        call("sound.graph_new", name="S Bell", starter="Bell")
    with pytest.raises(ValueError):
        call("sound.graph_new", name="X", starter="Kazoo")


def test_graph_edits_change_the_sound(ctx, tmp_path):
    call("sound.graph_new", name="Tone", starter="Bell")
    tree = ctx.scene.node_trees["Tone"]
    s = sound_graph.render(tree, 0.4)
    assert _peak_freq(s, 500, 800) == pytest.approx(660, abs=5)
    # retune the lowest partial through the node operators
    b1 = next(n for n in tree.nodes if n.type.idname == "filter")
    call("node.set", tree="Tone", node=b1.id, values={"Cutoff": 550.0})
    assert _peak_freq(sound_graph.render(tree, 0.4), 450, 700) == pytest.approx(550, abs=5)
    # a WAV of it
    out = call("sound.graph_render", tree="Tone", filepath=str(tmp_path / "bell"))
    data, channels, rate, width, _ = synth.read_wav(out["filepath"])
    assert (channels, rate, width) == (1, 48000, 2) and len(data) == 2 * int(2.5 * 48000)
    # a loop is an error, not a hang
    flt = [n for n in tree.nodes if n.type.idname == "filter"]
    tree.link(flt[0], 0, flt[1], 0)
    tree.link(flt[1], 0, flt[0], 0)
    with pytest.raises(ValueError):
        sound_graph.render(tree)


def test_speakers_and_collisions_play_graphs(ctx, tmp_path):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end, ctx.scene.fps = 1, 48, 24
    ctx.scene.sound = {}
    call("object.add", kind="CAMERA", name="Cam", location=[0, -4, 0])
    ctx.scene.camera = ctx.scene.active
    call("sound.set", auto=False)
    call("sound.graph_new", name="Zap", starter="Laser")
    call("sound.speaker", sound="graph:Zap", frame=1, location=[0, 0, 0])
    with pytest.raises(ValueError):
        call("sound.speaker", sound="graph:Nope")
    ev = call("sound.events")
    assert [e["sound"] for e in ev["events"]] == ["graph:Zap"]
    out = call("sound.mixdown", filepath=str(tmp_path / "zap.wav"))
    assert out["peak"] > 0.05
    with pytest.raises(ValueError):
        call("sound.set", collision_sound="Zap")
    st = call("sound.set", collision_sound="graph:Zap")
    assert st["collision_sound"] == "graph:Zap"
    # undo / save keep the trees (they are scene.node_trees)
    assert scene_audio.settings(ctx.scene)["collision_sound"] == "graph:Zap"
    from easy3d.sim import rigid
    if not rigid.available():
        return
    call("sound.set", auto=True, collision_sound="graph:Zap")
    call("object.add", kind="PLANE", name="Ground")
    call("object.transform_set", scale=[10, 10, 1])
    call("rigidbody.add", type="PASSIVE")
    call("object.add", kind="CUBE", name="Box", location=[0, 0, 1.5])
    call("object.transform_set", scale=[0.3, 0.3, 0.3])
    call("rigidbody.add")
    hits = [e for e in call("sound.events")["events"] if e["kind"] == "collision"]
    assert hits and all(e["sound"] == "graph:Zap" for e in hits)
    assert call("sound.mixdown", filepath=str(tmp_path / "hits.wav"))["peak"] > 0.05
