"""Sound node trees (scene.node_trees, type SOUND) rendered to audio.

A tree is a small synthesizer: Oscillator (sine / square / saw / triangle, band-limited), Noise
(white / pink / brown), Envelope (ADSR, gate open for ``hold`` s), Filter (low / high / band-pass,
resonant), Mix, Math, Delay (echo) and Distortion, ending in Sound Output (``duration`` s,
``level`` NORMALIZE or RAW). Any output can drive any input, sample by sample: an oscillator
into another's Frequency is FM, an envelope into a filter's Cutoff is a sweep. The Simulation
Event node gives a one-sample Trigger (strike a resonant band-pass with it for a ringing tone)
and the Impulse of the event that plays the sound (how hard a collision was, 0..1).

Speakers and sequencer clips play a tree with ``sound="graph:<tree key>"``; scene.sound
``collision_sound="graph:<key>"`` makes every rigid-body collision use one. The DSP itself is
C++ (core.render_sound_graph)."""

from __future__ import annotations

import array

from ..core.native import core

SAMPLE_RATE = 48000

# node idname -> renderer kind, and its inputs in the renderer's order
KINDS = {
    "oscillator": "oscillator", "noise": "noise", "envelope": "envelope", "filter": "filter",
    "mix_audio": "mix", "sound_math": "math", "delay": "delay", "distortion": "distortion",
    "sim_event": "event", "sound_output": "output",
}

# values of unlinked sockets
DEFAULTS = {
    "oscillator": {"Frequency": 440.0, "Amplitude": 0.5},
    "noise": {"Amplitude": 0.5},
    "envelope": {"Audio": 1.0, "Attack": 0.005, "Decay": 0.25, "Sustain": 0.0, "Release": 0.2},
    "filter": {"Audio": 0.0, "Cutoff": 2000.0, "Resonance": 0.2},
    "mix_audio": {"A": 0.0, "B": 0.0, "Fac": 0.5},
    "sound_math": {"A": 0.0, "B": 0.0, "C": 0.0},
    "delay": {"Audio": 0.0, "Time": 0.25, "Feedback": 0.35, "Mix": 0.4},
    "distortion": {"Audio": 0.0, "Drive": 0.3},
    "sound_output": {"Audio": 0.0},
}

# settings that are not sockets (lower-case keys in Node.values): choices, or a number's default
SETTINGS = {
    "oscillator": {"waveform": ["SINE", "SQUARE", "SAW", "TRIANGLE"]},
    "noise": {"color": ["WHITE", "PINK", "BROWN"], "seed": 1.0},
    "envelope": {"hold": 0.25},
    "filter": {"type": ["LOWPASS", "HIGHPASS", "BANDPASS"]},
    "sound_math": {"operation": ["MULTIPLY", "ADD", "SUBTRACT", "DIVIDE", "MINIMUM", "MAXIMUM", "ABSOLUTE",
                                 "MULTIPLY_ADD"]},
    "distortion": {"mode": ["SOFT", "HARD", "FOLD"]},
    "sound_output": {"duration": 1.0, "level": ["NORMALIZE", "RAW"]},
}
_MODE_KEY = {"oscillator": "waveform", "noise": "color", "filter": "type", "sound_math": "operation",
             "distortion": "mode", "sound_output": "level"}


def available():
    return core is not None and hasattr(core, "render_sound_graph")


def _setting(node, key):
    default = SETTINGS.get(node.type.idname, {}).get(key)
    v = node.values.get(key, default[0] if isinstance(default, list) else default)
    return v


def output_node(tree):
    return next((n for n in tree.nodes if n.type.idname == "sound_output"), None)


def duration(tree):
    out = output_node(tree)
    return max(0.01, min(600.0, float(_setting(out, "duration")))) if out is not None else 1.0


