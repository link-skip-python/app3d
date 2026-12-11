"""The built-in preset library: operator recipes written as data, in families (materials, lighting
rigs, skies, camera moves, motions, modifiers, physics set-ups, effects, people, sounds, render
settings, scenes). Each is the same shape as a preset JSON file, plus ``needs``:

* ``"object"``: works on the active object (a material, a modifier, a motion),
* ``"camera"``: works on the scene camera,
* ``"hdri:<id>"``: uses an environment from the bundled HDRI library (not in every install),
* ``"native"``: uses an operator that needs the compiled core.
"""

from __future__ import annotations

import math


NATIVE_OPS = ("object.boolean", "rigidbody.fracture")   # need the compiled core (easy3d._core)


def _p(pid, name, category, description, steps, tags=(), needs=()):
    needs = list(needs) + (["native"] if any(s["op"] in NATIVE_OPS for s in steps) else [])
    return {"id": pid, "name": name, "category": category, "description": description, "tags": list(tags),
            "steps": steps, "needs": needs}


def _op(op, **args):
    return {"op": op, "args": args}


def _slug(*parts):
    return "_".join(str(p).lower().replace(" ", "_").replace("-", "_").replace("(", "").replace(")", "")
                    .replace("/", "_").replace("'", "") for p in parts)


# -- materials --------------------------------------------------------------------------------------
def _surface(name, desc, tags, **surface):
    color = surface.get("base_color", [0.8, 0.8, 0.8])
    return _p(_slug("mat", name), name, "Materials", desc + " Applied to the active object.",
              [_op("material.new", name=name, base_color=color), _op("material.set_surface", **surface)],
              ("material", *tags), ("object",))


def _materials():
    out = []
    metals = [("Gold", [1.0, 0.77, 0.34], 0.22), ("Polished Gold", [1.0, 0.78, 0.36], 0.06),
              ("Rose Gold", [0.96, 0.64, 0.54], 0.2), ("Silver", [0.97, 0.96, 0.92], 0.15),
              ("Platinum", [0.9, 0.88, 0.84], 0.12), ("Copper", [0.96, 0.64, 0.54], 0.25),
              ("Brass", [0.91, 0.78, 0.42], 0.3), ("Bronze", [0.8, 0.5, 0.25], 0.35),
              ("Steel", [0.56, 0.57, 0.58], 0.3), ("Brushed Steel", [0.6, 0.6, 0.62], 0.45),
              ("Chrome", [0.95, 0.95, 0.96], 0.02), ("Aluminium", [0.91, 0.92, 0.92], 0.28),
              ("Iron", [0.53, 0.51, 0.5], 0.5), ("Titanium", [0.62, 0.58, 0.54], 0.32),
              ("Gunmetal", [0.25, 0.26, 0.28], 0.35), ("Nickel", [0.66, 0.61, 0.53], 0.2),
              ("Anodised Blue", [0.15, 0.3, 0.75], 0.3), ("Anodised Red", [0.7, 0.08, 0.08], 0.3)]
    for name, col, rough in metals:
        out.append(_surface(name, f"{name}: a metal ({'mirror-like' if rough < 0.1 else 'satin'}).", ("metal",),
                            base_color=col, metallic=1.0, roughness=rough))
    colors = [("Red", [0.8, 0.05, 0.04]), ("Orange", [0.9, 0.35, 0.03]), ("Yellow", [0.95, 0.75, 0.05]),
              ("Green", [0.1, 0.6, 0.12]), ("Teal", [0.03, 0.5, 0.5]), ("Blue", [0.04, 0.18, 0.75]),
              ("Purple", [0.4, 0.08, 0.65]), ("Pink", [0.95, 0.35, 0.55]), ("White", [0.9, 0.9, 0.9]),
              ("Black", [0.02, 0.02, 0.02])]
    for name, col in colors:
        out.append(_surface(f"Glossy {name} Plastic", f"Shiny {name.lower()} plastic.", ("plastic", name.lower()),
                            base_color=col, metallic=0.0, roughness=0.12))
    for name, col in colors[:6] + colors[8:]:
        out.append(_surface(f"Matte {name}", f"Flat {name.lower()} paint, no shine.", ("paint", name.lower()),
                            base_color=col, metallic=0.0, roughness=0.85))
    glass = [("Clear Glass", [1, 1, 1], 0.0, 1.5), ("Frosted Glass", [0.95, 0.97, 1.0], 0.35, 1.5),
             ("Green Bottle Glass", [0.35, 0.75, 0.4], 0.02, 1.52), ("Blue Glass", [0.4, 0.6, 1.0], 0.0, 1.5),
             ("Amber Glass", [1.0, 0.6, 0.2], 0.02, 1.52), ("Water", [0.9, 0.97, 1.0], 0.0, 1.33),
             ("Ice", [0.85, 0.95, 1.0], 0.12, 1.31), ("Diamond", [1, 1, 1], 0.0, 2.42),
             ("Crystal", [0.97, 0.97, 1.0], 0.0, 1.6), ("Smoky Quartz", [0.55, 0.45, 0.4], 0.03, 1.54)]
    for name, col, rough, ior in glass:
        out.append(_surface(name, f"{name}: see-through, refracts light (IOR {ior}).", ("glass", "transparent"),
                            base_color=col, metallic=0.0, roughness=rough, transmission=1.0, ior=ior))
    sss = [("Skin Light", [0.85, 0.64, 0.53], [1.0, 0.2, 0.1]), ("Skin Medium", [0.65, 0.43, 0.3], [1.0, 0.25, 0.1]),
           ("Skin Dark", [0.35, 0.2, 0.13], [0.9, 0.25, 0.1]), ("Candle Wax", [0.95, 0.9, 0.75], [1.0, 0.8, 0.5]),
           ("Jade", [0.3, 0.7, 0.4], [0.3, 1.0, 0.5]), ("Marble", [0.92, 0.92, 0.9], [1.0, 1.0, 1.0]),
           ("Milk", [0.95, 0.95, 0.92], [1.0, 0.9, 0.7]), ("Soap", [0.8, 0.9, 1.0], [0.8, 0.9, 1.0])]
    for name, col, radius in sss:
        out.append(_surface(name, f"{name}: light glows through it (subsurface scattering).", ("subsurface",),
                            base_color=col, roughness=0.35, subsurface_weight=1.0, subsurface_radius=radius,
                            subsurface_scale=0.05))
    paints = [("Car Paint Red", [0.6, 0.02, 0.02]), ("Car Paint Blue", [0.02, 0.1, 0.5]),
              ("Car Paint Black", [0.01, 0.01, 0.01]), ("Car Paint White", [0.85, 0.85, 0.85]),
              ("Car Paint Silver", [0.6, 0.6, 0.62])]
    for name, col in paints:
        out.append(_surface(name, f"{name}: metallic flake under a clear coat.", ("car", "coat"),
                            base_color=col, metallic=0.6, roughness=0.35, coat_weight=1.0, coat_roughness=0.03))
    for name, col, rough in [("Ceramic", [0.92, 0.92, 0.9], 0.15), ("Porcelain", [0.95, 0.95, 0.97], 0.08),
                             ("Enamel Green", [0.1, 0.45, 0.25], 0.1)]:
        out.append(_surface(name, f"{name}: glazed, with a thin shiny coat.", ("ceramic", "coat"),
                            base_color=col, roughness=rough, coat_weight=0.8, coat_roughness=0.05))
    glows = [("Neon Pink", [1.0, 0.1, 0.6]), ("Neon Blue", [0.1, 0.4, 1.0]), ("Neon Green", [0.2, 1.0, 0.3]),
             ("Warm Glow", [1.0, 0.6, 0.25]), ("Screen White", [0.9, 0.95, 1.0]), ("Lava", [1.0, 0.25, 0.02])]
    for name, col in glows:
        out.append(_surface(name, f"{name}: gives off light.", ("emission", "glow", "light"),
                            base_color=[c * 0.2 for c in col], roughness=0.5, emission=col, emission_strength=8.0))
    rough_mats = [("Rubber", [0.03, 0.03, 0.03], 0.75), ("Clay", [0.7, 0.42, 0.3], 0.9),
                  ("Chalk", [0.95, 0.95, 0.92], 1.0), ("Concrete Grey", [0.5, 0.5, 0.48], 0.95),
                  ("Plaster", [0.88, 0.86, 0.82], 0.9), ("Cloth", [0.4, 0.35, 0.3], 1.0),
                  ("Velvet Red", [0.35, 0.02, 0.05], 1.0), ("Sand", [0.76, 0.65, 0.45], 1.0),
                  ("Asphalt", [0.08, 0.08, 0.08], 0.9), ("Paper", [0.93, 0.92, 0.88], 0.8)]
    for name, col, rough in rough_mats:
        out.append(_surface(name, f"{name}: rough, no shine.", ("rough",), base_color=col, roughness=rough))
    vols = [("Fog", 0.15, [0.9, 0.92, 0.95]), ("Thick Smoke", 2.0, [0.3, 0.3, 0.3]),
            ("Cloud", 6.0, [1.0, 1.0, 1.0]), ("Murky Water", 0.8, [0.3, 0.45, 0.35])]
    for name, density, col in vols:
        out.append(_p(_slug("mat", name), name, "Materials",
                      f"{name}: the active object becomes a volume of it (render in the path tracer).",
                      [_op("material.new", name=name, base_color=col),
                       _op("material.set_volume", density=density, color=col, surface=False)],
                      ("material", "volume"), ("object",)))
    return out


