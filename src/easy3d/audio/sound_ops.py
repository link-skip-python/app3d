"""Sound operators for agents and the UI (audio/scene_audio.py, audio/synth.py)."""

import os

from ..core import events
from ..core.mathutils import Vec3
from ..core.operators import BOOL, INTEGER, NUMBER, STRING, VEC3, described, operator, schema
from . import scene_audio, synth

PRESET = described(STRING, "Sound preset (sound.presets lists them), e.g. Gunshot, Explosion, Impact Metal")


def _obj(ctx, name):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    return obj


def _preset(name):
    if name not in synth.RECIPES:
        raise ValueError(f"Unknown preset {name!r}: {', '.join(sorted(synth.RECIPES))}")
    return name


@operator("sound.presets", "Sound Presets", "The procedural sound-effect presets and the impact materials.",
          params=schema())
def op_presets(ctx):
    return synth.describe()


@operator("sound.set", "Scene Sound",
          "Scene sound settings. auto: sounds from the simulations (gunshots, impacts, collisions, footsteps, "
          "each switchable); volume; the scene's reverb (room 0..1 size, damping 0..1, reverb 0..1 wet); "
          "listener: object to hear from (default: the scene camera); speed_of_sound (m/s; far sounds arrive "
          "late), air_absorption (0 = none), ref_distance (m at full level); normalize (default true) turns a mix "
          "louder than full scale down to fit; collision_sound: 'graph:<sound tree>' plays that tree for every "
          "collision (its Simulation Event's Impulse = how hard; '' = by material; an object's own "
          "props.collision_sound wins).",
          params=schema(auto=BOOL, gunshots=BOOL, impacts=BOOL, collisions=BOOL, footsteps=BOOL, volume=NUMBER,
                        room=NUMBER, damping=NUMBER, reverb=NUMBER, listener=STRING, speed_of_sound=NUMBER,
                        air_absorption=NUMBER, ref_distance=NUMBER, normalize=BOOL, collision_sound=STRING))
def op_set(ctx, **kw):
    st = dict(ctx.scene.sound)
    for key, value in kw.items():
        if value is None:
            continue
        if key in ("auto", "gunshots", "impacts", "collisions", "footsteps", "normalize"):
            st[key] = bool(value)
        elif key == "listener":
            st[key] = str(value)
        elif key == "collision_sound":
            if value:
                from . import sound_graph
                if not str(value).startswith("graph:"):
                    raise ValueError("collision_sound is 'graph:<sound tree>' or ''")
                sound_graph.tree_for(ctx.scene, value)
            st[key] = str(value)
        else:
            lo, hi = {"volume": (0, 4), "room": (0, 1), "damping": (0, 1), "reverb": (0, 2),
                      "speed_of_sound": (1, 100000), "air_absorption": (0, 10), "ref_distance": (0.1, 100)}[key]
            st[key] = max(lo, min(hi, float(value)))
    ctx.scene.sound = st
    events.emit("scene")
    return scene_audio.settings(ctx.scene)


@operator("sound.events", "Sound Events",
          "Every sound in the scene's frame range, in time order: speakers, sequencer clips and the "
          "simulations' gunshots, bullet impacts (by material), collisions and footsteps. Gives counts per "
          "kind and the first `limit` events (frame, kind, preset or file, position, gain).",
          params=schema(limit=INTEGER))
def op_events(ctx, limit=50):
    evs = scene_audio.events(ctx.scene)
    kinds = {}
    for e in evs:
        kinds[e["kind"]] = kinds.get(e["kind"], 0) + 1
    return {"count": len(evs), "kinds": kinds,
            "events": [{"frame": round(e["frame"], 3), "kind": e["kind"], "sound": e.get("graph") or e["preset"] or e["file"],
                        "position": [round(c, 3) for c in e["position"]] if e["position"] else None,
                        "gain": round(e["gain"], 3), "object": e["object"]} for e in evs[:max(0, int(limit))]]}


@operator("sound.mixdown", "Mixdown Audio",
          "Write the scene's soundtrack over the frame range to a WAV file (16-bit stereo, 48 kHz), heard from "
          "the camera: delayed, quieter and duller with distance, panned, with reverb. No silent overwrite "
          "unless overwrite is true.",
          params=schema(["filepath"], filepath=STRING, overwrite=BOOL))
