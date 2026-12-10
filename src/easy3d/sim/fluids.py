"""Grid based fluids: liquid, smoke and fire (domain / flow / effector)."""

from .base import Simulation, register


@register
class FluidDomain(Simulation):
    idname = "fluid_domain"
    label = "Fluid Domain"
    category = "Fluids"
    description = "Bounding box the liquid or gas is simulated in (Gas: sim/smoke.py)."
    native_solver = "GasSim"
    settings_schema = [
        ("domain_type", ("Liquid", ["Liquid", "Gas"])),
        ("resolution", 64),             # cells along the longest side
        ("time_scale", 1.0),
        ("use_adaptive_domain", False),
        ("viscosity", 1.0),
        ("cache_type", ("Replay", ["Replay", "Modular", "All"])),
        # Liquid
        ("flip_ratio", 0.95),           # 1 = lively splashes, lower = calmer, thicker-looking
        ("mesh_subdivide", 1),          # surface detail: 2 = twice as fine (slower)
        ("particle_radius", 0.5),       # surface: particle size in cells
        ("mesh_smoothing", 3),          # surface: smoothing passes (0 = raw, bumpy)
        # Gas
        ("vorticity", 0.25),            # small swirls
        ("buoyancy_heat", 1.5),         # hot gas rises
        ("buoyancy_density", 0.0),      # dense smoke sinks
        ("dissipation", 0.0),           # smoke fades (per second)
        ("cooling", 0.8),               # heat lost (per second)
        ("burn_rate", 7.0),             # fuel burnt (per second): higher = shorter flames
        ("flame_smoke", 0.6),           # soot per unit of fuel burnt
        ("closed_walls", False),        # gas stays in the box instead of leaving
        ("emitter_noise", 0.6),         # emitters flicker (0 = smooth, even emission)
        ("smoke_density", 15.0),        # render: how thick the smoke looks
        ("smoke_color", (0.55, 0.55, 0.57)),
        ("flame_strength", 15.0),       # render: flame brightness
        ("flame_color", (1.0, 0.5, 0.15)),
    ]

    def bake(self, scene):
        from . import liquid, smoke
        module = smoke if self.settings.get("domain_type") == "Gas" else liquid
        if not module.available():
            return super().bake(scene)
        module.bake(scene)

    def free_bake(self):
        from . import liquid, smoke
        for module in (smoke, liquid):
            cache = module._caches.get(self.obj)
            if cache is not None:
                cache.invalidate()
        super().free_bake()


@register
class FluidFlow(Simulation):
    idname = "fluid_flow"
    label = "Fluid Flow"
    category = "Fluids"
    description = "Emits or absorbs liquid / smoke / fire."
    settings_schema = [
        ("flow_type", ("Smoke", ["Smoke", "Fire", "Fire + Smoke", "Liquid"])),   # Liquid: sim/liquid.py
        ("flow_behavior", ("Inflow", ["Geometry", "Inflow", "Outflow"])),
        ("smoke_color", (0.7, 0.7, 0.7)),
        ("temperature", 1.0),           # heat it emits (fire: at least the ignition heat)
        ("fuel", 1.0),
        ("density", 1.0),               # smoke it emits
        ("velocity", (0.0, 0.0, 0.0)),  # m/s it pushes the gas at
        ("initial_velocity", False),    # also carry its own (keyframed) motion
    ]


@register
class FluidEffector(Simulation):
    idname = "fluid_effector"
    label = "Fluid Effector"
    category = "Fluids"
    description = "Obstacle or guide for the fluid."
    settings_schema = [("effector_type", ("Collision", ["Collision", "Guide"])), ("surface_thickness", 0.0)]
