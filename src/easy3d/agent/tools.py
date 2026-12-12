"""MCP tool catalogue: every operator is a tool (decision #45) plus scene/vision tools (#42).

Runs on the Qt UI thread inside the app. Results use MCP content blocks:
    {"content": [{"type": "text", "text": ...} | {"type": "image", "data": b64, "mimeType": "image/png"}],
     "isError": bool}
"""

import base64
import json
import os

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage

from .. import presets
from ..core import busy, events, log, operators
from ..core.params import ParamsError, validate
from ..core.context import ctx
from ..core.mathutils import Vec3
from ..core.scene import Mesh, Object
from ..materials.material import Material

GUIDE_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "guides")
EMPTY_SCHEMA = {"type": "object", "properties": {}}


def tool_name(idname: str) -> str:
    return idname.replace(".", "_")


def text(msg, error=False):
    return {"content": [{"type": "text", "text": msg}], "isError": error}


def _png_b64(qimage_or_pixmap):
    data = QByteArray()
    buf = QBuffer(data)
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    qimage_or_pixmap.save(buf, "PNG")
    return base64.b64encode(bytes(data)).decode("ascii")


def _image_content(img, max_side=1280):
    """An MCP image block for a QImage, scaled down so it stays cheap for the agent to look at."""
    if max(img.width(), img.height()) > max_side:
        img = img.scaled(max_side, max_side, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    return {"type": "image", "data": _png_b64(img), "mimeType": "image/png"}


IMAGE_EXT = (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp")


# Operators after which a hand may seem to hold something (core/grip.py checks it)
_GRIP_WATCH = ("object.", "transform.", "human.", "anim.", "gun.", "frame.", "screen.frame", "mesh.primitive")
_GRIP_QUIET = ("human.grip_check", "human.hand_info", "human.release", "human.bones", "human.mocap_search")


def grip_alerts(idname):
    """GRIP CHECK warnings after an operator that may have put an object in a hand (agents often
    believe a hand holds something when the object floats beside it or the fingers go through it)."""
    if not idname.startswith(_GRIP_WATCH) or idname in _GRIP_QUIET:
        return []
    try:
        from ..core import grip
        from ..core.context import ctx
        return grip.alerts(ctx.scene)
    except Exception as exc:   # a check must never break the tool call
        log.warn(f"Grip check skipped ({type(exc).__name__}: {exc})")
        return []


def _saved_image(result):
    """The image a tool saved (e.g. render_write's file), so the agent sees what it made: agents
    connected through the Chat panel cannot read files themselves."""
    if not isinstance(result, dict):
        return None
    path = result.get("filepath") or result.get("path")
    if not isinstance(path, str) or not path.lower().endswith(IMAGE_EXT) or not os.path.isfile(path):
        return None
    img = QImage(path)
    return None if img.isNull() else _image_content(img)


def _summarize(result):
    if result is None:
        return "Done."
    if isinstance(result, Object):
        o = result
        return (f"{o.name} ({o.type}) location={list(o.location)} rotation={list(o.rotation)} "
                f"scale={list(o.scale)}")
    if isinstance(result, Material):
        return f"Material {result.name!r} base_color={list(result.base_color)}"
    if isinstance(result, (list, tuple)):
        return ", ".join(_summarize(r) for r in result) or "Done."
    return str(result)


def scene_json():
    s = ctx.scene

    def obj_json(o):
        d = {
            "name": o.name,
            "type": o.type,
            "location": [round(v, 4) for v in o.location],
            "rotation_deg": [round(v, 3) for v in o.rotation],
            "scale": [round(v, 4) for v in o.scale],
            "visible": o.visible,
            "selected": o in s.selected,
        }
        if isinstance(o.data, Mesh):
            d["mesh"] = {"verts": len(o.data.verts), "faces": len(o.data.faces)}
        if o.materials:
            d["materials"] = [{"name": m.name, "base_color": list(m.base_color), "metallic": m.metallic,
                               "roughness": m.roughness} for m in o.materials]
        if o.simulations:
            d["simulations"] = {k: {"settings": v.settings, "baked": v.baked} for k, v in o.simulations.items()}
        if o.modifiers:
            d["modifiers"] = o.modifiers
        if o.props:
            d["props"] = {k: v for k, v in o.props.items() if not k.startswith("_")}
        return d

    return {
        "units": "metres, Z up, rotations in degrees",
        "mode": ctx.mode,
        "shading": ctx.shading,
        "frame": {"current": s.frame_current, "start": s.frame_start, "end": s.frame_end, "fps": s.fps},
        "active": s.active.name if s.active else None,
        "render": {"engine": s.render.engine, "resolution": [s.render.resolution_x, s.render.resolution_y]},
        "objects": [obj_json(o) for o in s.objects],
    }


NOT_BUSY = {"ask_user"}


class AgentTools:
    def __init__(self, window):
        self.window = window
        self.extra = {
            "get_scene": ("Return the whole scene as JSON: objects, transforms, materials, simulations, frame range.",
                          EMPTY_SCHEMA, self._get_scene),
            "screenshot": ("Return a PNG screenshot of the 3D viewport exactly as the user sees it.",
                           EMPTY_SCHEMA, self._screenshot),
            "render_views": ("Return viewport images from several angles (FRONT, RIGHT, TOP, USER, and CAMERA: "
                             "what the scene camera sees, rendered quickly) for spatial reasoning. By default the "
                             "view is framed on every object except the ground; pass objects to frame just those "
                             "(e.g. ['Lamp', 'Table']), or frame_all=false to keep the current view.",
                             operators.schema(views={"type": "array", "items": operators.enum(
                                 "FRONT", "BACK", "RIGHT", "LEFT", "TOP", "BOTTOM", "USER", "CAMERA")},
                                 frame_all=operators.BOOL,
                                 objects={"type": "array", "items": operators.STRING,
                                          "description": "Frame these objects (by name) instead of all."}),
                             self._render_views),
            "render_preview": ("Render the shot from the scene camera with the scene's render engine and return the "
                               "image, so you can check framing, lighting and colour. Smaller and faster than "
                               "render_write (default 960 px wide); nothing is saved.",
                               operators.schema(width={"type": "integer", "minimum": 64, "maximum": 2048},
                                                samples={"type": "integer", "minimum": 1, "maximum": 4096}),
                               self._render_preview),
            "render_passes": ("Render G-buffer passes from the current viewport camera, for precise spatial "
                              "understanding: 'depth' (white = near; near/far distances in metres are returned), "
                              "'normal' (world-space, Z up), 'id' (one flat colour per object, with a legend "
                              "mapping colours to object names), 'albedo' (base colours) and 'material' "
                              "(r = metallic, g = roughness, b = emission). Default: depth, normal, id.",
                              {"type": "object", "properties": {
                                  "passes": {"type": "array", "items": {"type": "string", "enum": [
                                      "depth", "normal", "albedo", "id", "material"]},
                                      "description": "Which passes to return."}}},
                              self._render_passes),
            "list_presets": ("List preset recipes (id, name, category, tags, description; ~300). Filter with "
                             "query (words, e.g. 'gold', 'sunset sky', 'crowd') and / or category (Scenes, "
                             "Materials, Lighting, World, Camera, Animation, Modeling, Physics, VFX, Humans, Sound, "
                             "Render, Editing); without either, one line per category. Apply with preset_apply. "
                             "'needs' says what a preset works on: the active object, the camera, an HDRI.",
                             operators.schema(query=operators.STRING, category=operators.STRING),
                             self._list_presets),
            "ask_user": ("Ask the user 1-4 multiple-choice questions in a popup in Easy3D and wait for the answers. "
                         "Use it only when a decision is genuinely theirs (style, which of several looks, what "
                         "to keep), not for things you can decide or check yourself. Each question: a "
                         "'question', a short 'header' (max 12 characters), 2-4 'options' ({label, description, "
                         "optional preview: text, or the path of an image you rendered}) and 'multiSelect'. An "
                         "'Other' box for a typed answer is added automatically; do not add one. Put a "
                         "recommended option first with '(Recommended)' at the end of its label. Returns "
                         "{question: answer}; several picks are joined with ', '. The user may decline: then "
                         "decide yourself.",
                         {"type": "object", "required": ["questions"], "properties": {
                             "questions": {"type": "array", "minItems": 1, "maxItems": 4, "items": {
                                 "type": "object", "required": ["question", "options"], "properties": {
                                     "question": {"type": "string"},
                                     "header": {"type": "string", "maxLength": 12},
                                     "multiSelect": {"type": "boolean"},
                                     "options": {"type": "array", "minItems": 2, "maxItems": 4, "items": {
                                         "type": "object", "required": ["label"], "properties": {
                                             "label": {"type": "string"},
                                             "description": {"type": "string"},
                                             "preview": {"type": "string"}}}}}}}}},
                         self._ask_user),
            "list_guides": ("List how-to guides for using Easy3D.", EMPTY_SCHEMA, self._list_guides),
            "read_guide": ("Read a guide by id (see list_guides). Start with 'getting_started'.",
                           operators.schema(["guide"], guide=operators.STRING), self._read_guide),
        }

    # -- catalogue --------------------------------------------------------------
    def list(self):
        tools = []
        for name, (desc, schema, _) in self.extra.items():
            tools.append({"name": name, "description": desc, "inputSchema": schema})
        for op in operators.all_operators():
            desc = op.description or op.label
            if op.is_stub:
                desc += " [NOT IMPLEMENTED YET - placeholder that only logs a message]"
            if op.destructive:
                desc += " [Destructive: the user is asked to approve it in the app.]"
            tools.append({
                "name": tool_name(op.idname),
                "description": f"{op.label}. {desc} (operator {op.idname})",
                "inputSchema": op.params or EMPTY_SCHEMA,
            })
        return tools

    # -- dispatch ------------------------------------------------------------------
    def call(self, name, args):
        args = args or {}
        if name in self.extra:
            try:
                args = validate(self.extra[name][1], args, name)
            except ParamsError as exc:
                return text(str(exc), True)
            try:
                if name in NOT_BUSY:   # waits for the user: the app stays fully usable meanwhile
                    return self.extra[name][2](args)
                with busy.task(name.replace("_", " ").capitalize()):
                    return self.extra[name][2](args)
            except Exception as exc:
                return text(f"{type(exc).__name__}: {exc}", True)
        op = next((o for o in operators.all_operators() if tool_name(o.idname) == name), None)
        if op is None:
            return text(f"Unknown tool {name!r}", True)
        try:
            args = operators.check_args(op, args)
        except ParamsError as exc:
            return text(str(exc), True)
        if op.destructive and not self.window.confirm_agent_action(op, args):
            log.info(f"Agent request declined: {op.label}")
            return text(f"The user declined '{op.label}'. Do not retry it; ask the user or try another approach.", True)

        messages = []

        def collect(entry):
            messages.append(f"[{entry.level}] {entry.message}")

        log.info(f"Agent ▸ {op.label} {json.dumps(args) if args else ''}")
        events.subscribe("log", collect)
        try:
            result = operators.call(op.idname, raise_errors=True, **args)
        except TypeError as exc:
            return text(f"Bad arguments for {name}: {exc}. Schema: {json.dumps(op.params or EMPTY_SCHEMA)}", True)
        except ValueError as exc:
            return text(str(exc), True)
        except Exception as exc:   # never let an agent crash the app
            return text(f"{type(exc).__name__}: {exc}", True)
        finally:
            events.unsubscribe("log", collect)
        out = _summarize(result)
        if messages:
            out += "\n" + "\n".join(messages)
        warn = grip_alerts(op.idname)
        if warn:
            out += "\n" + "\n".join(warn)
        res = text(out, op.is_stub)
        image = _saved_image(result)
        if image is not None:
            res["content"].append(image)
        return res

    # -- extra tools --------------------------------------------------------------
    def _get_scene(self, _args):
        return text(json.dumps(scene_json(), indent=1))

    def _ask_user(self, args):
        from ..ui import ask_dialog
        questions = args.get("questions")
        try:
            ask_dialog.check(questions)
        except ValueError as exc:
            return text(str(exc), True)
        log.info(f"Agent ▸ asks you {len(questions)} question(s)")
        answers = self.window.ask_user(questions)
        if answers is None:
            return text("The user chose 'Let the agent decide' and did not answer. Make the choice yourself "
                        "(say which you picked) and carry on.")
        return text(json.dumps({"answers": answers}, indent=1, ensure_ascii=False))

    def _grab(self):
        vp = self.window.viewport
        vp.repaint()
        return vp.grab()

    def _screenshot(self, _args):
        return {"content": [{"type": "image", "data": _png_b64(self._grab()), "mimeType": "image/png"}],
                "isError": False}

    def _render_passes(self, args):
        vp = self.window.viewport
        if not vp.gpu.active:
            return text("render_passes needs the Vulkan viewport (GPU), which is not available here.", True)
        names = args.get("passes") or ["depth", "normal", "id"]
        try:
            results = vp.gpu.render_passes(vp, list(names))
        except ValueError as exc:
            return text(str(exc), True)
        content = [{"type": "text", "text": json.dumps(
            {name: info for name, (_, info) in results.items()}, indent=1)}]
        for name, (img, _) in results.items():
            content.append({"type": "text", "text": f"{name} pass:"})
            content.append({"type": "image", "data": _png_b64(img), "mimeType": "image/png"})
        return {"content": content, "isError": False}

    def _render_views(self, args):
        vp = self.window.viewport
        cam = vp.cam
        saved = (cam.yaw, cam.pitch, cam.view_name, cam.target.copy(), cam.distance)
        views = args.get("views") or ["FRONT", "RIGHT", "TOP", "USER"]
        content = []
        names = args.get("objects") or []
        if names:
            by_name = {o.name: o for o in ctx.scene.objects}
            missing = [n for n in names if n not in by_name]
            if missing:
                return text(f"No object named {', '.join(map(repr, missing))}. Use get_scene for the names.", True)
        try:
            if names:
                vp.frame_objects([by_name[n] for n in names])
            elif args.get("frame_all", True):
                objs = [o for o in ctx.scene.objects if o.visible and not o.props.get("ground")]
                if objs:
                    vp.frame_objects(objs)
            for view in views:
                if view == "CAMERA":
                    content.append({"type": "text", "text": "CAMERA view (the scene camera's shot):"})
                    content.extend(self._camera_shot(480, None))
                    continue
                if view == "USER":
                    cam.yaw, cam.pitch, cam.view_name = saved[0], saved[1], saved[2]
                else:
                    cam.set_view(view)
                content.append({"type": "text", "text": f"{view} view:"})
                content.append({"type": "image", "data": _png_b64(self._grab()), "mimeType": "image/png"})
        finally:
            cam.yaw, cam.pitch, cam.view_name, cam.target, cam.distance = saved
            vp.update()
        return {"content": content, "isError": False}

    def _camera_shot(self, width, samples):
        from ..render import ops as render_ops

        scene = ctx.scene
        r = scene.render
        ratio = r.resolution_y / max(1, r.resolution_x)
        w = int(width)
        h = max(16, int(round(w * ratio)))
        result, engine, w, h = render_ops._render(scene, w, h, samples)
        img = QImage(result.rgba, w, h, w * 4, QImage.Format.Format_RGBA8888).copy()
        cam = getattr(render_ops.pathtracer.scene_camera(scene), "name", None)
        note = (f"{engine.label}, {w}x{h}, {result.message}; "
                + (f"camera {cam}" if cam else "no scene camera: the default view"))
        return [{"type": "text", "text": note}, _image_content(img)]

    def _render_preview(self, args):
        try:
            content = self._camera_shot(args.get("width") or 960, args.get("samples"))
        except RuntimeError as exc:
            return text(f"Render failed: {exc}", True)
        return {"content": content, "isError": False}

    def _list_presets(self, args):
        query, category = (args or {}).get("query"), (args or {}).get("category")
        if not query and not category:
            counts = {}
            for p in presets.all_presets():
                counts.setdefault(p.get("category", "Other"), []).append(p["id"])
            return text(json.dumps({c: {"count": len(ids), "examples": ids[:6]} for c, ids in counts.items()},
                                   indent=1) + chr(10) + "Call list_presets with a category or query for details.")
        items = [{**{k: p.get(k) for k in ("id", "name", "category", "tags", "description", "needs")},
                  **({"unavailable": why} if (why := presets.missing(p)) else {})}
                 for p in presets.search(query, category)]
        return text(json.dumps(items, indent=1))

    def _list_guides(self, _args):
        names = sorted(f[:-3] for f in os.listdir(GUIDE_DIR) if f.endswith(".md"))
        return text(json.dumps(names))

    def _read_guide(self, args):
        guide = os.path.basename(args["guide"]).removesuffix(".md")
        path = os.path.join(GUIDE_DIR, guide + ".md")
        if not os.path.exists(path):
            return text(f"No guide {guide!r}. Use list_guides.", True)
        with open(path, encoding="utf-8") as f:
            return text(f.read())


_ = Vec3  # re-exported for add-ons that build tools
