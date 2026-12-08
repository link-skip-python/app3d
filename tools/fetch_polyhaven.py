"""Download Poly Haven's 3D models (all CC0) for Easy3D's asset browser.

    .venv\\Scripts\\python tools\\fetch_polyhaven.py              # every model, 2k textures
    .venv\\Scripts\\python tools\\fetch_polyhaven.py --res 1k --limit 100

* No API key needed. Poly Haven asks API users to send a descriptive User-Agent, which we do.
* Each model's glTF + .bin + PBR textures are downloaded to a temp folder (every file checked
  against the MD5 Poly Haven publishes), packed with gltfpack into one compressed
  assets/models/polyhaven/<id>.glb (~6x smaller, tools/assetpack.py), then the originals are deleted.
  A thumbnail is kept next to it as <id>.webp.
* Useful categories first (weapons, tools, electronics, industrial, props, containers, ...).
* Manifest: assets/models/polyhaven_manifest.jsonl (separate from the Sketchfab manifest so both
  fetchers can run at the same time). Resumable.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import time
import urllib.error
import shutil
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assetpack  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "models", "polyhaven")
MANIFEST = os.path.join(ROOT, "assets", "models", "polyhaven_manifest.jsonl")
LOG = os.path.join(OUT, "fetch.log")
API = "https://api.polyhaven.com"
UA = {"User-Agent": "Easy3D-asset-fetcher/0.1 (personal dev build; asset browser library)"}
PRIORITY = ["weapons", "firearms", "tools", "electronics", "industrial", "props", "containers", "appliances",
            "lighting", "office", "structures", "furniture", "decorative"]


def log(msg):
    line = f"[{dt.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def get(url, raw=False, tries=5):
    delay = 5.0
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
                return r.read() if raw else json.load(r)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            code = getattr(e, "code", None)
            if attempt + 1 < tries and (code is None or code in (429, 500, 502, 503, 504)):
                time.sleep(delay)
                delay *= 2
                continue
            raise


def rank(info):
    cats = info.get("categories", [])
    return min([PRIORITY.index(c) for c in cats if c in PRIORITY] or [len(PRIORITY)])


def safe_rel(path):
    norm = os.path.normpath(path)
    if os.path.isabs(norm) or norm.startswith(".."):
        raise ValueError(f"unsafe path in file list: {path}")
    return norm


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--res", default="2k", choices=["1k", "2k", "4k"])
    ap.add_argument("--limit", type=int, default=0, help="stop after this many (0 = all)")
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    if not assetpack.available():
        sys.exit("tools/bin/gltfpack.exe is missing (see tools/assetpack.py)")

    have = set()
    if os.path.exists(MANIFEST):
        have = {json.loads(l)["id"] for l in open(MANIFEST, encoding="utf-8")}
    assets = get(f"{API}/assets?t=models")
    order = sorted(assets.items(), key=lambda kv: (rank(kv[1]), -kv[1].get("download_count", 0)))
    log(f"start: {len(assets)} models on Poly Haven, {len(have)} already here")

    done = 0
    for asset_id, info in order:
        if asset_id in have:
            continue
        if args.limit and done >= args.limit:
            break
        try:
            files = get(f"{API}/files/{asset_id}")
            gl = files.get("gltf", {})
            entry = (gl.get(args.res) or gl.get("2k") or gl.get("1k") or next(iter(gl.values()), {})).get("gltf")
            if not entry:
                log(f"skip {asset_id}: no glTF")
                continue
            folder = os.path.join(OUT, "_download", asset_id)
            os.makedirs(folder, exist_ok=True)
            items = [(os.path.basename(entry["url"]), entry)] + list(entry.get("include", {}).items())
            total = 0
            for rel, f in items:
                rel = safe_rel(rel)
                path = os.path.join(folder, rel)
                if os.path.exists(path) and os.path.getsize(path) == f.get("size"):
                    total += f["size"]
                    continue
                data = get(f["url"], raw=True)
                if f.get("md5") and hashlib.md5(data).hexdigest() != f["md5"]:
                    raise ValueError(f"checksum mismatch for {rel}")
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path + ".part", "wb") as fh:
                    fh.write(data)
                os.replace(path + ".part", path)
                total += len(data)
            packed = assetpack.compress(os.path.join(folder, os.path.basename(entry["url"])),
                                        os.path.join(OUT, f"{asset_id}.glb"))
            shutil.rmtree(folder)
            thumb = None
            if info.get("thumbnail_url"):
                try:
                    with open(os.path.join(OUT, f"{asset_id}.webp"), "wb") as fh:
                        fh.write(get(info["thumbnail_url"], raw=True))
                    thumb = f"polyhaven/{asset_id}.webp"
                except Exception:   # noqa: BLE001 - optional
                    pass
            rec = {"id": asset_id, "name": info.get("name", asset_id),
                   "file": f"polyhaven/{asset_id}.glb", "thumbnail": thumb,
                   "source": "polyhaven", "license": "CC0", "author": ", ".join(info.get("authors", {}).keys()),
                   "url": f"https://polyhaven.com/a/{asset_id}", "categories": info.get("categories", []),
                   "tags": info.get("tags", []), "polycount": info.get("polycount"),
                   "dimensions_mm": info.get("dimensions"), "resolution": args.res, "bytes": packed,
                   "original_bytes": total, "compressed": assetpack.TAG,
                   "downloaded": dt.date.today().isoformat()}
            with open(MANIFEST, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            have.add(asset_id)
            done += 1
            log(f"{len(have)}/{len(assets)} {rec['name']} [{', '.join(rec['categories'][:2])}] {total / 1e6:.1f} -> {packed / 1e6:.1f} MB")
        except Exception as e:   # noqa: BLE001 - log and move on
            log(f"failed {asset_id}: {e}")
        time.sleep(0.5)
    log(f"finished: {len(have)} Poly Haven models")


if __name__ == "__main__":
    main()
