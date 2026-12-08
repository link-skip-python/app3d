"""Example add-on: shows how to add an operator and a menu entry."""

ADDON_INFO = {
    "name": "Hello World",
    "author": "Easy3D",
    "version": (0, 1),
    "description": "Example add-on. Adds Help > Hello from Add-on and an operator.",
    "category": "Development",
}

_items = []


def say_hello(ctx):
    from easy3d.core import log

    active = ctx.active_object.name if ctx.active_object else "nothing"
    log.info(f"Hello from the Hello World add-on! Active object: {active}")


def register(api):
    api.register_operator("addon.hello_world", "Hello from Add-on", say_hello)
    _items.append(api.add_menu_item("Help", "Hello from Add-on", lambda: api.call("addon.hello_world")))


def unregister(api):
    for item in _items:
        api.remove_menu_item(item)
    _items.clear()
