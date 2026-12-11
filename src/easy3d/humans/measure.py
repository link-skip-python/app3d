"""How a body looks, in numbers: radius profiles and tape measurements.

A body's surface is read in cylinder coordinates per region, the same for every body so they can be
compared and morphed into one another (humans/shape.py):

* torso: a vertical axis through the pelvis, from just below the hip joints to the head joint
  (t 0..1), angle 0 at the front (-Y), +90 degrees towards the body's left (+X);
* head: a vertical axis through the head joint, up to the top of the head;
* upper arm, forearm, thigh, shin: along the bone (t 0 at the joint, 1 at the next), angle 0 towards
  the front, +90 outwards (the right side is mirrored onto the left, so both share one profile).

A profile is the mean distance from the axis of the vertices in each (t, angle) bin. ``measurements``
turns profiles into tape measurements (chest, waist, hips... in centimetres); ``build_stats`` measures
every Rocketbox avatar and writes the statistics the Human Editor's data sliders come from
(``assets/humans/rocketbox_shapes.json``).
"""

import json
import math
import os

from ..core import humanoid as H

# region -> (t bins, angle bins, t from, t to)
REGIONS = {"torso": (20, 24, 0.0, 1.0), "head": (12, 16, 0.0, 1.0),
           "upper_arm": (10, 12, -0.1, 1.1), "forearm": (10, 12, -0.1, 1.1),
           "thigh": (10, 12, -0.1, 1.1), "shin": (10, 12, -0.1, 1.1)}
TORSO_BONES = ("pelvis", "spine", "chest", "neck")
STATS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "humans",
                                     "rocketbox_shapes.json"))


def region_of(bone):
    """(region, mirrored) for one of our bones; region None for hands and feet."""
    base, _, side = bone.partition(".")
    if base in TORSO_BONES:
        return "torso", False
    if base in ("upper_arm", "forearm", "thigh", "shin", "head"):
        return base, side == "R"
    return None, False


class Frames:
    """Each region's axis for one body's joints."""

    def __init__(self, head, tail, k=1.0):
        I = H.INDEX
        pel, thigh = head[I["pelvis"]], head[I["thigh.L"]]
        self.cx, self.cy = 0.0, pel[1]
        self.z_lo = thigh[2] - 0.13 * k
        self.z_hi = head[I["head"]][2]
        hh = head[I["head"]]
        top = tail[I["head"]][2]
        self.head_axis = (hh[0], hh[1], hh[2] - 0.15 * (top - hh[2]), top)
        self.limbs = {}
        for base in ("upper_arm", "forearm", "thigh", "shin"):
            for side, m in (("L", False), ("R", True)):
                h, e = head[I[f"{base}.{side}"]], tail[I[f"{base}.{side}"]]
                if m:
                    h, e = (-h[0], h[1], h[2]), (-e[0], e[1], e[2])
                a = _sub(e, h)
                L = _len(a)
                a = _scale(a, 1.0 / L)
                front = (0.0, -1.0, 0.0)
                ref = _norm(_sub(front, _scale(a, _dot(front, a))))
                side_dir = _cross(ref, a)
                self.limbs[(base, m)] = (h, a, L, ref, side_dir)

    def coords(self, region, mirrored, p):
        """(t, angle radians, radius, axis point) of point p in a region's frame (in the mirrored
        frame for the right side: p is mirrored first)."""
        if mirrored:
            p = (-p[0], p[1], p[2])
        if region == "torso":
            dx, dy = p[0] - self.cx, p[1] - self.cy
            t = (p[2] - self.z_lo) / (self.z_hi - self.z_lo)
            return t, math.atan2(dx, -dy), math.hypot(dx, dy), (self.cx, self.cy, p[2])
        if region == "head":
            x, y, z0, z1 = self.head_axis
            dx, dy = p[0] - x, p[1] - y
            return (p[2] - z0) / (z1 - z0), math.atan2(dx, -dy), math.hypot(dx, dy), (x, y, p[2])
        h, a, L, ref, sd = self.limbs[(region, mirrored)]
        d = _sub(p, h)
        s = _dot(d, a)
        axis = _add(h, _scale(a, s))
        r = _sub(p, axis)
        return s / L, math.atan2(_dot(r, sd), _dot(r, ref)), _len(r), axis


