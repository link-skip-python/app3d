"""Rigid body, soft body, cloth and force fields."""

from .base import Simulation, register


@register
class RigidBody(Simulation):
    """Jolt rigid body (sim/rigid.py): the scene's bodies simulate together from the first frame."""
    idname = "rigid_body"
    label = "Rigid Body"
    category = "Physics"
    description = "Solid objects that collide and fall."
    native_solver = "PhysicsWorld"
    settings_schema = [
        ("type", ("Active", ["Active", "Passive"])),
        ("mass", 1.0),
        ("shape", ("Convex Hull", ["Box", "Sphere", "Capsule", "Convex Hull", "Mesh"])),
        ("friction", 0.5),
        ("bounciness", 0.0),
        ("linear_damping", 0.04),
        ("angular_damping", 0.1),
        ("animated", False),            # Passive: follow the object's keyframes (pushes Active bodies)
        ("start_deactivated", False),   # Active: sleep until hit (stacks, walls)
        ("glue_strength", 0.0),         # kPa holding fracture pieces to their neighbours (0 = loose)
    ]

    def bake(self, scene):
        from . import rigid
        if not rigid.available():
            return super().bake(scene)
        rigid.world(scene).bake(scene)

    def free_bake(self):
        from . import rigid
        for w in list(rigid._worlds.values()):
            if self.obj in w.rest:
                w.invalidate()
        super().free_bake()


@register
class SoftBody(Simulation):
    idname = "soft_body"
    label = "Soft Body"
    category = "Physics"
    description = "Jelly-like deformable objects."
    settings_schema = [
        ("mass", 1.0),
        ("stiffness", 0.5),
        ("damping", 0.5),
        ("goal_strength", 0.7),
        ("self_collision", False),
    ]


@register
class Cloth(Simulation):
    idname = "cloth"
    label = "Cloth"
    category = "Physics"
    description = "Fabric simulation with collisions."
    native_solver = "ClothSolver"
    settings_schema = [
        ("quality", 5),
        ("vertex_mass", 0.3),
        ("tension", 15.0),
        ("bending", 0.5),
        ("air_damping", 1.0),
        ("pressure", 0.0),
        ("self_collision", False),
        ("preset", ("Cotton", ["Cotton", "Denim", "Leather", "Rubber", "Silk"])),
    ]


@register
class Collision(Simulation):
    idname = "collision"
    label = "Collision"
    category = "Physics"
    description = "Lets cloth, soft bodies and particles collide with this object."
    settings_schema = [("thickness_outer", 0.02), ("friction", 5.0), ("damping", 0.1)]


@register
class ForceField(Simulation):
    idname = "force_field"
    label = "Force Field"
    category = "Physics"
    description = "Wind, vortex, turbulence and other forces."
    settings_schema = [
        ("type", ("Wind", ["Force", "Wind", "Vortex", "Turbulence", "Drag", "Magnetic"])),
        ("strength", 1.0),
        ("flow", 0.0),
        ("noise", 0.0),
        ("falloff", ("Sphere", ["Sphere", "Tube", "Cone"])),
    ]
