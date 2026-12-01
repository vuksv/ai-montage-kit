"""Turn a rendered edit into editable projects: DaVinci Resolve (FCPXML + EDL + one-click build script) and CapCut desktop
(draft folder + installer), plus a shot list. Uses the per-shot clips from render.py --mode master; nothing is re-rendered.

python -I scripts/export_editors.py --project <folder> --edit "<edit name>" --clips <render clips dir> [--end S] [--fade 3.0]
                                    [--out <dir>]   (default: <project>/editor_projects/<edit>)

Each clip must be exactly one shot long (render.py makes them that way), so the cuts land where the edit put them,
on the song's beat grid. The timeline has the song from 0:00 with a fade at --end, and markers at song sections.
CapCut's draft format is not documented and changes between versions: the draft is a best effort. Dragging the
numbered clips onto a CapCut timeline in name order, then the song at 0:00, gives the same cut.
"""
import argparse, csv, json, os, shutil, sys, time, uuid
from fractions import Fraction as F
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Project, load_json, probe, slug, tc  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True)
ap.add_argument("--edit", required=True)
ap.add_argument("--clips", required=True, help="folder with NN_*.mp4 per-shot clips from render.py")
ap.add_argument("--end", type=float)
ap.add_argument("--fade", type=float, default=3.0)
ap.add_argument("--out")
a = ap.parse_args()
P = Project(a.project)
FPS = P.fps
shots = P.timed(a.edit)
END = a.end or shots[-1]["t1"]
shots = [s for s in shots if s["t0"] < END - 1e-6]
TOTAL = round(END * FPS)
OUT = os.path.abspath(a.out or P.p("editor_projects", slug(a.edit)))
TITLE = f"{P.title} - {a.edit}"
SMAP = load_json(P.p("song_map.json"), {}) or {}

files = sorted(f for f in os.listdir(a.clips) if f.lower().endswith(".mp4") and f[:2].isdigit())
if len(files) != len(shots):
    sys.exit(f"{len(files)} clips in {a.clips} but the edit has {len(shots)} shots up to {END:.2f} s")
W = H = None
rows = []
for s, f in zip(shots, files):
    path = os.path.abspath(os.path.join(a.clips, f))
    m = probe(P.ffprobe, path)
    W, H = W or m["w"], H or m["h"]
    fr = round(min(s["t1"], END) * FPS) - s["f0"]
    if abs(m["dur"] * FPS - fr) > 1.5 or (m["w"], m["h"]) != (W, H) or abs(m["fps"] - FPS) > 0.01:
        sys.exit(f"{f}: {m['dur']} s {m['w']}x{m['h']} {m['fps']} fps, expected {fr} frames at {W}x{H} {FPS} fps")
    sec = next((x["label"] for x in SMAP.get("sections", []) if x["start"] <= s["t0"] + 1e-6 < x["end"]), "")
    rows.append(dict(s, file=f, path=path, fr=fr, sec=sec))

os.makedirs(os.path.join(OUT, "Music"), exist_ok=True)
SONG_SRC = P.p(P.cfg["song"])
SONG = os.path.join(OUT, "Music", os.path.basename(SONG_SRC))
if not os.path.exists(SONG):
    shutil.copy2(SONG_SRC, SONG)
SONG_DUR = SMAP.get("duration") or 600

def rt(fr):
    v = F(fr, FPS)
    return f"{v.numerator}/{v.denominator}s" if v.denominator != 1 else f"{v.numerator}s"
def esc(t): return t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")
def url(p): return "file:///" + p.replace("\\", "/").lstrip("/").replace(" ", "%20")

# ---- shot list
with open(os.path.join(OUT, "Shot_List.csv"), "w", encoding="utf-8-sig", newline="") as fh:
    w = csv.writer(fh)
    w.writerow(["#", "timeline in", "song time (s)", "frames", "seconds", "section", "clip file", "original", "original in (s)", "tag", "description"])
    for r in rows:
        w.writerow([r["n"], tc(r["f0"], FPS), f"{r['t0']:.2f}", r["fr"], f"{r['fr'] / FPS:.3f}", r["sec"], r["file"],
                    r["clip"]["path"], f"{r['shot']['start']:.2f}", r["shot"].get("tag", ""), r["clip"].get("desc", "")])

