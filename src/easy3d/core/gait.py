"""Procedural walk / jog / run cycles for the parametric human (core/humanoid.py).

A gait is a phase (0..1 over a full cycle: a left step then a right step) and a speed. ``pose``
turns them into bone rotations (Euler degrees about the object's rest axes, like props.pose) and a
root offset (the pelvis bobbing and swaying), scaled so a slow stroll swings gently and a run
drives the knees and arms hard. The phase advances by distance travelled: one cycle per two
strides, so feet do not skate at any speed.

Who uses it: crowds (sim/crowd.py) and the Locomotion simulation (sim/locomotion.py), by setting
``obj._gait = (phase, speed, style)`` (and ``obj._gait_track[frame]`` for other frames).
"""

import math

# style: (leg swing deg per m/s, knee lift, arm swing, lean, bob m, cadence scale, stride scale)
STYLES = {
    "Walk": (22.0, 40.0, 16.0, 3.0, 0.022, 1.0, 1.0),
    "Jog": (26.0, 75.0, 24.0, 8.0, 0.045, 1.25, 1.25),
    "Run": (30.0, 95.0, 32.0, 12.0, 0.06, 1.45, 1.6),
    "Sneak": (16.0, 55.0, 8.0, 14.0, 0.012, 0.85, 0.7),
}
WALK_SPEED = 1.4   # m/s a "full" walk is tuned for


def stride(height=1.8, style="Walk", stride_length=None):
    """Metres per step."""
    base = float(stride_length) if stride_length else 0.72 * height / 1.8
    return base * STYLES.get(style, STYLES["Walk"])[6]


def advance(phase, distance, step):
    """Phase after walking `distance` metres with steps of `step` metres (two steps per cycle)."""
    return (phase + distance / max(2.0 * step, 1e-6)) % 1.0


def pose(phase, speed, style="Walk", height=1.8, arm_swing=1.0):
    """({bone: [x, y, z] degrees}, root offset) at a phase and speed (m/s)."""
    swing, knee, arms, lean, bob, _, _ = STYLES.get(style, STYLES["Walk"])
    s = max(0.0, min(1.8, speed / WALK_SPEED))   # how hard it moves
    if s < 1e-3:
        return {}, (0.0, 0.0, 0.0)
    k = height / 1.8
    out = {}
    tau = 2.0 * math.pi
    for side, off in (("L", 0.0), ("R", 0.5)):
        p = tau * (phase + off)
        thigh = -swing * s * math.sin(p)                  # negative: forward
        lift = max(0.0, math.cos(p - 0.35)) ** 1.5         # swing phase: the knee folds
        shin = 6.0 * s + knee * min(1.0, s) * lift
        foot = -(thigh + shin) * 0.85 + 8.0 * s * math.cos(p)   # level in stance, toe up at heel strike
        out[f"thigh.{side}"] = [thigh, 0.0, 0.0]
        out[f"shin.{side}"] = [shin, 0.0, 0.0]
        out[f"foot.{side}"] = [foot, 0.0, 0.0]
        arm = arms * s * arm_swing * math.sin(p)           # arms swing against their leg
        bend = -(12.0 + 10.0 * s) - 14.0 * s * arm_swing * max(0.0, math.sin(p))
        out[f"upper_arm.{'R' if side == 'L' else 'L'}"] = [-arm, 0.0, 0.0]
        out[f"forearm.{'R' if side == 'L' else 'L'}"] = [bend, 0.0, 0.0]
    p = tau * phase
    out["pelvis"] = [0.0, 0.0, 5.0 * s * math.sin(p)]
    out["spine"] = [lean * min(1.0, s), 0.0, -3.0 * s * math.sin(p)]
    out["chest"] = [0.0, 0.0, -3.0 * s * math.sin(p)]
    out["head"] = [-lean * min(1.0, s) * 0.8, 0.0, 2.0 * s * math.sin(p)]
    # the pelvis is lowest as each foot lands (twice a cycle) and sways over the standing foot
    root = (0.012 * k * s * math.sin(p), 0.0, -bob * k * min(1.2, s) * (0.5 + 0.5 * math.cos(2 * tau * phase)))
    return out, root
