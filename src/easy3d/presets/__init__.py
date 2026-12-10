"""Presets: JSON recipes of operator calls (decision #55), organised by goal (#54).

A preset file looks like:

    {
      "name": "Gunshot Range",
      "category": "VFX",                      # VFX | Modeling | Materials | Lighting | Camera |
      "tags": ["gun", "fracture"],            # Animation | Sound | Scenes
      "description": "...",
      "steps": [
        {"op": "object.add", "args": {"kind": "GUN", "location": [-6, 0, 1.2]}},
        {"op": "sim.set", "args": {"object": "$last", "sim": "ballistics", "settings": {...}}}
      ]
    }

"$last" is replaced by the name of the most recently created object, "$<n>" by the
object created in step n (0-based). Agents read the same files through MCP.
Target: ~300 presets (decision #51).
"""

import json
import os

from ..core import log, operators
from ..core.operators import STRING, schema
from ..core.scene import Object

PRESET_DIR = os.path.dirname(__file__)


CATEGORIES = ("Scenes", "Materials", "Lighting", "World", "Camera", "Animation", "Modeling", "Physics", "VFX",
              "Humans", "Sound", "Render", "Editing")
_cache = None


def all_presets():
    """The JSON recipes in this folder, then the built-in library (presets/library.py)."""
    global _cache
    if _cache is None:
        from . import library
        out = []
        for fn in sorted(os.listdir(PRESET_DIR)):
            if fn.endswith(".json"):
                with open(os.path.join(PRESET_DIR, fn), encoding="utf-8") as f:
                    data = json.load(f)
                data["id"] = fn[:-5]
                data.setdefault("needs", [])
                out.append(data)
        seen = {p["id"] for p in out}
        out += [p for p in library.recipes() if p["id"] not in seen]
        _cache = out
    return _cache


def get(preset_id):
    for p in all_presets():
        if p["id"] == preset_id or p["name"] == preset_id:
            return p
    import difflib
    close = difflib.get_close_matches(str(preset_id), [p["id"] for p in all_presets()], n=4, cutoff=0.6)
    hint = f" Did you mean: {', '.join(close)}?" if close else ""
    raise ValueError(f"No preset {preset_id!r}.{hint} (list_presets lists them)")


def missing(p, scene=None):
    """Why a preset cannot run here ('' when it can): a library HDRI that is not installed; and, given
    a scene, no active object or no camera for presets that work on one."""
    for need in p.get("needs", []):
        if need.startswith("hdri:"):
            from ..core import settings_ops
            if not any(e["id"] == need[5:] for e in settings_ops.hdris()):
                return f"the HDRI '{need[5:]}' is not installed"
        elif need == "native":
            from ..core.native import HAS_NATIVE
            if not HAS_NATIVE:
                return "it needs the compiled core (pip install -e . builds it)"
        elif scene is not None and need == "object" and scene.active is None:
            return "it works on the active object: select one first"
        elif scene is not None and need == "camera" and not any(o.type == "CAMERA" for o in scene.objects):
            return "it works on the scene camera: add a camera first"
    return ""


def search(query="", category=None, limit=None):
    """Presets whose name, id, category, tags or description contain every word of `query`."""
    words = str(query or "").lower().split()
    out = []
    for p in all_presets():
        if category and p.get("category", "").lower() != str(category).lower():
            continue
        hay = " ".join([p["id"], p.get("name", ""), p.get("category", ""), *p.get("tags", []),
                        p.get("description", "")]).lower()
        if all(w in hay for w in words):
            out.append(p)
            if limit and len(out) >= limit:
                break
    return out


def _substitute(value, created):
    if isinstance(value, str) and value.startswith("$"):
        if value == "$last":
            return created[-1] if created else value
        if value[1:].isdigit() and int(value[1:]) < len(created):
            return created[int(value[1:])]
    if isinstance(value, dict):
        return {k: _substitute(v, created) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, created) for v in value]
    return value


@operators.operator("preset.apply", "Apply Preset",
                    "Run a preset recipe (see list_presets for ids).",
                    params=schema(["preset"], preset=STRING))
def apply(ctx, preset):
    p = get(preset)
    why = missing(p, ctx.scene)
    if why:
        raise ValueError(f"Preset '{p['name']}' cannot run: {why}")
    created = []
    for i, step in enumerate(p["steps"]):
        args = _substitute(step.get("args", {}), created)
        result = operators.call(step["op"], raise_errors=True, **args)
        if isinstance(result, Object) and result.name not in created:
            created.append(result.name)
    log.info(f"Applied preset '{p['name']}'")
    return f"Applied '{p['name']}', created {created}"