def compile_tree(tree):
    """The renderer's node list for everything the Sound Output hears, in dependency order."""
    out = output_node(tree)
    if out is None:
        raise ValueError(f"Sound tree {tree.name!r} has no Sound Output node")
    links = {(l.to_node.id, l.to_socket): (l.from_node, l.from_socket) for l in tree.links}
    order, index, active = [], {}, set()

    def visit(node):
        if node.id in index:
            return index[node.id]
        if node.id in active:
            raise ValueError(f"Node loop at {node.type.label}")
        kind = KINDS.get(node.type.idname)
        if kind is None:
            raise ValueError(f"No sound node {node.type.idname}")
        active.add(node.id)
        ins = []
        for i, (name, _kind) in enumerate(node.type.inputs):
            link = links.get((node.id, i))
            if link is not None:
                ins.append((visit(link[0]), int(link[1])))
            else:
                v = node.values.get(name, DEFAULTS.get(node.type.idname, {}).get(name, 0.0))
                try:
                    ins.append(float(v))
                except (TypeError, ValueError):
                    ins.append(0.0)
        active.discard(node.id)
        mode = str(_setting(node, _MODE_KEY[node.type.idname])) if node.type.idname in _MODE_KEY else ""
        hold = float(_setting(node, "hold")) if node.type.idname == "envelope" else 0.25
        seed = int(float(_setting(node, "seed"))) & 0xFFFFFFFF if node.type.idname == "noise" else 1
        index[node.id] = len(order)
        order.append((kind, mode, hold, seed, ins))
        return index[node.id]

    visit(out)
    return order


def render(tree, seconds=None, impulse=1.0, rate=SAMPLE_RATE):
    """Mono float samples (array of float) of a sound tree, or None without the native core."""
    if not available():
        return None
    nodes = compile_tree(tree)
    data = core.render_sound_graph(nodes, float(seconds if seconds is not None else duration(tree)), int(rate),
                                   float(impulse))
    a = array.array("f")
    a.frombytes(data)
    return a


def tree_for(scene, source):
    """The tree a "graph:<key>" sound source names (bare "graph:" = the default SOUND tree)."""
    key = str(source)[6:] or "SOUND"
    tree = (getattr(scene, "node_trees", None) or {}).get(key)
    if tree is None or tree.tree_type != "SOUND":
        raise ValueError(f"No sound node tree {key!r}")
    return key, tree


# -- starter graphs -------------------------------------------------------------------------

def _build(tree, spec):
    """spec: (nodes [(name, idname, x, y, values)], links [(from, socket, to, socket)], seconds)."""
    nodes, links, seconds = spec
    tree.nodes, tree.links = [], []
    by = {}
    for name, idname, x, y, values in nodes:
        n = tree.add_node(idname, x, y)
        n.values.update(values)
        by[name] = n
    for a, sa, b, sb in links:
        tree.link(by[a], sa, by[b], sb)
    out = output_node(tree)
    if out is not None:
        out.values["duration"] = seconds
    return tree


