"""Opening, saving, importing and exporting files (the logic behind the wm.* operators).

Qt-free: the UI plugs in `ask_path` (file dialogs). Without it (agents, tests) every function needs
an explicit path.
"""

import json
import os
import sys
import time

from . import events, log
from .scene import Mesh, Scene
from .undo import stack

NATIVE_EXTS = (".usdc", ".usda", ".usd")
IMPORT_EXTS = {"obj": (".obj",), "gltf": (".glb", ".gltf"), "usd": (".usdc", ".usda", ".usd", ".usdz")}
FILTERS = {
    "native": "Easy3D scene (*.usdc *.usda *.usd)",
    "obj": "Wavefront OBJ (*.obj)",
    "gltf": "glTF 2.0 (*.glb *.gltf)",
    "usd": "USD (*.usdc *.usda *.usd *.usdz)",
}

# UI hook: ask_path(mode, title, filter) -> path or None. mode is "open" or "save".
ask_path = None


def data_dir():
    """Per-user folder for autosaves, crash reports and recent files."""
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~\\AppData\\Local")
        path = os.path.join(base, "Easy3D")
    else:
        path = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share"), "easy3d")
    os.makedirs(path, exist_ok=True)
    return path


def resolve_path(filepath, mode, title, filter_key):
    """The given path, or one picked in a dialog (None = cancelled)."""
    if filepath:
        return os.path.abspath(os.path.expanduser(str(filepath)))
    if ask_path is None:
        raise ValueError(f"{title}: pass 'filepath'")
    return ask_path(mode, title, FILTERS[filter_key])


# =============================================================================
# Recent files
# =============================================================================

def _recent_path():
    return os.path.join(data_dir(), "recent.json")


def recent_files():
    try:
        with open(_recent_path(), encoding="utf-8") as f:
            return [p for p in json.load(f) if isinstance(p, str)]
    except (OSError, ValueError):
        return []


def _add_recent(path):
    items = [p for p in recent_files() if os.path.normcase(p) != os.path.normcase(path)]
    items.insert(0, path)
    try:
        with open(_recent_path(), "w", encoding="utf-8") as f:
            json.dump(items[:12], f, indent=1)
    except OSError:
        pass
    events.emit("recent")


# =============================================================================
# Native files
# =============================================================================

def _fresh_scene(settings):
    from ..audio.sequencer import Clip, Sequencer, Track
    from ..materials.nodes import NodeTree, default_tree
    from ..core.mathutils import Vec3

    scene = Scene()
    scene.sequencer = Sequencer()
    scene.node_trees = {t: default_tree(t) for t in ("GEOMETRY", "SOUND", "COMPOSITOR")}
    if not settings:
        return scene
    scene.name = settings.get("name", scene.name)
    for key in ("frame_start", "frame_end", "fps", "unit_system", "time_scale"):
        if key in settings:
            setattr(scene, key, settings[key])
    scene.frame_current = int(settings.get("frame_current", scene.frame_start))
    for key in ("cursor", "gravity"):
        v = settings.get(key)
        if v is not None:
            setattr(scene, key, Vec3(*v))
    for target, key in ((scene.render, "render"), (scene.world, "world")):
        for k, v in (settings.get(key) or {}).items():
            if hasattr(target, k):
                setattr(target, k, tuple(v) if isinstance(v, list) and k == "color" else v)
    saved_render = settings.get("render") or {}
    if saved_render.get("engine") == "PATHTRACER" and "rt_samples" not in saved_render:
        scene.render.engine = "RAYTRACE"   # saved before Ray Tracing existed: the old default becomes the new one
    for k, d in (settings.get("node_trees") or {}).items():
        scene.node_trees[k] = NodeTree.from_dict(d)
    scene.sound = dict(settings.get("sound") or {})
    scene.markers = [dict(m) for m in settings.get("markers") or []]
    scene.strips = [dict(s) for s in settings.get("strips") or []]
    tracks = settings.get("sequencer")
    if tracks is not None:
        scene.sequencer.tracks = [Track(**{**t, "clips": [Clip(**c) for c in t.get("clips", [])]}) for t in tracks]
    return scene


def _install_scene(ctx, scene, objects, materials, filepath, saved):
    from ..materials.material import reset_materials

    reset_materials(materials)
    scene.objects = []
    for o in objects:
        scene.link(o, select=False)
    ctx.scene = scene
    ctx.mode = "OBJECT"
    ctx.filepath = filepath
    stack.reset(scene, saved=saved)
    for name in ("mode", "scene", "selection", "material", "simulation"):
        events.emit(name, ctx.mode) if name == "mode" else events.emit(name)
    events.emit("frame", scene.frame_current)
    events.emit("file", filepath)


def _read(reader, filepath, what):
    """Run a file reader; a damaged or foreign file becomes a plain ValueError for the user (or agent)
    instead of a reader's internal error."""
    name = os.path.basename(filepath)
    if os.path.getsize(filepath) == 0:
        raise ValueError(f"{name} is empty (0 bytes): it is not a {what} file, or it was not saved completely")
    try:
        out = reader(filepath)
        _sanitize(out["objects"] if isinstance(out, dict) else out[0], name)
        return out
    except (UnicodeDecodeError, MemoryError, RecursionError) as exc:
        raise ValueError(f"Could not read {name}: it looks damaged or is not a {what} file ({type(exc).__name__})") from exc
    except (ValueError, OSError):
        raise
    except Exception as exc:
        msg = str(exc).strip().splitlines()[-1][:200] if str(exc).strip() else type(exc).__name__
        raise ValueError(f"Could not read {name}: it looks damaged or is not a {what} file ({msg})") from exc


