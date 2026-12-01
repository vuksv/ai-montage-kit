"""Local clip review server.

Usage:  python -I server.py --root "/path/to/trip footage" [--exclude "Some folder"] [--me "Alex"] [--port 8765]

The page lets you rename clips, give them a folder, tag people and mark discards.
Nothing on disk changes until you press "Apply" in the page and confirm.
Folders are made inside each clip's day folder (e.g. Day10_.../Riding); discards go to
that day's _Cull folder. GoPro sidecars (.LRV/.THM) move and rename with their clip.
Every Apply writes moves_<time>.csv and undo_<time>.ps1 next to this script.
"""
import argparse, hashlib, json, mimetypes, os, re, shutil, subprocess, threading, time, urllib.parse
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
FFMPEG = os.environ.get("FFMPEG") or shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = os.environ.get("FFPROBE") or shutil.which("ffprobe") or "ffprobe"
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".avi", ".360"}
PHOTO_EXT = {".jpg", ".jpeg", ".png", ".heic", ".gpr", ".dng"}
SIDECAR_EXT = {".lrv", ".thm", ".wav"}
DISCARD = "_Cull"
BAD_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

ap = argparse.ArgumentParser()
ap.add_argument("--root", required=True)
ap.add_argument("--exclude", action="append", default=[], help="top-level folder to skip (repeatable)")
ap.add_argument("--day-names-from", action="append", help="folder whose DayNN_date_place subfolders give dates for share names")
ap.add_argument("--port", type=int, default=8765)
ap.add_argument("--host", default="127.0.0.1")
ap.add_argument("--title", default="Clip review", help="heading shown on the page")
ap.add_argument("--rating-keys", action="store_true", help="number keys 1-5 set star ratings instead of picking folders")
ap.add_argument("--include", help="list only paths matching this regex, e.g. DRONE for drone folders")
ap.add_argument("--only", help="list only clips tagged with (or probably showing) this person, e.g. Alex")
ap.add_argument("--me", default="Me", help="your own name in the people tags (V key, 'just me' filter)")
ap.add_argument("--share-dir", help="folder for the 'to share' export (default: next to --root, named <root>_Shared)")
ap.add_argument("--in-place", action="store_true", help="folders and _Cull are made next to each clip, not in its top-level folder")
args = ap.parse_args()
ROOT = os.path.abspath(args.root)
EXCLUDE = {x.lower() for x in args.exclude}
DAY_NAMES = {}
for _d in args.day_names_from or []:
    for _n in os.listdir(_d) if os.path.isdir(_d) else []:
        _m = re.match(r"Day(\d+)_", _n)
        if _m:
            DAY_NAMES[_m.group(1)] = _n
TAG = hashlib.sha1(ROOT.lower().encode()).hexdigest()[:8]
STATE_FILE = os.path.join(HERE, f"state_{TAG}.json")
CACHE = os.path.join(HERE, "cache", TAG)
for sub in ("thumb", "proxy"):
    os.makedirs(os.path.join(CACHE, sub), exist_ok=True)
lock = threading.RLock()
proxy_locks = {}


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    return {"root": ROOT, "folders": [], "people": [], "clips": {}, "meta": {}}


def save_state():
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(STATE, f, indent=1, ensure_ascii=False)
    os.replace(tmp, STATE_FILE)


STATE = load_state()


def rel(p):
    return os.path.relpath(p, ROOT).replace("\\", "/")


def absp(r):
    p = os.path.abspath(os.path.join(ROOT, r.replace("/", os.sep)))
    if os.path.commonpath([p, ROOT]) != ROOT:
        raise ValueError("outside root")
    return p


def scan():
    out = []
    for d, dirs, files in os.walk(ROOT):
        if d == ROOT:
            dirs[:] = [x for x in dirs if x.lower() not in EXCLUDE]
        dirs.sort()
        for fn in sorted(files):
            ext = os.path.splitext(fn)[1].lower()
            if ext in VIDEO_EXT or ext in PHOTO_EXT:
                p = os.path.join(d, fn)
                out.append((rel(p), ext, os.path.getsize(p)))
    return out


def sidecars(r):
    """GoPro low-res/thumbnail files that belong to clip r (same folder)."""
    p = absp(r)
    d, fn = os.path.split(p)
    base = os.path.splitext(fn)[0]
    names = {base.lower()}
    if len(base) == 8 and base[:2].upper() in ("GX", "GH", "GS"):
        names.add(("GL" + base[2:]).lower())
    out = []
    for x in listdir_cached(d):
        b, e = os.path.splitext(x)
        if e.lower() in SIDECAR_EXT and b.lower() in names:
            out.append(os.path.join(d, x))
    return out


