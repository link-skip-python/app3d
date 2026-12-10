"""Film editing inside the scene: shots (camera markers) and strips over the picture.

Markers (``scene.markers``: ``{"frame", "name", "camera"}``) name moments on the timeline; a
marker with a camera cuts to that camera from its frame until the next one, so one scene renders
as several shots (Blender's camera binding).

Strips (``scene.strips``) are drawn over every rendered frame (render.video,
render.render_animation, the render windows), in order:

* ``TITLE``: text with fade in / out, at CENTER, LOWER_THIRD or TOP, sized as a fraction of the
  picture's height, with an optional dark band behind it.
* ``FADE``: from (IN) or to (OUT) a colour over its frames: a fade from black, a dip to white.
* ``IMAGE``: a picture (a logo, a card) placed by its centre and width as fractions of the frame.
"""

from . import events

POSITIONS = ("CENTER", "LOWER_THIRD", "TOP")
STRIP_TYPES = ("TITLE", "FADE", "IMAGE")


# -- shots ---------------------------------------------------------------------------------------------
def markers(scene):
    return sorted(getattr(scene, "markers", []) or [], key=lambda m: m["frame"])


def camera_at(scene, frame):
    """The camera a camera marker sets for this frame (None: no marker applies)."""
    cam = None
    for m in markers(scene):
        if m["frame"] > frame + 1e-6:
            break
        if m.get("camera"):
            cam = m["camera"]
    if cam is None:
        return None
    return next((o for o in scene.objects if o.name == cam and o.type == "CAMERA"), None)


class _Evaluator:
    """Cuts between cameras at their markers (core/anim.py EVALUATORS)."""

    @staticmethod
    def evaluate(scene, frame):
        cam = camera_at(scene, frame)
        if cam is not None and getattr(scene, "camera", None) is not cam:
            scene.camera = cam
            events.emit("camera")

    @staticmethod
    def moves(scene):
        return any(m.get("camera") for m in getattr(scene, "markers", []) or [])


def _register():
    from . import anim
    if not any(isinstance(e, _Evaluator) for e in anim.EVALUATORS):
        anim.EVALUATORS.append(_Evaluator())


_register()


def shots(scene):
    """[(camera name, first frame, last frame)] over the scene's range."""
    out = []
    cams = [m for m in markers(scene) if m.get("camera")]
    for k, m in enumerate(cams):
        start = max(int(m["frame"]), scene.frame_start)
        end = (int(cams[k + 1]["frame"]) - 1) if k + 1 < len(cams) else scene.frame_end
        if end >= start and start <= scene.frame_end:
            out.append((m["camera"], start, min(end, scene.frame_end)))
    return out


# -- strips ----------------------------------------------------------------------------------------------
def _fade(strip, frame):
    a, b = float(strip["frame_start"]), float(strip["frame_end"])
    if frame < a or frame > b:
        return 0.0
    k = 1.0
    fi, fo = float(strip.get("fade_in", 0)), float(strip.get("fade_out", 0))
    if fi > 0:
        k = min(k, (frame - a) / fi)
    if fo > 0:
        k = min(k, (b - frame) / fo)
    return max(0.0, min(1.0, k))


def active(scene, frame):
    return [s for s in getattr(scene, "strips", []) or [] if s["frame_start"] <= frame <= s["frame_end"]]


def _qt_app():
    """Text needs a Qt GUI application; headless (agents, tests) gets one made here."""
    from PySide6.QtWidgets import QApplication
    if QApplication.instance() is None:
        import os
        import sys
        if sys.platform.startswith("linux") and not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        QApplication([])