def op_mixdown(ctx, filepath, overwrite=False):
    if not filepath.lower().endswith(".wav"):
        filepath += ".wav"
    return scene_audio.mixdown(ctx.scene, filepath, overwrite)


def _speaker_source(ctx, sound):
    if sound.startswith("graph:"):
        from . import sound_graph
        sound_graph.tree_for(ctx.scene, sound)   # refuse a tree that does not exist
        return sound
    if sound.startswith("synth:"):
        sound = sound[6:]
    if sound in synth.RECIPES:
        return f"synth:{sound}"
    if os.path.isfile(sound):
        synth.read_wav(sound)   # refuse what cannot be read
        return os.path.abspath(sound)
    raise ValueError(f"{sound!r} is neither a preset (sound.presets), a sound graph ('graph:<tree>') nor a WAV file")


@operator("sound.speaker", "Speaker Sound",
          "Make (or set) a speaker: it plays `sound` (a preset name, 'graph:<sound node tree>' or a WAV file path) at `frame` from where "
          "it stands, with volume and pitch. Without `object` a new speaker is added at `location`.",
          params=schema(object=STRING, sound=STRING, frame=NUMBER, volume=NUMBER, pitch=NUMBER, location=VEC3,
                        seed=INTEGER))
def op_speaker(ctx, object=None, sound=None, frame=None, volume=None, pitch=None, location=None, seed=None):
    src = _speaker_source(ctx, sound) if sound is not None else None   # refuse a bad sound before adding anything
    if object is None:
        from ..core.scene import Object
        obj = Object("Speaker", "SPEAKER")
        obj.props.update(sound="synth:Gunshot", volume=1.0)
        obj.location = Vec3(*location) if location is not None else ctx.scene.cursor.copy()
        ctx.scene.link(obj)
    else:
        obj = _obj(ctx, object)
        if obj.type != "SPEAKER":
            raise ValueError(f"{obj.name} is not a speaker")
        if location is not None:
            obj.location = Vec3(*location)
    if src is not None:
        obj.props["sound"] = src
    for key, value in (("frame", frame), ("volume", volume), ("pitch", pitch)):
        if value is not None:
            obj.props[key] = float(value)
    if seed is not None:
        obj.props["seed"] = int(seed)
    events.emit("scene")
    return {"object": obj.name, "sound": obj.props.get("sound"), "frame": obj.props.get("frame", ctx.scene.frame_start),
            "volume": obj.props.get("volume", 1.0), "pitch": obj.props.get("pitch", 1.0)}


@operator("sound.reverb_zone", "Reverb Zone",
          "Make an object a reverb zone: sounds inside its bounding box ring with its own reverb (room 0..1, "
          "damping 0..1, wet 0..1): a hall, a tunnel, a small room. Without `object` an empty zone of "
          "half-size `size` is added at `location`. remove=true makes it an ordinary object again.",
          params=schema(object=STRING, room=NUMBER, damping=NUMBER, wet=NUMBER, size=VEC3, location=VEC3, remove=BOOL))
def op_reverb_zone(ctx, object=None, room=None, damping=None, wet=None, size=None, location=None, remove=False):
    if object is None:
        from ..core.scene import Object
        obj = Object("Reverb Zone", "EMPTY")
        obj.location = Vec3(*location) if location is not None else ctx.scene.cursor.copy()
        ctx.scene.link(obj)
    else:
        obj = _obj(ctx, object)
    if remove:
        obj.props.pop("reverb_zone", None)
        events.emit("scene")
        return {"object": obj.name, "removed": True}
    z = dict(obj.props.get("reverb_zone") or {"room": 0.8, "damping": 0.4, "wet": 0.5})
    for key, value in (("room", room), ("damping", damping), ("wet", wet)):
        if value is not None:
            z[key] = max(0.0, min(1.0, float(value)))
    obj.props["reverb_zone"] = z
    if size is not None:
        obj.props["zone_size"] = [abs(float(c)) for c in size]
    events.emit("scene")
    lo, hi = scene_audio._zone_box(obj)
    return {"object": obj.name, "reverb": z, "bounds": [list(lo), list(hi)]}


@operator("sound.synth_export", "Export Sound Effect",
          "Synthesize one preset to a WAV file (mono 16-bit 48 kHz). Knobs scale the preset: duration (s), "
          "pitch, noise, punch, decay; seed gives a variation.",
          params=schema(["preset", "filepath"], preset=PRESET, filepath=STRING, duration=NUMBER, pitch=NUMBER,
                        noise=NUMBER, punch=NUMBER, decay=NUMBER, seed=INTEGER, overwrite=BOOL))
