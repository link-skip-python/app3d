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
    if not rigid.active(ctx.scene):
        raise ValueError("Nothing to simulate in the scene (rigidbody.add, cloth.add)")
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
                        hide_original=BOOL,
                        interior_color=described(VEC3, "sRGB of the cut faces; default: a rougher, darker copy "
                                                       "of the object's material"),
                        interior_material=described(STRING, "name of an existing material for the cut faces"),
                        glue=described(NUMBER, "kPa holding each piece to its neighbours until a hit tears them "
                                               "apart (0 = loose, default; ~20 stands up and breaks where hit)")))
def op_fracture(ctx, object=None, pieces=20, seed=0, impact=None, spread=None, rigid=True, hide_original=True,
                interior_color=None, interior_material=None, glue=0.0):
    from . import fracture
    obj = _object(ctx, object)
    interior = interior_color
    if interior_material:
        from ..materials.material import _materials
        interior = next((m for m in _materials if m.name == interior_material), None)
        if interior is None:
            raise ValueError(f"No material named {interior_material}")
    made = fracture.fracture(ctx.scene, obj, count=pieces, seed=seed, impact=impact, spread=spread,
                             rigid=rigid, hide_original=hide_original, interior=interior, glue=float(glue or 0.0))
    if rigid:
        _rigid_world_reset(ctx)
    events.emit("scene")
    return {"pieces": [o.name for o in made], "original": obj.name,
            "interior_material": made[0].materials[-1].name if made else None}


def _rigid_world_reset(ctx):
    w = rigid.world(ctx.scene)
    w.sig = None
    w.invalidate()


# -- ballistics --------------------------------------------------------------------------------------
@operator("scene.physics_set", "Physics Settings",
          "Scene-wide physics: gravity (m/s^2, default [0, 0, -9.81]) and time_scale (physics seconds per second of "
          "animation: 1 real time, 0.01 = 100x slow motion, 0.001 to watch a bullet leave the barrel).",
          params=schema(gravity=VEC3, time_scale=NUMBER))
def op_physics_set(ctx, gravity=None, time_scale=None):
    from ..core.mathutils import Vec3
    scene = ctx.scene
    if gravity is not None:
        scene.gravity = Vec3(*(float(c) for c in gravity))
    if time_scale is not None:
        if not 0 < float(time_scale) <= 100:
            raise ValueError("time_scale must be above 0 (and at most 100)")
        scene.time_scale = float(time_scale)
    events.emit("simulation")
    return {"gravity": list(scene.gravity), "time_scale": scene.time_scale}


@operator("ballistics.add", "Add Gun",
          "Make a mesh object a gun that fires along its local +X from its muzzle (the guns from the asset presets "
          "already point that way), and add the bullet objects. aim_at=[x,y,z] turns it to hit that point. Rounds "
          "fly with gravity and air drag through the rigid body world: they push and wake rigid bodies (shatter "
          "rigidbody.fracture pieces), stop in other visible meshes, and glance off at shallow angles. Pair with "
          "scene.physics_set time_scale for slow motion; ballistics.impacts lists the hits.",
          params=schema(object=OBJ, aim_at=VEC3, fire_frame=INTEGER,
                        rounds={"type": "integer", "minimum": 1, "maximum": 500},
                        fire_rate=described(NUMBER, "rounds per minute"),
                        muzzle_velocity=described(NUMBER, "m/s (pistol ~370, rifle ~900)"),
                        caliber_mm=NUMBER, projectile_mass_g=NUMBER, spread_deg=NUMBER,
                        impulse_scale=described(NUMBER, "x the bullet's momentum on what it hits (1 = real)"),
                        ricochet_angle=described(NUMBER, "degrees; flatter hits glance off"),
                        muzzle_offset=described(VEC3, "muzzle in the object's space; default: front of the mesh"),
                        effects=described(BOOL, "add the muzzle flash and impact effects (default true; see "
                                                "ballistics.effects)")))
