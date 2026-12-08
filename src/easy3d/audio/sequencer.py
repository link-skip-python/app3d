"""Audio sequencer: tracks of clips placed on the timeline (frames)."""

from dataclasses import dataclass, field

from ..core.stub import not_implemented


@dataclass
class Clip:
    name: str
    start_frame: int
    length_frames: int
    source: str = ""          # file path or "synth:<preset>"
    volume: float = 1.0


@dataclass
class Track:
    name: str
    clips: list = field(default_factory=list)
    muted: bool = False
    solo: bool = False
    volume: float = 1.0


class Sequencer:
    def __init__(self):
        self.tracks: list[Track] = [Track("SFX"), Track("Music")]

    def add_track(self, name=None):
        track = Track(name or f"Track {len(self.tracks) + 1}")
        self.tracks.append(track)
        return track

    def add_clip(self, track_index, clip):
        self.tracks[track_index].clips.append(clip)
        return clip

    def play(self, frame):
        not_implemented("Audio sequencer playback")  # TODO(impl)

    def mixdown(self, path):
        not_implemented("Audio mixdown")  # TODO(impl)

    def import_audio(self, path):
        not_implemented("Import audio file")  # TODO(impl)
