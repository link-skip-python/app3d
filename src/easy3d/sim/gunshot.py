"""Gunshot VFX simulation: ballistics, fracture/destruction and muzzle flash.

Intended pipeline (all TODO):
    Ballistics  -> trajectory + impact events (frame, position, normal, energy)
    Fracture    -> listens to impact events, shatters the target (Voronoi)
    MuzzleFlash -> spawns flash light + feeds a Fire+Smoke flow for N frames
    Every event can trigger the Sound maker (audio.synth.SfxSynth.from_sim_event)
"""

from .base import Simulation, register


@register
class Ballistics(Simulation):
    idname = "ballistics"
    label = "Ballistics"
    category = "Gunshot"
    description = "Projectile trajectory, drop, penetration and impact events."
    native_solver = "BallisticsSolver"
    settings_schema = [
        ("fire_frame", 10),
        ("muzzle_velocity", 900.0),
        ("projectile_mass_g", 8.0),
        ("caliber_mm", 9.0),
        ("drag_coefficient", 0.3),
        ("use_gravity", True),
        ("penetration", True),
        ("impact_decals", True),
        ("debris_amount", 20),
        ("trigger_sound", True),
    ]


@register
class Fracture(Simulation):
    idname = "fracture"
    label = "Fracture / Destruction"
    category = "Gunshot"
    description = "Shatter the object on impact (Voronoi cells + rigid bodies)."
    settings_schema = [
        ("method", ("Voronoi", ["Voronoi", "Radial (bullet hole)", "Slab", "Splinter"])),
        ("piece_count", 50),
        ("seed", 0),
        ("impact_radius", 0.3),
        ("material", ("Concrete", ["Concrete", "Glass", "Wood", "Metal", "Ceramic"])),
        ("use_rigid_bodies", True),
    ]


@register
class MuzzleFlash(Simulation):
    idname = "muzzle_flash"
    label = "Muzzle Flash / Smoke"
    category = "Gunshot"
    description = "Flash light, fire burst and smoke puff at the barrel."
    settings_schema = [
        ("duration_frames", 2),
        ("flash_intensity", 50.0),
        ("flash_color", (1.0, 0.75, 0.35)),
        ("smoke_amount", 0.5),
        ("spark_count", 30),
    ]
