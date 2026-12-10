"""Update the bedside monitor (tools/bedside_monitor.py) from the command line.

    python tools/status.py --step "Writing the ragdoll tests"
    python tools/status.py --task "Phase 7: humans" --phase "Phase 7" \
        --plan "Rig + mocap" "Ragdoll" "Jiggle" "Crowds" --done "Rig + mocap"
    python tools/status.py --image C:/path/render.png --caption "Ragdoll hit by a ball"
    python tools/status.py --note "CI green on a6ac475"

Fields not given keep their values. Every step change is appended to .claude-status-history.jsonl
(the monitor's timeline). Both files are git-ignored.
"""

import argparse
import json
import os
import shutil
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATUS = os.path.join(ROOT, ".claude-status.json")
HISTORY = os.path.join(ROOT, ".claude-status-history.jsonl")
SHOTS = os.path.join(ROOT, ".claude-status-images")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task")
    ap.add_argument("--step")
    ap.add_argument("--phase")
    ap.add_argument("--plan", nargs="*", help="the phase's items, in order")
    ap.add_argument("--done", nargs="*", help="items now finished")
    ap.add_argument("--image", help="a picture to show (copied, so it can change later)")
    ap.add_argument("--caption")
    ap.add_argument("--note", help="a short line for the timeline")
    a = ap.parse_args()
    try:
        with open(STATUS, encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    now = time.time()
    events = []
    for key in ("task", "phase", "caption"):
        v = getattr(a, key)
        if v is not None:
            st[key] = v
    if a.step is not None and a.step != st.get("step"):
        st["step"] = a.step
        st["step_since"] = now
        events.append(("step", a.step))
    if a.plan is not None:
        st["plan"] = a.plan
        st["done"] = [d for d in st.get("done", []) if d in a.plan]
    if a.done:
        done = st.setdefault("done", [])
        for d in a.done:
            if d not in done:
                done.append(d)
                events.append(("done", d))
    if a.image:
        os.makedirs(SHOTS, exist_ok=True)
        dst = os.path.join(SHOTS, f"{int(now * 1000)}{os.path.splitext(a.image)[1] or '.png'}")
        shutil.copyfile(a.image, dst)
        st["image"] = dst
        st["image_time"] = now
        events.append(("image", a.caption or os.path.basename(a.image)))
        shots = sorted(os.listdir(SHOTS))
        for old in shots[:-20]:   # keep the last 20
            try:
                os.remove(os.path.join(SHOTS, old))
            except OSError:
                pass
    if a.note:
        events.append(("note", a.note))
    st["updated"] = now
    tmp = STATUS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=1)
    os.replace(tmp, STATUS)
    if events:
        with open(HISTORY, "a", encoding="utf-8") as f:
            for kind, text in events:
                f.write(json.dumps({"t": now, "kind": kind, "text": text}) + "\n")


if __name__ == "__main__":
    main()
