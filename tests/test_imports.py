"""Every module of the app imports (a syntax error anywhere fails here, not at launch)."""

import importlib
import pkgutil

import pytest

import easy3d

MODULES = sorted(m.name for m in pkgutil.walk_packages(easy3d.__path__, "easy3d.")
                 if not m.name.endswith("__main__"))


@pytest.mark.parametrize("name", MODULES)
def test_module_imports(name):
    importlib.import_module(name)
