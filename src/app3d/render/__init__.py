"""Render engines. Importing this package registers the built-in engines."""

from . import raster, pathtracer  # noqa: F401  (registration side effects)
from .engine import REGISTRY, get_engine, RenderResult  # noqa: F401
