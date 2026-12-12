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
5. Before saying you're done, run `scene_check`. Pictures hide a box 5 cm above a table, or two
   objects in the same space.

## Useful tools
| Goal | Tool |
|---|---|
| Add things | `object_add` (kind = CUBE, UV_SPHERE, CAMERA, LIGHT_AREA, GUN, TARGET, HUMAN, ...) |
| Move / rotate / scale | `object_transform_set` |
| Put one thing on / next to / under another | `object_place` with `relation` (ON, NEXT_TO, IN_FRONT_OF, BEHIND, LEFT_OF, RIGHT_OF, UNDER) and `reference`; it rests on real surfaces. Better than guessing coordinates |
| Colour, roughness, metal | `material_set` |
| Several materials on one mesh | `material_new` per material, then `material_assign` (faces + slot) |
| Physics and VFX | `sim_add`, `sim_set` (see the settings returned by `sim_add`) |
| Ready-made setups (~300) | `list_presets` (query="gold", category="Lighting"...), then `preset_apply` |
| Point the camera | `camera_frame` with `subjects`, `shot` (WIDE, FULL, MEDIUM, CLOSE_UP...) and `angle` (FRONT, THREE_QUARTER, SIDE, HIGH, LOW, OVER_SHOULDER...): no coordinates needed |
| Ask the user a question | `ask_user` with 1-4 `questions` (each: `question`, `header`, 2-4 `options` with `label`, `description`, optional `preview` text or image path, `multiSelect`): a popup in the app; returns the answers. Only for choices that are really theirs |
| Light a subject | `light_rig` with `subjects` and `style` (THREE_POINT, REMBRANDT, BUTTERFLY, SPLIT, RIM, SOFT, HORROR, NEON): placed from the camera, sized to the subject; set the camera first |
| Lights, camera lens, sky, render | `light_set`, `camera_set`, `world_set` (`world_hdri_search` for skies), `render_settings` |
| Frame rate, render size | `render_settings` with `fps` (24 film, 30 or 60 smooth), `resolution_x` / `resolution_y`, or `quality` LOW / HIGH (the choice users see) |
| Quick animation | `anim_motion` (SPIN, BOUNCE, PULSE, FLOAT, SWING, POP_IN, DROP_IN, WOBBLE...) |
| Timing | `scene_frame_range_set`, `scene_frame_set` |
| See the scene | `get_scene`, `screenshot`, `render_views` |
| Check for mistakes | `scene_check` finds floating, sunk and overlapping objects, scale mistakes and a camera that sees nothing; `object_drop` puts objects down on what is under them |
| Animate | `anim_keyframe_insert` (channels + frame + value), `anim_keyframes_get`, `anim_interpolation_set` |
| Render frames | `render_write` (one image), `render_render_animation` (numbered files; motion blur if on) |

## Animation
Key a value directly, without moving the object first:
`anim_keyframe_insert(names=["Cube"], channels=["location"], frame=1, value=[0, 0, 0])`, then
`frame=48, value=[4, 0, 0]`. Channels: `location`, `rotation` (degrees), `scale`, `visible`,
`props.<name>` (e.g. `props.power` on lights, `props.lens` on cameras). Keys ease in and out (BEZIER)
unless you pass `interpolation="LINEAR"` or `"CONSTANT"`. `scene_frame_set` shows any frame.
For a ready-made move relative to where the object is: `anim.motion motion=BOUNCE amount=2
frame_start=1 frame_end=25` (loops; `anim.clear` removes keys and loops).
Interpolations also include EASE_IN, EASE_OUT, EASE_IN_OUT, BACK, BOUNCE and ELASTIC
(`anim.key_set channel=location component=2 frame=1 interpolation=BOUNCE` for one key).
`anim.modifier_add channel=rotation type=NOISE strength=0.5 scale=12` adds a handheld wobble (camera
shake); `type=CYCLES` loops the keys. `anim.keys_move frames=[...] offset=10` retimes keys.
Camera moves: `camera.track_to target=Hero` (keeps looking at it), `camera.shake preset=HANDHELD`
(or WALK, RUN, VEHICLE, EARTHQUAKE, EXPLOSION with frame_start / frame_end), `camera.orbit
target=Statue degrees=360`, `camera.dolly target=Hero distance_end=3 zoom=true` (dolly zoom),
`camera.focus target=Hero fstop=1.8` (depth of field that follows it).
Shots: `marker.add frame=40 camera=Close` cuts to that camera from frame 40 (`marker.list` shows the
shots). `edit.title text="..." frame_start=10 position=LOWER_THIRD`, `edit.fade mode=IN` / `OUT`
and `edit.image` draw over the rendered frames.

## Modifiers and Geometry Nodes
Modifiers change what is rendered without touching the mesh:
`object_modifier_add(object="Cube", type="SUBSURF", settings={"levels": 2})`. Types: SUBSURF, MIRROR,
ARRAY, SOLIDIFY, BEVEL, BOOLEAN (`{"object": "Cutter"}`, follows the cutter live), SMOOTH, WELD,
TRIANGULATE, DISPLACE, NODES. `object_modifier_list` shows the stack and the result's size;
`object_modifier_apply` bakes one in.

