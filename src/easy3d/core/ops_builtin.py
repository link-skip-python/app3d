"""Built-in operators. Importing this module registers them.

Implemented operators have a function; everything else is a ``stub_operator``
that reports "not implemented yet". Replace a stub by registering an operator
with the same idname.

``params`` is a JSON schema of the keyword arguments. It drives the MCP tool
schema, so every argument an agent can pass must be described here.
``destructive=True`` makes agents ask the user for approval first.
"""

from . import events, log, primitives
from .operators import (
    BOOL, INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema, stub_operator,
)
from .mathutils import Vec3
from .scene import Mesh, Object
from ..materials.material import new_material
from .. import sim as _sim

ADD_KINDS = [
    "PLANE", "CUBE", "UV_SPHERE", "CYLINDER", "CONE", "TORUS", "ICO_SPHERE", "MONKEY", "GRID",
    "CAMERA", "LIGHT_POINT", "LIGHT_SUN", "LIGHT_SPOT", "LIGHT_AREA", "EMPTY", "FORCE_FIELD",
    "SPEAKER", "HUMAN", "CROWD", "GUN", "RIFLE", "TARGET", "FLUID_DOMAIN",
]
MODE_IDS = ["OBJECT", "EDIT", "SCULPT", "VERTEX_PAINT", "WEIGHT_PAINT", "TEXTURE_PAINT", "POSE"]
OBJ_NAME = described(STRING, "Object name. Omit to use the active object.")


def _resolve(ctx, name=None):
    """Find an object by name, or the active object when name is None."""
    if name is None:
        if ctx.active_object is None:
            raise ValueError("No active object - pass 'name' or select an object first")
        return ctx.active_object
    for o in ctx.scene.objects:
        if o.name == name:
            return o
    raise ValueError(f"No object named {name!r}. Objects: {[o.name for o in ctx.scene.objects]}")


# =========================================================================
# Selection
# =========================================================================


@operator("object.select_all", "Select All", "Select, deselect or toggle every visible object.",
          shortcut="A", params=schema(action=enum("SELECT", "DESELECT", "TOGGLE")))
def select_all(ctx, action="SELECT"):
    scene = ctx.scene
    if action == "TOGGLE":
        action = "DESELECT" if scene.selected else "SELECT"
    if action == "SELECT":
        scene.select_all()
    else:
        scene.deselect_all()


@operator("object.select", "Select Object", "Select an object by name and make it active.",
          params=schema(["name"], name=STRING,
                        extend=described(BOOL, "Keep the current selection and add to it.")))
def select(ctx, name, extend=False):
    obj = _resolve(ctx, name)
    ctx.scene.select(obj, extend=extend)
    return obj


# =========================================================================
# Object
# =========================================================================


@operator("object.add", "Add Object",
          "Add an object at the 3D cursor. Meshes rest on the baseplate. GUN gets ballistics + muzzle "
          "flash, TARGET gets fracture, HUMAN gets a ragdoll, CROWD gets a crowd sim.",
          shortcut="Shift A",
          params=schema(["kind"], kind=enum(*ADD_KINDS),
                        name=described(STRING, "Optional name for the new object."),
                        location=described(VEC3, "Optional world location [x, y, z] in metres (Z is up)."),
                        subdivisions=described(INTEGER, "GRID: cuts per side (default 10; cloth wants 30+)."),
                        size=described(NUMBER, "GRID: width in metres (default 2).")))