def _bin(region, t, ang):
    nt, na, t0, t1 = REGIONS[region]
    ti = int((t - t0) / (t1 - t0) * nt)
    ai = int(((ang / (2 * math.pi)) % 1.0) * na) % na
    return ti, ai


def profiles(body, frames=None):
    """{region: [[mean radius per angle bin] per t bin]} of a body's own vertices (each vertex counts
    for the region of its strongest bone)."""
    frames = frames or Frames(body.head, body.tail, body.height / 1.8)
    sums = {r: [[0.0] * REGIONS[r][1] for _ in range(REGIONS[r][0])] for r in REGIONS}
    counts = {r: [[0] * REGIONS[r][1] for _ in range(REGIONS[r][0])] for r in REGIONS}
    cards = _card_vertices(body)
    for i, v in enumerate(body.verts):
        if i in cards:
            continue
        region, mirrored = region_of(H.BONES[body.owner(i)])
        if region is None:
            continue
        t, ang, r, _ = frames.coords(region, mirrored, v)
        ti, ai = _bin(region, t, ang)
        if 0 <= ti < REGIONS[region][0]:
            sums[region][ti][ai] += r
            counts[region][ti][ai] += 1
    out = {}
    for region in REGIONS:
        grid = [[s / c if c else None for s, c in zip(srow, crow)]
                for srow, crow in zip(sums[region], counts[region])]
        out[region] = _fill(grid)
    return out


def _card_vertices(body):
    """Vertices only cut-out slots use (hair cards, eyelashes): not the body's surface."""
    alpha = {i for i, sl in enumerate(body.slots) if sl.get("alpha")}
    if not alpha:
        return set()
    cards, solid = set(), set()
    for f, sl in zip(body.faces, body.face_slot):
        (cards if sl in alpha else solid).update(f)
    return cards - solid


def _fill(grid):
    """Empty bins take the mean of their filled neighbours (angle wraps), repeatedly."""
    nt, na = len(grid), len(grid[0])
    if all(v is None for row in grid for v in row):
        return [[0.0] * na for _ in range(nt)]
    for _ in range(nt + na):
        empty = [(i, j) for i in range(nt) for j in range(na) if grid[i][j] is None]
        if not empty:
            break
        new = {}
        for i, j in empty:
            near = [grid[i][(j + d) % na] for d in (-1, 1)] + [grid[i + d][j] for d in (-1, 1) if 0 <= i + d < nt]
            near = [v for v in near if v is not None]
            if near:
                new[(i, j)] = sum(near) / len(near)
        for (i, j), v in new.items():
            grid[i][j] = v
    return grid


def sample(grid, region, t, ang):
    """Bilinear value of a profile grid at (t, angle); t clamps to the grid, angle wraps."""
    nt, na, t0, t1 = REGIONS[region]
    ft = (t - t0) / (t1 - t0) * nt - 0.5
    ft = max(0.0, min(nt - 1.0, ft))
    fa = ((ang / (2 * math.pi)) % 1.0) * na - 0.5
    i0 = int(math.floor(ft))
    i1 = min(nt - 1, i0 + 1)
    j0 = int(math.floor(fa))
    u, w = ft - i0, fa - j0
    j0 %= na
    j1 = (j0 + 1) % na
    a = grid[i0][j0] * (1 - w) + grid[i0][j1] * w
    b = grid[i1][j0] * (1 - w) + grid[i1][j1] * w
    return a * (1 - u) + b * u


# -- tape measurements ------------------------------------------------------------------------------------
def _ring(grid, region, t):
    """Circumference (m) of the profile's ring at t: the polygon through the bins' mean radii."""
    na = REGIONS[region][1]
    pts = []
    for j in range(na):
        ang = (j + 0.5) / na * 2 * math.pi
        r = sample(grid, region, t, ang)
        pts.append((r * math.sin(ang), r * math.cos(ang)))
    return sum(math.dist(pts[j], pts[(j + 1) % na]) for j in range(na))


