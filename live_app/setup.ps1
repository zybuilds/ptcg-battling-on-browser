# Run once from the live_app folder
$ErrorActionPreference = "Stop"
$root = Split-Path $PSScriptRoot -Parent
$src  = Join-Path $root "game player"
$sub  = Join-Path $root "submission"

function Find-One($filter) {
  Get-ChildItem -LiteralPath $src -Recurse -Filter $filter | Select-Object -First 1
}
$api = Find-One "api.py"
$en  = Find-One "EN*Card*Data.csv"
$jp  = Find-One "JP*Card*Data.csv"
if (-not $api -or -not $en) { throw "cg\api.py or EN Card Data.csv not found under '$src'. Unzip the Kaggle download first." }

New-Item -ItemType Directory -Force "$sub\cg", "$sub\data" | Out-Null
Copy-Item "$($api.DirectoryName)\*" "$sub\cg" -Recurse -Force
Copy-Item -LiteralPath $en.FullName "$sub\EN_Card_Data.csv" -Force
Copy-Item -LiteralPath $en.FullName "$sub\data\EN_Card_Data.csv" -Force
if ($jp) { Copy-Item -LiteralPath $jp.FullName "$sub\data\JP_Card_Data.csv" -Force }
if (-not (Test-Path "$sub\cg\cg.dll")) { throw "cg.dll (Windows engine) is missing from the cg folder." }

py -3.12 -m venv "$PSScriptRoot\.venv"
if ($LASTEXITCODE -ne 0) { throw "Python 3.12 not found. Run: winget install Python.Python.3.12" }
& "$PSScriptRoot\.venv\Scripts\python.exe" -m pip install torch "numpy<2"
if ($LASTEXITCODE -ne 0) { throw "Package install failed." }
# The model knows attack ids below 1573. A newer engine breaks it, so swap in the older build.
$py = "$PSScriptRoot\.venv\Scripts\python.exe"
$check = "import sys; sys.path.insert(0, sys.argv[1]); from cg.api import all_attack; print(max(a.attackId for a in all_attack()))"
$max = & $py -c $check $sub
if ([int]$max -ge 1573) {
  Write-Host "Engine is newer than the model. Fetching the older engine build."
  $tmp = "$PSScriptRoot\_ke"
  & $py -m pip download kaggle-environments --no-deps -d $tmp
  $whl = Get-ChildItem $tmp -Filter *.whl | Select-Object -First 1
  Copy-Item $whl.FullName "$tmp\ke.zip"
  Expand-Archive "$tmp\ke.zip" "$tmp\x" -Force
  Copy-Item "$tmp\x\kaggle_environments\envs\cabt\cg\v1\cg.dll" "$sub\cg\cg.dll" -Force
  Remove-Item $tmp -Recurse -Force
}
Write-Host "Setup done."