def add(ctx, kind="CUBE", name=None, location=None, subdivisions=None, size=None):
    scene = ctx.scene
    lights = {"LIGHT_POINT": "Point", "LIGHT_SUN": "Sun", "LIGHT_SPOT": "Spot", "LIGHT_AREA": "Area"}
    if kind == "PLANE":
        obj = Object("Plane", "MESH", primitives.make_plane())
    elif kind == "CUBE":
        obj = Object("Cube", "MESH", primitives.make_cube())
    elif kind == "UV_SPHERE":
        obj = Object("Sphere", "MESH", primitives.make_uv_sphere())
    elif kind == "CYLINDER":
        obj = Object("Cylinder", "MESH", primitives.make_cylinder())
    elif kind == "CONE":
        obj = Object("Cone", "MESH", primitives.make_cone())
    elif kind == "TORUS":
        obj = Object("Torus", "MESH", primitives.make_torus())
    elif kind == "ICO_SPHERE":
        obj = Object("Icosphere", "MESH", primitives.make_ico_sphere())
    elif kind == "GRID":
        n = max(1, min(500, int(subdivisions))) if subdivisions is not None else 10
        obj = Object("Grid", "MESH", primitives.make_grid(n, n, float(size) if size is not None else 2.0))
    elif kind == "MONKEY":
        label = kind.title().replace("_", " ")
        obj = Object(label.replace(" ", ""), "MESH", primitives.make_placeholder(label))
    elif kind == "CAMERA":
        obj = Object("Camera", "CAMERA")
        obj.props.update(lens=50.0, sensor=36.0, clip_start=0.1, clip_end=1000.0,
                         dof=False, fstop=2.8, focus_distance=10.0)
    elif kind in lights:
        obj = Object(lights[kind], "LIGHT")
        obj.props.update(light_type=lights[kind], power=1000.0 if kind != "LIGHT_SUN" else 3.0,
                         color=(1.0, 1.0, 1.0))
        # Path tracer shape (Blender defaults): soft-shadow radius, sun angle, spot cone, area size
        if kind == "LIGHT_SUN":
            obj.props.update(angle=0.526)
        elif kind == "LIGHT_AREA":
            obj.props.update(size=1.0, size_y=1.0)
        else:
            obj.props.update(radius=0.1)
        if kind == "LIGHT_SPOT":
            obj.props.update(spot_size=45.0, spot_blend=0.15)
    elif kind == "EMPTY":
        obj = Object("Empty", "EMPTY")
    elif kind == "FORCE_FIELD":
        obj = Object("Field", "FORCE_FIELD")
        _sim.add_simulation(obj, "force_field")
    elif kind == "SPEAKER":
        obj = Object("Speaker", "SPEAKER")
        obj.props.update(sound="synth:Gunshot", volume=1.0)
    elif kind == "HUMAN":
        obj = Object("Human", "HUMAN")
        _sim.add_simulation(obj, "ragdoll")
    elif kind == "CROWD":
        obj = Object("Crowd", "EMPTY")
        _sim.add_simulation(obj, "crowd")
    elif kind in ("GUN", "RIFLE"):
        obj = Object("Gun" if kind == "GUN" else "Rifle", "GUN")
        obj.props["gun_model"] = "PISTOL" if kind == "GUN" else "RIFLE"
        _sim.add_simulation(obj, "ballistics")
        _sim.add_simulation(obj, "muzzle_flash")
    elif kind == "TARGET":
        # Faces -X, towards guns (which fire along +X)
        obj = Object("Target", "MESH", primitives.make_box(0.3, 2, 2, "Target"))
        _sim.add_simulation(obj, "fracture")
    elif kind == "FLUID_DOMAIN":
        obj = Object("Fluid Domain", "MESH", primitives.make_cube(4))
        _sim.add_simulation(obj, "fluid_domain")
    else:
        raise ValueError(f"Unknown kind {kind!r}. Valid: {ADD_KINDS}")
    if name:
        obj.name = name
    if location is not None:
        obj.location = Vec3(*location)
    else:
        obj.location = scene.cursor.copy()
        if obj.type == "MESH" and obj.data.verts:
            obj.location.z += max(0.0, -min(v.z for v in obj.data.verts))   # rest on the baseplate
        elif obj.type in ("LIGHT", "CAMERA"):
            obj.location.z += 4.0
    scene.link(obj)
    if kind == "CROWD":
        from ..sim import crowd as _crowd
        _crowd.populate(scene, obj)
        scene.select(obj)
    log.info(f"Added {obj.name}")
    return obj


@operator("object.transform_set", "Set Transform",
          "Set location (metres), rotation (Euler XYZ degrees) and/or scale of an object.",
          params=schema(name=OBJ_NAME, location=VEC3, rotation=VEC3, scale=VEC3))
def transform_set(ctx, name=None, location=None, rotation=None, scale=None):
    obj = _resolve(ctx, name)
    if location is not None:
        obj.location = Vec3(*location)
    if rotation is not None:
        obj.rotation = Vec3(*rotation)
    if scale is not None:
        obj.scale = Vec3(*scale)
    events.emit("transform")
    return obj


@operator("object.rename", "Rename Object", params=schema(["new_name"], name=OBJ_NAME, new_name=STRING))
def rename(ctx, new_name, name=None):
    obj = _resolve(ctx, name)
    ctx.scene.rename(obj, new_name)
    return obj


@operator("object.delete", "Delete",
          "Delete the named objects, or the current selection when 'names' is omitted.",
          shortcut="X", destructive=True,
          params=schema(names={"type": "array", "items": STRING}))
def delete(ctx, names=None):
    objs = [_resolve(ctx, n) for n in names] if names else list(ctx.scene.selected)
    if not objs:
        log.info("Nothing selected to delete")
        return None
    for o in objs:
        ctx.scene.unlink(o)
    log.info(f"Deleted {len(objs)} object(s)")
    return f"deleted {[o.name for o in objs]}"


