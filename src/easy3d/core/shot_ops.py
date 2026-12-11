"""camera.frame: place the camera by the shot it should take (core/shots.py)."""

from . import shots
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