def op_gun_add(ctx, object=None, aim_at=None, effects=True, **settings):
    from . import ballistics
    from ..core.mathutils import Vec3
    from ..core.scene import Object
    from ..core import models
    from ..materials.material import Material
    gun = ctx.scene.active if object is None else next((o for o in ctx.scene.objects if o.name == object), None)
    if gun is None:
        raise ValueError(f"No object named {object}" if object else "No active object")
    if not isinstance(gun.data, Mesh) and not models.has_model(gun):
        raise ValueError(f"{gun.name} cannot be a gun (use a mesh, or object.add kind=GUN / RIFLE)")
    if ballistics.is_bullet(gun):
        raise ValueError(f"{gun.name} is a bullet")
    sim = base.add_simulation(gun, "ballistics")
    for k, v in settings.items():
        if v is not None:
            sim.settings[k] = tuple(float(c) for c in v) if k == "muzzle_offset" else v
    if aim_at is not None:
        target = Vec3(*(float(c) for c in aim_at))
        for _ in range(3):   # the muzzle sits off the pivot: settle on the line from the muzzle
            m = gun.matrix_world()
            muzzle = m.transform3(ballistics.muzzle_local(gun, ctx.scene))
            gun.rotation = Vec3(*ballistics.rotation_along(tuple(target - muzzle)))
    existing = ballistics.bullets_of(ctx.scene, gun)
    rounds = max(1, min(ballistics.MAX_ROUNDS, int(sim.settings.get("rounds", 1))))
    sim.settings["rounds"] = rounds
    for i, o in existing.items():
        if i >= rounds:
            ctx.scene.unlink(o)
    copper = None
    for i in range(rounds):
        if i in existing:
            continue
        if copper is None:
            copper = Material("Bullet Copper", (0.85, 0.48, 0.30))
            copper.metallic, copper.roughness = 1.0, 0.3
        o = Object(f"{gun.name}_round_{i + 1:03d}", "MESH",
                   ballistics.bullet_mesh(float(sim.settings.get("caliber_mm", 9.0))))
        o.materials = [copper]
        o.props.update(bullet_of=gun.name, round=i)
        o.visible = False
        ctx.scene.link(o, select=False)
    fx = _add_effects(ctx, gun) if effects else {}
    rigid.world(ctx.scene).invalidate()
    events.emit("scene")
    return {"gun": gun.name, "rotation": list(gun.rotation), "rounds": rounds, "effects": sorted(o.name for o in fx.values()),
            "bullets": [o.name for o in sorted(ballistics.bullets_of(ctx.scene, gun).values(), key=lambda b: b.name)],
            "settings": {k: v for k, v in sim.settings.items()}}


def _add_effects(ctx, gun, muzzle_flash=True, impacts=True, flash=None, impact=None):
    from . import gunfx
    if muzzle_flash:
        sim = base.add_simulation(gun, "muzzle_flash")
        sim.settings.update({k: v for k, v in (flash or {}).items() if v is not None})
    if impacts:
        sim = base.add_simulation(gun, "impact_effects")
        sim.settings.update({k: v for k, v in (impact or {}).items() if v is not None})
    return gunfx.make_objects(ctx.scene, gun)


@operator("ballistics.effects", "Gun Effects",
          "Give a gun (ballistics.add) its effects, or change them: a muzzle flash (emissive petals, a point light, "
          "powder sparks, smoke) and, where its rounds hit, sparks (more on ricochets), debris chips that fall to the "
          "floor, dust puffs and bullet holes (scrapes for ricochets) that ride along on rigid bodies. They follow "
          "physics time, so they play in slow motion too. Makes <gun>_flash, _flash_light, _sparks, _debris, _dust, "
          "_smoke and _holes (dust and smoke are volumes: they show in the path tracer, not in Solid shading).",
          params=schema(object=OBJ, muzzle_flash=BOOL, impacts=BOOL,
                        flash_intensity=described(NUMBER, "brightness (default 50): the light gets 200 W per unit"),
                        flash_color=VEC3, smoke_amount=NUMBER,
                        muzzle_sparks=INTEGER, impact_sparks=INTEGER, debris_count=INTEGER,
                        debris_color=VEC3, dust_amount=NUMBER, bullet_holes=BOOL))
