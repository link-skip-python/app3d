"""Motion capture: ASF/AMC clips retargeted onto the parametric human (core/humanoid.py).

Clips come from the CMU motion capture library in ``assets/mocap`` (``manifest.jsonl``: id such as
``02_01``, a description, the zip holding the .asf skeleton and .amc motion) or from any
``.amc`` file with its ``.asf`` beside it (or given as ``skeleton``).

Retargeting works on directions, so it fits any height and build: for each of our bones the
capture bone that matches it (thigh <- femur, forearm <- radius, ...) gives a world rotation per
frame; our bone takes that rotation after the smallest turn that lines up its rest direction with
the capture bone's rest direction (the capture's T-pose against our arms-down pose). The root's
path is scaled by leg length, starts at the object's origin facing -Y, and is lowered so the
feet meet the ground. Clips are resampled to 30 fps once and cached per (clip, rig).

A human plays a clip through props: ``mocap`` (clip id or .amc path), ``mocap_start`` (scene
frame of the clip's first frame, default 1), ``mocap_speed`` (default 1), ``mocap_loop`` (repeat,
carrying the root forward), ``mocap_root_motion`` (move with the clip; False plays in place) and
``mocap_weight`` (0..1, keyable: fades between the clip and the keyed pose).
"""

import json
import math
import os
import zipfile

from . import humanoid as H

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "mocap"))
OUT_FPS = 30.0
# our bone -> capture bone giving its rotation (CMU / VICON names)
SOURCE = {"pelvis": "root", "spine": "lowerback", "chest": "thorax", "neck": "lowerneck", "head": "head"}
for _s, _c in (("L", "l"), ("R", "r")):
    SOURCE.update({f"upper_arm.{_s}": f"{_c}humerus", f"forearm.{_s}": f"{_c}radius", f"hand.{_s}": f"{_c}hand",
                   f"thigh.{_s}": f"{_c}femur", f"shin.{_s}": f"{_c}tibia", f"foot.{_s}": f"{_c}foot"})
# capture (Y up, facing +Z) -> ours (Z up, facing -Y): (x, y, z) -> (x, -z, y)
_P = ((1.0, 0.0, 0.0), (0.0, 0.0, -1.0), (0.0, 1.0, 0.0))
_PT = H.transpose(_P)


# -- the library -------------------------------------------------------------------------------------
_manifest = None


def manifest():
    """Clips in the bundled library (empty when assets/mocap is not there)."""
    global _manifest
    if _manifest is None:
        _manifest = []
        path = os.path.join(ROOT, "manifest.jsonl")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        try:
                            _manifest.append(json.loads(line))
                        except ValueError:
                            pass
    return _manifest


def search(query="", limit=20):
    """Library clips whose id, name or subject description contains every word of `query`."""
    words = [w for w in str(query or "").lower().split() if w]
    out = []
    for e in manifest():
        text = " ".join(str(e.get(k, "")) for k in ("id", "name", "subject_description")).lower()
        if all(w in text for w in words) and os.path.exists(os.path.join(ROOT, e.get("file", ""))):
            out.append({"id": e["id"], "name": e.get("name", ""), "subject": e.get("subject_description", ""),
                        "fps": e.get("fps", 120)})
            if len(out) >= limit:
                break
    return out


def _entry(clip):
    for e in manifest():
        if e.get("id") == clip:
            return e
    return None


def read_clip(clip, skeleton=None):
    """(asf text, amc text, fps) of a library id or an .amc path."""
    e = _entry(clip)
    if e is not None:
        path = os.path.join(ROOT, e["file"])
        if not os.path.exists(path):
            raise ValueError(f"Mocap clip {clip}: {e['file']} is not downloaded (tools/fetch_mocap.py)")
        with zipfile.ZipFile(path) as z:
            return (z.read(e["skeleton"]).decode("latin-1"), z.read(e["member"]).decode("latin-1"),
                    float(e.get("fps", 120)))
    path = str(clip)
    if not path.lower().endswith(".amc") or not os.path.exists(path):
        raise ValueError(f"Unknown mocap clip {clip!r}: a library id (human.mocap_search) or an .amc file")
    if skeleton is None:
        folder = os.path.dirname(path)
        stem = os.path.basename(path).split("_")[0].split(".")[0]
        for cand in (os.path.splitext(path)[0] + ".asf", os.path.join(folder, stem + ".asf")):
            if os.path.exists(cand):
                skeleton = cand
                break
        else:
            asfs = [f for f in os.listdir(folder) if f.lower().endswith(".asf")]
            if len(asfs) != 1:
                raise ValueError(f"{path}: give the .asf skeleton")
            skeleton = os.path.join(folder, asfs[0])
    with open(skeleton, encoding="latin-1") as f:
        asf = f.read()
    with open(path, encoding="latin-1") as f:
        amc = f.read()
    return asf, amc, 120.0


