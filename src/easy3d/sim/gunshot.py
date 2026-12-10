"""Gunshot VFX simulation: ballistics, fracture/destruction and muzzle flash.

    Ballistics  -> trajectory + impact events (frame, position, normal, energy): sim/ballistics.py
    Fracture    -> pre-fracture with rigidbody.fracture (sim/fracture.py); rounds wake the pieces
    MuzzleFlash   -> flash petals, a point light, powder sparks and smoke at the muzzle: sim/gunfx.py
    ImpactEffects -> sparks, debris, dust and bullet holes at every hit: sim/gunfx.py
    Sounds      -> shots, impacts (by material) and ricochets in the scene soundtrack: audio/scene_audio.py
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
        ("penetration", True),          # rounds go through what their energy allows (ballistics.MATERIALS)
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


class _GunEffect(Simulation):
    """Effects are evaluated from the gun's rounds as the rigid world steps: baking bakes that world."""
    native_solver = "PhysicsWorld"

    def bake(self, scene):
        from . import rigid
        if rigid.available():
            rigid.world(scene).bake(scene)

    def free_bake(self):
        self.cache.clear()
        self.baked = False


@register
class MuzzleFlash(_GunEffect):
    idname = "muzzle_flash"
    label = "Muzzle Flash / Smoke"
    category = "Gunshot"
    description = "Flash petals and light, burning powder sparks and a smoke puff at the muzzle of a gun."
    settings_schema = [
        ("duration_frames", 2),         # at least this many frames ...
        ("flash_ms", 1.5),              # ... or this long in physics time (slow motion)
        ("flash_intensity", 50.0),      # the light gets 200 W per unit, the petals glow 0.06 per unit
        ("flash_color", (1.0, 0.75, 0.35)),
        ("smoke_amount", 0.5),
        ("spark_count", 30),
    ]


@register
class ImpactEffects(_GunEffect):
    idname = "impact_effects"
    label = "Impact Effects"
    category = "Gunshot"
    description = "Where a gun's rounds hit: sparks (more on ricochets), debris chips, dust puffs, bullet holes."
    settings_schema = [
        ("spark_count", 24),
        ("debris_count", 12),
        ("debris_size", 0.8),           # x calibre
        ("debris_color", (0.42, 0.40, 0.37)),
        ("dust_amount", 0.5),
        ("dust_color", (0.78, 0.74, 0.68)),
        ("dust_density", 250.0),        # per metre at a fresh puff's middle; it thins as it spreads
        ("bullet_holes", True),
    ]
