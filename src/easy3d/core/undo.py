"""Undo / redo (decisions #34, #40).

Every undo step is a *snapshot command*: the scene state before and after an action. Taking a
snapshot is cheap because object, material and setting state is small, and mesh geometry is shared:
a mesh's vertices/faces are frozen into immutable tuples once per ``Mesh.version`` and every step
that has not changed the mesh points at the same tuples. Undoing a step restores the previous
snapshot in place, so Object / Mesh / Material instances keep their identity and editors holding
references stay valid.

What is undoable: objects (add, delete, rename, transform, visibility, props, simulations and their
settings, materials, mesh geometry and shading), selection and the active object, scene settings
(frame range, fps, gravity, units, render, world), node trees, the audio sequencer.
What is not: the view (camera, shading mode, overlays), the current frame, the 3D cursor, the mode,
simulation caches.

Steps are recorded by
* ``operators.call``: every operator is one step labelled with its name; operators called from
  inside another operator (presets, tools) are folded into the outer step (``group``);
* modal transforms (G / R / S) on confirm;
* UI edits (Properties fields, Outliner...) after each mouse/key release, merged while the same
  widget keeps being edited (``checkpoint(..., merge=key)``).
A checkpoint only adds a step when the scene really changed.
"""

import contextlib
import copy
import dataclasses
import time

from . import events, log
from .mathutils import Vec3
from .scene import Mesh

MERGE_SECONDS = 1.5


# =============================================================================
# Snapshots
# =============================================================================

class Geometry:
    """Frozen mesh geometry. Equal when it is the same mesh at the same version."""
    __slots__ = ("key", "verts", "faces", "uvs", "colors", "groups", "slots")

    def __init__(self, mesh):
        self.key = (id(mesh), mesh.version, len(mesh.verts), len(mesh.faces))
        self.verts = tuple((v.x, v.y, v.z) for v in mesh.verts)
        self.faces = tuple(tuple(f) for f in mesh.faces)
        uvs = getattr(mesh, "uvs", None)
        self.uvs = None if uvs is None else tuple(tuple((float(u), float(v)) for u, v in c) for c in uvs)
        cols = getattr(mesh, "vertex_colors", None)
        self.colors = None if cols is None else tuple(tuple(c) for c in cols)
        slots = getattr(mesh, "face_material", None)
        self.slots = None if slots is None else tuple(int(s) for s in slots)
        self.groups = (tuple((k, tuple(v)) for k, v in mesh.vertex_groups.items()),
                       mesh.active_group) if getattr(mesh, "vertex_groups", None) or getattr(mesh, "active_group", None) else None

    def __eq__(self, other):
        return isinstance(other, Geometry) and self.key == other.key

    def __hash__(self):
        return hash(self.key)


def geometry(mesh):
    """The mesh's frozen geometry, rebuilt only when the mesh changed (version or counts)."""
    key = (id(mesh), mesh.version, len(mesh.verts), len(mesh.faces))
    cached = getattr(mesh, "_undo_geometry", None)
    if cached is None or cached.key != key:
        cached = Geometry(mesh)
        mesh._undo_geometry = cached
    return cached


def _vec(v):
    return (v.x, v.y, v.z)


def _plain(value):
    """Detached copy of a props / settings value (no shared lists or dicts)."""
    if isinstance(value, Vec3):
        return ("__vec3__", value.x, value.y, value.z)
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_plain(v) for v in value)
    return value


def _unplain(value):
    if isinstance(value, tuple) and len(value) == 4 and value[0] == "__vec3__":
        return Vec3(*value[1:])
    if isinstance(value, dict):
        return {k: _unplain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_unplain(v) for v in value]
    if isinstance(value, tuple):
        return tuple(_unplain(v) for v in value)
    return value


def _object_state(o):
    mesh = o.data if isinstance(o.data, Mesh) else None
    return {
        "name": o.name, "type": o.type, "data": o.data,
        "geometry": geometry(mesh) if mesh else None,
        "mesh_name": mesh.name if mesh else None,
        "smooth_angle": mesh.smooth_angle if mesh else None,
        "edit_selection": (frozenset(mesh.selected_verts), frozenset(getattr(mesh, "selected_faces", ())))
        if mesh else None,
        "location": _vec(o.location), "rotation": _vec(o.rotation), "scale": _vec(o.scale),
        "visible": o.visible,
        "materials": tuple(o.materials), "active_material": o.active_material,
        "modifiers": _plain(o.modifiers), "constraints": _plain(o.constraints),
        "props": _plain(o.props), "parent": o.parent,
        "simulations": tuple((sid, sim, _plain(sim.settings)) for sid, sim in o.simulations.items()),
    }


