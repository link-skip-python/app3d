"""USD: Easy3D's native file format (decisions #33, #37, #38) and USD import / export.

A saved scene is an ordinary USD stage that other apps (Blender, Houdini, usdview, Omniverse) can open:

    /World                      Xform, defaultPrim. easy3d:scene = JSON of the scene settings
      /World/Looks/<material>   UsdShade.Material + UsdPreviewSurface (linear colours)
      /World/<object>           UsdGeom.Mesh | Camera | UsdLux light | Xform, with translate /
                                rotateXYZ / scale ops (same order as Easy3D: X, then Y, then Z)

Stage metadata: upAxis = Z, metersPerUnit = 1, timeCodesPerSecond = fps, start/end = frame range.
Everything USD has no schema for is kept in custom `easy3d:` attributes (object type, props,
simulations and settings, modifiers, exact material values and node trees, sequencer...), so
Easy3D -> USD -> Easy3D is lossless while other apps still see the geometry, cameras, lights and
materials. Files without easy3d:scene are imported like any foreign USD (meshes, cameras, lights,
UsdPreviewSurface materials; Y-up stages are converted to Z-up, metersPerUnit to metres).

Needs `usd-core` (pip). .usda is text, .usdc / .usd binary (crate).
"""

import json
import math
import os
import re

from ..core.mathutils import Mat4, Vec3
from ..core.scene import Mesh, Object, OBJECT_TYPES
from ..materials.material import Material
from .meshutil import YUP_TO_ZUP, ZUP_TO_YUP, decompose

FORMAT_VERSION = 1
LIGHT_SCHEMAS = {"Point": "SphereLight", "Sun": "DistantLight", "Spot": "SphereLight", "Area": "RectLight"}


def _pxr():
    try:
        from pxr import Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt
    except ImportError as exc:   # pragma: no cover - depends on the install
        raise ValueError("USD support needs the 'usd-core' package: pip install usd-core") from exc
    return Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt


# -- JSON with tuples / Vec3 kept (props hold colours as tuples, settings may hold Vec3) ---------------

