"""Grid based fluids: liquid, smoke and fire (domain / flow / effector)."""

from .base import Simulation, register


@register
class FluidDomain(Simulation):
    idname = "fluid_domain"
    label = "Fluid Domain"
    category = "Fluids"
    description = "Bounding box the liquid or gas is simulated in."
    native_solver = "FluidSolver"
    settings_schema = [
        ("domain_type", ("Liquid", ["Liquid", "Gas"])),
        ("resolution", 64),
        ("time_scale", 1.0),
        ("use_adaptive_domain", False),
        ("viscosity", 1.0),
        ("cache_type", ("Replay", ["Replay", "Modular", "All"])),
    ]


@register
class FluidFlow(Simulation):
    idname = "fluid_flow"
    label = "Fluid Flow"
    category = "Fluids"
    description = "Emits or absorbs liquid / smoke / fire."
    settings_schema = [
        ("flow_type", ("Smoke", ["Smoke", "Fire", "Fire + Smoke", "Liquid"])),
        ("flow_behavior", ("Inflow", ["Geometry", "Inflow", "Outflow"])),
        ("smoke_color", (0.7, 0.7, 0.7)),
        ("temperature", 1.0),
        ("fuel", 1.0),
        ("initial_velocity", False),
    ]


@register
class FluidEffector(Simulation):
    idname = "fluid_effector"
    label = "Fluid Effector"
    category = "Fluids"
    description = "Obstacle or guide for the fluid."
    settings_schema = [("effector_type", ("Collision", ["Collision", "Guide"])), ("surface_thickness", 0.0)]
