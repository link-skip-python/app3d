"""A scene's soundtrack: every sound placed in time and space, mixed as the camera hears it.

Sounds come from
* Speakers (object.add kind=SPEAKER): props ``sound`` ("synth:<preset>", "graph:<sound node tree>" or a WAV file),
  ``volume``, ``pitch``, ``frame`` (when it starts; default the first frame).
* The Sound Maker's sequencer tracks: clips at their frames, not placed in space.
* The simulations, automatically (``scene.sound["auto"]``): every shot, bullet impact (by the
  material hit: steel rings, wood knocks, glass shatters, plus a whine when it ricochets), rigid
  body and ragdoll collision (louder and lower for bigger, faster hits) and the footsteps of
  walking humans and crowds.

The listener is the scene camera (or ``scene.sound["listener"]``) following its animation.
Sounds arrive late from far away (343 m/s), fall off with distance, lose their treble in the
air and are panned left / right. Each plays into a reverb: the scene's (``room``, ``damping``,
``reverb``) or that of the reverb zone it is in (``sound.reverb_zone``: an object whose bounding
box is a room with its own reverb).
"""

import math
import os
import wave

from ..core import anim
from ..core import busy
from ..core.native import core
from . import synth

SETTINGS = {
    "auto": True,              # sounds from the simulations
    "gunshots": True,
    "impacts": True,
    "collisions": True,
    "footsteps": True,
    "volume": 1.0,
    "room": 0.45,              # the scene's own reverb (outdoors: small wet)
    "damping": 0.5,
    "reverb": 0.18,
    "listener": "",            # object to hear from; default the scene camera
    "speed_of_sound": 343.0,
    "air_absorption": 1.0,
    "ref_distance": 2.0,
    "rate": 48000,
    "normalize": True,         # turn a mix louder than full scale down instead of limiting it hard
    "collision_sound": "",     # "graph:<sound tree>" for every collision (else by material; per object: props)
}


def settings(scene):
    return {**SETTINGS, **(getattr(scene, "sound", None) or {})}


def available():
    return core is not None and hasattr(core, "Mixer")


def _t(scene, frame):
    return (float(frame) - scene.frame_start) / float(scene.fps)


def listener(scene):
    name = settings(scene)["listener"]
    if name:
        return next((o for o in scene.objects if o.name == name), None)
    cam = getattr(scene, "camera", None)   # the render camera (render/pathtracer.py scene_camera)
    if cam is not None and cam in scene.objects:
        return cam
    return next((o for o in scene.objects if o.type == "CAMERA"), None)


# -- reverb zones ------------------------------------------------------------------------------------
def zones(scene):
    return [o for o in scene.objects if o.props.get("reverb_zone")]


def _zone_box(o):
    """World-space axis-aligned box (lo, hi) of a zone: its mesh bounds, or props size (half extents)."""
    m = o.matrix_world()
    if o.type == "MESH" and o.data is not None and o.data.verts:
        pts = [m.transform3(v) for v in o.data.verts]
    else:
        hx, hy, hz = o.props.get("zone_size", (5.0, 5.0, 3.0))
        pts = [m.transform3((sx * hx, sy * hy, sz * hz)) for sx in (-1, 1) for sy in (-1, 1) for sz in (-1, 1)]
    lo = tuple(min(p[i] for p in pts) for i in range(3))
    hi = tuple(max(p[i] for p in pts) for i in range(3))
    return lo, hi


def zone_at(scene, pos, boxes=None):
    """The smallest reverb zone around a point, or None."""
    best, best_v = None, None
    for o, (lo, hi) in (boxes if boxes is not None else [(z, _zone_box(z)) for z in zones(scene)]):
        if all(lo[i] <= pos[i] <= hi[i] for i in range(3)):
            v = (hi[0] - lo[0]) * (hi[1] - lo[1]) * (hi[2] - lo[2])
            if best_v is None or v < best_v:
                best, best_v = o, v
    return best


# -- events --------------------------------------------------------------------------------------------
def _size(obj):
    if obj is None or obj.type != "MESH" or obj.data is None or not obj.data.verts:
        return 0.5
    vs = obj.data.verts
    ext = [(max(v[i] for v in vs) - min(v[i] for v in vs)) * abs(obj.scale[i]) for i in range(3)]
    return max(0.05, math.sqrt(sum(e * e for e in ext)))