def op_gun_effects(ctx, object=None, muzzle_flash=True, impacts=True, flash_intensity=None, flash_color=None,
                   smoke_amount=None, muzzle_sparks=None, impact_sparks=None, debris_count=None, debris_color=None,
                   dust_amount=None, bullet_holes=None):
    gun = ctx.scene.active if object is None else next((o for o in ctx.scene.objects if o.name == object), None)
    if gun is None or "ballistics" not in gun.simulations:
        raise ValueError(f"{object or 'The active object'} is not a gun (use ballistics.add first)")
    col = (lambda c: tuple(float(x) for x in c[:3]) if c is not None else None)
    fx = _add_effects(ctx, gun, muzzle_flash, impacts,
                      flash=dict(flash_intensity=flash_intensity, flash_color=col(flash_color),
                                 smoke_amount=smoke_amount, spark_count=muzzle_sparks),
                      impact=dict(spark_count=impact_sparks, debris_count=debris_count, debris_color=col(debris_color),
                                  dust_amount=dust_amount, bullet_holes=bullet_holes))
    from . import gunfx
    for role in [r for r in gunfx.ROLES if r in fx]:   # switched off: remove those objects
        if role in ("flash", "flash_light", "smoke"):
            off = not muzzle_flash
        else:
            off = not impacts
        if off:
            ctx.scene.unlink(fx.pop(role))
    if not muzzle_flash:
        base.remove_simulation(gun, "muzzle_flash")
    if not impacts:
        base.remove_simulation(gun, "impact_effects")
    gunfx.sync_materials(fx, gun.simulations.get("muzzle_flash") and gun.simulations["muzzle_flash"].settings,
                         gun.simulations.get("impact_effects") and gun.simulations["impact_effects"].settings)
    w = rigid.world(ctx.scene)
    if w.gunfire is not None:
        gunfx.place(ctx.scene, w.gunfire, ctx.scene.frame_current)
    events.emit("scene")
    return {"gun": gun.name, "effects": sorted(o.name for o in fx.values()),
            "muzzle_flash": dict(gun.simulations["muzzle_flash"].settings) if muzzle_flash else None,
            "impact_effects": dict(gun.simulations["impact_effects"].settings) if impacts else None}


@operator("rigidbody.glue_status", "Glue Status",
          "Simulate to `frame` (default: the current one) and report the glue between fracture pieces: joints in "
          "all, how many have broken, and the pairs that broke.", params=schema(frame=INTEGER))
def op_glue_status(ctx, frame=None):
    w = rigid.world(ctx.scene)
    w.impacts(ctx.scene, ctx.scene.frame_current if frame is None else frame)   # steps the world there
    broken = w.broken_glue()
    return {"joints": len(w.glue), "broken": len(broken), "pairs": [[a.name, b.name] for a, b in broken]}


@operator("ballistics.material_set", "Set Ballistic Material",
          "What rounds meet in an object, which decides how far they get through it, how readily they glance off and "
          "its impact effects: Concrete, Brick, Wood, Drywall, Glass, Metal, Flesh or Soft (a 9 mm round gets through "
          "~2 cm of concrete, ~35 cm of wood, ~3 mm of steel, any pane of glass). Without one it is guessed from the "
          "object's material (glass, metal, wood... in the name, transmission, metallic), else Concrete. "
          "material='Auto' goes back to guessing.",
          params=schema(object=OBJ, material=enum("Auto", "Concrete", "Brick", "Wood", "Drywall", "Glass", "Metal",
                                                  "Flesh", "Soft")))
def op_ballistic_material(ctx, object=None, material="Auto"):
    from . import ballistics
    obj = _object(ctx, object)
    if material == "Auto":
        obj.props.pop("ballistic_material", None)
    elif material in ballistics.MATERIALS:
        obj.props["ballistic_material"] = material
    else:
        raise ValueError(f"Unknown material {material!r}: {', '.join(['Auto', *ballistics.MATERIALS])}")
    events.emit("simulation")
    return {"object": obj.name, "material": ballistics.ballistic_material(obj),
            "guessed": "ballistic_material" not in obj.props}


@operator("ballistics.impacts", "List Impacts",
          "Simulate to the last frame (or to `frame`) and list every bullet hit: frame, gun, round, object, material, "
          "position, normal, speed (m/s), energy (J), ricochet, penetrated (went through), exit (where it came out).",
          params=schema(frame=INTEGER))
def op_impacts(ctx, frame=None):
    if not rigid.available():
        raise RuntimeError("Ballistics needs the native core (easy3d._core)")
    return rigid.world(ctx.scene).impacts(ctx.scene, frame)


