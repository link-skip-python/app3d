"""easy3d-mcp: the MCP server agents connect to; it forwards tool calls to a running Easy3D.

Built on the official MCP Python SDK (``mcp``). Launched by file path from Claude Code:

    claude mcp add --scope user easy3d -- <venv python> <repo>/src/easy3d/agent/bridge.py

What it offers:
  * tools      - every operator plus the scene / vision tools, fetched live from the app
                 (agent/tools.py). If Easy3D is not running, the only tool is ``easy3d_launch``,
                 which starts it and tells the client the tool list changed.
  * progress   - long tool calls report what the app is doing (its log lines) as MCP
                 progress notifications, so the agent sees more than a silent wait.
  * resources  - the how-to guides (``easy3d://guide/<id>``) and the live scene as JSON
                 (``easy3d://scene``).
  * structured results - when a tool answers with a JSON object, it is also returned as
                 ``structuredContent``.

The app side is a localhost TCP server with newline-delimited JSON (agent/server.py).
"""

import json
import os
import socket
import subprocess
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.dirname(os.path.dirname(_HERE))
# run by file path: keep this folder's server.py / tools.py from shadowing other modules
sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != _HERE]

INFO_FILE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Easy3D", "agent.json")
GUIDE_DIR = os.path.join(SRC_DIR, "easy3d", "guides")
VERSION = "2.0.1"

INSTRUCTIONS = (
    "Easy3D is a Blender-like 3D suite (Z up, metres, degrees). Every operator is a tool. "
    "Start with read_guide('getting_started') and get_scene; verify your work with screenshot or "
    "render_views, and the camera's shot with render_preview. Tools marked NOT IMPLEMENTED YET are placeholders. Destructive tools ask the user. "
    "Humans hold objects with human_hold (not by placing the object near the hand); a GRIP CHECK line in a "
    "result means a hand does not really hold something: fix it. Pose humans by goal: human_pose_preset, human_reach, "
    "human_look_at, human_aim. Place by relation with object_place, frame shots with camera_frame, light with "
    "light_rig. Run scene_check before calling a scene done. When a choice is really the user's (a style, "
    "which of several looks), ask with ask_user (a popup in the app) instead of guessing. "
    "Guides and the live scene are also available as resources (easy3d://guide/<id>, easy3d://scene)."
)

LAUNCH_TOOL = {
    "name": "easy3d_launch",
    "description": "Start the Easy3D application if it is not running. Its full tool set appears once it is up.",
    "inputSchema": {"type": "object", "properties": {}},
}


# -- talking to the app (blocking; run in a worker thread) -------------------------------
def app_request(method, params=None, timeout=None, on_progress=None):
    """One request to the running app. Lines with "progress" arrive before the answer."""
    with open(INFO_FILE, encoding="utf-8") as f:
        info = json.load(f)
    with socket.create_connection(("127.0.0.1", info["port"]), timeout=5) as s:
        s.settimeout(timeout)
        req = {"id": 1, "token": info["token"], "method": method, "params": params or {}}
        s.sendall((json.dumps(req) + "\n").encode("utf-8"))
        buf = b""
        while True:
            while b"\n" not in buf:
                chunk = s.recv(1 << 20)
                if not chunk:
                    raise ConnectionError("Easy3D closed the connection")
                buf += chunk
            line, buf = buf.split(b"\n", 1)
            resp = json.loads(line)
            if "progress" in resp:
                if on_progress:
                    on_progress(resp["progress"])
                continue
            if "error" in resp:
                raise RuntimeError(resp["error"])
            return resp["result"]


def app_running():
    try:
        app_request("ping", timeout=3)
        return True
    except Exception:
        return False


def launch():
    """Start Easy3D (detached). Returns (message, started_now)."""
    if app_running():
        return "Easy3D is already running.", False
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC_DIR + os.pathsep + env.get("PYTHONPATH", "")
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    if getattr(sys, "frozen", False):   # installed build: Easy3D.exe sits next to easy3d-mcp.exe
        cwd = os.path.dirname(os.path.abspath(sys.executable))
        cmd = [os.path.join(cwd, "Easy3D.exe")]
    else:
        cmd, cwd = [sys.executable, "-m", "easy3d"], os.path.dirname(SRC_DIR)
    subprocess.Popen(cmd, env=env, cwd=cwd,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags)
    deadline = time.time() + 45
    while time.time() < deadline:
        if app_running():
            return "Easy3D started. The full tool list is now available (start with read_guide 'getting_started').", True
        time.sleep(0.5)
    return "Launched Easy3D but it did not answer within 45 s.", False


def guides():
    try:
        return sorted(f[:-3] for f in os.listdir(GUIDE_DIR) if f.endswith(".md"))
    except OSError:
        return []