def capture(scene):
    """Snapshot of everything undoable in `scene` (see the module docstring)."""
    mats = []
    for o in scene.objects:
        for m in o.materials:
            if m not in mats:
                mats.append(m)
    seq = scene.sequencer
    return {
        "objects": tuple((o, _object_state(o)) for o in scene.objects),
        "materials": tuple((m, _material_state(m)) for m in mats),
        "selected": tuple(scene.selected), "active": scene.active,
        "frame_start": scene.frame_start, "frame_end": scene.frame_end, "fps": scene.fps,
        "gravity": _vec(scene.gravity), "unit_system": scene.unit_system, "time_scale": scene.time_scale,
        "sound": dict(scene.sound),
        "markers": [dict(m) for m in scene.markers], "strips": [dict(s) for s in scene.strips],
        "render": dict(vars(scene.render)), "world": _plain(dict(vars(scene.world))),
        "node_trees": tuple((k, t, t.to_dict()) for k, t in scene.node_trees.items()),
        "sequencer": (seq, [dataclasses.asdict(t) for t in seq.tracks]) if seq is not None else None,
        "images": _images_state(),
    }


def _images_state():
    """Pixels of the images being texture-painted (one immutable copy per version, shared by steps)."""
    from . import texpaint
    return tuple((img, img.version, img.snapshot()) for img in texpaint.images())


def _material_state(m):
    return m.to_dict()


def restore(scene, state):
    """Put `scene` back to `state` in place."""
    from ..audio.sequencer import Clip, Track

    for o, s in state["objects"]:
        o.name, o.type, o.data = s["name"], s["type"], s["data"]
        if isinstance(o.data, Mesh):
            mesh, g = o.data, s["geometry"]
            if geometry(mesh) != g:
                mesh.verts = [Vec3(*v) for v in g.verts]
                mesh.faces = [tuple(f) for f in g.faces]
                mesh.uvs = None if g.uvs is None else list(g.uvs)
                mesh.vertex_colors = None if g.colors is None else list(g.colors)
                mesh.face_material = None if g.slots is None else list(g.slots)
                groups, active = g.groups if g.groups is not None else ((), None)
                mesh.vertex_groups = {k: list(v) for k, v in groups}
                mesh.active_group = active
                mesh.touch()
                # the restored geometry is the snapshot's: reuse it under the new version
                # (and the snapshot takes the new key, so the restored scene compares equal to it:
                # otherwise the next undo would record the restore as a new "Edit" step)
                mesh._undo_geometry = s["geometry"] = _rekey(g, mesh)
            mesh.name = s["mesh_name"]
            mesh.smooth_angle = s["smooth_angle"]
            if s.get("edit_selection") is not None:
                mesh.selected_verts = set(s["edit_selection"][0])
                mesh.selected_faces = set(s["edit_selection"][1])
        o.location, o.rotation, o.scale = Vec3(*s["location"]), Vec3(*s["rotation"]), Vec3(*s["scale"])
        o.visible = s["visible"]
        o.materials = list(s["materials"])
        o.active_material = s["active_material"]
        o.modifiers = _unplain(copy.deepcopy(s["modifiers"]))
        o.constraints = _unplain(copy.deepcopy(s["constraints"]))
        o.props = _unplain(copy.deepcopy(s["props"]))
        o.parent = s["parent"]
        o.simulations = {}
        for sid, sim, settings in s["simulations"]:
            sim.settings = _unplain(copy.deepcopy(settings))
            o.simulations[sid] = sim
    for m, d in state["materials"]:
        if m.to_dict() != d:
            m.load_dict(d)
    scene.objects = [o for o, _ in state["objects"]]
    scene.selected = list(state["selected"])
    scene.active = state["active"]
    scene.frame_start, scene.frame_end, scene.fps = state["frame_start"], state["frame_end"], state["fps"]
    scene.gravity = Vec3(*state["gravity"])
    scene.unit_system = state["unit_system"]
    scene.time_scale = state.get("time_scale", 1.0)
    scene.sound = dict(state.get("sound") or {})
    scene.markers = [dict(m) for m in state.get("markers") or []]
    scene.strips = [dict(s) for s in state.get("strips") or []]
    vars(scene.render).update(state["render"])
    vars(scene.world).update(_unplain(copy.deepcopy(state["world"])))
    scene.node_trees = {}
    for key, tree, d in state["node_trees"]:
        if tree.to_dict() != d:
            tree.load_dict(d)
        scene.node_trees[key] = tree
    if state["sequencer"] is not None:
        seq, tracks = state["sequencer"]
        seq.tracks = [Track(**{**t, "clips": [Clip(**c) for c in t["clips"]]}) for t in tracks]
        scene.sequencer = seq
    for img, version, data in state.get("images", ()):
        img.restore(version, data)
    if state.get("images"):
        events.emit("texture")
    for name in ("scene", "selection", "transform", "material", "simulation", "frame"):
        events.emit(name, scene.frame_current) if name == "frame" else events.emit(name)


