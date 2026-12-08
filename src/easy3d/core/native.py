"""Bridge to the optional compiled C++ core (``easy3d._core``, see cpp/).

Everything in the Python code base must keep working when the C++ module is
not built: check ``HAS_NATIVE`` and fall back to the pure-Python version.
"""

try:
    from easy3d import _core as core  # type: ignore[attr-defined]

    HAS_NATIVE = True
except ImportError:
    core = None
    HAS_NATIVE = False


def describe() -> str:
    if HAS_NATIVE:
        return f"C++ core loaded (version {getattr(core, '__version__', '?')})"
    return "C++ core not built - running on Python fallbacks (pip install -e . to build it)"
