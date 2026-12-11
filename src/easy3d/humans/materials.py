"""Materials for a body's slots: the avatar's colour texture on a skin-like surface (hair cards and
eyelashes cut out by the texture's alpha), or the mannequin's look when the texture is missing."""

import os

_cache = {}   # (texture path, alpha) -> Material


def _material(name, texture, alpha):
    from ..materials.material import Material
    mat = Material(name)
    mat.roughness = 0.62
    mat.metallic = 0.0
    tree = mat.node_tree
    bsdf = next(n for n in tree.nodes if n.type.idname == "principled_bsdf")
    img = tree.add_node("image_texture", -400, 200)
    img.values["image"] = texture
    img.values["colorspace"] = "sRGB"
    tree.link(img, 0, bsdf, 0)
    if alpha:
        tree.link(img, 1, bsdf, 4)
    return mat


def look(body, slot):
    """Part look (models.Part fields) for one slot, or None to leave the slot out."""
    from ..core.models import SKIN
    tex = slot.get("texture")
    if tex and os.path.isfile(tex):
        key = (tex, bool(slot.get("alpha")))
        mat = _cache.get(key)
        if mat is None:
            mat = _cache[key] = _material(f"{body.name} {slot['name']}", tex, slot.get("alpha"))
        return dict(SKIN, material=mat)
    if slot.get("alpha"):
        return None   # cards that only make sense cut out by their texture
    if "glass" in slot["name"].lower():   # spectacles come without a texture: dark glass
        from ..core.models import GLASS
        return dict(GLASS)
    return dict(SKIN)
