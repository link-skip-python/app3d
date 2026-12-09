"""Simulation systems. Importing this package registers every simulation type."""

from . import base  # noqa: F401
from . import physics, fluids, particles, gunshot, human  # noqa: F401  (registration side effects)
from . import rigid  # noqa: F401  (hooks rigid bodies into frame changes)
from .base import REGISTRY, by_category, add_simulation, remove_simulation  # noqa: F401