Geometry Nodes: `node_group_new(name="Scatter")` makes Group Input -> Group Output. Add nodes with
`node_add(tree="Scatter", node="distribute_points", values={"Density": 20})` (returns the id), wire
them with `node_link(tree=..., from_node=id, from_socket="Points", to_node=id, to_socket="Points")`
(Join Geometry has four "Geometry" inputs: pick one with `to_index`), then
`object_modifier_add(type="NODES", settings={"group": "Scatter"})`. `node_tree` describes a tree;
`node_evaluate` reports the result's size and bounds. Position, Normal, Index, Random Value and
Noise Texture are fields, evaluated per vertex / point by the node they feed. Rotations are degrees.

## Sculpting
Give the mesh vertices first: `sculpt_remesh(object="Sphere", voxel_size=0.03)` (closed meshes).
Then `sculpt_stroke(object=..., brush="DRAW", points=[[x, y, z], ...], radius=0.2, strength=0.5)`;
points are world space and snap to the surface. `sculpt_raycast` finds surface points. GRAB and
SNAKE_HOOK drag from the first point along the rest. X symmetry is on unless `symmetry=[false,false,false]`.

## Painting
`paint_stroke(object=..., target="COLOR", points=[[x, y, z]], radius=0.2, color=[1, 0, 0])` paints vertex
colours (brushes DRAW, BLUR, AVERAGE, SMEAR; blend MIX, ADD, MULTIPLY...). `paint_fill` fills.
`material_use_vertex_colors` makes renders show them. Weights: `object_vertex_group_add(name="Arm")`, then
`paint_stroke(target="WEIGHT", weight=1.0, ...)`, `paint_weight_gradient`, `object_vertex_group_assign`.
Texture painting paints pixels instead of vertices, so detail does not need a dense mesh:
`paint_texture_stroke(object=..., points=[...], radius=0.05, color=[0, 0.3, 1])` paints the image on the
material's Base Color through the UVs (brushes DRAW, SOFTEN; same blend modes). Without an image, one is made
(`paint_texture_new`: 1024 px PNG, UVs unwrapped if missing). `paint_texture_fill`, `paint_texture_sample`.
The PNG is saved after each stroke; Material Preview shows it.

## Rigid bodies
`rigidbody.add` makes an object fall and collide (`type="ACTIVE"`) or stay put and only collide
(`type="PASSIVE"`: floors, walls; `animated=true` makes it follow its keyframes and shove things).
Pick `shape` BOX / SPHERE / CAPSULE for simple objects, CONVEX_HULL (default) for most, MESH for
detailed passive scenery. The simulation runs from the first frame: `scene.frame_set` to a later
frame, or `rigidbody.bake`, then `screenshot` to see where things landed. Change anything at the
first frame and the simulation starts again. `rigidbody.apply` keeps the current pose as the new
start (let a pile settle, then apply). `initial_velocity` throws an object.

