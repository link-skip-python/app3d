"""Particle emitters and hair."""

from .base import Simulation, register


@register
class ParticleEmitter(Simulation):
    idname = "particles"
    label = "Particle System"
    category = "Particles"
    description = "Emit particles from the object's surface or volume."
    settings_schema = [
        ("count", 1000),
        ("frame_start", 1),
        ("frame_end", 200),
        ("lifetime", 50),
        ("emit_from", ("Faces", ["Verts", "Faces", "Volume"])),
        ("normal_velocity", 1.0),
        ("gravity", 1.0),
        ("render_as", ("Halo", ["None", "Halo", "Object", "Collection"])),
    ]


@register
class Hair(Simulation):
    idname = "hair"
    label = "Hair"
    category = "Particles"
    description = "Strands grown from the surface, with dynamics."
    settings_schema = [
        ("strand_count", 1000),
        ("length", 0.2),
        ("segments", 5),
        ("use_dynamics", False),
        ("stiffness", 0.5),
        ("children", ("None", ["None", "Simple", "Interpolated"])),
    ]
