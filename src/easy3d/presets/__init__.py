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


def all_presets():
    out = []
    for fn in sorted(os.listdir(PRESET_DIR)):
        if fn.endswith(".json"):
            with open(os.path.join(PRESET_DIR, fn), encoding="utf-8") as f:
                data = json.load(f)
            data["id"] = fn[:-5]
            out.append(data)
    return out


def get(preset_id):
    for p in all_presets():
        if p["id"] == preset_id or p["name"] == preset_id:
            return p
    raise ValueError(f"No preset {preset_id!r}. Available: {[p['id'] for p in all_presets()]}")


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
    created = []
    for i, step in enumerate(p["steps"]):
        args = _substitute(step.get("args", {}), created)
        result = operators.call(step["op"], raise_errors=True, **args)
        if isinstance(result, Object) and result.name not in created:
            created.append(result.name)
    log.info(f"Applied preset '{p['name']}'")
    return f"Applied '{p['name']}', created {created}"
