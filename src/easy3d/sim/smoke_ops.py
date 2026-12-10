"""Smoke and fire operators for agents and the UI (the simulation itself is sim/smoke.py)."""

from ..core import events
from ..core.mathutils import Vec3
from ..core.operators import INTEGER, NUMBER, STRING, VEC3, described, enum, operator, schema
from . import base, smoke
from .rigid_ops import OBJ, _object

KINDS = {"SMOKE": "Smoke", "FIRE": "Fire", "FIRE_AND_SMOKE": "Fire + Smoke"}
BEHAVIORS = {"INFLOW": "Inflow", "OUTFLOW": "Outflow", "GEOMETRY": "Geometry"}


def _gas_domain(obj, resolution=None):
    sim = base.add_simulation(obj, "fluid_domain")
    sim.settings["domain_type"] = "Gas"
    if resolution is not None:
        sim.settings["resolution"] = max(8, min(512, int(resolution)))
    obj.props["display"] = "BOUNDS"
    return sim


@operator("smoke.domain_add", "Add Smoke Domain",
          "Make a mesh the box smoke and fire are simulated in (its world bounding box; resolution = cells along "
          "the longest side, default 64: 96-128 for detail, slower). It is drawn as its bounds; the smoke renders "
          "in the path tracer. Gas leaves through the walls unless closed_walls.",
          params=schema(object=OBJ, resolution=INTEGER, vorticity=NUMBER,
                        buoyancy=described(NUMBER, "how fast hot gas rises (default 1.5)"),
                        dissipation=described(NUMBER, "smoke fading per second (default 0)"),
                        closed_walls={"type": "boolean"}))
def op_domain_add(ctx, object=None, resolution=None, vorticity=None, buoyancy=None, dissipation=None, closed_walls=None):
    obj = _object(ctx, object)
    st = _gas_domain(obj, resolution).settings
    for key, value in (("vorticity", vorticity), ("buoyancy_heat", buoyancy), ("dissipation", dissipation)):
        if value is not None:
            st[key] = float(value)
    if closed_walls is not None:
        st["closed_walls"] = bool(closed_walls)
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}


@operator("smoke.emitter_add", "Add Smoke / Fire Emitter",
          "Make a mesh inside a smoke domain emit: SMOKE, FIRE (fuel that burns into flame, heat and soot) or "
          "FIRE_AND_SMOKE, from its volume (or surface, for planes). behavior INFLOW (keeps emitting), OUTFLOW "
          "(removes gas), GEOMETRY (emits once at the first frame). It follows its keyframes.",
          params=schema(object=OBJ, kind=enum(*KINDS), behavior=enum(*BEHAVIORS),
                        density=described(NUMBER, "smoke emitted (default 1)"),
                        temperature=described(NUMBER, "heat emitted (default 1; hotter rises faster)"),
                        fuel=described(NUMBER, "fire: fuel emitted (default 1)"),
                        velocity=described(VEC3, "m/s it blows the gas at")))
def op_emitter_add(ctx, object=None, kind="SMOKE", behavior="INFLOW", density=None, temperature=None, fuel=None,
                   velocity=None):
    obj = _object(ctx, object)
    if str(kind).upper() not in KINDS:
        raise ValueError(f"Unknown kind {kind}: {', '.join(KINDS)}")
    if str(behavior).upper() not in BEHAVIORS:
        raise ValueError(f"Unknown behavior {behavior}: {', '.join(BEHAVIORS)}")
    sim = base.add_simulation(obj, "fluid_flow")
    st = sim.settings
    st["flow_type"] = KINDS[str(kind).upper()]
    st["flow_behavior"] = BEHAVIORS[str(behavior).upper()]
    for key, value in (("density", density), ("temperature", temperature), ("fuel", fuel)):
        if value is not None:
            st[key] = float(value)
    if velocity is not None:
        st["velocity"] = tuple(float(c) for c in velocity)
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}


@operator("smoke.obstacle_add", "Add Smoke Obstacle",
          "Make a mesh an obstacle smoke and fire flow around (it follows its keyframes, pushing the gas).",
          params=schema(object=OBJ))
def op_obstacle_add(ctx, object=None):
    obj = _object(ctx, object)
    sim = base.add_simulation(obj, "fluid_effector")
    sim.settings["effector_type"] = "Collision"
    events.emit("simulation")
    return {"object": obj.name}


@operator("smoke.quick", "Quick Smoke / Fire",
          "One step: make the object an emitter (kind SMOKE, FIRE or FIRE_AND_SMOKE) and put a smoke domain around "
          "it with room to rise (height x times the object's size above it). Then scene.frame_set to a later "
          "frame, and render (smoke shows in the path tracer).",
          params=schema(object=OBJ, kind=enum(*KINDS), resolution=INTEGER,
                        height=described(NUMBER, "domain height in object sizes (default 5)")))