# -- lighting ---------------------------------------------------------------------------------------
def _light(kind, name, loc, aim=(0, 0, 0.8), **settings):
    return [_op("object.add", kind=kind, name=name, location=list(loc)),
            _op("light.set", object=name, **settings),
            _op("camera.track_to", object=name, target="$aim")] if aim is not None else [
        _op("object.add", kind=kind, name=name, location=list(loc)), _op("light.set", object=name, **settings)]


def _rig(pid, name, desc, lights, world=None, tags=()):
    steps = [_op("object.add", kind="EMPTY", name=f"{name} Target", location=[0, 0, 0.8])]
    for spec in lights:
        steps += _light(*spec[:3], **spec[3])
    if world:
        steps.append(_op("world.set", **world))
    # every light aims at the rig's target
    for s in steps:
        if s["op"] == "camera.track_to":
            s["args"]["target"] = f"{name} Target"
    return _p(_slug("light", pid), name, "Lighting", desc, steps, ("lighting", *tags))


def _lighting():
    W = [1.0, 1.0, 1.0]
    warm, cool = [1.0, 0.78, 0.55], [0.6, 0.75, 1.0]
    return [
        _rig("three_point", "Three-Point Lighting", "Key, fill and rim lights: the classic studio set-up.",
             [("LIGHT_AREA", "Key Light", (3, -3, 3.5), dict(power=900, size=1.5, color=W)),
              ("LIGHT_AREA", "Fill Light", (-4, -2, 2), dict(power=300, size=2.5, color=cool)),
              ("LIGHT_SPOT", "Rim Light", (0, 4, 3.5), dict(power=1200, spot_size=40, color=W))],
             {"color": [0.02, 0.02, 0.025], "strength": 1.0}, ("studio", "portrait")),
        _rig("two_point", "Two-Point Lighting", "A key light and a soft fill: simple and flattering.",
             [("LIGHT_AREA", "Key Light", (3, -3, 3), dict(power=1000, size=2.0)),
              ("LIGHT_AREA", "Fill Light", (-3, -3, 1.5), dict(power=250, size=3.0))], tags=("studio",)),
        _rig("rembrandt", "Rembrandt Lighting", "One high key light at 45°: a triangle of light on the far cheek.",
             [("LIGHT_AREA", "Key Light", (2.5, -2.5, 3.5), dict(power=1100, size=1.0, color=warm)),
              ("LIGHT_AREA", "Bounce", (-3, -1, 1), dict(power=80, size=3.0))],
             {"color": [0.0, 0.0, 0.0], "strength": 0.0}, ("portrait", "dramatic")),
        _rig("butterfly", "Butterfly Lighting", "A key light high in front: glamour portraits.",
             [("LIGHT_AREA", "Key Light", (0, -3, 4), dict(power=1000, size=1.5)),
              ("LIGHT_AREA", "Under Fill", (0, -2.5, 0.2), dict(power=200, size=2.0))], tags=("portrait",)),
        _rig("split", "Split Lighting", "Light from one side only: half in shadow, moody.",
             [("LIGHT_AREA", "Side Light", (4, 0, 1.5), dict(power=1200, size=1.0))],
             {"color": [0, 0, 0], "strength": 0.0}, ("dramatic",)),
        _rig("silhouette", "Silhouette (Rim Only)", "Only rim lights from behind: dark shapes with bright edges.",
             [("LIGHT_SPOT", "Rim Left", (-2.5, 3, 2.5), dict(power=2000, spot_size=35)),
              ("LIGHT_SPOT", "Rim Right", (2.5, 3, 2.5), dict(power=2000, spot_size=35))],
             {"color": [0, 0, 0], "strength": 0.0}, ("dramatic", "rim")),
        _rig("softbox", "Overhead Softbox", "One big soft light overhead: product and food shots.",
             [("LIGHT_AREA", "Softbox", (0, 0, 4), dict(power=1600, size=3.0))],
             {"color": [0.6, 0.6, 0.6], "strength": 0.5}, ("product", "studio", "soft")),
        _rig("product_ring", "Product Ring Lights", "Four soft lights all round: even, shadowless product light.",
             [("LIGHT_AREA", f"Ring {i + 1}", (3 * c, 3 * s, 2.5), dict(power=500, size=1.5))
              for i, (c, s) in enumerate([(1, 0), (0, 1), (-1, 0), (0, -1)])],
             {"color": [0.9, 0.9, 0.9], "strength": 0.6}, ("product", "studio", "even")),
        _rig("noon_sun", "Noon Sun", "A high, bright sun with a blue sky fill.",
             [("LIGHT_SUN", "Sun", (2, -2, 10), dict(power=4.5, angle=0.5, color=[1.0, 0.97, 0.92]))],
             {"color": [0.35, 0.55, 0.9], "strength": 1.0}, ("outdoor", "day")),
        _rig("golden_hour", "Golden Hour", "A low warm sun just before sunset.",
             [("LIGHT_SUN", "Sun", (-10, 6, 1.5), dict(power=3.0, angle=1.5, color=[1.0, 0.62, 0.3]))],
             {"color": [0.45, 0.35, 0.5], "strength": 0.8}, ("outdoor", "sunset", "warm")),
        _rig("blue_hour", "Blue Hour", "No sun, a deep blue sky after sunset.",
             [("LIGHT_SUN", "Sky Light", (0, 0, 10), dict(power=0.4, angle=30, color=[0.45, 0.55, 1.0]))],
             {"color": [0.08, 0.12, 0.3], "strength": 1.0}, ("outdoor", "dusk", "cool")),
        _rig("moonlight", "Moonlight", "A faint cold moon and a dark blue night.",
             [("LIGHT_SUN", "Moon", (5, 5, 8), dict(power=0.15, angle=0.5, color=[0.6, 0.7, 1.0]))],
             {"color": [0.005, 0.008, 0.02], "strength": 1.0}, ("night", "cool")),
        _rig("overcast", "Overcast Day", "A cloudy sky: soft, almost shadowless light.",
             [("LIGHT_SUN", "Cloud Light", (0, 0, 10), dict(power=1.5, angle=60, color=[0.9, 0.93, 1.0]))],
             {"color": [0.6, 0.62, 0.65], "strength": 1.0}, ("outdoor", "soft")),
        _rig("candle", "Candlelight", "A small warm flame: the only light in a dark room.",
             [("LIGHT_POINT", "Candle", (0.6, -0.6, 1.0), dict(power=40, radius=0.02, color=[1.0, 0.55, 0.2]))],
             {"color": [0, 0, 0], "strength": 0.0}, ("warm", "night", "interior")),
        _rig("fireplace", "Fireplace Glow", "A low flickering-orange light from one side.",
             [("LIGHT_AREA", "Fire", (-2, -1, 0.4), dict(power=500, size=1.2, color=[1.0, 0.45, 0.12]))],
             {"color": [0.01, 0.005, 0.0], "strength": 1.0}, ("warm", "interior")),
        _rig("neon_night", "Neon Night", "Pink and blue neon from either side.",
             [("LIGHT_AREA", "Neon Pink", (-2.5, -1, 1.5), dict(power=600, size=1.5, color=[1.0, 0.15, 0.6])),
              ("LIGHT_AREA", "Neon Blue", (2.5, -1, 1.5), dict(power=600, size=1.5, color=[0.15, 0.4, 1.0]))],
             {"color": [0.01, 0.0, 0.02], "strength": 1.0}, ("night", "neon", "cyberpunk")),
        _rig("stage", "Stage Spotlights", "Three coloured spotlights from above, like a stage.",
             [("LIGHT_SPOT", "Spot Red", (-3, -2, 5), dict(power=3000, spot_size=30, color=[1.0, 0.2, 0.2])),
              ("LIGHT_SPOT", "Spot Green", (0, -3, 5.5), dict(power=3000, spot_size=30, color=[0.2, 1.0, 0.3])),
              ("LIGHT_SPOT", "Spot Blue", (3, -2, 5), dict(power=3000, spot_size=30, color=[0.25, 0.4, 1.0]))],
             {"color": [0, 0, 0], "strength": 0.0}, ("stage", "concert", "colour")),
        _rig("spotlight", "Single Spotlight", "One hard spotlight from above: interrogation, drama.",
             [("LIGHT_SPOT", "Spotlight", (0, 0, 5), dict(power=3500, spot_size=28, spot_blend=0.05, radius=0.02))],
             {"color": [0, 0, 0], "strength": 0.0}, ("dramatic", "hard")),
        _rig("streetlight", "Streetlight", "An orange sodium lamp above, at night.",
             [("LIGHT_SPOT", "Street Lamp", (1.5, 0, 6), dict(power=5000, spot_size=90, color=[1.0, 0.6, 0.25]))],
             {"color": [0.003, 0.004, 0.01], "strength": 1.0}, ("night", "urban")),
        _rig("bulb", "Bare Light Bulb", "A single bare bulb hanging above.",
             [("LIGHT_POINT", "Bulb", (0, 0, 2.6), dict(power=300, radius=0.05, color=[1.0, 0.85, 0.65]))],
             {"color": [0, 0, 0], "strength": 0.0}, ("interior", "warm")),
        _rig("window", "Window Light", "A big soft daylight window to one side.",
             [("LIGHT_AREA", "Window", (-4, 0, 2), dict(power=2500, size=2.0, size_y=1.5, color=[0.9, 0.95, 1.0]))],
             {"color": [0.05, 0.05, 0.06], "strength": 1.0}, ("interior", "daylight", "soft")),
        _rig("horror", "Horror Under-Light", "Light from below: unsettling shadows.",
             [("LIGHT_SPOT", "Under Light", (0, -1.5, -0.5), dict(power=1500, spot_size=50, color=[0.8, 0.9, 1.0]))],
             {"color": [0, 0, 0], "strength": 0.0}, ("horror", "dramatic")),
        _rig("teal_orange", "Teal and Orange", "Warm key, cold fill: the blockbuster look.",
             [("LIGHT_AREA", "Warm Key", (3, -2.5, 2.5), dict(power=900, size=1.5, color=[1.0, 0.6, 0.3])),
              ("LIGHT_AREA", "Teal Fill", (-3, -2.5, 2), dict(power=500, size=2.0, color=[0.2, 0.7, 0.8]))],
             {"color": [0.01, 0.02, 0.025], "strength": 1.0}, ("cinematic", "colour")),
        _rig("sci_fi", "Sci-Fi Rim", "Cyan rim lights and a dim purple world.",
             [("LIGHT_SPOT", "Cyan Rim", (-2, 3, 2.5), dict(power=2500, spot_size=35, color=[0.1, 0.9, 1.0])),
              ("LIGHT_SPOT", "Magenta Rim", (2, 3, 2.5), dict(power=2500, spot_size=35, color=[0.9, 0.1, 1.0]))],
             {"color": [0.02, 0.0, 0.04], "strength": 1.0}, ("sci-fi", "rim", "colour")),
    ]


