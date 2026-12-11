"""The Microsoft Rocketbox avatars: 115 rigged, textured humans (adults, professions, children),
MIT licensed (https://github.com/microsoft/Microsoft-Rocketbox).

``fetch(name)`` downloads an avatar's FBX (and by default its colour textures, converted from 12 MB
TGAs to compact WebP) into ``assets/humans/rocketbox/<name>/``; ``load(name)`` turns it into a Body
(humans/body.py) a HUMAN wears with ``props["body"] = "rocketbox:<name>"``. Nothing is downloaded
until asked for.
"""

import os
import threading
import urllib.request

from . import body as B
from ..core import log

RAW = "https://raw.githubusercontent.com/microsoft/Microsoft-Rocketbox/master/Assets/Avatars"
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "humans", "rocketbox"))
LICENSE = "Microsoft Rocketbox avatars, MIT License, (c) Microsoft Corporation"

_ADULTS = ([f"Female_Adult_{i:02d}" for i in range(1, 18)] + ["Female_Party_01", "Female_Party_02"]
           + [f"Male_Adult_{i:02d}" for i in range(1, 22)])
_PROFESSIONS = {
    "Business": ("F4", "M7"), "Chef": ("F1",), "Construction": ("F1", "M8"), "Delivery": ("M1",),
    "Fire": ("F3", "M7"), "Gardener": ("M1",), "Medical": ("F3", "M5"), "Military": ("F2", "M6"),
    "Pilot": ("F2", "M3"), "Police": ("F1", "M7"), "Security": ("F1", "M1"), "Sports": ("F2", "M4"),
    "Wood": ("M1",),
}
_CHILDREN = ["Female_Child_01", "Female_Child_02", "Male_Child_01", "Male_Child_02"]
# everyday words for the professions (search)
KEYWORDS = {"Business": "office suit businessman businesswoman manager", "Chef": "cook kitchen",
            "Construction": "builder worker hard hat", "Delivery": "courier postman",
            "Fire": "firefighter fireman firewoman", "Gardener": "gardening worker",
            "Medical": "doctor nurse paramedic hospital", "Military": "soldier army camouflage",
            "Pilot": "aviator airline captain", "Police": "cop officer swat", "Security": "guard bouncer",
            "Sports": "athlete soccer football player", "Wood": "lumberjack woodcutter worker",
            "Party": "dress evening", "Child": "kid boy girl"}


def _catalog():
    out = [(n, "Adults") for n in _ADULTS]
    for job, groups in _PROFESSIONS.items():
        for g in groups:
            sex = "Female" if g[0] == "F" else "Male"
            out += [(f"{job}_{sex}_{i:02d}", "Professions") for i in range(1, int(g[1:]) + 1)]
    out += [(n, "Children") for n in _CHILDREN]
    return out


CATALOG = _catalog()            # [(name, folder)]
FOLDER = dict(CATALOG)
NAMES = [n for n, _ in CATALOG]


def info(name):
    """{name, folder, sex, age, profession, downloaded, textured}."""
    if name not in FOLDER:
        raise KeyError(f"no Rocketbox avatar {name!r}")
    parts = name.split("_")
    sex = "female" if "Female" in parts else "male"
    age = "child" if "Child" in parts else "adult"
    profession = parts[0] if FOLDER[name] == "Professions" else None
    words = " ".join(KEYWORDS[p] for p in parts if p in KEYWORDS)
    return {"name": name, "folder": FOLDER[name], "sex": sex, "age": age, "profession": profession,
            "keywords": words, "downloaded": find_fbx(name) is not None, "textured": bool(textures(name))}


def search(query="", sex=None, age=None, limit=200):
    words = (query or "").lower().replace("_", " ").split()
    out = []
    for n in NAMES:
        i = info(n)
        hay = f"{n.lower().replace('_', ' ')} {i['keywords']}"
        if words and not all(w in hay for w in words):
            continue
        if sex and i["sex"] != sex.lower() or age and i["age"] != age.lower():
            continue
        out.append(i)
    return out[:limit]


# -- files --------------------------------------------------------------------------------------------
def folder(name):
    return os.path.join(ROOT, name)


def fbx_path(name):
    """Where an avatar's FBX is downloaded to."""
    return os.path.join(folder(name), f"{name}.fbx")


# the Human Editor's base bodies ship with Easy3D (humans/shape.py)
SHIPPED = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "humans", "base"))


def find_fbx(name):
    """The avatar's FBX here (downloaded or shipped), or None."""
    for p in (fbx_path(name), os.path.join(SHIPPED, f"{name}.fbx")):
        if os.path.isfile(p):
            return p
    return None


def textures(name):
    """{material name: WebP path} of the textures fetched for an avatar."""
    d = folder(name)
    if not os.path.isdir(d):
        return {}
    return {f[:-len("_color.webp")]: os.path.join(d, f) for f in os.listdir(d) if f.endswith("_color.webp")}