def composite(scene, frame, rgba, width, height):
    """The frame's pixels (RGBA8 bytes) with the strips active on it drawn over; unchanged (the
    same object) when none are."""
    strips = active(scene, frame)
    if not strips:
        return rgba
    _qt_app()
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QFont, QImage, QPainter
    img = QImage(bytes(rgba), width, height, width * 4, QImage.Format.Format_RGBA8888).copy()
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for s in strips:
        kind = s.get("type")
        if kind == "FADE":
            a, b = float(s["frame_start"]), float(s["frame_end"])
            u = (frame - a) / max(1e-6, b - a)
            k = 1.0 - u if s.get("mode", "IN") == "IN" else u
            c = s.get("color", (0, 0, 0))
            p.fillRect(0, 0, width, height, QColor.fromRgbF(c[0], c[1], c[2], max(0.0, min(1.0, k))))
        elif kind == "TITLE":
            k = _fade(s, frame)
            if k <= 0:
                continue
            size = max(6, int(height * float(s.get("size", 0.08))))
            font = QFont(s.get("font", "Segoe UI"))
            font.setPixelSize(size)
            font.setBold(bool(s.get("bold", True)))
            p.setFont(font)
            lines = str(s.get("text", "")).split("\n")
            box_h = size * 1.35 * len(lines) + size * 0.5
            pos = s.get("position", "CENTER")
            y = {"CENTER": (height - box_h) / 2, "LOWER_THIRD": height * 0.72, "TOP": height * 0.08}.get(pos, 0)
            rect = QRectF(width * 0.05, y, width * 0.9, box_h)
            band = float(s.get("background", 0.0 if pos == "CENTER" else 0.45))
            if band > 0:
                p.fillRect(QRectF(0, y, width, box_h), QColor(0, 0, 0, int(255 * band * k)))
            c = s.get("color", (1, 1, 1))
            p.setPen(QColor(0, 0, 0, int(160 * k)))      # a soft shadow
            p.drawText(rect.translated(size * 0.04, size * 0.05), Qt.AlignmentFlag.AlignCenter, "\n".join(lines))
            p.setPen(QColor.fromRgbF(c[0], c[1], c[2], k))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "\n".join(lines))
        elif kind == "IMAGE":
            k = _fade(s, frame)
            pic = QImage(str(s.get("filepath", "")))
            if k <= 0 or pic.isNull():
                continue
            w = width * float(s.get("width", 0.3))
            h = w * pic.height() / max(1, pic.width())
            cx, cy = s.get("center", (0.5, 0.5))
            p.setOpacity(k)
            p.drawImage(QRectF(width * cx - w / 2, height * cy - h / 2, w, h), pic)
            p.setOpacity(1.0)
    p.end()
    out = img.convertToFormat(QImage.Format.Format_RGBA8888)
    ptr = out.constBits()
    return bytes(ptr)[:width * height * 4]


def finish(scene, frame, result):
    """Strips drawn onto a RenderResult in place (its 8-bit picture; EXR passes stay raw)."""
    if active(scene, frame):
        result.rgba = composite(scene, frame, result.rgba, result.width, result.height)
    return result


# -- operators -------------------------------------------------------------------------------------------
from .operators import BOOL, INTEGER, NUMBER, STRING, described, enum, operator, schema  # noqa: E402

COLOR = described({"type": "array", "items": NUMBER}, "RGB 0..1")


def _changed():
    events.emit("scene")


@operator("marker.add", "Add Marker",
          "Put a marker on the timeline (default: the current frame). With a camera, it is a cut: that camera "
          "renders from this frame until the next camera marker, so one scene makes several shots.",
          params=schema(frame=NUMBER, name=STRING, camera=STRING))
def op_marker_add(ctx, frame=None, name=None, camera=None):
    s = ctx.scene
    frame = float(s.frame_current if frame is None else frame)
    if camera and not any(o.name == camera and o.type == "CAMERA" for o in s.objects):
        raise ValueError(f"No camera named {camera}")
    s.markers = [m for m in s.markers if abs(m["frame"] - frame) > 1e-6]
    m = {"frame": frame, "name": name or (f"{camera} shot" if camera else f"F_{int(frame):02d}"), "camera": camera or None}
    s.markers.append(m)
    s.markers.sort(key=lambda q: q["frame"])
    _Evaluator.evaluate(s, s.frame_current)
    _changed()
    return {"markers": markers(s), "shots": shots(s)}


@operator("marker.remove", "Remove Marker", "Remove the marker on a frame (or with a name; all with all=true).",
          params=schema(frame=NUMBER, name=STRING, all=BOOL))
def op_marker_remove(ctx, frame=None, name=None, all=False):
    s = ctx.scene
    before = len(s.markers)
    if all:
        s.markers = []
    else:
        if frame is None and name is None:
            frame = s.frame_current
        s.markers = [m for m in s.markers if not ((frame is not None and abs(m["frame"] - float(frame)) < 1e-6)
                                                  or (name is not None and m["name"] == name))]
    _changed()
    return {"removed": before - len(s.markers), "markers": markers(s)}


@operator("marker.list", "Markers", "The timeline's markers and the shots their cameras make.", params=schema(),
          undo=False)
def op_marker_list(ctx):
    return {"markers": markers(ctx.scene), "shots": shots(ctx.scene)}


