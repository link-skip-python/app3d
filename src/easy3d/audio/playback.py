"""Playing sound through the computer's speakers (Qt Multimedia; the app only, never tests or
agents running headless). ``play_mono`` previews a Sound Maker effect; ``ScenePlayer`` plays the
scene's soundtrack in step with the timeline."""

import array
import os

_sink = None      # keep the sink and its buffer alive while they play
_buffer = None


def _qt():
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
    return QBuffer, QByteArray, QIODevice, QAudioFormat, QAudioSink, QMediaDevices


def enabled():
    """Only inside the running app (a QApplication exists), never under pytest."""
    if "PYTEST_CURRENT_TEST" in os.environ or os.environ.get("EASY3D_NO_AUDIO"):
        return False
    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return False
    return QApplication.instance() is not None


def stop():
    global _sink, _buffer
    if _sink is not None:
        _sink.stop()
    _sink = _buffer = None


def play_pcm16(pcm, rate, channels=2, offset_seconds=0.0):
    """Play interleaved 16-bit PCM bytes from an offset (seconds)."""
    global _sink, _buffer
    if not enabled():
        return False
    stop()
    QBuffer, QByteArray, QIODevice, QAudioFormat, QAudioSink, QMediaDevices = _qt()
    fmt = QAudioFormat()
    fmt.setSampleRate(int(rate))
    fmt.setChannelCount(int(channels))
    fmt.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    start = max(0, int(offset_seconds * rate)) * 2 * channels
    _buffer = QBuffer()
    _buffer.setData(QByteArray(bytes(pcm[start:])))
    _buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    _sink = QAudioSink(QMediaDevices.defaultAudioOutput(), fmt)
    _sink.start(_buffer)
    return True


def play_mono(samples, rate):
    pcm = array.array("h", (max(-32767, min(32767, int(s * 32767))) for s in samples))
    return play_pcm16(pcm.tobytes(), rate, channels=1)


class ScenePlayer:
    """The soundtrack for timeline playback: mixed once per scene state, then started at the
    playhead whenever playback starts and stopped when it stops."""

    def __init__(self):
        self.key = None
        self.pcm = None
        self.rate = 48000

    def start(self, scene):
        from . import scene_audio
        if not enabled() or not scene_audio.available():
            return False
        key = self._key(scene)
        if key != self.key:
            self.pcm, self.rate = scene_audio.render_pcm(scene)
            self.key = key
        offset = (scene.frame_current - scene.frame_start) / float(scene.fps)
        return play_pcm16(self.pcm, self.rate, 2, offset)

    def stop(self):
        stop()

    @staticmethod
    def _key(scene):
        from . import scene_audio
        return repr([(e["kind"], round(e["time"], 4), e["preset"], e["file"], e["position"], round(e["gain"], 3))
                     for e in scene_audio.events(scene)]) + repr(scene_audio.settings(scene)) + repr(
            [(o.name, tuple(o.location), tuple(o.rotation)) for o in scene.objects if o.type == "CAMERA"])