def _sanitize(objects, name):
    from ..io.meshutil import sanitize
    bad = 0
    for o in objects:
        if isinstance(o.data, Mesh):
            bad += sanitize(o.data)
    if bad:
        log.warn(f"{name} is damaged: {bad} face{'s' if bad != 1 else ''} pointing at missing points "
                    "were left out")


def open_file(ctx, filepath, remember=True):
    """Replace the scene with a file. Easy3D .usd files open as themselves; any other USD opens as a
    new untitled scene holding its contents (so Save never overwrites a foreign file by surprise)."""
    from ..io import usd_io

    if not os.path.exists(filepath):
        raise ValueError(f"No such file: {filepath}")
    if not filepath.lower().endswith(IMPORT_EXTS["usd"]):
        raise ValueError(f"Open reads USD scenes ({', '.join(IMPORT_EXTS['usd'])}). Use Import for other formats")
    t0 = time.perf_counter()
    data = _read(usd_io.read, filepath, "USD")
    settings = data["settings"]
    scene = _fresh_scene(settings)
    native = settings is not None
    _install_scene(ctx, scene, data["objects"], data["materials"], filepath if native else None, saved=native)
    if native:
        by_name = {o.name: o for o in scene.objects}
        scene.selected = [by_name[n] for n in settings.get("selected", []) if n in by_name]
        scene.active = by_name.get(settings.get("active"))
        stack.reset(scene, saved=True)
        events.emit("selection")
        if remember:
            _add_recent(filepath)
    log.info(f"Opened {os.path.basename(filepath)}: {len(scene.objects)} objects "
             f"({(time.perf_counter() - t0) * 1000:.0f} ms)" + ("" if native else " - imported as a new scene"))
    return filepath


def save_file(ctx, filepath=None):
    from ..io import usd_io

    filepath = filepath or ctx.filepath
    if not filepath:
        raise ValueError("The scene has not been saved yet: pass 'filepath'")
    if not filepath.lower().endswith(NATIVE_EXTS):
        filepath += ".usdc"
    folder = os.path.dirname(os.path.abspath(filepath))
    if not os.path.isdir(folder):
        raise ValueError(f"Folder does not exist: {folder}")
    t0 = time.perf_counter()
    usd_io.write(filepath, ctx.scene)
    ctx.filepath = filepath
    stack.mark_saved()
    _add_recent(filepath)
    events.emit("file", filepath)
    log.info(f"Saved {os.path.basename(filepath)} ({os.path.getsize(filepath) / 1024:.0f} KB, "
             f"{(time.perf_counter() - t0) * 1000:.0f} ms)")
    return filepath


# =============================================================================
# Import / export
# =============================================================================

def import_file(ctx, filepath, kind=None):
    """Add a file's objects to the scene (selected, materials registered). Returns the objects."""
    from ..io import gltf_io, obj_io, usd_io
    from ..materials.material import register_material

    if not os.path.exists(filepath):
        raise ValueError(f"No such file: {filepath}")
    ext = os.path.splitext(filepath)[1].lower()
    kind = kind or next((k for k, exts in IMPORT_EXTS.items() if ext in exts), None)
    if kind == "obj":
        objects, materials = _read(obj_io.load, filepath, "OBJ")
    elif kind == "gltf":
        objects, materials = _read(gltf_io.load, filepath, "glTF")
    elif kind == "usd":
        data = _read(usd_io.read, filepath, "USD")
        objects, materials = data["objects"], data["materials"]
    else:
        raise ValueError(f"Cannot import {ext or 'that'} files (OBJ, glTF, USD)")
    t0 = time.perf_counter()
    for m in materials:
        register_material(m)
    scene = ctx.scene
    for o in objects:
        scene.link(o, select=False)
    scene.select_many(objects)
    verts = sum(len(o.data.verts) for o in objects if isinstance(o.data, Mesh))
    log.info(f"Imported {os.path.basename(filepath)}: {len(objects)} objects, {verts:,} vertices "
             f"({(time.perf_counter() - t0) * 1000:.0f} ms)")
    return objects


def export_file(ctx, filepath, kind, selected_only=False):
    from ..io import gltf_io, obj_io, usd_io

    objects = list(ctx.scene.selected if selected_only else ctx.scene.objects)
    if selected_only and not objects:
        raise ValueError("Nothing selected to export")
    if kind == "obj":
        if not filepath.lower().endswith(".obj"):
            filepath += ".obj"
        n = obj_io.save(filepath, objects)
    elif kind == "gltf":
        if not filepath.lower().endswith((".glb", ".gltf")):
            filepath += ".glb"
        n = gltf_io.save(filepath, objects)
    elif kind == "usd":
        if not filepath.lower().endswith(IMPORT_EXTS["usd"][:3]):
            filepath += ".usdc"
        n = usd_io.write(filepath, ctx.scene, objects=objects, native=False)
    else:
        raise ValueError(f"Unknown export format {kind!r}")
    log.info(f"Exported {n} objects to {os.path.basename(filepath)}")
    return filepath
