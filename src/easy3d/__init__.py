"""Easy3D - a Blender-like 3D creation suite (skeleton with stubs and placeholders).

Layout of the package:
    core/       scene data, math, operators, events, context (UI independent)
    render/     render engine interface + raster stub + path tracer placeholder
    sim/        simulation systems (physics, fluids, particles, gunshot, human)
    audio/      sound maker: procedural SFX synth + audio sequencer
    materials/  materials and node trees (shader / geometry / sound)
    addons/     add-on loader and bundled add-ons
    ui/         PySide6 user interface
    _core       (optional) compiled C++ module built from cpp/ via pybind11
"""

__version__ = "2.0.1"
APP_NAME = "Easy3D"