def _rekey(g, mesh):
    new = Geometry.__new__(Geometry)
    new.key = (id(mesh), mesh.version, len(g.verts), len(g.faces))
    new.verts, new.faces, new.uvs = g.verts, g.faces, g.uvs
    new.colors, new.groups, new.slots = g.colors, g.groups, g.slots
    return new


def _same(a, b):
    """State equality. Geometry compares by (mesh, version); everything else by value/identity."""
    return a == b


# =============================================================================
# The stack
# =============================================================================

@dataclasses.dataclass
class Step:
    label: str
    state: dict
    time: float = dataclasses.field(default_factory=time.time)
    merge: object = None


class UndoStack:
    def __init__(self):
        self.steps: list[Step] = []
        self.index = -1
        self.limit = 32
        self._depth = 0          # > 0 inside group(): inner checkpoints are folded into the outer one
        self._paused = 0         # > 0 during a modal transform or while restoring
        self._saved = None       # Step the file was last saved at (None = never / unknown)
        self.scene = None

    # -- life cycle --------------------------------------------------------------
    def reset(self, scene, saved=False):
        """Start a fresh history for `scene` (new file / open file)."""
        self.scene = scene
        self.steps = [Step("Original", capture(scene))]
        self.index = 0
        self._saved = self.steps[0] if saved else None
        events.emit("undo")

    def mark_saved(self):
        self.checkpoint("Edit")
        self._saved = self.steps[self.index] if self.steps else None
        events.emit("undo")

    @property
    def dirty(self):
        """Has the scene changed since it was last saved (or opened)?"""
        if not self.steps:
            return False
        if self._saved is not self.steps[self.index]:
            return True
        return not _same(capture(self.scene), self.steps[self.index].state)

    # -- recording ------------------------------------------------------------------
    def checkpoint(self, label, merge=None):
        """Record a step if the scene changed since the last one. Returns True if it did.

        `merge`: a key for edits that should collapse into one step while they continue (typing in
        a field, dragging a slider). A checkpoint with the same key as the last step, within
        MERGE_SECONDS, replaces that step's state instead of adding a new step.
        """
        if self.scene is None or self._depth or self._paused:
            return False
        state = capture(self.scene)
        top = self.steps[self.index]
        if _same(state, top.state):
            return False
        now = time.time()
        if (merge is not None and top.merge == merge and self.index > 0 and now - top.time < MERGE_SECONDS
                and top is not self._saved):
            top.state, top.time = state, now
        else:
            del self.steps[self.index + 1:]
            self.steps.append(Step(label, state, now, merge))
            self.index += 1
            overflow = len(self.steps) - (self.limit + 1)
            if overflow > 0:
                if any(s is self._saved for s in self.steps[:overflow]):
                    self._saved = None
                del self.steps[:overflow]
                self.index -= overflow
        events.emit("undo")
        return True

    @contextlib.contextmanager
    def group(self, label):
        """Everything inside becomes one step (nested operators, presets, multi-part edits)."""
        self._depth += 1
        try:
            yield
        finally:
            self._depth -= 1
            if not self._depth:
                self.checkpoint(label)

    @contextlib.contextmanager
    def paused(self):
        """No checkpoints inside (modal transforms record one step themselves on confirm)."""
        self._paused += 1
        try:
            yield
        finally:
            self._paused -= 1

    def pause(self):
        self._paused += 1

    def resume(self):
        self._paused = max(0, self._paused - 1)

    # -- navigation --------------------------------------------------------------------
    def can_undo(self):
        return self.index > 0

    def can_redo(self):
        return self.index < len(self.steps) - 1

    def undo(self):
        self.checkpoint("Edit")          # keep edits that were not recorded yet
        if not self.can_undo():
            log.info("Nothing to undo")
            return None
        label = self.steps[self.index].label
        self.jump(self.index - 1)
        log.info(f"Undo {label}")
        return label

    def redo(self):
        if not self.can_redo():
            log.info("Nothing to redo")
            return None
        self.jump(self.index + 1)
        label = self.steps[self.index].label
        log.info(f"Redo {label}")
        return label

    def jump(self, index):
        """Go to any step of the history (Undo History)."""
        if not 0 <= index < len(self.steps):
            raise ValueError(f"Undo step {index} does not exist (0..{len(self.steps) - 1})")
        self._paused += 1
        try:
            restore(self.scene, self.steps[index].state)
        finally:
            self._paused -= 1
        self.index = index
        events.emit("undo")

    def history(self):
        """[(index, label, is_current)] oldest first."""
        return [(i, s.label, i == self.index) for i, s in enumerate(self.steps)]


stack = UndoStack()
