"""Render a named edit to the song: one graded clip per shot, then all shots joined with the music.

python -I scripts/render.py --project <folder> --edit "<edit name>" [--mode preview|master] [--end SECONDS] [--fade 3.5]
                            [--clips <dir>] [--out <file.mp4>]

preview  1920x1080 H.264, shot number burned in top-left (needs "font" in project.json), quick to check the cut.
master   full quality (project.json "master": size, codec, bitrate), no burn-in. The per-shot clips it writes
         (<clips>/NN_<name>.mp4, exactly one shot long) are what scripts/export_editors.py puts on editor timelines.
Colour: input LUT for log footage, per-clip fix, then the look LUT (project.json); non-16:9 clips are centre-cropped.
--end cuts the song (and picture) there, with picture and music fading out over the last --fade seconds.
Re-running skips clips that already exist, so delete a clip to redo it. Originals are only read.
"""
import argparse, os, subprocess, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Project, ff_path, slug  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True)
ap.add_argument("--edit", required=True)
ap.add_argument("--mode", choices=("preview", "master"), default="preview")
ap.add_argument("--end", type=float, help="song time to end at (default: end of the last shot)")
ap.add_argument("--fade", type=float, default=3.0)
ap.add_argument("--clips", help="folder for the per-shot clips (default: <project>/renders/<edit>_<mode>_clips)")
ap.add_argument("--out", help="joined video with music (default: <project>/renders/<edit>_<mode>.mp4)")
a = ap.parse_args()
P = Project(a.project)
shots = P.timed(a.edit)
end = a.end or shots[-1]["t1"]
shots = [s for s in shots if s["t0"] < end - 1e-6]
base = P.p("renders", slug(a.edit) + "_" + a.mode)
clips = os.path.abspath(a.clips or base + "_clips")
out = os.path.abspath(a.out or base + ".mp4")
os.makedirs(clips, exist_ok=True)
cfg = P.cfg.get(a.mode, {})
W, H = cfg.get("width", 1920 if a.mode == "preview" else 3840), cfg.get("height", 1080 if a.mode == "preview" else 2160)
if a.mode == "preview":
    enc = cfg.get("encoder_args", ["-c:v", "libx264", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p"])
    pix = "yuv420p"
else:
    enc = cfg.get("encoder_args", ["-c:v", "libx265", "-preset", "slow", "-crf", "14", "-pix_fmt", "yuv420p10le", "-tag:v", "hvc1"])
    pix = "yuv420p10le"
font = P.cfg.get("font")

segs = []
for s in shots:
    c, sh = s["clip"], s["shot"]
    name = os.path.splitext(c["path"].split("/")[-1])[0]
    seg = os.path.join(clips, f"{s['n']:02d}_{slug(name)}.mp4")
    segs.append(seg)
    if os.path.exists(seg):
        continue
    frames = round(min(s["t1"], end) * P.fps) - s["f0"]
    vf = P.filters(c)
    if c["w"] / c["h"] < W / H - 0.01:
        vf.append(f"crop=iw:trunc(iw*{H}/{W}/2)*2")
    elif c["w"] / c["h"] > W / H + 0.01:
        vf.append(f"crop=trunc(ih*{W}/{H}/2)*2:ih")
    vf += [f"scale={W}:{H}:flags=lanczos", f"fps={P.fps}", f"format={pix}"]
    if a.mode == "preview" and font:
        vf.append(f"drawtext=fontfile='{ff_path(P.p(font))}':text='#{sh.get('tag', s['n'])}':x=18:y=14:fontsize=26:"
                  "fontcolor=white@0.85:box=1:boxcolor=black@0.45:boxborderw=5")
    if min(s["t1"], end) > end - a.fade:
        vf.append(f"fade=t=out:st={max(0.0, end - a.fade - s['t0']):.3f}:d={a.fade}")
    cmd = [P.ffmpeg, "-nostdin", "-v", "error", "-ss", f"{sh['start']:.3f}", "-i", P.source(c), "-an",
           "-vf", ",".join(vf), "-frames:v", str(frames), *enc, "-y", seg + ".tmp.mp4"]
    subprocess.run(cmd, check=True)
    os.replace(seg + ".tmp.mp4", seg)
    print(f"clip {s['n']}/{len(shots)} {os.path.basename(seg)}", flush=True)

lst = os.path.join(clips, "_list.txt")
with open(lst, "w", encoding="utf-8") as f:
    f.writelines(f"file '{os.path.basename(x)}'\n" for x in segs)
song = P.p(P.cfg["song"])
subprocess.run([P.ffmpeg, "-nostdin", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst, "-t", f"{end}", "-i", song,
                "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-af", f"afade=t=out:st={end - a.fade}:d={a.fade}",
                "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-shortest", "-movflags", "+faststart", "-y", out], check=True)
print("DONE", out, f"{end:.2f} s,", len(shots), "shots; clips in", clips)
