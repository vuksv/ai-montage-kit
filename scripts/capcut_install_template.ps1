# Copies the draft into CapCut desktop's projects folder so it shows up on CapCut's home screen.
# Close CapCut first. Run: right-click > Run with PowerShell. Pass -Root "<folder>" if you changed CapCut's draft location in its settings.
param([string]$Root = "$env:LOCALAPPDATA\CapCut\User Data\Projects\com.lveditor.draft")
$name = '__DRAFT__'
$src = Join-Path $PSScriptRoot $name
if (-not (Test-Path $Root)) { Write-Host "CapCut drafts folder not found: $Root`nOpen CapCut once (or pass -Root)."; pause; exit 1 }
$dst = Join-Path $Root $name
if (Test-Path $dst) { $dst = "$dst`_$(Get-Date -Format yyyyMMdd_HHmmss)" }
Copy-Item $src $dst -Recurse
$metaPath = Join-Path $dst 'draft_meta_info.json'
$meta = Get-Content $metaPath -Raw -Encoding UTF8 | ConvertFrom-Json
$meta.draft_fold_path = $dst.Replace('\', '/')
$meta.draft_root_path = $Root.Replace('\', '/')
$meta.draft_name = Split-Path $dst -Leaf
[IO.File]::WriteAllText($metaPath, ($meta | ConvertTo-Json -Depth 20 -Compress), (New-Object Text.UTF8Encoding $false))
Write-Host "Added: $dst`nOpen CapCut; the project is on the home screen."
pause
