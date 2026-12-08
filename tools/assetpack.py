"""Shrink downloaded models with gltfpack (meshoptimizer) so the asset library stays small on disk.

Settings (measured ~6-7x smaller on Sketchfab and Poly Haven models):
* -cc            meshopt geometry compression (EXT_meshopt_compression, high ratio)
* -tc            textures -> KTX2 / BasisU ETC1S (KHR_texture_basisu): small and GPU-native
* -tu normal     normal maps use UASTC instead, so lighting detail does not get blotchy
* -tl 1024       cap texture size at 1024 px (plenty for a viewport asset library)
* -kn            keep named nodes, so parts (slide, magazine, trigger...) stay addressable

Easy3D's glTF importer must support EXT_meshopt_compression, KHR_mesh_quantization and
KHR_texture_basisu to load these (decision #57: KTX2 is a planned texture format anyway).

The gltfpack binary lives in tools/bin/ (official v1.3 release from github.com/zeux/meshoptimizer).
"""

import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))
GLTFPACK = os.path.join(HERE, "bin", "gltfpack.exe" if os.name == "nt" else "gltfpack")
ARGS = ["-cc", "-tc", "-tu", "normal", "-tl", "1024", "-kn"]
TAG = "meshopt+ktx2 (gltfpack 1.3: -cc -tc -tu normal -tl 1024 -kn)"


def available():
    return os.path.exists(GLTFPACK)


def compress(src, dst, timeout=900, args=None):
    """Pack `src` (.glb or .gltf with its files) into a single compressed `dst` .glb. Returns its size.
    `args` replaces the default gltfpack settings (ARGS)."""
    if not available():
        raise RuntimeError(f"gltfpack not found at {GLTFPACK}")
    tmp = dst + ".part.glb"
    proc = subprocess.run([GLTFPACK, "-i", src, "-o", tmp, *(ARGS if args is None else args)], capture_output=True, text=True,
                          timeout=timeout)
    if proc.returncode != 0 or not os.path.exists(tmp):
        if os.path.exists(tmp):
            os.remove(tmp)
        raise RuntimeError(f"gltfpack failed: {(proc.stderr or proc.stdout).strip()[-300:]}")
    os.replace(tmp, dst)
    return os.path.getsize(dst)
