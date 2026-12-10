"""Global application context: the open scene plus editor state.

``ctx`` is the single instance; add-ons and operators receive it.
"""

from . import events
from .scene import Scene

MODES = [
    ("OBJECT", "Object Mode"),
    ("EDIT", "Edit Mode"),
    ("SCULPT", "Sculpt Mode"),
    ("VERTEX_PAINT", "Vertex Paint"),
    ("WEIGHT_PAINT", "Weight Paint"),
    ("TEXTURE_PAINT", "Texture Paint"),
    ("POSE", "Pose Mode"),
]

SHADING = [
    ("SOLID", "Solid"),
    ("MATERIAL", "Material Preview"),
    ("RENDERED", "Rendered"),
]

# (tool id, icon glyph, label, implemented?)
_TRANSFORM_TOOLS = [
    ("select_box", "⬚", "Select Box", True),
    ("cursor", "⊕", "3D Cursor", False),
    ("move", "✥", "Move", True),
    ("rotate", "↻", "Rotate", True),
    ("scale", "⤢", "Scale", True),
    ("transform", "✣", "Transform", True),
    ("annotate", "✎", "Annotate", False),
    ("measure", "⟷", "Measure", False),
]

TOOLS = {
    "OBJECT": _TRANSFORM_TOOLS,
    "EDIT": _TRANSFORM_TOOLS + [
        ("extrude", "⇧", "Extrude Region", False),
        ("inset", "▣", "Inset Faces", False),
        ("bevel", "◩", "Bevel", False),
        ("loop_cut", "⊟", "Loop Cut", False),
        ("knife", "✂", "Knife", False),
        ("poly_build", "◇", "Poly Build", False),
        ("spin", "◌", "Spin", False),
        ("smooth", "≈", "Smooth", False),
    ],
    "SCULPT": [
        ("draw", "●", "Draw", True),
        ("clay", "◐", "Clay Strips", True),
        ("crease", "∨", "Crease", True),
        ("smooth", "≈", "Smooth", True),
        ("flatten", "▬", "Flatten", True),
        ("grab", "⇝", "Grab", True),
        ("inflate", "◎", "Inflate", True),
        ("snake_hook", "∿", "Snake Hook", True),
        ("mask", "▧", "Mask", True),
    ],
    "VERTEX_PAINT": [
        ("draw", "●", "Draw", True),
        ("blur", "≈", "Blur", True),
        ("average", "∅", "Average", True),
        ("smear", "∿", "Smear", True),
    ],
    "WEIGHT_PAINT": [
        ("draw", "●", "Draw", True),
        ("blur", "≈", "Blur", True),
        ("average", "∅", "Average", True),
        ("smear", "∿", "Smear", True),
        ("gradient", "◫", "Gradient", True),
        ("sample", "⊙", "Sample Weight", True),
    ],
    "TEXTURE_PAINT": [
        ("draw", "●", "Draw", True),
        ("soften", "≈", "Soften", True),
        ("smear", "∿", "Smear", False),
        ("clone", "⧉", "Clone", False),
        ("fill", "▨", "Fill", True),
        ("mask", "▧", "Mask", False),
    ],
    "POSE": _TRANSFORM_TOOLS,
}


class Preferences:
    def __init__(self):
        self.orbit_with_rmb = True      # hold right mouse to orbit (answer #17)
        self.orbit_with_mmb = True      # Blender style middle mouse orbit
        self.invert_zoom = False
        self.ui_scale = 1.0             # TODO(impl): apply to fonts/row heights
        self.theme = "Dark Grey"
        self.render_device = "CPU"      # TODO(impl): GPU selection
        self.undo_steps = 32
        self.autosave_minutes = 2       # 0 = off (core/autosave.py)
        self.addons_enabled: set[str] = set()
        self.interface_mode = "PRO"     # SIMPLE: fewer editors and panels, tools labelled (ui/modes.py)
        self.tutorial_done = False      # the first-run tutorial was finished or skipped

    SAVED = ("orbit_with_rmb", "orbit_with_mmb", "invert_zoom", "ui_scale", "theme", "undo_steps",
             "autosave_minutes", "interface_mode", "tutorial_done")

    @staticmethod
    def path():
        import os
        from . import files
        return os.path.join(files.data_dir(), "preferences.json")

    def load(self):
        """Read the saved preferences (a missing or broken file keeps the defaults)."""
        import json
        try:
            with open(self.path(), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return self
        for key in self.SAVED:
            if key in data and isinstance(data[key], type(getattr(self, key))):
                setattr(self, key, data[key])
        return self

    def save(self):
        import json
        import os
        path = self.path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({k: getattr(self, k) for k in self.SAVED}, f, indent=1)
        os.replace(tmp, path)


class Context:
    def __init__(self):
        self.scene = Scene()
        self.mode = "OBJECT"
        self.tool = "select_box"
        self.shading = "SOLID"
        self.show_gizmo = True
        self.show_overlays = True
        self.edit_select_mode = "VERT"  # VERT | EDGE | FACE
        self.prefs = Preferences()
        self.filepath = None

    # convenience
    @property
    def active_object(self):
        return self.scene.active

    @property
    def selected_objects(self):
        return list(self.scene.selected)

    def tools_for_mode(self):
        return TOOLS.get(self.mode, _TRANSFORM_TOOLS)

    def set_mode(self, mode):
        if mode == self.mode:
            return
        self.mode = mode
        ids = [t[0] for t in self.tools_for_mode()]
        if self.tool not in ids:
            self.tool = ids[0]
            events.emit("tool", self.tool)
        events.emit("mode", mode)

    def set_tool(self, tool):
        self.tool = tool
        events.emit("tool", tool)

    def set_shading(self, shading):
        self.shading = shading
        events.emit("shading", shading)

    def new_scene(self):
        self.scene = Scene()
        self.mode = "OBJECT"
        events.emit("mode", self.mode)
        events.emit("scene")
        events.emit("selection")


ctx = Context()