# ---- Resolve
RD = os.path.join(OUT, "Resolve")
os.makedirs(RD, exist_ok=True)
with open(os.path.join(RD, "timeline.edl"), "w", encoding="utf-8", newline="\r\n") as fh:
    fh.write(f"TITLE: {TITLE}\nFCM: NON-DROP FRAME\n\n")
    for r in rows:
        fh.write(f"{r['n']:03d}  AX       V     C        {tc(0, FPS)} {tc(r['fr'], FPS)} {tc(r['f0'], FPS)} {tc(r['f0'] + r['fr'], FPS)}\n"
                 f"* FROM CLIP NAME: {r['file']}\n\n")
res = [f'<format id="r0" name="FFVideoFormat{H}p{FPS}" frameDuration="1/{FPS}s" width="{W}" height="{H}" colorSpace="1-1-1 (Rec. 709)"/>']
for r in rows:
    res.append(f'<asset id="a{r["n"]}" name="{esc(r["file"][:-4])}" start="0s" duration="{rt(r["fr"])}" hasVideo="1" format="r0" videoSources="1">'
               f'<media-rep kind="original-media" src="{url(r["path"])}"/></asset>')
sd = F(round(SONG_DUR * 48000), 48000)
res.append(f'<asset id="m1" name="{esc(os.path.basename(SONG))}" start="0s" duration="{sd.numerator}/{sd.denominator}s" hasAudio="1" audioSources="1" '
           f'audioChannels="2"><media-rep kind="original-media" src="{url(SONG)}"/></asset>')
spine, last = [], None
for r in rows:
    inner = ""
    if r["n"] == 1:
        inner += (f'<asset-clip ref="m1" lane="-1" name="Music" offset="0s" start="0s" duration="{rt(TOTAL)}" audioRole="music">'
                  f'<adjust-volume><param name="amount"><keyframeAnimation><keyframe time="{rt(TOTAL - round(a.fade * FPS))}" value="0dB"/>'
                  f'<keyframe time="{rt(TOTAL)}" value="-96dB"/></keyframeAnimation></param></adjust-volume></asset-clip>')
    if r["sec"] and r["sec"] != last:
        inner += f'<marker start="0s" duration="1/{FPS}s" value="{esc(r["sec"])}"/>'
        last = r["sec"]
    spine.append(f'<asset-clip ref="a{r["n"]}" name="{esc(r["file"][:-4])}" offset="{rt(r["f0"])}" start="0s" duration="{rt(r["fr"])}" '
                 f'format="r0" tcFormat="NDF">{inner}</asset-clip>')
xml = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n<fcpxml version="1.9">\n<resources>\n' + "\n".join(res)
       + f'\n</resources>\n<library>\n<event name="{esc(TITLE)}">\n<project name="{esc(TITLE)}">\n'
       f'<sequence format="r0" duration="{rt(TOTAL)}" tcStart="0s" tcFormat="NDF" audioLayout="stereo" audioRate="48k">\n<spine>\n'
       + "\n".join(spine) + "\n</spine>\n</sequence>\n</project>\n</event>\n</library>\n</fcpxml>\n")
open(os.path.join(RD, "timeline.fcpxml"), "w", encoding="utf-8").write(xml)
lua = open(os.path.join(HERE, "resolve_build_template.lua"), encoding="utf-8").read()
lua = (lua.replace("__DIR__", (RD + os.sep).replace("\\", "\\\\")).replace("__NAME__", TITLE.replace('"', "'"))
       .replace("__W__", str(W)).replace("__H__", str(H)).replace("__FPS__", str(FPS)))
open(os.path.join(RD, "Build Resolve project.lua"), "w", encoding="utf-8").write(lua)

