"""Download ambientCG's PBR materials, decals and atlases (all CC0) for Easy3D's material library.

    .venv\\Scripts\\python tools\\fetch_ambientcg.py                  # decals, then materials, then atlases
    .venv\\Scripts\\python tools\\fetch_ambientcg.py --types Decal --limit 20

* No API key needed (ambientcg.com/api/v2/full_json).
* Each asset's 1K-JPG zip is read in memory; only the texture maps are taken out of it (by their map
  name, never by the path stored in the zip), packed by tools/matpack.py into one
  assets/materials/ambientcg/<id>.glb (~3x smaller than the JPGs), with a 256 px <id>.webp preview.
* Decals and atlases (leaves, grass, debris...) keep their opacity as the base color alpha (cutout).
* Manifest: assets/materials/ambientcg_manifest.jsonl. Resumable; separate from the Poly Haven manifest so
  both fetchers can run at once.
"""

import argparse
import datetime as dt
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import matpack  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIB = os.path.join(ROOT, "assets", "materials")
OUT = os.path.join(LIB, "ambientcg")
MANIFEST = os.path.join(LIB, "ambientcg_manifest.jsonl")
SKIPPED = os.path.join(OUT, "skipped.jsonl")
LOG = os.path.join(OUT, "fetch.log")
API = "https://ambientcg.com/api/v2/full_json"
UA = {"User-Agent": "Easy3D-asset-fetcher/0.1 (personal dev build; material library)"}
RES = "1K-JPG"
# matpack role -> ambientCG map name in "<id>_1K-JPG_<Map>.jpg"
MAPS = {"base": "Color", "normal": "NormalGL", "roughness": "Roughness", "metalness": "Metalness",
        "ao": "AmbientOcclusion", "opacity": "Opacity", "emission": "Emission"}


def log(msg):
    line = f"[{dt.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def get(url, raw=False, tries=5):
    delay = 5.0
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=180) as r:
                return r.read() if raw else json.load(r)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            code = getattr(e, "code", None)
            if attempt + 1 < tries and (code is None or code in (429, 500, 502, 503, 504)):
                time.sleep(delay)
                delay *= 2
                continue
            raise


def read_ids(path):
    if not os.path.exists(path):
        return set()
    return {json.loads(l)["id"] for l in open(path, encoding="utf-8") if l.strip()}


def append(path, rec):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def listing(kind):
    """Every asset of one type, most popular first."""
    offset = 0
    while True:
        q = urllib.parse.urlencode({"type": kind, "sort": "popular", "limit": 100, "offset": offset,
                                    "include": "downloadData,previewData,tagData,displayData,dimensionsData"})
        page = get(f"{API}?{q}")
        found = page.get("foundAssets", [])
        yield from found
        offset += len(found)
        if not found or offset >= page.get("numberOfResults", 0):
            return


def zip_link(asset):
    # Some assets carry lists (or nothing) where most carry dicts: skip anything unexpected.
    folders = asset.get("downloadFolders") or {}
    for folder in folders.values() if isinstance(folders, dict) else []:
        cats = folder.get("downloadFiletypeCategories") if isinstance(folder, dict) else None
        zips = cats.get("zip") if isinstance(cats, dict) else None
        for d in zips.get("downloads", []) if isinstance(zips, dict) else []:
            if isinstance(d, dict) and d.get("attribute") == RES:
                return d
    return None


def extract_maps(data, asset_id, folder):
    """Take the known texture maps out of the zip by name; ignore everything else in it."""
    maps = {}
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = {os.path.basename(n): n for n in z.namelist()}
        for role, map_name in MAPS.items():
            member = names.get(f"{asset_id}_{RES}_{map_name}.jpg")
            if member:
                path = os.path.join(folder, f"{role}.jpg")
                with z.open(member) as src, open(path, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                maps[role] = path
    disp = f"{asset_id}_{RES}_Displacement.jpg" in names
    return maps, disp


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--types", default="Decal,Material,Atlas", help="comma list, in priority order")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many (0 = all)")
    args = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    have, skipped = read_ids(MANIFEST), read_ids(SKIPPED)
    log(f"start: {len(have)} ambientCG assets already, types {args.types}")
    done = 0
    for kind in args.types.split(","):
        for a in listing(kind.strip()):
            asset_id = a["assetId"]
            if asset_id in have or asset_id in skipped:
                continue
            if args.limit and done >= args.limit:
                log(f"limit reached: {len(have)} ambientCG assets")
                return
            if not re.fullmatch(r"[A-Za-z0-9_]+", asset_id):
                append(SKIPPED, {"id": asset_id, "reason": "odd id"})
                continue
            link = zip_link(a)
            if not link:
                append(SKIPPED, {"id": asset_id, "reason": f"no {RES} zip"})
                skipped.add(asset_id)
                continue
            work = os.path.join(OUT, "_download", asset_id)
            os.makedirs(work, exist_ok=True)
            try:
                data = get(link["downloadLink"], raw=True)
                maps, disp = extract_maps(data, asset_id, work)
                if "base" not in maps:
                    append(SKIPPED, {"id": asset_id, "reason": "no color map"})
                    skipped.add(asset_id)
                    continue
                packed = matpack.build(maps, os.path.join(OUT, f"{asset_id}.glb"), name=asset_id)
                thumb = None
                url = (a.get("previewImage") or {}).get("256-WEBP")
                if url:
                    try:
                        with open(os.path.join(OUT, f"{asset_id}.webp"), "wb") as f:
                            f.write(get(url, raw=True))
                        thumb = f"ambientcg/{asset_id}.webp"
                    except Exception:   # noqa: BLE001 - optional
                        pass
                rec = {"id": asset_id, "name": a.get("displayName") or asset_id, "type": kind.lower(),
                       "file": f"ambientcg/{asset_id}.glb", "thumbnail": thumb, "source": "ambientcg",
                       "license": "CC0", "author": "ambientCG", "url": a.get("shortLink"),
                       "category": a.get("displayCategory"), "tags": a.get("tags", [])[:20],
                       "creation_method": a.get("creationMethod"), "maps": sorted(maps),
                       "has_displacement": disp, "resolution": "1k",
                       # decals without an opacity map are grayscale masks (wetness, stains) to blend with
                       "decal_mode": (("cutout" if "opacity" in maps else "mask") if kind == "Decal" else None),
                       "dimensions_m": [a.get("dimensionX"), a.get("dimensionY"), a.get("dimensionZ")],
                       "bytes": packed, "original_bytes": sum(os.path.getsize(p) for p in maps.values()),
                       "download_bytes": len(data), "compressed": matpack.TAG,
                       "downloaded": dt.date.today().isoformat()}
                append(MANIFEST, rec)
                have.add(asset_id)
                done += 1
                log(f"{len(have)} [{kind}] {rec['name']} ({rec['category']}) "
                    f"{rec['original_bytes'] / 1e6:.1f} -> {packed / 1e6:.2f} MB")
            except Exception as e:   # noqa: BLE001 - log and move on
                log(f"failed {asset_id}: {e}")
            finally:
                shutil.rmtree(work, ignore_errors=True)
            time.sleep(0.5)
    log(f"finished: {len(have)} ambientCG assets")


if __name__ == "__main__":
    main()
