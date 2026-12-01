"""Shared helpers: project config, clip library, edit state, ffmpeg, shot timing.

A *project folder* holds everything about one montage (the code in this repo holds none of it):
  project.json        settings (see examples/project.example.json)
  library.json        one entry per clip: id, root, path, dur, w, h, fps, place, kind, look, ai_score, desc, ...
  state.json          named edits written by the montage page: {"edits": {name: {"cut": [...], "next_tag": n}},
                      "current": name, "decisions": {"<id>": "keep"|"maybe"|"discard"}}
  song_map.json       beat grid and sections of the song (scripts/song_map.py, then sections by you or an AI)
  frames/, sheets/    thumbnails and contact sheets (scripts/scan_library.py)
Originals are only ever read.
"""
import json, os, re, shutil, subprocess

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


class Project:
    def __init__(self, folder):
        self.dir = os.path.abspath(folder)
        self.cfg = load_json(self.p("project.json"))
        if self.cfg is None:
            raise SystemExit(f"no project.json in {self.dir} (copy examples/project.example.json there)")
        self.title = self.cfg.get("title", "Montage")
        self.roots = {k: self.p(v) for k, v in self.cfg.get("roots", {}).items()}
        self.fps = int(self.cfg.get("fps", 30))
        self.ffmpeg = self.cfg.get("ffmpeg") or os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
        self.ffprobe = self.cfg.get("ffprobe") or os.environ.get("FFPROBE") or shutil.which("ffprobe") or "ffprobe"

    def p(self, *parts):
        """Path relative to the project folder (absolute paths pass through)."""
        return os.path.abspath(os.path.join(self.dir, *parts))

    # ---- library
    def library(self):
        lib = []
        for f in self.cfg.get("libraries", ["library.json"]):
            lib += load_json(self.p(f), [])
        return lib

    def by_id(self):
        return {c["id"]: c for c in self.library()}

    def source(self, clip):
        root = clip.get("root") or next(iter(self.roots))
        return os.path.join(self.roots[root], clip["path"].replace("/", os.sep))

    # ---- edits
    def state(self):
        return load_json(self.p("state.json"), {"edits": {}, "current": None, "decisions": {}})

    def cut(self, edit):
        """Live shots of a named edit: discarded shots stay in the saved cut (greyed out) and are skipped here."""
        st = self.state()
        if edit not in st["edits"]:
            raise SystemExit(f"no edit named {edit!r}; edits: {list(st['edits'])}")
        return [c for c in st["edits"][edit]["cut"] if st["decisions"].get(str(c["id"])) != "discard"]

    def timed(self, edit):
        """Shots with frame-exact timeline positions. Rounding the running total (not each length)
        keeps every cut within half a frame of where the edit puts it, so cuts stay on the beat."""
        lib, t, out = self.by_id(), 0.0, []
        for k, s in enumerate(self.cut(edit), 1):
            t0, t1 = t, t + s["len"]
            t = t1
            f0, f1 = round(t0 * self.fps), round(t1 * self.fps)
            out.append(dict(n=k, shot=s, clip=lib[s["id"]], t0=t0, t1=t1, f0=f0, frames=f1 - f0))
        return out

    # ---- colour
    def filters(self, clip):
        """ffmpeg colour chain for a clip: input LUT (log -> Rec.709) where a rule matches, a per-clip fix, then the look LUT."""
        vf = []
        for rule in self.cfg.get("input_luts", []):
            m = rule.get("match", {})
            if all(clip.get(k) == v for k, v in m.items()):
                if clip["id"] not in rule.get("skip_ids", []):
                    vf.append(f"lut3d='{ff_path(self.p(rule['lut']))}':interp=tetrahedral")
                break
        fix = self.cfg.get("clip_filters", {}).get(str(clip["id"]))
        if fix:
            vf.append(fix)
        if self.cfg.get("look_lut"):
            vf.append(f"lut3d='{ff_path(self.p(self.cfg['look_lut']))}':interp=tetrahedral")
        return vf


def ff_path(p):
    """A path usable inside an ffmpeg filter string (forward slashes, escaped drive colon)."""
    return p.replace("\\", "/").replace(":", "\\:")


def slug(t, n=50):
    return re.sub(r"[^A-Za-z0-9]+", "_", t).strip("_")[:n]


def probe(ffprobe, path):
    r = subprocess.run([ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=width,height,r_frame_rate,pix_fmt,codec_name:format=duration", "-of", "json", path],
                       capture_output=True, text=True)
    j = json.loads(r.stdout or "{}")
    s = (j.get("streams") or [{}])[0]
    num, _, den = (s.get("r_frame_rate") or "0/1").partition("/")
    return {"w": s.get("width"), "h": s.get("height"), "fps": round(int(num) / max(1, int(den or 1)), 3),
            "pix_fmt": s.get("pix_fmt"), "codec": s.get("codec_name"),
            "dur": round(float((j.get("format") or {}).get("duration") or 0), 2)}


def tc(fr, fps):
    s, f = divmod(fr, fps)
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"