# ---- CapCut desktop draft (times in microseconds)
US = 1_000_000
def us(fr): return round(fr * US / FPS)
def uid(): return str(uuid.uuid4()).upper()
DRAFT = slug(TITLE, 60)
dd = os.path.join(OUT, "CapCut", DRAFT)
os.makedirs(dd, exist_ok=True)
mats = {k: [] for k in ("videos", "audios", "speeds", "canvases", "sound_channel_mappings", "vocal_separations", "audio_fades")}
def extras(video):
    sp = {"curve_speed": None, "id": uid(), "mode": 0, "speed": 1.0, "type": "speed"}
    sc = {"audio_channel_mapping": 0, "id": uid(), "is_config_open": False, "type": ""}
    vs = {"choice": 0, "id": uid(), "production_path": "", "time_range": None, "type": "vocal_separation"}
    mats["speeds"].append(sp); mats["sound_channel_mappings"].append(sc); mats["vocal_separations"].append(vs)
    ids = [sp["id"], sc["id"], vs["id"]]
    if video:
        cv = {"album_image": "", "blur": 0.0, "color": "", "id": uid(), "image": "", "image_id": "", "image_name": "", "source_platform": 0,
              "team_id": "", "type": "canvas_color"}
        mats["canvases"].append(cv); ids.insert(1, cv["id"])
    return ids
def seg(mid, start, dur, refs, video):
    return {"cartoon": False, "clip": {"alpha": 1.0, "flip": {"horizontal": False, "vertical": False}, "rotation": 0.0, "scale": {"x": 1.0, "y": 1.0},
            "transform": {"x": 0.0, "y": 0.0}} if video else None, "common_keyframes": [], "enable_adjust": video, "enable_color_curves": True,
            "enable_color_wheels": True, "enable_lut": video, "enable_video_mask": True, "extra_material_refs": refs, "group_id": "",
            "hdr_settings": {"intensity": 1.0, "mode": 1, "nits": 1000} if video else None, "id": uid(), "intensifies_audio": False,
            "is_placeholder": False, "is_tone_modify": False, "keyframe_refs": [], "last_nonzero_volume": 1.0, "material_id": mid, "render_index": 0,
            "reverse": False, "source_timerange": {"duration": dur, "start": 0}, "speed": 1.0, "target_timerange": {"duration": dur, "start": start},
            "template_id": "", "template_scene": "default", "track_attribute": 0, "track_render_index": 0,
            "uniform_scale": {"on": True, "value": 1.0} if video else None, "visible": True, "volume": 1.0}
vsegs = []
for r in rows:
    m = {"category_name": "local", "check_flag": 63487, "crop": {"lower_left_x": 0.0, "lower_left_y": 1.0, "lower_right_x": 1.0, "lower_right_y": 1.0,
         "upper_left_x": 0.0, "upper_left_y": 0.0, "upper_right_x": 1.0, "upper_right_y": 0.0}, "crop_ratio": "free", "crop_scale": 1.0,
         "duration": us(r["fr"]), "extra_type_option": 0, "has_audio": False, "height": H, "id": uid(), "local_material_id": "", "material_id": "",
         "material_name": r["file"], "media_path": "", "path": r["path"].replace("\\", "/"), "source_platform": 0, "type": "video", "width": W}
    mats["videos"].append(m)
    vsegs.append(seg(m["id"], us(r["f0"]), us(r["fr"]), extras(True), True))
am = {"category_name": "local", "check_flag": 1, "duration": round(SONG_DUR * US), "id": uid(), "local_material_id": "", "music_id": uid(),
      "name": os.path.basename(SONG), "path": SONG.replace("\\", "/"), "source_platform": 0, "type": "extract_music", "wave_points": []}
