"""Gunshot VFX simulation: ballistics, fracture/destruction and muzzle flash.

    Ballistics  -> trajectory + impact events (frame, position, normal, energy): sim/ballistics.py
    Fracture    -> pre-fracture with rigidbody.fracture (sim/fracture.py); rounds wake the pieces
    MuzzleFlash -> TODO: flash light + a Fire+Smoke flow for N frames
    TODO: impact events trigger the Sound maker (audio.synth.SfxSynth.from_sim_event)
"""

from .base import Simulation, register


@register
class Ballistics(Simulation):
    """A gun: rounds fired along its local +X, flown in the rigid body world (sim/ballistics.py)."""
    idname = "ballistics"
    label = "Ballistics"
    category = "Gunshot"
    description = "Fire bullets along the object's +X: drop, drag, ricochets, impacts that push rigid bodies."
    native_solver = "PhysicsWorld"
    settings_schema = [
        ("fire_frame", 10),
        ("rounds", 1),
        ("fire_rate", 600.0),           # rounds per minute (physics time)
        ("muzzle_velocity", 370.0),     # m/s: 9 mm pistol ~370, rifle ~900
        ("projectile_mass_g", 8.0),
        ("caliber_mm", 9.0),
        ("drag_coefficient", 0.3),
        ("use_gravity", True),
        ("spread_deg", 0.0),            # cone for rounds after the first
        ("ricochet_angle", 12.0),       # glances off surfaces met flatter than this (degrees)
        ("impulse_scale", 1.0),         # bullet momentum x this pushes what it hits (cinematic > 1)
    ]

    def bake(self, scene):
        from . import rigid
        if rigid.available():
            rigid.world(scene).bake(scene)

    def free_bake(self):
        from . import rigid
        for w in list(rigid._worlds.values()):
            w.invalidate()
        super().free_bake()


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
