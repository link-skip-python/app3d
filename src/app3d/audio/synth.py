"""Procedural sound-effect synthesizer.

Generates sounds from presets or from simulation events (gunshots, impacts,
fracture debris, footsteps from crowds...).

TODO(impl): DSP in the C++ core (cpp/src/synth.cpp) - oscillators, noise,
            envelopes, filters, convolution reverb.
TODO(impl): playback device (e.g. sounddevice / miniaudio).
"""

from ..core.native import HAS_NATIVE, core
from ..core.stub import not_implemented

SAMPLE_RATE = 48000

PRESETS = {
    "Gunshot":   {"duration": 0.8, "pitch": 0.8, "noise": 0.95, "punch": 1.0, "decay": 0.25, "reverb": 0.4},
    "Impact":    {"duration": 0.4, "pitch": 0.5, "noise": 0.7, "punch": 0.8, "decay": 0.15, "reverb": 0.2},
    "Ricochet":  {"duration": 0.6, "pitch": 1.6, "noise": 0.3, "punch": 0.3, "decay": 0.4, "reverb": 0.3},
    "Explosion": {"duration": 2.5, "pitch": 0.3, "noise": 1.0, "punch": 1.0, "decay": 1.2, "reverb": 0.7},
    "Glass Break": {"duration": 1.2, "pitch": 1.8, "noise": 0.6, "punch": 0.6, "decay": 0.6, "reverb": 0.3},
    "Whoosh":    {"duration": 0.7, "pitch": 1.0, "noise": 0.9, "punch": 0.0, "decay": 0.5, "reverb": 0.1},
    "Footstep":  {"duration": 0.25, "pitch": 0.9, "noise": 0.5, "punch": 0.5, "decay": 0.08, "reverb": 0.1},
    "Custom":    {"duration": 1.0, "pitch": 1.0, "noise": 0.5, "punch": 0.5, "decay": 0.3, "reverb": 0.2},
}


class SfxSynth:
    def __init__(self):
        self.sample_rate = SAMPLE_RATE
        self.last_samples = None

    def generate(self, preset, params=None):
        """Return a list of float samples in [-1, 1], or None while stubbed."""
        params = {**PRESETS.get(preset, PRESETS["Custom"]), **(params or {})}
        if HAS_NATIVE and hasattr(core, "synth_generate"):
            self.last_samples = list(core.synth_generate(preset, self.sample_rate, params["duration"]))
            return self.last_samples
        not_implemented(f"SFX synth: generate '{preset}'")  # TODO(impl)
        return None

    def preview(self):
        not_implemented("Audio playback")  # TODO(impl)

    def from_sim_event(self, event):
        """event = {"type": "impact"|"gunshot"|..., "frame": int, "energy": float, ...}"""
        not_implemented(f"Sound from simulation event '{event.get('type')}'")  # TODO(impl)

    def export_wav(self, path):
        not_implemented("Export WAV")  # TODO(impl)
