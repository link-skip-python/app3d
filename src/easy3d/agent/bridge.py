"""easy3d-mcp: stdio MCP server that forwards tool calls to a running Easy3D.

Standard library only, so it can be launched by file path from Claude Code:

    claude mcp add --scope user easy3d -- <python> <repo>/src/easy3d/agent/bridge.py

If Easy3D is not running, the only tool offered is ``easy3d_launch``, which
starts it and then notifies the client that the tool list changed.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time

INFO_FILE = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Easy3D", "agent.json")
SRC_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_PROTOCOL = "2025-06-18"
VERSION = "0.0.1"

INSTRUCTIONS = (
    "Easy3D is a Blender-like 3D suite (Z up, metres, degrees). Every operator is a tool. "
    "Start with read_guide('getting_started') and get_scene; verify your work with screenshot or "
    "render_views. Tools marked NOT IMPLEMENTED YET are placeholders. Destructive tools ask the user."
)

LAUNCH_TOOL = {
    "name": "easy3d_launch",
    "description": "Start the Easy3D application if it is not running. Its full tool set appears once it is up.",
    "inputSchema": {"type": "object", "properties": {}},
}

_out_lock = threading.Lock()


def send(msg):
    with _out_lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def app_request(method, params=None, timeout=None):
    with open(INFO_FILE, encoding="utf-8") as f:
        info = json.load(f)
    with socket.create_connection(("127.0.0.1", info["port"]), timeout=5) as s:
        s.settimeout(timeout)
        req = {"id": 1, "token": info["token"], "method": method, "params": params or {}}
        s.sendall((json.dumps(req) + "\n").encode("utf-8"))
        buf = b""
        while b"\n" not in buf:
            chunk = s.recv(1 << 20)
            if not chunk:
                raise ConnectionError("Easy3D closed the connection")
            buf += chunk
    resp = json.loads(buf.split(b"\n", 1)[0])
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
    if app_running():
        return "Easy3D is already running."
    env = dict(os.environ)
    env["PYTHONPATH"] = SRC_DIR + os.pathsep + env.get("PYTHONPATH", "")
    flags = 0
    if sys.platform == "win32":
        flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([sys.executable, "-m", "easy3d"], env=env, cwd=os.path.dirname(SRC_DIR),
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=flags)
    deadline = time.time() + 45
    while time.time() < deadline:
        if app_running():
            send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            return "Easy3D started. The full tool list is now available (start with read_guide 'getting_started')."
        time.sleep(0.5)
    return "Launched Easy3D but it did not answer within 45 s."


def result_for(method, params):
    if method == "initialize":
        return {
            "protocolVersion": params.get("protocolVersion", DEFAULT_PROTOCOL),
            "capabilities": {"tools": {"listChanged": True}},
            "serverInfo": {"name": "easy3d", "version": VERSION},
            "instructions": INSTRUCTIONS,
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        try:
            tools = app_request("tools/list", timeout=30)["tools"]
        except Exception:
            tools = []
        return {"tools": [LAUNCH_TOOL] + tools}
    if method == "tools/call":
        name = params.get("name")
        if name == "easy3d_launch":
            return {"content": [{"type": "text", "text": launch()}], "isError": False}
        try:
            return app_request("tools/call", {"name": name, "arguments": params.get("arguments") or {}})
        except Exception as exc:
            return {"content": [{"type": "text", "text": f"Easy3D is not reachable ({exc}). Call easy3d_launch."}],
                    "isError": True}
    raise LookupError(method)


def main():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except ValueError:
            send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
            continue
        if "id" not in req:      # notification (e.g. notifications/initialized)
            continue
        try:
            send({"jsonrpc": "2.0", "id": req["id"], "result": result_for(req.get("method"), req.get("params") or {})})
        except LookupError:
            send({"jsonrpc": "2.0", "id": req["id"],
                  "error": {"code": -32601, "message": f"Method not found: {req.get('method')}"}})
        except Exception as exc:
            send({"jsonrpc": "2.0", "id": req["id"], "error": {"code": -32603, "message": str(exc)}})


if __name__ == "__main__":
    main()
