"""Procedural sound effects (native synthesizer: cpp/src/audio.cpp).

Each preset is a recipe of synth layers (noise burst, body punch, struck modes, a gliding
whine, a whoosh, crackle, glass shards). The six knobs the Sound Maker shows (duration, pitch,
noise, punch, decay, reverb) scale a recipe: ``decay`` stretches every decay time, ``noise`` and
``punch`` scale those layers, ``reverb`` is the send to the room when the sound plays in a scene.

Impacts have one recipe per material (``impact_preset``), so a bullet hitting steel rings, wood
knocks, glass shatters and concrete cracks; heavier, faster hits play lower and louder.
"""

import array
import math
import wave

from ..core.native import core

SAMPLE_RATE = 48000


def _metal(base, t60):
    ratios = (1.0, 2.76, 5.40, 8.93, 13.34, 19.0)
    return [(base * r, t60 / (1 + 0.35 * k), 1.0 / (1 + 0.6 * k)) for k, r in enumerate(ratios)]


# recipe: SynthParams fields. "decay_ref" is the decay the knob's 1.0 stands for.
RECIPES = {
    "Gunshot": dict(duration=0.9, noise=1.0, noise_attack=0.0004, noise_decay=0.22, brightness=0.85, resonance=0.1,
                    punch=0.9, punch_freq=55, punch_decay=0.12, crackle=0.15, crackle_rate=40, drive=0.6),
    "Rifle Shot": dict(duration=1.3, noise=1.0, noise_attack=0.0002, noise_decay=0.35, brightness=0.95, resonance=0.05,
                       punch=1.0, punch_freq=45, punch_decay=0.16, sweep=0.15, sweep_from=3200, sweep_to=1800,
                       crackle=0.25, crackle_rate=60, drive=0.8),
    "Impact": dict(duration=0.4, noise=0.6, noise_decay=0.08, brightness=0.5, punch=0.6, punch_freq=90,
                   punch_decay=0.06, modes=[(180, 0.08, 1.0), (410, 0.05, 0.5)], click=0.4),
    "Ricochet": dict(duration=0.75, noise=0.25, noise_decay=0.04, brightness=0.9, sweep=1.0, sweep_from=2600,
                     sweep_to=700, vibrato=0.04, click=0.5, modes=[(2900, 0.05, 0.4)]),
    "Explosion": dict(duration=3.0, noise=1.0, noise_attack=0.003, noise_decay=1.6, brightness=0.45,
                      resonance=0.15, punch=1.0, punch_freq=32, punch_decay=0.6, crackle=0.45, crackle_rate=90,
                      drive=0.9),
    "Glass Break": dict(duration=1.4, noise=0.5, noise_decay=0.12, brightness=0.95, click=0.8,
                        modes=[(1900, 0.5, 0.6), (4400, 0.35, 0.4), (7100, 0.25, 0.3)], shards=0.9,
                        shard_count=40, shard_freq=3600, shard_spread=0.8),
    "Whoosh": dict(duration=0.8, whoosh=1.0),
    "Footstep": dict(duration=0.22, noise=0.7, noise_attack=0.002, noise_decay=0.06, brightness=0.45, punch=0.5,
                     punch_freq=70, punch_decay=0.04, click=0.2, modes=[(140, 0.05, 0.6)]),
    "Body Fall": dict(duration=0.6, noise=0.5, noise_attack=0.003, noise_decay=0.12, brightness=0.3, punch=1.0,
                      punch_freq=48, punch_decay=0.18, modes=[(95, 0.12, 0.8)], click=0.1),
    "Debris": dict(duration=1.5, noise=0.25, noise_decay=0.1, brightness=0.6, crackle=0.8, crackle_rate=50,
                   shards=0.35, shard_count=18, shard_freq=1400, shard_spread=1.1),
    "Custom": dict(duration=1.0, noise=0.5, noise_decay=0.3, punch=0.5, punch_decay=0.15),
}

# per material: what a hit on it sounds like (ballistics materials and guessed ones)
MATERIAL_RECIPES = {
    "Metal": dict(duration=1.4, noise=0.3, noise_decay=0.05, brightness=0.9, click=0.9, modes=_metal(820, 1.1)),
    "Wood": dict(duration=0.45, noise=0.45, noise_decay=0.05, brightness=0.45, punch=0.5, punch_freq=110,
                 punch_decay=0.05, click=0.5, modes=[(260, 0.09, 1.0), (590, 0.06, 0.6), (1150, 0.04, 0.35)]),
    "Glass": RECIPES["Glass Break"],
    "Concrete": dict(duration=0.5, noise=1.0, noise_attack=0.0005, noise_decay=0.07, brightness=0.6, punch=0.5,
                     punch_freq=80, punch_decay=0.05, crackle=0.4, crackle_rate=120, click=0.6,
                     modes=[(150, 0.04, 0.5)]),
    "Brick": dict(duration=0.5, noise=0.9, noise_decay=0.08, brightness=0.5, punch=0.6, punch_freq=75,
                  punch_decay=0.06, crackle=0.5, crackle_rate=100, click=0.5, modes=[(190, 0.05, 0.5)]),
    "Drywall": dict(duration=0.4, noise=0.8, noise_decay=0.06, brightness=0.35, punch=0.7, punch_freq=95,
                    punch_decay=0.05, crackle=0.3, crackle_rate=60, modes=[(120, 0.06, 0.6)]),
    "Flesh": dict(duration=0.35, noise=0.4, noise_decay=0.04, brightness=0.2, punch=1.0, punch_freq=65,
                  punch_decay=0.07, modes=[(110, 0.05, 0.4)], click=0.05),
    "Soft": dict(duration=0.3, noise=0.5, noise_decay=0.05, brightness=0.15, punch=0.6, punch_freq=55,
                 punch_decay=0.05),
    "Plastic": dict(duration=0.35, noise=0.4, noise_decay=0.04, brightness=0.6, click=0.6,
                    modes=[(420, 0.06, 1.0), (1030, 0.04, 0.5), (1900, 0.03, 0.3)]),
    "Rubber": dict(duration=0.3, noise=0.2, noise_decay=0.03, brightness=0.2, punch=0.8, punch_freq=90,
                   punch_decay=0.08, modes=[(160, 0.07, 0.5)]),
}
for _m, _r in MATERIAL_RECIPES.items():
    RECIPES.setdefault(f"Impact {_m}", _r)

