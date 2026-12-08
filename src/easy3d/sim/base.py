"""Simulation base class + registry.

Each simulation type declares a ``settings_schema``; the Properties editor
builds its UI from that schema automatically, so adding a setting is one line.

Schema entries:  (key, default)                 float / int / bool / str
                 (key, (default, [choices]))    enum -> combo box
                 keys ending in "_color" with a 3-tuple -> colour picker
"""

from collections import OrderedDict

from ..core import events
from ..core.stub import not_implemented

REGISTRY: "OrderedDict[str, type[Simulation]]" = OrderedDict()
CATEGORIES = ["Physics", "Fluids", "Particles", "Gunshot", "Human"]


def register(cls):
    REGISTRY[cls.idname] = cls
    return cls


def by_category():
    out = OrderedDict((c, []) for c in CATEGORIES)
    for cls in REGISTRY.values():
        out.setdefault(cls.category, []).append(cls)
    return out


class Simulation:
    idname = "base"
    label = "Simulation"
    category = "Physics"
    description = ""
    settings_schema: list = []
    native_solver = None     # name of the C++ solver class in easy3d._core, if any

    def __init__(self, obj):
        self.obj = obj
        self.settings = {}
        for key, default in self.settings_schema:
            self.settings[key] = default[0] if isinstance(default, tuple) and len(default) == 2 and isinstance(default[1], list) else default
        self.baked = False
        self.cache = {}          # frame -> state   TODO(impl): point cache on disk

    # -- life cycle (all TODO) ------------------------------------------------
    def bake(self, scene):
        not_implemented(f"{self.label} bake ({self.obj.name})")  # TODO(impl)

    def free_bake(self):
        self.cache.clear()
        self.baked = False
        events.emit("simulation")

    def step(self, scene, frame):
        """Called on every frame change while playing. TODO(impl): advance solver."""

    def draw_overlay(self):
        """TODO(impl): viewport debug drawing (velocities, colliders, trajectories)."""


def add_simulation(obj, idname):
    if idname in obj.simulations:
        return obj.simulations[idname]
    sim = REGISTRY[idname](obj)
    obj.simulations[idname] = sim
    events.emit("simulation")
    return sim


def remove_simulation(obj, idname):
    if obj.simulations.pop(idname, None) is not None:
        events.emit("simulation")
