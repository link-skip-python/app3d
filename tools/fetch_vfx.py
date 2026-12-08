"""Download VFX source data for Easy3D: motion capture, smoke/fire volumes and particle sprites.

    .venv\\Scripts\\python tools\\fetch_vfx.py mocap       # CMU motion capture database (~2,500 motions)
    .venv\\Scripts\\python tools\\fetch_vfx.py volumes     # OpenVDB sample explosion / fire / smoke / clouds
    .venv\\Scripts\\python tools\\fetch_vfx.py particles   # Kenney particle pack (CC0 sprites)
    .venv\\Scripts\\python tools\\fetch_vfx.py all

mocap      CMU Graphics Lab Motion Capture Database (mocap.cs.cmu.edu). Its FAQ: "The motion capture data
           may be copied, modified, or redistributed without permission." ASF skeleton + AMC motion files,
           mostly 120 fps. The 1.1 GB allasfamc.zip is repacked into one LZMA zip per subject:
           assets/mocap/cmu/<subject>.zip (<subject>.asf + <subject>_<trial>.amc). Every trial gets a
           manifest record with CMU's own description ("boxing", "walk on uneven terrain"...), so motions
           can be searched. Needs an ASF/AMC importer in Easy3D before it can drive a rig.
volumes    OpenVDB sample models (openvdb.org/download), CC-BY-4.0, (c) Contributors to the OpenVDB Project /
           Academy Software Foundation. Only the VFX volumes, not the scanned statues.
           assets/volumes/openvdb/<name>.vdb. Needs a VDB importer + volume rendering in Easy3D.
particles  Kenney Particle Pack (kenney.nl), CC0. Downloaded by hand (the site's button needs a browser),
           imported from ~/Downloads/kenney_particle-pack*.zip or --zip. Transparent PNG sprites (smoke, fire, sparks, flares,
           muzzle flashes...) for particle systems only, never as stand-ins for models.
           assets/particles/kenney/<name>.png.

Manifests: assets/mocap/manifest.jsonl, assets/volumes/manifest.jsonl, assets/particles/manifest.jsonl.
Downloaded archives are read by member name and never extracted as-is. Resumable (finished items are skipped).
"""

import argparse
import datetime as dt
import html
import io
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
UA = {"User-Agent": "Easy3D-asset-fetcher/0.1 (personal dev build; VFX library)"}
TODAY = dt.date.today().isoformat()


def log(msg):
    print(f"[{dt.datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def get(url, raw=True, tries=5, timeout=180):
    delay = 5.0
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read() if raw else json.load(r)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            code = getattr(e, "code", None)
            if attempt + 1 < tries and (code is None or code in (429, 500, 502, 503, 504)):
                time.sleep(delay)
                delay *= 2
                continue
            raise


def download(url, path, tries=5):
    """Stream a big file to disk (resumes a partial .part with a Range request)."""
    part = path + ".part"
    for attempt in range(tries):
        have = os.path.getsize(part) if os.path.exists(part) else 0
        headers = dict(UA, **({"Range": f"bytes={have}-"} if have else {}))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=300) as r:
                mode = "ab" if have and r.status == 206 else "wb"
                with open(part, mode) as f:
                    last = time.time()
                    while chunk := r.read(1 << 20):
                        f.write(chunk)
                        if time.time() - last > 30:
                            log(f"  {os.path.getsize(part) / 1e6:.0f} MB")
                            last = time.time()
            os.replace(part, path)
            return os.path.getsize(path)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt + 1 == tries:
                raise
            log(f"  download interrupted ({e}), retrying")
            time.sleep(10 * (attempt + 1))


def write_manifest(path, records):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


# ---------------------------------------------------------------- CMU mocap

CMU = "http://mocap.cs.cmu.edu"


