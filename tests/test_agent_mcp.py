"""The agent bridge on the official MCP SDK (agent/bridge.py) and typed operator parameters
(core/params.py). The bridge is driven in-process by the SDK's own client against a fake app."""

import json

import pytest

from easy3d.core import operators
from easy3d.core.params import ParamsError, model_from_schema, schema_of, validate

S = operators.schema


# -- typed parameters ------------------------------------------------------------------
def test_schema_checks_give_short_fixable_messages():
    sch = S(["kind"], kind=operators.enum("CUBE", "PLANE"), size={"type": "number", "minimum": 0.1},
            location=operators.VEC3, count=operators.INTEGER)
    assert validate(sch, {"kind": "CUBE", "size": 2}) == {"kind": "CUBE", "size": 2.0}
    with pytest.raises(ParamsError) as e:
        validate(sch, {"kind": "SPHERE", "size": 0, "location": [1, 2], "colour": "red"}, "object_add")
    msg = str(e.value)
    assert msg.startswith("Invalid arguments for object_add")
    for part in ("kind:", "size:", "location:", "colour: unknown parameter", "Parameters: kind, size"):
        assert part in msg, msg
    with pytest.raises(ParamsError, match="kind: required"):
        validate(sch, {})
    with pytest.raises(ParamsError, match="takes no parameters"):
        validate(None, {"x": 1}, "get_scene")


def test_strings_are_not_numbers_and_extras_pass_for_kwargs_operators():
    sch = S(name=operators.STRING, n=operators.INTEGER)
    with pytest.raises(ParamsError):
        validate(sch, {"name": 3})
    assert validate(sch, {"n": 4, "other": 1}, allow_extra=True) == {"n": 4, "other": 1}
    assert model_from_schema(sch) is model_from_schema(sch)          # cached


def test_every_registered_operator_has_a_working_model():
    from easy3d.core import ops_builtin  # registers the operators
    assert ops_builtin

    for op in operators.all_operators():
        if op.params:
            model_from_schema(op.params)
    op = operators.get("human.shape")
    with pytest.raises(ParamsError, match="valuez: unknown parameter"):
        operators.check_args(op, {"valuez": {}})
    assert operators.check_args(operators.get("sound.set"), {"anything": 1})["anything"] == 1   # **kwargs


def test_an_operator_can_declare_a_pydantic_model():
    from pydantic import BaseModel, Field

    class Params(BaseModel):
        height: float = Field(1.75, ge=0.5, le=2.5, description="Height in metres")
        name: str = "Bob"

    op = operators.register("test.typed_params", "Typed", lambda ctx, **kw: kw, params=Params)
    try:
        assert op.params["properties"]["height"]["maximum"] == 2.5 and op.model is Params
        assert "$defs" not in json.dumps(schema_of(Params))
        with pytest.raises(ParamsError, match="height"):
            operators.check_args(op, {"height": 9})
    finally:
        operators._registry.pop("test.typed_params", None)


# -- the MCP bridge ----------------------------------------------------------------------
mcp = pytest.importorskip("mcp")


class FakeApp:
    """Stands in for the running Easy3D (agent/server.py)."""

    def __init__(self, running=True):
        self.running = running
        self.calls = []

    def request(self, method, params=None, timeout=None, on_progress=None):
        if not self.running:
            raise ConnectionRefusedError("not running")
        self.calls.append((method, params))
        if method == "tools/list":
            return {"tools": [{"name": "get_scene", "description": "Scene JSON",
                               "inputSchema": {"type": "object", "properties": {}}},
                              {"name": "object_add", "description": "Add",
                               "inputSchema": S(["kind"], kind=operators.STRING)}]}
        name = params["name"]
        if name == "get_scene":
            return {"content": [{"type": "text", "text": json.dumps({"objects": [{"name": "Cube"}]})}],
                    "isError": False}
        if name == "object_add":
            for i in range(3):
                on_progress and on_progress({"progress": i + 1, "message": f"step {i + 1}"})
            return {"content": [{"type": "text", "text": "Cube (MESH)"},
                                {"type": "image", "data": "iVBORw0KGgo=", "mimeType": "image/png"}],
                    "isError": False}
        return {"content": [{"type": "text", "text": f"Unknown tool {name!r}"}], "isError": True}

    def launch(self):
        self.running = True
        return "Easy3D started.", True


def _run(coro_fn):
    import anyio

    return anyio.run(coro_fn)


def test_bridge_lists_tools_calls_them_and_reports_progress():
    from easy3d.agent import bridge

    app = FakeApp()
    server = bridge.build_server(app.request, app.launch)

    async def go():
        async with mcp.Client(server) as client:
            names = [t.name for t in (await client.list_tools()).tools]
            assert names == ["easy3d_launch", "get_scene", "object_add"]

            scene = await client.call_tool("get_scene", {})
            assert not scene.is_error and scene.structured_content == {"objects": [{"name": "Cube"}]}

            seen = []

            async def on_progress(progress, total, message):
                seen.append(message)

            res = await client.call_tool("object_add", {"kind": "CUBE"}, progress_callback=on_progress)
            assert [c.type for c in res.content] == ["text", "image"] and res.structured_content is None
            assert seen == ["step 1", "step 2", "step 3"]

            bad = await client.call_tool("nope", {})
            assert bad.is_error

    _run(go)
    assert ("tools/call", {"name": "object_add", "arguments": {"kind": "CUBE"}}) in app.calls


def test_bridge_offers_launch_when_the_app_is_down_and_serves_guides():
    from easy3d.agent import bridge

    app = FakeApp(running=False)
    server = bridge.build_server(app.request, app.launch)

    async def go():
        async with mcp.Client(server) as client:
            assert [t.name for t in (await client.list_tools()).tools] == ["easy3d_launch"]
            down = await client.call_tool("get_scene", {})
            assert down.is_error and "easy3d_launch" in down.content[0].text
            up = await client.call_tool("easy3d_launch", {})
            assert "started" in up.content[0].text
            assert len((await client.list_tools()).tools) == 3

            uris = [str(r.uri) for r in (await client.list_resources()).resources]
            assert "easy3d://guide/getting_started" in uris and "easy3d://scene" in uris
            guide = await client.read_resource("easy3d://guide/getting_started")
            assert len(guide.contents[0].text) > 100
            scene = await client.read_resource("easy3d://scene")
            assert json.loads(scene.contents[0].text)["objects"][0]["name"] == "Cube"

    _run(go)
