"""Download a library of redistributable sound effects from Freesound for Easy3D.

    .venv\\Scripts\\python tools\\fetch_freesound.py --target 500

* Reads FREESOUND_API_KEY from the environment or the project's .env (never printed or logged).
* Only CC0 and CC-BY sounds. Author, license and source URL go into assets/sounds/manifest.jsonl and
  assets/sounds/CREDITS.md (CC-BY requires attribution).
* Saves the high-quality MP3 preview (token auth only gives previews; originals need OAuth2):
  assets/sounds/<category>/<name>_<id>.mp3
* Spread over categories useful for VFX and film (guns first), best rated first. Resumable.
* Stays under Freesound's 60 requests/minute limit.
"""

import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "assets", "sounds")
MANIFEST = os.path.join(OUT, "manifest.jsonl")
LOG = os.path.join(OUT, "fetch.log")
UA = {"User-Agent": "Easy3D-asset-fetcher/0.1"}
LICENSE_FILTER = 'license:("Creative Commons 0" OR "Attribution")'

# category -> (queries, max duration in seconds). Order = priority.
CATEGORIES = {
    "guns": (["gunshot", "pistol shot", "rifle shot", "shotgun", "machine gun", "sniper shot", "silenced pistol",
              "gun reload", "gun cock", "shell casing", "dry fire"], 8),
    "impacts": (["bullet impact", "ricochet", "metal impact", "wood impact", "concrete impact", "glass break",
                 "body hit", "punch", "body fall", "debris"], 8),
    "explosions": (["explosion", "grenade explosion", "distant explosion", "fireball", "debris falling"], 15),
    "whooshes": (["whoosh", "swish", "bullet flyby", "swoosh"], 4),
    "foley": (["footsteps", "cloth rustle", "door open", "door close", "keys", "zipper", "pickup item",
               "drop metal", "paper"], 10),
    "mechanical": (["servo", "machine", "engine start", "car engine", "helicopter", "drone flying", "motor",
                    "hydraulic", "switch", "lever"], 20),
    "scifi": (["laser", "sci-fi", "energy", "power up", "power down", "teleport", "robot"], 8),
    "ui": (["ui click", "button", "beep", "notification", "error beep", "confirm"], 3),
    "nature": (["fire crackling", "wind", "rain", "thunder", "water splash", "birds"], 30),
    "ambience": (["city ambience", "forest ambience", "room tone", "crowd", "battlefield", "industrial ambience"], 30),
    "alarms": (["alarm", "siren", "warning"], 10),
}


def load_env():
    path = os.path.join(ROOT, ".env")
    if os.path.exists(path):
        for line in open(path, encoding="utf-8"):
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                os.environ.setdefault(k, v)


def log(msg):
    line = f"[{dt.datetime.now().strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(line + "\n")


_last = [0.0]


def request(url, raw=False, api=True, tries=5):
    if api:   # <= 60 requests / minute
        wait = 1.1 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    delay = 10.0
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as r:
                return r.read() if raw else json.load(r)
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503) and attempt + 1 < tries:
                log(f"HTTP {e.code}, waiting {delay:.0f}s")
                time.sleep(delay)
                delay *= 2
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt + 1 < tries:
                time.sleep(delay)
                delay *= 2
                continue
            raise


def license_label(url):
    if "zero" in url:
        return "CC0"
    m = re.search(r"licenses/([a-z-]+)/([\d.]+)", url)
    return f"CC-{m.group(1).upper()} {m.group(2)}" if m else url


def write_credits():
    rows = [json.loads(l) for l in open(MANIFEST, encoding="utf-8")] if os.path.exists(MANIFEST) else []
    with open(os.path.join(OUT, "CREDITS.md"), "w", encoding="utf-8") as f:
        f.write("# Sound credits\n\nSounds from freesound.org under the licenses listed. CC-BY requires this "
                "attribution to ship with anything that uses them.\n\n| Sound | Author | License | Source |\n"
                "|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {r['name'].replace('|', '/')} | {r['author']} | {r['license']} | {r['url']} |\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=500)
    args = ap.parse_args()
    load_env()
    key = os.environ.get("FREESOUND_API_KEY")
    if not key:
        sys.exit("FREESOUND_API_KEY is not set (put it in .env)")
    os.makedirs(OUT, exist_ok=True)

    have = set()
    if os.path.exists(MANIFEST):
        have = {json.loads(l)["id"] for l in open(MANIFEST, encoding="utf-8")}
    queries = [(cat, q, maxdur) for cat, (qs, maxdur) in CATEGORIES.items() for q in qs]
    per_query = max(3, -(-args.target // len(queries)))   # ceil
    log(f"start: {len(have)} sounds already, target {args.target}, {len(queries)} queries x {per_query}")

    rounds = 0
    while len(have) < args.target and rounds < 4:   # later rounds take more per query if needed
        rounds += 1
        for cat, q, maxdur in queries:
            if len(have) >= args.target:
                break
            params = {"query": q, "filter": f"{LICENSE_FILTER} duration:[0.1 TO {maxdur}]",
                      "fields": "id,name,license,username,duration,tags,url,previews,avg_rating,num_downloads",
                      "page_size": 50, "page": rounds, "sort": "rating_desc", "token": key}
            try:
                page = request("https://freesound.org/apiv2/search/text/?" + urllib.parse.urlencode(params))
            except urllib.error.HTTPError as e:
                if e.code == 404:   # page past the end
                    continue
                log(f"search failed for {q}: HTTP {e.code}")
                continue
            taken = 0
            for s in page.get("results", []):
                if taken >= per_query or len(have) >= args.target:
                    break
                if s["id"] in have:
                    continue
                preview = s["previews"].get("preview-hq-mp3")
                if not preview:
                    continue
                folder = os.path.join(OUT, cat)
                os.makedirs(folder, exist_ok=True)
                base = re.sub(r"[^A-Za-z0-9]+", "_", os.path.splitext(s["name"])[0]).strip("_").lower()[:48] or "sound"
                fname = f"{base}_{s['id']}.mp3"
                try:
                    data = request(preview, raw=True, api=False)
                except Exception as e:   # noqa: BLE001
                    log(f"download failed {s['id']}: {e}")
                    continue
                with open(os.path.join(folder, fname), "wb") as f:
                    f.write(data)
                rec = {"id": s["id"], "name": s["name"], "file": f"{cat}/{fname}", "category": cat, "query": q,
                       "license": license_label(s["license"]), "license_url": s["license"], "author": s["username"],
                       "url": s["url"], "duration": round(s["duration"], 3), "tags": s.get("tags", [])[:15],
                       "rating": s.get("avg_rating"), "bytes": len(data), "downloaded": dt.date.today().isoformat()}
                with open(MANIFEST, "a", encoding="utf-8") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
                have.add(s["id"])
                taken += 1
                time.sleep(0.25)
            log(f"{len(have)}/{args.target} after '{q}' (+{taken})")
    write_credits()
    log(f"finished: {len(have)} sounds")


if __name__ == "__main__":
    main()
