"""Pack a PBR material (separate texture maps) into one small .glb: a 1 x 1 m square that carries the
material, with the maps compressed to KTX2 by gltfpack (tools/assetpack.py).

Used by fetch_polyhaven.py (textures) and fetch_ambientcg.py, so every material in the library has the
same shape: assets/materials/<source>/<id>.glb. Easy3D reads the material off the square; the square
itself only matters as a preview.

maps (paths to image files, all optional except base):
    base       base color (sRGB); RGBA allowed, alpha becomes the cutout/blend mask
    normal     OpenGL-convention normal map (+Y up), which is what glTF expects
    orm        already-packed occlusion (R) / roughness (G) / metalness (B)  - Poly Haven's "arm" map
    ao, roughness, metalness   single-channel maps, packed into an ORM image when orm is not given
    opacity    single-channel mask, merged into base alpha
    emission   emissive color (sRGB)
Displacement/height maps are not part of glTF; the fetchers keep their name in the manifest only.

Compression: color/ORM maps -> KTX2 ETC1S, normal maps -> WebP (EXT_texture_webp). Measured on a Poly Haven
1k material: 2.4 MB of JPGs -> 0.76 MB; UASTC normals (the model default) would be 1.5 MB, and ETC1S
normals get blotchy.
Needs Pillow (pip install -e .[assets]).
"""

import json
import os
import shutil
import struct
import tempfile

import assetpack

ARGS = ["-cc", "-tc", "-tw", "normal", "-tl", "1024", "-kn"]
TAG = "meshopt+ktx2 etc1s+webp normals (gltfpack 1.3: -cc -tc -tw normal -tl 1024 -kn)"

# glTF is Y-up: a square in XZ facing +Y, UV (0,0) at the top-left of the image.
_POS = [-0.5, 0, -0.5, 0.5, 0, -0.5, 0.5, 0, 0.5, -0.5, 0, 0.5]
_NRM = [0, 1, 0] * 4
_TAN = [1, 0, 0, 1] * 4
_UV = [0, 0, 1, 0, 1, 1, 0, 1]
_IDX = [0, 3, 2, 0, 2, 1]


def _gray(path, size=None):
    from PIL import Image
    im = Image.open(path)
    if im.mode in ("I;16", "I;16B", "I", "F"):
        im = im.point(lambda v: v / 256) if im.mode != "F" else im
    im = im.convert("L")
    return im.resize(size, Image.LANCZOS) if size and im.size != size else im


def _pack_orm(maps, folder):
    from PIL import Image
    ref = next(maps[k] for k in ("roughness", "metalness", "ao") if maps.get(k))
    size = Image.open(ref).size
    chans = [_gray(maps[k], size) if maps.get(k) else Image.new("L", size, d)
             for k, d in (("ao", 255), ("roughness", 255), ("metalness", 0))]
    path = os.path.join(folder, "orm.png")
    Image.merge("RGB", chans).save(path)
    return path


def _merge_opacity(base, opacity, folder):
    from PIL import Image
    im = Image.open(base).convert("RGB")
    im.putalpha(_gray(opacity, im.size))
    path = os.path.join(folder, "base.png")
    im.save(path)
    return path


def _has_alpha(path):
    from PIL import Image
    im = Image.open(path)
    if im.mode not in ("RGBA", "LA", "PA") and not (im.mode == "P" and "transparency" in im.info):
        return False
    return im.convert("RGBA").getchannel("A").getextrema()[0] < 250


def build(maps, dst, name="material", alpha=None, double_sided=False):
    """Write the packed material to dst (.glb). Returns its size. alpha: None (auto), "MASK" or "BLEND"."""
    if not maps.get("base"):
        raise ValueError("material needs a base color map")
    work = tempfile.mkdtemp(prefix="matpack_")
    try:
        base = maps["base"]
        if maps.get("opacity"):
            base = _merge_opacity(base, maps["opacity"], work)
        orm = maps.get("orm") or (_pack_orm(maps, work)
                                  if any(maps.get(k) for k in ("roughness", "metalness", "ao")) else None)
        images, textures = [], []

        def tex(path):
            ext = os.path.splitext(path)[1].lower()
            local = f"t{len(images)}{ext}"
            shutil.copyfile(path, os.path.join(work, local))
            images.append({"uri": local})
            textures.append({"source": len(images) - 1, "sampler": 0})
            return {"index": len(textures) - 1}

        mat = {"name": name, "pbrMetallicRoughness": {"baseColorTexture": tex(base)}}
        if orm:
            mat["pbrMetallicRoughness"]["metallicRoughnessTexture"] = tex(orm)
            if maps.get("orm") or maps.get("ao"):
                mat["occlusionTexture"] = {"index": mat["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]}
        else:
            mat["pbrMetallicRoughness"].update(metallicFactor=0.0, roughnessFactor=0.8)
        if maps.get("normal"):
            mat["normalTexture"] = tex(maps["normal"])
        if maps.get("emission"):
            mat["emissiveTexture"] = tex(maps["emission"])
            mat["emissiveFactor"] = [1, 1, 1]
        if alpha is None and (maps.get("opacity") or _has_alpha(base)):
            alpha = "MASK"
        if alpha:
            mat["alphaMode"] = alpha
            double_sided = True
        if double_sided:
            mat["doubleSided"] = True

        blob = (struct.pack("<12f", *_POS) + struct.pack("<12f", *_NRM) + struct.pack("<16f", *_TAN)
                + struct.pack("<8f", *_UV) + struct.pack("<6H", *_IDX))
        views = [(0, 48, 34962), (48, 48, 34962), (96, 64, 34962), (160, 32, 34962), (192, 12, 34963)]
        gltf = {
            "asset": {"version": "2.0", "generator": "Easy3D matpack"},
            "scene": 0, "scenes": [{"nodes": [0]}], "nodes": [{"name": name, "mesh": 0}],
            "meshes": [{"name": name, "primitives": [{
                "attributes": {"POSITION": 0, "NORMAL": 1, "TANGENT": 2, "TEXCOORD_0": 3},
                "indices": 4, "material": 0}]}],
            "materials": [mat], "textures": textures, "images": images,
            "samplers": [{"magFilter": 9729, "minFilter": 9987, "wrapS": 10497, "wrapT": 10497}],
            "buffers": [{"uri": "quad.bin", "byteLength": len(blob)}],
            "bufferViews": [{"buffer": 0, "byteOffset": o, "byteLength": n, "target": t} for o, n, t in views],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": 4, "type": "VEC3",
                 "min": [-0.5, 0, -0.5], "max": [0.5, 0, 0.5]},
                {"bufferView": 1, "componentType": 5126, "count": 4, "type": "VEC3"},
                {"bufferView": 2, "componentType": 5126, "count": 4, "type": "VEC4"},
                {"bufferView": 3, "componentType": 5126, "count": 4, "type": "VEC2"},
                {"bufferView": 4, "componentType": 5123, "count": 6, "type": "SCALAR"},
            ],
        }
        with open(os.path.join(work, "quad.bin"), "wb") as f:
            f.write(blob)
        src = os.path.join(work, "material.gltf")
        with open(src, "w", encoding="utf-8") as f:
            json.dump(gltf, f)
        return assetpack.compress(src, dst, args=ARGS)
    finally:
        shutil.rmtree(work, ignore_errors=True)
