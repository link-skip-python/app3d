"""Shared menus: Add (Shift+A), object context menu, operator actions."""

from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu

from ..core import operators


def op_action(menu: QMenu, idname, label=None, **kwargs) -> QAction:
    """Add a menu entry that calls an operator. Stubs are tagged with a dot."""
    op = operators.get(idname)
    text = label or (op.label if op else idname)
    if op and op.is_stub:
        text += "  •"          # small dot marks "not implemented yet"
    if op and op.shortcut:
        text += f"\t{op.shortcut}"
    act = menu.addAction(text)
    act.triggered.connect(lambda _=False: operators.call(idname, **kwargs))
    if op is not None:
        act.setToolTip(op.description or op.label)
    return act


def _add(menu, label, kind):
    act = menu.addAction(label)
    act.triggered.connect(lambda _=False: operators.call("object.add", kind=kind))
    return act


def build_add_menu(parent) -> QMenu:
    m = QMenu("Add", parent)
    mesh = m.addMenu("▦  Mesh")
    for label, kind in [("Plane", "PLANE"), ("Cube", "CUBE"), ("UV Sphere", "UV_SPHERE"),
                        ("Ico Sphere  •", "ICO_SPHERE"), ("Cylinder", "CYLINDER"),
                        ("Cone  •", "CONE"), ("Torus  •", "TORUS"),
                        ("Grid  •", "GRID"), ("Monkey  •", "MONKEY")]:
        _add(mesh, label, kind)
    _add(m, "∿  Curve  •", "CURVE_STUB")
    _add(m, "T  Text  •", "TEXT_STUB")
    m.addSeparator()
    _add(m, "⌖  Empty", "EMPTY")
    _add(m, "▷  Camera", "CAMERA")
    light = m.addMenu("☀  Light")
    for label, kind in [("Point", "LIGHT_POINT"), ("Sun", "LIGHT_SUN"), ("Spot", "LIGHT_SPOT"), ("Area", "LIGHT_AREA")]:
        _add(light, label, kind)
    _add(m, "♪  Speaker", "SPEAKER")
    _add(m, "◎  Force Field", "FORCE_FIELD")
    m.addSeparator()
    sim = m.addMenu("≈  Simulation")
    _add(sim, "Fluid Domain", "FLUID_DOMAIN")
    human = m.addMenu("☺  Human")
    _add(human, "Human (Ragdoll)", "HUMAN")
    _add(human, "Crowd Emitter", "CROWD")
    gun = m.addMenu("⌖  Gunshot")
    _add(gun, "Gun Emitter", "GUN")
    _add(gun, "Fracture Target", "TARGET")
    return m


def build_context_menu(parent, ctx) -> QMenu:
    m = QMenu(parent)
    if ctx.mode == "EDIT":
        m.addSection("Vertex / Edge / Face")
        for idname in ("mesh.extrude", "mesh.inset", "mesh.bevel", "mesh.loopcut", "mesh.subdivide",
                       "mesh.merge", "mesh.fill", "mesh.separate", "uv.unwrap"):
            op_action(m, idname)
        return m
    m.addSection("Object")
    op_action(m, "object.shade_smooth")
    op_action(m, "object.shade_flat")
    m.addSeparator()
    op_action(m, "object.convert")
    op_action(m, "object.origin_set")
    op_action(m, "object.transform_apply")
    op_action(m, "object.parent_set")
    m.addSeparator()
    op_action(m, "anim.keyframe_insert")
    m.addSeparator()
    op_action(m, "object.duplicate")
    op_action(m, "object.hide")
    op_action(m, "object.delete")
    return m
