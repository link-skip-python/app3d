"""Keep the app alive during long work on the main thread (bakes, renders, simulating to a frame).

Long loops call ``tick(message, fraction)`` between steps (where stopping leaves things consistent,
e.g. between simulated frames). Work is wrapped in ``task(label)``; tasks nest, and the outermost
one names the job. The UI installs a hook (ui/busy_ui.py) that, about every 50 ms, repaints the
window, and once a task has run for a moment shows a progress window with a Cancel button.
Cancel makes the next ``tick`` raise ``Cancelled`` (a ValueError, so operators report it as a
normal user-facing message).

While a task runs, timers that would change the scene (playback, autosave, render windows, agent
requests) wait: they check ``active()``.

Without a UI (tests, scripts) ``tick`` does nothing but count.
"""

import threading
import time
from contextlib import contextmanager

INTERVAL = 0.05     # seconds between hook calls


class Cancelled(ValueError):
    """The user pressed Cancel during a long job."""


_hook = None        # hook(label, message, fraction, started) on the main thread; may raise Cancelled
_stack = []         # labels of the running tasks, outermost first
_started = 0.0      # when the outermost task began
_last = 0.0
_main = threading.main_thread()
ticks = 0           # how often tick() was called (tests)


def set_hook(fn):
    global _hook
    _hook = fn


def active():
    """True while a long job is running (inside task())."""
    return bool(_stack)


def label():
    return _stack[0] if _stack else ""


@contextmanager
def task(name):
    global _started, _last
    if threading.current_thread() is not _main:
        yield
        return
    if not _stack:
        _started = _last = time.monotonic()
    _stack.append(name)
    try:
        yield
    finally:
        _stack.pop()
        if not _stack and _hook is not None:
            try:
                _hook(None, None, None, None)   # finished: close the progress window
            except Exception:   # noqa: BLE001 - never let the UI hook break the work
                pass


def tick(message=None, fraction=None):
    """Let the UI breathe. Call often from long loops, at points where stopping is safe."""
    global _last, ticks
    ticks += 1
    if _hook is None or not _stack or threading.current_thread() is not _main:
        return
    now = time.monotonic()
    if now - _last < INTERVAL:
        return
    _last = now
    try:
        _hook(_stack[0], message, fraction, _started)
    except Cancelled:
        raise
    except Exception:   # noqa: BLE001 - a UI problem must not break a bake
        pass
