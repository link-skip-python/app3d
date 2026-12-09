"""Rigid body operators for agents and the UI (the simulation itself is sim/rigid.py)."""

from ..core import events
from ..core.operators import BOOL, INTEGER, NUMBER, STRING, VEC3, enum, described, operator, schema
from ..core.scene import Mesh
from . import base, rigid

OBJ = described(STRING, "Mesh object; default: the active object")


def _object(ctx, name):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    return obj


@operator("rigidbody.add", "Add Rigid Body",
          "Make an object a rigid body: ACTIVE falls and collides, PASSIVE only collides (floors, walls; "
          "animated=true follows its keyframes and pushes things). Shapes: BOX, SPHERE, CAPSULE, CONVEX_HULL "
          "(default), MESH (exact, passive only). The simulation runs from the first frame as the timeline plays; "
          "scene.frame_set to a later frame (or rigidbody.bake) to see where things land.",
          params=schema(object=OBJ, type=enum("ACTIVE", "PASSIVE"),
                        shape=enum("BOX", "SPHERE", "CAPSULE", "CONVEX_HULL", "MESH"),
                        mass=described(NUMBER, "kg (default 1)"), friction=described(NUMBER, "0..1+ (default 0.5)"),
                        bounciness=described(NUMBER, "restitution 0..1 (default 0)"), animated=BOOL,
                        start_deactivated=BOOL,
                        initial_velocity={"type": "array", "items": NUMBER, "minItems": 3, "maxItems": 3,
                                          "description": "m/s at the first frame (throws, shots)"}))
def op_add(ctx, object=None, type="ACTIVE", shape="CONVEX_HULL", mass=None, friction=None, bounciness=None,
           animated=None, start_deactivated=None, initial_velocity=None):
    obj = _object(ctx, object)
    sim = base.add_simulation(obj, "rigid_body")
    st = sim.settings
    st["type"] = "Passive" if str(type).upper() == "PASSIVE" else "Active"
    st["shape"] = {v: k for k, v in rigid.SHAPES.items()}[str(shape).upper()]
    for key, value in (("mass", mass), ("friction", friction), ("bounciness", bounciness)):
        if value is not None:
            st[key] = float(value)
    if animated is not None:
        st["animated"] = bool(animated)
    if start_deactivated is not None:
        st["start_deactivated"] = bool(start_deactivated)
    if initial_velocity is not None:
        st["initial_velocity"] = tuple(float(v) for v in initial_velocity)
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}


@operator("rigidbody.remove", "Remove Rigid Body", "Stop an object being a rigid body (it stays where it is).",
          params=schema(object=OBJ))
def op_remove(ctx, object=None):
    obj = _object(ctx, object)
    base.remove_simulation(obj, "rigid_body")


@operator("rigidbody.bake", "Bake Rigid Bodies",
          "Simulate every rigid body to the last frame now (playing the timeline also bakes as it goes).")
def op_bake(ctx):
    if not rigid.available():
        raise RuntimeError("Rigid bodies need the native core (easy3d._core)")
    if not rigid.rigid_objects(ctx.scene):
        raise ValueError("No rigid bodies in the scene (rigidbody.add)")
    w = rigid.world(ctx.scene)
    n = w.bake(ctx.scene)
    return {"frames_simulated": n, "frames": [ctx.scene.frame_start, ctx.scene.frame_end],
            "bodies": len(w.order)}


@operator("rigidbody.free", "Free Rigid Body Cache", "Forget the simulated frames (they are made again on play).")
def op_free(ctx):
    rigid.world(ctx.scene).invalidate()
    events.emit("simulation")


@operator("rigidbody.apply", "Apply Rigid Body Transforms",
          "Keep where the bodies are at the current frame as their new starting place (e.g. after letting a pile "
          "settle), and empty the cache.", params=schema(objects={"type": "array", "items": STRING}))
def op_apply(ctx, objects=None):
    w = rigid.world(ctx.scene)
    objs = rigid.rigid_objects(ctx.scene)
    if objects:
        objs = [o for o in objs if o.name in set(objects)]
    for o in objs:
        w.rest[o] = rigid._transform(o)
    w.sig = None
    w.invalidate()
    events.emit("transform")
    return [o.name for o in objs]


@operator("rigidbody.fracture", "Fracture",
          "Pre-fracture a closed mesh into Voronoi pieces (new objects '<name>_cell_###'; the original is hidden). "
          "With rigid=true (default) the pieces become sleeping Active rigid bodies that shatter when hit: pair with "
          "a thrown or animated object, or ballistics. impact=[x,y,z] crowds small pieces around that point "
          "(spread = how far, metres); otherwise pieces are even. Returns the piece names.",
          params=schema(object=OBJ, pieces=described(INTEGER, "about how many (2..500, default 20)"),
                        seed=INTEGER, impact=VEC3, spread=NUMBER, rigid=BOOL,
                        hide_original=BOOL))
def op_fracture(ctx, object=None, pieces=20, seed=0, impact=None, spread=None, rigid=True, hide_original=True):
    from . import fracture
    obj = _object(ctx, object)
    made = fracture.fracture(ctx.scene, obj, count=pieces, seed=seed, impact=impact, spread=spread,
                             rigid=rigid, hide_original=hide_original)
    if rigid:
        _rigid_world_reset(ctx)
    events.emit("scene")
    return {"pieces": [o.name for o in made], "original": obj.name}


def _rigid_world_reset(ctx):
    w = rigid.world(ctx.scene)
    w.sig = None
    w.invalidate()
