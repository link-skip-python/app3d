"""Simple / Pro interface.

Simple shows what a newcomer needs: the Timeline, Asset Browser and Sound Maker below the
viewport, the main Properties pages, and tools with their names written next to their symbols.
Pro shows every editor and page, compact. The choice is saved in the preferences; editors opened
by name (search, menus, agents) appear in either mode.
"""

from __future__ import annotations

from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QPushButton, QWidget

from ..core import events, log, operators
from ..core.operators import enum, schema

MODES = ("SIMPLE", "PRO")
SIMPLE_EDITORS = {"TIMELINE", "ASSETS", "HUMAN", "POSE", "HANDS", "ACTIONS", "SHOT", "CHECK", "SOUND"}
SIMPLE_PAGES = {"render", "world", "object", "modifiers", "physics", "material"}


def apply(window, mode):
    """Show the editors, Properties pages and tool labels of `mode` in a main window."""
    mode = mode if mode in MODES else "PRO"
    simple = mode == "SIMPLE"
    bottom = window.bottom
    for key, idx in window.editor_tabs.items():
        bottom.setTabVisible(idx, not simple or key in SIMPLE_EDITORS)
    if not bottom.isTabVisible(bottom.currentIndex()):
        bottom.setCurrentIndex(window.editor_tabs["TIMELINE"])
    props = getattr(window, "properties", None)
    if props is not None:
        props.set_pages(SIMPLE_PAGES if simple else None)
    window.toolbar.set_labels(simple)
    switch = getattr(window, "mode_switch", None)
    if switch is not None:
        switch.show_mode(mode)
    window.ctx.prefs.interface_mode = mode
    return mode


class ModeSwitch(QWidget):
    """Two-button Simple | Pro switch for the menu bar."""

    def __init__(self, on_change, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(6, 0, 6, 0)
        lay.setSpacing(0)
        self.group = QButtonGroup(self)
        self.buttons = {}
        tips = {"SIMPLE": "Simple: the main editors and panels, tools labelled",
                "PRO": "Pro: every editor and panel"}
        for m in MODES:
            b = QPushButton(m.title())
            b.setCheckable(True)
            b.setToolTip(tips[m])
            b.setObjectName("modeSwitch")
            b.clicked.connect(lambda _=False, m=m: on_change(m))
            self.group.addButton(b)
            self.buttons[m] = b
            lay.addWidget(b)

    def show_mode(self, mode):
        for m, b in self.buttons.items():
            b.setChecked(m == mode)


def install(window):
    """The switch, the wm.interface_mode operator and the saved mode, for a main window."""
    def change(mode):
        apply(window, mode)
        try:
            window.ctx.prefs.save()
        except OSError as e:
            log.warn(f"Could not save preferences: {e}")
        events.emit("interface_mode", mode)

    window.mode_switch = ModeSwitch(change)
    operators.register("wm.interface_mode", "Interface Mode",
                       lambda ctx, mode="SIMPLE": change(mode) or {"mode": mode},
                       description="SIMPLE shows the main editors and panels with labelled tools; PRO shows "
                                   "everything.", params=schema(["mode"], mode=enum(*MODES)))
    apply(window, window.ctx.prefs.interface_mode)
    return window.mode_switch