def events(scene, upto=None):
    """Every sound of the scene up to frame `upto` (default the last frame), in time order:
    [{frame, time, kind, preset | file, knobs, seed, position (None = not in space), gain, pitch,
    object}]."""
    st = settings(scene)
    end = int(scene.frame_end if upto is None else min(int(upto), scene.frame_end))
    out = []

    def add(kind, frame, gain, position=None, preset=None, file=None, pitch=1.0, seed=1, knobs=None, obj=None,
            graph=None, impulse=1.0):
        if frame > end + 1e-6 or gain <= 0:
            return
        if file and str(file).startswith("graph:"):
            graph, file = str(file), None
        out.append({"frame": float(frame), "time": _t(scene, frame), "kind": kind, "preset": preset, "file": file,
                    "graph": graph, "impulse": float(impulse),
                    "knobs": dict(knobs or {}), "seed": int(seed), "position": tuple(position) if position else None,
                    "gain": float(gain), "pitch": float(pitch), "object": getattr(obj, "name", obj)})

    for o in scene.objects:   # speakers
        if o.type != "SPEAKER" or not o.visible:
            continue
        src = str(o.props.get("sound", ""))
        if not src:
            continue
        frame = float(o.props.get("frame", scene.frame_start))
        kw = dict(position=tuple(o.location), pitch=float(o.props.get("pitch", 1.0)), obj=o)
        if src.startswith("synth:"):
            add("speaker", frame, float(o.props.get("volume", 1.0)), preset=src[6:], seed=int(o.props.get("seed", 1)), **kw)
        else:
            add("speaker", frame, float(o.props.get("volume", 1.0)), file=src, **kw)

    seq = getattr(scene, "sequencer", None)
    if seq is not None:
        solo = any(t.solo for t in seq.tracks)
        for t in seq.tracks:
            if t.muted or (solo and not t.solo):
                continue
            for c in t.clips:
                src = c.source or ""
                gain = float(c.volume) * float(t.volume)
                if src.startswith("synth:"):
                    add("clip", c.start_frame, gain, preset=src[6:], obj=c.name)
                elif src:
                    add("clip", c.start_frame, gain, file=src, obj=c.name)

    if st["auto"]:
        from ..sim import ballistics, rigid
        shots = hits = cols = []
        if rigid.available() and rigid.active(scene):
            shots, hits, cols = rigid.world(scene).sound_events(scene, end)
        if st["gunshots"]:
            for k, s in enumerate(shots):
                g = s["gun"]
                rifle = str(g.props.get("gun_model", "")).upper() == "RIFLE"
                add("gunshot", s["frame"], 1.0, s["position"], "Rifle Shot" if rifle else "Gunshot",
                    seed=k % 6 + 1, obj=g)
        if st["impacts"]:
            for k, h in enumerate(hits):
                e = float(h.get("energy", 300.0))
                gain = max(0.15, min(1.2, (e / 400.0) ** 0.3))
                add("impact", h["frame"], gain, h["position"], synth.impact_preset(h.get("material")),
                    pitch=max(0.7, min(1.3, 1.15 - 0.1 * math.log10(max(1.0, e / 50.0)))), seed=k % 8 + 1,
                    obj=h.get("object"))
                if h.get("ricochet"):
                    add("ricochet", h["frame"] + 0.5, 0.55, h["position"], "Ricochet", seed=k % 5 + 1,
                        pitch=0.85 + 0.3 * ((k * 0.618) % 1.0), obj=h.get("object"))
        if st["collisions"]:
            for k, c in enumerate(cols):
                o = c["object"]
                speed = float(c["speed"])
                if o.type == "HUMAN":
                    preset, pitch = "Body Fall", 1.0
                else:
                    preset = synth.impact_preset(ballistics.ballistic_material(o))
                    pitch = max(0.45, min(2.0, (0.5 / _size(o)) ** 0.35))
                graph = str(o.props.get("collision_sound") or st["collision_sound"] or "")
                add("collision", c["frame"], max(0.05, min(1.2, speed / 6.0)), c["position"], preset, pitch=pitch,
                    seed=k % 8 + 1, obj=o, graph=graph if graph.startswith("graph:") else None,
                    impulse=max(0.0, min(1.0, speed / 6.0)))
        if st["footsteps"]:
            from ..sim import crowd
            for k, f in enumerate(crowd.footsteps(scene, end)):
                add("footstep", f["frame"], 0.22 * max(0.4, min(1.6, f["speed"] / 1.4)), f["position"], "Footstep",
                    pitch=0.9 + 0.2 * ((k * 0.381) % 1.0), seed=k % 10 + 1, obj=f["object"])
    out.sort(key=lambda e: e["time"])
    return out


