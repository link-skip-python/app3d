"""Material data block."""

from .nodes import default_tree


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


def all_materials():
    return list(_materials)
