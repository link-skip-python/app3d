"""Helpers for marking unimplemented features.

Every placeholder in the code base goes through ``not_implemented`` so it
shows up in the status bar + Info log as "<Feature>: not implemented yet".
Search the project for ``TODO(impl)`` to find every spot to fill in.
"""

import functools

from . import log


def not_implemented(feature: str) -> None:
    log.warn(f"{feature}: not implemented yet")


def stub(feature: str, returns=None):
    """Decorator: replace a function body with a "not implemented" notice.

    @stub("Fluid bake")
    def bake(self): ...   # TODO(impl)
    """

    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            not_implemented(feature)
            return returns

        wrapper.__is_stub__ = True
        return wrapper

    return decorator