@operator("object.duplicate", "Duplicate Objects", "Duplicate the selected objects.", shortcut="Shift D")
def duplicate(ctx):
    copies = [ctx.scene.link(o.copy(o.name), select=False) for o in ctx.scene.selected]
    ctx.scene.select_many(copies)
    return copies


@operator("object.hide", "Hide Selected", shortcut="H")
def hide(ctx):
    for o in ctx.scene.selected:
        o.visible = False
    ctx.scene.deselect_all()
    events.emit("scene")


def _shade(ctx, angle, label):
    meshes = [o for o in ctx.scene.selected if isinstance(o.data, Mesh)]
    if not meshes:
        raise ValueError("Select one or more mesh objects first")
    for o in meshes:
        o.data.smooth_angle = angle
    events.emit("scene")
    log.info(f"{label}: {len(meshes)} object(s)")


@operator("object.shade_smooth", "Shade Smooth",
          description="Smooth shading on the selected meshes: every face blends into its neighbours.")
def shade_smooth(ctx):
    _shade(ctx, 180.0, "Shade Smooth")


@operator("object.shade_flat", "Shade Flat", description="Flat (faceted) shading on the selected meshes.")
def shade_flat(ctx):
    _shade(ctx, 0.0, "Shade Flat")


@operator("object.shade_auto_smooth", "Shade Auto Smooth",
          description="Smooth curved areas but keep edges sharper than the angle hard (the default for new meshes).",
          params=schema([], angle=described(NUMBER, "Max angle in degrees between faces that get smoothed "
                                                     "(default 30).")))
def shade_auto_smooth(ctx, angle=30.0):
    if not 0.0 <= float(angle) <= 180.0:
        raise ValueError("angle must be between 0 and 180 degrees")
    _shade(ctx, float(angle), f"Shade Auto Smooth ({float(angle):g} deg)")


@operator("object.reveal", "Reveal Hidden", shortcut="Alt H")
def reveal(ctx):
    for o in ctx.scene.objects:
        o.visible = True
    events.emit("scene")


@operator("object.mode_set", "Set Mode", "Switch interaction mode (needs an active mesh for non-object modes).",
          params=schema(["mode"], mode=enum(*MODE_IDS)))
def mode_set(ctx, mode="OBJECT"):
    if mode != "OBJECT" and (ctx.active_object is None or ctx.active_object.type not in ("MESH", "HUMAN")):
        log.warn("That mode needs an active mesh object")
        return None
    ctx.set_mode(mode)
    return mode


@operator("view.shading_set", "Set Viewport Shading",
          params=schema(["shading"], shading=enum("SOLID", "MATERIAL", "RENDERED")))
def shading_set(ctx, shading="SOLID"):
    ctx.set_shading(shading)
    return shading


# =========================================================================
# Materials
# =========================================================================


@operator("material.new", "New Material", "Create a material on an object and make it active.",
          params=schema(object=OBJ_NAME, name=STRING, base_color=described(VEC3, "RGB 0..1")))
def material_new(ctx, object=None, name="Material", base_color=(0.8, 0.8, 0.8)):
    obj = _resolve(ctx, object)
    mat = new_material(name, base_color)
    obj.materials.append(mat)
    obj.active_material = len(obj.materials) - 1
    events.emit("material")
    return mat


@operator("material.assign", "Assign Material",
          "Put faces in a material slot (Edit Mode's Assign): `faces` (indices) or the selected faces, into `slot` "
          "or the active one. The first assignment puts every other face in slot 0, so an object can have several "
          "materials (e.g. a red body and black trim).",
          params=schema(object=OBJ_NAME, slot=INTEGER, faces=described({"type": "array", "items": {"type": "integer"}},
                                                                        "face indices; default: the selected faces")))
def material_assign(ctx, object=None, slot=None, faces=None):
    obj = _resolve(ctx, object)
    mesh = obj.data
    if not isinstance(mesh, Mesh):
        raise ValueError(f"{obj.name} is not a mesh")
    slot = obj.active_material if slot is None else int(slot)
    if not 0 <= slot < max(1, len(obj.materials)):
        raise ValueError(f"{obj.name} has {len(obj.materials)} material slots")
    chosen = sorted(mesh.selected_faces) if faces is None else [int(i) for i in faces]
    if any(not 0 <= i < len(mesh.faces) for i in chosen):
        raise ValueError(f"face indices go up to {len(mesh.faces) - 1}")
    from . import matslots
    if not matslots.valid(mesh):
        mesh.face_material = [0] * len(mesh.faces)
    for i in chosen:
        mesh.face_material[i] = slot
    mesh.touch()
    events.emit("material")
    return {"object": obj.name, "slot": slot, "faces": len(chosen),
            "slots_used": sorted(set(mesh.face_material))}


