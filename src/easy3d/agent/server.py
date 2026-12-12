"""In-app agent server: localhost TCP, newline-delimited JSON, per-session token.

The port and token are written to %APPDATA%/Easy3D/agent.json so the stdio
bridge (bridge.py) can find the running app. Requests run on the Qt UI thread,
so tools may touch widgets and the scene directly.

Request:  {"id": 1, "token": "...", "method": "ping" | "tools/list" | "tools/call", "params": {...}}
Response: {"id": 1, "result": {...}}  or  {"id": 1, "error": "message"}
While a tool runs, its log lines are sent first as progress:
          {"id": 1, "progress": {"progress": n, "message": "..."}}
"""

import json
import os
import secrets

from PySide6.QtCore import QObject, QTimer
from PySide6.QtNetwork import QHostAddress, QTcpServer

from .. import APP_NAME, __version__
from ..core import busy, events, log

INFO_DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "Easy3D")
INFO_FILE = os.path.join(INFO_DIR, "agent.json")


class AgentServer(QObject):
    def __init__(self, tools, parent=None):
        super().__init__(parent)
        self.tools = tools
        self.token = secrets.token_hex(16)
        self.server = QTcpServer(self)
        self.server.newConnection.connect(self._on_connection)
        self._buffers = {}
        self._busy = set()

    def start(self):
        if not self.server.listen(QHostAddress(QHostAddress.SpecialAddress.LocalHost), 0):
            log.error(f"Agent server failed to start: {self.server.errorString()}")
            return False
        os.makedirs(INFO_DIR, exist_ok=True)
        with open(INFO_FILE, "w", encoding="utf-8") as f:
            json.dump({"port": self.server.serverPort(), "token": self.token, "pid": os.getpid(),
                       "app": APP_NAME, "version": __version__}, f)
        log.info(f"Agent server listening on 127.0.0.1:{self.server.serverPort()} (MCP via easy3d-mcp)")
        return True

    def stop(self):
        self.server.close()
        try:
            with open(INFO_FILE, encoding="utf-8") as f:
                if json.load(f).get("token") == self.token:
                    os.remove(INFO_FILE)
        except (OSError, ValueError):
            pass

    # -- connections ---------------------------------------------------------
    def _on_connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            key = id(sock)
            self._buffers[key] = b""
            sock.readyRead.connect(lambda s=sock: self._on_ready(s))
            sock.disconnected.connect(lambda s=sock: self._on_closed(s))

    def _on_closed(self, sock):
        self._buffers.pop(id(sock), None)
        sock.deleteLater()

    def _on_ready(self, sock):
        key = id(sock)
        self._buffers[key] = self._buffers.get(key, b"") + bytes(sock.readAll())
        if key in self._busy:   # re-entered from a nested event loop (approval dialog)
            return
        if busy.active():       # a bake / render is pumping events: answer when it is over
            QTimer.singleShot(150, lambda s=sock: self._retry(s))
            return
        self._busy.add(key)
        try:
            while b"\n" in self._buffers.get(key, b""):
                line, self._buffers[key] = self._buffers[key].split(b"\n", 1)
                if line.strip():
                    self._reply(sock, self._handle(line, sock))
        finally:
            self._busy.discard(key)

    def _retry(self, sock):
        if id(sock) in self._buffers:   # still connected
            self._on_ready(sock)

    def _reply(self, sock, response):
        sock.write(json.dumps(response).encode("utf-8") + b"\n")
        sock.flush()

    def _progress(self, sock, rid):
        """Forward the app's log lines to the caller while a tool runs."""
        count = [0]

        def send(entry):
            count[0] += 1
            try:
                self._reply(sock, {"id": rid, "progress": {"progress": count[0], "message": entry.message}})
            except RuntimeError:     # socket already gone
                pass

        return send

    def _handle(self, line, sock=None):
        try:
            req = json.loads(line)
        except ValueError:
            return {"id": None, "error": "invalid JSON"}
        rid = req.get("id")
        if req.get("token") != self.token:
            return {"id": rid, "error": "bad token"}
        method, params = req.get("method"), req.get("params") or {}
        try:
            if method == "ping":
                return {"id": rid, "result": {"app": APP_NAME, "version": __version__}}
            if method == "tools/list":
                return {"id": rid, "result": {"tools": self.tools.list()}}
            if method == "tools/call":
                fwd = self._progress(sock, rid) if sock is not None else None
                if fwd:
                    events.subscribe("log", fwd)
                try:
                    return {"id": rid, "result": self.tools.call(params.get("name"), params.get("arguments"))}
                finally:
                    if fwd:
                        events.unsubscribe("log", fwd)
            return {"id": rid, "error": f"unknown method {method!r}"}
        except Exception as exc:
            return {"id": rid, "error": f"{type(exc).__name__}: {exc}"}
