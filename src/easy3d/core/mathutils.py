"""Pure-Python vector/matrix math (mirrors cpp/include/easy3d/math.hpp).

Conventions (same as Blender):
    * Z is up, right-handed coordinates.
    * Matrices are row-major and multiply column vectors: p' = M @ p.
    * Euler rotations are in degrees, applied X then Y then Z.

TODO(impl): route heavy operations through the C++ core when HAS_NATIVE.
"""

import math


class Vec3:
    __slots__ = ("x", "y", "z")

    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __add__(self, o):
        return Vec3(self.x + o[0], self.y + o[1], self.z + o[2])

    def __sub__(self, o):
        return Vec3(self.x - o[0], self.y - o[1], self.z - o[2])

    def __mul__(self, s):
        return Vec3(self.x * s, self.y * s, self.z * s)

    __rmul__ = __mul__

    def __neg__(self):
        return Vec3(-self.x, -self.y, -self.z)

    def __iter__(self):
        yield self.x
        yield self.y
        yield self.z

    def __getitem__(self, i):
        return (self.x, self.y, self.z)[i]

    def __setitem__(self, i, value):
        setattr(self, "xyz"[i], float(value))

    def __repr__(self):
        return f"Vec3({self.x:.3f}, {self.y:.3f}, {self.z:.3f})"

    def copy(self):
        return Vec3(self.x, self.y, self.z)

    def dot(self, o):
        return self.x * o[0] + self.y * o[1] + self.z * o[2]

    def cross(self, o):
        return Vec3(
            self.y * o[2] - self.z * o[1],
            self.z * o[0] - self.x * o[2],
            self.x * o[1] - self.y * o[0],
        )

    def length(self):
        return math.sqrt(self.dot(self))

    def length_squared(self):
        return self.dot(self)

    def lerp(self, o, t):
        return Vec3(self.x + (o[0] - self.x) * t, self.y + (o[1] - self.y) * t, self.z + (o[2] - self.z) * t)

    def normalized(self):
        n = self.length()
        return self * (1.0 / n) if n > 1e-12 else Vec3()

    def to_tuple(self):
        return (self.x, self.y, self.z)


class Mat4:
    __slots__ = ("m",)

    def __init__(self, m=None):
        self.m = list(m) if m is not None else [
            1.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0,
            0.0, 0.0, 0.0, 1.0,
        ]

    def __matmul__(self, o):
        a, b = self.m, o.m
        r = [0.0] * 16
        for i in range(4):
            i4 = i * 4
            for j in range(4):
                r[i4 + j] = (a[i4] * b[j] + a[i4 + 1] * b[4 + j]
                             + a[i4 + 2] * b[8 + j] + a[i4 + 3] * b[12 + j])
        return Mat4(r)

    def inverted(self):
        """General 4x4 inverse (Gauss-Jordan); raises ValueError when singular."""
        a = [self.m[r * 4:r * 4 + 4] + [1.0 if r == c else 0.0 for c in range(4)] for r in range(4)]
        for col in range(4):
            piv = max(range(col, 4), key=lambda r: abs(a[r][col]))
            if abs(a[piv][col]) < 1e-15:
                raise ValueError("matrix is not invertible")
            a[col], a[piv] = a[piv], a[col]
            p = a[col][col]
            a[col] = [x / p for x in a[col]]
            for r in range(4):
                if r != col and a[r][col] != 0.0:
                    f = a[r][col]
                    a[r] = [x - f * y for x, y in zip(a[r], a[col])]
        return Mat4([a[r][4 + c] for r in range(4) for c in range(4)])

    def transform(self, v):
        """Transform a point, returning homogeneous (x, y, z, w)."""
        x, y, z = v[0], v[1], v[2]
        m = self.m
        return (
            m[0] * x + m[1] * y + m[2] * z + m[3],
            m[4] * x + m[5] * y + m[6] * z + m[7],
            m[8] * x + m[9] * y + m[10] * z + m[11],
            m[12] * x + m[13] * y + m[14] * z + m[15],
        )

    def transform3(self, v):
        x, y, z, _ = self.transform(v)
        return Vec3(x, y, z)

    def transform_dir(self, v):
        x, y, z = v[0], v[1], v[2]
        m = self.m
        return Vec3(m[0] * x + m[1] * y + m[2] * z,
                    m[4] * x + m[5] * y + m[6] * z,
                    m[8] * x + m[9] * y + m[10] * z)

    def to_list(self):
        return list(self.m)

    # -- constructors -------------------------------------------------------
    @staticmethod
    def translation(v):
        return Mat4([1, 0, 0, v[0], 0, 1, 0, v[1], 0, 0, 1, v[2], 0, 0, 0, 1])

    @staticmethod
    def scale(v):
        return Mat4([v[0], 0, 0, 0, 0, v[1], 0, 0, 0, 0, v[2], 0, 0, 0, 0, 1])

    @staticmethod
    def rotation_euler(rx, ry, rz):
        rx, ry, rz = math.radians(rx), math.radians(ry), math.radians(rz)
        cx, sx = math.cos(rx), math.sin(rx)
        cy, sy = math.cos(ry), math.sin(ry)
        cz, sz = math.cos(rz), math.sin(rz)
        mx = Mat4([1, 0, 0, 0, 0, cx, -sx, 0, 0, sx, cx, 0, 0, 0, 0, 1])
        my = Mat4([cy, 0, sy, 0, 0, 1, 0, 0, -sy, 0, cy, 0, 0, 0, 0, 1])
        mz = Mat4([cz, -sz, 0, 0, sz, cz, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1])
        return mz @ my @ mx

    @staticmethod
    def compose(location, rotation, scale):
        return (Mat4.translation(location)
                @ Mat4.rotation_euler(*rotation)
                @ Mat4.scale(scale))

    @staticmethod
    def perspective(fov_deg, aspect, near, far):
        f = 1.0 / math.tan(math.radians(fov_deg) / 2.0)
        return Mat4([
            f / aspect, 0, 0, 0,
            0, f, 0, 0,
            0, 0, (far + near) / (near - far), 2 * far * near / (near - far),
            0, 0, -1, 0,
        ])

    @staticmethod
    def orthographic(half_w, half_h, near, far):
        return Mat4([
            1 / half_w, 0, 0, 0,
            0, 1 / half_h, 0, 0,
            0, 0, -2 / (far - near), -(far + near) / (far - near),
            0, 0, 0, 1,
        ])

    @staticmethod
    def look_at(eye, target, up):
        f = (Vec3(*target) - eye).normalized()
        s = f.cross(up).normalized()
        u = s.cross(f)
        return Mat4([
            s.x, s.y, s.z, -s.dot(eye),
            u.x, u.y, u.z, -u.dot(eye),
            -f.x, -f.y, -f.z, f.dot(eye),
            0, 0, 0, 1,
        ])