def landmarks(frames, head):
    """Torso t of the hips, waist, chest and neck for a body's joints."""
    I = H.INDEX

    def t(z):
        return (z - frames.z_lo) / (frames.z_hi - frames.z_lo)
    pel, spine, chest, neck = head[I["pelvis"]], head[I["spine"]], head[I["chest"]], head[I["neck"]]
    return {"hips": t(pel[2] - 0.035 * (frames.z_hi - frames.z_lo) / 0.7),
            "waist": t(spine[2] + 0.35 * (chest[2] - spine[2])),
            "chest": t(chest[2] + 0.30 * (neck[2] - chest[2])),
            "neck": t(neck[2] + 0.5 * (head[I["head"]][2] - neck[2]))}


def measurements(body, prof=None, frames=None):
    """Tape measurements in centimetres: height, chest, waist, hips, neck, upper arm, forearm, thigh,
    calf, shoulder width (between the shoulder joints) and leg / arm length."""
    frames = frames or Frames(body.head, body.tail, body.height / 1.8)
    prof = prof or profiles(body, frames)
    lm = landmarks(frames, body.head)
    I = H.INDEX
    torso = prof["torso"]

    def best(f, lo, hi, n=8):
        return f(_ring(torso, "torso", lo + (hi - lo) * k / n) for k in range(n + 1))
    out = {
        "height": body.height * 100,
        "chest": best(max, lm["chest"] - 0.05, lm["chest"] + 0.05) * 100,
        "waist": best(min, lm["waist"] - 0.08, lm["waist"] + 0.08) * 100,
        "hips": best(max, lm["hips"] - 0.08, lm["hips"] + 0.06) * 100,
        "neck": _ring(torso, "torso", lm["neck"]) * 100,
        "upper_arm": max(_ring(prof["upper_arm"], "upper_arm", t / 10) for t in range(2, 7)) * 100,
        "forearm": max(_ring(prof["forearm"], "forearm", t / 10) for t in range(1, 6)) * 100,
        "thigh": max(_ring(prof["thigh"], "thigh", t / 10) for t in range(1, 5)) * 100,
        "calf": max(_ring(prof["shin"], "shin", t / 10) for t in range(1, 6)) * 100,
        "shoulders": math.dist(body.head[I["upper_arm.L"]], body.head[I["upper_arm.R"]]) * 100,
        "leg": (body.head[I["thigh.L"]][2]) * 100,
        "arm": (_len(_sub(body.tail[I["upper_arm.L"]], body.head[I["upper_arm.L"]]))
                + _len(_sub(body.tail[I["forearm.L"]], body.head[I["forearm.L"]]))) * 100,
    }
    return {k: round(v, 1) for k, v in out.items()}


# -- statistics over the avatars ----------------------------------------------------------------------------
def flatten(prof):
    return [v for region in REGIONS for row in prof[region] for v in row]


def unflatten(vec):
    out, k = {}, 0
    for region, (nt, na, _, _) in REGIONS.items():
        out[region] = [vec[k + i * na:k + (i + 1) * na] for i in range(nt)]
        k += nt * na
    return out


def _pca(rows, count):
    """Principal components of rows (lists, already centred) via the Gram matrix's eigenvectors (power
    iteration with deflation). Returns [(stddev, unit component)]."""
    n, d = len(rows), len(rows[0])
    G = [[sum(a * b for a, b in zip(rows[i], rows[j])) for j in range(n)] for i in range(n)]
    out = []
    for _ in range(min(count, n - 1)):
        v = [1.0 / math.sqrt(n) + 0.01 * ((i * 7919) % 13) for i in range(n)]
        lam = 0.0
        for _ in range(300):
            w = [sum(G[i][j] * v[j] for j in range(n)) for i in range(n)]
            norm = math.sqrt(sum(x * x for x in w)) or 1.0
            v2 = [x / norm for x in w]
            done = sum((a - b) ** 2 for a, b in zip(v, v2)) < 1e-18
            v, lam = v2, norm
            if done:
                break
        if lam <= 1e-12:
            break
        comp = [sum(v[i] * rows[i][k] for i in range(n)) for k in range(d)]
        cn = math.sqrt(sum(x * x for x in comp)) or 1.0
        comp = [x / cn for x in comp]
        out.append((math.sqrt(lam / max(n - 1, 1)), comp))
        G = [[G[i][j] - lam * v[i] * v[j] for j in range(n)] for i in range(n)]
    return out


