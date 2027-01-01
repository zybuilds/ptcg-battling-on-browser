# Rebuilds the missing files in this folder, then starts the app. Keeps your existing .venv.
$ErrorActionPreference = "Stop"
$base = $PSScriptRoot

if (-not (Test-Path -LiteralPath "$base\submission\model.pt")) {
  Write-Host "Downloading the model and decks from GitHub..."
  $tmp = "$env:TEMP\ptcg_repo"
  Remove-Item $tmp, "$tmp.zip" -Recurse -Force -ErrorAction SilentlyContinue
  Invoke-WebRequest "https://github.com/dipamc/kaggle-ptcg-ai-battle/archive/HEAD.zip" -OutFile "$tmp.zip" -UseBasicParsing
  Expand-Archive "$tmp.zip" $tmp -Force
  $src = (Get-ChildItem $tmp -Directory | Select-Object -First 1).FullName
  Copy-Item "$src\submission", "$src\decks" -Destination $base -Recurse -Force
}

$gp = "$base\game player"
New-Item -ItemType Directory -Force $gp | Out-Null
if (-not (Get-ChildItem -LiteralPath $gp -Recurse -Filter api.py)) {
  $data = Get-ChildItem "$HOME\Downloads" -File -Filter "pokemon-tcg-ai-battle*.zip" | Select-Object -First 1
  if ($data) {
    Expand-Archive -LiteralPath $data.FullName -DestinationPath $gp -Force
  } else {
    Write-Host "Kaggle data needed. Download it into your Downloads folder, then run this script again."
    Start-Process "https://www.kaggle.com/competitions/pokemon-tcg-ai-battle/data"
    exit
  }
}

powershell -ExecutionPolicy Bypass -File "$base\live_app\setup.ps1"
if ($LASTEXITCODE -ne 0) { Write-Host "Setup failed. See the error above."; exit }
Set-Location -LiteralPath "$base\live_app"
& ".\.venv\Scripts\python.exe" app.py
