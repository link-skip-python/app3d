# Easy3D

A Blender-like 3D creation suite: **Python (PySide6) UI** with a **C++ core** (pybind11) for math,
rendering and simulation. This is the skeleton: the whole interface and data model exist, and
features that still need implementing are stubs.

## Run it

```bat
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
run.bat
```

`run.bat` runs straight from `src/` on the pure-Python fallbacks. No compiler is needed.

### Build the C++ core (gives you the Vulkan viewport)

Needs a C++20 compiler (Visual Studio 2022 Build Tools), CMake, the Vulkan SDK (only its
`glslangValidator` is used, to compile shaders) and Git LFS for the upscaler DLLs
(`git lfs install` before cloning). All other C++ dependencies are vendored in `cpp/third_party`:

```bat
.venv\Scripts\pip install -e .
.venv\Scripts\easy3d
```

scikit-build-core compiles `cpp/` into `easy3d/_core*.pyd`. `core/native.py` detects it and the app
switches to the native code paths. Help ▸ About shows which core is active.

The viewport uses Vulkan 1.3 when it can (offscreen deferred renderer, GPU picking) and logs the GPU
it picked. Set `EASY3D_VIEWPORT=painter` to force the pure-Python fallback, or
`EASY3D_VK_VALIDATION=1` to turn on the Vulkan validation layers while debugging.

### Rendering

The default engine is the **Path Tracer** (Properties ▸ Render). It needs a GPU with Vulkan ray
queries (NVIDIA RTX, AMD RX 6000+, Intel Arc); elsewhere Easy3D falls back to the raster engine.
Press **Z** to Rendered shading to watch it refine in the viewport, or **F12** to render from the
scene camera (with its depth of field). World ▸ HDRI Environment loads any `.hdr` from
`assets/hdris`. `EASY3D_NO_RT=1` turns the path tracer off for testing the fallback.

Materials are node trees like Blender's (Principled BSDF with glass, subsurface scattering and clear
coat; image, noise, checker, voronoi and gradient textures; colour ramp, math, mix, mapping, normal
map and bump). Properties ▸ Material ▸ **Library…** applies one of the 2,600+ CC0 texture sets in
`assets/materials`; **Image…** puts your own picture on the base colour. Primitives come with UVs,
and imported glTF models keep their textures.

### Files

Scenes are saved as **USD** (`.usdc` binary, `.usda` text), which Blender, Houdini and usdview open
too. File ▸ Import / Export reads and writes OBJ, glTF 2.0 and USD. Unsaved work is autosaved every
2 minutes (Edit ▸ Preferences ▸ System); after a crash Easy3D offers to recover it at the next start.
Crash reports go to `%LOCALAPPDATA%\Easy3D\crashes`. In a git checkout with `gh` installed, the next
start asks whether to file them as GitHub issues with your own `gh` login.

### Tests

```bat
.venv\Scripts\pip install pytest
.venv\Scripts\python -m pytest
```

C++ (Catch2, includes headless Vulkan render tests; run from a VS developer prompt):

```bat
cmake -S . -B build-tests -G Ninja -DEASY3D_BUILD_MODULE=OFF -DEASY3D_BUILD_TESTS=ON
cmake --build build-tests && ctest --test-dir build-tests --output-on-failure
```

GitHub Actions runs both on Windows for every push (`.github/workflows/ci.yml`), with Mesa's lavapipe
standing in for a GPU.

### One .exe

```bat
.venv\Scripts\pip install -e .[package]
.venv\Scripts\pyinstaller packaging\easy3d.spec
```

## Controls (Blender-like, left-click select)

| Input | Action |
|---|---|
| Hold **Right Mouse** + drag / **Middle Mouse** drag | Orbit |
| Shift + Middle/Right drag | Pan |
| Wheel, Ctrl + Middle drag | Zoom |
| Hold **Right Mouse** + **W A S D**, Q / E | Fly through the scene (drag looks around; Shift faster, wheel sets speed) |
| Left click / Shift+click / Left drag | Select / extend / box select |
| Right click (no drag) | Context menu |
| **G R S**, then **X Y Z** | Move / rotate / scale, constrained to an axis. LMB or Enter confirms, RMB or Esc cancels |
| Tab | Object ↔ Edit Mode |
| Shift+A | Add menu |
| X / Delete, Shift+D, A, Alt+A, H, Alt+H | Delete, duplicate, select all, deselect, hide, reveal |
| Z | Cycle shading (Solid → Material Preview → Rendered) |
| Numpad 1 3 7 5 . / Home | Views, ortho toggle, frame selected / all |
| T | Toggle tool shelf |
| F3 | Operator search |
| F12 | Render image |
| Space | Play / pause |

## Layout (fixed)

The 3D viewport (header, tool shelf, nav gizmo) sits in the middle. The Outliner and Properties
(Render, Output, Scene, World, Object, Modifiers, Particles, Physics, Constraints, Data, Material,
Texture) are on the right. The bottom is a tabbed area with Timeline, Node Editor
(Shader/Geometry/Sound/Compositor), UV / Image, Sound Maker, Simulations and Info.

## Project map

```
src/easy3d/
  core/        mathutils, scene, context, operators (+ ops_builtin), keymap, events, log, stub, native
  render/      engine interface, device (shared Vulkan device + mesh cache), pathtracer, raster (stub)
  sim/         physics (rigid/soft/cloth/collision/force field), fluids, particles+hair,
               gunshot (ballistics, fracture, muzzle flash), human (ragdoll, muscle, crowd, walk/IK)
  audio/       synth (procedural SFX), sequencer (tracks + clips)
  materials/   material, node trees + node catalogue
  addons/      add-on loader + hello_world example
  ui/          app, main_window, theme, widgets, menus, dialogs, status_bar
    viewport/  viewport (QPainter fallback renderer), camera, modal transforms, gizmos, header, toolbar
    editors/   outliner, properties, timeline, node_editor, uv_editor, sound_editor, sim_editor, info_log
cpp/           math, mesh, Vulkan viewport + path tracer, .hdr loader, solvers, synth, pybind11 bindings
```

## Filling in the stubs

* Search for **`TODO(impl)`**. Every placeholder is marked.
* Stub operators live at the bottom of `core/ops_builtin.py`. To replace one, register an operator
  with the same id using `@operator("wm.save", "Save")`.
* A stub reports `"<Feature>: not implemented yet"` in the status bar and the Info log
  (`core/stub.py`). Menu entries marked **•** are stubs.
* New simulation settings: add a line to a class's `settings_schema`. The Properties UI builds itself
  from it.
* Add-ons: add a package with `ADDON_INFO`, `register(api)` and `unregister(api)` to
  `src/easy3d/addons/` or `%APPDATA%\Easy3D\addons\`.

### Main next steps

1. **GL viewport**: back `Viewport` with a `QOpenGLWidget` and draw via `_core.RasterEngine.view_draw`
   (adds a depth buffer and speed, and replaces the QPainter fallback).
2. **Undo stack** and **file save/load**.
3. **Edit Mode operators** (extrude, bevel, loop cut...) on a proper mesh topology in C++.
4. **Solvers** in `cpp/include/easy3d/solvers.hpp`; denoising and node-based materials for the path tracer.
