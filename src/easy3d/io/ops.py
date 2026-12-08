"""File, import / export and undo operators. Imported by core.ops_builtin (replaces their stubs).

Every operator takes an explicit `filepath` (agents, scripts). From menus they are called without one
and the UI shows a file dialog (core.files.ask_path).
"""

import os

from ..core import autosave, files, log
from ..core.operators import BOOL, INTEGER, STRING, described, operator, schema
from ..core.undo import stack

PATH = described(STRING, "Absolute file path.")
SEL = described(BOOL, "Export only the selected objects (default: everything).")


# -- native files ---------------------------------------------------------------------------

@operator("wm.open", "Open File", "Open an Easy3D scene (.usdc / .usda / .usd). Unsaved changes are lost. "
          "Other USD files open as a new untitled scene.", shortcut="Ctrl O", destructive=True, undo=False,
          params=schema(filepath=PATH))
def wm_open(ctx, filepath=None):
    path = files.resolve_path(filepath, "open", "Open File", "native")
    return files.open_file(ctx, path) if path else None


@operator("wm.save", "Save", "Save the scene to its file (asks for a name the first time).",
          shortcut="Ctrl S", undo=False, params=schema(filepath=described(STRING, "Only needed if never saved.")))
def wm_save(ctx, filepath=None):
    if not (filepath or ctx.filepath):
        path = files.resolve_path(None, "save", "Save As", "native")
        return files.save_file(ctx, path) if path else None
    return files.save_file(ctx, filepath and os.path.abspath(filepath))


@operator("wm.save_as", "Save As", "Save the scene under a new file name (.usdc binary, .usda text). "
          "Overwrites an existing file.", shortcut="Ctrl Shift S", destructive=True, undo=False,
          params=schema(filepath=PATH))
def wm_save_as(ctx, filepath=None):
    path = files.resolve_path(filepath, "save", "Save As", "native")
    return files.save_file(ctx, path) if path else None


@operator("wm.revert", "Revert", "Reload the scene from its file, losing unsaved changes.",
          destructive=True, undo=False)
def wm_revert(ctx):
    if not ctx.filepath:
        raise ValueError("The scene has never been saved, there is nothing to revert to")
    return files.open_file(ctx, ctx.filepath)


@operator("wm.recent_files", "Recent Files", "List recently opened / saved files.", undo=False)
def wm_recent(ctx):
    return files.recent_files()


@operator("wm.recover_autosave", "Recover Last Session",
          "Open the autosave of an Easy3D session that crashed or was closed without saving.",
          destructive=True, undo=False)
def wm_recover(ctx):
    sessions = autosave.recoverable()
    if not sessions:
        raise ValueError("There is no unsaved session to recover")
    autosave.recover(ctx, sessions[0])
    return ctx.filepath or "recovered (untitled)"


# -- import / export ------------------------------------------------------------------------------

def _import(ctx, filepath, kind, title):
    path = files.resolve_path(filepath, "open", title, kind)
    return files.import_file(ctx, path, kind) if path else None


def _export(ctx, filepath, kind, title, selected_only):
    path = files.resolve_path(filepath, "save", title, kind)
    return files.export_file(ctx, path, kind, selected_only) if path else None


@operator("wm.import_obj", "Import Wavefront (.obj)", "Add the objects of an OBJ file (with its .mtl colours).",
          params=schema(filepath=PATH))
def import_obj(ctx, filepath=None):
    return _import(ctx, filepath, "obj", "Import OBJ")


@operator("wm.import_gltf", "Import glTF 2.0 (.glb/.gltf)",
          "Add the meshes and materials of a glTF file. Reads compressed library assets too.",
          params=schema(filepath=PATH))
def import_gltf(ctx, filepath=None):
    return _import(ctx, filepath, "gltf", "Import glTF")


@operator("wm.import_usd", "Import USD (.usd/.usda/.usdc/.usdz)",
          "Add the meshes, cameras, lights and materials of a USD file to the scene.",
          params=schema(filepath=PATH))
def import_usd(ctx, filepath=None):
    return _import(ctx, filepath, "usd", "Import USD")


@operator("wm.import_vdb", "Import OpenVDB (.vdb)",
          "Add a volume object (smoke, fire, clouds) from an OpenVDB file: a box bounding the grid with a "
          "Principled Volume material reading its density grid; a flame / temperature grid (emission_grid "
          "'auto') makes it glow. Rendered by the path tracer. Simulation files are usually Y up.",
          params=schema(["filepath"], filepath=PATH,
                        grid=described(STRING, "density grid name (default 'density', else the first float grid)"),
                        emission_grid=described(STRING, "'auto', a grid name, or '' for none"),
                        density=described({"type": "number"}, "density multiplier (default 1)"),
                        emission_strength={"type": "number"},
                        y_up=described(BOOL, "convert Y-up files to Z-up (default true)")))
def import_vdb(ctx, filepath, grid="density", emission_grid="auto", density=1.0, emission_strength=None, y_up=True):
    from . import vdb_io
    obj = vdb_io.load(ctx, filepath, grid, emission_grid or None, density, emission_strength, y_up)
    log.info(f"Imported {obj.name} from {os.path.basename(filepath)}")
    return obj.name


@operator("wm.export_obj", "Export Wavefront (.obj)", "Write mesh objects to OBJ (+ .mtl), Y up.",
          undo=False, params=schema(filepath=PATH, selected_only=SEL))
def export_obj(ctx, filepath=None, selected_only=False):
    return _export(ctx, filepath, "obj", "Export OBJ", selected_only)


@operator("wm.export_gltf", "Export glTF 2.0 (.glb/.gltf)", "Write mesh objects to glTF (.glb binary or .gltf).",
          undo=False, params=schema(filepath=PATH, selected_only=SEL))
def export_gltf(ctx, filepath=None, selected_only=False):
    return _export(ctx, filepath, "gltf", "Export glTF", selected_only)


@operator("wm.export_usd", "Export USD (.usd/.usda/.usdc)",
          "Write objects to a plain USD file (no scene settings) for other apps.",
          undo=False, params=schema(filepath=PATH, selected_only=SEL))
def export_usd(ctx, filepath=None, selected_only=False):
    return _export(ctx, filepath, "usd", "Export USD", selected_only)


# -- undo -------------------------------------------------------------------------------------------------

@operator("ed.undo", "Undo", "Undo the last change.", shortcut="Ctrl Z", undo=False)
def ed_undo(ctx):
    label = stack.undo()
    return f"undid {label}" if label else "nothing to undo"


@operator("ed.redo", "Redo", "Redo the last undone change.", shortcut="Ctrl Shift Z", undo=False)
def ed_redo(ctx):
    label = stack.redo()
    return f"redid {label}" if label else "nothing to redo"


@operator("ed.undo_history", "Undo History",
          "List the undo history, or jump to a step of it (step = index from the list).",
          undo=False, params=schema(step=described(INTEGER, "Jump to this step (0 = as opened).")))
def ed_undo_history(ctx, step=None):
    if step is not None:
        stack.checkpoint("Edit")
        stack.jump(int(step))
        log.info(f"Undo history: back to '{stack.steps[stack.index].label}'")
    return [f"{'>' if cur else ' '} {i}: {label}" for i, label, cur in stack.history()]