# -- mixing --------------------------------------------------------------------------------------------
def build_mixer(scene, upto=None):
    """A core.Mixer loaded with the scene's sounds, its listener path and reverbs; (mixer, events)."""
    if not available():
        raise RuntimeError("Sound needs the native core")
    st = settings(scene)
    mx = core.Mixer(int(st["rate"]))
    mx.speed_of_sound = float(st["speed_of_sound"])
    mx.air_absorption = float(st["air_absorption"])
    mx.ref_distance = float(st["ref_distance"])
    mx.master = float(st["volume"])
    # listener: the camera's path, a sample per frame
    lis = listener(scene)
    times, pos, right = [], [], []
    if lis is not None:
        for f in range(int(scene.frame_start), int(scene.frame_end) + 1):
            busy.tick("Mixing the soundtrack")
            m = anim.matrix_at(lis, f) if anim.moves(lis) else lis.matrix_world()
            times.append(_t(scene, f))
            pos += [m.m[3], m.m[7], m.m[11]]
            right += [m.m[0], m.m[4], m.m[8]]
            if not anim.moves(lis):
                break
        mx.set_listener(times, pos, right)
    scene_bus = mx.add_bus(float(st["room"]), float(st["damping"]), 1.0, 1.0)
    boxes = [(z, _zone_box(z)) for z in zones(scene)]
    zone_bus = {}
    for z, _ in boxes:
        zs = z.props["reverb_zone"] if isinstance(z.props["reverb_zone"], dict) else {}
        zone_bus[z] = (mx.add_bus(float(zs.get("room", 0.8)), float(zs.get("damping", 0.4)), 1.0, 1.0),
                       float(zs.get("wet", 0.5)))
    sounds = {}
    evs = events(scene, upto)
    for e in evs:
        if e.get("graph"):
            key = ("graph", e["graph"], round(e["impulse"], 2))
            if key not in sounds:
                sounds[key] = _render_graph(mx, scene, e["graph"], e["impulse"], int(st["rate"]))
        elif e["file"]:
            key = ("file", e["file"])
            if key not in sounds:
                sounds[key] = _load_file(mx, e["file"])
        else:
            key = (e["preset"], tuple(sorted(e["knobs"].items())), e["seed"])
            if key not in sounds:
                sounds[key] = mx.synth(synth.params(e["preset"], e["knobs"], e["seed"]))
        sid = sounds[key]
        if sid is None:
            continue
        spatial = e["position"] is not None
        bus, send = scene_bus, float(st["reverb"]) * (1.0 + 2.0 * synth.PRESETS.get(e["preset"] or "", {}).get("reverb", 0.2))
        if spatial and boxes:
            z = zone_at(scene, e["position"], boxes)
            if z is not None:
                bus, send = zone_bus[z]
        x, y, zc = e["position"] if spatial else (0.0, 0.0, 0.0)
        mx.add_event(sid, e["time"], x, y, zc, e["gain"], e["pitch"], bus, send, spatial)
    return mx, evs


def _render_graph(mx, scene, source, impulse, rate):
    from . import sound_graph
    try:
        _, tree = sound_graph.tree_for(scene, source)
        samples = sound_graph.render(tree, impulse=impulse, rate=rate)
    except ValueError:
        return None
    return None if samples is None else mx.add_sound(samples.tobytes())


def _load_file(mx, path):
    try:
        data, channels, rate, width, is_float = synth.read_wav(path)
    except (OSError, ValueError):
        from ..core import log
        log.warn(f"Sound: cannot read {path} (WAV files only)")
        return None
    return mx.add_pcm(data, channels, rate, width, is_float)


def duration(scene):
    return (scene.frame_end - scene.frame_start + 1) / float(scene.fps)


def mixdown(scene, path, overwrite=False):
    """Write the scene's soundtrack (frame range) as a 16-bit stereo WAV. Returns a summary."""
    path = os.path.abspath(str(path))
    if os.path.exists(path) and not overwrite:
        raise ValueError(f"{path} exists (overwrite=true replaces it)")
    mx, evs = build_mixer(scene)
    norm = bool(settings(scene)["normalize"])
    pcm, peak = mx.render_pcm16(duration(scene), norm)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(mx.rate)
        w.writeframes(pcm)
    kinds = {}
    for e in evs:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    return {"filepath": path, "seconds": round(duration(scene), 3), "rate": mx.rate, "events": kinds,
            "peak": round(peak, 3), "normalized": norm and peak > 1.0, "clipped": not norm and peak > 1.0}


def render_pcm(scene):
    """(interleaved stereo 16-bit PCM of the frame range, rate) for playback and video files."""
    mx, _ = build_mixer(scene)
    pcm, _ = mx.render_pcm16(duration(scene), bool(settings(scene)["normalize"]))
    return pcm, mx.rate
