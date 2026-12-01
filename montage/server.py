"""Montage builder: play every clip in the library, keep/maybe/discard, set in/out points, build and reorder named edits.

Run:  python -I montage/server.py --project "<project folder>" [--port 8768]   then open http://localhost:8768/
Reads  <project>/project.json, the library files it lists, and <project>/frames/<id:04d>_<n>.jpg thumbnails.
Saves  <project>/state.json on every change:
       {"edits": {name: {"cut": [{"id", "start", "len", "tag"}], "next_tag": n}}, "current": name, "decisions": {...}}.
       All named edits share one set of keep/maybe/discard decisions.
Decisions are "keep", "maybe" or "discard". A discarded shot stays in "cut" (greyed out on the page, so it can be
restored), so anything that renders or exports MUST skip cut entries whose decision is "discard".
The server keeps the state in memory: stop it before a script or an AI edits state.json directly.
Originals are only read, never changed.
"""
import argparse, json, os, re, sys, threading
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "scripts"))
from common import Project, save_json  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True, help="project folder with project.json")
ap.add_argument("--port", type=int, default=8768)
args = ap.parse_args()
PRJ = Project(args.project)
LIB = [c for c in PRJ.library() if not c.get("hidden")]
BY_ID = {c["id"]: c for c in LIB}
STATE_FILE = PRJ.p("state.json")
LOCK = threading.Lock()


def load_state():
    st = PRJ.state()
    if not st.get("edits"):
        st = {"edits": {"Base cut": {"cut": [], "next_tag": 1}}, "current": "Base cut", "decisions": st.get("decisions", {})}
    if st.get("current") not in st["edits"]:
        st["current"] = next(iter(st["edits"]))
    return st


def ensure_tags(e):
    """Every cut entry keeps a permanent shot number ("tag"); numbers are never reused."""
    nt = max([int(e.get("next_tag") or 1)] + [int(c["tag"]) + 1 for c in e["cut"] if c.get("tag")])
    for c in e["cut"]:
        if not c.get("tag"):
            c["tag"] = nt
            nt += 1
    e["next_tag"] = nt
    return e


STATE = load_state()
for _e in STATE["edits"].values():
    ensure_tags(_e)


def cur():
    return STATE["edits"][STATE["current"]]


def view():
    e = cur()
    return {"cut": e["cut"], "next_tag": e.get("next_tag", 1), "decisions": STATE["decisions"],
            "edits": list(STATE["edits"].keys()), "current": STATE["current"]}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send_bytes(self, body, ctype, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path, ctype):
        if not os.path.isfile(path):
            return self.send_bytes(b"not found", "text/plain", 404)
        size = os.path.getsize(path)
        start, end = 0, size - 1
        m = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
        if m:
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            elif m.group(2):
                start = max(0, size - int(m.group(2)))
        length = end - start + 1
        self.send_response(206 if m else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if m:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
            pass

    def do_GET(self):
        p = self.path.split("?")[0]
        if p == "/":
            return self.send_file(os.path.join(HERE, "index.html"), "text/html; charset=utf-8")
        if p == "/api/data":
            with LOCK:
                body = json.dumps({"title": PRJ.title, "library": LIB, "state": view()}, ensure_ascii=False).encode("utf-8")
            return self.send_bytes(body, "application/json")
        m = re.match(r"^/frames/(\d{4,}_\d)\.jpg$", p)
        if m:
            return self.send_file(PRJ.p("frames", m.group(1) + ".jpg"), "image/jpeg")
        m = re.match(r"^/raw/(\d+)$", p)
        if m and int(m.group(1)) in BY_ID:
            c = BY_ID[int(m.group(1))]
            ctype = "video/quicktime" if c["path"].lower().endswith(".mov") else "video/mp4"
            return self.send_file(PRJ.source(c), ctype)
        self.send_bytes(b"not found", "text/plain", 404)

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        if self.path == "/api/edit":
            return self.edit_action(data)
        if self.path != "/api/state":
            return self.send_bytes(b"not found", "text/plain", 404)
        cut = [{"id": int(c["id"]), "start": round(float(c["start"]), 2), "len": round(float(c["len"]), 2),
                "tag": int(c.get("tag") or 0)}
               for c in data.get("cut", []) if int(c["id"]) in BY_ID]
        dec = {str(k): v for k, v in data.get("decisions", {}).items() if v in ("keep", "maybe", "discard")}
        with LOCK:
            if data.get("current") and data["current"] != STATE["current"]:
                return self.send_bytes(b'{"ok":false,"error":"edit changed"}', "application/json", 409)
            e = cur()
            e["cut"], STATE["decisions"] = cut, dec
            e["next_tag"] = max(int(e.get("next_tag") or 1), int(data.get("next_tag") or 1))
            ensure_tags(e)
            save_json(STATE_FILE, STATE)
        self.send_bytes(b'{"ok":true}', "application/json")

    def edit_action(self, data):
        """Switch to, copy or rename a named edit."""
        act, name = data.get("action"), (data.get("name") or "").strip()[:80]
        with LOCK:
            if act == "switch" and name in STATE["edits"]:
                STATE["current"] = name
            elif act == "new" and name and name not in STATE["edits"]:
                STATE["edits"][name] = json.loads(json.dumps(cur()))
                STATE["current"] = name
            elif act == "rename" and name and name not in STATE["edits"]:
                STATE["edits"] = {(name if k == STATE["current"] else k): v for k, v in STATE["edits"].items()}
                STATE["current"] = name
            else:
                return self.send_bytes(b'{"ok":false,"error":"bad name"}', "application/json", 400)
            save_json(STATE_FILE, STATE)
            body = json.dumps({"ok": True, "state": view()}, ensure_ascii=False).encode("utf-8")
        self.send_bytes(body, "application/json")


if __name__ == "__main__":
    with LOCK:
        save_json(STATE_FILE, STATE)
    print(f"Montage builder for {PRJ.dir}: open http://localhost:{args.port}/  (Ctrl+C to stop)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), H).serve_forever()
