"""Human simulations: ragdoll, muscle/skin, crowds and procedural locomotion."""

from .base import Simulation, register


@register
class Ragdoll(Simulation):
    idname = "ragdoll"
    label = "Ragdoll"
    category = "Human"
    description = "Rigid-body skeleton that falls and reacts to hits."
    native_solver = "RagdollSolver"
    settings_schema = [
        ("body_mass_kg", 75.0),
        ("joint_stiffness", 0.3),
        ("joint_damping", 0.5),
        ("activate_on", ("Impact", ["Start", "Frame", "Impact"])),
        ("activate_frame", 1),
        ("blend_from_animation", True),
    ]


@register
class MuscleSkin(Simulation):
    idname = "muscle"
    label = "Muscle / Skin"
    category = "Human"
    description = "Soft-tissue muscle bulge, jiggle and skin sliding."
    settings_schema = [
        ("muscle_stiffness", 0.6),
        ("jiggle", 0.2),
        ("skin_sliding", 0.5),
        ("fat_layer", 0.3),
        ("collisions", True),
    ]


@register
class Crowd(Simulation):
    idname = "crowd"
    label = "Crowd"
    category = "Human"
    description = "Many agents with goals, avoidance and variation."
    settings_schema = [
        ("agent_count", 100),
        ("spawn_radius", 10.0),
        ("walk_speed", 1.4),
        ("avoidance_radius", 0.6),
        ("behavior", ("Wander", ["Wander", "Go To Goal", "Flee", "Follow Path"])),
        ("seed", 0),
    ]


@register
class Locomotion(Simulation):
    idname = "locomotion"
    label = "Procedural Walk / IK"
    category = "Human"
    description = "Foot placement, balance and walk cycles driven by IK."
    settings_schema = [
        ("gait", ("Walk", ["Walk", "Jog", "Run", "Sneak"])),
        ("stride_length", 0.7),
        ("step_height", 0.12),
        ("foot_ik", True),
        ("terrain_adapt", True),
    ]
