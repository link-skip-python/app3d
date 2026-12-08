"""Startup scene: a flat baseplate (answer #16)."""

from . import events, primitives
from .scene import Object
from ..audio.sequencer import Sequencer
from ..materials.material import new_material
from ..materials.nodes import default_tree


def load_startup_scene(ctx):
    from ..materials.material import reset_materials
    from .undo import stack

    reset_materials()
    ctx.new_scene()
    ctx.filepath = None
    scene = ctx.scene
    scene.sequencer = Sequencer()
    scene.node_trees = {t: default_tree(t) for t in ("GEOMETRY", "SOUND", "COMPOSITOR")}

    # A thin slab whose top face sits exactly on the ground grid (z = 0).
    plate = Object("Baseplate", "MESH", primitives.make_box(40.0, 40.0, 0.4, "Baseplate"))
    plate.location.z = -0.2
    plate.props["ground"] = True     # drawn before the grid in the fallback viewport
    mat = new_material("Baseplate", (0.42, 0.44, 0.46))
    mat.roughness = 0.9
    plate.materials.append(mat)
    scene.link(plate, select=False)

    scene.active = None
    scene.selected = []
    stack.reset(scene, saved=True)   # a fresh scene has nothing to lose
    events.emit("scene")
    events.emit("selection")
    events.emit("file", None)
