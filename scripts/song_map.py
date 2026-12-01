"""Map a song for cutting: steady beat grid, bars, per-bar energy and likely section changes.

python -I scripts/song_map.py --project <folder> [--song music/song.flac] [--beats-per-bar 4]
Needs: pip install librosa numpy soundfile

Writes <project>/song_map.json:
  file, duration, bpm, beat_grid {first_beat, period, first_bar, bar_len}, beats[], bars[],
  bar_energy [{t, rms, low}]  (0..1, per bar: loudness and bass),
  boundary_candidates []      (bar times where the sound changes most: drops, breakdowns, new sections),
  sections []                 (empty: fill with {label, start, end, energy 1-5, mood} by listening, or let an AI
                               fill it from bar_energy + boundary_candidates; see AGENTS.md),
  hits []                     (optional: {t, what} moments worth a hard cut, e.g. "drop 1 starts").
Cut points should sit on grid beats (first_beat + k * period); bars are the safest.
Keeps sections/hits already in song_map.json when re-run.
"""
import argparse, os, sys
import numpy as np
import librosa
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import Project, load_json, save_json  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--project", required=True)
ap.add_argument("--song", help="audio file (default: project.json 'song')")
ap.add_argument("--beats-per-bar", type=int, default=4)
a = ap.parse_args()
P = Project(a.project)
song = P.p(a.song or P.cfg["song"])
y, sr = librosa.load(song, sr=22050, mono=True)
dur = len(y) / sr
hop = 512
oenv = librosa.onset.onset_strength(y=y, sr=sr, hop_length=hop)
_, beats = librosa.beat.beat_track(onset_envelope=oenv, sr=sr, hop_length=hop, units="frames", tightness=200)
p0 = float(np.median(np.diff(librosa.frames_to_time(beats, sr=sr, hop_length=hop))))
# A steady grid: search period (within 3 % of the tracker's) and phase for the grid that best hits the drums.
# Right for music made to a click (most pop/electronic); for live music with drifting tempo, check by ear.
fh = 256
op = librosa.onset.onset_strength(y=librosa.effects.percussive(y), sr=sr, hop_length=fh)
def grid_score(p, ph):
    idx = np.round(np.arange(ph, dur, p) * sr / fh).astype(int)
    return op[idx[idx < len(op)]].mean()
best = (-1, p0, 0.0)
for p in np.arange(p0 * 0.97, p0 * 1.03, 0.0001):
    for ph in np.arange(0, p, 0.005):
        s = grid_score(p, ph)
        if s > best[0]:
            best = (s, p, ph)
_, period, first = best
for p in np.arange(period - 0.0002, period + 0.0002, 0.00001):  # refine
    for ph in np.arange(max(0, first - 0.01), first + 0.01, 0.001):
        s = grid_score(p, ph)
        if s > best[0]:
            best = (s, p, ph)
_, period, first = best
grid = np.arange(first, dur, period)
print(f"{60 / period:.2f} BPM, first beat {first:.3f} s")

# downbeat: the beat phase with the most bass energy
S = np.abs(librosa.stft(y, n_fft=2048, hop_length=hop))
fr = librosa.fft_frequencies(sr=sr, n_fft=2048)
low = S[fr < 150].sum(0)
gf = np.clip(librosa.time_to_frames(grid, sr=sr, hop_length=hop), 0, len(low) - 1)
bpb = a.beats_per_bar
phase = int(np.argmax([low[gf[p::bpb]].mean() + oenv[np.clip(gf[p::bpb], 0, len(oenv) - 1)].mean() / (oenv.max() + 1e-9) * low.mean()
                       for p in range(bpb)]))
bars = grid[phase::bpb]
if phase and bars[0] - period * bpb > -1e-6:
    bars = np.concatenate([[bars[0] - period * bpb], bars])

rms = librosa.feature.rms(y=y, hop_length=hop)[0]
t_rms = librosa.times_like(rms, sr=sr, hop_length=hop)
def mean_between(x, t, t0, t1):
    m = (t >= t0) & (t < t1)
    return float(x[m].mean()) if m.any() else 0.0
edges = list(bars) + [dur]
rb = np.array([mean_between(rms, t_rms, edges[i], edges[i + 1]) for i in range(len(bars))])
lb = np.array([mean_between(low, t_rms[:len(low)], edges[i], edges[i + 1]) for i in range(len(bars))])
rb, lb = rb / (rb.max() + 1e-9), lb / (lb.max() + 1e-9)

# section changes: novelty on a bar-level self-similarity matrix of timbre + harmony
bf = librosa.time_to_frames(bars, sr=sr, hop_length=hop)
C = librosa.util.sync(librosa.feature.chroma_cqt(y=y, sr=sr, hop_length=hop), bf, aggregate=np.median)
M = librosa.util.sync(librosa.feature.mfcc(y=y, sr=sr, hop_length=hop, n_mfcc=13), bf)
C, M = C[:, -len(bars):], M[:, -len(bars):]  # sync() adds a segment before the first bar
F = np.vstack([librosa.util.normalize(C, axis=0), M / (np.abs(M).max(1, keepdims=True) + 1e-9), rb[None, :]])
SS = np.corrcoef(F.T)
n, K = SS.shape[0], 4
ker = np.kron(np.array([[1, -1], [-1, 1]]), np.ones((K, K)))
nov = np.zeros(n)
for i in range(K, n - K):
    nov[i] = np.sum(SS[i - K:i + K, i - K:i + K] * ker)
peaks = librosa.util.peak_pick(nov, pre_max=3, post_max=3, pre_avg=4, post_avg=4, delta=np.std(nov) * 0.5, wait=3)
cands = [round(float(edges[i]), 3) for i in peaks if 0 < i < len(bars)]

old = load_json(P.p("song_map.json"), {}) or {}
r3 = lambda v: round(float(v), 3)
out = {"file": a.song or P.cfg["song"], "duration": r3(dur), "bpm": round(60 / period, 2),
       "beat_grid": {"first_beat": r3(first), "period": round(float(period), 5), "first_bar": r3(bars[0]), "bar_len": round(float(period * bpb), 5)},
       "beats": [r3(t) for t in grid], "bars": [r3(t) for t in bars],
       "bar_energy": [{"t": r3(bars[i]), "rms": round(float(rb[i]), 2), "low": round(float(lb[i]), 2)} for i in range(len(bars))],
       "boundary_candidates": cands, "sections": old.get("sections", []), "hits": old.get("hits", [])}
save_json(P.p("song_map.json"), out)
print(f"{len(bars)} bars of {period * bpb:.3f} s; section-change candidates at: {', '.join(f'{c:.1f}' for c in cands)}")
