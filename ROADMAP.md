# Easy3D Roadmap

**What Easy3D is:** a Blender-like 3D suite that AI agents can drive to produce better VFX, models
and movies. It also aims to be easier than Blender for people using it by hand. Agents connect over
MCP (in Claude Code, via `/mcp`). This document records the 100 design decisions and the order we
build in.

---

## 1. Architecture at a glance

```
 Claude Code / agents ──stdio MCP──► easy3d-mcp bridge ──local socket──► Easy3D (running)
 other tools ─────────REST / WebSocket (localhost)─────────────────────►   │
                                                                            ▼
 PySide6 UI (Simple / Pro) ── operators (one registry) ── command-pattern undo
                                   │
                 pybind11 (GIL released, progress + cancel callbacks)
                                   ▼
 C++20 core:  task system (enkiTS-style) · half-edge mesh · geometry nodes · modifier stack
              Vulkan 1.3 renderer on its own thread · Jolt physics · GPU XPBD / FLIP / smoke
              DSP sound graph (miniaudio) · OpenVDB caches
 Files: USD (.usda/.usdc via pip usd-core) with easy3d:* custom attributes
```

Every feature is an **operator**, and every operator is automatically an **MCP tool**. The UI, the
F3 search, presets and agents all go through the same path.

## 2. Decisions

