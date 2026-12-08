"""Download Poly Haven assets (all CC0) for Easy3D's asset browser: models, HDRIs and textures.

    .venv\\Scripts\\python tools\\fetch_polyhaven.py                    # models, 2k textures
    .venv\\Scripts\\python tools\\fetch_polyhaven.py --type hdris       # sky / environment maps, 2k .hdr
    .venv\\Scripts\\python tools\\fetch_polyhaven.py --type textures    # PBR materials, packed .glb
    .venv\\Scripts\\python tools\\fetch_polyhaven.py --type models --res 1k --limit 100

* No API key needed. Poly Haven asks API users to send a descriptive User-Agent, which we do.
* Every file is checked against the MD5 Poly Haven publishes.
* models:   glTF + .bin + PBR textures -> one compressed assets/models/polyhaven/<id>.glb (gltfpack,
            ~6x smaller, tools/assetpack.py). Manifest assets/models/polyhaven_manifest.jsonl.
* textures: the 1k color / normal / AO-rough-metal maps packed onto a plain square by tools/matpack.py
            into assets/materials/polyhaven/<id>.glb, so a material is one small file with KTX2 maps.
            Manifest assets/materials/polyhaven_manifest.jsonl.
* hdris:    Radiance .hdr (already RLE-compressed, ~5 MB at 2k) in assets/hdris/polyhaven/<id>.hdr.
            Manifest assets/hdris/manifest.jsonl.
* A thumbnail is kept next to each asset as <id>.webp. Each type has its own manifest, so the three
  can run at the same time. Resumable.
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assetpack  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
API = "https://api.polyhaven.com"
UA = {"User-Agent": "Easy3D-asset-fetcher/0.1 (personal dev build; asset browser library)"}

# type -> library folder (manifest paths are relative to it), manifest name, default resolution, priority
TYPES = {
    "models": ("models", "polyhaven_manifest.jsonl", "2k",
               ["weapons", "firearms", "tools", "electronics", "industrial", "props", "containers", "appliances",
                "lighting", "office", "structures", "furniture", "decorative"]),
    "textures": ("materials", "polyhaven_manifest.jsonl", "1k",   # gltfpack caps maps at 1024 anyway
                 ["metal", "concrete", "man made", "floor", "wall", "rock", "terrain", "wood", "plaster", "brick",
                  "fabric", "road", "sand", "ground"]),
    "hdris": ("hdris", "manifest.jsonl", "2k",
              ["outdoor", "skies", "urban", "industrial", "studio", "indoor", "nature"]),
}
LOG = [None]


def log(msg):
    line = f"[{dt.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG[0], "a", encoding="utf-8") as f:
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


def get_checked(f):
    data = get(f["url"], raw=True)
    if f.get("md5") and hashlib.md5(data).hexdigest() != f["md5"]:
        raise ValueError(f"checksum mismatch for {os.path.basename(f['url'])}")
    return data


def safe_rel(path):
    norm = os.path.normpath(path)
    if os.path.isabs(norm) or norm.startswith(".."):
        raise ValueError(f"unsafe path in file list: {path}")
    return norm


def pick(by_res, res):
    return by_res.get(res) or by_res.get("2k") or by_res.get("1k") or next(iter(by_res.values()), None)


def fetch_gltf(asset_id, files, res, out):
    """models / textures: download the glTF and everything it includes, pack into <out>/<id>.glb."""
    entry = (pick(files.get("gltf", {}), res) or {}).get("gltf")
    if not entry:
        return None
    folder = os.path.join(out, "_download", asset_id)
    os.makedirs(folder, exist_ok=True)
    total = 0
    for rel, f in [(os.path.basename(entry["url"]), entry)] + list(entry.get("include", {}).items()):
        path = os.path.join(folder, safe_rel(rel))
        if os.path.exists(path) and os.path.getsize(path) == f.get("size"):
            total += f["size"]
            continue
        data = get_checked(f)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".part", "wb") as fh:
            fh.write(data)
        os.replace(path + ".part", path)
        total += len(data)
    packed = assetpack.compress(os.path.join(folder, os.path.basename(entry["url"])),
                                os.path.join(out, f"{asset_id}.glb"))
    shutil.rmtree(folder)
    return f"{asset_id}.glb", total, packed, {"compressed": assetpack.TAG}


TEX_MAPS = {"base": ["Diffuse"], "normal": ["nor_gl"], "orm": ["arm"], "roughness": ["Rough"],
            "metalness": ["Metal"], "ao": ["AO"], "opacity": ["Opacity", "Alpha"]}


def fetch_texture(asset_id, files, res, out):
    """textures: download the 1k maps and pack them on a plain square (tools/matpack.py)."""
    import matpack
    folder = os.path.join(out, "_download", asset_id)
    os.makedirs(folder, exist_ok=True)
    maps, total = {}, 0
    for role, keys in TEX_MAPS.items():
        if role in ("roughness", "metalness", "ao") and "orm" in maps:
            continue   # the packed arm map already carries them
        for key in keys:
            by_fmt = pick(files.get(key, {}), res) or {}
            f = by_fmt.get("png") if role == "opacity" else (by_fmt.get("jpg") or by_fmt.get("png"))
            if f:
                data = get_checked(f)
                path = os.path.join(folder, f"{role}{os.path.splitext(f['url'])[1].lower()}")
                with open(path, "wb") as fh:
                    fh.write(data)
                maps[role] = path
                total += len(data)
                break
    if "base" not in maps:
        shutil.rmtree(folder)
        return None
    packed = matpack.build(maps, os.path.join(out, f"{asset_id}.glb"), name=asset_id)
    shutil.rmtree(folder)
    has_disp = "Displacement" in files
    return f"{asset_id}.glb", total, packed, {"compressed": matpack.TAG, "maps": sorted(maps),
                                              "has_displacement": has_disp}


def fetch_hdri(asset_id, files, res, out):
    entry = (pick(files.get("hdri", {}), res) or {}).get("hdr")
    if not entry:
        return None
    data = get_checked(entry)
    path = os.path.join(out, f"{asset_id}.hdr")
    with open(path + ".part", "wb") as fh:
        fh.write(data)
    os.replace(path + ".part", path)
    return f"{asset_id}.hdr", len(data), len(data), {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--type", default="models", choices=list(TYPES))
    ap.add_argument("--res", default=None, choices=["1k", "2k", "4k"], help="default: 2k (textures 1k)")
    ap.add_argument("--limit", type=int, default=0, help="stop after this many (0 = all)")
    args = ap.parse_args()
    lib, manifest_name, default_res, priority = TYPES[args.type]
    res = args.res or default_res
    library = os.path.join(ASSETS, lib)
    out = os.path.join(library, "polyhaven")
    manifest = os.path.join(library, manifest_name)
    os.makedirs(out, exist_ok=True)
    LOG[0] = os.path.join(out, "fetch.log" if args.type != "hdris" else "fetch_hdris.log")
    if args.type != "hdris" and not assetpack.available():
        sys.exit("tools/bin/gltfpack.exe is missing (see tools/assetpack.py)")

    have = set()
    if os.path.exists(manifest):
        have = {json.loads(l)["id"] for l in open(manifest, encoding="utf-8") if l.strip()}
    assets = get(f"{API}/assets?t={args.type}")

    def rank(info):
        cats = info.get("categories", [])
        return min([priority.index(c) for c in cats if c in priority] or [len(priority)])

    order = sorted(assets.items(), key=lambda kv: (rank(kv[1]), -kv[1].get("download_count", 0)))
    log(f"start {args.type}: {len(assets)} on Poly Haven, {len(have)} already here, {res}")
    fetch = {"hdris": fetch_hdri, "textures": fetch_texture, "models": fetch_gltf}[args.type]

    done = 0
    for asset_id, info in order:
        if asset_id in have:
            continue
        if args.limit and done >= args.limit:
            break
        try:
            got = fetch(asset_id, get(f"{API}/files/{asset_id}"), res, out)
            if not got:
                log(f"skip {asset_id}: no {args.type} file")
                continue
            name, total, packed, extra = got
            thumb = None
            if info.get("thumbnail_url"):
                try:
                    with open(os.path.join(out, f"{asset_id}.webp"), "wb") as fh:
                        fh.write(get(info["thumbnail_url"], raw=True))
                    thumb = f"polyhaven/{asset_id}.webp"
                except Exception:   # noqa: BLE001 - optional
                    pass
            rec = {"id": asset_id, "name": info.get("name", asset_id), "type": args.type,
                   "file": f"polyhaven/{name}", "thumbnail": thumb,
                   "source": "polyhaven", "license": "CC0", "author": ", ".join(info.get("authors", {}).keys()),
                   "url": f"https://polyhaven.com/a/{asset_id}", "categories": info.get("categories", []),
                   "tags": info.get("tags", []), "resolution": res, "bytes": packed, "original_bytes": total,
                   "downloaded": dt.date.today().isoformat(), **extra}
            if args.type == "models":
                rec.update(polycount=info.get("polycount"), dimensions_mm=info.get("dimensions"))
            elif args.type == "textures":
                rec.update(dimensions_mm=info.get("dimensions"))
            else:
                rec.update(whitebalance=info.get("whitebalance"), evs_cap=info.get("evs_cap"),
                           date_taken=info.get("date_taken"))
            with open(manifest, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            have.add(asset_id)
            done += 1
            log(f"{len(have)}/{len(assets)} {rec['name']} [{', '.join(rec['categories'][:2])}] "
                f"{total / 1e6:.1f} -> {packed / 1e6:.1f} MB")
        except Exception as e:   # noqa: BLE001 - log and move on
            log(f"failed {asset_id}: {e}")
        time.sleep(0.5)
    log(f"finished: {len(have)} Poly Haven {args.type}")


if __name__ == "__main__":
    main()