@operator("edit.title", "Add Title",
          "Text over the picture from frame_start to frame_end (default: 3 s from the current frame) with fades "
          "(frames). position CENTER, LOWER_THIRD (with a dark band) or TOP; size: text height as a fraction of "
          "the picture (default 0.08); color RGB. Shows in render.video and rendered animations.",
          params=schema(["text"], text=STRING, frame_start=NUMBER, frame_end=NUMBER, fade_in=NUMBER, fade_out=NUMBER,
                        position=enum(*POSITIONS), size=NUMBER, color=COLOR, background=NUMBER))
def op_title(ctx, text, frame_start=None, frame_end=None, fade_in=12, fade_out=12, position="CENTER", size=0.08,
             color=(1, 1, 1), background=None):
    s = ctx.scene
    fs = float(s.frame_current if frame_start is None else frame_start)
    fe = float(fs + 3 * s.fps if frame_end is None else frame_end)
    if fe <= fs:
        raise ValueError("frame_end must come after frame_start")
    strip = {"type": "TITLE", "text": str(text), "frame_start": fs, "frame_end": fe, "fade_in": float(fade_in),
             "fade_out": float(fade_out), "position": str(position).upper(), "size": float(size),
             "color": [float(c) for c in color][:3]}
    if background is not None:
        strip["background"] = float(background)
    s.strips.append(strip)
    _changed()
    return {"index": len(s.strips) - 1, "strip": strip}


@operator("edit.fade", "Add Fade",
          "Fade the picture in from a colour (mode IN, default from black) or out to it (OUT) between two "
          "frames (default: the first or last second of the scene).",
          params=schema(mode=enum("IN", "OUT"), frame_start=NUMBER, frame_end=NUMBER, color=COLOR))
def op_fade(ctx, mode="IN", frame_start=None, frame_end=None, color=(0, 0, 0)):
    s = ctx.scene
    mode = str(mode).upper()
    if frame_start is None and frame_end is None:
        frame_start, frame_end = ((s.frame_start, s.frame_start + s.fps) if mode == "IN"
                                  else (s.frame_end - s.fps, s.frame_end))
    elif frame_end is None:
        frame_end = float(frame_start) + s.fps
    elif frame_start is None:
        frame_start = float(frame_end) - s.fps
    strip = {"type": "FADE", "mode": mode, "frame_start": float(frame_start), "frame_end": float(frame_end),
             "color": [float(c) for c in color][:3]}
    s.strips.append(strip)
    _changed()
    return {"index": len(s.strips) - 1, "strip": strip}


@operator("edit.image", "Add Image Strip",
          "A picture over the frames (a logo, a card): center (x, y as fractions of the frame, default the "
          "middle), width as a fraction of the frame's width, fades in frames.",
          params=schema(["filepath"], filepath=STRING, frame_start=NUMBER, frame_end=NUMBER, center=COLOR,
                        width=NUMBER, fade_in=NUMBER, fade_out=NUMBER))
def op_image(ctx, filepath, frame_start=None, frame_end=None, center=(0.5, 0.5), width=0.3, fade_in=6, fade_out=6):
    import os
    if not os.path.isfile(filepath):
        raise ValueError(f"No file {filepath}")
    s = ctx.scene
    fs = float(s.frame_current if frame_start is None else frame_start)
    fe = float(fs + 3 * s.fps if frame_end is None else frame_end)
    strip = {"type": "IMAGE", "filepath": os.path.abspath(filepath), "frame_start": fs, "frame_end": fe,
             "center": [float(c) for c in center][:2], "width": float(width), "fade_in": float(fade_in),
             "fade_out": float(fade_out)}
    s.strips.append(strip)
    _changed()
    return {"index": len(s.strips) - 1, "strip": strip}


@operator("edit.strips", "Strips", "The titles, fades and images over the picture, in drawing order.",
          params=schema(), undo=False)
def op_strips(ctx):
    return {"strips": [dict(s, index=i) for i, s in enumerate(ctx.scene.strips)]}


@operator("edit.strip_remove", "Remove Strip", "Remove a strip by its index (edit.strips), or all with all=true.",
          params=schema(index=INTEGER, all=BOOL))
def op_strip_remove(ctx, index=None, all=False):
    s = ctx.scene
    if all:
        n, s.strips = len(s.strips), []
    else:
        if index is None or not 0 <= int(index) < len(s.strips):
            raise ValueError(f"index: 0..{len(s.strips) - 1}")
        s.strips.pop(int(index))
        n = 1
    _changed()
    return {"removed": n}