### Rendering
| # | Decision |
|---|---|
| 1, 5 | **Vulkan only** (no OpenGL path) |
| 2, 28 | ~~QVulkanWindow in a container~~. **Changed:** PySide6 does not ship QVulkanInstance/QVulkanWindow, so C++ owns Vulkan (vk-bootstrap, headless) and renders **offscreen**; the frame is read back into a QImage and Qt paints the 2D overlays on top. Agent screenshots keep working. Revisit (swapchain on the widget's HWND) if readback ever becomes the bottleneck. A 640×400 frame plus readback costs ~0.7 ms on an RTX 5060 |
| 3, 7 | **volk** loader, **VMA**, **vk-bootstrap**, **glm** |
| 4 | All C++ dependencies **vendored** in `cpp/third_party` |
| 6 | **GLSL → SPIR-V at build time** (glslang), embedded in the binary |
| 8 | Minimum **Vulkan 1.3 + hardware ray tracing** (RTX / RDNA2+ / Arc) |
| 9 | Final engine: **GPU hardware path tracer** (VK_KHR_ray_tracing_pipeline) |
| 10, 13 | Rendered viewport = progressive path tracing with selectable **DLSS (Streamline), DLSS Ray Reconstruction, FSR 3, XeSS**, or none |
| 14 | Denoising: **OIDN** for F12, **NRD** in the viewport, and DLSS-RR replaces both when selected |
| 15 | F12 may optionally use an upscaler |
| 16 | **Progressive + adaptive** sampling (noise threshold + max samples) |
| 17 | Lights: point/spot/sun/area, emissive meshes, HDRI (importance sampled), **ReSTIR** many-light |
| 18, 19 | **Principled BSDF**. Node trees generate **GLSL per material**, cached as SPIR-V |
| 20 | Volumes, subsurface, motion blur, depth of field |
| 11 | Material Preview = raster **PBR + HDRI** |
| 12 | Solid = **studio/matcap** lighting with cavity and outline options |
| 21 | Raster engine is **deferred (G-buffer)**, sharing buffers with the denoisers and upscalers |
| 22 | GPU overlays: grid/axes/gizmos, selection outline, edit-mode wire/verts |
| 23 | **ID-buffer picking** |
| 24 | **TAA**, or the selected upscaler's AA mode |
| 25 | Simulations show results only (no debug draw) |
| 26 | **Dirty-flag** Python→C++ scene sync |

### Core / engineering
| # | Decision |
|---|---|
| 27 | Mesh data lives in a **C++ half-edge (BMesh-like)** structure |
| 29 | **C++20** |
| 30 | One **task system** for sims, mesh operators and BVH builds |
| 31 | **Separate render thread**. F12 renders in the background |
| 32 | Heavy calls **release the GIL**, with progress and cancel callbacks |
| 33, 37, 38 | Native file = **USD** via pip `usd-core` (Python side), Easy3D data as **custom `easy3d:` attributes** |
| 34, 40 | **Command-pattern undo**. Selection changes are undoable, view changes are not |
| 35 | Import/export: **OBJ, glTF 2.0, USD** first |
| 36 | **Autosave** plus crash recovery |
| 39 | Sim caches: **OpenVDB** volumes plus per-frame binaries |
| 89 | Tests: **pytest**, **Catch2/doctest**, **golden-image render tests** |
| 90, 98 | Private GitHub repo **easy3d** |
| 91 | **GitHub Actions** Windows build and tests (lavapipe for Vulkan in CI) |
| 92 | Validation layers (debug), **RenderDoc** capture, **Tracy**, crash minidump and log |
| 93, 97 | Crash logs uploaded to the repo using **your `gh` login, dev builds only** (no embedded token) |

### AI agents
| # | Decision |
|---|---|
| 41 | **MCP server**, plus a **REST / WebSocket** API |
| 42 | Agents get screenshots, multi-view renders, render passes and scene JSON |
| 43, 44 | Agents connect from Claude Code via `/mcp`. *Changed 2026-12-11:* a built-in **Chat panel** drives a Claude Code session in the background (`claude -p`, stream-json), using the user's Claude Code login, no API key |
| 45 | **Every operator is its own MCP tool** (auto-generated from the registry) |
| 46 | The server runs **inside the running app**, so you watch the agent work live |
| 47 | Transport: **stdio bridge (`easy3d-mcp`) → local socket**, added as a User server. The bridge is built on the **official MCP Python SDK** (`mcp`): tool-list changes, progress from the app's log while a tool runs, guides and the live scene as resources, structured results. Streamable HTTP is also planned |
| 47a | **Typed operator parameters (pydantic):** every agent call is checked against the operator's schema before it runs, and a bad call returns a short fixable message. New operators may declare `params` as a pydantic model |
| 48 | **Destructive operators ask the user** before running |
| 55, 56 | Presets are **JSON recipes of operator calls**. Guides are **Markdown how-tos** exposed via MCP |

### Ease of use
| # | Decision |
|---|---|
| 49 | **Simple / Pro toggle**, presets everywhere, guided hover hints, smart defaults |
| 50 | Sims compute **live on Play** and cache in the background. Explicit Bake is for final quality |
| 51, 54 | **~300 presets and guides**, organized **by goal**, in an **asset browser** |
| 52, 87 | **Interactive tutorial**: a step overlay spotlights the next button. Lessons are JSON |
| 53 | **Text labels next to icons** |
| 85 | Fixed layout in Simple mode, splittable areas in Pro mode |
| 86 | **Top-bar search box** (operators, presets, settings, guides) |
| 88 | Same shortcuts in both modes |

### Modeling
| # | Decision |
|---|---|
| 57 | First operators: extrude/inset/bevel, subdivide/merge/fill, **booleans (manifold)** |
| 58 | **GPU-accelerated multires sculpting** |
| 59 | **Geometry nodes engine** is the main way agents model |
| 60 | Live non-destructive **modifier stack** |
| 81 | Textures: PNG/JPG/TGA (stb), EXR/HDR (tinyexr), KTX2/Basis, UDIM |
| 82 | **GPU projection texture painting** with layers |
| 83 | **xatlas** automatic UVs |
| 84 | No text-to-material generator |

### Simulation and VFX
| # | Decision |
|---|---|
| 61 | Rigid bodies: **Jolt Physics** |
| 62 | Cloth / soft body: **XPBD on the GPU** |
| 63 | Liquids: **FLIP on the GPU** |
| 64 | Smoke / fire: **GPU sparse grid**, written to OpenVDB |
| 65 | Ballistics: **cinematic-plausible**, with a time-scale control to watch bullets fly in slow motion |
| 66 | **Pre-fracture (Voronoi) + Jolt activation** on impact |
| 67 | Per-material impact effects: decals, debris, dust/smoke puffs, sparks |
| 68 | Muzzle flash: short sim burst + light flash + flipbook |
| 69 | **Built-in parametric human** with auto-rig |
| 70 | **Jolt ragdoll** blended from animation, reacting to bullet impulses |
| 71 | Muscle/skin: **XPBD jiggle + corrective shapes** |
| 72 | Crowds: agents + **RVO2** avoidance + clip library, instanced |

### Animation, film and sound
| # | Decision |
|---|---|
| 73 | **F-curves + Graph Editor** |
| 74 | Full **video editor** (cuts, transitions, grading, titles) |
| 75 | Lens/sensor presets, camera rigs, follow/look-at, viewport fly mode |
| 76 | **FFmpeg** (vendored binary) for video output |
| 77 | **miniaudio** playback |
| 78 | Sound nodes compile to a **C++ DSP graph** |
| 79 | Simulation events **auto-place sounds** on the timeline |
| 80 | **Full spatial audio + reverb zones** |

---

## 3. Phases

### Phase 1: Agent access (MCP)  ← *in progress*
- [x] Operator parameter schemas, plus `destructive` flags
- [x] In-app local socket server (JSON-RPC, localhost only, per-session token)
- [x] `easy3d-mcp` stdio bridge (dependency-free MCP: initialize, tools/list, tools/call)
- [x] Every operator becomes a tool. Plus `get_scene`, `screenshot`, `render_views`, `list_guides`, `read_guide`
- [x] Destructive operators ask for approval in the app
- [ ] Streamable HTTP transport + REST / WebSocket API
- [ ] Render passes tool (depth / normal / ID). Needs the Vulkan G-buffer (Phase 2)

### Phase 2: Vulkan viewport + C++ scene
- [x] Toolchain: VS 2022 Build Tools, Vulkan SDK 1.4.363 (glslangValidator only), CMake
- [x] Vendored volk / VMA / vk-bootstrap / glm / Vulkan-Headers (`cpp/third_party/VENDORED.md`)
- [x] Upscaler SDKs vendored for Phase 4: Streamline (DLSS, DLSS-RR) and FidelityFX (FSR), DLLs in Git LFS. XeSS still to get
- [x] Offscreen Vulkan 1.3 renderer (dynamic rendering, sync2), GLSL → SPIR-V at build time, embedded in the module
- [x] Deferred G-buffer (albedo, view normal, object ID, depth) + composite pass: studio light, background, depth-aware grid and axes, selection outline from the ID buffer
- [x] GPU ID-buffer picking; dirty-flag mesh sync (`Mesh.version`, `Mesh.touch()`); QPainter fallback (`EASY3D_VIEWPORT=painter`)
- [ ] Render thread (rendering is synchronous on the UI thread for now, GIL released)
- [ ] C++ half-edge mesh
- [x] Material Preview: GGX/Lambert PBR (metallic, roughness, emission) with a procedural studio sky and ACES tone mapping
- [ ] HDRI files for Material Preview (the `.hdr` loader exists now, Phase 4), matcap option for Solid
- [ ] Gizmo / edit wire drawn on the GPU (still QPainter)
- [x] Anti-aliasing: supersampling (3x3, 2x2 on 4K viewports) with a box-filter resolve pass; `EASY3D_SSAA` overrides
- [ ] TAA (cheaper AA once there is motion-vector output)
- [x] `render_passes` agent tool: depth (with metres), world normal, object ID (with legend), albedo, material
- [x] Auto smooth shading (`Mesh.smooth_angle`, default 30°) + Shade Smooth / Flat / Auto Smooth operators
- [x] Built-in 3D models instead of flat line icons: pistol and rifle, human mannequin, film camera, point/sun/spot/area lights, empty, force field, speaker (`core/models.py`, `core/meshkit.py`)
- [x] Cone, torus, icosphere and grid primitives

### Asset library (downloaded by `tools/fetch_*.py`, files git-ignored, manifests committed)
- [x] Models: Sketchfab (CC0/BY/BY-SA, filtered), Poly Haven (CC0), hand-imported GLBs; gltfpack meshopt + KTX2
- [x] Sounds: 500 Freesound effects (CC0/BY)
- [x] HDRIs: Poly Haven 2k `.hdr` (`assets/hdris`)
- [x] Materials + decals + atlases: Poly Haven textures and ambientCG, each packed as one `.glb` on a square (`tools/matpack.py`: KTX2 ETC1S + WebP normals)
- [x] Mocap: CMU database, ASF/AMC, one LZMA zip per subject, searchable descriptions (`assets/mocap`)
- [x] Volumes: OpenVDB explosion / fire / smoke / cloud samples, CC-BY-4.0 (`assets/volumes`)
- [ ] Particles: Kenney Particle Pack (CC0); the zip must be downloaded by hand, then `fetch_vfx.py particles`
- [x] glTF with EXT_meshopt_compression + KHR_mesh_quantization (via gltfpack) + KHR_texture_basisu (vendored Basis Universal transcoder, `cpp/src/ktx2.cpp`) + EXT_texture_webp; Radiance `.hdr`
- [ ] Importers still to do: ASF/AMC → rig
- [ ] Asset browser panel (thumbnails, search over the manifests, drag into the scene, CREDITS for CC-BY)

### Phase 3: Usable tool
- [x] Undo / redo (`core/undo.py`): snapshot commands, mesh geometry shared between steps until it changes, objects keep their identity. Every operator is one step (nested ones fold in), G/R/S on confirm, viewport selection, panel edits merged per field. Undo History dialog + `ed.undo_history(step)` for agents
- [x] Native file = USD (`io/usd_io.py`): real UsdGeom meshes, cameras, UsdLux lights, UsdPreviewSurface materials, Z up / metres, plus `easy3d:` attributes for everything else (lossless round trip). Atomic saves. Foreign USD opens as an untitled scene
- [x] Open / Save / Save As / Revert / Open Recent, unsaved-changes prompt, `*` in the title
- [x] Import / export: OBJ (+MTL), glTF 2.0 (.glb/.gltf; reads the gltfpack-compressed library), USD. Y-up ↔ Z-up, transforms kept, seams welded
- [x] Autosave (Preferences, default 2 min) + crash recovery prompt at the next start
- [x] Crash logs: Python errors and native crashes (faulthandler) → redacted reports; dev builds offer to file them as GitHub issues with your `gh` login
- [x] Tests: pytest (43 at the time: undo, files, formats, autosave, crash, offscreen UI flows), Catch2 (math, mesh, headless Vulkan render / pick / depth)
- [x] GitHub Actions: Windows, Python tests + C++ build + Catch2 on lavapipe + module build
- [ ] FBX and STL import / export (still stubs)
- [x] Textures on glTF import: UVs (KHR_texture_transform, V flip), base colour / metallic-roughness / normal / emissive / alpha maps become Image Texture nodes pointing into the file (`file.glb#image=N`)
- [ ] Textures on USD / OBJ import
- [ ] Golden-image render tests (decision #89, with the path tracer in Phase 4)

### Phase 4: Path tracer
- [x] Hardware ray tracing via `VK_KHR_ray_query` in one compute shader (`cpp/shaders/pathtrace.comp`): a BLAS per uploaded mesh (built lazily, shared with the viewport's vertex buffers), TLAS rebuilt on change. Chosen over a raygen/hit/miss pipeline: no shader binding table, same hardware traversal; SER-style reordering can come later if profiling asks for it
- [x] Principled BSDF subset: Lambert + GGX (metallic / roughness, Schlick Fresnel, height-correlated Smith, visible-normal sampling), emission, alpha as stochastic transparency (shadow rays too)
- [x] Lights in Blender units: point / spot (soft radius, cone + blend), sun (angle), area (rectangle). NEE + BSDF sampling with MIS
- [x] HDRI world from Radiance `.hdr` (`cpp/src/hdr.cpp`), Blender's equirect mapping + rotation, importance sampled (CDF over a 3x3-dilated luminance so the bilinear fringe of the sun is sampled too: 472 → 1 fireflies on a test scene)
- [x] Progressive + adaptive sampling; Rendered viewport refines while idle and restarts on any change (raster pass keeps picking and the selection outline); F12 renders progressively in a window (Stop, Save Image) from the scene camera
- [x] Thin-lens depth of field from camera props (`dof`, `fstop`, `focus_distance`); tent pixel filter; Russian roulette; indirect clamp
- [x] AgX (default) / Standard view transforms, exposure, transparent film
- [x] Tests: radiometry against closed forms (uniform sky, Lambert albedo, inverse square, sun, area form factor, HDRI), HDR decode, sampling tables; skipped without ray queries. Python: lights / settings / camera / engine / HDRI
- [x] Denoising: Open Image Denoise 2.5 loaded at runtime (`cpp/src/denoise.cpp`; CUDA / HIP / SYCL / CPU), fed first-hit albedo + normal AOVs. F12 renders denoise at the end (also when stopped), the Rendered viewport once it converges. Render-panel toggles; `EASY3D_NO_DENOISE` turns it off. Test: 2 spp + OIDN lands within 5% of a 256 spp reference
- [ ] NRD for the moving viewport; DLSS-RR / FSR / XeSS upscaling options
- [x] Materials: shader node trees compile (`materials/compiler.py`) to a register bytecode the path tracer interprets per hit (32 registers, linear-scan allocation, closures = 6 registers). Image textures in a bindless array (4096 slots, KTX2 / PNG / JPEG / WebP), noise / checker / voronoi / gradient, colour ramp, math, vector math, mix, HSV, mapping, normal map, bump (height re-evaluated along the tangent frame), Fresnel / layer weight, mix / add shader, diffuse / glossy / glass / transparent / emission / SSS shaders. A tree that cannot compile falls back to the flat values
- [x] Mesh UVs per face corner (`Mesh.uvs`, `core/uvs.py`): primitives come unwrapped (box / sphere / cylinder / torus / planar), undo keeps them, `uv.project` / `uv.clear`
- [x] Layered Principled BSDF: clear coat, metal, rough glass (pbrt-v4 microfacet dielectric, TIR), dielectric specular with F0 from the IOR, Lambert or random-walk subsurface scattering (Chiang albedo inversion, chromatic σt with throughput-weighted channel sampling, as in Cycles). Furnace tests: clear glass and white SSS return the sky within 5%
- [x] Material operators for agents: `material.set_surface`, `material.nodes` / `node_add` / `node_set` / `node_link` / `node_remove`, `material.image`, `material.library_search` / `library_apply` (2,600+ CC0 texture sets). Properties panel: transmission / subsurface / coat / emission panels, Image… and Library… buttons
- [x] Homogeneous volumes: Principled Volume / Volume Scatter / Volume Absorption (+ Add / Mix, Emission) on the Material Output's Volume socket, Cycles' coefficients. Fog bounds (no surface) or glass with absorption; distance sampling with throughput-weighted channels, Henyey-Greenstein phase + NEE, shadow-ray transmittance summed over boundary crossings, volume emission. Tests: Beer-Lambert slab (camera + shadow rays, chromatic), scattering furnace. `material.set_volume` for agents
- [x] Heterogeneous volumes from OpenVDB: own reader (`cpp/src/vdb.cpp`, format 222+, float / half trees, Blosc-LZ4, mask compression; no OpenVDB dependency), dense blocks box-filtered to ≤256³ as R16F 3D textures (64 slots). Delta tracking against a majorant with chromatic null collisions, ratio-tracked shadow rays, emission grids (flame / temperature) resampled onto the density block. `wm.import_vdb` makes a box-bounded volume object with the file's index→world transform (Y up → Z up)
- [x] Nested media: the path tracer keeps a stack of the meshes a path is inside (volumes and materials with a `nested_priority`). The highest priority is in effect (unset counts highest, ties go to the latest entered); entering a weaker medium or leaving one not in effect is a false hit, so water modelled overlapping its glass is cut by it. Surfaces see their IOR relative to the medium beyond (glass in water). Leaving a volume now returns to the enclosing one instead of vacuum. Tests: overlapping absorbing boxes against Beer-Lambert for each priority order, index-matched glass vanishing in water
- [x] ZIP-compressed VDBs: own zlib / deflate decoder (`zlib_decompress` in `cpp/src/vdb.cpp`, Adler-32 checked), tested on fixed and dynamic Huffman streams and a ZIP-framed grid
- [x] Keyframes (pulled forward from Phase 8 for motion blur): F-curves in `core/anim.py` on location / rotation / scale / visibility / any numeric or colour prop (light power, camera lens...), auto-clamped Bezier (monotone, never overshoots) / linear / constant, evaluated on frame change; kept in props so undo, files and copies carry them. `anim.keyframe_insert` (I; keys a given value without moving the object), `keyframe_delete`, `interpolation_set`, `clear`, `keyframes_get`, `screen.keyframe_jump`; timeline diamonds
- [x] Motion blur (final renders): the shutter (frames, centred) is split into ≤32 times taken in radical-inverse order; each rebuilds the TLAS with objects, lights and an animated camera at that sub-frame and adds its share of samples to the same accumulation (`keep_accumulation`). Portable (no NV motion extension); deformation blur and viewport blur still to do
- [x] `render.render_animation` (Ctrl F12): numbered frames (`####` pattern or `0001.png` in a folder), no silent overwrite
- [x] Many-light sampling: NEE picks a light per vertex by its estimated contribution there (power / d², spot cone, area side, receiver orientation; the HDRI by its mean irradiance), MIS uses the same probabilities. Test: 1 near + 40 far lamps exact at 4 spp
- [x] Light BVH for thousands of lights (`cpp/src/light_tree.cpp`, after pbrt-v4): bounds + power + emission cone per node, balanced median splits, stochastic descent by an importance that never undercounts (distance, subtended angle, emission cone, receiver normal), per-light bit trails give MIS its pick probability. Up to 64 point / spot / area lights keep exact per-light weights (better for a lamp amid far ones); suns and the HDRI are picked beside the tree. Tests: probabilities sum to one, 1,600 ceiling lamps against the exact irradiance at 16 spp
- [x] Solid-angle sampling of area lights (spherical rectangles, Urena et al. 2013; area sampling for tiny solid angles); MIS uses the same rule. Test: a 4 x 4 m light 0.5 m above the floor within 3% at 4 spp
- [ ] ReSTIR (spatiotemporal reservoir reuse)
- [x] Golden-image tests (decision #89): `tests/golden/*.png` (glass / metal / SSS, checker texture, diffuse + area light), mean and outlier tolerances; `EASY3D_UPDATE_GOLDEN=1` rewrites them
- [x] OpenEXR output (`io/exr.py`, pure Python ZIP scanline, float / half; checked against the OpenEXR library) with passes: image (denoised, linear), Noisy, Albedo, Normal, alpha. `render.write` operator for agents (PNG / JPEG / TIFF / EXR, no silent overwrite); the render window saves EXR
- [x] F12 renders on a worker thread (GPU calls release the GIL); the Rendered viewport pauses while a final render owns the accumulation

### Phase 5: Modeling
- [x] Edit Mode operations (`core/editmesh.py`, pure Python on the polygon mesh, UVs carried / interpolated, selection left on the result): extrude (region, individual, edges), inset (region / individual, depth), bevel (edges, segments + profile; three rounded edges meet in a sphere-projected triangle grid), subdivide (quad grids, triangle grids, n-gon fans; neighbours get the edge points), merge (centre / cursor / first / last / collapse / by distance), delete (vert / edge / face / only faces), fill (boundary loops or loose points), loop cut (quad rings, open or closed, n cuts / factor), bisect (clear a side, fill the cut), knife (polyline in a view, cut only between its ends), recalc / flip normals, separate. Explicit face selection (`Mesh.selected_faces`); undo keeps the Edit Mode selection
- [x] Operators for agents: `mesh.select` / `select_all` / `select_by_normal` / `info` (watertight check, volume) and all of the above
- [x] Edit Mode UI: G / R / S on vertices (axis constraints, view-axis rotation), E extrudes then slides along the normal (Esc takes it back), Ctrl R cuts the loop under the cursor, K knife (click points, Enter), vertex / edge / face select with face dots, box select per mode
- [x] Fixed: consecutive undos of geometry edits could stick on an "Edit" step
- [x] Booleans with Manifold (`cpp/src/geometry.cpp`): union / difference / intersect of closed solids, any transforms (mirrors too), UVs carried through; triangles stitched back into n-gons per source face. `object.boolean` operator; open meshes are refused with a reason
- [x] Automatic UVs with xatlas (`uv.unwrap`, U): charts + packing for polygon meshes (xatlas patched for mixed face sizes)
- [x] Modifier stack (`core/modifiers.py`): Subdivision (Catmull-Clark, separate render levels), Mirror, Array, Solidify, Bevel, Boolean (live, follows the cutter), Smooth, Weld, Triangulate, Displace (fractal noise). Viewport / render visibility per modifier; evaluated meshes are cached and used by the viewport, path tracer, raster render and glTF / OBJ export. Operators `object.modifier_add` / `set` / `remove` / `move` / `apply` / `apply_all` / `list`; Properties page with per-type fields
- [x] Geometry nodes engine (`core/geonodes.py`): fields (position, normal, index, random, noise, math on fields), 45 nodes: primitives, transform / set position / extrude / delete / subdivide / subdivision surface / boolean / merge / bounding box, distribute points, instance on points (rotation / scale fields), join, realize, object info, scene time. NODES modifier (one node group per modifier, groups in `scene.node_trees`); `node.*` operators for agents; node editor side panel edits values and settings, group picker, live viewport updates
- [x] Sculpting (`cpp/src/sculpt.cpp`, `core/sculpt.py`): native SculptMesh with Draw, Clay, Crease, Smooth, Flatten, Scrape, Fill, Inflate, Pinch, Grab, Snake Hook and Mask brushes (smooth falloff, X / Y / Z symmetry, spaced dabs). Viewport strokes under the mouse with a brush circle, Ctrl inverts, Shift smooths, [ ] radius; `sculpt.stroke` / `sculpt.raycast` / `sculpt.mask_clear` for agents. Voxel remesh (narrow-band distance + parity on a grid, meshed by Manifold's level set; `sculpt.remesh`, Ctrl R)
- [x] Vertex Paint and Weight Paint (`core/paint.py`): per-vertex colour layer and vertex groups (carried through Edit Mode ops, undo and .usd files, along with UVs, which files did not keep before); Draw / Blur / Average / Smear brushes with blend modes, symmetry, weight gradient and sample; heat-map display in Weight Paint; vertex colours shown in the viewport and rendered through a new Color Attribute shader node (`material.use_vertex_colors`). GPU vertices carry a colour (48-byte vertex)
- [x] Texture painting (`core/texpaint.py`): Draw / Soften brushes and Fill into the Base Color image through the UVs; the native kernel rasterises triangles in UV space (one texel of dilation hides seams) and weights texels by 3D distance, so the brush is round on the surface. The image stays in memory while painted and is re-uploaded to its GPU slot after each dab; the PNG is written per stroke; undo keeps pixel snapshots. Material Preview now draws image textures in the raster viewport (textured G-buffer pipeline). Smear / Clone / Mask brushes and paint layers remain

### Phase 6: Simulation and VFX
Jolt rigid bodies · pre-fracture + activation · ballistics with slow-motion time scale · impact
effects · GPU XPBD cloth · GPU FLIP · GPU smoke/fire → OpenVDB · muzzle flash · live bake on play.

- [x] Rigid bodies on **Jolt Physics 5.7** (vendored, `cpp/src/physics.cpp`): box / sphere / capsule fitted to the object, convex hull, exact mesh for passive bodies; mass, friction, bounciness, damping, start deactivated, initial velocity; animated passives are kinematic and push active bodies. `sim/rigid.py` simulates every body together from the first frame as the timeline plays (live bake), caches each frame, interpolates sub-frames for motion blur, and starts again when anything is edited at the first frame. `rigidbody.add / remove / bake / free / apply` for agents. Frame evaluators (`anim.EVALUATORS`) let simulations drive transforms alongside keyframes
- [x] Voronoi pre-fracture (`voronoi_fracture` in `cpp/src/geometry.cpp`, `sim/fracture.py`): convex cells from bisector planes (pruned by the cell's reach), each intersected with the solid by Manifold on all cores; inside faces are tagged; coplanar triangles merge back into n-gons. Seeds fill the solid evenly or crowd around an impact point. Pieces become sleeping rigid bodies (mass split by volume) that shatter when hit: `rigidbody.fracture`. The cut faces use an interior material in a second slot (a rougher, darker copy of the object's by default, or a colour / material of your choice). Glue: pieces know their neighbours and the area they share (each seed reflected across its cut faces lands on the neighbour's); with `glue` (kPa) they are held by breakable Jolt fixed constraints that let go when it takes more than strength x area to part them, so a wall stands as one and breaks where it is hit. `rigidbody.glue_status`
- [x] Material slots per face (`core/matslots.py`): `Mesh.face_material` picks one of the object's materials per face; `material.assign` (Edit Mode's Assign button) and `material.slot_remove`. Kept through Edit Mode operations (extruded sides take the extruded face's slot), undo, modifiers and .usd files (a primvar, plus materialBind GeomSubsets for other tools). The viewport and path tracer draw one cached submesh per slot
- [x] Ballistics (`sim/ballistics.py`): rounds flown inside the rigid body world with gravity and quadratic air drag (RK2 steps, each a Jolt ray cast), so they hit bodies where they are at that instant, push them with their momentum (`impulse_scale` for drama), wake and shatter fracture pieces, stay embedded (riding along with moving bodies) and glance off at shallow angles. Other visible meshes join as ray-only scenery that bodies pass through (new Jolt layer). Fire frame, rounds, fire rate, spread, muzzle velocity, calibre, mass; exact muzzles for the built-in pistol and rifle. `scene.time_scale` slows the whole physics world (0.001 shows a pistol round leaving the barrel). Real 3D bullet models follow their rounds. Impact events (frame, position, normal, speed, energy, object). `ballistics.add / impacts`, `scene.physics_set`.
- [x] Gunshot effects (`sim/gunfx.py`, #67 / #68): a muzzle flash (fireball, flame tongues and jets, a point light fading with it, burning powder sparks, smoke) and, at every hit, sparks (more on ricochets), chips of the surface that fall and come to rest on the floor, dust and bullet holes (scrapes for ricochets) that ride along on rigid bodies. All closed-form functions of physics time and the gun's events, so they scrub, motion-blur and play in slow motion with no cache. Dust and smoke are real volumes: puffs splatted with fractal noise into a grid (`core.splat_puffs`, procedural grids in `render/volumes.py`), path tracer only (`render_only` objects are skipped by the viewport). `ballistics.effects`; `ballistics.add` adds them. Per-material looks: metal sparks, wood splinters, drywall dusts. Impact sounds come with the sound work in Phase 8
- [x] Penetration: a round pushes through what its energy allows: a material's resistance (Concrete, Brick, Wood, Drywall, Glass, Metal, Flesh, Soft; set with `ballistics.material_set`, else guessed from the object's material) times the frontal area per metre, over the thickness measured by a ray cast from inside that one body (back faces count; open surfaces are 2 mm sheets). It comes out slower and slightly deflected and flies on; entry and exit are impact events, the exit spalls and leaves a second hole. Materials also change how readily rounds ricochet
- [x] Cloth on **Jolt soft bodies** (XPBD, CPU for now; `sim/cloth.py`): a Cloth simulation makes a mesh a soft body in the rigid world, with edge, shear and dihedral bend constraints from `tension` / `bending`, per-vertex mass, damping, friction, thickness and pressure; presets Silk / Cotton / Denim / Leather / Rubber. It drapes over rigid bodies (both ways) and over Collision objects, which only cloth meets (new Jolt layer) and move when keyframed. Pins (a vertex group, weight >= 0.5) ride with the object's keyframes. Frames are cached in world space and reach the viewport, renderer and modifier stack through a deformer hook ahead of the modifiers (`modifiers.DEFORMERS`), so a Subdivision after it smooths the result and `obj.data` keeps the rest shape. `cloth.add / remove / apply`, `collision.add`; `object.add kind=GRID` takes `subdivisions` and `size`. Still to come: self-collision, deforming colliders, the GPU port (#62)
- [x] Smoke and fire (CPU for now; `cpp/src/smoke.cpp`, `sim/smoke.py`): a gas solver on a MAC grid with RK2 semi-Lagrangian velocity advection, clamped MacCormack for density / heat / fuel / flame, heat and density buoyancy along gravity, vorticity confinement, combustion (fuel above the ignition heat burns into flame, heat and soot) and a warm-started red-black SOR pressure solve on a persistent thread pool; CFL-limited steps; open or closed walls. Emitters (Smoke / Fire / both; Inflow, Outflow, Geometry; flicker noise; velocity) and obstacles are voxelized from their meshes (parity fill plus a surface shell, so planes emit) and follow their keyframes. Frames are cached compressed; the density and flame grids reach the path tracer as procedural volumes on a managed object, the flame as emission; the domain is drawn as a dashed box. `smoke.quick / domain_add / emitter_add / obstacle_add / bake / stats`. OpenVDB export (`cpp/src/vdb_write.cpp`, `smoke.export_vdb`): sparse Tree_float_5_4_3 grids, active values only, with name / class / bounding-box metadata; checked against OpenVDB in Blender 4.5 (values, transform, names, volume import). Still to come: the GPU port (#64), a viewport preview, temperature colour (blackbody)
- [x] Liquids: FLIP (CPU for now; `cpp/src/flip.cpp`, `sim/liquid.py`): particles splatted onto a MAC grid, gravity, a Jacobi-preconditioned conjugate-gradient pressure solve over the liquid cells (free surface at zero pressure, solid walls and obstacles), velocity extrapolation, FLIP/PIC blend back onto the particles, RK2 advection with obstacle push-out; CFL-limited steps; all on the shared thread pool. Liquid flows: Geometry (fill a volume at the start), Inflow (pour, with velocity), Outflow (drain); obstacles move with their keyframes. The surface is a Zhu-Bridson particle level set meshed by Manifold and Taubin-smoothed, cached per frame, shown on a managed object with a water material (viewport and path tracer). `liquid.domain_add / add / bake / stats`. Mesh voxelizing now fills closed meshes exactly (the surface shell only for open ones). Still to come: the GPU port (#63), whitewater / foam, viscosity

### Phase 7: Humans
Parametric human + auto-rig · Jolt ragdoll blend · jiggle/correctives · RVO crowds.

- [x] Parametric human (`core/humanoid.py`): height and build drive a 17-bone skeleton and a skinned mannequin built from lathed limbs; weights blend at every joint, and linear blend skinning runs natively (`core.skin`). Pose channels (`pose.<bone>`, Euler degrees about the body's axes) are keyable; `human.set / pose / pose_reset / bones`
- [x] Motion capture (`core/mocap.py`): CMU ASF/AMC clips from the bundled library or a file, retargeted onto any body (rest-direction alignment per bone, root path scaled by leg length, feet fitted to the ground, resampled to the scene rate); start, speed, loop with root carry-over, blend weight. `human.mocap_search / apply / clear / bake`
- [x] Ragdolls on Jolt (`sim/ragdoll.py`): 14 convex-hull segments joined by hinges and swing-twist cones with human limits; kinematic while following the animation, dynamic from Start, a frame or an impact (bullets or anything faster than 2 m/s); motors pull toward the animated pose by `joint_stiffness`; they land on scenery through a ragdoll-only collision layer. `human.ragdoll / ragdoll_state / ragdoll_remove`
- [x] Joint correctives and soft tissue: bent elbows, knees, shoulders and hips keep their volume (`core.preserve_volume`); the Muscle / Skin simulation (`sim/muscle.py`) adds spring jiggle on belly, chest, glutes, thighs and upper arms (following the ragdoll too) and biceps / calf bulges. `human.muscle`
- [x] Crowds (`sim/crowd.py`, `core.Crowd` in `cpp/src/human.cpp`): ORCA reciprocal avoidance with obstacle half-planes, a little per-agent jitter and a keep-right lean that break symmetric jams, and visibility-graph routing round the meshes in the way. A Crowd emitter owns its HUMAN agents (varied height, build and pace) with Wander / Go To Goal / Flee / Follow Path behaviours, smooth turning and cached frames. `crowd.set / state / clear`
- [x] Procedural walk (`core/gait.py`): walk / jog / run / sneak cycles whose phase follows the distance covered (no foot skating), with arm swing, pelvis bob and sway; drives crowd agents and humans with keyed motion (`human.walk`, the Locomotion simulation)
- [ ] Foot IK on uneven ground; crowd agents reacting to hits (ragdoll per agent); instanced agents for very large crowds

### Phase 8: Animation, film and sound
F-curves + Graph Editor · camera tools · video editor · FFmpeg output · miniaudio · DSP sound graph ·
auto-placed sim sounds · spatial audio + reverb zones.

- [x] Procedural sound effects (`cpp/src/audio.cpp`, `audio/synth.py`): layers of filtered noise bursts, falling body thumps, struck modal resonators, gliding whines, whooshes, crackle and glass shards, with soft saturation; presets for shots, explosions, ricochets, glass, footsteps, body falls, debris and an impact per material (metal, wood, glass, concrete, brick, drywall, flesh, plastic, rubber). Sound Maker: generate, preview, export WAV
- [x] Spatial mixer: sounds heard from the camera's animated path, delayed by distance at 343 m/s (Doppler falls out), inverse-distance falloff, air absorption, panning; Freeverb reverb buses for the scene and for reverb zones (`sound.reverb_zone`); WAV import (8/16/24/32-bit, float, any rate, cubic resampling); normalised 16-bit mixdown (`sound.mixdown`)
- [x] Auto-placed simulation sounds (`audio/scene_audio.py`): gunshots, bullet impacts by material and ricochets, rigid body and ragdoll collisions (contact speed; pitch by size), footsteps of crowds and walking humans (heel strikes from the gait phase); speakers and sequencer clips. `sound.events / set / speaker / synth_export / presets`
- [x] Playback in the app (Qt Multimedia): the soundtrack plays along with the timeline from the playhead; the Sound Maker plays the scene or one effect. (Qt's audio output instead of miniaudio: no new dependency)
- [x] Video files with the soundtrack (`render/video.py`): Motion-JPEG + PCM AVI written in-house (no dependencies), or MP4 / MOV / MKV (H.264 + AAC) and WebM (VP9 + Opus) piped through FFmpeg when installed (encoders probed, so old builds work). `render.video` for agents; Render ▸ Render Video (Ctrl Shift F12) renders in the non-blocking window
- [x] Graph Editor (`ui/editors/graph_editor.py`): the active object's F-curves per component with their keys; click / Shift / box select, drag to retime and change values (whole frames, Ctrl free), wheel and Ctrl-wheel zoom, middle-drag pan, Home frames all, X deletes, T sets interpolation; undoable. New interpolations: ease in / out / in-out, back, bounce, elastic. F-curve modifiers: Noise (fractal wobble with a frame range and fade: camera shake, flicker) and Cycles (loop the keys), seen by motion blur and the sound listener too. `anim.key_set / keys_move / modifier_add / modifier_remove`
- [x] Camera tools (`core/camera_tools.py`): Track To (any object aims at a target every frame, roll, shake kept on top; a transform hook so motion blur and the sound listener see it too), shake presets (handheld, walk, run, vehicle, earthquake, explosion; ranges with fades), keyed orbits round a target or point, dolly moves and dolly zooms (lens keyed so the subject keeps its size), focus pulls that follow a target. `camera.track_to / shake / orbit / dolly / focus`
- [x] Editing in the scene (`core/edit.py`): timeline markers, and camera markers that cut between cameras (one scene, several shots; `marker.add camera=...`); titles (centre, lower third, top; fades), fades from / to a colour and image strips drawn over every rendered frame (render.video, animations, render windows); the Timeline shows shots, markers and strips in lanes; saved, undoable. `marker.add / remove / list`, `edit.title / fade / image / strips / strip_remove`
- [x] DSP sound graph (`audio/sound_graph.py`, C++ `render_graph`): the Sound node tree is a synthesizer: band-limited oscillators (PolyBLEP saw / square), white / pink / brown noise, ADSR envelopes, a resonant state-variable filter (low / high / band-pass), mix, math, echo and distortion, any output modulating any input sample by sample (FM, filter sweeps), and a Simulation Event node (a strike trigger and the hit's strength). Starters: Noise Hit, Bell, Laser, Kick Drum, Wind, Engine Hum. Speakers and clips play `graph:<tree>`; `collision_sound` makes collisions use one. Node Editor: sound trees per scene, New Sound from a starter, Play. `sound.graph_new / graph_render / graph_starters`
- [ ] A full non-linear video editor (strips from several scenes and video files)

### Phase 9: Ease of use
Simple/Pro toggle · ~300 presets + guides · asset browser · top-bar search · interactive tutorial ·
icon labels · hover hints.

---

## Agent features: the user's answers (2026-12-12)

Thirty questions on what to add for AI agents. Build order starts with the ask-user popup.

**How agents work**
- Seeing: agents take screenshots or renders only when they ask (no automatic picture per step). Previews render fast and rough; full quality only at the end.
- Undo: an agent may undo its own changes from this session without asking; never yours.
- Asking: an `ask_user` tool that opens a popup in Easy3D like Claude Code's: 1–4 multiple-choice questions, an "Other" text box, optional picture previews per option. **Build first.**
- Learning: guides, each with a full worked example.
- Memory: agent notes saved per project, inside the scene file.
- One agent per scene at a time.
- When done, an agent delivers a written summary of what it did.
- Scene Check must pass (no floating, overlap or bad grips) before an agent reports done.
- Saved macros: an agent can save a named sequence of tool calls and reuse it (no Python scripts).
- Timeline summary: a text list of what each object does over time.

**People**
- Poses: keep presets, reach, look at and aim (no free-text poses).
- Two-person interactions: handshake and hug, carrying a person, fight and push (ragdoll reactions), conversation.
- Actions: sit down and stand up, open doors and climb stairs, throw and catch, drive and ride.
- Face: named expressions plus lip sync to audio.
- Character library: saved characters (body, face, clothes) added by name.
- Clothes: more pieces, cloth physics, hairstyles, accessories.
- Damage: wound decals on skin and clothes, blood particles.

**World**
- Models: always built from shapes (no downloads by agents).
- No whole-scene-from-a-sentence generator.
- Camera: named moves (follow, orbit, dolly, crane).
- Sound: the agent places each sound itself.
- Vehicles: drivable rigs with wheels, steering and suspension.
- Crowds: varied people, avoidance, groups.
- Materials: a bigger named preset library.
- Effects: fog, smoke and fire (volumetric).
- Destruction: fracture and explosions with physics.
- Export: glTF/GLB, FBX, better USD.

### A fast render engine for agents: the user's answers (2026-12-12)

A third engine besides Vulkan RT and the path tracer.
- Purpose: a fast realistic look plus analysis views for agents. No stylized looks (no toon, clay or pixel).
- Quality: basic but correct (lit materials, hard shadows), on the GPU (OpenGL / Vulkan).
- Materials: the same as the path tracer (colour, metal, roughness, textures, emission; glass shown see-through).
- Analysis views: object ID colours, depth, normals and wireframe, object names labelled on the image.
- Agents pick the engine for each render (an `engine` argument): fast while working, RT or PT for the final render.
- Renders only; the viewport doesn't switch to it.
- **Build first:** the analysis views.