_dircache = {}


def listdir_cached(d):
    """Folder listings, refreshed when the folder changes (big folders made listing O(n^2))."""
    try:
        m = os.stat(d).st_mtime_ns
    except FileNotFoundError:
        return []
    hit = _dircache.get(d)
    if hit and hit[0] == m:
        return hit[1]
    names = os.listdir(d)
    _dircache[d] = (m, names)
    return names


def shown(r, ext):
    """With --only, keep clips tagged with that person or still marked as probably/maybe them."""
    if args.include and not re.search(args.include, r, re.I):
        return False
    if not args.only:
        return True
    c = STATE["clips"].get(r) or {}
    if args.only in (c.get("people") or []):
        return True
    g = c.get("guess") or {}
    return g.get("who") == args.only and g.get("level") in ("likely", "maybe")


def lrv_for(r):
    for s in sidecars(r):
        if s.lower().endswith(".lrv"):
            return s
    return None


def probe(r):
    try:
        o = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=codec_name,width,height:format=duration", "-of", "json", absp(r)],
                           capture_output=True, text=True, timeout=60).stdout
        j = json.loads(o)
        s = (j.get("streams") or [{}])[0]
        return {"codec": s.get("codec_name"), "w": s.get("width"), "h": s.get("height"),
                "dur": round(float(j.get("format", {}).get("duration") or 0), 1)}
    except Exception as e:
        return {"err": str(e)}


def proxy_path(r):
    return os.path.join(CACHE, "proxy", hashlib.sha1(r.encode()).hexdigest() + ".mp4")


def make_proxy(r):
    out = proxy_path(r)
    with lock:
        lk = proxy_locks.setdefault(out, threading.Lock())
    with lk:
        if os.path.exists(out):
            return out
        src = absp(r)
        tmp = out + ".part.mp4"
        nv = subprocess.run([FFPROBE, "-v", "error", "-select_streams", "v", "-show_entries", "stream=index",
                             "-of", "csv=p=0", src], capture_output=True, text=True).stdout.split()
        if r.lower().endswith(".360") and len(nv) >= 2:
            # GoPro MAX: two lens streams (0 and 4), stacked so the whole sphere is visible
            cmd = [FFMPEG, "-nostdin", "-v", "error", "-hwaccel", "d3d11va", "-i", src, "-filter_complex",
                   f"[0:{nv[0]}]scale=1280:-2[a];[0:{nv[1]}]scale=1280:-2[b];[a][b]vstack,fps=30[v]",
                   "-map", "[v]", "-map", "0:1?", "-c:v", "h264_amf", "-b:v", "3M",
                   "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", "-y", tmp]
        else:
            cmd = [FFMPEG, "-nostdin", "-v", "error", "-hwaccel", "d3d11va", "-i", src,
                   "-vf", "scale='min(1280,iw)':-2,fps=30", "-map", "0:v:0", "-map", "0:a:0?",
                   "-c:v", "h264_amf", "-b:v", "3M", "-c:a", "aac", "-b:a", "96k",
                   "-movflags", "+faststart", "-y", tmp]
        subprocess.run(cmd, timeout=7200)
        if os.path.exists(tmp) and os.path.getsize(tmp) > 0:
            os.replace(tmp, out)
    return out


def thumb(r):
    out = os.path.join(CACHE, "thumb", hashlib.sha1(r.encode()).hexdigest() + ".jpg")
    if not os.path.exists(out):
        src = absp(r)
        dur = (STATE["meta"].get(r) or {}).get("dur") or 2
        t = min(3.0, dur / 3)
        lrv = lrv_for(r)
        if lrv:
            src = lrv
        if os.path.splitext(r)[1].lower() in PHOTO_EXT:
            t, src = 0, absp(r)
        seek = ["-ss", str(t)] if t else []  # -ss 0 on a JPEG makes ffmpeg write nothing
        cmd = [FFMPEG, "-nostdin", "-v", "error"] + seek + ["-i", src, "-frames:v", "1"]
        cmd += ["-map", "0:0"] if r.lower().endswith(".360") else []
        cmd += ["-vf", "scale=320:-2", "-q:v", "5", "-y", out]
        subprocess.run(cmd, timeout=120)
    return out