def _guide_title(gid):
    try:
        with open(os.path.join(GUIDE_DIR, gid + ".md"), encoding="utf-8") as f:
            first = f.readline().strip()
        return first.lstrip("# ").strip() or gid
    except OSError:
        return gid


def _structured(content):
    """The JSON object a text-only result carries, if it is one."""
    if len(content) != 1 or content[0].get("type") != "text":
        return None
    try:
        value = json.loads(content[0]["text"])
    except (ValueError, TypeError):
        return None
    return value if isinstance(value, dict) else None


# -- the MCP server ---------------------------------------------------------------------
def build_server(request=app_request, launcher=launch):
    """The MCP server. ``request`` / ``launcher`` are injectable for tests."""
    import anyio
    import anyio.from_thread
    import anyio.to_thread
    import mcp_types as types
    from mcp.server.lowlevel import Server

    def tool(d):
        return types.Tool(name=d["name"], description=d.get("description"),
                          input_schema=d.get("inputSchema") or {"type": "object", "properties": {}})

    def content(items):
        out = []
        for c in items:
            if c.get("type") == "image":
                out.append(types.ImageContent(type="image", data=c["data"], mime_type=c.get("mimeType", "image/png")))
            else:
                out.append(types.TextContent(type="text", text=str(c.get("text", ""))))
        return out

    def failed(msg):
        return types.CallToolResult(content=[types.TextContent(type="text", text=msg)], is_error=True)

    async def list_tools(ctx, params):
        try:
            tools = (await anyio.to_thread.run_sync(lambda: request("tools/list", timeout=30)))["tools"]
        except Exception:
            tools = []
        return types.ListToolsResult(tools=[tool(LAUNCH_TOOL)] + [tool(t) for t in tools])

    async def call_tool(ctx, params):
        name, args = params.name, params.arguments or {}
        if name == "easy3d_launch":
            msg, started = await anyio.to_thread.run_sync(launcher)
            if started:
                await ctx.session.send_tool_list_changed()
                await ctx.session.send_resource_list_changed()
            return types.CallToolResult(content=[types.TextContent(type="text", text=msg)], is_error=False)

        count = [0]

        def progress(p):      # called from the worker thread for each app log line
            count[0] += 1
            try:
                anyio.from_thread.run(ctx.session.report_progress, float(p.get("progress", count[0])),
                                      p.get("total"), p.get("message"))
            except Exception:
                pass

        try:
            res = await anyio.to_thread.run_sync(
                lambda: request("tools/call", {"name": name, "arguments": args}, on_progress=progress))
        except Exception as exc:
            return failed(f"Easy3D is not reachable ({exc}). Call easy3d_launch.")
        items = res.get("content") or []
        return types.CallToolResult(content=content(items), structured_content=_structured(items),
                                    is_error=bool(res.get("isError")))

    async def list_resources(ctx, params):
        res = [types.Resource(name=f"guide: {g}", title=_guide_title(g), uri=f"easy3d://guide/{g}",
                              mime_type="text/markdown", description="Easy3D how-to guide")
               for g in guides()]
        res.append(types.Resource(name="scene", title="Current scene", uri="easy3d://scene",
                                  mime_type="application/json",
                                  description="The open scene as JSON: objects, transforms, materials, frame range."))
        return types.ListResourcesResult(resources=res)

    async def read_resource(ctx, params):
        uri = str(params.uri)
        if uri.startswith("easy3d://guide/"):
            gid = os.path.basename(uri.rsplit("/", 1)[-1]).removesuffix(".md")
            if gid not in guides():
                raise ValueError(f"No guide {gid!r}")
            with open(os.path.join(GUIDE_DIR, gid + ".md"), encoding="utf-8") as f:
                body, mime = f.read(), "text/markdown"
        elif uri == "easy3d://scene":
            res = await anyio.to_thread.run_sync(
                lambda: request("tools/call", {"name": "get_scene", "arguments": {}}))
            body, mime = (res.get("content") or [{}])[0].get("text", "{}"), "application/json"
        else:
            raise ValueError(f"Unknown resource {uri!r}")
        return types.ReadResourceResult(contents=[types.TextResourceContents(uri=uri, mime_type=mime, text=body)])

    return Server("easy3d", version=VERSION, instructions=INSTRUCTIONS,
                  on_list_tools=list_tools, on_call_tool=call_tool,
                  on_list_resources=list_resources, on_read_resource=read_resource)


def main():
    import anyio
    from mcp.server.lowlevel.server import NotificationOptions
    from mcp.server.stdio import stdio_server

    server = build_server()

    async def run():
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options(
                NotificationOptions(tools_changed=True, resources_changed=True)))

    anyio.run(run)


if __name__ == "__main__":
    main()