def _enc(v):
    if isinstance(v, Vec3):
        return {"__vec3__": [v.x, v.y, v.z]}
    if isinstance(v, tuple):
        return {"__tuple__": [_enc(x) for x in v]}
    if isinstance(v, list):
        return [_enc(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _enc(x) for k, x in v.items()}
    if isinstance(v, (str, int, float, bool)) or v is None:
        return v
    return {"__repr__": repr(v)}   # unknown object: keep a readable trace instead of failing the save


def _dec(v):
    if isinstance(v, dict):
        if "__vec3__" in v and len(v) == 1:
            return Vec3(*v["__vec3__"])
        if "__tuple__" in v and len(v) == 1:
            return tuple(_dec(x) for x in v["__tuple__"])
        if "__repr__" in v and len(v) == 1:
            return None
        return {k: _dec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def dumps(v):
    return json.dumps(_enc(v), separators=(",", ":"))


def loads(s):
    return _dec(json.loads(s)) if s else None


def _lin(c):
    return max(0.0, float(c)) ** 2.2


def _srgb(c):
    return max(0.0, float(c)) ** (1.0 / 2.2)


def prim_name(name, taken):
    """A valid, unique USD prim name for an object/material name."""
    base = re.sub(r"[^A-Za-z0-9_]", "_", name) or "_"
    if base[0].isdigit():
        base = "_" + base
    out, i = base, 1
    while out in taken:
        out = f"{base}_{i}"
        i += 1
    taken.add(out)
    return out


# =============================================================================
# Writing
# =============================================================================

def _scene_settings(scene):
    import dataclasses
    return {
        "format": FORMAT_VERSION, "name": scene.name,
        "frame_current": scene.frame_current, "frame_start": scene.frame_start, "frame_end": scene.frame_end,
        "fps": scene.fps, "cursor": scene.cursor, "gravity": scene.gravity, "unit_system": scene.unit_system,
        "time_scale": scene.time_scale, "sound": dict(scene.sound),
        "markers": [dict(m) for m in scene.markers], "strips": [dict(s) for s in scene.strips],
        "render": dict(vars(scene.render)), "world": dict(vars(scene.world)),
        "node_trees": {k: t.to_dict() for k, t in scene.node_trees.items()},
        "sequencer": [dataclasses.asdict(t) for t in scene.sequencer.tracks] if scene.sequencer else None,
        "selected": [o.name for o in scene.selected], "active": scene.active.name if scene.active else None,
    }


def write(path, scene, objects=None, native=True):
    """Write `scene` (or just `objects`) to a USD file. native=False leaves out the scene settings
    (plain USD export). The file is written next to `path` first and then moved over it, so a failed
    save never destroys the previous file."""
    Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt = _pxr()
    objects = list(scene.objects if objects is None else objects)
    stage = Usd.Stage.CreateInMemory()
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.z)
    UsdGeom.SetStageMetersPerUnit(stage, 1.0)
    stage.SetTimeCodesPerSecond(scene.fps)
    stage.SetFramesPerSecond(scene.fps)
    stage.SetStartTimeCode(scene.frame_start)
    stage.SetEndTimeCode(scene.frame_end)
    world = UsdGeom.Xform.Define(stage, "/World")
    stage.SetDefaultPrim(world.GetPrim())
    stage.GetRootLayer().customLayerData = {"creator": "Easy3D"}
    if native:
        world.GetPrim().CreateAttribute("easy3d:scene", Sdf.ValueTypeNames.String).Set(dumps(_scene_settings(scene)))

    # -- materials --------------------------------------------------------------------
    mats, mat_paths = [], {}
    for o in objects:
        for m in o.materials:
            if m not in mats:
                mats.append(m)
    if mats:
        UsdGeom.Scope.Define(stage, "/World/Looks")
    taken = set()
    for m in mats:
        path_ = f"/World/Looks/{prim_name(m.name, taken)}"
        mat = UsdShade.Material.Define(stage, path_)
        sh = UsdShade.Shader.Define(stage, path_ + "/PreviewSurface")
        sh.CreateIdAttr("UsdPreviewSurface")
        sh.CreateInput("diffuseColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*(_lin(c) for c in m.base_color)))
        sh.CreateInput("metallic", Sdf.ValueTypeNames.Float).Set(float(m.metallic))
        sh.CreateInput("roughness", Sdf.ValueTypeNames.Float).Set(float(m.roughness))
        sh.CreateInput("opacity", Sdf.ValueTypeNames.Float).Set(float(m.alpha))
        em = [_lin(c) * m.emission_strength for c in m.emission]
        sh.CreateInput("emissiveColor", Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(*em))
        mat.CreateSurfaceOutput().ConnectToSource(sh.ConnectableAPI(), "surface")
        mat.GetPrim().CreateAttribute("easy3d:material", Sdf.ValueTypeNames.String).Set(dumps(m.to_dict()))
        mat_paths[id(m)] = path_

    # -- objects --------------------------------------------------------------------------
    taken = {"Looks"}
    for order, o in enumerate(objects):
        p = f"/World/{prim_name(o.name, taken)}"
        if o.type == "MESH" and isinstance(o.data, Mesh):
            mesh = o.data
            g = UsdGeom.Mesh.Define(stage, p)
            g.CreatePointsAttr(Vt.Vec3fArray([Gf.Vec3f(v.x, v.y, v.z) for v in mesh.verts]))
            g.CreateFaceVertexCountsAttr(Vt.IntArray([len(f) for f in mesh.faces]))
            g.CreateFaceVertexIndicesAttr(Vt.IntArray([i for f in mesh.faces for i in f]))
            g.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
            if mesh.verts:
                lo = [min(v[i] for v in mesh.verts) for i in range(3)]
                hi = [max(v[i] for v in mesh.verts) for i in range(3)]
                g.CreateExtentAttr(Vt.Vec3fArray([Gf.Vec3f(*lo), Gf.Vec3f(*hi)]))
            xf, prim = g, g.GetPrim()
            _write_layers(g, mesh, UsdGeom, Sdf, Vt, Gf)
            prim.CreateAttribute("easy3d:smoothAngle", Sdf.ValueTypeNames.Float).Set(float(mesh.smooth_angle))
            prim.CreateAttribute("easy3d:meshName", Sdf.ValueTypeNames.String).Set(mesh.name)
        elif o.type == "CAMERA":
            cam = UsdGeom.Camera.Define(stage, p)
            cam.CreateFocalLengthAttr(float(o.props.get("lens", 50.0)))
            cam.CreateHorizontalApertureAttr(float(o.props.get("sensor", 36.0)))
            cam.CreateClippingRangeAttr(Gf.Vec2f(float(o.props.get("clip_start", 0.1)),
                                                 float(o.props.get("clip_end", 1000.0))))
            xf, prim = cam, cam.GetPrim()
        elif o.type == "LIGHT":
            kind = o.props.get("light_type", "Point")
            schema = getattr(UsdLux, LIGHT_SCHEMAS.get(kind, "SphereLight"))
            light = schema.Define(stage, p)
            light.CreateColorAttr(Gf.Vec3f(*(float(c) for c in o.props.get("color", (1, 1, 1)))))
            power = float(o.props.get("power", 1000.0))
            light.CreateIntensityAttr(power if kind == "Sun" else power / (4 * math.pi))
            if kind in ("Point", "Spot"):
                light.CreateRadiusAttr(0.05)
                light.CreateTreatAsPointAttr(True)
            if kind == "Spot":
                UsdLux.ShapingAPI.Apply(light.GetPrim()).CreateShapingConeAngleAttr(
                    float(o.props.get("spot_size", 45.0)) / 2.0)
            xf, prim = light, light.GetPrim()
        else:
            xf = UsdGeom.Xform.Define(stage, p)
            prim = xf.GetPrim()
        xf.AddTranslateOp().Set(Gf.Vec3d(*o.location))
        xf.AddRotateXYZOp().Set(Gf.Vec3f(*o.rotation))
        xf.AddScaleOp().Set(Gf.Vec3f(*o.scale))
        if not o.visible:
            UsdGeom.Imageable(prim).CreateVisibilityAttr(UsdGeom.Tokens.invisible)
        S = Sdf.ValueTypeNames.String
        prim.CreateAttribute("easy3d:name", S).Set(o.name)
        prim.CreateAttribute("easy3d:type", S).Set(o.type)
        prim.CreateAttribute("easy3d:order", Sdf.ValueTypeNames.Int).Set(order)
        prim.CreateAttribute("easy3d:props", S).Set(dumps(o.props))
        prim.CreateAttribute("easy3d:simulations", S).Set(dumps({k: s.settings for k, s in o.simulations.items()}))
        prim.CreateAttribute("easy3d:modifiers", S).Set(dumps(o.modifiers))
        prim.CreateAttribute("easy3d:constraints", S).Set(dumps(o.constraints))
        prim.CreateAttribute("easy3d:activeMaterial", Sdf.ValueTypeNames.Int).Set(int(o.active_material))
        if o.parent is not None:
            prim.CreateAttribute("easy3d:parent", S).Set(o.parent.name)
        if o.materials:
            prim.CreateRelationship("easy3d:materials").SetTargets(
                [Sdf.Path(mat_paths[id(m)]) for m in o.materials])
            active = o.material() or o.materials[0]
            UsdShade.MaterialBindingAPI.Apply(prim).Bind(UsdShade.Material.Get(stage, mat_paths[id(active)]))
            _bind_slots(o, prim, stage, mat_paths, UsdGeom, UsdShade)

    root, ext = os.path.splitext(path)
    tmp = f"{root}.saving{ext or '.usdc'}"
    if not stage.GetRootLayer().Export(tmp):
        raise ValueError(f"Could not write {path}")
    os.replace(tmp, path)
    return len(objects)


# =============================================================================
# Reading
# =============================================================================

def _xform(prim, UsdGeom):
    """(location, rotation, scale) from the authored ops when they are Easy3D's own T/R/S,
    else None (use the computed matrix)."""
    ops = UsdGeom.Xformable(prim).GetOrderedXformOps()
    kinds = [op.GetOpType() for op in ops]
    T, R, S = UsdGeom.XformOp.TypeTranslate, UsdGeom.XformOp.TypeRotateXYZ, UsdGeom.XformOp.TypeScale
    if kinds and all(k in (T, R, S) for k in kinds) and len(set(kinds)) == len(kinds) and kinds == sorted(
            kinds, key=[T, R, S].index):
        vals = {op.GetOpType(): op.Get() for op in ops}
        return (Vec3(*vals.get(T, (0, 0, 0))), Vec3(*vals.get(R, (0, 0, 0))), Vec3(*vals.get(S, (1, 1, 1))))
    return None


def _attr(prim, name, default=None):
    a = prim.GetAttribute(name)
    if a and a.HasAuthoredValue():
        return a.Get()
    return default


def _preview_material(mat_prim, UsdShade):
    """Material from an Easy3D easy3d:material or a UsdPreviewSurface (or nothing usable)."""
    data = _attr(mat_prim, "easy3d:material")
    if data:
        return Material.from_dict(loads(data))
    mat = Material(mat_prim.GetName())
    surf = UsdShade.Material(mat_prim).ComputeSurfaceSource()
    shader = surf[0] if surf and surf[0] else None
    if shader:
        def inp(name, default):
            i = shader.GetInput(name)
            return i.Get() if i and i.Get() is not None else default
        mat.base_color = tuple(_srgb(c) for c in inp("diffuseColor", (0.8, 0.8, 0.8)))
        mat.metallic = float(inp("metallic", 0.0))
        mat.roughness = float(inp("roughness", 0.5))
        mat.alpha = float(inp("opacity", 1.0))
        em = list(inp("emissiveColor", (0, 0, 0)))
        if any(em):
            peak = max(em)
            mat.emission = tuple(_srgb(c / peak) for c in em)
            mat.emission_strength = float(peak)
    return mat


def read(path):
    """Read a USD file. Returns a dict:
        objects   [Object] in order (nothing linked yet)
        materials [Material]
        settings  dict of scene settings (Easy3D files) or None (foreign USD)
    """
    Gf, Sdf, Usd, UsdGeom, UsdLux, UsdShade, Vt = _pxr()
    stage = Usd.Stage.Open(path)
    if stage is None:
        raise ValueError(f"Could not open {path}")
    world = stage.GetPrimAtPath("/World")
    settings = loads(_attr(world, "easy3d:scene")) if world else None
    native = settings is not None

    up = UsdGeom.GetStageUpAxis(stage)
    to_zup = YUP_TO_ZUP if up == UsdGeom.Tokens.y else Mat4()
    to_src = ZUP_TO_YUP if up == UsdGeom.Tokens.y else Mat4()
    mpu = UsdGeom.GetStageMetersPerUnit(stage) or 1.0
    xcache = UsdGeom.XformCache(Usd.TimeCode.Default())

    mat_by_path, materials = {}, []

    def material_for(p):
        key = str(p.GetPath())
        if key not in mat_by_path:
            m = _preview_material(p, UsdShade)
            mat_by_path[key] = m
            materials.append(m)
        return mat_by_path[key]

    objects, parents = [], {}
    it = iter(Usd.PrimRange(stage.GetPseudoRoot(), Usd.TraverseInstanceProxies()))
    for prim in it:
        if prim.IsA(UsdShade.Material):
            it.PruneChildren()
            continue
        if (world and prim.GetPath() == world.GetPath()) or not prim.IsA(UsdGeom.Imageable):
            continue
        etype = _attr(prim, "easy3d:type")
        if prim.IsA(UsdGeom.Mesh):
            obj = _read_mesh(prim, UsdGeom, native)
        elif prim.IsA(UsdGeom.Camera):
            obj = _read_camera(prim, UsdGeom)
        elif any(prim.IsA(getattr(UsdLux, s)) for s in ("SphereLight", "DistantLight", "RectLight", "DiskLight")):
            obj = _read_light(prim, UsdLux)
        elif native and etype:
            obj = Object(_attr(prim, "easy3d:name", prim.GetName()), etype if etype in OBJECT_TYPES else "EMPTY")
        else:
            continue
        if obj is None:
            continue
        if native:
            trs = _xform(prim, UsdGeom)
            if trs is None:
                trs = decompose(_gf_to_mat4(xcache.GetLocalToWorldTransform(prim)))
            obj.location, obj.rotation, obj.scale = trs
            _read_easy3d(prim, obj)
            parent = _attr(prim, "easy3d:parent")
            if parent:
                parents[obj] = parent
        else:
            # meshes get their vertices converted to Z-up, so the transform is C * W * C^-1;
            # cameras and lights keep their own -Z forward / +Y up axes, so only C * W
            m = to_zup @ _gf_to_mat4(xcache.GetLocalToWorldTransform(prim))
            if obj.type == "MESH" and up == UsdGeom.Tokens.y:
                m = m @ to_src
                for v in obj.data.verts:
                    v.x, v.y, v.z = v.x, -v.z, v.y
            if mpu != 1.0:
                m = Mat4.scale((mpu, mpu, mpu)) @ m
            obj.location, obj.rotation, obj.scale = decompose(m)
        rel = prim.GetRelationship("easy3d:materials")
        targets = rel.GetTargets() if rel else []
        if targets:
            obj.materials = [material_for(stage.GetPrimAtPath(t)) for t in targets if stage.GetPrimAtPath(t)]
            obj.active_material = min(int(_attr(prim, "easy3d:activeMaterial", 0)), max(0, len(obj.materials) - 1))
        else:
            bound = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()[0]
            if bound:
                obj.materials = [material_for(bound.GetPrim())]
        obj._order = _attr(prim, "easy3d:order", len(objects))
        objects.append(obj)
    objects.sort(key=lambda o: o._order)
    for o in objects:
        del o._order
    by_name = {o.name: o for o in objects}
    for o, pname in parents.items():
        o.parent = by_name.get(pname)
    if not objects and not native:
        raise ValueError(f"{os.path.basename(path)} has no meshes, cameras or lights")
    return {"objects": objects, "materials": materials, "settings": settings}


def _gf_to_mat4(gm):
    # Gf matrices are row-vector (p * M): transpose into Easy3D's column-vector convention
    return Mat4([gm[c][r] for r in range(4) for c in range(4)])


def _bind_slots(o, prim, stage, mat_paths, UsdGeom, UsdShade):
    """Faces in several material slots: a materialBind GeomSubset per slot, so other USD tools
    see them (Easy3D reads the easy3d_material primvar back)."""
    from ..core import matslots
    mesh = o.data
    if not isinstance(mesh, Mesh) or not matslots.valid(mesh) or len(set(mesh.face_material)) < 2:
        return
    g = UsdGeom.Mesh(prim)
    if not g:
        return
    for s in sorted(set(mesh.face_material)):
        mat = matslots.slot_material(o, s)
        if mat is None or id(mat) not in mat_paths:
            continue
        faces = [i for i, k in enumerate(mesh.face_material) if k == s]
        sub = UsdGeom.Subset.CreateGeomSubset(g, f"slot{s}", UsdGeom.Tokens.face, faces,
                                              UsdShade.Tokens.materialBind)
        UsdShade.MaterialBindingAPI.Apply(sub.GetPrim()).Bind(UsdShade.Material.Get(stage, mat_paths[id(mat)]))


def _write_layers(g, mesh, UsdGeom, Sdf, Vt, Gf):
    """UVs (primvar st, face-varying), vertex colours (displayColor / displayOpacity, vertex),
    vertex groups (primvars easy3d_group_<i>, vertex; names in easy3d:vertexGroups) and material
    slots per face (primvar easy3d_material, uniform)."""
    from ..core import matslots
    from ..core import uvs as uvmod
    pv = UsdGeom.PrimvarsAPI(g)
    if matslots.valid(mesh):
        pv.CreatePrimvar("easy3d_material", Sdf.ValueTypeNames.IntArray, UsdGeom.Tokens.uniform).Set(
            Vt.IntArray([int(s) for s in mesh.face_material]))
    if uvmod.valid(mesh):
        st = pv.CreatePrimvar("st", Sdf.ValueTypeNames.TexCoord2fArray, UsdGeom.Tokens.faceVarying)
        st.Set(Vt.Vec2fArray([Gf.Vec2f(float(u), float(v)) for c in mesh.uvs for u, v in c]))
    if mesh.colors_valid():
        g.CreateDisplayColorPrimvar(UsdGeom.Tokens.vertex).Set(
            Vt.Vec3fArray([Gf.Vec3f(*[float(x) for x in c[:3]]) for c in mesh.vertex_colors]))
        g.CreateDisplayOpacityPrimvar(UsdGeom.Tokens.vertex).Set(
            Vt.FloatArray([float(c[3]) if len(c) > 3 else 1.0 for c in mesh.vertex_colors]))
    names = [k for k, w in mesh.vertex_groups.items() if len(w) == len(mesh.verts)]
    if names:
        for i, k in enumerate(names):
            pv.CreatePrimvar(f"easy3d_group_{i}", Sdf.ValueTypeNames.FloatArray, UsdGeom.Tokens.vertex).Set(
                Vt.FloatArray([float(x) for x in mesh.vertex_groups[k]]))
        g.GetPrim().CreateAttribute("easy3d:vertexGroups", Sdf.ValueTypeNames.StringArray).Set(Vt.StringArray(names))
    if mesh.active_group:
        g.GetPrim().CreateAttribute("easy3d:activeGroup", Sdf.ValueTypeNames.String).Set(mesh.active_group)


def _read_layers(g, prim, mesh, UsdGeom):
    pv = UsdGeom.PrimvarsAPI(g)
    n_corners = sum(len(f) for f in mesh.faces)
    st = pv.GetPrimvar("st")
    if st and st.HasValue() and st.GetInterpolation() == UsdGeom.Tokens.faceVarying:
        vals = st.ComputeFlattened()
        if vals is not None and len(vals) == n_corners:
            out, k = [], 0
            for f in mesh.faces:
                out.append(tuple((float(vals[k + i][0]), float(vals[k + i][1])) for i in range(len(f))))
                k += len(f)
            mesh.uvs = out
    dc = g.GetDisplayColorPrimvar()
    if dc and dc.HasValue() and dc.GetInterpolation() in (UsdGeom.Tokens.vertex, UsdGeom.Tokens.varying):
        cols = dc.ComputeFlattened()
        if cols is not None and len(cols) == len(mesh.verts):
            op = g.GetDisplayOpacityPrimvar()
            alpha = op.ComputeFlattened() if op and op.HasValue() else None
            if alpha is None or len(alpha) != len(cols):
                alpha = [1.0] * len(cols)
            mesh.vertex_colors = [(float(c[0]), float(c[1]), float(c[2]), float(a)) for c, a in zip(cols, alpha)]
    slots = pv.GetPrimvar("easy3d_material")
    if slots and slots.HasValue():
        vals = slots.Get()
        if vals is not None and len(vals) == len(mesh.faces):
            mesh.face_material = [int(s) for s in vals]
    names = _attr(prim, "easy3d:vertexGroups")
    for i, k in enumerate(names or []):
        p = pv.GetPrimvar(f"easy3d_group_{i}")
        vals = p.ComputeFlattened() if p and p.HasValue() else None
        if vals is not None and len(vals) == len(mesh.verts):
            mesh.vertex_groups[str(k)] = [float(x) for x in vals]
    active = _attr(prim, "easy3d:activeGroup")
    if active:
        mesh.active_group = str(active)


def _read_mesh(prim, UsdGeom, native):
    g = UsdGeom.Mesh(prim)
    pts = g.GetPointsAttr().Get() or []
    counts = g.GetFaceVertexCountsAttr().Get() or []
    idx = g.GetFaceVertexIndicesAttr().Get() or []
    faces, k = [], 0
    for c in counts:
        faces.append(tuple(idx[k:k + c]))
        k += c
    if g.GetOrientationAttr().Get() == UsdGeom.Tokens.leftHanded:
        faces = [tuple(reversed(f)) for f in faces]
    name = _attr(prim, "easy3d:name", prim.GetName())
    mesh = Mesh([tuple(p) for p in pts], [f for f in faces if len(f) >= 3], _attr(prim, "easy3d:meshName", name))
    if g.GetOrientationAttr().Get() != UsdGeom.Tokens.leftHanded:
        _read_layers(g, prim, mesh, UsdGeom)
    sa = _attr(prim, "easy3d:smoothAngle")
    if sa is not None:
        mesh.smooth_angle = float(sa)
    elif not native and g.GetSubdivisionSchemeAttr().Get() not in (None, UsdGeom.Tokens.none):
        mesh.smooth_angle = 180.0   # subdivision surfaces are meant to look smooth
    return Object(name, "MESH", mesh)


def _read_camera(prim, UsdGeom):
    cam = UsdGeom.Camera(prim)
    obj = Object(_attr(prim, "easy3d:name", prim.GetName()), "CAMERA")
    clip = cam.GetClippingRangeAttr().Get() or (0.1, 1000.0)
    obj.props.update(lens=float(cam.GetFocalLengthAttr().Get() or 50.0),
                     sensor=float(cam.GetHorizontalApertureAttr().Get() or 36.0),
                     clip_start=float(clip[0]), clip_end=float(clip[1]))
    return obj


def _read_light(prim, UsdLux):
    name = _attr(prim, "easy3d:name", prim.GetName())
    obj = Object(name, "LIGHT")
    kind = ("Sun" if prim.IsA(UsdLux.DistantLight) else "Area" if prim.IsA(UsdLux.RectLight)
            or prim.IsA(UsdLux.DiskLight) else "Spot" if prim.HasAPI(UsdLux.ShapingAPI) else "Point")
    light = UsdLux.LightAPI(prim)
    intensity = float(light.GetIntensityAttr().Get() or 1.0) * 2 ** float(light.GetExposureAttr().Get() or 0.0)
    obj.props.update(light_type=kind, color=tuple(light.GetColorAttr().Get() or (1, 1, 1)),
                     power=intensity if kind == "Sun" else intensity * 4 * math.pi)
    return obj


def _read_easy3d(prim, obj):
    """Easy3D's own attributes (exact props, simulations...) over what the schemas gave."""
    from .. import sim as _sim
    props = loads(_attr(prim, "easy3d:props"))
    if props is not None:
        obj.props = props
    obj.modifiers = loads(_attr(prim, "easy3d:modifiers")) or []
    obj.constraints = loads(_attr(prim, "easy3d:constraints")) or []
    vis = prim.GetAttribute("visibility")
    obj.visible = not (vis and vis.Get() == "invisible")
    for sid, settings in (loads(_attr(prim, "easy3d:simulations")) or {}).items():
        if sid in _sim.REGISTRY:
            s = _sim.add_simulation(obj, sid)
            s.settings.update({k: v for k, v in settings.items() if k in s.settings})
