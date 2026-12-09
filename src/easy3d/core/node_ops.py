"""Operators for the scene's node trees (Geometry Nodes groups; also Sound / Compositor trees).

Material (shader) trees have their own operators in materials/ops.py."""

from . import events
from .operators import INTEGER, NUMBER, STRING, described, operator, schema

TREE = described(STRING, "Node tree key in the scene (default 'GEOMETRY', the default Geometry Nodes group)")
SOCKET = described({"type": ["integer", "string"]}, "Socket name or index")


def _tree(ctx, key):
    key = key or "GEOMETRY"
    t = ctx.scene.node_trees.get(key)
    if t is None:
        raise ValueError(f"No node tree {key!r}; trees: {sorted(ctx.scene.node_trees)}")
    return t


def _changed():
    events.emit("nodes")
    events.emit("redraw")


def _describe(tree):
    from ..materials.ops import describe_tree
    from . import geonodes
    d = describe_tree(tree)
    d["type"], d["name"] = tree.tree_type, tree.name
    if tree.tree_type == "GEOMETRY":
        for nd, n in zip(d["nodes"], tree.nodes):
            if n.type.idname in geonodes.SETTINGS:
                nd["settings"] = geonodes.SETTINGS[n.type.idname]
    return d


def _node_types_doc():
    from ..materials.nodes import NODE_TYPES
    return ", ".join(sorted(NODE_TYPES["GEOMETRY"]))


@operator("node.group_new", "New Geometry Node Group",
          "Create a Geometry Nodes group (Group Input -> Group Output). Use it from an object with "
          "object.modifier_add(type='NODES', settings={'group': name}).",
          params=schema(["name"], name=STRING, empty=described({"type": "boolean"}, "No nodes at all")))
def group_new(ctx, name, empty=False):
    from ..materials.nodes import NodeTree
    if name in ctx.scene.node_trees:
        raise ValueError(f"A node tree named {name!r} exists")
    t = NodeTree("GEOMETRY", name)
    if not empty:
        gi = t.add_node("group_input", -300, 0)
        go = t.add_node("group_output", 300, 0)
        t.link(gi, 0, go, 0)
    ctx.scene.node_trees[name] = t
    _changed()
    return _describe(t)


@operator("node.tree", "Describe Node Tree", "Nodes, their sockets / values / settings, and links of a tree.",
          params=schema(tree=TREE), undo=False)
def tree_describe(ctx, tree=None):
    return _describe(_tree(ctx, tree))


@operator("node.add", "Add Node",
          "Add a node to a scene node tree; returns its id. Geometry node types: " + _node_types_doc()
          + ". Unlinked socket values and settings (lower-case keys, e.g. operation, object, domain, mode) go in values.",
          params=schema(["node"], tree=TREE, node=STRING, x=NUMBER, y=NUMBER,
                        values=described({"type": "object"}, "socket name -> value, settings")))
def node_add(ctx, node, tree=None, x=0.0, y=0.0, values=None):
    from ..materials.nodes import NODE_TYPES
    t = _tree(ctx, tree)
    if node not in NODE_TYPES.get(t.tree_type, {}):
        raise ValueError(f"No {t.tree_type} node {node!r}; types: {sorted(NODE_TYPES.get(t.tree_type, {}))}")
    n = t.add_node(node, float(x), float(y))
    if values:
        _set_values(n, values)
    _changed()
    return n.id


def _set_values(n, values):
    names = {s[0] for s in n.type.inputs}
    for k in values:
        base = k.split(".")[0]
        if base not in names and not k.islower():
            raise ValueError(f"{n.type.label} has no input {k!r}; inputs: {sorted(names)}")
    n.values.update(values)


@operator("node.set", "Set Node Values", "Set unlinked socket values or settings of a node.",
          params=schema(["node", "values"], tree=TREE, node=described(INTEGER, "node id"),
                        values=described({"type": "object"}, "socket name -> value, or settings")))
def node_set(ctx, node, values, tree=None):
    from ..materials.ops import _node
    n = _node(_tree(ctx, tree), node)
    _set_values(n, values)
    _changed()
    return dict(n.values)


@operator("node.link", "Link Nodes", "Connect an output socket to an input socket.",
          params=schema(["from_node", "from_socket", "to_node", "to_socket"], tree=TREE,
                        from_node=INTEGER, from_socket=SOCKET, to_node=INTEGER, to_socket=SOCKET,
                        to_index=described(INTEGER, "Which of several same-named inputs (Join Geometry's)")))
def node_link(ctx, from_node, from_socket, to_node, to_socket, tree=None, to_index=0):
    from ..materials.ops import _node, _socket
    t = _tree(ctx, tree)
    a, b = _node(t, from_node), _node(t, to_node)
    j = _socket(b.type.inputs, to_socket, "input")
    if to_index and not isinstance(to_socket, int):
        same = [i for i, (nm, _) in enumerate(b.type.inputs) if nm == b.type.inputs[j][0]]
        if not 0 <= to_index < len(same):
            raise ValueError(f"{b.type.label} has {len(same)} {b.type.inputs[j][0]!r} inputs")
        j = same[to_index]
    t.link(a, _socket(a.type.outputs, from_socket, "output"), b, j)
    _changed()
    return _describe(t)["links"]


@operator("node.unlink", "Unlink Input", "Disconnect whatever feeds an input socket.",
          params=schema(["node", "socket"], tree=TREE, node=INTEGER, socket=SOCKET))
def node_unlink(ctx, node, socket, tree=None):
    from ..materials.ops import _node, _socket
    t = _tree(ctx, tree)
    n = _node(t, node)
    j = _socket(n.type.inputs, socket, "input")
    for link in list(t.links):
        if link.to_node is n and link.to_socket == j:
            t.unlink(link)
    _changed()
    return _describe(t)["links"]


@operator("node.remove", "Remove Node", "Delete a node and its links.",
          params=schema(["node"], tree=TREE, node=INTEGER))
def node_remove(ctx, node, tree=None):
    from ..materials.ops import _node
    t = _tree(ctx, tree)
    t.remove_node(_node(t, node))
    _changed()


@operator("node.group_remove", "Remove Node Group", "Delete a Geometry Nodes group (not the default one).",
          params=schema(["name"], name=STRING), destructive=True)
def group_remove(ctx, name):
    if name in ("GEOMETRY", "SOUND", "COMPOSITOR"):
        raise ValueError("The default trees cannot be removed")
    _tree(ctx, name)
    del ctx.scene.node_trees[name]
    _changed()


@operator("node.evaluate", "Evaluate Geometry Nodes",
          "Run a Geometry Nodes group on an object's mesh (or on nothing) without changing anything; "
          "returns the result's size and bounds.",
          params=schema(tree=TREE, object=described(STRING, "Mesh object fed to Group Input (optional)")),
          undo=False)
def node_evaluate(ctx, tree=None, object=None):
    from . import geonodes
    from .scene import Mesh
    t = _tree(ctx, tree)
    if t.tree_type != "GEOMETRY":
        raise ValueError("Only Geometry Nodes trees evaluate to geometry")
    obj = next((o for o in ctx.scene.objects if o.name == object), None) if object else None
    mesh = obj.data if obj is not None and isinstance(obj.data, Mesh) else Mesh()
    out = geonodes.evaluate_tree(t, mesh, obj, ctx.scene)
    res = {"verts": len(out.verts), "faces": len(out.faces)}
    if out.verts:
        res["min"] = [min(v[i] for v in out.verts) for i in range(3)]
        res["max"] = [max(v[i] for v in out.verts) for i in range(3)]
    return res

