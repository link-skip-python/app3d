"""The bundled material library: Poly Haven and ambientCG texture sets (CC0) in assets/materials.

Each set is a small .glb (a textured plane, KTX2 textures) listed in a ``*_manifest.jsonl``. Loading
one goes through the glTF importer, which builds the Image Texture node tree.
"""

import json
import os

from ..core import log

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "materials"))

_entries = None
_loaded = {}   # id -> Material (shared: applying a library material twice reuses it)


def entries():
    """Every library material: dicts with id, name, file, categories, source, license, author."""
    global _entries
    if _entries is None:
        _entries = []
        seen = set()
        for name in sorted(os.listdir(ROOT)) if os.path.isdir(ROOT) else []:
            if not name.endswith("_manifest.jsonl"):
                continue
            with open(os.path.join(ROOT, name), encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        e = json.loads(line)
                    except ValueError:
                        continue
                    if e.get("id") in seen or not e.get("file"):
                        continue
                    seen.add(e["id"])
                    _entries.append(e)
    return _entries


def search(query="", limit=50):
    """Entries whose id, name or categories contain every word of `query` (installed files only)."""
    words = query.lower().split()
    out = []
    for e in entries():
        hay = " ".join([e.get("id", ""), e.get("name", ""), *e.get("categories", [])]).lower()
        if all(w in hay for w in words) and os.path.isfile(os.path.join(ROOT, e["file"])):
            out.append(e)
            if len(out) >= limit:
                break
    return out


def find(asset_id):
    for e in entries():
        if e.get("id") == asset_id or e.get("file", "").rsplit(".", 1)[0] == asset_id:
            return e
    return None


def load(asset_id):
    """The library material `asset_id` as a registered Material (loaded once)."""
    if asset_id in _loaded:
        return _loaded[asset_id]
    e = find(asset_id)
    if e is None:
        raise ValueError(f"No library material {asset_id!r}. Search with material.library_search.")
    path = os.path.join(ROOT, e["file"])
    if not os.path.isfile(path):
        raise ValueError(f"Library material {asset_id!r} is listed but its file is not downloaded")
    from ..io import gltf_io
    from .material import register_material
    _, mats = gltf_io.load(path)
    if not mats:
        raise ValueError(f"{e['file']} has no material")
    mat = register_material(mats[0])
    mat.name = e.get("name") or mat.name
    _loaded[asset_id] = mat
    log.info(f"Material {mat.name} from the library ({e.get('source', '')}, {e.get('license', '')})")
    return mat
