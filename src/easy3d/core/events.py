"""Tiny publish/subscribe bus so the core never has to import the UI.

Topics used across the app:
    "log"        (LogEntry)             a message was logged
    "scene"      ()                     objects were added/removed/renamed
    "selection"  ()                     selection or active object changed
    "transform"  ()                     an object's location/rotation/scale changed
    "mode"       (mode_id)              interaction mode changed
    "tool"       (tool_id)              active tool changed
    "shading"    (shading_id)           viewport shading changed
    "frame"      (frame)                current frame changed
    "material"   ()                     materials changed
    "simulation" ()                     simulations added/removed/baked
    "redraw"     ()                     something visual changed, repaint editors
"""

from collections import defaultdict
import traceback

_subscribers = defaultdict(list)


def subscribe(topic, fn):
    _subscribers[topic].append(fn)
    return fn


def unsubscribe(topic, fn):
    if fn in _subscribers.get(topic, ()):
        _subscribers[topic].remove(fn)


def emit(topic, *args):
    for fn in list(_subscribers.get(topic, ())):
        try:
            fn(*args)
        except Exception:  # a broken listener must never take the app down
            traceback.print_exc()
