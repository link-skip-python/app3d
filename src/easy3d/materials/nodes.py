"""Node tree data model shared by the Shader, Geometry, Sound and Compositor editors.

Only the data model + node catalogue exist. Evaluating a tree is a stub:
    TODO(impl): shader compiler (-> GLSL for the raster engine, -> closures for RT)
    TODO(impl): geometry nodes evaluator
    TODO(impl): sound node graph -> audio.synth
"""

from dataclasses import dataclass, field

from ..core.stub import not_implemented

TREE_TYPES = [
    ("SHADER", "Shader Editor"),
    ("GEOMETRY", "Geometry Nodes"),
    ("SOUND", "Sound Nodes"),
    ("COMPOSITOR", "Compositor"),
]

# socket kind -> display colour (also used by the UI)
SOCKET_COLORS = {
    "shader": "#63c763",
    "color": "#c7c729",
    "float": "#a1a1a1",
    "vector": "#6363c7",
    "geometry": "#00d6a3",
    "audio": "#e06c9f",
    "image": "#c7c729",
}

CATEGORY_COLORS = {
    "Input": "#83314a",
    "Output": "#4d0017",
    "Shader": "#2b652b",
    "Texture": "#79461d",
    "Color": "#6c696f",
    "Vector": "#3c3c83",
    "Converter": "#246283",
    "Geometry": "#1a6d5a",
    "Audio": "#7a2d5a",
}


@dataclass
class NodeType:
    idname: str
    label: str
    category: str
    inputs: list = field(default_factory=list)    # [(name, kind)]
    outputs: list = field(default_factory=list)   # [(name, kind)]


NODE_TYPES: dict[str, dict[str, NodeType]] = {"SHADER": {}, "GEOMETRY": {}, "SOUND": {}, "COMPOSITOR": {}}


def _nt(tree, idname, label, category, inputs, outputs):
    NODE_TYPES[tree][idname] = NodeType(idname, label, category, inputs, outputs)


# -- Shader nodes ---------------------------------------------------------
_nt("SHADER", "principled_bsdf", "Principled BSDF", "Shader",
    [("Base Color", "color"), ("Metallic", "float"), ("Roughness", "float"),
     ("IOR", "float"), ("Alpha", "float"), ("Normal", "vector"),
     ("Emission", "color"), ("Emission Strength", "float")],
    [("BSDF", "shader")])
_nt("SHADER", "emission", "Emission", "Shader", [("Color", "color"), ("Strength", "float")], [("Emission", "shader")])
_nt("SHADER", "mix_shader", "Mix Shader", "Shader", [("Fac", "float"), ("Shader", "shader"), ("Shader", "shader")], [("Shader", "shader")])
_nt("SHADER", "image_texture", "Image Texture", "Texture", [("Vector", "vector")], [("Color", "color"), ("Alpha", "float")])
_nt("SHADER", "noise_texture", "Noise Texture", "Texture", [("Vector", "vector"), ("Scale", "float"), ("Detail", "float")], [("Fac", "float"), ("Color", "color")])
_nt("SHADER", "color_ramp", "Color Ramp", "Converter", [("Fac", "float")], [("Color", "color"), ("Alpha", "float")])
_nt("SHADER", "mix_color", "Mix Color", "Color", [("Fac", "float"), ("A", "color"), ("B", "color")], [("Result", "color")])
_nt("SHADER", "tex_coord", "Texture Coordinate", "Input", [], [("Generated", "vector"), ("UV", "vector"), ("Object", "vector")])
_nt("SHADER", "material_output", "Material Output", "Output", [("Surface", "shader"), ("Volume", "shader"), ("Displacement", "vector")], [])

# -- Geometry nodes -------------------------------------------------------
_nt("GEOMETRY", "group_input", "Group Input", "Input", [], [("Geometry", "geometry")])
_nt("GEOMETRY", "group_output", "Group Output", "Output", [("Geometry", "geometry")], [])
_nt("GEOMETRY", "transform", "Transform Geometry", "Geometry", [("Geometry", "geometry"), ("Translation", "vector"), ("Rotation", "vector"), ("Scale", "vector")], [("Geometry", "geometry")])
_nt("GEOMETRY", "set_position", "Set Position", "Geometry", [("Geometry", "geometry"), ("Position", "vector"), ("Offset", "vector")], [("Geometry", "geometry")])
_nt("GEOMETRY", "subdivide", "Subdivide Mesh", "Geometry", [("Mesh", "geometry"), ("Level", "float")], [("Mesh", "geometry")])
_nt("GEOMETRY", "instance_on_points", "Instance on Points", "Geometry", [("Points", "geometry"), ("Instance", "geometry")], [("Instances", "geometry")])
_nt("GEOMETRY", "distribute_points", "Distribute Points on Faces", "Geometry", [("Mesh", "geometry"), ("Density", "float")], [("Points", "geometry")])

# -- Sound nodes (feed the SFX synth) ---------------------------------------
_nt("SOUND", "oscillator", "Oscillator", "Audio", [("Frequency", "float"), ("Amplitude", "float")], [("Audio", "audio")])
_nt("SOUND", "noise", "Noise", "Audio", [("Amplitude", "float")], [("Audio", "audio")])
_nt("SOUND", "envelope", "Envelope (ADSR)", "Audio", [("Audio", "audio"), ("Attack", "float"), ("Decay", "float"), ("Sustain", "float"), ("Release", "float")], [("Audio", "audio")])
_nt("SOUND", "filter", "Filter", "Audio", [("Audio", "audio"), ("Cutoff", "float"), ("Resonance", "float")], [("Audio", "audio")])
_nt("SOUND", "mix_audio", "Mix", "Audio", [("A", "audio"), ("B", "audio"), ("Fac", "float")], [("Audio", "audio")])
_nt("SOUND", "sim_event", "Simulation Event", "Input", [], [("Trigger", "float"), ("Impulse", "float")])
_nt("SOUND", "sound_output", "Sound Output", "Output", [("Audio", "audio")], [])

