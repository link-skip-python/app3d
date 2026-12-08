# Getting started with Easy3D (for agents)

Easy3D is a Blender-like 3D suite. You drive it through MCP tools. Each operator is one tool
(`object_add`, `object_transform_set`, `material_set`, `sim_add`, ...).

## Coordinates and units
- **Z is up.** Units are metres. Rotations are Euler XYZ in **degrees**.
- The startup scene has a 40 × 40 m **Baseplate** whose top surface is at z = 0.
- New meshes rest on the baseplate unless you pass `location`.

## A good working loop
1. `get_scene`: see what exists (names, transforms, materials, simulations).
2. Make changes with operator tools. Address objects by **name**.
3. `screenshot` or `render_views`: look at the result before moving on.
4. Repeat. Prefer small steps you can verify.

## Useful tools
| Goal | Tool |
|---|---|
| Add things | `object_add` (kind = CUBE, UV_SPHERE, CAMERA, LIGHT_AREA, GUN, TARGET, HUMAN, ...) |
| Move / rotate / scale | `object_transform_set` |
| Colour, roughness, metal | `material_set` |
| Physics and VFX | `sim_add`, `sim_set` (see the settings returned by `sim_add`) |
| Ready-made setups | `list_presets`, then `preset_apply` |
| Timing | `scene_frame_range_set`, `scene_frame_set` |
| See the scene | `get_scene`, `screenshot`, `render_views` |

## Things to know
- Tools whose description says **NOT IMPLEMENTED YET** are placeholders. They only log a message.
- Destructive tools (delete, bake all, open file) **ask the user** in the app first and may be
  declined. If that happens, carry on another way.
- The user can watch you work live in the viewport.
