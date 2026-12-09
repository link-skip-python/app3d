"""Modifier stack operators (core/modifiers.py does the work)."""

from . import events
from . import modifiers as mods
from .operators import BOOL, INTEGER, STRING, described, enum, operator, schema
from .scene import Mesh

OBJ = described(STRING, "Mesh object; default: the active object")
WHICH = described({"type": ["integer", "string"]}, "Modifier index or name; default: the last one")


def _object(ctx, name=None):
    obj = ctx.scene.active if name is None else next((o for o in ctx.scene.objects if o.name == name), None)
    if obj is None:
        raise ValueError(f"No object named {name}" if name else "No active object")
    if not isinstance(obj.data, Mesh):
        raise ValueError(f"{obj.name} is not a mesh; modifiers work on meshes")
    return obj


def _index(obj, which):
    if not obj.modifiers:
        raise ValueError(f"{obj.name} has no modifiers")
    if which is None:
        return len(obj.modifiers) - 1
    if isinstance(which, int) and not isinstance(which, bool):
        if not -len(obj.modifiers) <= which < len(obj.modifiers):
            raise ValueError(f"{obj.name} has {len(obj.modifiers)} modifiers; no index {which}")
        return which % len(obj.modifiers)
    for i, m in enumerate(obj.modifiers):
        if m.get("name") == which:
            return i
    raise ValueError(f"{obj.name} has no modifier named {which!r}: "
                     f"{', '.join(m.get('name', '?') for m in obj.modifiers)}")


def _unique_name(obj, base):
    names = {m.get("name") for m in obj.modifiers}
    if base not in names:
        return base
    n = 1
    while f"{base}.{n:03d}" in names:
        n += 1
    return f"{base}.{n:03d}"


def _changed(obj):
    events.emit("geometry", obj)
    events.emit("modifiers", obj)
    events.emit("redraw")
    m = mods.evaluated(obj)
    return {"object": obj.name, "modifiers": [dict(x) for x in obj.modifiers],
            "evaluated_verts": len(m.verts), "evaluated_faces": len(m.faces)}


def _types_doc():
    return "; ".join(f"{t} ({', '.join(f'{k}={v!r}' for k, v in d.items())})"
                     for t, (_, d, _) in mods.TYPES.items())


@operator("object.modifier_add", "Add Modifier",
          "Add a non-destructive modifier to the end of an object's stack. Types and their settings: "
          + _types_doc() + ". BOOLEAN's 'object' names the cutter (it follows the cutter live).",
          params=schema(["type"], type=enum(*mods.TYPES), object=OBJ,
                        settings=described({"type": "object"}, "Setting overrides, e.g. {\"levels\": 3}"),
                        name=STRING))
def modifier_add(ctx, type, object=None, settings=None, name=None):
    obj = _object(ctx, object)
    m = mods.new(type.upper(), **(settings or {}))
    m["name"] = _unique_name(obj, name or m["name"])
    if m["type"] == "BOOLEAN" and m.get("object"):
        if not any(o.name == m["object"] for o in ctx.scene.objects):
            raise ValueError(f"No object named {m['object']} to cut with")
    obj.modifiers.append(m)
    return _changed(obj)


@operator("object.modifier_set", "Set Modifier Settings",
          "Change settings of a modifier (also name, show_viewport, show_render).",
          params=schema(["settings"], object=OBJ, modifier=WHICH,
                        settings=described({"type": "object"}, "Settings to change")))
def modifier_set(ctx, settings, object=None, modifier=None):
    obj = _object(ctx, object)
    m = obj.modifiers[_index(obj, modifier)]
    defaults = mods.TYPES[m["type"]][1]
    allowed = set(defaults) | {"name", "show_viewport", "show_render"}
    bad = set(settings) - allowed
    if bad:
        raise ValueError(f"{m['type']} has no setting {', '.join(sorted(bad))}; it has {', '.join(sorted(allowed))}")
    for k, v in settings.items():
        d = defaults.get(k)
        if isinstance(d, bool):
            v = bool(v)
        elif isinstance(d, int):
            v = int(v)
        elif isinstance(d, float):
            v = float(v)
        elif isinstance(d, list):
            v = list(v)
            if len(v) != len(d):
                raise ValueError(f"{k} needs {len(d)} values")
        if k == "name" and v != m["name"]:
            v = _unique_name(obj, str(v))
        m[k] = v
    return _changed(obj)


@operator("object.modifier_remove", "Remove Modifier", "Remove a modifier from the stack.",
          params=schema(object=OBJ, modifier=WHICH))
def modifier_remove(ctx, object=None, modifier=None):
    obj = _object(ctx, object)
    del obj.modifiers[_index(obj, modifier)]
    return _changed(obj)


@operator("object.modifier_move", "Move Modifier", "Move a modifier up or down the stack, or to an index.",
          params=schema(object=OBJ, modifier=WHICH, direction=enum("UP", "DOWN"),
                        index=described(INTEGER, "Target position (instead of direction)")))
def modifier_move(ctx, object=None, modifier=None, direction="UP", index=None):
    obj = _object(ctx, object)
    i = _index(obj, modifier)
    j = index if index is not None else i + (-1 if direction == "UP" else 1)
    j = max(0, min(len(obj.modifiers) - 1, j))
    obj.modifiers.insert(j, obj.modifiers.pop(i))
    return _changed(obj)


@operator("object.modifier_apply", "Apply Modifier",
          "Bake a modifier into the mesh (with every modifier above it) and remove it from the stack.",
          params=schema(object=OBJ, modifier=WHICH))
def modifier_apply(ctx, object=None, modifier=None):
    obj = _object(ctx, object)
    mods.apply(obj, _index(obj, modifier), ctx.scene)
    return _changed(obj)


@operator("object.modifier_apply_all", "Apply All Modifiers", "Bake the whole stack into the mesh.",
          params=schema(object=OBJ, visible_only=described(BOOL, "Skip modifiers hidden in the viewport")))
def modifier_apply_all(ctx, object=None, visible_only=False):
    obj = _object(ctx, object)
    if visible_only:
        obj.modifiers = [m for m in obj.modifiers if m.get("show_viewport", True)]
    if obj.modifiers:
        mods.apply(obj, len(obj.modifiers) - 1, ctx.scene)
    return _changed(obj)


@operator("object.modifier_list", "List Modifiers", "The object's modifier stack and its evaluated size.",
          params=schema(object=OBJ), undo=False)
def modifier_list(ctx, object=None):
    obj = _object(ctx, object)
    m = mods.evaluated(obj)
    return {"object": obj.name, "modifiers": [dict(x) for x in obj.modifiers],
            "types": {t: d for t, (_, d, _) in mods.TYPES.items()},
            "evaluated_verts": len(m.verts), "evaluated_faces": len(m.faces)}
