# How to set up a gunshot VFX shot

Goal: a gun fires and the bullet hits a wall that shatters, filmed in slow motion.

## Fast path
`preset_apply` with `preset = "vfx_gunshot_range"` builds the whole set, then adjust it.

## Manual steps
1. **Gun**: `object_add` kind `GUN` at about `[-6, 0, 1.2]` (barrel points along local +X).
   It gets **ballistics** and **muzzle_flash** simulations automatically.
2. **Aim**: `object_transform_set` rotation `[0, 0, yaw]`. Yaw 0 fires along +X.
3. **Timing**: `sim_set` on `ballistics`: `fire_frame` (when it fires), `muzzle_velocity` (m/s).
   For readable slow motion keep the shot short (48–96 frames) and lower `muzzle_velocity`
   (e.g. 300–500) until the dedicated time-scale control lands.
4. **Target**: `object_add` kind `TARGET` in the line of fire. It has **fracture**. Set
   `material` (Concrete / Glass / Wood / Metal / Ceramic) and `piece_count`.
5. **Look**: `material_new` / `material_set` on the target, e.g. concrete `[0.55, 0.54, 0.5]`,
   roughness 0.9.
6. **Camera and light**: add a `CAMERA` beside the line of fire and a `LIGHT_AREA` key light.
7. **Check**: `render_views` to confirm the gun points at the target.

## Current limitations (placeholders)
Baking ballistics, fracture and muzzle flash is not implemented yet. The setup and settings are
real and stored, and will drive the solvers once they exist (roadmap Phase 6).