STARTERS = {
    "Noise Hit": ([("noise", "noise", -420, 60, {"color": "WHITE"}),
                   ("env", "envelope", -180, 0, {"Decay": 0.25, "hold": 0.3}),
                   ("flt", "filter", 60, 0, {"Cutoff": 2500.0}),
                   ("out", "sound_output", 300, 0, {})],
                  [("noise", 0, "env", 0), ("env", 0, "flt", 0), ("flt", 0, "out", 0)], 0.6),
    "Bell": ([("ev", "sim_event", -560, 0, {}),
              ("b1", "filter", -300, 120, {"Cutoff": 660.0, "Resonance": 0.9996, "type": "BANDPASS"}),
              ("b2", "filter", -300, -40, {"Cutoff": 1782.0, "Resonance": 0.9992, "type": "BANDPASS"}),
              ("b3", "filter", -300, -200, {"Cutoff": 3267.0, "Resonance": 0.9985, "type": "BANDPASS"}),
              ("m1", "mix_audio", -40, 60, {"Fac": 0.35}),
              ("m2", "mix_audio", 180, 0, {"Fac": 0.2}),
              ("out", "sound_output", 400, 0, {})],
             [("ev", 0, "b1", 0), ("ev", 0, "b2", 0), ("ev", 0, "b3", 0), ("b1", 0, "m1", 0), ("b2", 0, "m1", 1),
              ("m1", 0, "m2", 0), ("b3", 0, "m2", 1), ("m2", 0, "out", 0)], 2.5),
    "Laser": ([("sweep", "envelope", -560, 120, {"Audio": 2400.0, "Attack": 0.0001, "Decay": 0.35, "Sustain": 0.1,
                                                  "hold": 0.4}),
               ("base", "sound_math", -320, 120, {"B": 180.0, "operation": "ADD"}),
               ("osc", "oscillator", -80, 60, {"waveform": "SQUARE", "Amplitude": 0.6}),
               ("amp", "envelope", 160, 0, {"Attack": 0.002, "Decay": 0.3, "hold": 0.35, "Release": 0.05}),
               ("echo", "delay", 380, 0, {"Time": 0.09, "Feedback": 0.3, "Mix": 0.35}),
               ("out", "sound_output", 600, 0, {})],
              [("sweep", 0, "base", 0), ("base", 0, "osc", 0), ("osc", 0, "amp", 0), ("amp", 0, "echo", 0),
               ("echo", 0, "out", 0)], 0.7),
    "Kick Drum": ([("pitch", "envelope", -560, 120, {"Audio": 110.0, "Attack": 0.0001, "Decay": 0.12, "hold": 0.5}),
                   ("base", "sound_math", -320, 120, {"B": 45.0, "operation": "ADD"}),
                   ("osc", "oscillator", -80, 60, {"Amplitude": 1.0}),
                   ("amp", "envelope", 160, 0, {"Attack": 0.001, "Decay": 0.45, "hold": 0.5, "Release": 0.05}),
                   ("drive", "distortion", 380, 0, {"Drive": 0.25}),
                   ("out", "sound_output", 600, 0, {})],
                  [("pitch", 0, "base", 0), ("base", 0, "osc", 0), ("osc", 0, "amp", 0), ("amp", 0, "drive", 0),
                   ("drive", 0, "out", 0)], 0.6),
    "Wind": ([("noise", "noise", -560, 60, {"color": "PINK", "Amplitude": 1.0}),
              ("lfo", "oscillator", -560, -120, {"Frequency": 0.25, "Amplitude": 500.0}),
              ("cut", "sound_math", -320, -120, {"B": 800.0, "operation": "ADD"}),
              ("flt", "filter", -80, 0, {"Resonance": 0.6, "type": "BANDPASS"}),
              ("env", "envelope", 160, 0, {"Attack": 1.0, "Decay": 1.0, "Sustain": 1.0, "hold": 5.0, "Release": 1.5}),
              ("out", "sound_output", 400, 0, {})],
             [("lfo", 0, "cut", 0), ("noise", 0, "flt", 0), ("cut", 0, "flt", 1), ("flt", 0, "env", 0),
              ("env", 0, "out", 0)], 6.0),
    "Engine Hum": ([("osc", "oscillator", -560, 60, {"waveform": "SAW", "Frequency": 55.0, "Amplitude": 0.8}),
                    ("sub", "oscillator", -560, -100, {"waveform": "SQUARE", "Frequency": 27.5, "Amplitude": 0.4}),
                    ("mix", "mix_audio", -320, 0, {"Fac": 0.4}),
                    ("flt", "filter", -80, 0, {"Cutoff": 420.0, "Resonance": 0.4}),
                    ("drive", "distortion", 160, 0, {"Drive": 0.2}),
                    ("out", "sound_output", 400, 0, {})],
                   [("osc", 0, "mix", 0), ("sub", 0, "mix", 1), ("mix", 0, "flt", 0), ("flt", 0, "drive", 0),
                    ("drive", 0, "out", 0)], 3.0),
}


def starter(tree, name):
    if name not in STARTERS:
        raise ValueError(f"No starter sound graph {name!r}; starters: {sorted(STARTERS)}")
    return _build(tree, STARTERS[name])