def op_quick(ctx, object=None, kind="SMOKE", resolution=64, height=5.0):
    from ..core import modifiers
    from ..core.scene import Object
    from ..core import primitives
    obj = _object(ctx, object)
    op_emitter_add(ctx, object=obj.name, kind=kind)
    m = obj.matrix_world()
    pts = [m.transform3(v) for v in modifiers.evaluated(obj, ctx.scene).verts]
    lo = [min(p[a] for p in pts) for a in range(3)]
    hi = [max(p[a] for p in pts) for a in range(3)]
    size = max(0.05, max(h - l for l, h in zip(lo, hi)))
    mid = [(l + h) / 2 for l, h in zip(lo, hi)]
    half_w = size * 1.5
    top = hi[2] + size * max(1.0, float(height))
    bottom = lo[2] - size * 0.25
    dom = Object(f"{obj.name} Smoke Domain", "MESH", primitives.make_cube(2.0))
    dom.location = Vec3(mid[0], mid[1], (top + bottom) / 2)
    dom.scale = Vec3(half_w, half_w, (top - bottom) / 2)
    ctx.scene.link(dom)
    st = _gas_domain(dom, resolution).settings
    if str(kind).upper() != "SMOKE":
        st["smoke_color"] = (0.25, 0.25, 0.26)   # soot
    events.emit("simulation")
    return {"emitter": obj.name, "domain": dom.name, "bounds": [list(smoke.bounds(dom, ctx.scene)[0]),
                                                                  list(smoke.bounds(dom, ctx.scene)[1])]}


@operator("smoke.bake", "Bake Smoke", "Simulate every smoke domain to the last frame now (playing also bakes).")
def op_bake(ctx):
    if not smoke.available():
        raise RuntimeError("Smoke needs the native core (easy3d._core)")
    if not smoke.domains(ctx.scene):
        raise ValueError("No smoke domain in the scene (smoke.domain_add or smoke.quick)")
    n = smoke.bake(ctx.scene)
    return {"frames_simulated": n, "frames": [ctx.scene.frame_start, ctx.scene.frame_end]}


@operator("smoke.stats", "Smoke Statistics",
          "How much smoke and flame a domain holds at the current frame, and where (to check a simulation "
          "without rendering).", params=schema(object=described(STRING, "Domain; default: the first")))
