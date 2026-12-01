"""Index the footage: add every video under the project's roots to library.json, grab 4 thumbnails per clip and
build contact sheets for an AI (or you) to describe the clips.

python -I scripts/scan_library.py --project <folder> [--include REGEX] [--exclude REGEX] [--sheet-rows 10]

- New clips get the next free id; clips already in library.json keep their id, description and ratings.
- frames/<id:04d>_<n>.jpg: frames at 10 / 37 / 63 / 90 % of the clip (n = 0..3), used by the montage page.
- sheets/sheet_NNN.jpg + sheets/index.json: 4 frames per row, one clip per row, labelled #id and length.
  Describe them into library.json (see AGENTS.md, "Describing clips").
Originals are only read.
"""
import argparse, os, re, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Project, load_json, probe, save_json  # noqa: E402

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi"}
ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True)
ap.add_argument("--include", help="only paths matching this regex (e.g. DRONE)")
ap.add_argument("--exclude", help="skip paths matching this regex (e.g. _Cull|Proxy)")
ap.add_argument("--sheet-rows", type=int, default=10)
ap.add_argument("--library", default="library.json", help="library file to write (relative to the project)")
a = ap.parse_args()
P = Project(a.project)
LIBF = P.p(a.library)
lib = load_json(LIBF, [])
known = {(c.get("root"), c["path"]) for c in lib}
next_id = max([c["id"] for c in P.library()] + [-1]) + 1
inc = re.compile(a.include, re.I) if a.include else None
exc = re.compile(a.exclude, re.I) if a.exclude else None

added = 0
for root, base in P.roots.items():
    for d, dirs, files in os.walk(base):
        dirs.sort()
        for fn in sorted(files):
            if os.path.splitext(fn)[1].lower() not in VIDEO_EXT or fn.startswith("._"):
                continue
            rel = os.path.relpath(os.path.join(d, fn), base).replace("\\", "/")
            if (root, rel) in known or (inc and not inc.search(rel)) or (exc and exc.search(rel)):
                continue
            m = probe(P.ffprobe, os.path.join(d, fn))
            if not m["w"]:
                print("skip (no video stream):", rel)
                continue
            lib.append({"id": next_id, "root": root, "path": rel, "dur": m["dur"], "w": m["w"], "h": m["h"], "fps": m["fps"],
                        "log": False, "place": rel.split("/")[0] if "/" in rel else "", "kind": "", "look": "",
                        "ai_score": 0, "desc": "", "people": [], "stars": None})
            next_id += 1
            added += 1
            if added % 25 == 0:
                save_json(LIBF, lib)
                print(added, "clips added", flush=True)
save_json(LIBF, lib)
print(f"library: {len(lib)} clips ({added} new)")

# thumbnails
os.makedirs(P.p("frames"), exist_ok=True)
for c in lib:
    for n, frac in enumerate((.1, .37, .63, .9)):
        fp = P.p("frames", f"{c['id']:04d}_{n}.jpg")
        if not os.path.exists(fp):
            subprocess.run([P.ffmpeg, "-nostdin", "-v", "error", "-ss", f"{c['dur'] * frac:.2f}", "-i", P.source(c),
                            "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", "-y", fp])

# contact sheets
try:
    from PIL import Image, ImageDraw
except ImportError:
    sys.exit("thumbnails done; install Pillow (pip install pillow) for contact sheets")
os.makedirs(P.p("sheets"), exist_ok=True)
W, H = 320, 180
todo = [c for c in lib if not c.get("desc")]
index = {}
for s in range(0, len(todo), a.sheet_rows):
    batch = todo[s:s + a.sheet_rows]
    sheet = Image.new("RGB", (W * 4 + 80, H * len(batch)), "black")
    dr = ImageDraw.Draw(sheet)
    name = f"sheet_{s // a.sheet_rows:03d}.jpg"
    for r, c in enumerate(batch):
        for n in range(4):
            try:
                im = Image.open(P.p("frames", f"{c['id']:04d}_{n}.jpg")).convert("RGB")
                im.thumbnail((W, H))
                sheet.paste(im, (80 + n * W + (W - im.width) // 2, r * H + (H - im.height) // 2))
            except OSError:
                pass
        dr.text((6, r * H + 6), f"#{c['id']}", fill="yellow")
        dr.text((6, r * H + 24), f"{c['dur']:.0f}s", fill="white")
        index[str(c["id"])] = {"sheet": name, "row": r, "path": c["path"]}
    sheet.save(P.p("sheets", name), quality=82)
save_json(P.p("sheets", "index.json"), index)
print(f"{len(todo)} clips without a description on {len(range(0, len(todo), a.sheet_rows))} contact sheets in {P.p('sheets')}")
