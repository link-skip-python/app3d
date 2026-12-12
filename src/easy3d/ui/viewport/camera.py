"""Orbit camera for the 3D viewport (Z up, orbits around a target point)."""

import math

from ...core.mathutils import Mat4, Vec3

UP = Vec3(0, 0, 1)

VIEWS = {
    "FRONT": (-90.0, 0.0, "Front"),
    "BACK": (90.0, 0.0, "Back"),
    "RIGHT": (0.0, 0.0, "Right"),
    "LEFT": (180.0, 0.0, "Left"),
    "TOP": (-90.0, 89.9, "Top"),
    "BOTTOM": (-90.0, -89.9, "Bottom"),
}


class OrbitCamera:
    def __init__(self):
        self.target = Vec3(0, 0, 0)
        self.distance = 22.0
        self.yaw = math.radians(-58.0)
        self.pitch = math.radians(27.0)
        self.fov = 50.0
        self.near = 0.05
        self.far = 2000.0
        self.ortho = False
        self.view_name = "User"

    # -- matrices ---------------------------------------------------------------
    def eye(self):
        cp = math.cos(self.pitch)
        return self.target + Vec3(cp * math.cos(self.yaw), cp * math.sin(self.yaw), math.sin(self.pitch)) * self.distance

    def view_matrix(self):
        return Mat4.look_at(self.eye(), self.target, UP)

    def proj_matrix(self, aspect):
        if self.ortho:
            half_h = self.distance * math.tan(math.radians(self.fov) / 2)
            return Mat4.orthographic(half_h * aspect, half_h, -self.far, self.far)
        return Mat4.perspective(self.fov, aspect, self.near, self.far)

    def basis(self):
        """(forward, right, up) unit vectors in world space."""
        f = (self.target - self.eye()).normalized()
        r = f.cross(UP).normalized()
        u = r.cross(f)
        return f, r, u

    def world_per_pixel(self, depth, viewport_h):
        d = self.distance if self.ortho else max(depth, self.near)
        return 2.0 * d * math.tan(math.radians(self.fov) / 2) / max(1, viewport_h)

    # -- navigation ---------------------------------------------------------------
    def orbit(self, dx, dy):
        self.yaw -= dx * 0.008
        self.pitch = max(math.radians(-89.5), min(math.radians(89.5), self.pitch + dy * 0.008))
        self.view_name = "User"

    def pan(self, dx, dy, viewport_h):
        _, r, u = self.basis()
        s = self.world_per_pixel(self.distance, viewport_h)
        self.target = self.target - r * (dx * s) + u * (dy * s)

    def look(self, dx, dy):
        """Turn the view in place (first-person look): the eye stays where it is."""
        eye = self.eye()
        self.orbit(dx, dy)
        self.target = self.target + (eye - self.eye())

    def fly(self, forward, right, up, dist):
        """Move eye and target together: along the view direction, sideways, and world up."""
        f, r, _ = self.basis()
        self.target = self.target + (f * forward + r * right + UP * up) * dist
        self.view_name = "User"

    def zoom(self, factor):
        self.distance = max(0.05, min(5000.0, self.distance * factor))

    def set_view(self, name):
        if name in VIEWS:
            yaw, pitch, label = VIEWS[name]
            self.yaw, self.pitch = math.radians(yaw), math.radians(pitch)
            self.view_name = label

    def frame(self, center, radius):
        self.target = Vec3(*center)
        self.distance = max(radius * 2.8, 1.0)