def op_synth_export(ctx, preset, filepath, duration=None, pitch=None, noise=None, punch=None, decay=None, seed=1,
                    overwrite=False):
    _preset(preset)
    path = os.path.abspath(filepath if filepath.lower().endswith(".wav") else filepath + ".wav")
    if os.path.exists(path) and not overwrite:
        raise ValueError(f"{path} exists (overwrite=true replaces it)")
    knobs = {k: v for k, v in (("duration", duration), ("pitch", pitch), ("noise", noise), ("punch", punch),
                                ("decay", decay)) if v is not None}
    samples = synth.generate(preset, knobs, seed)
    if samples is None:
        raise RuntimeError("Sound needs the native core")
    synth.write_wav(path, samples)
    return {"filepath": path, "seconds": round(len(samples) / synth.SAMPLE_RATE, 3),
            "loudness_dbfs": round(synth.loudness(samples), 1)}




# -- sound node graphs ----------------------------------------------------------------------------
GRAPH = described(STRING, "Sound node tree key in scene.node_trees (default 'SOUND')")


@operator("sound.graph_new", "New Sound Graph",
          "Create a Sound node tree (a small synthesizer: Oscillator, Noise, Envelope, Filter, Mix, Math, Delay, "
          "Distortion -> Sound Output), optionally from a starter: Noise Hit, Bell, Laser, Kick Drum, Wind, "
          "Engine Hum. Edit it with node.add / node.link / node.set (tree=<name>); play it with "
          "sound.speaker(sound='graph:<name>') or scene-wide for collisions with sound.set(collision_sound=...).",
          params=schema(["name"], name=STRING, starter=STRING, replace=BOOL))
def op_graph_new(ctx, name, starter=None, replace=False):
    from ..materials.nodes import NodeTree, default_tree
    from . import sound_graph
    trees = ctx.scene.node_trees
    if name in trees and not replace:
        raise ValueError(f"A node tree named {name!r} exists (replace=true rebuilds it)")
    if name in trees and trees[name].tree_type != "SOUND":
        raise ValueError(f"{name!r} is not a sound tree")
    tree = trees.get(name) or NodeTree("SOUND", name)
    if starter:
        sound_graph.starter(tree, starter)
    else:
        fresh = default_tree("SOUND")
        tree.nodes, tree.links = fresh.nodes, fresh.links
    trees[name] = tree
    events.emit("nodes")
    return {"tree": name, "nodes": [n.type.idname for n in tree.nodes], "duration": sound_graph.duration(tree)}


@operator("sound.graph_starters", "Sound Graph Starters", "The starter sound graphs and every sound node's "
          "socket defaults and settings.", undo=False)
def op_graph_starters(ctx):
    from . import sound_graph
    return {"starters": sorted(sound_graph.STARTERS), "defaults": sound_graph.DEFAULTS,
            "settings": sound_graph.SETTINGS}


@operator("sound.graph_render", "Render Sound Graph",
          "Render a Sound node tree: its length, peak and loudness, and a WAV file when filepath is given. "
          "impulse (0..1) is what its Simulation Event node reports.",
          params=schema(tree=GRAPH, filepath=STRING, impulse=NUMBER, duration=NUMBER, overwrite=BOOL), undo=False)
def op_graph_render(ctx, tree=None, filepath=None, impulse=1.0, duration=None, overwrite=False):
    from . import sound_graph
    key, t = sound_graph.tree_for(ctx.scene, "graph:" + (tree or ""))
    samples = sound_graph.render(t, duration, impulse)
    if samples is None:
        raise RuntimeError("Sound needs the native core")
    out = {"tree": key, "seconds": round(len(samples) / sound_graph.SAMPLE_RATE, 3),
           "peak": round(max((abs(v) for v in samples), default=0.0), 3),
           "loudness_dbfs": round(synth.loudness(samples), 1)}
    if filepath:
        path = os.path.abspath(filepath if filepath.lower().endswith(".wav") else filepath + ".wav")
        if os.path.exists(path) and not overwrite:
            raise ValueError(f"{path} exists (overwrite=true replaces it)")
        synth.write_wav(path, samples)
        out["filepath"] = path
    return out
