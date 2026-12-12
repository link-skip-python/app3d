"""How to start Easy3D's own processes, from source or from the installed (PyInstaller) build.

From source everything is ``python -m ...``. The installed build has two programs side by side:
``Easy3D.exe`` (the app, no console) and ``easy3d-mcp.exe`` (a console program: the MCP bridge
for agents, and ``--run-module`` for helper jobs such as preset thumbnails).
"""

import os
import sys

FROZEN = bool(getattr(sys, "frozen", False))
APP_EXE = "Easy3D.exe"
TOOL_EXE = "easy3d-mcp.exe"


def install_dir():
    return os.path.dirname(os.path.abspath(sys.executable))


def app_command():
    """Command line that starts the Easy3D app."""
    if FROZEN:
        return [os.path.join(install_dir(), APP_EXE)]
    return [sys.executable, "-m", "easy3d"]


def bridge_command():
    """Command line of the MCP bridge (stdio) that agents such as Claude Code start."""
    if FROZEN:
        return [os.path.join(install_dir(), TOOL_EXE)]
    return [sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "agent", "bridge.py")]


def module_command(module):
    """Command line that runs ``module`` as a script (helper jobs)."""
    if FROZEN:
        return [os.path.join(install_dir(), TOOL_EXE), "--run-module", module]
    return [sys.executable, "-m", module]
