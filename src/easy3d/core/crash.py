"""Crash logs (decisions #92, #93, #97).

* Unhandled Python exceptions (main thread, other threads, Qt slots) are written to
  `<data_dir>/crashes/<time>_<pid>.txt` with the traceback, versions, GPU and the last log lines.
  The app keeps running; the user sees an error in the status bar.
* Native crashes (C++ / Vulkan / Qt) are caught by `faulthandler`, which dumps every thread's Python
  stack into `native_<pid>.log` as the process dies. The next start turns a non-empty one into a report.
* Reports never contain the user's home folder or account name (replaced by ~ and <user>).
* Upload: dev builds only (running from a git checkout), with the user's own `gh` login, never an
  embedded token, and only after the user agrees in a dialog at the next start. A report becomes a
  GitHub issue in the checkout's own `origin` repository. Sent reports move to `crashes/sent/`.
"""

import datetime as dt
import faulthandler
import glob
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import traceback

from . import log

_native_log = None
_installed = False
_reports_written = []


def folder():
    from .files import data_dir
    path = os.path.join(data_dir(), "crashes")
    os.makedirs(os.path.join(path, "sent"), exist_ok=True)
    return path


def redact(text):
    """Remove the home folder and account name from a report."""
    home = os.path.expanduser("~")
    for variant in {home, home.replace("\\", "/"), home.replace("\\", "\\\\")}:
        if variant and variant != "~":
            text = re.sub(re.escape(variant), "~", text, flags=re.IGNORECASE)
    for name in {os.environ.get("USERNAME"), os.environ.get("USER"), os.path.basename(home)}:
        if name and len(name) > 2:
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", "<user>", text, flags=re.IGNORECASE)
    return text


def _environment():
    from .. import __version__
    lines = [f"Easy3D {__version__}", f"Python {sys.version.split()[0]} ({platform.architecture()[0]})",
             f"OS {platform.platform()}"]
    try:
        from .native import describe
        lines.append(f"Native: {describe()}")
    except Exception:   # noqa: BLE001
        pass
    running = _started_commit or _code_commit()
    if running:
        lines.append(f"Commit {running} (the code this process loaded)")
        now = _code_commit()
        if now and now != running:
            lines.append(f"The checkout has since moved to {now}: restart Easy3D to run it")
    return "\n".join(lines)


_started_commit = None


def _code_commit():
    commit = _git("rev-parse", "--short", "HEAD")
    if commit and _git("status", "--porcelain", "-uno"):
        commit += " (with local changes)"
    return commit


def _recent_log(n=40):
    return "\n".join(f"[{e.level}] {e.message}" for e in log.history[-n:])


def write_report(kind, summary, details):
    """Write a report file. Returns its path."""
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(folder(), f"{stamp}_{os.getpid()}.txt")
    body = (f"# Easy3D {kind}\n\n**{summary}**\n\n## Details\n```\n{details.rstrip()}\n```\n\n"
            f"## Environment\n```\n{_environment()}\n```\n\n## Last log lines\n```\n{_recent_log()}\n```\n")
    with open(path, "w", encoding="utf-8") as f:
        f.write(redact(body))
    _reports_written.append(path)
    return path


def _report_exception(exc_type, exc, tb, where="main thread"):
    if issubclass(exc_type, (KeyboardInterrupt, SystemExit)):
        return
    try:
        details = "".join(traceback.format_exception(exc_type, exc, tb))
        summary = f"{exc_type.__name__}: {str(exc)[:200]} ({where})"
        path = write_report("error", summary, details)
        print(details, file=sys.stderr)
        log.error(f"Internal error: {exc_type.__name__}: {exc}. A report was saved ({os.path.basename(path)})")
    except Exception:   # noqa: BLE001 - the crash handler itself must never raise
        traceback.print_exception(exc_type, exc, tb)


def install():
    """Hook exceptions and native crashes. Call once, early in startup."""
    global _native_log, _installed
    if _installed:
        return
    _installed = True
    global _started_commit
    _started_commit = _code_commit()
    sys.excepthook = lambda t, e, tb: _report_exception(t, e, tb)
    threading.excepthook = lambda a: _report_exception(a.exc_type, a.exc_value, a.exc_traceback,
                                                       f"thread {a.thread.name if a.thread else '?'}")
    try:
        _native_log = open(os.path.join(folder(), f"native_{os.getpid()}.log"), "w", encoding="utf-8")
        faulthandler.enable(file=_native_log, all_threads=True)
    except OSError:
        faulthandler.enable()


def shutdown():
    """Clean exit: the native log of this run is empty and can go."""
    global _native_log
    if _native_log is not None:
        faulthandler.disable()
        name = _native_log.name
        _native_log.close()
        _native_log = None
        try:
            if os.path.getsize(name) == 0:
                os.remove(name)
        except OSError:
            pass


def collect_native_crashes():
    """Turn native logs of dead processes into reports. Returns the new report paths."""
    from .autosave import pid_alive
    out = []
    for p in glob.glob(os.path.join(folder(), "native_*.log")):
        try:
            pid = int(re.findall(r"native_(\d+)\.log$", p)[0])
        except IndexError:
            continue
        if pid_alive(pid):
            continue
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue
        if text.strip():
            first = next((l for l in text.splitlines() if l.strip()), "native crash")
            out.append(write_report("crash (native)", first.strip()[:200], text))
        try:
            os.remove(p)
        except OSError:
            pass
    return out


def pending_reports():
    return sorted(p for p in glob.glob(os.path.join(folder(), "*.txt")) if p not in _reports_written)


# -- upload (dev builds, user's gh login, user approved) -------------------------------------

def _repo_root():
    here = os.path.dirname(os.path.abspath(__file__))
    for _ in range(5):
        if os.path.isdir(os.path.join(here, ".git")):
            return here
        here = os.path.dirname(here)
    return None


def _git(*args):
    root = _repo_root()
    if not root or not shutil.which("git"):
        return None
    try:
        r = subprocess.run(["git", "-C", root, *args], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def upload_target():
    """'owner/repo' when reports can be uploaded (dev checkout + gh installed), else None."""
    if not shutil.which("gh"):
        return None
    url = _git("remote", "get-url", "origin") or ""
    m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", url)
    return m.group(1) if m else None


def upload(path, repo):
    """Create a GitHub issue from a report with the user's gh login. Returns the issue URL."""
    with open(path, encoding="utf-8") as f:
        text = f.read()
    title_line = next((l for l in text.splitlines() if l.startswith("**")), "**Easy3D crash report**")
    title = "Crash report: " + title_line.strip("*")[:120]
    r = subprocess.run(["gh", "issue", "create", "--repo", repo, "--title", title, "--body-file", path],
                       capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "gh failed")
    shutil.move(path, os.path.join(folder(), "sent", os.path.basename(path)))
    return r.stdout.strip().splitlines()[-1] if r.stdout.strip() else ""


def discard(path):
    shutil.move(path, os.path.join(folder(), "sent", "discarded_" + os.path.basename(path)))
