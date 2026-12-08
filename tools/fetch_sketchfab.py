"""Download a library of redistributable 3D models from Sketchfab for Easy3D's asset browser.

    .venv\\Scripts\\python tools\\fetch_sketchfab.py --target 3000

* Reads SKETCHFAB_API_TOKEN from the environment or the project's .env (never printed or logged).
* Only licenses that allow redistribution and commercial use: CC0, CC-BY, CC-BY-SA. The author,
  license and source URL of every model go into assets/models/manifest.jsonl, and
  assets/models/CREDITS.md is regenerated from it (CC-BY requires attribution).
* Priority: weapons and military, then gadgets, tech, tools and vehicles, then general props.
* Saves GLB (one self-contained file), compressed with gltfpack (tools/assetpack.py, ~6x smaller),
  plus a small thumbnail for the asset browser:
  assets/models/<bucket>/<name>_<uid8>.glb / .jpg
* Resumable: models already in the manifest or in skipped.jsonl are never fetched twice.
* Polite: one request at a time, backs off on HTTP 429 / 5xx, stops when free disk space gets low.
"""

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import assetpack  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "models")
MANIFEST = os.path.join(OUT, "manifest.jsonl")
SKIPPED = os.path.join(OUT, "skipped.jsonl")
LOG = os.path.join(OUT, "fetch.log")
API = "https://api.sketchfab.com/v3"
UA = {"User-Agent": "Easy3D-asset-fetcher/0.1"}
LICENSES = ["cc0", "by", "by-sa"]

# (bucket, search params). Order = priority.
SOURCES = [("weapons", {"categories": "weapons-military"})]
SOURCES += [("weapons", {"q": q}) for q in (
    "gun", "pistol", "rifle", "shotgun", "revolver", "sniper rifle", "assault rifle", "smg", "machine gun",
    "grenade", "rocket launcher", "knife", "sword", "axe", "bow", "crossbow", "ammo", "bullet", "magazine",
    "scope", "suppressor", "holster", "helmet", "body armor", "gas mask", "military crate", "ammo box",
    "flare gun", "musket", "cannon", "mine", "tank", "artillery")]
SOURCES += [("gadgets", {"categories": "electronics-gadgets"})]
SOURCES += [("gadgets", {"q": q}) for q in (
    "drone", "radio", "walkie talkie", "flashlight", "binoculars", "night vision", "camera", "phone",
    "laptop", "tablet", "headphones", "smartwatch", "gadget", "device", "remote control", "battery",
    "lantern", "compass", "gps", "keyboard", "monitor", "console", "speaker")]
SOURCES += [("tech", {"categories": "science-technology"})]
SOURCES += [("tools", {"q": q}) for q in (
    "tool", "toolbox", "wrench", "hammer", "screwdriver", "crowbar", "drill", "saw", "pliers", "workbench",
    "first aid kit", "backpack", "rope", "fire extinguisher", "generator", "jerry can")]
SOURCES += [("props", {"q": q}) for q in ("crate", "barrel", "props", "prop", "container", "sci-fi prop",
                                         "military vehicle", "robot")]
SOURCES += [("vehicles", {"categories": "cars-vehicles"})]
SOURCES += [("misc", {})]   # anything popular, so the target is always reached


def load_env():
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v)


def log(msg):
    stamp = dt.datetime.now().strftime("%H:%M:%S")
    line = f"[{stamp}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def request(url, headers=None, tries=6, raw=False, timeout=60):
    delay = 5.0
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, headers={**UA, **(headers or {})})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read() if raw else json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504) and attempt + 1 < tries:
                wait = float(e.headers.get("Retry-After") or delay)
                log(f"HTTP {e.code}, waiting {wait:.0f}s")
                time.sleep(wait)
                delay = min(delay * 2, 300)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt + 1 < tries:
                log(f"network error ({e}), retrying in {delay:.0f}s")
                time.sleep(delay)
                delay = min(delay * 2, 300)
                continue
            raise


def slug(text, n=48):
    s = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return (s or "model")[:n]


def read_ids(path, key):
    ids = set()
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            try:
                ids.add(json.loads(line)[key])
            except (ValueError, KeyError):
                pass
    return ids


def append(path, record):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def write_credits():
    rows = [json.loads(l) for l in open(MANIFEST, encoding="utf-8")] if os.path.exists(MANIFEST) else []
    with open(os.path.join(OUT, "CREDITS.md"), "w", encoding="utf-8") as f:
        f.write("# 3D model credits\n\nModels downloaded from Sketchfab under the licenses listed. "
                "CC-BY / CC-BY-SA require this attribution to ship with anything that uses them.\n\n")
        f.write("| Model | Author | License | Source |\n|---|---|---|---|\n")
        for r in rows:
            name = r["name"].replace("|", "/")
            f.write(f"| {name} | {r['author']} | {r['license']} | {r['url']} |\n")


