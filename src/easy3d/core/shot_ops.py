"""camera.frame: place the camera by the shot it should take (core/shots.py)."""

from . import light_rigs, shots
from .operators import BOOL, NUMBER, STRING, described, enum, operator, schema

NAMES = described({"type": "array", "items": STRING}, "What the shot is of: object names")


@operator("camera.frame", "Frame Shot",
          "Place and aim the camera (the scene camera; one is made if there is none) to take a shot of "
          "something, like a film crew would. shot: " + ", ".join(f"{k} ({v})" for k, v in shots.SHOTS.items()) +
          ". angle: FRONT, THREE_QUARTER (default), SIDE, BACK, HIGH (looking down), LOW (looking up, heroic), "
          "TOP (overhead), OVER_SHOULDER (behind `over`, a person, looking at the subject). side=-1 takes the "
          "angle from the subject's left. The distance comes from the lens (lens in mm, optional) and the render "
          "size, so the framing holds in the final picture. If something stands in the way it moves round, or says what blocks the view. Look with render_preview afterwards.",
          params=schema(["subjects"], subjects=NAMES, shot=enum(*shots.SHOTS), angle=enum(*shots.ANGLES),
                        camera=described(STRING, "camera name (default: the scene camera)"),
                        over=described(STRING, "for OVER_SHOULDER: the person the camera looks over"),
                        lens=described(NUMBER, "mm: 24 wide, 35-50 normal, 85 portrait"),
                        side={"type": "number", "enum": [-1, 1]},
                        avoid=described(BOOL, "move round the subject (up to 50 degrees) if something blocks the "
                                              "view (default true)")))
def op_frame(ctx, subjects=None, shot="MEDIUM", angle="THREE_QUARTER", camera=None, over=None, lens=None, side=1,
             avoid=True):
    return shots.frame(ctx.scene, subjects, shot or "MEDIUM", angle or "THREE_QUARTER", camera=camera, over=over,
                       lens=lens, side=float(side if side is not None else 1),
                       avoid=avoid is not False)


@operator("light.rig", "Light Rig",
          "Light a subject the way a photographer would, placed from where the camera looks (set the camera "
          "first, e.g. camera_frame): " + ", ".join(f"{k} ({v[0].lower()})" for k, v in light_rigs.STYLES.items()) +
          ". Distances and power follow the subject's size. A new rig replaces the last one; clear=true just "
          "removes it. side=-1 puts the key light on the picture's other side; strength scales every light; "
          "world=false keeps the current world / sky.",
          params=schema(subjects=NAMES, style=enum(*light_rigs.STYLES), side={"type": "number", "enum": [-1, 1]},
                        strength={"type": "number", "minimum": 0.01, "maximum": 100},
                        world=described(BOOL, "also set the world colour that suits the style (default true)"),
                        clear=BOOL))
def op_light_rig(ctx, subjects=None, style="THREE_POINT", side=1, strength=1.0, world=True, clear=False):
    from . import events
    if clear:
        gone = light_rigs.clear(ctx.scene)
        events.emit("scene")
        return {"removed": gone}
    out = light_rigs.rig(ctx.scene, subjects, style or "THREE_POINT", side=float(side if side is not None else 1),
                         strength=float(strength if strength is not None else 1.0), world=world is not False)
    events.emit("scene")
    return out