def _describe(comp):
    """Where a component changes the body most: e.g. 'torso front, thigh'."""
    k, weights = 0, {}
    for region, (nt, na, _, _) in REGIONS.items():
        s = sum(abs(x) for x in comp[k:k + nt * na])
        weights[region] = s / (nt * na) ** 0.5
        k += nt * na
    top = sorted(weights, key=lambda r: -weights[r])[:2]
    return ", ".join(r.replace("_", " ") for r in top)


def build_stats(names=None, components=6, progress=None):
    """Measure every downloaded avatar; per group (female / male adults, children): mean and spread of
    every measurement, mean log-profile and its main components (each avatar's coordinates on them).
    Written to STATS and returned."""
    from . import rocketbox
    names = names or [n for n in rocketbox.NAMES if rocketbox.info(n)["downloaded"]]
    avatars, logs = {}, {}
    for n in names:
        b = rocketbox.load(n)
        if b is None:
            continue
        frames = Frames(b.head, b.tail, b.height / 1.8)
        prof = profiles(b, frames)
        group = "child" if b.age == "child" else b.sex
        avatars[n] = {"group": group, "measurements": measurements(b, prof, frames)}
        logs[n] = [math.log(max(v, 0.02)) for v in flatten(prof)]   # 2 cm floor: empty bins stay quiet
        if progress:
            progress(n)
    groups = {}
    for g in ("female", "male", "child"):
        members = [n for n in avatars if avatars[n]["group"] == g]
        if not members:
            continue
        keys = list(avatars[members[0]]["measurements"])
        meas = {}
        for k in keys:
            vals = [avatars[n]["measurements"][k] for n in members]
            mu = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / max(len(vals) - 1, 1))
            meas[k] = {"mean": round(mu, 1), "sd": round(sd, 1), "min": min(vals), "max": max(vals)}
        mean = [sum(logs[n][k] for n in members) / len(members) for k in range(len(logs[members[0]]))]
        rows = [[a - m for a, m in zip(logs[n], mean)] for n in members]
        comps = _pca(rows, components) if len(members) > 2 else []
        for n, row in zip(members, rows):
            avatars[n]["coords"] = [round(sum(a * c for a, c in zip(row, comp)) / sd, 3) if sd > 0 else 0.0
                                    for sd, comp in comps]
        groups[g] = {"members": members, "measurements": meas,
                     "mean_log_profile": [round(x, 5) for x in mean],
                     "components": [{"sd": round(sd, 6), "where": _describe(comp),
                                     "vector": [round(x, 5) for x in comp]} for sd, comp in comps]}
    data = {"source": rocketbox.LICENSE, "regions": {k: list(v) for k, v in REGIONS.items()},
            "groups": groups, "avatars": avatars}
    os.makedirs(os.path.dirname(STATS), exist_ok=True)
    with open(STATS, "w", encoding="utf-8") as f:
        json.dump(data, f, separators=(",", ":"))
    _stats_cache.clear()
    return data


_stats_cache = {}


def stats():
    """The statistics file's contents (None before build_stats has run)."""
    if "data" not in _stats_cache:
        try:
            with open(STATS, encoding="utf-8") as f:
                _stats_cache["data"] = json.load(f)
        except (OSError, ValueError):
            _stats_cache["data"] = None
    return _stats_cache["data"]


# -- small vector helpers ---------------------------------------------------------------------------------
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _len(a):
    return math.sqrt(_dot(a, a))


def _norm(a):
    n = _len(a)
    return _scale(a, 1.0 / n) if n > 1e-12 else (0.0, 0.0, 1.0)
