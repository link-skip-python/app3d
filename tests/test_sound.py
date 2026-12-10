"""Sound: presets, WAV files, the scene's sound events and the mixdown (audio/)."""

import array
import math
import wave

import pytest

from easy3d.audio import scene_audio, synth
from easy3d.core import operators

pytestmark = pytest.mark.skipif(not scene_audio.available(), reason="no native core")


def call(op, **kw):
    return operators.call(op, raise_errors=True, **kw)


def _scene(ctx, end=48):
    for o in list(ctx.scene.objects):
        ctx.scene.objects.remove(o)
    ctx.scene.frame_start, ctx.scene.frame_end, ctx.scene.fps = 1, end, 24
    ctx.scene.sound = {}
    call("scene.frame_set", frame=1)


def _read(path):
    with wave.open(str(path), "rb") as w:
        assert w.getnchannels() == 2 and w.getsampwidth() == 2
        data = array.array("h", w.readframes(w.getnframes()))
        return data, w.getframerate()


def _rms(data, a, b, ch):
    seg = data[2 * a + ch:2 * b:2]
    return math.sqrt(sum(x * x for x in seg) / max(1, len(seg))) / 32768


def test_presets_sound_like_their_material(tmp_path):
    seen = set()
    for name in ("Gunshot", "Explosion", "Glass Break", "Footstep", "Impact Metal", "Impact Wood", "Whoosh"):
        s = synth.generate(name)
        assert len(s) > 1000 and max(abs(x) for x in s) == pytest.approx(0.9, abs=0.01), name
        seen.add(tuple(s[:200]))
    assert len(seen) == 7
    # steel rings on long after wood has stopped knocking
    metal, wood = synth.generate("Impact Metal"), synth.generate("Impact Wood")
    tail = slice(int(0.3 * 48000), int(0.4 * 48000))
    assert synth.loudness(metal[tail]) > synth.loudness(wood[tail] or [0.0]) + 20
    # seeds vary a sound, knobs reshape it
    assert list(synth.generate("Gunshot", seed=2)) != list(synth.generate("Gunshot", seed=3))
    assert len(synth.generate("Gunshot", {"duration": 0.3})) == int(0.3 * 48000)
    out = call("sound.synth_export", preset="Impact Glass", filepath=str(tmp_path / "glass"))
    data, channels, rate, width, is_float = synth.read_wav(out["filepath"])
    assert (channels, rate, width, is_float) == (1, 48000, 2, False) and len(data) == 2 * int(1.4 * 48000)


def test_speaker_mixdown_is_late_and_panned_with_distance(ctx, tmp_path):
    _scene(ctx, 72)
    call("object.add", kind="CAMERA", name="Cam", location=[0, 0, 0])
    cam = ctx.scene.active
    cam.rotation.x = 90          # looking along +Y: its right is +X
    ctx.scene.camera = cam
    call("sound.set", auto=False, reverb=0.0)
    call("sound.speaker", sound="Impact Metal", frame=1, location=[3, 2, 0])       # near, to the right
    call("sound.speaker", sound="Gunshot", frame=1, location=[-340, 30, 0], volume=4)  # ~341 m to the left
    out = call("sound.mixdown", filepath=str(tmp_path / "mix.wav"))
    assert out["events"] == {"speaker": 2} and out["seconds"] == pytest.approx(3.0)
    data, rate = _read(out["filepath"])
    assert len(data) == 2 * 3 * rate
    a = int(0.05 * rate)
    assert _rms(data, 0, a, 1) > 1.5 * _rms(data, 0, a, 0)            # the near one: right ear
    late = int(341.3 / 343 * rate)
    assert _rms(data, late - 4000, late - 2000, 0) < 0.3 * _rms(data, late + 10, late + 2000, 0)   # arrives ~1 s late
    assert _rms(data, late + 10, late + 2000, 0) > 1.5 * _rms(data, late + 10, late + 2000, 1)    # from the left
    with pytest.raises(ValueError):
        call("sound.mixdown", filepath=str(tmp_path / "mix.wav"))


def test_reverb_zone_rings_longer(ctx, tmp_path):
    _scene(ctx, 48)
    call("object.add", kind="CAMERA", name="Cam", location=[0, -3, 0])
    ctx.scene.camera = ctx.scene.active
    call("sound.set", auto=False, reverb=0.0)
    call("sound.speaker", sound="Impact Wood", frame=1, location=[0, 0, 0])
    dry = call("sound.mixdown", filepath=str(tmp_path / "dry.wav"))["filepath"]
    z = call("sound.reverb_zone", room=0.95, damping=0.2, wet=0.8, size=[10, 10, 5], location=[0, 0, 0])
    assert z["bounds"][0][0] == pytest.approx(-10)
    wet = call("sound.mixdown", filepath=str(tmp_path / "wet.wav"))["filepath"]
    (d, rate), (w, _) = _read(dry), _read(wet)
    a, b = int(0.6 * rate), int(1.2 * rate)
    assert _rms(w, a, b, 0) > 10 * max(1e-6, _rms(d, a, b, 0))