To make something shatter, `rigidbody.fracture` it (`pieces`, and `impact=[x, y, z]` with `spread`
for small shards where it is hit): the pieces sleep until something hits them, e.g. a sphere added
with `rigidbody.add` and `initial_velocity` aimed at the wall. The cut faces get their own material (`interior_color` or
`interior_material`; by default a rougher, darker copy of the object's). With `glue` (kPa, e.g. 20) the
pieces hold together, so the object stands as one and only breaks apart where something hits it
hard enough (`rigidbody.glue_status` counts what broke).

## Cloth
Cloth needs a finely divided mesh: `object.add kind=GRID subdivisions=40 size=2`, place it, then
`cloth.add` (`preset` SILK, COTTON, DENIM, LEATHER or RUBBER; `tension`, `bending`, `vertex_mass`
and friends override it). It falls and drapes over rigid bodies; `collision.add` lets it rest on
other meshes (a mannequin, a table) without making them rigid. `pin_vertices=[...]` pins vertices,
which then ride with the object: keyframe the object's location to drag the cloth by them. A
Subdivision modifier after the cloth smooths it. `scene.frame_set` to a later frame to see it settle;
`cloth.apply` keeps the current shape as the mesh. Cloth does not collide with itself yet.

## Smoke and fire
`smoke.quick kind=FIRE` (or SMOKE, FIRE_AND_SMOKE) on a mesh makes it an emitter and puts a smoke
domain around it with room to rise; `resolution` (cells along the domain's longest side, default 64;
96-128 for detail, slower). Or build it yourself: `smoke.domain_add` on a box, `smoke.emitter_add`
on meshes inside it (`behavior` INFLOW, OUTFLOW or GEOMETRY, `velocity` to blow), and
`smoke.obstacle_add` on things the gas flows around. Emitters and obstacles follow their keyframes.
`scene.frame_set` to a later frame simulates up to it (`smoke.stats` tells how much smoke and flame
there is and how high); the smoke and flames render in the path tracer (`render.write`, or the
viewport's Rendered shading); the viewport draws the domain as a dashed box. `smoke.export_vdb filepath=folder`
writes the frames as OpenVDB files (density and flame) for Blender, Houdini and others.

## Liquids
`liquid.domain_add` on a box makes it a tank (`resolution`, default 64; `mesh_subdivide=2` for a finer
surface). Inside it, `liquid.add behavior=GEOMETRY` on a mesh fills its volume with water at the
first frame (the mesh hides), `INFLOW` keeps pouring from it (`velocity=[x, y, z]` aims the stream),
`OUTFLOW` drains. `smoke.obstacle_add` makes things the water flows around and rests on (keyframe
them to stir it). `scene.frame_set` to a later frame runs it; `liquid.stats` says where the water is;
the surface is a mesh with a water material, visible in the viewport and in renders.

## Guns and bullets
`object.add kind=GUN` (or RIFLE, or any mesh) then `ballistics.add aim_at=[x, y, z]` makes it fire
along its +X at `fire_frame` (`rounds`, `fire_rate`, `spread_deg`, `muzzle_velocity`). Rounds drop
and slow down, push rigid bodies, shatter fractured walls, stop in other meshes and ricochet off
shallow surfaces. They go through what their energy allows: set what an object is made of with
`ballistics.material_set` (Wood, Glass, Metal, Drywall...; otherwise guessed from its material,
else Concrete). Bullets are far too fast to see at real speed: `scene.physics_set time_scale=0.001`
puts the whole physics world in slow motion. `ballistics.impacts` lists every hit.
Guns come with effects: a muzzle flash with its light, sparks, debris, dust and smoke, and bullet
holes. Change or switch them off with `ballistics.effects` (e.g. `muzzle_flash=false`,
`debris_color=[...]`). Dust and smoke are volumes, so they show in renders, not in Solid shading.

## Humans
`object.add kind=HUMAN` makes a rigged mannequin (faces -Y; `human.set height=1.7 build=1.1`).
`human.bones` lists its 17 bones; `human.pose pose={"upper_arm.L": [0, 0, 60]} keyframe=true`
rotates them (Euler degrees about the body's own axes, from the rest pose) and keys `pose.<bone>`.
Motion capture: `human.mocap_search query="walk"` finds clips in the bundled library,
`human.mocap_apply clip=... loop=true` plays one on the human (retargeted to its size),
`human.mocap_bake` turns it into keys. Elbows and knees keep their volume when bent.
- Ragdoll: humans start with one (`human.ragdoll activate_on=IMPACT|START|FRAME stiffness=0.3`).
  It follows the animation until hit (a bullet or anything faster than 2 m/s), then falls and
  collides; `human.ragdoll_state` says whether and when it went limp.
- Soft tissue: `human.muscle jiggle=0.6 bulge=0.5` makes the belly, chest and thighs wobble and
  the biceps and calves swell.
- Walking: key a human's location (and rotation, to face the way it goes) and `human.walk
  gait=WALK|JOG|RUN|SNEAK`: it strides at the pace it moves, without skating, and stands when it stops.
- Crowds: `object.add kind=CROWD` makes an emitter with 24 agents; `crowd.set agent_count=40
  spawn_radius=8 behavior=WANDER|GO_TO_GOAL|FLEE|FOLLOW_PATH goal=<object> path="A, B, C"
  walk_speed=1.4 gait=WALK`. They avoid each other and walk round the meshes in their way.
  `crowd.state` lists where each agent is, its speed and the closest any two come.

## Sound
Scenes make their own soundtrack: every shot, bullet impact (by the material hit: steel rings,
wood knocks, glass shatters; ricochets whine), rigid body and ragdoll collision and footstep is a
sound, heard from the camera: late and quiet when far (343 m/s), panned, with reverb.
`sound.events` lists them; `sound.mixdown filepath=out.wav` writes the frame range to a WAV.
`sound.speaker sound=Explosion frame=40 location=[x, y, z]` places a sound (a preset from
`sound.presets`, or a WAV file); `sound.reverb_zone size=[10, 10, 4] room=0.9 wet=0.6` makes a
hall whose sounds ring; `sound.set` changes the scene's reverb, volume, listener or switches the
automatic sounds off. `sound.synth_export preset=Gunshot filepath=shot.wav` saves one effect.
Design your own sounds as node graphs: `sound.graph_new name=Zap starter=Laser` (or Bell, Kick
Drum, Wind, Engine Hum, Noise Hit), edit it with `node.add / node.link / node.set tree=Zap`
(`sound.graph_starters` lists every node's defaults and settings), hear its numbers with
`sound.graph_render tree=Zap` (and a WAV with filepath), then play it from a speaker
(`sound=graph:Zap`) or for every collision (`sound.set collision_sound=graph:Zap`).
`render.video filepath=shot.mp4` renders the frame range into one video with the soundtrack
(.avi always works; .mp4 / .webm need FFmpeg).

## Things to know
- Tools whose description says **NOT IMPLEMENTED YET** are placeholders. They only log a message.
- Destructive tools (delete, bake all, open file) **ask the user** in the app first and may be
  declined. If that happens, carry on another way.
- The user can watch you work live in the viewport.