# -- ASF / AMC ---------------------------------------------------------------------------------------
class Skeleton:
    """An ASF skeleton: per bone its global rest direction, length, axis frame C and dofs."""

    def __init__(self, text):
        self.bones = {}         # name -> dict(direction, length, C, dof)
        self.children = {"root": []}
        self.parent = {}
        self.root_order = ["TX", "TY", "TZ", "RX", "RY", "RZ"]
        self.root_C = H.IDENTITY
        section, cur = None, None
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith(":"):
                section = line.split()[0][1:].lower()
                continue
            tok = line.split()
            if section == "root":
                if tok[0] == "order":
                    self.root_order = [t.upper() for t in tok[1:]]
                elif tok[0] == "orientation":
                    self.root_C = H.euler_matrix(*(float(v) for v in tok[1:4]))
            elif section == "bonedata":
                if tok[0] == "begin":
                    cur = {"direction": (0.0, 1.0, 0.0), "length": 0.0, "C": H.IDENTITY, "dof": []}
                elif tok[0] == "end" and cur is not None:
                    self.bones[cur["name"]] = cur
                    cur = None
                elif cur is not None:
                    if tok[0] == "name":
                        cur["name"] = tok[1]
                    elif tok[0] == "direction":
                        cur["direction"] = tuple(float(v) for v in tok[1:4])
                    elif tok[0] == "length":
                        cur["length"] = float(tok[1])
                    elif tok[0] == "axis":
                        cur["C"] = H.euler_matrix(*(float(v) for v in tok[1:4]))
                    elif tok[0] == "dof":
                        cur["dof"] = [t.lower() for t in tok[1:]]
            elif section == "hierarchy":
                if tok[0] in ("begin", "end"):
                    continue
                self.children.setdefault(tok[0], []).extend(tok[1:])
                for c in tok[1:]:
                    self.parent[c] = tok[0]
        self.order = []
        stack = ["root"]
        while stack:
            b = stack.pop()
            if b != "root":
                self.order.append(b)
            stack.extend(reversed(self.children.get(b, [])))

    def leg_length(self):
        return sum(self.bones[b]["length"] for b in ("lfemur", "ltibia") if b in self.bones)


def parse_amc(text):
    """Frames of an AMC file: [{bone: [values]}] in file order."""
    frames, cur = [], None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith(":"):
            continue
        tok = line.split()
        if len(tok) == 1 and tok[0].isdigit():
            cur = {}
            frames.append(cur)
        elif cur is not None:
            try:
                cur[tok[0]] = [float(v) for v in tok[1:]]
            except ValueError:
                pass
    return frames


def _rot(values, dof):
    """Rotation of a bone's dof values (rx / ry / rz in degrees, any subset) as Rz Ry Rx."""
    a = {"rx": 0.0, "ry": 0.0, "rz": 0.0}
    for name, v in zip(dof, values):
        if name in a:
            a[name] = v
    return H.euler_matrix(a["rx"], a["ry"], a["rz"])


def _globals(sk, frame):
    """Root position and global rotation per capture bone for one AMC frame (capture axes)."""
    vals = frame.get("root", [0.0] * 6)
    named = dict(zip(sk.root_order, vals))
    pos = (named.get("TX", 0.0), named.get("TY", 0.0), named.get("TZ", 0.0))
    R = H.euler_matrix(named.get("RX", 0.0), named.get("RY", 0.0), named.get("RZ", 0.0))
    M = {"root": H.mmul(H.mmul(sk.root_C, R), H.transpose(sk.root_C))}
    for b in sk.order:
        bone = sk.bones.get(b)
        parent = M.get(sk.parent.get(b, "root"), H.IDENTITY)
        if bone is None:
            M[b] = parent
            continue
        C = bone["C"]
        local = _rot(frame.get(b, []), bone["dof"]) if bone["dof"] else H.IDENTITY
        M[b] = H.mmul(parent, H.mmul(H.mmul(C, local), H.transpose(C)))
    return pos, M


class Clip:
    def __init__(self, fps, quats, roots):
        self.fps = fps
        self.quats = quats   # per frame: local rotation quaternion per our bone
        self.roots = roots   # per frame: root offset (object space)

    @property
    def frames(self):
        return len(self.quats)

    @property
    def duration(self):
        return (len(self.quats) - 1) / self.fps


