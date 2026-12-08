"""Add-on system (answer #8: add-ons only, no in-app console).

An add-on is a Python package with:

    ADDON_INFO = {"name": ..., "author": ..., "version": (0, 1), "description": ..., "category": ...}
    def register(api): ...
    def unregister(api): ...

Searched in:  easy3d/addons/<name>/          (bundled)
              %APPDATA%/Easy3D/addons/<name>/  (user)

``api`` is an ``AddonAPI`` created by the UI (see ui/addon_api.py).
"""

import importlib
import importlib.util
import os
import pkgutil
import sys
from dataclasses import dataclass, field

from ..core import log

BUNDLED_DIR = os.path.dirname(__file__)
USER_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Easy3D", "addons")


@dataclass
class AddonRecord:
    module_name: str
    path: str
    info: dict = field(default_factory=dict)
    module: object = None
    enabled: bool = False
    bundled: bool = True


_addons: dict[str, AddonRecord] = {}


def discover():
    found = {}
    for finder_path, bundled in ((BUNDLED_DIR, True), (USER_DIR, False)):
        if not os.path.isdir(finder_path):
            continue
        for mod in pkgutil.iter_modules([finder_path]):
            if mod.ispkg:
                found[mod.name] = AddonRecord(mod.name, os.path.join(finder_path, mod.name), bundled=bundled)
    for name, rec in found.items():
        _addons.setdefault(name, rec)
    return list(_addons.values())


def _import(rec):
    if rec.module is not None:
        return rec.module
    if rec.bundled:
        rec.module = importlib.import_module(f"{__name__}.{rec.module_name}")
    else:
        spec = importlib.util.spec_from_file_location(
            f"easy3d_user_addons.{rec.module_name}", os.path.join(rec.path, "__init__.py"))
        rec.module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = rec.module
        spec.loader.exec_module(rec.module)
    rec.info = getattr(rec.module, "ADDON_INFO", {"name": rec.module_name})
    return rec.module


def enable(name, api):
    rec = _addons[name]
    if rec.enabled:
        return
    try:
        _import(rec).register(api)
        rec.enabled = True
        log.info(f"Add-on enabled: {rec.info.get('name', name)}")
    except Exception as exc:  # an add-on must never crash the app
        log.error(f"Add-on '{name}' failed to register: {exc}")


def disable(name, api):
    rec = _addons[name]
    if not rec.enabled:
        return
    try:
        rec.module.unregister(api)
    except Exception as exc:
        log.error(f"Add-on '{name}' failed to unregister: {exc}")
    rec.enabled = False
    log.info(f"Add-on disabled: {rec.info.get('name', name)}")


def load_all(api):
    for rec in discover():
        try:
            _import(rec)
        except Exception as exc:
            log.error(f"Add-on '{rec.module_name}' failed to import: {exc}")
            continue
        if rec.bundled:
            enable(rec.module_name, api)


def all_addons():
    return list(_addons.values())
