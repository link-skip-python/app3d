# Vendored C++ dependencies (decision #4)

These are copied into the repo so the C++ core builds offline and in CI with no package manager.
Update a dependency by replacing its folder and its commit below.

| Folder | Upstream | Commit | Date | License | What we keep |
|---|---|---|---|---|---|
| `Vulkan-Headers` | github.com/KhronosGroup/Vulkan-Headers | `73622037ccd882a139502ab40c5e01e73bf14808` | 2026-12-07 | Apache-2.0 OR MIT | `include/` minus the C++ `*.hpp` bindings |
| `volk` | github.com/zeux/volk | `14a0f437cd0991f7615044b0664d2fc297e95363` | 2026-12-04 | MIT | `volk.h`, `volk.c` |
| `vma` | github.com/GPUOpen-LibrariesAndSDKs/VulkanMemoryAllocator | `0f1a757da579831283413295cc7f3b47eb521c77` | 2026-10-26 | MIT | `vk_mem_alloc.h` |
| `vk-bootstrap` | github.com/charles-lunarg/vk-bootstrap | `12b136996dbe51010fceea76e2d81bb7a070c693` | 2026-11-25 | MIT | `src/*` |
| `glm` | github.com/g-truc/glm | `6f14f4792a0cde5d0cf2c910506724d61cb95834` | 2026-04-07 | MIT (Happy Bunny) | `glm/` |
| `basisu` | github.com/BinomialLLC/basis_universal | `c9891ef68870d5e9e46b4ba73a9d7be960e2a019` | 2026-12-07 | Apache-2.0 (`LICENSE`); bundled Zstd decoder BSD-3-Clause (`zstd/LICENSE`) | `transcoder/*`, `zstd/zstddeclib.c`, `zstd.h`, `zstd_errors.h`: decodes the KTX2 textures in the asset library |
| `manifold` | github.com/elalish/manifold | `5693a0bf65cd2701866366a0deece9f68021032d` | 2026-12-09 | Apache-2.0 | `include/`, `src/` (no CMake; `version.h` written from `cmake/version.h.in`: 4.1.0-alpha.0). Built serial (`MANIFOLD_PAR=-1`), no TBB / Clipper. Booleans of Phase 5 |
| `xatlas` | github.com/jpcy/xatlas | `f700c7790aaa030e794b52ba7791a05c085faf0c` | 2022-07-26 | MIT | `xatlas.cpp`, `xatlas.h`. **Patched** (marked "Easy3D patch"): polygon faces of mixed sizes read their indices at a running corner offset, and the polygon map stores corner positions, not vertex indices (upstream only worked for equal-sized faces without an index buffer) |
| `catch2` | github.com/catchorg/Catch2 | tag `v3.16.1` | 2026-10-08 | BSL-1.0 | `extras/catch_amalgamated.hpp` / `.cpp` (sha256 `f354576b…` / `51cbc6fe…`), `LICENSE.txt`. Only built with `-DEASY3D_BUILD_TESTS=ON` |

The only tool used from the Vulkan SDK is `glslangValidator`, which compiles shaders at build time
(decision #6). Vulkan itself is loaded at runtime by volk from the driver's `vulkan-1.dll`, so nothing
links against the SDK.

## GPU upscaler SDKs (decision #13, used from Phase 4)

Downloaded by hand from the vendors and trimmed to what Easy3D links or ships. The DLLs are stored with
Git LFS (see `.gitattributes`). They are loaded at runtime, only when the user picks that upscaler.

| Folder | Source | Version | License | What we keep |
|---|---|---|---|---|
| `streamline` | NVIDIA Streamline SDK (`streamline-sdk-v2.14.16.zip`) | 2.14.16 | Streamline: MIT (`license.txt`); DLSS DLLs: NVIDIA RTX SDKs license, redistributable (`bin/x64/*.license.txt`) | `include/`, `lib/x64/sl.interposer.lib`, the DLSS (`sl.dlss`, `nvngx_dlss`) and DLSS Ray Reconstruction (`sl.dlss_d`, `nvngx_dlssd`) runtime DLLs plus `sl.interposer` / `sl.common`, and the DLSS / DLSS-RR programming guides |
| `fidelityfx` | AMD FidelityFX SDK (`FidelityFX-SDK-v1.1.4.zip`) | 1.1.4 | MIT (`LICENSE.md`) | FFX API headers (`include/ffx_api`) and the prebuilt signed Vulkan DLL (`bin/amd_fidelityfx_vk.dll` + `.lib`) |
| `oidn` | Intel Open Image Denoise (`oidn-2.5.1.x64.windows.zip`, github.com/RenderKit/oidn releases) | 2.5.1 | Apache-2.0 (`LICENSE.txt`); oneTBB and others in `third-party-programs*.txt` | `include/OpenImageDenoise/`, `bin/` DLLs: core, CPU and CUDA devices, `tbb12.dll`. Loaded at runtime by `cpp/src/denoise.cpp`; nothing links against it |

Not vendored yet: Intel XeSS SDK. NVIDIA's `ngx_dlss_demo` sample was reviewed but is not needed:
Streamline already ships the DLSS runtime.
