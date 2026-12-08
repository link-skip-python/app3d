"""The object add-ons receive in register(api) / unregister(api)."""

from ..core import log, operators
from ..core.context import ctx


class AddonAPI:
    def __init__(self, window):
        self._window = window
        self.ctx = ctx
        self.log = log

    # operators
    def register_operator(self, idname, label, fn, description=""):
        return operators.register(idname, label, fn, description)

    def call(self, idname, **kwargs):
        return operators.call(idname, **kwargs)

    # menus
    def add_menu_item(self, menu_title, label, callback):
        menu = self._window.menus.get(menu_title)
        if menu is None:
            log.error(f"Add-on asked for unknown menu '{menu_title}'")
            return None
        act = menu.addAction(label)
        act.triggered.connect(lambda _=False: callback())
        return (menu, act)

    def remove_menu_item(self, handle):
        if handle:
            menu, act = handle
            menu.removeAction(act)

    # TODO(impl): add_panel(properties_tab, title, draw_fn), add_editor(...), add_keymap_item(...)
