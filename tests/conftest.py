"""Shared fixtures: a fresh startup scene per test, and a private data folder (autosaves, crash
reports, recent files) so tests never touch the user's real one."""

import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from easy3d import presets  # noqa: E402,F401  (registers preset.apply)
from easy3d.core import ops_builtin  # noqa: E402,F401  (registers the operators)
from easy3d.core.context import ctx as _ctx  # noqa: E402
from easy3d.core.startup import load_startup_scene  # noqa: E402


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "appdata"))
    return tmp_path / "appdata"


@pytest.fixture
def ctx():
    load_startup_scene(_ctx)
    return _ctx
