"""Special editions: a build may ship an ``easy3d_edition`` package (a custom tutorial, branding...).

The public app has none; when one is present its ``install(window)`` runs once the main window exists.
A broken edition never stops the app from starting.
"""
from ..core import log


def load(window):
    try:
        import easy3d_edition
    except ImportError:
        return None
    try:
        out = easy3d_edition.install(window)
        log.info(f"Edition: {getattr(easy3d_edition, 'NAME', 'custom')}")
        return out
    except Exception as exc:   # noqa: BLE001  an edition must not break startup
        log.error(f"The edition failed to load: {exc}")
        return None