mats["audios"].append(am)
fade = {"fade_in_duration": 0, "fade_out_duration": round(a.fade * US), "fade_type": 0, "id": uid(), "type": "audio_fade"}
mats["audio_fades"].append(fade)
aseg = seg(am["id"], 0, us(TOTAL), extras(False) + [fade["id"]], False)
for k in ("animations", "beats", "chromas", "color_curves", "effects", "filters", "flowers", "green_screens", "handwrites", "hsl", "images",
          "log_color_wheels", "loudnesses", "manual_deformations", "masks", "material_animations", "placeholders", "plugin_effects",
          "primary_color_wheels", "realtime_denoises", "shapes", "smart_crops", "stickers", "tail_leaders", "text_templates", "texts",
          "transitions", "video_effects", "video_trackings", "audio_effects"):
    mats.setdefault(k, [])
now, did = int(time.time()), uid()
plat = {"app_id": 359289, "app_source": "cc", "app_version": "5.9.0", "os": "windows"}
content = {"canvas_config": {"height": H, "ratio": "original", "width": W}, "color_space": 0,
           "config": {"adjust_max_index": 1, "attachment_info": [], "combination_max_index": 1, "export_range": None, "extract_audio_last_index": 1,
                      "lyrics_recognition_id": "", "lyrics_sync": True, "lyrics_taskinfo": [], "maintrack_adsorb": True, "material_save_mode": 0,
                      "original_sound_last_index": 1, "record_audio_last_index": 1, "sticker_max_index": 1, "subtitle_recognition_id": "",
                      "subtitle_sync": True, "subtitle_taskinfo": [], "system_font_list": [], "video_mute": False, "zoom_info_params": None},
           "cover": None, "create_time": now, "duration": us(TOTAL), "extra_info": None, "fps": float(FPS), "free_render_index_mode_on": False,
           "group_container": None, "id": did, "keyframe_graph_list": [],
           "keyframes": {k: [] for k in ("adjusts", "audios", "effects", "filters", "handwrites", "stickers", "texts", "videos")},
           "last_modified_platform": plat, "materials": mats, "mutable_config": None, "name": "", "new_version": "110.0.0", "platform": plat,
           "relationships": [], "render_index_track_mode_on": True, "retouch_cover": None, "source": "default", "static_cover_image_path": "",
           "time_marks": None, "tracks": [{"attribute": 0, "flag": 0, "id": uid(), "is_default_name": True, "name": "", "segments": vsegs, "type": "video"},
                                          {"attribute": 0, "flag": 0, "id": uid(), "is_default_name": True, "name": "", "segments": [aseg], "type": "audio"}],
           "update_time": now, "version": 360000}
for fn in ("draft_content.json", "draft_info.json"):
    json.dump(content, open(os.path.join(dd, fn), "w", encoding="utf-8"), ensure_ascii=False)
meta = {"draft_cover": "", "draft_fold_path": "", "draft_id": did, "draft_is_from_deeplink": "false", "draft_materials": [], "draft_name": DRAFT,
        "draft_removable_storage_device": "", "draft_root_path": "", "draft_segment_extra_info": [], "draft_timeline_materials_size_": 0,
        "tm_draft_create": now * US, "tm_draft_modified": now * US, "tm_draft_removed": 0, "tm_duration": us(TOTAL)}
json.dump(meta, open(os.path.join(dd, "draft_meta_info.json"), "w", encoding="utf-8"), ensure_ascii=False)
ps = open(os.path.join(HERE, "capcut_install_template.ps1"), encoding="utf-8").read().replace("__DRAFT__", DRAFT)
open(os.path.join(OUT, "CapCut", "Add to CapCut.ps1"), "w", encoding="utf-8-sig").write(ps)

print(f"{len(rows)} shots, {tc(TOTAL, FPS)} at {W}x{H} {FPS} fps -> {OUT}")
print("Resolve: copy Resolve\\Build Resolve project.lua to %APPDATA%\\Blackmagic Design\\DaVinci Resolve\\Support\\Fusion\\Scripts\\Utility,")
print("         then Workspace > Scripts > Build Resolve project. Or File > Import > Timeline > Resolve\\timeline.fcpxml.")
print("CapCut:  close CapCut, run CapCut\\Add to CapCut.ps1, reopen CapCut.")