# -- world / skies ----------------------------------------------------------------------------------
def _world():
    out = []
    plain = [("Black Void", [0, 0, 0], 0.0, "Nothing around: only your lights light the scene."),
             ("White Studio", [1, 1, 1], 1.0, "A bright white surround: soft, even light."),
             ("Grey Studio", [0.18, 0.18, 0.18], 1.0, "A neutral grey surround."),
             ("Sky Blue", [0.35, 0.55, 0.9], 1.0, "A plain blue sky colour."),
             ("Dusk Purple", [0.25, 0.12, 0.35], 1.0, "A dim purple evening.")]
    for name, col, strength, desc in plain:
        out.append(_p(_slug("world", name), name, "World", desc,
                      [_op("world.set", color=col, strength=strength, hdri="")], ("world", "background")))
    skies = [("Partly Cloudy Midday", "kloofendal_48d_partly_cloudy_puresky", ("day", "sky")),
             ("Clear Midday Sky", "kloofendal_43d_clear_puresky", ("day", "sky", "clear")),
             ("Sunflower Field Sky", "sunflowers_puresky", ("day", "sky")),
             ("Sunset Sky", "the_sky_is_on_fire", ("sunset", "sky", "dramatic")),
             ("Sunrise Field", "spruit_sunrise", ("sunrise", "nature")),
             ("Mountain Dawn", "kiara_1_dawn", ("dawn", "mountain")),
             ("Industrial Sunset", "industrial_sunset_puresky", ("sunset", "sky")),
             ("Overcast Field", "overcast_soil_puresky", ("overcast", "soft")),
             ("Snowy Park", "snowy_park_01", ("snow", "winter")),
             ("Winter Lake", "winter_lake_01", ("snow", "winter", "lake")),
             ("Beach", "spiaggia_di_mondello", ("beach", "sea", "summer")),
             ("Desert Road", "goegap_road", ("desert", "road")),
             ("Alpine Meadow", "alps_field", ("nature", "mountain")),
             ("Lakeside", "lakeside", ("lake", "nature")),
             ("City Street", "wide_street_01", ("urban", "street")),
             ("City at Night", "shanghai_bund", ("urban", "night", "city")),
             ("Night Street", "cobblestone_street_night", ("urban", "night")),
             ("Rooftop at Night", "rooftop_night", ("urban", "night")),
             ("Starry Night", "moonless_golf", ("night", "stars")),
             ("Photo Studio", "brown_photostudio_02", ("studio", "interior")),
             ("Small Studio", "studio_small_09", ("studio", "interior")),
             ("Garage", "autoshop_01", ("interior", "garage")),
             ("Cathedral", "small_cathedral_02", ("interior", "church")),
             ("Abandoned Slipway", "abandoned_slipway", ("industrial",)),
             ("Courtyard", "courtyard", ("urban", "day"))]
    for name, hid, tags in skies:
        out.append(_p(_slug("sky", name), name, "World",
                      f"{name}: a real photographed environment that lights the scene (path tracer).",
                      [_op("world.set", hdri=hid, strength=1.0)], ("world", "hdri", *tags), (f"hdri:{hid}",)))
    return out


