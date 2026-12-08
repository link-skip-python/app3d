"""Compress every model in the asset library that is not compressed yet (see tools/assetpack.py).

    .venv\\Scripts\\python tools\\compress_library.py

Rewrites assets/models/manifest.jsonl and polyhaven_manifest.jsonl in place. Poly Haven folders
(glTF + textures) become one <id>.glb with the thumbnail next to it as <id>.webp. Do not run while a
fetcher is running (both write the manifests).
"""

import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assetpack  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS = os.path.join(ROOT, "assets", "models")


def process(manifest):
    if not os.path.exists(manifest):
        return 0, 0, 0
    records = [json.loads(line) for line in open(manifest, encoding="utf-8") if line.strip()]
    before = after = count = 0
    for r in records:
        if r.get("compressed"):
            continue
        src = os.path.join(MODELS, r["file"])
        if not os.path.exists(src):
            print("missing:", r["file"])
            continue
        if r.get("source") == "polyhaven":
            folder = os.path.dirname(src)
            original = sum(os.path.getsize(os.path.join(d, f)) for d, _, fs in os.walk(folder) for f in fs)
            asset_id = r["id"]
            dst = os.path.join(MODELS, "polyhaven", f"{asset_id}.glb")
            size = assetpack.compress(src, dst)
            thumb = os.path.join(folder, "thumbnail.webp")
            if os.path.exists(thumb):
                os.replace(thumb, os.path.join(MODELS, "polyhaven", f"{asset_id}.webp"))
                r["thumbnail"] = f"polyhaven/{asset_id}.webp"
            shutil.rmtree(folder)
            r["file"] = f"polyhaven/{asset_id}.glb"
        else:
            original = os.path.getsize(src)
            raw = src + ".raw.glb"
            os.replace(src, raw)
            try:
                size = assetpack.compress(raw, src)
            except Exception:
                os.replace(raw, src)   # keep the original if packing fails
                raise
            os.remove(raw)
        r.update(bytes=size, original_bytes=original, compressed=assetpack.TAG)
        before += original
        after += size
        count += 1
        print(f"{r['name'][:50]}: {original / 1e6:.1f} -> {size / 1e6:.1f} MB")
    tmp = manifest + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, manifest)
    return count, before, after


def main():
    total = [0, 0, 0]
    for name in ("manifest.jsonl", "polyhaven_manifest.jsonl"):
        c, b, a = process(os.path.join(MODELS, name))
        total = [total[0] + c, total[1] + b, total[2] + a]
    if total[0]:
        print(f"compressed {total[0]} models: {total[1] / 1e6:.0f} MB -> {total[2] / 1e6:.0f} MB "
              f"({total[1] / max(total[2], 1):.1f}x smaller)")
    else:
        print("nothing to compress")


if __name__ == "__main__":
    main()