def photo_preview(r):
    out = os.path.join(CACHE, "thumb", hashlib.sha1(r.encode()).hexdigest() + "_big.jpg")
    if not os.path.exists(out):
        subprocess.run([FFMPEG, "-nostdin", "-v", "error", "-i", absp(r), "-frames:v", "1",
                        "-vf", "scale='min(1920,iw)':-2", "-q:v", "3", "-y", out], timeout=120)
    if not os.path.exists(out):
        return thumb(r)
    return out


def background():
    """Probe durations, make thumbnails, then pre-build .360 previews."""
    items = scan()
    for r, ext, size in items:
        if ext in VIDEO_EXT and r not in STATE["meta"]:
            m = probe(r)
            with lock:
                STATE["meta"][r] = m
    with lock:
        save_state()
    items.sort(key=lambda x: not shown(x[0], x[1]))  # the clips the page lists first
    for r, ext, size in items:
        if ext in VIDEO_EXT or ext in (".jpg", ".jpeg", ".png", ".heic"):
            try:
                thumb(r)
            except Exception:
                pass
    for r, ext, size in items:
        if ext == ".360":
            try:
                make_proxy(r)
            except Exception:
                pass


def clean_name(s):
    return BAD_CHARS.sub("_", s or "").strip().rstrip(".")


def clean_folder(s):
    parts = [clean_name(x) for x in re.split(r"[/\\]", s or "")]
    return "/".join(x for x in parts if x and x not in (".", ".."))


def day_of(r):
    if args.in_place:  # e.g. "Beach/Drone" for a clip in that folder
        d = os.path.dirname(r).replace("\\", "/")
        for f in [DISCARD] + sorted(STATE["folders"], key=len, reverse=True):  # clip already sorted: use its parent
            if d == f:
                return ""
            if d.endswith("/" + f):
                return d[: -len("/" + f)]
        return d
    return r.split("/")[0] if "/" in r else ""


def plan():
    """Moves Apply would make: list of {src, dst, side:[(src,dst)...]}."""
    moves, seen, problems = [], set(), []
    for r, ext, size in scan():
        c = STATE["clips"].get(r) or {}
        base, oext = os.path.splitext(os.path.basename(r))
        name = clean_name(c.get("name")) or base
        cur_dir = os.path.dirname(r).replace("\\", "/")
        day = day_of(r)
        if c.get("discard"):
            dst_dir = (day + "/" if day else "") + DISCARD
        elif c.get("folder"):
            dst_dir = (day + "/" if day else "") + clean_folder(c["folder"])
        else:
            dst_dir = cur_dir
        if not c.get("discard") and cur_dir.endswith("/" + DISCARD) and not c.get("folder") and c.get("discard") is False:
            dst_dir = day  # un-discarded: back to the day folder
        dst = (dst_dir + "/" if dst_dir else "") + name + oext
        if dst == r:
            continue
        side = []
        for s in sidecars(r):
            sb, se = os.path.splitext(os.path.basename(s))
            sname = name if name != base else sb
            if name != base and sb.upper().startswith("GL") and base.upper().startswith(("GX", "GH", "GS")):
                sname = name
            side.append((rel(s), (dst_dir + "/" if dst_dir else "") + sname + se))
        targets = [dst] + [d for _, d in side]
        clash = [t for t in targets if t.lower() in seen or (os.path.exists(absp(t)) and t.lower() not in
                 [x.lower() for x in [r] + [s for s, _ in side]])]
        if clash:
            problems.append({"src": r, "dst": dst, "why": "already exists: " + clash[0]})
            continue
        seen.update(t.lower() for t in targets)
        moves.append({"src": r, "dst": dst, "side": side})
    return moves, problems