@operator("material.slot_remove", "Remove Material Slot",
          "Remove a material slot (default: the active one); its faces go to slot 0, later slots move up.",
          params=schema(object=OBJ_NAME, slot=INTEGER))
def material_slot_remove(ctx, object=None, slot=None):
    obj = _resolve(ctx, object)
    if not obj.materials:
        raise ValueError(f"{obj.name} has no material slots")
    slot = obj.active_material if slot is None else int(slot)
    if not 0 <= slot < len(obj.materials):
        raise ValueError(f"{obj.name} has {len(obj.materials)} material slots")
    obj.materials.pop(slot)
    obj.active_material = max(0, min(obj.active_material - (1 if obj.active_material >= slot else 0),
                                     len(obj.materials) - 1))
    mesh = obj.data
    from . import matslots
    if isinstance(mesh, Mesh) and matslots.valid(mesh):
        mesh.face_material = [0 if s == slot else (s - 1 if s > slot else s) for s in mesh.face_material]
        mesh.touch()
    events.emit("material")
    return {"object": obj.name, "slots": [m.name for m in obj.materials]}


@operator("material.set", "Set Material Values",
          "Change the active material of an object (creates one if missing).",
          params=schema(object=OBJ_NAME, base_color=described(VEC3, "RGB 0..1"),
                        metallic=NUMBER, roughness=NUMBER, emission_strength=NUMBER, alpha=NUMBER))
def material_set(ctx, object=None, base_color=None, metallic=None, roughness=None,
                 emission_strength=None, alpha=None):
    obj = _resolve(ctx, object)
    mat = obj.material() or material_new(ctx, object=obj.name)
    if base_color is not None:
        mat.base_color = tuple(base_color)
    for attr, value in (("metallic", metallic), ("roughness", roughness),
                        ("emission_strength", emission_strength), ("alpha", alpha)):
        if value is not None:
            setattr(mat, attr, float(value))
    events.emit("material")
    return mat


# =========================================================================
# Simulations
# =========================================================================

SIM_IDS = list(_sim.REGISTRY.keys())


@operator("sim.add", "Add Simulation", "Attach a simulation to an object.",
          params=schema(["sim"], object=OBJ_NAME, sim=enum(*SIM_IDS)))
def sim_add(ctx, sim, object=None):
    obj = _resolve(ctx, object)
    _sim.add_simulation(obj, sim)
    return f"{obj.name}: {sim} settings = {obj.simulations[sim].settings}"


@operator("sim.remove", "Remove Simulation", params=schema(["sim"], object=OBJ_NAME, sim=enum(*SIM_IDS)))
def sim_remove(ctx, sim, object=None):
    obj = _resolve(ctx, object)
    _sim.remove_simulation(obj, sim)
    return obj


@operator("sim.set", "Set Simulation Settings",
          "Change settings of a simulation on an object, e.g. {\"muzzle_velocity\": 400}.",
          params=schema(["sim", "settings"], object=OBJ_NAME, sim=enum(*SIM_IDS),
                        settings={"type": "object", "description": "Setting name -> value"}))
def sim_set(ctx, sim, settings, object=None):
    obj = _resolve(ctx, object)
    if sim not in obj.simulations:
        raise ValueError(f"{obj.name} has no {sim} simulation (add it with sim.add)")
    s = obj.simulations[sim]
    unknown = [k for k in settings if k not in s.settings]
    if unknown:
        raise ValueError(f"Unknown settings {unknown}. Valid: {list(s.settings)}")
    s.settings.update(settings)
    events.emit("simulation")
    return f"{obj.name}: {sim} settings = {s.settings}"


@operator("sim.bake_all", "Bake All Simulations", "Bake every simulation in the scene (can take long).",
          destructive=True)
def bake_all(ctx):
    count = 0
    for o in ctx.scene.objects:
        for s in o.simulations.values():
            s.bake(ctx.scene)
            count += 1
    if not count:
        log.info("No simulations in the scene")


@operator("sim.free_all", "Free All Bakes", "Delete every simulation cache.", destructive=True)
def free_all(ctx):
    for o in ctx.scene.objects:
        for s in o.simulations.values():
            s.free_bake()
    log.info("Freed all simulation caches")


# =========================================================================
# Time
# =========================================================================