def retarget(asf, amc, src_fps, r):
    """A Clip for rig `r` (see the module docstring)."""
    sk = Skeleton(asf)
    frames = parse_amc(amc)
    if not frames:
        raise ValueError("The motion file has no frames")
    step = max(1, int(round(src_fps / OUT_FPS)))
    fps = src_fps / step
    frames = frames[::step]
    # rest alignment per bone: our rest direction onto the capture bone's
    A = []
    for b, name in enumerate(H.BONES):
        src = sk.bones.get(SOURCE.get(name, ""))
        if src is None or name == "pelvis":
            A.append(H.IDENTITY)
        else:
            A.append(H.align(r.direction(b), H.mvec(_P, src["direction"])))
    scale = r.leg_length() / max(sk.leg_length(), 1e-9)
    pelvis = r.head[H.INDEX["pelvis"]]
    globals_, roots = [], []
    for fr in frames:
        pos, M = _globals(sk, fr)
        G = []
        for b, name in enumerate(H.BONES):
            src = SOURCE.get(name)
            m = M.get(src)
            if m is None:   # no such capture bone: ride with the parent
                G.append(G[H.PARENT[b]] if H.PARENT[b] >= 0 else H.IDENTITY)
                continue
            G.append(H.mmul(H.mmul(H.mmul(_P, m), _PT), A[b]))
        globals_.append(G)
        p = H.mvec(_P, pos)
        roots.append((p[0] * scale - pelvis[0], p[1] * scale - pelvis[1], p[2] * scale - pelvis[2]))
    # start at the origin facing -Y
    f = H.mvec(globals_[0][H.INDEX["pelvis"]], (0.0, -1.0, 0.0))
    yaw = math.atan2(f[1], f[0]) - math.atan2(-1.0, 0.0) if abs(f[0]) + abs(f[1]) > 1e-6 else 0.0
    Rz = H.euler_matrix(0.0, 0.0, -math.degrees(yaw))
    x0, y0 = roots[0][0], roots[0][1]
    quats, out_roots = [], []
    for G, root in zip(globals_, roots):
        G = list(G)
        G = [H.mmul(Rz, g) for g in G]   # turning the whole body: every global turns with the root
        local = H.to_locals(G)
        quats.append([H.matrix_quat(m) for m in local])
        d = H.mvec(Rz, (root[0] - x0, root[1] - y0, 0.0))
        out_roots.append((d[0], d[1], root[2]))
    # feet on the ground: lower (or raise) the path so the feet's usual lowest point meets the floor
    lows = []
    fl, fr_ = H.INDEX["foot.L"], H.INDEX["foot.R"]
    rest_low = min(r.tail[fl][2], r.head[fl][2] - 0.065 * r.k)
    for q, root in zip(quats, out_roots):
        R, t = H.forward(r, [H.quat_matrix(x) for x in q], root)
        low = min(min(H.mvec(R[i], r.tail[i])[2] + t[i][2], H.mvec(R[i], r.head[i])[2] + t[i][2] - 0.065 * r.k)
                  for i in (fl, fr_))
        lows.append(low - rest_low)
    lows.sort()
    dz = lows[len(lows) // 10]
    out_roots = [(x, y, z - dz) for x, y, z in out_roots]
    return Clip(fps, quats, out_roots)


_clips = {}


def clip_for(clip, r, skeleton=None):
    key = (str(clip), str(skeleton), id(r))
    c = _clips.get(key)
    if c is None:
        if len(_clips) > 64:
            _clips.clear()
        asf, amc, fps = read_clip(clip, skeleton)
        c = _clips[key] = retarget(asf, amc, fps, r)
    return c


def sample(obj, r, frame):
    """(local quaternion per bone, root offset) of the object's clip at a scene frame, or None."""
    p = obj.props
    try:
        clip = clip_for(p["mocap"], r, p.get("mocap_skeleton"))
    except (ValueError, OSError, KeyError, zipfile.BadZipFile):
        return None
    fps = float(getattr(obj, "_fps", 24) or 24)
    start = float(p.get("mocap_start", 1))
    f = start if frame is None else float(frame)
    u = (f - start) / fps * float(p.get("mocap_speed", 1.0)) * clip.fps
    n = clip.frames
    carry = (0.0, 0.0)
    if n < 2:
        u = 0.0
    elif p.get("mocap_loop"):
        span = n - 1
        cycles = math.floor(u / span)
        u -= cycles * span
        a, b = clip.roots[0], clip.roots[-1]
        carry = ((b[0] - a[0]) * cycles, (b[1] - a[1]) * cycles)
    else:
        u = min(max(u, 0.0), n - 1)
    i = min(int(math.floor(u)), max(n - 2, 0))
    a = u - i if n > 1 else 0.0
    j = min(i + 1, n - 1)
    quats = [H.slerp(qa, qb, a) for qa, qb in zip(clip.quats[i], clip.quats[j])]
    ra, rb = clip.roots[i], clip.roots[j]
    root = tuple(x + (y - x) * a for x, y in zip(ra, rb))
    root = (root[0] + carry[0], root[1] + carry[1], root[2])
    if not p.get("mocap_root_motion", True):
        root = (0.0, 0.0, root[2])
    return quats, root