# -- camera -----------------------------------------------------------------------------------------
def _camera():
    out = []
    lenses = [(14, "Ultra Wide"), (24, "Wide"), (35, "Street"), (50, "Normal"), (85, "Portrait"),
              (135, "Short Telephoto"), (200, "Telephoto")]
    for mm, name in lenses:
        out.append(_p(_slug("lens", mm), f"{mm} mm {name} Lens", "Camera",
                      f"Sets the scene camera to a {mm} mm lens ({name.lower()}).",
                      [_op("camera.set", lens=mm)], ("camera", "lens"), ("camera",)))
    for preset, label in [("HANDHELD", "Handheld"), ("WALK", "Walking"), ("RUN", "Running"),
                          ("VEHICLE", "Vehicle"), ("EARTHQUAKE", "Earthquake"), ("EXPLOSION", "Explosion")]:
        out.append(_p(_slug("shake", preset), f"{label} Camera Shake", "Camera",
                      f"{label} shake on the scene camera.", [_op("camera.shake", preset=preset)],
                      ("camera", "shake"), ("camera",)))
    out += [
        _p("cam_shallow_focus", "Shallow Focus (f/1.4)", "Camera", "Blurry background: depth of field wide open.",
           [_op("camera.set", dof=True, fstop=1.4)], ("camera", "dof", "bokeh"), ("camera",)),
        _p("cam_deep_focus", "Deep Focus (f/16)", "Camera", "Everything sharp.",
           [_op("camera.set", dof=False, fstop=16)], ("camera", "dof"), ("camera",)),
        _p("cam_turntable", "Turntable Orbit", "Camera", "The camera circles the origin once over 120 frames.",
           [_op("camera.orbit", point=[0, 0, 0.8], radius=6, height=2, degrees=360, frame_start=1, frame_end=120)],
           ("camera", "orbit", "turntable"), ("camera",)),
        _p("cam_slow_arc", "Slow Arc", "Camera", "A slow 60° arc round the origin.",
           [_op("camera.orbit", point=[0, 0, 0.8], radius=7, height=1.5, degrees=60, frame_start=1, frame_end=150)],
           ("camera", "orbit"), ("camera",)),
        _p("cam_dolly_in", "Dolly In", "Camera", "The camera pushes in from 10 m to 4 m.",
           [_op("camera.dolly", point=[0, 0, 0.8], distance_start=10, distance_end=4, frame_start=1, frame_end=96)],
           ("camera", "dolly"), ("camera",)),
        _p("cam_dolly_out", "Dolly Out", "Camera", "The camera pulls back from 4 m to 12 m.",
           [_op("camera.dolly", point=[0, 0, 0.8], distance_start=4, distance_end=12, frame_start=1, frame_end=96)],
           ("camera", "dolly"), ("camera",)),
        _p("cam_dolly_zoom", "Dolly Zoom (Vertigo)", "Camera",
           "Moves in while zooming out: the subject stays put, the background stretches.",
           [_op("camera.dolly", point=[0, 0, 0.8], distance_start=10, distance_end=3, frame_start=1, frame_end=72,
                zoom=True)], ("camera", "dolly", "vertigo"), ("camera",)),
        _p("cam_new_front", "Camera: Front View", "Camera", "A new camera 8 m in front, looking at the origin.",
           [_op("object.add", kind="CAMERA", name="Front Camera", location=[0, -8, 1.6]),
            _op("object.add", kind="EMPTY", name="Front Camera Target", location=[0, 0, 0.8]),
            _op("camera.track_to", object="Front Camera", target="Front Camera Target"),
            _op("camera.set", object="Front Camera", active=True)], ("camera", "new")),
        _p("cam_new_top", "Camera: Top Down", "Camera", "A new camera straight above the origin.",
           [_op("object.add", kind="CAMERA", name="Top Camera", location=[0, 0, 12]),
            _op("camera.set", object="Top Camera", active=True, lens=35)], ("camera", "new", "top")),
        _p("cam_new_low", "Camera: Low Hero Angle", "Camera", "A new camera low down looking up: heroic.",
           [_op("object.add", kind="CAMERA", name="Low Camera", location=[1.5, -5, 0.3]),
            _op("object.add", kind="EMPTY", name="Low Camera Target", location=[0, 0, 1.4]),
            _op("camera.track_to", object="Low Camera", target="Low Camera Target"),
            _op("camera.set", object="Low Camera", active=True, lens=24)], ("camera", "new", "hero")),
    ]
    return out


# -- animation --------------------------------------------------------------------------------------
def _animation():
    motions = [("SPIN", "Spin", "turns round and round", 1.0, 96), ("BOUNCE", "Bounce", "bounces up and down", 1.0, 24),
               ("PULSE", "Pulse", "grows and shrinks like a heartbeat", 1.0, 24),
               ("FLOAT", "Float", "hovers gently", 1.0, 72), ("SWING", "Swing", "swings like a pendulum", 1.0, 48),
               ("FLIP", "Flip", "does a somersault", 1.0, 24), ("POP_IN", "Pop In", "pops into view", 1.0, 12),
               ("POP_OUT", "Pop Out", "shrinks away to nothing", 1.0, 12),
               ("SLIDE_IN", "Slide In", "slides in from the left", 1.0, 24),
               ("DROP_IN", "Drop In", "drops in and bounces", 1.0, 30),
               ("WOBBLE", "Wobble", "wobbles randomly", 1.0, 48), ("JITTER", "Jitter", "jitters nervously", 1.0, 48)]
    out = []
    for m, name, what, amount, length in motions:
        out.append(_p(_slug("anim", m), name, "Animation", f"The active object {what}.",
                      [_op("anim.motion", motion=m, frame_start=1, frame_end=1 + length, amount=amount)],
                      ("animation", "motion", m.lower()), ("object",)))
    out += [
        _p("anim_spin_fast", "Fast Spin", "Animation", "The active object spins once a second.",
           [_op("anim.motion", motion="SPIN", frame_start=1, frame_end=25)], ("animation", "spin"), ("object",)),
        _p("anim_big_bounce", "Big Bounce", "Animation", "The active object bounces 3 m high.",
           [_op("anim.motion", motion="BOUNCE", frame_start=1, frame_end=40, amount=3.0)],
           ("animation", "bounce"), ("object",)),
        _p("anim_pop_spin", "Pop In and Spin", "Animation", "Pops in, then keeps turning.",
           [_op("anim.motion", motion="POP_IN", frame_start=1, frame_end=13),
            _op("anim.motion", motion="SPIN", frame_start=13, frame_end=109)], ("animation",), ("object",)),
    ]
    return out


