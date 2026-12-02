# AI montage kit

Turn a pile of trip footage into a music montage cut on the beat, with an AI assistant (Claude, or any coding agent
that can run commands and look at images) doing the tedious parts and you making the calls.

![The montage page: pick clips, keep / maybe / discard, add them to the cut and play the whole edit](docs/montage-demo.gif)

*The montage page with a few drone clips: picking a shot, keeping it, adding it to the cut, searching the AI
descriptions and playing the whole edit.*

- **Review page**: go through every clip fast, rate it, tag people, rename, sort into folders, mark discards.
- **Montage page**: browse the clip library with AI descriptions, keep / maybe / discard, set in and out points,
  build several named edits and play the whole cut.
- **Song map**: finds the song's beat grid, bars and likely section changes, so cuts land on the beat.
- **Renderer**: renders an edit with your colour pipeline (camera log LUT, per-clip fixes, a look LUT) as a quick
  preview or a full-quality master.
- **Editor export**: turns the master into editable DaVinci Resolve and CapCut desktop projects, so you can finish
  by hand (titles, speed ramps, transitions, sound).

Everything runs locally. Your footage is only ever read; nothing is uploaded anywhere by these tools. (If you use a
cloud AI assistant, the contact sheets and frames you show it go to that service.)

## Your footage

This repo contains code only: no videos, music or LUTs. Bring your own footage. If it lives in a shared cloud folder
(Google Drive, Dropbox, a club's shared drive), download it to a local disk first, or point `roots` in `project.json`
at a synced local folder. The tools read clips from disk and need real local paths. Music needs to be a local
audio file you have the rights to use.

## Setup

1. Python 3.10+ and ffmpeg 6+ (`ffmpeg` and `ffprobe` on PATH, or set their paths in `project.json`).
2. `pip install -r requirements.txt` (Pillow for contact sheets; librosa and numpy for the song map).
3. Make a project folder anywhere (not inside this repo) and copy `examples/project.example.json` into it as
   `project.json`. Set `roots` to your footage folders and `song` to the track. Put LUTs in the project folder.
4. Optional: the free DaVinci Resolve and/or CapCut desktop for finishing.

Camera log LUTs (DJI D-Log M, GoPro, Sony S-Log and so on) come from the camera makers; they are not included.
`scripts/make_look_lut.py` bakes any ffmpeg colour filter chain into a `.cube` look that works everywhere.

## Workflow

| Step | Command | Who |
|---|---|---|
| 1. Sort and rate the raw clips | `python -I review/server.py --root "<footage>" --me "<your name>"` → http://localhost:8765 | you |
| 2. Index the library, thumbnails, contact sheets | `python -I scripts/scan_library.py --project <prj>` | script |
| 3. Describe every clip | read `sheets/*.jpg`, fill `desc`, `kind`, `look`, `ai_score`, `people`, `log` in `library.json` | AI |
| 4. Map the song | `python -I scripts/song_map.py --project <prj>`, then add `sections` and `hits` | script, then AI + your ears |
| 5. Pick shots, build the edit | `python -I montage/server.py --project <prj>` → http://localhost:8768 | you, or the AI drafts it in `state.json` |
| 6. Preview | `python -I scripts/render.py --project <prj> --edit "Song v1" --end 148` | script |
| 7. Master | same with `--mode master --clips <dir>` | script |
| 8. Editor projects | `python -I scripts/export_editors.py --project <prj> --edit "Song v1" --clips <dir> --end 148` | script |
| 9. Finish | open in Resolve or CapCut | you |

A good loop for steps 5 and 6: ask the AI for a first edit fitted to the song ("chorus 1 on the best jumps, sunsets
for the last drop, 1-second cuts on the fast part"), watch the preview, then say what to change ("swap #14, it's
too dark", "hold the drone reveal for a full bar"). The shot numbers burned into the preview are the `tag`s in
`state.json` and on the montage page, so you can both point at the same shot.

### Example prompt

> My project folder is `D:/Montage/summer`. Read AGENTS.md in the kit. Scan the library, describe the clips from the
> contact sheets, map the song, then draft an edit called "Song v1" of about 2:30 that ends on a phrase.
> Render a preview and give me a shot list with song times.

## Opening the result in an editor

`export_editors.py` writes `editor_projects/<edit>/`:

- `Resolve/timeline.fcpxml` with the song and section markers, `timeline.edl`, and `Build Resolve project.lua`.
  In the free Resolve, scripts only run from inside the app: copy the `.lua` file to
  `%APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility` (Windows) or
  `~/Library/Application Support/Blackmagic Design/DaVinci Resolve/Fusion/Scripts/Utility` (Mac), then
  Workspace > Scripts. Or File > Import > Timeline and pick the FCPXML.
- `CapCut/<draft>/` and `Add to CapCut.ps1`, which copies the draft into CapCut's projects folder (Windows).
  CapCut's draft format is undocumented and changes, so this is best effort. The fallback always works: every
  master clip is exactly one shot long, so importing the numbered clips in name order plus the song at 0:00 gives
  the same cut.
- `Shot_List.csv`: every shot with its timeline position, song section, source file and in point.

The master clips have the grade baked in and no spare frames, so you can trim shots shorter in the editor but not
longer. To regrade or extend shots, change the edit and re-render.

## Layout

```
review/     clip review page (sorting, ratings, people, discards; moves files only after you confirm, with an undo script)
montage/    montage builder page
scripts/    scan_library, song_map, render, export_editors, make_look_lut, common
examples/   project.json, state.json and song_map.json examples
AGENTS.md   how an AI assistant should drive all this (file formats, rules)
```

## Notes

- The review page is the only tool that moves files, and only when you press Apply and confirm; every Apply writes a
  CSV of the moves and an undo script. Discards go to a `_Cull` folder, never to the bin.
- The montage server keeps its state in memory. Stop it before a script or an AI edits `state.json`, or the next
  click on the page overwrites the change.
- Beat grids assume music made to a click (pop, electronic). For live music, check the grid by ear.

## Credits

Made by [vuksv](https://github.com/vuksv) for a kitesurf trip montage, built together with
[Claude](https://claude.ai) (Anthropic) through Claude Code: Claude wrote most of the code, described the clips,
mapped the song and drafted the edits, while the creative calls stayed human.

## Licence

MIT, see [LICENSE](LICENSE).