def op_stats(ctx, object=None):
    doms = smoke.domains(ctx.scene)
    dom = next((d for d in doms if d.name == object), None) if object else (doms[0] if doms else None)
    if dom is None:
        raise ValueError("No such smoke domain")
    c = smoke.cache_of(dom)
    f = c.ensure(ctx.scene, ctx.scene.frame_current)
    out = {"domain": dom.name, "frame": f}
    for name in ("density", "flame"):
        g = c.grid(f, name)
        import struct
        vals = struct.unpack(f"{len(g['values']) // 4}f", g["values"])
        nx, ny = g["nx"], g["ny"]
        total = sum(vals)
        out[name] = {"max": max(vals) if vals else 0.0, "total": total}
        if total > 0:
            t = g["index_to_world"]
            cz = sum(v * (i // (nx * ny)) for i, v in enumerate(vals)) / total
            out[name]["mean_height"] = t[11] + cz * t[10]
    out["resolution"] = [c.cache[f][2]["nx"], c.cache[f][2]["ny"], c.cache[f][2]["nz"]]
    return out


# -- liquids ------------------------------------------------------------------------------------------
LIQUID_BEHAVIORS = {"GEOMETRY": "Geometry", "INFLOW": "Inflow", "OUTFLOW": "Outflow"}


@operator("liquid.domain_add", "Add Liquid Domain",
          "Make a mesh the tank liquid is simulated in (its world bounding box; solid walls; resolution = cells "
          "along the longest side, default 64). It is drawn as its bounds; the water surface is a mesh that "
          "updates every frame.",
          params=schema(object=OBJ, resolution=INTEGER,
                        flip_ratio=described(NUMBER, "0..1: 1 splashy (default 0.95), lower calmer"),
                        mesh_subdivide=described(INTEGER, "surface detail 1..3 (default 1)")))
def op_liquid_domain_add(ctx, object=None, resolution=None, flip_ratio=None, mesh_subdivide=None):
    obj = _object(ctx, object)
    sim = base.add_simulation(obj, "fluid_domain")
    st = sim.settings
    st["domain_type"] = "Liquid"
    if resolution is not None:
        st["resolution"] = max(8, min(400, int(resolution)))
    if flip_ratio is not None:
        st["flip_ratio"] = max(0.0, min(1.0, float(flip_ratio)))
    if mesh_subdivide is not None:
        st["mesh_subdivide"] = max(1, min(3, int(mesh_subdivide)))
    obj.props["display"] = "BOUNDS"
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}


@operator("liquid.add", "Add Liquid",
          "Make a mesh inside a liquid domain a source of liquid: GEOMETRY fills its volume at the first frame "
          "(a dam, water in a glass; the mesh is hidden), INFLOW keeps pouring from it (velocity aims it), "
          "OUTFLOW drains liquid that reaches it. It follows its keyframes. Obstacles: smoke.obstacle_add.",
          params=schema(object=OBJ, behavior=enum(*LIQUID_BEHAVIORS),
                        velocity=described(VEC3, "m/s the liquid starts with / pours at")))
def op_liquid_add(ctx, object=None, behavior="GEOMETRY", velocity=None):
    obj = _object(ctx, object)
    if str(behavior).upper() not in LIQUID_BEHAVIORS:
        raise ValueError(f"Unknown behavior {behavior}: {', '.join(LIQUID_BEHAVIORS)}")
    sim = base.add_simulation(obj, "fluid_flow")
    st = sim.settings
    st["flow_type"] = "Liquid"
    st["flow_behavior"] = LIQUID_BEHAVIORS[str(behavior).upper()]
    if velocity is not None:
        st["velocity"] = tuple(float(c) for c in velocity)
    if st["flow_behavior"] == "Geometry":
        obj.visible = False   # the liquid takes its place
    events.emit("simulation")
    return {"object": obj.name, "settings": dict(st)}


@operator("liquid.bake", "Bake Liquid", "Simulate every liquid domain to the last frame now (playing also bakes).")
def op_liquid_bake(ctx):
    from . import liquid
    if not liquid.available():
        raise RuntimeError("Liquids need the native core (easy3d._core)")
    if not liquid.domains(ctx.scene):
        raise ValueError("No liquid domain in the scene (liquid.domain_add)")
    return {"frames_simulated": liquid.bake(ctx.scene), "frames": [ctx.scene.frame_start, ctx.scene.frame_end]}


@operator("liquid.stats", "Liquid Statistics",
          "Where the liquid is at the current frame: particle count, surface size and bounds (to check a "
          "simulation without rendering).", params=schema(object=described(STRING, "Domain; default: the first")))
def op_liquid_stats(ctx, object=None):
    from . import liquid
    doms = liquid.domains(ctx.scene)
    dom = next((d for d in doms if d.name == object), None) if object else (doms[0] if doms else None)
    if dom is None:
        raise ValueError("No such liquid domain")
    c = liquid.cache_of(dom)
    f = c.ensure(ctx.scene, ctx.scene.frame_current)
    verts, faces = c.surface(f)
    out = {"domain": dom.name, "frame": f, "particles": c.cache[f][2], "surface_triangles": len(faces),
           "center": list(c.cache[f][3])}
    if verts:
        out["bounds"] = [[min(v[a] for v in verts) for a in range(3)], [max(v[a] for v in verts) for a in range(3)]]
    return out


@operator("smoke.export_vdb", "Export Smoke as OpenVDB",
          "Write a smoke domain's frames as OpenVDB files (density, plus flame where something burns) that "
          "Blender, Houdini and other tools read. filepath: a folder (files <domain>_0001.vdb ...) or a name "
          "with #### for the frame number. Simulates the frames first if needed. Will not replace existing files "
          "unless overwrite is true.",
          params=schema(["filepath"], filepath=STRING, object=described(STRING, "Domain; default: the first"),
                        frame_start=INTEGER, frame_end=INTEGER, overwrite={"type": "boolean"}))
def op_export_vdb(ctx, filepath, object=None, frame_start=None, frame_end=None, overwrite=False):
    import os
    from ..core.native import core
    if core is None or not hasattr(core, "write_vdb"):
        raise RuntimeError("Writing OpenVDB files needs the native core (easy3d._core)")
    doms = smoke.domains(ctx.scene)
    dom = next((d for d in doms if d.name == object), None) if object else (doms[0] if doms else None)
    if dom is None:
        raise ValueError("No such smoke domain (smoke.domain_add or smoke.quick)")
    scene = ctx.scene
    first = scene.frame_start if frame_start is None else max(scene.frame_start, int(frame_start))
    last = scene.frame_end if frame_end is None else min(scene.frame_end, int(frame_end))
    if last < first:
        raise ValueError(f"No frames between {first} and {last}")
    path = os.path.abspath(os.path.expanduser(str(filepath)))
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in dom.name)

    def target(f):
        if "#" in os.path.basename(path):
            n = os.path.basename(path).count("#")
            name = os.path.basename(path).replace("#" * n, f"{f:0{n}d}", 1)
            if not name.lower().endswith(".vdb"):
                name += ".vdb"
            return os.path.join(os.path.dirname(path), name)
        return os.path.join(path, f"{safe}_{f:04d}.vdb")

    paths = [target(f) for f in range(first, last + 1)]
    existing = [p for p in paths if os.path.exists(p)]
    if existing and not overwrite:
        raise ValueError(f"{existing[0]} exists ({len(existing)} of the files); pass overwrite=true to replace them")
    os.makedirs(os.path.dirname(paths[0]), exist_ok=True)
    c = smoke.cache_of(dom)
    c.ensure(scene, last)
    written = 0
    for f, p in zip(range(first, last + 1), paths):
        c.ensure(scene, f)
        grids = [c.grid(f, "density")]
        flame = c.grid(f, "flame")
        if flame["max_value"] > 1e-4:
            grids.append(flame)
        core.write_vdb(p, grids)
        written += 1
    return {"domain": dom.name, "files": written, "first": paths[0], "last": paths[-1]}