def apply_moves():
    moves, problems = plan()
    stamp = time.strftime("%Y%m%d_%H%M%S")
    log = os.path.join(HERE, f"moves_{stamp}.csv")
    undo = os.path.join(HERE, f"undo_{stamp}.ps1")
    done = []
    with open(log, "w", encoding="utf-8-sig") as lf, open(undo, "w", encoding="utf-8-sig") as uf:
        lf.write("from,to\n")
        uf.write("# Puts files back where they were before Apply at %s\n" % stamp)
        for m in moves:
            pairs = [(m["src"], m["dst"])] + [tuple(x) for x in m["side"]]
            for i, (s_r, d_r) in enumerate(pairs):
                s, d = absp(s_r), absp(d_r)
                try:
                    os.makedirs(os.path.dirname(d), exist_ok=True)
                    shutil.move(s, d)  # same drive: a rename, no copy
                except Exception as e:
                    problems.append({"src": s_r, "dst": d_r, "why": str(e)})
                    if i == 0:
                        break
                    continue
                lf.write(f'"{s}","{d}"\n')
                uf.write("New-Item -ItemType Directory -Force '%s' | Out-Null; Move-Item -LiteralPath '%s' -Destination '%s'\n"
                         % (os.path.dirname(s).replace("'", "''"), d.replace("'", "''"), s.replace("'", "''")))
                if i == 0:
                    with lock:
                        c = STATE["clips"].pop(s_r, {})
                        c["orig"] = c.get("orig") or s_r

                        STATE["clips"][d_r] = c
                        for k in ("meta",):
                            if s_r in STATE[k]:
                                STATE[k][d_r] = STATE[k].pop(s_r)
                        old, new = proxy_path(s_r), proxy_path(d_r)
                        if os.path.exists(old) and not os.path.exists(new):
                            os.replace(old, new)
                    done.append(m)
    with lock:
        save_state()
    return {"done": done, "problems": problems, "log": log, "undo": undo}


SHARE_DIR = os.path.abspath(args.share_dir or os.path.join(os.path.dirname(ROOT), os.path.basename(ROOT) + "_Shared"))
CAMERA_NAME = re.compile(r"^(G[XHSLP]\d{6}|GOPR\d{4}|DJI_\d+|VID_\d+.*|IMG_\d+.*)$", re.I)


def is_shared(r, c):
    if "share" in c:
        return bool(c["share"])
    friends = [p for p in c.get("people") or [] if p.lower() != args.me.lower()]
    return bool(friends) and not c.get("discard") and not r.lower().endswith(".360")


def share_plan():
    order = {p: i for i, p in enumerate(STATE["people"])}
    items, problems, used = [], [], set()
    counters = {}
    for r, ext, size in scan():
        c = STATE["clips"].get(r) or {}
        if not is_shared(r, c):
            continue
        if ext == ".360":
            problems.append({"src": r, "why": "360 files need reframing to a normal video before sharing"})
            continue
        m = re.match(r"Day\d+_(\d{4}-\d{2}-\d{2})_?(.*)", day_of(r) or "")
        if not m:
            dm = re.search(r"Day(\d+)", os.path.basename(r))
            m = re.match(r"Day\d+_(\d{4}-\d{2}-\d{2})_?(.*)", DAY_NAMES.get(dm.group(1), "")) if dm else None
        date = m.group(1) if m else ""
        place = m.group(2).replace("-", " ").replace("_", " ") if m else ""
        people = sorted(c.get("people") or [], key=lambda p: order.get(p, 99)) or [clean_folder(c.get("folder") or "").split("/")[-1] or "clips"]
        who = " & ".join(people)
        desc = clean_name(c.get("name") or "")
        if not desc or CAMERA_NAME.match(desc):
            desc = clean_name(c.get("note") or "")
        if not desc:
            sm = re.match(r"^.*?_Day\d+_\d+_(.+)$", os.path.splitext(os.path.basename(r))[0])
            desc = sm.group(1).replace("-", " ") if sm else ""
        stem = " ".join(x for x in (date, place) if x) + " - " + who
        if desc:
            name = f"{stem} - {desc}"
        else:
            counters[stem] = counters.get(stem, 0) + 1
            name = f"{stem} - {counters[stem]:02d}"
        while (name + ext).lower() in used:
            name += "+"
        used.add((name + ext).lower())
        items.append({"src": r, "dst": name + ext.lower(), "size": size})
    return items, problems


