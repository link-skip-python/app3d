"""Put objects in relation to others: on, next to, in front of, behind, under.

Agents place things by coordinates and get them wrong: a cup inside the table, a chair through the
wall. ``place(scene, obj, relation, ref)`` uses the shown surfaces (core/scene_check.py): ON finds
the top surface under the spot and rests the object on it; the side relations put it beside the
reference with a gap, on the floor (or whatever is under that spot). Sides are the reference's own
(its front is -Y, the way people and most models face), so "in front of the sofa" means where you
would stand to sit on it. ``face`` turns the object to look at another.
"""

import math

from .mathutils import Vec3

RELATIONS = ("ON", "NEXT_TO", "IN_FRONT_OF", "BEHIND", "LEFT_OF", "RIGHT_OF", "UNDER")


def _find(scene, name):
    o = next((o for o in scene.objects if o.name == name), None)
    if o is None:
        raise ValueError(f"No object named {name!r}")
    return o


def place(scene, obj, relation, ref, gap=0.02, offset=0.0, face=None):
    """Move `obj` (keeping its rotation, or turned to `face`) to stand `relation` `ref`. Returns
    where it went and what it rests on."""
    from . import camera_tools
    from .scene_check import Shape, floor_height, support
    relation = str(relation).upper()
    if relation not in RELATIONS:
        raise ValueError(f"Unknown relation {relation!r}: {', '.join(RELATIONS)}")
    if obj is ref:
        raise ValueError("An object cannot be placed relative to itself")
    if face:
        target = _find(scene, face) if isinstance(face, str) else face
        place(scene, obj, relation, ref, gap, offset)            # get there, turn, then settle again
        r = camera_tools.aim(tuple(obj.location), tuple(target.location), 0.0, obj.type)
        obj.rotation = Vec3(obj.rotation.x, obj.rotation.y, r[2])
    me = Shape(obj)
    other = Shape(ref)
    if not me.lo or not other.lo:
        raise ValueError(f"{obj.name if not me.lo else ref.name} has no surface to place by")
    # where the object's origin sits relative to its own box
    org = tuple(obj.location)
    centre = tuple((me.lo[i] + me.hi[i]) / 2 for i in range(3))
    half = tuple((me.hi[i] - me.lo[i]) / 2 for i in range(3))
    rc = tuple((other.lo[i] + other.hi[i]) / 2 for i in range(3))
    rhalf = tuple((other.hi[i] - other.lo[i]) / 2 for i in range(3))
    front, left = _frame(ref)

    if relation == "ON":
        spot = (rc[0] + front[0] * offset, rc[1] + front[1] * offset)
        top = other.below(spot[0], spot[1], other.hi[2] + 1.0)
        if top is None:
            raise ValueError(f"{ref.name} has no top surface at its middle to put {obj.name} on")
        new_centre = (spot[0], spot[1], top + half[2])
    elif relation == "UNDER":
        under = other.lo[2]
        new_centre = (rc[0], rc[1], max(floor_height(scene) + half[2], under - half[2] - gap))
        hs = sorted(h for h in other.heights(rc[0], rc[1]) if h < other.hi[2])
        if hs and hs[0] - floor_height(scene) > half[2] * 2:      # a table: room under its top
            new_centre = (rc[0], rc[1], floor_height(scene) + half[2])
    else:
        d = {"IN_FRONT_OF": front, "BEHIND": (-front[0], -front[1]), "LEFT_OF": left,
             "RIGHT_OF": (-left[0], -left[1]), "NEXT_TO": (-left[0], -left[1])}[relation]
        # how far the reference and the object reach along d
        reach_ref = abs(d[0]) * rhalf[0] + abs(d[1]) * rhalf[1]
        reach_me = abs(d[0]) * half[0] + abs(d[1]) * half[1]
        dist = reach_ref + reach_me + gap + max(0.0, offset)
        new_centre = (rc[0] + d[0] * dist, rc[1] + d[1] * dist, centre[2])
    move = tuple(new_centre[i] - centre[i] for i in range(3))
    obj.location = Vec3(org[0] + move[0], org[1] + move[1], org[2] + move[2])
    rest = ref.name
    if relation != "ON":
        res = support(scene, obj)          # stand it on whatever is there (the floor, a rug, a step)
        if res is not None:
            g, rest = res
            obj.location = Vec3(obj.location.x, obj.location.y, obj.location.z - g)
    return {"object": obj.name, "relation": relation, "reference": ref.name,
            "location": [round(c, 4) for c in obj.location], "rotation": [round(c, 2) for c in obj.rotation],
            "resting_on": rest}


def _frame(ref):
    """(front, left) of the reference, flat world directions. In its own axes front is -Y and its
    left is +X (a person facing -Y has their left hand at +X)."""
    m = ref.matrix_world()
    f = m.transform_dir((0.0, -1.0, 0.0))
    lft = m.transform_dir((1.0, 0.0, 0.0))
    n = math.hypot(f.x, f.y)
    front = (f.x / n, f.y / n) if n > 1e-6 else (0.0, -1.0)
    n = math.hypot(lft.x, lft.y)
    left = (lft.x / n, lft.y / n) if n > 1e-6 else (1.0, 0.0)
    return front, left