# the Sound Maker's knobs per preset (UI and synth.generate params)
KNOBS = ("duration", "pitch", "noise", "punch", "decay", "reverb")
REVERB = {"Gunshot": 0.4, "Rifle Shot": 0.45, "Explosion": 0.7, "Glass Break": 0.3, "Ricochet": 0.3,
          "Whoosh": 0.1, "Footstep": 0.15, "Body Fall": 0.2, "Debris": 0.25}
PRESETS = {name: {"duration": r["duration"], "pitch": 1.0, "noise": 1.0, "punch": 1.0, "decay": 1.0,
                  "reverb": REVERB.get(name, 0.2)} for name, r in RECIPES.items()}


def available():
    return core is not None and hasattr(core, "SynthParams")


def params(preset, knobs=None, seed=1):
    """core.SynthParams for a preset, scaled by the knobs."""
    recipe = RECIPES.get(preset, RECIPES["Custom"])
    k = {**PRESETS.get(preset, PRESETS["Custom"]), **(knobs or {})}
    p = core.SynthParams()
    for key, value in recipe.items():
        if key != "modes":
            setattr(p, key, value)
    decay = max(0.01, float(k["decay"]))
    p.duration = max(0.02, float(k["duration"]))
    p.pitch = max(0.05, float(k["pitch"]))
    p.noise = float(recipe.get("noise", 0.0)) * float(k["noise"])
    p.punch = float(recipe.get("punch", 0.0)) * float(k["punch"])
    p.noise_decay = recipe.get("noise_decay", 0.2) * decay
    p.punch_decay = recipe.get("punch_decay", 0.12) * decay
    p.modes = [(f, t * decay, a) for f, t, a in recipe.get("modes", [])]
    p.seed = int(seed) & 0xFFFFFFFF
    return p


def impact_preset(material):
    m = str(material or "").title()
    return f"Impact {m}" if f"Impact {m}" in RECIPES else "Impact Concrete"


def generate(preset, knobs=None, seed=1, rate=SAMPLE_RATE):
    """Mono samples (array of float) of a preset, or None without the native core."""
    if not available():
        return None
    return array.array("f", core.synthesize(params(preset, knobs, seed), rate))


def write_wav(path, samples, rate=SAMPLE_RATE, channels=1):
    """Float samples (interleaved when stereo) to a 16-bit WAV."""
    pcm = array.array("h", (max(-32767, min(32767, int(round(s * 32767)))) for s in samples))
    if pcm.itemsize != 2:
        raise RuntimeError("16-bit samples expected")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(pcm.tobytes())


def read_wav(path):
    """(raw PCM bytes, channels, rate, width, is_float) of a WAV file (PCM or 32-bit float)."""
    with open(path, "rb") as f:
        head = f.read(12)
        if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
            raise ValueError(f"{path}: not a WAV file")
        fmt = data = None
        while True:
            chunk = f.read(8)
            if len(chunk) < 8:
                break
            cid, size = chunk[:4], int.from_bytes(chunk[4:], "little")
            body = f.read(size + (size & 1))
            if cid == b"fmt ":
                fmt = body[:size]
            elif cid == b"data":
                data = body[:size]
    if fmt is None or data is None:
        raise ValueError(f"{path}: no audio data")
    tag = int.from_bytes(fmt[0:2], "little")
    channels = int.from_bytes(fmt[2:4], "little")
    rate = int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if tag == 0xFFFE and len(fmt) >= 26:        # WAVE_FORMAT_EXTENSIBLE: the sub-format says
        tag = int.from_bytes(fmt[24:26], "little")
    if tag not in (1, 3) or (tag == 3 and bits != 32) or bits not in (8, 16, 24, 32):
        raise ValueError(f"{path}: unsupported WAV format (tag {tag}, {bits} bits)")
    return data, channels, rate, bits // 8, tag == 3


class SfxSynth:
    """The Sound Maker's synth: generate a preset, preview it, export it."""

    def __init__(self):
        self.sample_rate = SAMPLE_RATE
        self.last_samples = None
        self.seed = 1

    def generate(self, preset, params=None):
        self.last_samples = generate(preset, params, self.seed, self.sample_rate)
        return self.last_samples

    def preview(self):
        from . import playback
        if self.last_samples is not None:
            playback.play_mono(self.last_samples, self.sample_rate)

    def export_wav(self, path):
        if self.last_samples is None:
            raise ValueError("Generate a sound first")
        write_wav(path, self.last_samples, self.sample_rate)
        return path


def describe():
    """Preset names and the material each impact preset stands for (agents)."""
    return {"presets": sorted(RECIPES), "materials": sorted(MATERIAL_RECIPES)}


def loudness(samples):
    """RMS level in dBFS (for tests and the UI meter)."""
    n = len(samples)
    if not n:
        return -120.0
    return 20 * math.log10(max(1e-6, math.sqrt(sum(s * s for s in samples) / n)))
