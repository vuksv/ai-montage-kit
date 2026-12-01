-- Creates the Resolve project "__NAME__" and imports timeline.fcpxml into it.
-- Run inside DaVinci Resolve: Workspace > Scripts > Build Resolve project (copy this file to
-- %APPDATA%\Blackmagic Design\DaVinci Resolve\Support\Fusion\Scripts\Utility first). Writes a check report next to the FCPXML.
local DIR = "__DIR__"
local NAME = "__NAME__"
local resolve = Resolve()
local pm = resolve:GetProjectManager()
local out = io.open(DIR .. "resolve_import_report.txt", "w")
local function log(s) out:write(s .. "\n"); print(s) end
local proj = pm:CreateProject(NAME)
if not proj then
  proj = pm:LoadProject(NAME)
  log("project already existed, loaded it")
end
if not proj then log("could not create or load the project"); out:close(); return end
proj:SetSetting("timelineResolutionWidth", "__W__")
proj:SetSetting("timelineResolutionHeight", "__H__")
proj:SetSetting("timelineFrameRate", "__FPS__")
proj:SetSetting("timelinePlaybackFrameRate", "__FPS__")
local mp = proj:GetMediaPool()
local tl = mp:ImportTimelineFromFile(DIR .. "timeline.fcpxml", {timelineName = "__NAME__", importSourceClips = true})
if not tl then log("FCPXML import failed"); out:close(); return end
proj:SetCurrentTimeline(tl)
local s0 = tl:GetStartFrame()
log("timeline " .. tl:GetName() .. " start " .. s0 .. " end " .. tl:GetEndFrame() .. " fps " .. tostring(tl:GetSetting("timelineFrameRate")))
log("video tracks " .. tl:GetTrackCount("video") .. " audio tracks " .. tl:GetTrackCount("audio"))
for _, it in ipairs(tl:GetItemListInTrack("video", 1)) do
  log("V " .. (it:GetStart() - s0) .. " " .. it:GetDuration() .. " " .. it:GetName())
end
for t = 1, tl:GetTrackCount("audio") do
  for _, it in ipairs(tl:GetItemListInTrack("audio", t)) do
    log("A" .. t .. " " .. (it:GetStart() - s0) .. " " .. it:GetDuration() .. " " .. it:GetName())
  end
end
pm:SaveProject()
log("saved")
out:close()