# -- modelling --------------------------------------------------------------------------------------
def _modeling():
    def mod(pid, name, desc, mtype, tags=(), **settings):
        return _p(_slug("mod", pid), name, "Modeling", desc + " (a modifier on the active object; apply or "
                  "remove it any time)", [_op("object.modifier_add", type=mtype, settings=settings)],
                  ("modifier", *tags), ("object",))
    out = [
        mod("smooth_subd", "Smooth (Subdivision)", "Rounds the object off smoothly.", "SUBSURF", ("smooth",),
            levels=2),
        mod("smooth_subd_high", "Very Smooth (Subdivision 3)", "Rounds the object off, finer.", "SUBSURF",
            ("smooth",), levels=3, render_levels=3),
        mod("bevel_soft", "Soft Bevel", "Rounds the sharp edges a little.", "BEVEL", ("bevel", "edges"),
            width=0.03, segments=3),
        mod("bevel_chamfer", "Chamfer", "Cuts the edges at 45°.", "BEVEL", ("bevel",), width=0.08, segments=1),
        mod("mirror_x", "Mirror X", "Mirrors the object across X.", "MIRROR", ("symmetry",),
            axis=[True, False, False]),
        mod("mirror_xy", "Mirror X and Y", "Mirrors across X and Y.", "MIRROR", ("symmetry",),
            axis=[True, True, False]),
        mod("array_row", "Row of 5", "Five copies in a row.", "ARRAY", ("array", "repeat"), count=5,
            relative_offset=[1.2, 0.0, 0.0]),
        mod("array_stack", "Stack of 5", "Five copies stacked up.", "ARRAY", ("array", "repeat"), count=5,
            relative_offset=[0.0, 0.0, 1.05]),
        mod("array_stairs", "Staircase", "Twelve steps rising.", "ARRAY", ("array", "stairs"), count=12,
            relative_offset=[0.0, 1.0, 1.0]),
        mod("array_fence", "Fence (20)", "Twenty copies spaced out.", "ARRAY", ("array",), count=20,
            relative_offset=[2.5, 0.0, 0.0]),
        mod("solidify_shell", "Thin Shell", "Gives a surface 2 cm thickness.", "SOLIDIFY", ("thickness",),
            thickness=0.02),
        mod("solidify_thick", "Thick Shell", "Gives a surface 10 cm thickness.", "SOLIDIFY", ("thickness",),
            thickness=0.1),
        mod("smooth_relax", "Relax", "Smooths out bumps.", "SMOOTH", ("smooth",), factor=0.5, iterations=5),
        mod("triangulate", "Triangulate", "Turns faces into triangles (for game engines).", "TRIANGULATE",
            ("triangles",)),
        mod("weld", "Weld", "Merges vertices closer than 1 mm.", "WELD", ("cleanup",), distance=0.001),
        mod("displace_rocky", "Rocky Surface", "Bumps the surface with noise (subdivide first).", "DISPLACE",
            ("noise", "rock"), strength=0.15, scale=1.5, octaves=4),
        mod("displace_lumpy", "Lumpy", "Big soft lumps.", "DISPLACE", ("noise",), strength=0.3, scale=0.6,
            octaves=2),
    ]
    out.append(_p("mod_rock", "Make Rock", "Modeling", "Subdivides and bumps the active object into a rock.",
                  [_op("object.modifier_add", type="SUBSURF", settings={"levels": 3}),
                   _op("object.modifier_add", type="DISPLACE", settings={"strength": 0.25, "scale": 1.2,
                                                                         "octaves": 5})],
                  ("modifier", "rock", "nature"), ("object",)))
    out.append(_p("mod_rounded_box", "Rounded Box", "Modeling", "Bevels then smooths: a soft-cornered box.",
                  [_op("object.modifier_add", type="BEVEL", settings={"width": 0.1, "segments": 2}),
                   _op("object.modifier_add", type="SUBSURF", settings={"levels": 1})],
                  ("modifier", "bevel"), ("object",)))
    out.append(_p("mod_smooth_shading", "Smooth Shading", "Modeling", "Shades the active object smooth with "
                  "sharp edges kept (auto smooth).", [_op("object.shade_auto_smooth", angle=30)],
                  ("shading", "smooth"), ("object",)))

    def build(pid, name, desc, steps, tags=()):
        return _p(_slug("model", pid), name, "Modeling", desc, steps, ("build", *tags))
    out += [
        build("table", "Table", "A simple table: a top and four legs.",
              [_op("object.add", kind="CUBE", name="Table Top", location=[0, 0, 0.75]),
               _op("object.transform_set", name="Table Top", scale=[0.9, 0.5, 0.03])] +
              [s for i, (x, y) in enumerate([(0.8, 0.42), (-0.8, 0.42), (0.8, -0.42), (-0.8, -0.42)]) for s in (
                  _op("object.add", kind="CYLINDER", name=f"Table Leg {i + 1}", location=[x, y, 0.36]),
                  _op("object.transform_set", name=f"Table Leg {i + 1}", scale=[0.04, 0.04, 0.36]))],
              ("furniture",)),
        build("pyramid", "Pyramid of Cubes", "Cubes stacked into a pyramid.",
              [s for z in range(4) for i in range(4 - z) for s in (
                  _op("object.add", kind="CUBE", name=f"Block {z}-{i}",
                      location=[(i - (3 - z) / 2.0) * 1.0, 0, 0.5 + z * 1.0]),
                  _op("object.transform_set", name=f"Block {z}-{i}", scale=[0.48, 0.48, 0.48]))],
              ("stack",)),
        build("columns", "Row of Columns", "Six columns in a row.",
              [s for i in range(6) for s in (
                  _op("object.add", kind="CYLINDER", name=f"Column {i + 1}", location=[i * 2.0 - 5, 3, 2]),
                  _op("object.transform_set", name=f"Column {i + 1}", scale=[0.3, 0.3, 2.0]))],
              ("architecture",)),
        build("ring", "Ring of Spheres", "Eight spheres in a circle.",
              [_op("object.add", kind="UV_SPHERE", name=f"Ring Sphere {i + 1}",
                   location=[round(3 * math.cos(i * math.pi / 4), 4),
                             round(3 * math.sin(i * math.pi / 4), 4), 0.5]) for i in range(8)],
              ("pattern",)),
        build("floor", "Floor", "A 20 m floor.", [_op("object.add", kind="PLANE", name="Floor"),
                                                   _op("object.transform_set", name="Floor", scale=[10, 10, 1])],
              ("ground",)),
        build("room", "Empty Room", "Floor, three walls and a ceiling light.",
              [_op("object.add", kind="PLANE", name="Room Floor"),
               _op("object.transform_set", name="Room Floor", scale=[4, 4, 1]),
               _op("object.add", kind="CUBE", name="Back Wall", location=[0, 4, 1.5]),
               _op("object.transform_set", name="Back Wall", scale=[4, 0.05, 1.5]),
               _op("object.add", kind="CUBE", name="Left Wall", location=[-4, 0, 1.5]),
               _op("object.transform_set", name="Left Wall", scale=[0.05, 4, 1.5]),
               _op("object.add", kind="CUBE", name="Right Wall", location=[4, 0, 1.5]),
               _op("object.transform_set", name="Right Wall", scale=[0.05, 4, 1.5]),
               _op("object.add", kind="LIGHT_POINT", name="Ceiling Light", location=[0, 0, 2.8])],
              ("interior", "architecture")),
        build("wall_window", "Wall with a Window", "A wall with a window cut through it (boolean).",
              [_op("object.add", kind="CUBE", name="Window Wall", location=[0, 0, 1.5]),
               _op("object.transform_set", name="Window Wall", scale=[3, 0.1, 1.5]),
               _op("object.add", kind="CUBE", name="Window Cutter", location=[0, 0, 1.6]),
               _op("object.transform_set", name="Window Cutter", scale=[0.8, 0.3, 0.6]),
               _op("object.boolean", object="Window Wall", cutter="Window Cutter", operation="DIFFERENCE")],
              ("architecture", "boolean")),
        build("donut", "Donut", "A smooth torus.", [_op("object.add", kind="TORUS", name="Donut", location=[0, 0, 0.3]),
                                                   _op("object.modifier_add", object="Donut", type="SUBSURF",
                                                       settings={"levels": 2})], ("food",)),
        build("snowman", "Snowman", "Three snowballs stacked up.",
              [_op("object.add", kind="UV_SPHERE", name="Snow Base", location=[0, 0, 0.6]),
               _op("object.transform_set", name="Snow Base", scale=[0.6, 0.6, 0.6]),
               _op("object.add", kind="UV_SPHERE", name="Snow Body", location=[0, 0, 1.45]),
               _op("object.transform_set", name="Snow Body", scale=[0.42, 0.42, 0.42]),
               _op("object.add", kind="UV_SPHERE", name="Snow Head", location=[0, 0, 2.05]),
               _op("object.transform_set", name="Snow Head", scale=[0.28, 0.28, 0.28])], ("winter", "fun")),
    ]
    return out


# -- physics ----------------------------------------------------------------------------------------
def _ground():
    return [_op("object.add", kind="PLANE", name="Ground"), _op("object.transform_set", name="Ground",
                                                                 scale=[12, 12, 1]),
            _op("rigidbody.add", object="Ground", type="PASSIVE")]


