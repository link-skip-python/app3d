"""Default keymap (Blender-like, left click select).

The viewport resolves keys through ``VIEWPORT_KEYMAP``. Each entry maps a
key string to an action handled by the viewport or an operator id
("op:<idname>"). Shown read-only in Preferences > Keymap.

TODO(impl): load/save user overrides from keymap.json (remappable keys).
"""

NAVIGATION = [
    ("Right Mouse (hold + drag)", "Orbit view"),
    ("Middle Mouse drag", "Orbit view"),
    ("Shift + Middle / Right Mouse drag", "Pan view"),
    ("Ctrl + Middle Mouse drag", "Zoom view"),
    ("Mouse Wheel", "Zoom view"),
    ("Right Mouse (hold) + W A S D", "Fly: forward / left / back / right (drag looks around)"),
    ("Right Mouse (hold) + Q / E", "Fly down / up (Shift faster, wheel sets speed)"),
    ("Right Mouse click", "Context menu"),
    ("Left Mouse click", "Select (Shift = extend)"),
    ("Left Mouse drag", "Box select"),
]

# (mode or "*") -> {key: action}
VIEWPORT_KEYMAP = {
    "*": {
        "G": "modal:MOVE",
        "R": "modal:ROTATE",
        "S": "modal:SCALE",
        "Tab": "toggle_edit",
        "Ctrl+Tab": "mode_pie",
        "Shift+A": "menu:add",
        "Z": "cycle_shading",
        "N": "toggle_sidebar",
        "T": "toggle_toolbar",
        "Home": "view_all",
        "Num.": "view_selected",
        "Num1": "view:FRONT",
        "Ctrl+Num1": "view:BACK",
        "Num3": "view:RIGHT",
        "Ctrl+Num3": "view:LEFT",
        "Num7": "view:TOP",
        "Ctrl+Num7": "view:BOTTOM",
        "Num5": "toggle_ortho",
        "Num0": "view:CAMERA",
    },
    "OBJECT": {
        "A": "op:object.select_all",
        "Alt+A": "deselect_all",
        "X": "op:object.delete",
        "Delete": "op:object.delete",
        "Shift+D": "duplicate_move",
        "H": "op:object.hide",
        "Alt+H": "op:object.reveal",
        "I": "op:anim.keyframe_insert",
        "Alt+I": "op:anim.keyframe_delete",
        "M": "op:object.move_to_collection",
        "Ctrl+A": "op:object.transform_apply",
        "Ctrl+P": "op:object.parent_set",
        "Ctrl+J": "op:object.join",
        "Shift+S": "op:object.snap",
    },
    "EDIT": {
        "A": "edit_select_all",
        "Alt+A": "edit_deselect_all",
        "1": "select_mode:VERT",
        "2": "select_mode:EDGE",
        "3": "select_mode:FACE",
        "E": "extrude_move",
        "I": "op:mesh.inset",
        "Ctrl+B": "op:mesh.bevel",
        "Ctrl+R": "loopcut_hover",
        "K": "knife_start",
        "M": "op:mesh.merge",
        "F": "op:mesh.fill",
        "P": "op:mesh.separate",
        "U": "op:uv.unwrap",
        "X": "op:mesh.delete",
        "Shift+N": "op:mesh.normals_recalc",
    },
    "SCULPT": {"Ctrl+R": "op:sculpt.remesh", "[": "brush:smaller", "]": "brush:bigger",
               "Shift+[": "brush:weaker", "Shift+]": "brush:stronger"},
    "VERTEX_PAINT": {"[": "brush:smaller", "]": "brush:bigger", "Shift+[": "brush:weaker", "Shift+]": "brush:stronger"},
    "WEIGHT_PAINT": {"[": "brush:smaller", "]": "brush:bigger", "Shift+[": "brush:weaker", "Shift+]": "brush:stronger"},
    "TEXTURE_PAINT": {"[": "brush:smaller", "]": "brush:bigger", "Shift+[": "brush:weaker",
                      "Shift+]": "brush:stronger"},
    "POSE": {"Shift+I": "op:pose.ik_add", "Alt+G": "op:pose.rest"},
}


def lookup(mode, key):
    return VIEWPORT_KEYMAP.get(mode, {}).get(key) or VIEWPORT_KEYMAP["*"].get(key)


def all_rows():
    rows = [(k, v, "Navigation") for k, v in NAVIGATION]
    for mode, keys in VIEWPORT_KEYMAP.items():
        for key, action in keys.items():
            rows.append((key, action, "All modes" if mode == "*" else mode.title().replace("_", " ")))
    return rows
