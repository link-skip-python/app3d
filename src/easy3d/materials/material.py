"""Material data block."""

from .nodes import NodeTree, default_tree

# Plain attributes saved in files and undo snapshots (the node tree is handled separately).
FIELDS = ("name", "base_color", "metallic", "roughness", "emission", "emission_strength", "alpha", "use_nodes")


class Material:
    def __init__(self, name="Material", base_color=(0.8, 0.8, 0.8)):
        self.name = name
        self.base_color = tuple(base_color)
        self.metallic = 0.0
        self.roughness = 0.5
        self.emission = (0.0, 0.0, 0.0)
        self.emission_strength = 0.0
        self.alpha = 1.0
        self.use_nodes = True
        self.node_tree = default_tree("SHADER")
        # TODO(impl): keep base_color/metallic/roughness in sync with the Principled BSDF node

    def __repr__(self):
        return f"Material({self.name!r})"

    def to_dict(self):
        d = {k: getattr(self, k) for k in FIELDS}
        d["base_color"] = list(self.base_color)
        d["emission"] = list(self.emission)
        d["node_tree"] = self.node_tree.to_dict() if self.node_tree else None
        return d

    def load_dict(self, d):
        for k in FIELDS:
            if k in d:
                v = d[k]
                setattr(self, k, tuple(v) if k in ("base_color", "emission") else v)
        tree = d.get("node_tree")
        if tree:
            if self.node_tree is None:
                self.node_tree = NodeTree.from_dict(tree)
            else:
                self.node_tree.load_dict(tree)
        return self

    @staticmethod
    def from_dict(d):
        return Material(d.get("name", "Material")).load_dict(d)


_materials: list[Material] = []


def new_material(name="Material", base_color=(0.8, 0.8, 0.8)):
    names = {m.name for m in _materials}
    final, i = name, 1
    while final in names:
        final = f"{name}.{i:03d}"
        i += 1
    mat = Material(final, base_color)
    _materials.append(mat)
    return mat


def register_material(mat):
    """Add a material made elsewhere (file load, import) to the registry, renaming it if taken."""
    if mat in _materials:
        return mat
    names = {m.name for m in _materials}
    base, i = mat.name, 1
    while mat.name in names:
        mat.name = f"{base}.{i:03d}"
        i += 1
    _materials.append(mat)
    return mat


def reset_materials(mats=()):
    """Forget every material (new file / open file), then register `mats`."""
    _materials.clear()
    for m in mats:
        register_material(m)


def all_materials():
    return list(_materials)
