"""Video files with the scene's soundtrack.

* ``.avi``: Motion-JPEG video and 16-bit PCM sound in an AVI written here (no dependencies; plays
  in VLC, Windows Media Player, browsers' players via conversion, and every editor).
* ``.mp4`` / ``.mov`` / ``.mkv`` / ``.webm``: frames and sound piped through FFmpeg when it is
  installed (H.264 + AAC, or VP9 + Opus for WebM); without FFmpeg those ask for .avi instead.
"""

import os
import shutil
import struct
import subprocess
import tempfile
import wave

CONTAINERS = {".avi": "AVI", ".mp4": "FFMPEG", ".mov": "FFMPEG", ".mkv": "FFMPEG", ".webm": "FFMPEG"}


def ffmpeg():
    return shutil.which("ffmpeg")


_ENCODERS = {}


def encoders():
    """{name: experimental} of the installed FFmpeg's encoders."""
    exe = ffmpeg()
    if exe not in _ENCODERS:
        found = {}
        try:
            res = subprocess.run([exe, "-encoders"], capture_output=True, text=True, timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            out = res.stdout + res.stderr     # old builds list them on stderr
        except (OSError, subprocess.SubprocessError):
            out = ""
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and len(parts[0]) == 6 and parts[0][0] in "VA" and parts[1] != "=":
                found[parts[1]] = parts[0][3] == "X"
        _ENCODERS[exe] = found
    return _ENCODERS[exe]


def _pick(options):
    """First encoder of `options` the installed FFmpeg has: (name, extra args) or None."""
    have = encoders()
    for name in options:
        if name in have:
            return name, (["-strict", "-2"] if have[name] else [])
    return None


def jpeg(rgba, width, height, quality=90):
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QImage
    img = QImage(rgba, width, height, width * 4, QImage.Format.Format_RGBA8888).convertToFormat(
        QImage.Format.Format_RGB888)
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not img.save(buf, "JPG", int(quality)):
        raise OSError("JPEG encoding failed")
    buf.close()
    return bytes(data)


# == AVI (RIFF, OpenDML-free AVI 1.0) ===============================================================
def _chunk(fourcc, data):
    pad = b"\0" if len(data) & 1 else b""
    return fourcc + struct.pack("<I", len(data)) + data + pad


class AviWriter:
    """Frames as JPEG ('00dc') with the sound ('01wb') interleaved per frame, then an idx1 index.
    Sizes in the headers are patched when it closes."""

    LIMIT = (1 << 31) - (1 << 24)    # AVI 1.0 offsets are 32-bit

    def __init__(self, path, width, height, fps, audio=None, audio_rate=48000):
        self.path, self.width, self.height, self.fps = path, int(width), int(height), int(round(fps))
        self.audio, self.rate = audio, int(audio_rate)       # interleaved stereo 16-bit PCM bytes
        self.f = open(path, "wb")
        self.index = []                                     # (fourcc, flags, offset, size)
        self.frames = 0
        self.max_frame = 0
        self.audio_pos = 0
        self._header()

    def _header(self):
        f = self.f
        f.write(b"RIFF\0\0\0\0AVI ")
        streams = 2 if self.audio is not None else 1
        avih = struct.pack("<IIIIIIIIII4I", int(1e6 / self.fps), 0, 0, 0x10 | 0x100, 0, 0, streams,
                           1 << 20, self.width, self.height, 0, 0, 0, 0)
        vstrh = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"vids", b"MJPG", 0, 0, 0, 0, 1, self.fps, 0, 0,
                            1 << 20, 10000, 0, 0, 0, self.width, self.height)
        vstrf = struct.pack("<IiiHH4sIiiII", 40, self.width, self.height, 1, 24, b"MJPG",
                            self.width * self.height * 3, 0, 0, 0, 0)
        strl = [b"LIST" + struct.pack("<I", 4 + len(_chunk(b"strh", vstrh)) + len(_chunk(b"strf", vstrf))) +
                b"strl" + _chunk(b"strh", vstrh) + _chunk(b"strf", vstrf)]
        if self.audio is not None:
            astrh = struct.pack("<4s4sIHHIIIIIIIIhhhh", b"auds", b"\0\0\0\0", 0, 0, 0, 0, 4, self.rate * 4, 0, 0,
                                self.rate * 4, 10000, 4, 0, 0, 0, 0)
            astrf = struct.pack("<HHIIHHH", 1, 2, self.rate, self.rate * 4, 4, 16, 0)
            body = _chunk(b"strh", astrh) + _chunk(b"strf", astrf)
            strl.append(b"LIST" + struct.pack("<I", 4 + len(body)) + b"strl" + body)
        hdrl = _chunk(b"avih", avih) + b"".join(strl)
        f.write(b"LIST" + struct.pack("<I", 4 + len(hdrl)) + b"hdrl")
        self.avih_at = f.tell() + 8
        self.vstrh_at = self.avih_at + len(avih) + 12 + 8       # LIST strl header (12) + strh header (8)
        self.astrh_at = (self.vstrh_at + len(vstrh) + 8 + len(vstrf)) + 12 + 8 if self.audio is not None else None
        f.write(hdrl)
        f.write(b"LIST\0\0\0\0movi")
        self.movi_at = f.tell() - 4                         # idx1 offsets count from the 'movi' fourcc

    def _write(self, fourcc, data, flags):
        f = self.f
        offset = f.tell() - self.movi_at
        f.write(_chunk(fourcc, data))
        self.index.append((fourcc, flags, offset, len(data)))
        if f.tell() > self.LIMIT:
            raise ValueError("the AVI passed 2 GB: render fewer frames, smaller, or to .mp4 with FFmpeg")

    def add_frame(self, jpeg_bytes):
        self._write(b"00dc", jpeg_bytes, 0x10)
        self.max_frame = max(self.max_frame, len(jpeg_bytes))
        self.frames += 1
        if self.audio is not None:   # this frame's share of the sound
            end = min(len(self.audio), (self.frames * self.rate // self.fps) * 4)
            if end > self.audio_pos:
                self._write(b"01wb", self.audio[self.audio_pos:end], 0x10)
                self.audio_pos = end

    def close(self):
        f = self.f
        if self.audio is not None and self.audio_pos < len(self.audio):   # what is left after the last frame
            self._write(b"01wb", self.audio[self.audio_pos:], 0x10)
            self.audio_pos = len(self.audio)
        movi_end = f.tell()
        f.write(b"idx1" + struct.pack("<I", 16 * len(self.index)))
        for fourcc, flags, offset, size in self.index:
            f.write(fourcc + struct.pack("<III", flags, offset, size))
        end = f.tell()
        f.seek(4)
        f.write(struct.pack("<I", end - 8))
        f.seek(self.movi_at - 4)                            # the movi LIST's size: from 'movi' on
        f.write(struct.pack("<I", movi_end - self.movi_at))
        f.seek(self.avih_at + 16)                           # dwTotalFrames
        f.write(struct.pack("<I", self.frames))
        f.seek(self.avih_at + 28)                           # dwSuggestedBufferSize
        f.write(struct.pack("<I", self.max_frame + 8))
        f.seek(self.vstrh_at + 32)                          # video dwLength
        f.write(struct.pack("<I", self.frames))
        if self.astrh_at is not None:
            f.seek(self.astrh_at + 32)                      # audio dwLength (sample frames)
            f.write(struct.pack("<I", len(self.audio) // 4))
        f.close()


# == FFmpeg ===========================================================================================
class FfmpegWriter:
    """Raw RGBA frames into FFmpeg's stdin; the sound from a temporary WAV."""

    def __init__(self, path, width, height, fps, audio=None, audio_rate=48000, quality=90):
        exe = ffmpeg()
        if exe is None:
            raise ValueError("FFmpeg is not installed: write an .avi instead (no FFmpeg needed)")
        self.path, self.tmp = path, None
        cmd = [exe, "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{width}x{height}",
               "-r", str(fps), "-i", "-"]
        if audio is not None:
            fd, self.tmp = tempfile.mkstemp(suffix=".wav")
            os.close(fd)
            with wave.open(self.tmp, "wb") as w:
                w.setnchannels(2)
                w.setsampwidth(2)
                w.setframerate(audio_rate)
                w.writeframes(audio)
            cmd += ["-i", self.tmp]
        crf = str(int(round(51 - 0.33 * max(0, min(100, quality)))))   # 90 -> 21
        webm = path.lower().endswith(".webm")
        v = _pick(["libvpx-vp9", "libvpx"] if webm else ["libx264", "libopenh264", "mpeg4"])
        a = _pick(["libopus", "libvorbis"] if webm else ["aac", "libfdk_aac", "libvo_aacenc", "libmp3lame"])
        if v is None or (audio is not None and a is None):
            raise ValueError("This FFmpeg cannot encode that format: write an .avi instead")
        cmd += ["-c:v", v[0]] + v[1]
        if v[0].startswith("libvpx"):
            cmd += ["-crf", crf, "-b:v", "1M" if v[0] == "libvpx" else "0"]
        elif v[0] == "mpeg4":
            cmd += ["-q:v", str(max(2, int(round(31 - 0.29 * quality))))]
        else:
            cmd += ["-crf", crf]
        if not webm:
            cmd += ["-pix_fmt", "yuv420p", "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2"]
        if audio is not None:
            cmd += ["-c:a", a[0]] + a[1] + ["-b:a", "192k"]
        if path.lower().endswith((".mp4", ".mov")):
            cmd += ["-movflags", "+faststart"]
        cmd += ["-shortest", path] if audio is not None else [path]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.frames = 0

    def add_rgba(self, rgba):
        try:
            self.proc.stdin.write(bytes(rgba))
        except OSError:          # FFmpeg stopped: say why
            self.proc.wait()
            err = self.proc.stderr.read().decode("utf-8", "replace")
            raise RuntimeError(f"FFmpeg failed: {err.strip()[-400:]}") from None
        self.frames += 1

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        err = self.proc.stderr.read().decode("utf-8", "replace")
        code = self.proc.wait()
        if self.tmp:
            try:
                os.remove(self.tmp)
            except OSError:
                pass
        if code != 0:
            raise RuntimeError(f"FFmpeg failed: {err.strip()[-400:]}")


def open_writer(path, width, height, fps, audio=None, audio_rate=48000, quality=90):
    ext = os.path.splitext(path)[1].lower()
    if ext not in CONTAINERS:
        raise ValueError(f"Video files: {', '.join(CONTAINERS)} (got {ext or 'no extension'})")
    if CONTAINERS[ext] == "AVI":
        return AviWriter(path, width, height, fps, audio, audio_rate)
    return FfmpegWriter(path, width, height, fps, audio, audio_rate, quality)


def add_frame(writer, rgba, width, height, quality=90):
    if isinstance(writer, AviWriter):
        writer.add_frame(jpeg(rgba, width, height, quality))
    else:
        writer.add_rgba(rgba)


def read_avi(path):
    """{'frames', 'width', 'height', 'fps', 'audio_bytes', 'rate', 'jpeg': first frame} (tests, checks)."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"RIFF" or data[8:12] != b"AVI ":
        raise ValueError("not an AVI")
    out = {"frames": 0, "audio_bytes": 0, "jpeg": None, "index": 0}
    i = data.index(b"avih") + 8
    us, _, _, _, total, _, streams, _, w, h = struct.unpack_from("<IIIIIIIIII", data, i)
    out.update(fps=round(1e6 / us), width=w, height=h, streams=streams, total=total)
    if b"auds" in data[:4096]:
        j = data.index(b"auds")
        k = data.index(b"strf", j) + 8
        out["rate"] = struct.unpack_from("<HHI", data, k)[2]
    m = data.index(b"movi") + 4
    end = data.index(b"idx1", m)
    while m < end:
        cid, size = data[m:m + 4], struct.unpack_from("<I", data, m + 4)[0]
        if cid == b"00dc":
            out["frames"] += 1
            if out["jpeg"] is None:
                out["jpeg"] = data[m + 8:m + 8 + size]
        elif cid == b"01wb":
            out["audio_bytes"] += size
        m += 8 + size + (size & 1)
    out["index"] = struct.unpack_from("<I", data, end + 4)[0] // 16
    return out