@operator("scene.frame_set", "Set Frame", params=schema(["frame"], frame=INTEGER))
def frame_set(ctx, frame=1):
    ctx.scene.set_frame(frame)
    return frame


@operator("scene.frame_range_set", "Set Frame Range",
          params=schema(start=INTEGER, end=INTEGER, fps=INTEGER))
def frame_range_set(ctx, start=None, end=None, fps=None):
    s = ctx.scene
    if start is not None:
        s.frame_start = int(start)
    if end is not None:
        s.frame_end = int(end)
    if fps is not None:
        s.fps = int(fps)
    events.emit("frame", s.frame_current)
    return f"{s.frame_start}-{s.frame_end} @ {s.fps} fps"


# =========================================================================
# Stubs - everything below is waiting to be implemented.  TODO(impl)
# =========================================================================

_DESTRUCTIVE_STUBS = {"object.join", "object.transform_apply"}

for _id, _label, _key in [
    # file
    ("wm.import_fbx", "Import FBX (.fbx)", ""),
    ("wm.import_stl", "Import STL (.stl)", ""),
    ("wm.export_fbx", "Export FBX (.fbx)", ""),
    ("wm.export_stl", "Export STL (.stl)", ""),
    ("wm.link", "Link / Append", ""),
    # object
    ("object.parent_set", "Set Parent", "Ctrl P"),
    ("object.join", "Join", "Ctrl J"),
    ("object.transform_apply", "Apply Transform", "Ctrl A"),
    ("object.origin_set", "Set Origin", ""),
    ("object.convert", "Convert To", ""),
    ("object.move_to_collection", "Move to Collection", "M"),
    ("object.snap", "Snap", "Shift S"),
    ("object.constraint_add", "Add Constraint", ""),
    # mesh (Edit Mode)
    # uv / image
    ("uv.smart_project", "Smart UV Project", ""),
    ("uv.pack_islands", "Pack Islands", ""),
    ("image.open", "Open Image", ""),
    ("image.new", "New Image", ""),
    ("image.save", "Save Image", ""),
    # sculpt / paint / pose
    ("sculpt.dyntopo", "Dynamic Topology", ""),
    ("pose.rest", "Clear Pose", ""),
    ("pose.ik_add", "Add IK", "Shift I"),
    # render
    ("render.view_render", "View Render", ""),
    # sound
    ("sound.mixdown", "Mixdown Audio", ""),
    ("sound.import", "Import Audio", ""),
    # help
    ("wm.manual", "Manual", "F1"),
    ("wm.report_bug", "Report a Bug", ""),
]:
    stub_operator(_id, _label, shortcut=_key, destructive=_id in _DESTRUCTIVE_STUBS)

from . import mesh_ops as _mesh_ops  # noqa: E402,F401  (Edit Mode)
from . import modifier_ops as _modifier_ops  # noqa: E402,F401
from . import node_ops as _node_ops  # noqa: E402,F401
from . import sculpt as _sculpt  # noqa: E402,F401
from . import paint as _paint  # noqa: E402,F401
from . import texpaint as _texpaint  # noqa: E402,F401
from ..sim import rigid_ops as _rigid_ops  # noqa: E402,F401
from ..sim import smoke_ops as _smoke_ops  # noqa: E402,F401
from ..sim import human_ops as _human_ops  # noqa: E402,F401
from ..humans import ops as _humans_ops  # noqa: E402,F401  (Rocketbox avatars, real bodies)
from ..humans import hand_ops as _hand_ops  # noqa: E402,F401  (fingers, gripping, holding)
from ..humans import pose_ops as _pose_ops  # noqa: E402,F401  (reach, look at, aim, pose library)
from . import check_ops as _check_ops  # noqa: E402,F401  (scene check, drop to surface)
from . import shot_ops as _shot_ops  # noqa: E402,F401  (camera.frame: shots by name)
from ..audio import sound_ops as _sound_ops  # noqa: E402,F401  (sound, mixdown)
from . import anim_ops as _anim_ops  # noqa: E402,F401  (keyframes)
from . import camera_tools as _camera_tools  # noqa: E402,F401  (track to, shake, orbit, dolly, focus)
from . import edit as _edit  # noqa: E402,F401  (markers / shots, titles, fades)
from . import settings_ops as _settings_ops  # noqa: E402,F401  (light / camera / world / render settings)
from ..io import ops as _io_ops  # noqa: E402,F401  (file, import / export and undo operators)
from ..materials import ops as _material_ops  # noqa: E402,F401  (nodes, images, library, UVs)
from ..render import ops as _render_ops  # noqa: E402,F401  (render.write)
