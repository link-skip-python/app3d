"""Real human bodies for HUMAN objects: the Microsoft Rocketbox avatars (rocketbox.py), their
measured shape statistics (measure.py) and the blank parametric body built from them (shape.py).

A body is a skinned mesh on our 17-bone rig (core/humanoid.py), so a HUMAN wearing one walks,
plays motion capture and ragdolls exactly like the built-in mannequin. A HUMAN picks its body with
``props["body"]``: ``"rocketbox:Male_Adult_01"`` (a downloaded avatar) or ``"blank"`` (the
parametric body, shaped by ``props["shape"]``).
"""
