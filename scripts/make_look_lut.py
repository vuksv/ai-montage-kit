"""Bake an ffmpeg colour filter chain into a .cube 3D LUT, so the same look works in ffmpeg, Resolve and CapCut.

python -I scripts/make_look_lut.py --filter "<ffmpeg filters>" --out luts/my_look.cube [--title "My look"] [--ffmpeg PATH]

Example (a deep, saturated tropical look, meant for footage that is already Rec.709):
  --filter "vibrance=intensity=0.6,eq=contrast=1.17:gamma=0.95:saturation=1.05,colorbalance=bs=0.05:gs=0.02"
Tip: try looks on stills first, e.g. ffmpeg -ss 5 -i clip.mp4 -frames:v 1 -vf "<filters>" look_test.jpg
Only per-pixel colour filters can be baked (no blur, sharpening, vignettes or anything that depends on neighbours).
Works by running the filter over an identity Hald CLUT (64x64x64) and reading the result back. No Python packages needed.
"""
import argparse, os, shutil, struct, subprocess

ap = argparse.ArgumentParser()
ap.add_argument("--filter", required=True)
ap.add_argument("--out", required=True)
ap.add_argument("--title", default="Look")
ap.add_argument("--ffmpeg", default=os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg")
a = ap.parse_args()
LEVEL = 8                      # Hald level 8: 512x512 image = 64 steps per channel
N, SIDE = LEVEL * LEVEL, LEVEL ** 3
raw = subprocess.run([a.ffmpeg, "-v", "error", "-f", "lavfi", "-i", f"haldclutsrc=level={LEVEL}", "-frames:v", "1",
                      "-vf", f"format=rgb48le,{a.filter},format=rgb48le", "-f", "rawvideo", "-"],
                     capture_output=True, check=True).stdout
vals = struct.unpack(f"<{SIDE * SIDE * 3}H", raw[:SIDE * SIDE * 6])
os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
with open(a.out, "w", encoding="ascii", newline="\n") as f:
    f.write(f'TITLE "{a.title}"\n# ffmpeg filter: {a.filter}\nLUT_3D_SIZE {N}\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n')
    # Hald pixel order is red fastest, then green, then blue: the same order as .cube rows
    for i in range(N ** 3):
        r, g, b = vals[i * 3:i * 3 + 3]
        f.write(f"{r / 65535:.6f} {g / 65535:.6f} {b / 65535:.6f}\n")
print("wrote", a.out, f"({N}^3)")