# -- Compositor -----------------------------------------------------------
_nt("COMPOSITOR", "render_layers", "Render Layers", "Input", [], [("Image", "image"), ("Depth", "float")])
_nt("COMPOSITOR", "glare", "Glare", "Color", [("Image", "image")], [("Image", "image")])
_nt("COMPOSITOR", "composite", "Composite", "Output", [("Image", "image")], [])


_last_id = [0]


def _new_id():
    _last_id[0] += 1
    return _last_id[0]


def _claim_id(i):
    """Use an id from a file / undo snapshot and keep new ids above it."""
    i = int(i)
    _last_id[0] = max(_last_id[0], i)
    return i


@dataclass
class Node:
    type: NodeType
    x: float = 0.0
    y: float = 0.0
    id: int = field(default_factory=_new_id)
    values: dict = field(default_factory=dict)  # unlinked input values


@dataclass
class Link:
    from_node: Node
    from_socket: int
    to_node: Node
    to_socket: int


class NodeTree:
    def __init__(self, tree_type="SHADER", name="NodeTree"):
        self.tree_type = tree_type
        self.name = name
        self.nodes: list[Node] = []
        self.links: list[Link] = []

    def add_node(self, idname, x=0.0, y=0.0):
        node = Node(NODE_TYPES[self.tree_type][idname], x, y)
        self.nodes.append(node)
        return node

    def remove_node(self, node):
        self.nodes.remove(node)
        self.links = [l for l in self.links if l.from_node is not node and l.to_node is not node]

    def link(self, from_node, from_socket, to_node, to_socket):
        # an input socket accepts only one link
        self.links = [l for l in self.links if not (l.to_node is to_node and l.to_socket == to_socket)]
        link = Link(from_node, from_socket, to_node, to_socket)
        self.links.append(link)
        return link

    def unlink(self, link):
        if link in self.links:
            self.links.remove(link)

    def evaluate(self):
        not_implemented(f"{dict(TREE_TYPES)[self.tree_type]} evaluation")  # TODO(impl)

    # -- serialization (undo snapshots and .usd files) -------------------------------
    def to_dict(self):
        return {
            "type": self.tree_type, "name": self.name,
            "nodes": [{"id": n.id, "node": n.type.idname, "x": n.x, "y": n.y, "values": _plain(n.values)}
                      for n in self.nodes],
            "links": [[l.from_node.id, l.from_socket, l.to_node.id, l.to_socket] for l in self.links],
        }

    def load_dict(self, d):
        """Replace this tree's contents in place (editors keep their reference to the tree)."""
        self.tree_type = d.get("type", self.tree_type)
        self.name = d.get("name", self.name)
        catalogue = NODE_TYPES.get(self.tree_type, {})
        by_id = {}
        self.nodes = []
        for nd in d.get("nodes", []):
            ntype = catalogue.get(nd.get("node"))
            if ntype is None:
                continue   # node type from a newer version: skip rather than fail the whole file
            node = Node(ntype, float(nd.get("x", 0)), float(nd.get("y", 0)),
                        id=_claim_id(nd["id"]) if "id" in nd else _new_id(), values=dict(nd.get("values", {})))
            by_id[nd.get("id")] = node
            self.nodes.append(node)
        self.links = [Link(by_id[a], int(sa), by_id[b], int(sb))
                      for a, sa, b, sb in d.get("links", []) if a in by_id and b in by_id]
        return self

    @staticmethod
    def from_dict(d):
        return NodeTree(d.get("type", "SHADER"), d.get("name", "NodeTree")).load_dict(d)


def _plain(value):
    """Copy of a node value dict with tuples as lists (JSON friendly, and detached from the node)."""
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return value


def default_tree(tree_type):
    tree = NodeTree(tree_type, dict(TREE_TYPES)[tree_type])
    if tree_type == "SHADER":
        bsdf = tree.add_node("principled_bsdf", -60, -80)
        out = tree.add_node("material_output", 220, -40)
        tree.link(bsdf, 0, out, 0)
    elif tree_type == "GEOMETRY":
        gi = tree.add_node("group_input", -260, 0)
        tf = tree.add_node("transform", -20, -40)
        go = tree.add_node("group_output", 240, 0)
        tree.link(gi, 0, tf, 0)
        tree.link(tf, 0, go, 0)
    elif tree_type == "SOUND":
        ev = tree.add_node("sim_event", -420, -40)
        nz = tree.add_node("noise", -420, 80)
        env = tree.add_node("envelope", -180, 0)
        flt = tree.add_node("filter", 60, 0)
        out = tree.add_node("sound_output", 300, 0)
        tree.link(nz, 0, env, 0)
        tree.link(env, 0, flt, 0)
        tree.link(flt, 0, out, 0)
        _ = ev
    elif tree_type == "COMPOSITOR":
        rl = tree.add_node("render_layers", -200, 0)
        co = tree.add_node("composite", 120, 0)
        tree.link(rl, 0, co, 0)
    return tree