# -- cloth -------------------------------------------------------------------------------------------
@operator("cloth.add", "Add Cloth",
          "Make a mesh cloth (sim/cloth.py): it falls, drapes over rigid bodies and Collision objects "
          "(collision.add) and hangs from pinned vertices, which ride with the object's keyframes. "
          "Use a finely divided mesh (e.g. a grid of 30x30+). preset: SILK, COTTON (default), DENIM, LEATHER, "
          "RUBBER; the other settings override it. pin_vertices: vertex indices to pin (stored in the vertex "
          "group 'Pin'); or pin_group: an existing vertex group (weight >= 0.5 pins). The simulation runs from "
          "the first frame as the timeline plays (scene.frame_set or rigidbody.bake).",
          params=schema(object=OBJ, preset=enum("SILK", "COTTON", "DENIM", "LEATHER", "RUBBER"),
                        pin_vertices={"type": "array", "items": INTEGER}, pin_group=STRING,
                        vertex_mass=described(NUMBER, "kg per vertex"),
                        tension=described(NUMBER, "stretch resistance (cotton 15)"),
                        bending=described(NUMBER, "fold resistance (silk 0.05, cotton 0.5, denim 10)"),
                        air_damping=NUMBER, friction=NUMBER, pressure=described(NUMBER, "inflates closed meshes"),
                        thickness=described(NUMBER, "m kept from surfaces (default 0.01)"),
                        quality=described(INTEGER, "solver quality 1..20 (default 5)")))
def op_cloth_add(ctx, object=None, preset="COTTON", pin_vertices=None, pin_group=None, **overrides):
    from . import cloth
    obj = _object(ctx, object)
    if "rigid_body" in obj.simulations:
        raise ValueError(f"{obj.name} is a rigid body: remove that first (rigidbody.remove)")
    name = str(preset).capitalize()
    if name not in cloth.PRESETS:
        raise ValueError(f"Unknown preset {preset}: {', '.join(p.upper() for p in cloth.PRESETS)}")
    sim = base.add_simulation(obj, "cloth")
    st = sim.settings
    st.update(cloth.PRESETS[name])
    st["preset"] = name
    for key, value in overrides.items():
        if value is not None:
            st[key] = int(value) if key == "quality" else float(value)
    if pin_vertices:
        n = len(obj.data.verts)
        bad = [i for i in pin_vertices if not 0 <= int(i) < n]
        if bad:
            raise ValueError(f"{obj.name} has {n} vertices: no vertex {bad[0]}")
        weights = [0.0] * n
        for i in pin_vertices:
            weights[int(i)] = 1.0
        obj.data.vertex_groups["Pin"] = weights
        st["pin_group"] = "Pin"
    elif pin_group is not None:
        if pin_group and pin_group not in obj.data.vertex_groups:
            raise ValueError(f"{obj.name} has no vertex group {pin_group!r}: {', '.join(obj.data.vertex_groups) or 'none'}")
        st["pin_group"] = pin_group
    events.emit("simulation")
    return {"object": obj.name, "vertices": len(obj.data.verts), "pinned": len(cloth.pins(obj)), "settings": dict(st)}


@operator("cloth.remove", "Remove Cloth", "Stop an object being cloth (it goes back to its own shape).",
          params=schema(object=OBJ))
def op_cloth_remove(ctx, object=None):
    obj = _object(ctx, object)
    base.remove_simulation(obj, "cloth")
    events.emit("simulation")


@operator("cloth.apply", "Apply Cloth Shape",
          "Make the cloth's shape at the current frame its mesh (e.g. a draped tablecloth to keep), and remove "
          "the cloth simulation.", params=schema(object=OBJ))
def op_cloth_apply(ctx, object=None):
    from ..core import modifiers
    obj = _object(ctx, object)
    if "cloth" not in obj.simulations:
        raise ValueError(f"{obj.name} is not cloth")
    deform = modifiers._deformed(obj, ctx.scene)
    if deform is None:
        raise ValueError("The cloth has not moved yet: go to a later frame first (scene.frame_set)")
    obj.data.verts = [v.copy() for v in deform[1]]
    obj.data.touch()
    base.remove_simulation(obj, "cloth")
    events.emit("simulation")
    return {"object": obj.name, "vertices": len(obj.data.verts)}


@operator("collision.add", "Add Collision",
          "Let cloth collide with a mesh that is not a rigid body (a mannequin, a table); rigid bodies pass "
          "through it. Keyframe it to move it (cloth rides along by friction); its shape is the first frame's.",
          params=schema(object=OBJ, friction=described(NUMBER, "0..10 (default 5)"),
                        thickness=described(NUMBER, "m cloth keeps from it (default 0.02)")))
def op_collision_add(ctx, object=None, friction=None, thickness=None):
    obj = _object(ctx, object)
    sim = base.add_simulation(obj, "collision")
    if friction is not None:
        sim.settings["friction"] = float(friction)
    if thickness is not None:
        sim.settings["thickness_outer"] = float(thickness)
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(sim.settings)}