def cmu_index():
    """{subject: (description, {trial: description})} from CMU's 'view all motions' page."""
    page = get(f"{CMU}/search.php?subjectnumber=%25&motion=%25").decode("latin-1")
    subjects, current = {}, None
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S | re.I):
        cells = [re.sub(r"\s+", " ", html.unescape(re.sub("<[^>]+>", " ", c))).strip()
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
        if not cells:
            continue
        m = re.match(r"Subject #(\d+)\s*(?:\((.*)\))?", cells[0])
        if m:
            current = int(m.group(1))
            subjects[current] = (m.group(2) or "", {})
        elif current and len(cells) >= 3 and cells[1].isdigit():
            subjects[current][1][int(cells[1])] = cells[2]
    return subjects


def fetch_mocap():
    lib = os.path.join(ASSETS, "mocap")
    out = os.path.join(lib, "cmu")
    manifest = os.path.join(lib, "manifest.jsonl")
    os.makedirs(out, exist_ok=True)
    index = cmu_index()
    log(f"mocap: CMU index has {len(index)} subjects, {sum(len(t) for _, t in index.values())} trials")
    src = os.path.join(lib, "_download", "allasfamc.zip")
    os.makedirs(os.path.dirname(src), exist_ok=True)
    if not os.path.exists(src):
        log("mocap: downloading allasfamc.zip (1.1 GB)")
        download(f"{CMU}/allasfamc.zip", src)
    records, before, after = [], 0, 0
    with zipfile.ZipFile(src) as z:
        by_subject = {}
        for info in z.infolist():
            base = os.path.basename(info.filename)
            m = re.fullmatch(r"(\d+)(?:_(\d+))?\.(asf|amc)", base, re.I)
            if m and not info.is_dir():
                by_subject.setdefault(int(m.group(1)), []).append((base, info))
        for subject in sorted(by_subject):
            dst = os.path.join(out, f"{subject:02d}.zip")
            files = by_subject[subject]
            if not os.path.exists(dst):
                with zipfile.ZipFile(dst + ".part", "w", zipfile.ZIP_LZMA) as zo:
                    for base, info in files:
                        zo.writestr(base, z.read(info))
                os.replace(dst + ".part", dst)
            size = os.path.getsize(dst)
            raw = sum(info.file_size for _, info in files)
            before += raw
            after += size
            sdesc, trials = index.get(subject, ("", {}))
            asf = next((b for b, _ in files if b.lower().endswith(".asf")), None)
            for base, info in sorted(files):
                m = re.fullmatch(r"(\d+)_(\d+)\.amc", base, re.I)
                if not m:
                    continue
                trial = int(m.group(2))
                records.append({
                    "id": f"{subject:02d}_{trial:02d}", "name": trials.get(trial) or f"subject {subject} trial {trial}",
                    "subject": subject, "trial": trial, "subject_description": sdesc,
                    "file": f"cmu/{subject:02d}.zip", "member": base, "skeleton": asf,
                    "format": "asf/amc", "fps": 120, "bytes_raw": info.file_size,
                    "source": "cmu", "license": "CMU Graphics Lab Motion Capture Database: free to copy, "
                                                "modify and redistribute",
                    "url": f"{CMU}/search.php?subjectnumber={subject}", "downloaded": TODAY})
    write_manifest(manifest, records)
    os.remove(src)
    shutil.rmtree(os.path.dirname(src), ignore_errors=True)
    log(f"mocap: {len(records)} motions from {len(by_subject)} subjects, "
        f"{before / 1e6:.0f} MB raw -> {after / 1e6:.0f} MB (LZMA)")


# ---------------------------------------------------------------- OpenVDB volumes

VDB_BASE = "https://media.githubusercontent.com/media/AcademySoftwareFoundation/openvdb-website/master/download/models"
VOLUMES = {   # file -> (name, kind)
    "explosion.vdb": ("Explosion", "fire + smoke"),
    "fire.vdb": ("Fire", "fire"),
    "smoke.vdb": ("Smoke plume", "smoke"),
    "smoke2.vdb": ("Smoke plume 2", "smoke"),
    "bunny_cloud.vdb": ("Bunny cloud", "cloud"),
    "waterfall_points.vdb": ("Waterfall particles", "points"),
}


def fetch_volumes():
    lib = os.path.join(ASSETS, "volumes")
    out = os.path.join(lib, "openvdb")
    manifest = os.path.join(lib, "manifest.jsonl")
    os.makedirs(out, exist_ok=True)
    records = []
    for fname, (name, kind) in VOLUMES.items():
        path = os.path.join(out, fname)
        if not os.path.exists(path):
            log(f"volumes: {fname}")
            download(f"{VDB_BASE}/{fname}", path)
        with open(path, "rb") as f:
            if f.read(4) != b"\x20\x42\x44\x56":   # OpenVDB magic number 0x56444220
                os.remove(path)
                raise ValueError(f"{fname} is not a VDB file (Git LFS pointer?)")
        records.append({"id": os.path.splitext(fname)[0], "name": name, "kind": kind,
                        "file": f"openvdb/{fname}", "bytes": os.path.getsize(path), "source": "openvdb",
                        "license": "CC-BY-4.0", "author": "Contributors to the OpenVDB Project",
                        "url": "https://www.openvdb.org/download/", "downloaded": TODAY})
    write_manifest(manifest, records)
    log(f"volumes: {len(records)} VDB files, {sum(r['bytes'] for r in records) / 1e6:.0f} MB")


# ---------------------------------------------------------------- Kenney particles

KENNEY_PAGE = "https://kenney.nl/assets/particle-pack"


def find_kenney_zip():
    """Kenney's download button needs a browser session, so the pack is downloaded by hand from
    KENNEY_PAGE (free, no account) and picked up from the user's Downloads folder."""
    downloads = os.path.join(os.path.expanduser("~"), "Downloads")
    hits = sorted((os.path.join(downloads, n) for n in os.listdir(downloads)
                   if re.fullmatch(r"kenney_particle[-_ ]?pack.*\.zip", n, re.I)), key=os.path.getmtime)
    return hits[-1] if hits else None


def fetch_particles(zip_path=None):
    lib = os.path.join(ASSETS, "particles")
    out = os.path.join(lib, "kenney")
    manifest = os.path.join(lib, "manifest.jsonl")
    zip_path = zip_path or find_kenney_zip()
    if not zip_path:
        raise FileNotFoundError(f"download the Particle Pack from {KENNEY_PAGE} into Downloads, then rerun")
    os.makedirs(out, exist_ok=True)
    with open(zip_path, "rb") as f:
        data = f.read()
    records = []
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        pngs = [i for i in z.infolist() if i.filename.lower().endswith(".png") and not i.is_dir()]
        transparent = [i for i in pngs if "transparent" in i.filename.lower()]
        chosen = transparent or pngs
        for info in chosen:
            base = re.sub(r"[^A-Za-z0-9_.-]+", "_", os.path.basename(info.filename)).lower()
            parent = os.path.basename(os.path.dirname(info.filename)).lower()
            if parent == "rotated" and "rotated" not in base:   # keep Rotated/ copies from colliding
                base = "rotated_" + base
            if base.startswith(("preview", "sample")):
                continue
            with open(os.path.join(out, base), "wb") as f:
                f.write(z.read(info))
            records.append({"id": os.path.splitext(base)[0], "name": os.path.splitext(base)[0].replace("_", " "),
                            "file": f"kenney/{base}", "bytes": info.file_size, "source": "kenney",
                            "license": "CC0", "author": "Kenney (kenney.nl)",
                            "url": "https://kenney.nl/assets/particle-pack", "downloaded": TODAY})
        for info in z.infolist():   # keep the pack's license file
            if os.path.basename(info.filename).lower() in ("license.txt", "license"):
                with open(os.path.join(out, "License.txt"), "wb") as f:
                    f.write(z.read(info))
    write_manifest(manifest, records)
    log(f"particles: {len(records)} sprites ({len(data) / 1e6:.1f} MB pack, "
        f"{'transparent set' if transparent else 'all PNGs'})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["mocap", "volumes", "particles", "all"])
    ap.add_argument("--zip", help="particles: path to the Kenney Particle Pack zip (default: newest in Downloads)")
    args = ap.parse_args()
    jobs = {"particles": lambda: fetch_particles(args.zip), "volumes": fetch_volumes, "mocap": fetch_mocap}
    for name, job in jobs.items():
        if args.what in (name, "all"):
            try:
                job()
            except Exception as e:   # noqa: BLE001
                log(f"{name} failed: {e}")
                if args.what != "all":
                    sys.exit(1)


if __name__ == "__main__":
    main()