def test_simulation_sounds(ctx, tmp_path):
    from easy3d.sim import rigid
    if not rigid.available():
        pytest.skip("no physics")
    _scene(ctx, 36)
    call("object.add", kind="CAMERA", name="Cam", location=[2, -6, 1.5])
    ctx.scene.camera = ctx.scene.active
    call("object.add", kind="PLANE", name="Ground")
    call("object.transform_set", scale=[10, 10, 1])
    call("rigidbody.add", type="PASSIVE")
    call("object.add", kind="CUBE", name="Box", location=[0, 0, 1.5])
    call("object.transform_set", scale=[0.3, 0.3, 0.3])
    call("rigidbody.add")
    call("object.add", kind="CUBE", name="Wall", location=[6, 0, 1])
    call("object.transform_set", scale=[0.1, 2, 1])
    call("object.add", kind="GUN", name="Gun", location=[0, 1, 1])
    call("ballistics.add", aim_at=[6, 1, 1], fire_frame=3)
    call("ballistics.material_set", object="Wall", material="Metal")
    st = call("sound.events")
    assert st["kinds"].get("collision", 0) >= 1           # the box lands
    assert st["kinds"].get("gunshot", 0) >= 1
    kinds = {e["kind"]: e for e in st["events"]}
    assert kinds["gunshot"]["frame"] == pytest.approx(3, abs=0.5)
    assert kinds["impact"]["sound"] == "Impact Metal" and kinds["impact"]["object"] == "Wall"
    out = call("sound.mixdown", filepath=str(tmp_path / "sim.wav"))
    assert out["peak"] > 0.05


def test_crowd_footsteps(ctx):
    from easy3d.core.native import core
    if not hasattr(core, "Crowd"):
        pytest.skip("no native core")
    _scene(ctx, 72)
    call("object.add", kind="CROWD", name="Crowd", location=[0, 0, 0])
    call("crowd.set", object="Crowd", agent_count=4, spawn_radius=3, seed=1)
    st = call("sound.events", limit=500)
    steps = [e for e in st["events"] if e["kind"] == "footstep"]
    # ~1.4 m/s with 0.7 m steps: about two steps a second each
    assert 4 * 2 * 1.5 < len(steps) < 4 * 2 * 3.5, len(steps)


def test_avi_writer_with_sound(tmp_path):
    from easy3d.render import video
    w, h, fps, rate = 32, 24, 24, 48000
    audio = bytes(4 * rate)          # one second of stereo silence
    path = str(tmp_path / "clip.avi")
    wr = video.AviWriter(path, w, h, fps, audio, rate)
    for k in range(24):
        rgba = bytes([k * 10 % 256, 80, 200, 255]) * (w * h)
        wr.add_frame(video.jpeg(rgba, w, h))
    wr.close()
    info = video.read_avi(path)
    assert (info["frames"], info["total"], info["width"], info["height"], info["fps"]) == (24, 24, w, h, fps)
    assert info["audio_bytes"] == len(audio) and info["rate"] == rate and info["streams"] == 2
    assert info["jpeg"][:2] == b"\xff\xd8"
    assert info["index"] == 24 + 24
    if video.ffmpeg():               # FFmpeg reads it back: both streams, the right length
        import subprocess
        out = subprocess.run([video.ffmpeg(), "-v", "error", "-i", path, "-f", "null", "-"], capture_output=True,
                             text=True)
        assert out.returncode == 0 and not out.stderr.strip(), out.stderr




def test_render_video_with_soundtrack(ctx, tmp_path):
    from easy3d.render import video
    _scene(ctx, 6)
    ctx.scene.render.engine = "RASTER"
    call("object.add", kind="CUBE", name="Box")
    call("sound.speaker", sound="Gunshot", frame=2, location=[2, 0, 0])
    try:
        out = call("render.video", filepath=str(tmp_path / "shot.avi"), width=40, height=30, samples=1)
    except RuntimeError as exc:      # no GPU for the raster engine here
        pytest.skip(str(exc))
    assert out["frames"] == 6 and out["sound"]
    info = video.read_avi(out["filepath"])
    assert info["frames"] == 6 and info["audio_bytes"] == int(6 / 24 * 48000) * 4
    with pytest.raises(ValueError):
        call("render.video", filepath=str(tmp_path / "shot.avi"))
    if video.ffmpeg():
        mp4 = call("render.video", filepath=str(tmp_path / "shot.mp4"), width=40, height=30, samples=1)
        assert mp4["bytes"] > 1000
