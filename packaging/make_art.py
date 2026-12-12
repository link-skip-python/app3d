"""Draw Easy3D's icon (packaging/easy3d.ico + easy3d.png) with Pillow: an isometric cube in the
app's orange on a dark rounded tile. Supersampled 4x, so the edges are smooth.

    python packaging/make_art.py
"""

import math
import os

from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
S = 1024          # master size
K = 4             # supersampling


def _lerp(a, b, t):
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))


def draw(size=S):
    n = size * K
    img = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    # tile: dark rounded square with a soft vertical gradient
    grad = Image.new("RGBA", (n, n))
    gd = ImageDraw.Draw(grad)
    top, bottom = (52, 54, 62), (22, 23, 28)
    for y in range(n):
        gd.line([(0, y), (n, y)], fill=_lerp(top, bottom, y / n) + (255,))
    mask = Image.new("L", (n, n), 0)
    r = int(n * 0.22)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, n - 1, n - 1], r, fill=255)
    img.paste(grad, (0, 0), mask)

    # glow behind the cube
    glow = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse([n * 0.18, n * 0.2, n * 0.82, n * 0.84], fill=(224, 120, 42, 120))
    glow = glow.filter(ImageFilter.GaussianBlur(n * 0.08))
    img = Image.alpha_composite(img, Image.composite(glow, Image.new("RGBA", (n, n)), mask))

    # isometric cube
    c = (n / 2, n * 0.53)
    a = n * 0.27                              # edge length on screen
    dx, dy = a * math.cos(math.radians(30)), a * math.sin(math.radians(30))
    top_v = (c[0], c[1] - 2 * dy)
    left_v, right_v = (c[0] - dx, c[1] - dy), (c[0] + dx, c[1] - dy)
    bl, br, bot = (c[0] - dx, c[1] + a - dy), (c[0] + dx, c[1] + a - dy), (c[0], c[1] + a)
    d = ImageDraw.Draw(img)
    faces = [
        ([top_v, right_v, c, left_v], (255, 168, 92)),     # top (light)
        ([left_v, c, bot, bl], (224, 120, 42)),           # left
        ([c, right_v, br, bot], (168, 78, 22)),           # right (shade)
    ]
    for pts, col in faces:
        d.polygon(pts, fill=col + (255,))
    w = max(2, int(n * 0.012))
    edge = (255, 236, 214, 255)
    for p, q in ((top_v, right_v), (right_v, c), (c, left_v), (left_v, top_v), (c, bot),
                 (left_v, bl), (bl, bot), (bot, br), (br, right_v)):
        d.line([p, q], fill=edge, width=w)
    for p in (top_v, right_v, c, left_v, bl, bot, br):
        d.ellipse([p[0] - w, p[1] - w, p[0] + w, p[1] + w], fill=edge)
    return img.resize((size, size), Image.Resampling.LANCZOS)


def main():
    big = draw()
    big.save(os.path.join(HERE, "easy3d.png"))
    big.save(os.path.join(HERE, "easy3d.ico"), sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    print("wrote easy3d.png and easy3d.ico")


if __name__ == "__main__":
    main()