def share_export():
    items, problems = share_plan()
    os.makedirs(SHARE_DIR, exist_ok=True)
    man_path = os.path.join(HERE, f"share_manifest_{TAG}.json")
    old = {}
    if os.path.exists(man_path):
        with open(man_path, encoding="utf-8") as f:
            old = json.load(f)
    new, made, removed = {}, 0, 0
    wanted = {i["dst"].lower() for i in items}
    for dst, src in old.items():  # only files this tool created earlier
        p = os.path.join(SHARE_DIR, dst)
        if dst.lower() not in wanted and os.path.exists(p):
            os.remove(p)  # a hard link: the original clip is untouched
            removed += 1
    for i in items:
        s, d = absp(i["src"]), os.path.join(SHARE_DIR, i["dst"])
        if os.path.exists(d):
            if os.path.samefile(s, d):
                new[i["dst"]] = i["src"]
                continue
            if i["dst"] in old:
                os.remove(d)
            else:
                problems.append({"src": i["src"], "why": "a different file already has the name " + i["dst"]})
                continue
        try:
            os.link(s, d)  # same drive: instant, uses no extra space
        except OSError:
            shutil.copy2(s, d)
        new[i["dst"]] = i["src"]
        made += 1
    with open(man_path, "w", encoding="utf-8") as f:
        json.dump(new, f, indent=1, ensure_ascii=False)
    return {"folder": SHARE_DIR, "count": len(new), "made": made, "removed": removed, "problems": problems,
            "gb": round(sum(i["size"] for i in items) / 1e9, 1)}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def send_file(self, path, ctype=None):
        size = os.path.getsize(path)
        ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                if m.group(1):
                    start = int(m.group(1))
                    if m.group(2):
                        end = min(int(m.group(2)), size - 1)
                else:
                    start = size - int(m.group(2))
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        else:
            self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        try:
            if u.path in ("/", "/index.html"):
                return self.send_file(os.path.join(HERE, "index.html"), "text/html; charset=utf-8")
            if u.path == "/api/clips":
                items = []
                with lock:
                    for r, ext, size in scan():
                        if not shown(r, ext):
                            continue
                        items.append({"path": r, "ext": ext, "size": size,
                                      "kind": "video" if ext in VIDEO_EXT else "photo",
                                      "lrv": bool(lrv_for(r)), "proxy": os.path.exists(proxy_path(r)),
                                      "meta": STATE["meta"].get(r, {}), "state": STATE["clips"].get(r, {})})
                    return self.send_json({"root": ROOT, "folders": STATE["folders"], "people": STATE["people"],
                                           "discard": DISCARD, "clips": items, "title": args.title, "me": args.me,
                                           "ratingKeys": args.rating_keys})
            if u.path == "/api/share_plan":
                items, problems = share_plan()
                return self.send_json({"folder": SHARE_DIR, "items": items, "problems": problems})
            if u.path == "/api/plan":
                moves, problems = plan()
                return self.send_json({"moves": moves, "problems": problems})
            r = q.get("p", [""])[0]
            if u.path == "/media":
                ctype = "video/mp4" if r.lower().endswith((".mp4", ".mov")) else None
                return self.send_file(absp(r), ctype)
            if u.path == "/lrv":
                return self.send_file(lrv_for(r), "video/mp4")
            if u.path == "/thumb":
                ext = os.path.splitext(r)[1].lower()
                return self.send_file(thumb(r), "image/jpeg")  # small cached copy, also for big JPGs
            if u.path == "/photo":  # full-size view of photos the browser can't show (HEIC, RAW)
                ext = os.path.splitext(r)[1].lower()
                if ext in (".jpg", ".jpeg", ".png"):
                    return self.send_file(absp(r))
                return self.send_file(photo_preview(r), "image/jpeg")
            if u.path == "/proxy":
                return self.send_file(make_proxy(r), "video/mp4")
            self.send_error(404)
        except Exception as e:
            try:
                self.send_json({"error": str(e)}, 500)
            except Exception:
                pass

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        if u.path == "/api/clip":
            with lock:
                c = STATE["clips"].setdefault(body["path"], {})
                for k in ("name", "folder", "discard", "people", "note", "reviewed", "fav", "share", "rating", "guess"):
                    if k in body:
                        c[k] = body[k]
                save_state()
            return self.send_json({"ok": True, "state": c})
        if u.path == "/api/lists":
            with lock:
                for k in ("folders", "people"):
                    if k in body:
                        fn = clean_folder if k == "folders" else clean_name
                        STATE[k] = [fn(x) for x in body[k] if fn(x)]
                save_state()
            return self.send_json({"ok": True})
        if u.path == "/api/share_export":
            if body.get("confirm") != "SHARE":
                return self.send_json({"error": "confirmation missing"}, 400)
            return self.send_json(share_export())
        if u.path == "/api/apply":
            if body.get("confirm") != "APPLY":
                return self.send_json({"error": "confirmation missing"}, 400)
            return self.send_json(apply_moves())
        self.send_error(404)


if __name__ == "__main__":
    threading.Thread(target=background, daemon=True).start()
    print(f"Clip review for {ROOT}\nOpen http://localhost:{args.port}/", flush=True)
    ThreadingHTTPServer((args.host, args.port), H).serve_forever()
