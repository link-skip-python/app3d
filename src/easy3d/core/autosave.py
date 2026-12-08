"""Autosave and crash recovery (decision #36).

* Every running Easy3D writes `<data_dir>/autosave/session_<pid>.json` while it runs.
* The UI calls `tick()` on a timer (Preferences > Autosave, default every 2 minutes). When the scene
  has unsaved changes it is written to `session_<pid>.usdc` (atomic: a failed write keeps the last one).
* A clean exit calls `shutdown()`, which deletes both files.
* Files left by a process that is no longer running mean Easy3D crashed or was killed: the next start
  offers `recoverable()` sessions, `recover()` opens one as unsaved work (Save writes to the file it
  came from, if it had one).
"""

import glob
import json
import os
import time

from . import events, log
from .undo import stack

_state = {"last_write": 0.0, "last_version": None}


def folder():
    from .files import data_dir
    path = os.path.join(data_dir(), "autosave")
    os.makedirs(path, exist_ok=True)
    return path


def _paths(pid=None):
    pid = pid or os.getpid()
    base = os.path.join(folder(), f"session_{pid}")
    return base + ".json", base + ".usdc"


def pid_alive(pid):
    if pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = wintypes.HANDLE
        handle = k32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        code = wintypes.DWORD()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259            # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _write_info(ctx, saved_at=None):
    info_path, _ = _paths()
    info = {"pid": os.getpid(), "started": _state.setdefault("started", time.time()),
            "filepath": ctx.filepath, "autosaved": saved_at}
    tmp = info_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(info, f)
    os.replace(tmp, info_path)


def start(ctx):
    """Register this session (call once at startup, after the recovery check)."""
    _write_info(ctx)
    events.subscribe("file", lambda *_: _safe(_write_info, ctx, _state.get("saved_at")))


def _safe(fn, *args):
    try:
        fn(*args)
    except OSError:
        pass


def tick(ctx, force=False):
    """Autosave now if the scene changed since the last autosave / save. Returns the path or None."""
    from ..io import usd_io

    stack.checkpoint("Edit")                      # pending UI edits become a step first
    marker = stack.steps[stack.index] if stack.steps else None   # the Step object itself (ids get reused)
    if not force and (marker is _state["last_version"] or not stack.dirty):
        return None
    _, usd = _paths()
    try:
        usd_io.write(usd, ctx.scene)
    except Exception as exc:   # noqa: BLE001 - an autosave failure must never interrupt work
        log.warn(f"Autosave failed: {exc}")
        return None
    _state["last_version"] = marker
    _state["saved_at"] = time.time()
    _safe(_write_info, ctx, _state["saved_at"])
    return usd


def shutdown():
    """Clean exit: nothing to recover from this session."""
    for p in _paths():
        if os.path.exists(p):
            _safe(os.remove, p)


def recoverable():
    """Sessions whose process is gone and that left an autosave: [info dict + 'usd'], newest first."""
    out = []
    for info_path in glob.glob(os.path.join(folder(), "session_*.json")):
        try:
            with open(info_path, encoding="utf-8") as f:
                info = json.load(f)
        except (OSError, ValueError):
            continue
        pid = int(info.get("pid", 0))
        if pid_alive(pid):
            continue
        usd = os.path.splitext(info_path)[0] + ".usdc"
        if os.path.exists(usd):
            info["usd"] = usd
            info["info_path"] = info_path
            out.append(info)
        else:   # crashed before any autosave: nothing to recover
            _safe(os.remove, info_path)
    return sorted(out, key=lambda i: i.get("autosaved") or 0, reverse=True)


def recover(ctx, info):
    """Open a crashed session's autosave as unsaved work, then forget it."""
    from .files import open_file

    open_file(ctx, info["usd"], remember=False)
    ctx.filepath = info.get("filepath")
    stack._saved = None                      # it is unsaved work
    events.emit("file", ctx.filepath)
    discard(info)
    log.info("Recovered unsaved work" + (f" for {os.path.basename(ctx.filepath)}" if ctx.filepath else ""))


def discard(info):
    for p in (info.get("usd"), info.get("info_path")):
        if p and os.path.exists(p):
            _safe(os.remove, p)