def _physics():
    out = []
    dominos = []
    for i in range(12):
        n = f"Domino {i + 1}"
        dominos += [_op("object.add", kind="CUBE", name=n, location=[i * 0.45 - 2.5, 0, 0.5]),
                    _op("object.transform_set", name=n, scale=[0.05, 0.25, 0.5]),
                    _op("rigidbody.add", object=n, mass=0.3)]
    dominos += [_op("object.transform_set", name="Domino 1", rotation=[0, 12, 0])]
    out.append(_p("phys_dominoes", "Domino Run", "Physics", "Twelve dominoes; the first is tipping.",
                  _ground() + dominos, ("rigid body", "dominoes")))
    stack = []
    for z in range(5):
        for i in range(5 - z):
            n = f"Crate {z}-{i}"
            stack += [_op("object.add", kind="CUBE", name=n, location=[(i - (4 - z) / 2.0) * 0.62, 0, 0.3 + z * 0.6]),
                      _op("object.transform_set", name=n, scale=[0.3, 0.3, 0.3]),
                      _op("rigidbody.add", object=n, mass=2.0)]
    out.append(_p("phys_crate_pyramid", "Crate Pyramid", "Physics", "Fifteen crates in a pyramid, ready to knock "
                  "over.", _ground() + stack, ("rigid body", "stack")))
    wall = []
    for z in range(6):
        for i in range(6):
            n = f"Brick {z}-{i}"
            off = 0.25 if z % 2 else 0.0
            wall += [_op("object.add", kind="CUBE", name=n, location=[i * 0.52 - 1.3 + off, 0, 0.13 + z * 0.26]),
                     _op("object.transform_set", name=n, scale=[0.25, 0.12, 0.12]),
                     _op("rigidbody.add", object=n, mass=2.5, friction=0.8)]
    out.append(_p("phys_brick_wall", "Brick Wall", "Physics", "A wall of 36 loose bricks.", _ground() + wall,
                  ("rigid body", "wall")))
    wrecking = wall + [_op("object.add", kind="UV_SPHERE", name="Wrecking Ball", location=[0, -6, 0.8]),
                       _op("object.transform_set", name="Wrecking Ball", scale=[0.6, 0.6, 0.6]),
                       _op("rigidbody.add", object="Wrecking Ball", shape="SPHERE", mass=400,
                           initial_velocity=[0, 14, 0])]
    out.append(_p("phys_wrecking_ball", "Wrecking Ball", "Physics", "A heavy ball smashes through a brick wall.",
                  _ground() + wrecking, ("rigid body", "destruction")))
    balls = []
    for i, (b, col) in enumerate([(0.2, "Dead"), (0.5, "Rubber"), (0.8, "Super"), (0.95, "Bouncy")]):
        n = f"{col} Ball"
        balls += [_op("object.add", kind="UV_SPHERE", name=n, location=[i * 1.2 - 1.8, 0, 3]),
                  _op("object.transform_set", name=n, scale=[0.3, 0.3, 0.3]),
                  _op("rigidbody.add", object=n, shape="SPHERE", bounciness=b)]
    out.append(_p("phys_bouncing_balls", "Bouncing Balls", "Physics", "Four balls, from dead to super bouncy.",
                  _ground() + balls, ("rigid body", "bounce")))
    pit = []
    for i in range(30):
        n = f"Pit Ball {i + 1}"
        pit += [_op("object.add", kind="UV_SPHERE", name=n,
                    location=[(i % 5) * 0.4 - 0.8, ((i // 5) % 3) * 0.4 - 0.4, 1.5 + (i // 15) * 0.5]),
                _op("object.transform_set", name=n, scale=[0.18, 0.18, 0.18]),
                _op("rigidbody.add", object=n, shape="SPHERE", mass=0.1, bounciness=0.4)]
    out.append(_p("phys_ball_drop", "Ball Drop", "Physics", "Thirty balls rain down.", _ground() + pit,
                  ("rigid body",)))
    out.append(_p("phys_bowling", "Bowling", "Physics", "Ten pins and a rolling ball.",
                  _ground() + [s for k, (x, y) in enumerate([(0, 0), (-0.15, 0.26), (0.15, 0.26), (-0.3, 0.52),
                                                             (0, 0.52), (0.3, 0.52), (-0.45, 0.78), (-0.15, 0.78),
                                                             (0.15, 0.78), (0.45, 0.78)]) for s in (
                      _op("object.add", kind="CYLINDER", name=f"Pin {k + 1}", location=[x, y + 3, 0.19]),
                      _op("object.transform_set", name=f"Pin {k + 1}", scale=[0.06, 0.06, 0.19]),
                      _op("rigidbody.add", object=f"Pin {k + 1}", shape="CONVEX_HULL", mass=1.5))] +
                  [_op("object.add", kind="UV_SPHERE", name="Bowling Ball", location=[0.05, -4, 0.11]),
                   _op("object.transform_set", name="Bowling Ball", scale=[0.11, 0.11, 0.11]),
                   _op("rigidbody.add", object="Bowling Ball", shape="SPHERE", mass=7, initial_velocity=[0, 8, 0])],
                  ("rigid body", "game")))
    for name, pieces, impact in [("Shatter Glass Pane", 40, [0, 0, 1.2]), ("Crumble Pillar", 25, [0, 0, 2.0])]:
        glass = name.startswith("Shatter")
        obj = "Glass Pane" if glass else "Pillar"
        steps = _ground() + [_op("object.add", kind="CUBE", name=obj, location=[0, 0, 1.2 if glass else 1.5]),
                             _op("object.transform_set", name=obj, scale=[0.8, 0.02, 0.6] if glass else [0.3, 0.3, 1.5]),
                             _op("rigidbody.fracture", object=obj, pieces=pieces, impact=impact, rigid=True)]
        out.append(_p(_slug("phys", name), name, "Physics", f"{name}: pre-broken pieces held by glue.", steps,
                      ("fracture", "destruction")))
    gravity = [("Moon Gravity", [0, 0, -1.62], 1.0, "Objects fall slowly, as on the Moon."),
               ("Mars Gravity", [0, 0, -3.71], 1.0, "Mars: about a third of Earth's pull."),
               ("Zero Gravity", [0, 0, 0], 1.0, "Nothing falls."),
               ("Earth Gravity", [0, 0, -9.81], 1.0, "Normal gravity."),
               ("Slow Motion", [0, 0, -9.81], 0.25, "Physics runs at a quarter speed."),
               ("Super Slow Motion", [0, 0, -9.81], 0.05, "Physics runs at a twentieth speed (bullet time).")]
    for name, g, ts, desc in gravity:
        out.append(_p(_slug("phys", name), name, "Physics", desc,
                      [_op("scene.physics_set", gravity=g, time_scale=ts)], ("gravity", "time")))
    for cloth in ["SILK", "COTTON", "DENIM", "LEATHER", "RUBBER"]:
        label = cloth.title()
        steps = [_op("object.add", kind="UV_SPHERE", name="Drape Ball", location=[0, 0, 1]),
                 _op("collision.add", object="Drape Ball"),
                 _op("object.add", kind="GRID", name=f"{label} Sheet", location=[0, 0, 2.4], subdivisions=24,
                     size=3),
                 _op("cloth.add", object=f"{label} Sheet", preset=cloth)]
        out.append(_p(_slug("cloth_drape", cloth), f"{label} Drape", "Physics",
                      f"A sheet of {label.lower()} falls over a ball.", steps, ("cloth", cloth.lower())))
    out.append(_p("cloth_flag", "Flag", "Physics", "A cotton flag hanging from its pole edge.",
                  [_op("object.add", kind="GRID", name="Flag", location=[0, 0, 3], subdivisions=20, size=2),
                   _op("object.transform_set", name="Flag", rotation=[90, 0, 0]),
                   _op("cloth.add", object="Flag", preset="COTTON", pin_vertices=[21 * i for i in range(21)])],
                  ("cloth", "pinned")))
    return out


# -- effects ----------------------------------------------------------------------------------------
def _effects():
    out = []
    for kind, name, desc in [("FIRE", "Campfire", "A fire burning on the ground."),
                             ("SMOKE", "Chimney Smoke", "A column of smoke."),
                             ("FIRE_AND_SMOKE", "Burning Fire", "Fire with a smoky plume.")]:
        out.append(_p(_slug("fx", name), name, "VFX", desc,
                      [_op("object.add", kind="CYLINDER", name=f"{name} Source", location=[0, 0, 0.15]),
                       _op("object.transform_set", name=f"{name} Source", scale=[0.4, 0.4, 0.15]),
                       _op("smoke.quick", object=f"{name} Source", kind=kind)], ("smoke", "fire")))
    out.append(_p("fx_explosion", "Fireball", "VFX", "A burst of fuel that rolls up as a fireball.",
                  [_op("object.add", kind="UV_SPHERE", name="Fireball Source", location=[0, 0, 0.5]),
                   _op("object.transform_set", name="Fireball Source", scale=[0.5, 0.5, 0.5]),
                   _op("smoke.quick", object="Fireball Source", kind="FIRE_AND_SMOKE", height=6.0)],
                  ("explosion", "fire")))
    out.append(_p("fx_fog_bank", "Fog Bank", "VFX", "A low layer of fog over the ground.",
                  [_op("object.add", kind="CUBE", name="Fog", location=[0, 0, 0.5]),
                   _op("object.transform_set", name="Fog", scale=[10, 10, 0.5]),
                   _op("material.new", object="Fog", name="Fog"),
                   _op("material.set_volume", object="Fog", density=0.25, color=[0.9, 0.92, 0.95], surface=False)],
                  ("fog", "volume", "atmosphere")))
    out.append(_p("fx_water_pour", "Water Pour", "VFX", "Water pours from above into a domain.",
                  [_op("object.add", kind="FLUID_DOMAIN", name="Water Domain", location=[0, 0, 1.5]),
                   _op("liquid.domain_add", object="Water Domain", resolution=48),
                   _op("object.add", kind="UV_SPHERE", name="Tap", location=[0, 0, 2.4]),
                   _op("object.transform_set", name="Tap", scale=[0.15, 0.15, 0.15]),
                   _op("liquid.add", object="Tap", behavior="INFLOW", velocity=[0, 0, -2])], ("liquid", "water")))
    out.append(_p("fx_dam_break", "Dam Break", "VFX", "A block of water collapses.",
                  [_op("object.add", kind="FLUID_DOMAIN", name="Dam Domain", location=[0, 0, 1.5]),
                   _op("liquid.domain_add", object="Dam Domain", resolution=48),
                   _op("object.add", kind="CUBE", name="Water Block", location=[-0.8, 0, 0.8]),
                   _op("object.transform_set", name="Water Block", scale=[0.5, 0.9, 0.7]),
                   _op("liquid.add", object="Water Block", behavior="GEOMETRY")], ("liquid", "water")))
    out.append(_p("fx_fountain", "Fountain", "VFX", "Water shoots up and falls back.",
                  [_op("object.add", kind="FLUID_DOMAIN", name="Fountain Domain", location=[0, 0, 1.5]),
                   _op("liquid.domain_add", object="Fountain Domain", resolution=48),
                   _op("object.add", kind="UV_SPHERE", name="Jet", location=[0, 0, 0.3]),
                   _op("object.transform_set", name="Jet", scale=[0.1, 0.1, 0.1]),
                   _op("liquid.add", object="Jet", behavior="INFLOW", velocity=[0, 0, 4])], ("liquid", "water")))
    for mat in ["Metal", "Glass", "Wood", "Concrete"]:
        out.append(_p(_slug("fx_shoot", mat), f"Shoot a {mat} Target", "VFX",
                      f"A pistol fires at a {mat.lower()} plate: impacts, sparks or shards and their sounds.",
                      [_op("object.add", kind="CUBE", name=f"{mat} Plate", location=[6, 0, 1.2]),
                       _op("object.transform_set", name=f"{mat} Plate", scale=[0.05, 0.8, 0.6]),
                       _op("ballistics.material_set", object=f"{mat} Plate", material=mat),
                       _op("object.add", kind="GUN", name="Pistol", location=[0, 0, 1.2]),
                       _op("ballistics.add", object="Pistol", aim_at=[6, 0, 1.2], fire_frame=10, rounds=3,
                           fire_rate=4)], ("gun", "ballistics", mat.lower())))
    out.append(_p("fx_rifle_burst", "Rifle Burst", "VFX", "A rifle fires a burst at a concrete wall.",
                  [_op("object.add", kind="CUBE", name="Concrete Wall", location=[12, 0, 1.5]),
                   _op("object.transform_set", name="Concrete Wall", scale=[0.2, 3, 1.5]),
                   _op("object.add", kind="RIFLE", name="Rifle", location=[0, 0, 1.4]),
                   _op("ballistics.add", object="Rifle", aim_at=[12, 0, 1.4], fire_frame=5, rounds=8,
                       fire_rate=10)], ("gun", "ballistics")))
    return out


# -- people -----------------------------------------------------------------------------------------
def _people():
    out = []
    for gait, label in [("WALK", "Walking"), ("JOG", "Jogging"), ("RUN", "Running"), ("SNEAK", "Sneaking")]:
        out.append(_p(_slug("human", gait), f"{label} Person", "Humans",
                      f"A person {label.lower()} forward across the scene.",
                      [_op("object.add", kind="HUMAN", name=f"{label} Person", location=[-4, 0, 0]),
                       _op("anim.keyframe_insert", names=[f"{label} Person"], channels=["location"], frame=1),
                       _op("object.transform_set", name=f"{label} Person", location=[4, 0, 0]),
                       _op("anim.keyframe_insert", names=[f"{label} Person"], channels=["location"],
                           frame={"WALK": 120, "JOG": 60, "RUN": 40, "SNEAK": 180}[gait], interpolation="LINEAR"),
                       _op("human.walk", object=f"{label} Person", gait=gait)], ("human", "walk", "gait")))
    for b, label in [("WANDER", "Wandering"), ("GO_TO_GOAL", "Gathering"), ("FLEE", "Fleeing")]:
        steps = [_op("object.add", kind="CROWD", name=f"{label} Crowd")]
        if b != "WANDER":
            steps += [_op("object.add", kind="EMPTY", name=f"{label} Goal", location=[8, 0, 0])]
            steps += [_op("crowd.set", object=f"{label} Crowd", behavior=b, goal=f"{label} Goal")]
        else:
            steps += [_op("crowd.set", object=f"{label} Crowd", behavior=b)]
        out.append(_p(_slug("crowd", b), f"{label} Crowd", "Humans",
                      f"24 people {('milling about' if b == 'WANDER' else 'heading for the goal' if b == 'GO_TO_GOAL' else 'running from the danger')}, "
                      "steering round each other.", steps, ("crowd", "people")))
    out.append(_p("crowd_big", "Big Crowd", "Humans", "100 people wandering a plaza.",
                  [_op("object.add", kind="CROWD", name="Plaza Crowd"),
                   _op("crowd.set", object="Plaza Crowd", agent_count=100, spawn_radius=14)], ("crowd",)))
    out.append(_p("crowd_joggers", "Jogging Crowd", "Humans", "A crowd jogging to a finish line.",
                  [_op("object.add", kind="CROWD", name="Joggers"),
                   _op("object.add", kind="EMPTY", name="Finish", location=[15, 0, 0]),
                   _op("crowd.set", object="Joggers", behavior="GO_TO_GOAL", goal="Finish", gait="JOG",
                       walk_speed=3.0)], ("crowd", "run")))
    for name, h, b in [("Tall Person", 1.95, 0.5), ("Short Person", 1.55, 0.5), ("Heavy Build", 1.78, 0.9),
                       ("Slim Build", 1.75, 0.15), ("Child", 1.2, 0.3)]:
        out.append(_p(_slug("human", name), name, "Humans", f"A person: {h} m tall.",
                      [_op("object.add", kind="HUMAN", name=name), _op("human.set", object=name, height=h, build=b)],
                      ("human", "body")))
    out.append(_p("human_ragdoll_fall", "Ragdoll Fall", "Humans", "A person goes limp and falls from a ledge.",
                  _ground() + [_op("object.add", kind="HUMAN", name="Faller", location=[0, 0, 2]),
                               _op("human.ragdoll", object="Faller", activate_on="START")],
                  ("ragdoll", "stunt")))
    out.append(_p("human_jiggle", "Muscle Jiggle", "Humans", "Soft-tissue jiggle on a running person.",
                  [_op("object.add", kind="HUMAN", name="Runner"),
                   _op("human.muscle", object="Runner", jiggle=0.7)], ("human", "muscle")))
    return out


# -- sound ------------------------------------------------------------------------------------------
def _sound():
    out = []
    try:
        from ..audio import synth
        recipes = [r for r in synth.RECIPES if r != "Custom"]
    except Exception:   # pragma: no cover
        recipes = []
    for r in recipes:
        out.append(_p(_slug("sfx", r), f"{r} Sound", "Sound", f"A speaker at the 3D cursor playing '{r}' at the "
                      "current frame.", [_op("sound.speaker", sound=r)], ("sound", "speaker", "sfx")))
    starters = ["Noise Hit", "Bell", "Laser", "Kick Drum", "Wind", "Engine Hum"]
    for s in starters:
        out.append(_p(_slug("synth", s), f"{s} (Sound Graph)", "Sound",
                      f"A '{s}' sound node graph you can edit in the Node Editor, played by a speaker.",
                      [_op("sound.graph_new", name=s, starter=s, replace=True),
                       _op("sound.speaker", sound=f"graph:{s}")], ("sound", "synth", "nodes")))
    rooms = [("Dry Outdoors", 0.2, 0.6, 0.05), ("Small Room", 0.35, 0.5, 0.2), ("Bathroom", 0.5, 0.1, 0.45),
             ("Concert Hall", 0.85, 0.4, 0.4), ("Cathedral", 0.97, 0.25, 0.6), ("Cave", 0.92, 0.15, 0.7)]
    for name, room, damp, wet in rooms:
        out.append(_p(_slug("acoustics", name), f"{name} Acoustics", "Sound",
                      f"The whole scene sounds like a {name.lower()}.",
                      [_op("sound.set", room=room, damping=damp, reverb=wet)], ("sound", "reverb", "room")))
    out.append(_p("sound_bell_collisions", "Bell Collisions", "Sound", "Every collision rings a bell.",
                  [_op("sound.graph_new", name="Bell", starter="Bell", replace=True),
                   _op("sound.set", collision_sound="graph:Bell")], ("sound", "collision")))
    out.append(_p("sound_silent", "Silent Simulations", "Sound", "No automatic sounds from the simulations.",
                  [_op("sound.set", auto=False)], ("sound",)))
    return out


# -- render -----------------------------------------------------------------------------------------
def _render():
    def r(pid, name, desc, tags=(), **kw):
        return _p(_slug("render", pid), name, "Render", desc, [_op("render.settings", **kw)], ("render", *tags))
    return [
        r("preview", "Quick Preview", "Ray Tracing, 16 samples at half size, denoised.", ("fast",),
          engine="RAYTRACE", rt_samples=16, resolution_percent=50, use_denoising=True),
        r("final", "Final Quality", "Ray Tracing, 64 samples, 3 bounces, denoised, full size.", ("quality",),
          engine="RAYTRACE", rt_samples=64, rt_max_bounces=3, resolution_percent=100, use_denoising=True),
        r("high", "High Quality (Path Tracing)", "Experimental path tracing: 512 samples, 12 bounces. Slow.",
          ("quality", "experimental"), engine="PATHTRACER", samples=512, max_bounces=12, resolution_percent=100),
        r("1080p", "1080p HD", "1920 × 1080.", ("resolution",), resolution_x=1920, resolution_y=1080,
          resolution_percent=100),
        r("720p", "720p", "1280 × 720.", ("resolution",), resolution_x=1280, resolution_y=720, resolution_percent=100),
        r("4k", "4K UHD", "3840 × 2160.", ("resolution",), resolution_x=3840, resolution_y=2160,
          resolution_percent=100),
        r("square", "Square (Instagram)", "1080 × 1080.", ("resolution", "social"), resolution_x=1080,
          resolution_y=1080, resolution_percent=100),
        r("vertical", "Vertical Video (9:16)", "1080 × 1920 for phones.", ("resolution", "social"),
          resolution_x=1080, resolution_y=1920, resolution_percent=100),
        r("cinemascope", "Cinemascope (2.39:1)", "1920 × 804 widescreen.", ("resolution", "cinematic"),
          resolution_x=1920, resolution_y=804, resolution_percent=100),
        r("transparent", "Transparent Background", "The background renders see-through (PNG).", ("alpha",),
          film_transparent=True),
        r("motion_blur", "Motion Blur", "Moving things smear like a real camera.", ("motion",), use_motion_blur=True,
          motion_blur_shutter=0.5),
        r("standard_view", "Standard Colours", "No filmic tone mapping (Standard view transform).", ("colour",),
          view_transform="Standard"),
        r("filmic_view", "Filmic Colours (AgX)", "Soft film-like highlights (AgX).", ("colour",),
          view_transform="AgX"),
    ]


# -- titles and scenes -------------------------------------------------------------------------------
def _editing():
    return [
        _p("edit_title", "Title Card", "Editing", "A centred title over the first three seconds.",
           [_op("edit.title", text="Title", frame_start=1, frame_end=72, fade_in=12, fade_out=12)], ("title", "text")),
        _p("edit_lower_third", "Lower Third", "Editing", "A name caption in the lower third.",
           [_op("edit.title", text="Name Surname", position="LOWER_THIRD", frame_start=24, frame_end=120,
                background=0.5)], ("title", "caption")),
        _p("edit_fade_in", "Fade In from Black", "Editing", "The film fades in over the first second.",
           [_op("edit.fade", mode="IN", frame_start=1, frame_end=24)], ("fade",)),
        _p("edit_fade_out", "Fade Out to Black", "Editing", "The film fades to black at the end.",
           [_op("edit.fade", mode="OUT")], ("fade",)),
        _p("edit_fade_white", "Fade to White", "Editing", "The film fades out to white.",
           [_op("edit.fade", mode="OUT", color=[1, 1, 1])], ("fade",)),
        _p("edit_credits", "End Credits", "Editing", "Fade out, then a 'The End' title.",
           [_op("edit.fade", mode="OUT"), _op("edit.title", text="The End", size=1.4)], ("title", "credits")),
    ]


def _scenes():
    return [
        _p("scene_turntable", "Studio Turntable", "Scenes", "A smooth ring on a floor, three-point lit, with a "
           "camera orbiting it.", [_op("object.add", kind="PLANE", name="Studio Floor"),
                            _op("object.transform_set", name="Studio Floor", scale=[8, 8, 1]),
                            _op("object.add", kind="TORUS", name="Subject", location=[0, 0, 1]),
                            _op("object.transform_set", name="Subject", rotation=[70, 0, 0]),
                            _op("object.modifier_add", object="Subject", type="SUBSURF", settings={"levels": 2}),
                            _op("object.add", kind="CAMERA", name="Turntable Camera", location=[0, -6, 2]),
                            _op("camera.set", object="Turntable Camera", active=True, lens=50),
                            _op("camera.orbit", object="Turntable Camera", target="Subject", radius=6, height=1.5,
                                degrees=360, frame_start=1, frame_end=120),
                            _op("preset.apply", preset="light_three_point")], ("studio", "turntable")),
        _p("scene_physics_playground", "Physics Playground", "Scenes", "Dominoes, a crate pyramid and balls, "
           "with a camera.", [_op("preset.apply", preset="phys_dominoes"),
                              _op("preset.apply", preset="phys_bouncing_balls"),
                              _op("object.add", kind="CAMERA", name="Playground Camera", location=[0, -10, 4]),
                              _op("object.add", kind="EMPTY", name="Playground Target", location=[0, 0, 0.5]),
                              _op("camera.track_to", object="Playground Camera", target="Playground Target"),
                              _op("camera.set", object="Playground Camera", active=True)], ("physics",)),
        _p("scene_night_street", "Night Street", "Scenes", "A walking person under a streetlight at night.",
           [_op("preset.apply", preset="model_floor"), _op("preset.apply", preset="light_streetlight"),
            _op("preset.apply", preset="human_walk")], ("night", "urban", "human")),
        _p("scene_campfire_night", "Campfire Night", "Scenes", "A campfire under the moon.",
           [_op("preset.apply", preset="model_floor"), _op("preset.apply", preset="light_moonlight"),
            _op("preset.apply", preset="fx_campfire")], ("night", "fire")),
        _p("scene_stage", "Concert Stage", "Scenes", "A stage with coloured spotlights and a crowd.",
           [_op("preset.apply", preset="model_floor"), _op("preset.apply", preset="light_stage"),
            _op("object.add", kind="CROWD", name="Audience", location=[0, -6, 0]),
            _op("crowd.set", object="Audience", agent_count=40, spawn_radius=5)], ("stage", "crowd")),
    ]


def recipes():
    return (_materials() + _lighting() + _world() + _camera() + _animation() + _modeling() + _physics() +
            _effects() + _people() + _sound() + _render() + _editing() + _scenes())