def _download(url, path, timeout=60):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Easy3D"})
    tmp = path + ".part"
    with urllib.request.urlopen(req, timeout=timeout) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, path)
    return path


def _convert(tga, webp, size=2048, quality=90):
    """TGA -> WebP (keeps alpha); False if Qt cannot read it."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage
    img = QImage(tga)
    if img.isNull():
        return False
    if img.width() > size:
        img = img.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return img.save(webp, "WEBP", quality)


def _listing(name):
    """File names in an avatar's Textures folder (GitHub API; [] when unreachable)."""
    import json
    url = (f"https://api.github.com/repos/microsoft/Microsoft-Rocketbox/contents/Assets/Avatars/"
           f"{FOLDER[name]}/{name}/Textures")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Easy3D", "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return [e["name"] for e in json.loads(r.read().decode("utf-8"))]
    except (OSError, ValueError, KeyError):
        return []


_lock = threading.Lock()


def fetch(name, with_textures=True, facial=False, progress=None):
    """Download an avatar (skipping what is already here). progress(text) is told each step.
    Returns its info()."""
    if name not in FOLDER:
        raise KeyError(f"no Rocketbox avatar {name!r}")
    base = f"{RAW}/{FOLDER[name]}/{name}"
    say = progress or (lambda text: None)
    with _lock:
        if find_fbx(name) is None:
            say(f"{name}: model")
            _download(f"{base}/Export/{name}.fbx", fbx_path(name))
        if facial:
            p = os.path.join(folder(name), f"{name}_facial.fbx")
            if not os.path.isfile(p):
                say(f"{name}: face shapes")
                _download(f"{base}/Export/{name}_facial.fbx", p)
        if with_textures:
            from ..io import fbx
            have = textures(name)
            for mesh in fbx.Scene(find_fbx(name)).meshes.values():
                for mat in mesh.materials:
                    if mat in have:
                        continue
                    say(f"{name}: texture {mat}")
                    tga = os.path.join(folder(name), f"{mat}_color.tga")
                    try:
                        _download(f"{base}/Textures/{mat}_color.tga", tga, timeout=120)
                    except OSError:
                        # variants are named on (sm002_body_color_acu.tga): ask the folder
                        alt = next((f for f in _listing(name) if f.startswith(f"{mat}_color") and f.endswith(".tga")),
                                   None)
                        try:
                            if alt is None:
                                raise OSError("not in the Textures folder")
                            _download(f"{base}/Textures/{alt}", tga, timeout=120)
                        except OSError as e:
                            log.warn(f"Rocketbox {name}: no texture for {mat} ({e})")
                            continue
                    if _convert(tga, tga[:-4] + ".webp"):
                        os.remove(tga)
    _loaded.pop(name, None)
    return info(name)


def preview_path(name):
    return os.path.join(folder(name), "preview.webp")


def preview(name, size=(120, 216)):
    """A portrait picture of the avatar (Rocketbox's own render, cropped), downloaded on first use;
    its path, or None when it cannot be had."""
    p = preview_path(name)
    if os.path.isfile(p):
        return p
    if name not in FOLDER:
        return None
    png = p[:-5] + ".png"
    try:
        _download(f"{RAW}/{FOLDER[name]}/{name}/{name}.png", png, timeout=30)
    except OSError:
        return None
    from PySide6.QtCore import QRect, Qt
    from PySide6.QtGui import QImage
    img = QImage(png)
    if img.isNull():
        return None
    w, h = img.width(), img.height()
    cw = int(h * size[0] / size[1])
    img = img.copy(QRect((w - cw) // 2, 0, cw, h)).scaled(size[0], size[1], Qt.KeepAspectRatio,
                                                         Qt.SmoothTransformation)
    ok = img.save(p, "WEBP", 88)
    os.remove(png)
    return p if ok else None


# -- bodies -------------------------------------------------------------------------------------------
_loaded = {}


def load(name):
    """The avatar as a Body, or None if it is not downloaded."""
    b = _loaded.get(name)
    if b is not None:
        return b
    path = find_fbx(name) if name in FOLDER else None
    if path is None:
        return None
    from ..io import fbx
    b = B.from_fbx(fbx.Scene(path), name, textures(name))
    _loaded[name] = b
    return b


_warned = set()


def _source(key, props):
    if not key.startswith("rocketbox:"):
        return None
    name = key[len("rocketbox:"):]
    try:
        b = load(name)
    except Exception as e:   # a broken download must not break drawing
        b = None
        if name not in _warned:
            log.warn(f"Rocketbox {name}: cannot load ({e})")
    if b is None and name not in _warned:
        _warned.add(name)
        log.info(f"Rocketbox {name} is not downloaded: drawing the mannequin (rocketbox.fetch downloads it)")
    return b


B.register(_source)