def pick_thumb(model):
    images = (model.get("thumbnails") or {}).get("images") or []
    images = sorted(images, key=lambda i: i.get("width", 0))
    for img in images:
        if img.get("width", 0) >= 256:
            return img.get("url")
    return images[-1]["url"] if images else None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=3000)
    ap.add_argument("--max-mb", type=float, default=150.0, help="skip downloads bigger than this (before compression)")
    ap.add_argument("--min-free-gb", type=float, default=40.0, help="stop when the disk gets this full")
    ap.add_argument("--pause", type=float, default=1.0, help="seconds between models")
    args = ap.parse_args()

    load_env()
    token = os.environ.get("SKETCHFAB_API_TOKEN")
    if not token:
        sys.exit("SKETCHFAB_API_TOKEN is not set (put it in .env)")
    auth = {"Authorization": "Token " + token}
    os.makedirs(OUT, exist_ok=True)

    have = read_ids(MANIFEST, "uid")
    skipped = read_ids(SKIPPED, "uid")
    if not assetpack.available():
        sys.exit("tools/bin/gltfpack.exe is missing (see tools/assetpack.py)")
    log(f"start: {len(have)} models already, target {args.target}")

    for bucket, params in SOURCES:
        for lic in LICENSES:
            if len(have) >= args.target:
                break
            q = {"type": "models", "downloadable": "true", "sort_by": "-likeCount", "count": 24,
                 "license": lic, **params}
            url = f"{API}/search?" + urllib.parse.urlencode(q)
            label = params.get("categories") or params.get("q") or "popular"
            got_here = 0
            while url and len(have) < args.target:
                try:
                    page = request(url)
                except Exception as e:   # noqa: BLE001 - keep going with the next source
                    log(f"search failed for {label}/{lic}: {e}")
                    break
                for m in page.get("results", []):
                    uid = m["uid"]
                    if uid in have or uid in skipped:
                        continue
                    if m.get("isAgeRestricted"):
                        append(SKIPPED, {"uid": uid, "reason": "age-restricted"})
                        skipped.add(uid)
                        continue
                    if shutil.disk_usage(OUT).free < args.min_free_gb * 1e9:
                        log(f"stopping: less than {args.min_free_gb} GB free")
                        write_credits()
                        return
                    try:
                        info = request(f"{API}/models/{uid}/download", auth)
                    except urllib.error.HTTPError as e:
                        append(SKIPPED, {"uid": uid, "reason": f"download api {e.code}"})
                        skipped.add(uid)
                        continue
                    glb = info.get("glb")
                    if not glb:
                        append(SKIPPED, {"uid": uid, "reason": "no glb"})
                        skipped.add(uid)
                        continue
                    size = glb.get("size") or 0
                    if size > args.max_mb * 1e6:
                        append(SKIPPED, {"uid": uid, "reason": f"too big ({size / 1e6:.0f} MB)"})
                        skipped.add(uid)
                        continue
                    folder = os.path.join(OUT, bucket)
                    os.makedirs(folder, exist_ok=True)
                    base = f"{slug(m['name'])}_{uid[:8]}"
                    path = os.path.join(folder, base + ".glb")
                    try:
                        data = request(glb["url"], raw=True, timeout=300)
                    except Exception as e:   # noqa: BLE001
                        log(f"download failed {uid}: {e}")
                        continue
                    if data[:4] != b"glTF":
                        append(SKIPPED, {"uid": uid, "reason": "not a glb"})
                        skipped.add(uid)
                        continue
                    raw_path = path + ".raw.glb"
                    with open(raw_path, "wb") as f:
                        f.write(data)
                    try:
                        packed = assetpack.compress(raw_path, path)
                    except Exception as e:   # noqa: BLE001
                        os.remove(raw_path)
                        append(SKIPPED, {"uid": uid, "reason": f"compress failed: {e}"[:200]})
                        skipped.add(uid)
                        continue
                    os.remove(raw_path)
                    thumb = pick_thumb(m)
                    thumb_file = None
                    if thumb:
                        try:
                            with open(os.path.join(folder, base + ".jpg"), "wb") as f:
                                f.write(request(thumb, raw=True))
                            thumb_file = f"{bucket}/{base}.jpg"
                        except Exception:   # noqa: BLE001 - thumbnails are optional
                            pass
                    user = m.get("user") or {}
                    record = {
                        "uid": uid, "name": m["name"], "file": f"{bucket}/{base}.glb", "thumbnail": thumb_file,
                        "bucket": bucket, "source": label, "license": (m.get("license") or {}).get("label", lic),
                        "license_slug": lic, "author": user.get("displayName") or user.get("username"),
                        "author_url": user.get("profileUrl"), "url": m.get("viewerUrl"),
                        "faces": m.get("faceCount"), "vertices": m.get("vertexCount"),
                        "animations": m.get("animationCount"), "bytes": packed, "original_bytes": len(data),
                        "compressed": assetpack.TAG,
                        "tags": [t.get("name") for t in m.get("tags", [])][:20],
                        "categories": [c.get("name") for c in m.get("categories", [])],
                        "downloaded": dt.date.today().isoformat(),
                    }
                    append(MANIFEST, record)
                    have.add(uid)
                    got_here += 1
                    if len(have) % 25 == 0:
                        write_credits()
                    log(f"{len(have)}/{args.target} [{bucket}] {m['name'][:60]} ({len(data) / 1e6:.1f} -> {packed / 1e6:.1f} MB, {record['license']})")
                    time.sleep(args.pause)
                    if len(have) >= args.target:
                        break
                url = page.get("next")
            log(f"source done: {label} / {lic} (+{got_here})")
    write_credits()
    log(f"finished: {len(have)} models")


if __name__ == "__main__":
    main()
