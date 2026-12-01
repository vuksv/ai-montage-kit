# Guide for AI assistants

You are helping someone cut a music montage from their own footage. They make the creative calls; you do the
indexing, describing, beat maths, drafting and rendering. Read README.md for the workflow; this file is the detail.

## Ground rules

- Never modify, move, rename or delete source footage. The tools only read it. Write only inside the project folder.
- Stop the montage server (`montage/server.py`) before editing `state.json` yourself, then restart it. Back up
  `state.json` (copy with a timestamp) before changing it.
- Never change an edit the person made by hand. Make a new named edit ("Song v2") and leave the old one.
- Shots whose decision is `"discard"` stay in a cut (greyed out on the page) and are skipped by every renderer and
  export. Don't delete them from the cut.
- Long renders: run them in the background and say how long they'll take.
- Don't guess people's names in clips. Use the `people` tags the person gave on the review page, or ask.

## Files in the project folder

`project.json`: settings (see `examples/project.example.json` and its `_notes`).

`library.json`: list of clips.
```json
{"id": 12, "root": "main", "path": "Day03/Drone/DJI_0042.MP4", "dur": 41.2, "w": 3840, "h": 2160, "fps": 50,
 "log": true, "place": "Day03", "kind": "follow", "look": "golden", "ai_score": 4,
 "desc": "low chase of a rider along the sandbar, sun flare at the end", "people": ["Sam"], "stars": 5}
```
- `id` never changes once given. `path` is relative to `roots[root]` in project.json.
- `log`: true for flat log footage (gets the input LUT in renders, a contrast boost on the page preview).
- `kind`, `look`, `place`: short free-text categories; the montage page builds its filters from whatever values
  exist. Keep them consistent and few (around 5 to 8 kinds).
- `ai_score` 1-5 is your judgement of how strong the clip is for a montage; `stars` is the person's own rating.
- Set `"hidden": true` to keep a clip out of the montage page without losing it.

`state.json`: named edits written by the montage page.
```json
{"edits": {"Song v1": {"cut": [{"id": 12, "start": 1.6, "len": 4.031, "tag": 1}], "next_tag": 2}},
 "current": "Song v1", "decisions": {"12": "keep"}}
```
- `start` is the in point in the source clip (seconds), `len` the shot length. Shots play back to back.
- `tag` is a permanent shot number, burned into previews and shown on the page. Keep tags when you move shots;
  new shots take `next_tag` and increment it.

`song_map.json`: from `scripts/song_map.py`, see `examples/song_map.example.json`.

## Describing clips

`scripts/scan_library.py` writes `sheets/sheet_NNN.jpg`: one clip per row, four frames (10, 37, 63, 90 % through),
labelled with `#id` and length; `sheets/index.json` maps ids to sheets. Look at each sheet and fill in for each id:
`desc` (one line: what happens, who or what is in it, how it moves, anything that makes it special or unusable),
`kind`, `look`, `ai_score`, and `log` if the frames look flat and grey. Mention where in the clip the best moment
is ("jump at the end"), because in points come from that. For the best clips, extract extra frames with ffmpeg
around the moment to find the exact second.

## Fitting an edit to the song

1. Read `song_map.json`. If `sections` is empty, propose them from `bar_energy` (loudness and bass per bar) and
   `boundary_candidates`, label them (intro, verse, build, drop, break, outro) with energy 1-5, and ask the
   person to confirm by ear. Add `hits` for moments worth a hard cut (a drop, a stop).
2. Shot lengths should be whole beats, and cuts should land on grid beats: song time
   `first_beat + k * period`. Shots play from song time 0, so make the first shot `first_beat` longer
   (e.g. 4.031 s) and every later cut lands on the grid. Bars (`bar_len`) are the safest cut points.
3. Match pace to energy: long establishing shots (a full bar or two) in intros and verses, 2 s in builds,
   1-2 s on drops, 1 s bursts on accents. Put the strongest action exactly on drop downbeats. Hold a calm or
   wide shot on breaks.
4. Tell a story: arrive (wide scenery), people and setup, the action building up, the peak, golden hour, the
   group, a closing shot. Avoid two very similar shots back to back, and vary places.
5. End on a phrase or section boundary, not mid-phrase; use `render.py --end` and `--fade`.
6. Give the person a shot list: tag, song time, section, clip, in-out, one-line reason. Then render a preview.

## Rendering and exporting

- `scripts/render.py --mode preview` for checking the cut (shot numbers burned in), `--mode master` for the
  final per-shot clips and the joined video with music.
- `scripts/export_editors.py` needs the master clips and checks every clip is exactly one shot long.
- Colour: `project.json` `input_luts` (log to Rec.709), `clip_filters` (fixes for single clips, e.g. a colour
  cast), then `look_lut`. To design a look, test ffmpeg filters on stills and bake the winner with
  `scripts/make_look_lut.py`.
