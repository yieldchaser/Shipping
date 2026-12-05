# W3 weekly incremental ingest wrapper (local run, never writes the live KB).
#
#   .\kb\run_weekly_local.ps1                  # default: live KB ingest (update --apply)
#   .\kb\run_weekly_local.ps1 -Db _t6         # dev copy under kb/state/_t6/kb.duckdb
#   .\kb\run_weekly_local.ps1 -SkipSiteExport # ingest only, skip site_export + sentiment
#
# Runs, in order, only when the previous step exits 0:
#   1. kb.update --apply  (real incremental ingest, journaled + resumable)
#   2. kb.site_export --all  (rebuild the public site files from the fresh KB)
#   3. scripts.sentiment.run_weekly  (incremental sentiment scores, cache-resumable)
#
# Logs to kb/logs/weekly_YYYYMMDD_HHMMSS.log. Step status lines are echoed to the log
# so a supervisor (Task Scheduler / kb_orchestrator) can grep for the final "WEEKLY OK".
#
# Schtasks example (register manually, NOT auto-registered by this script):
#   schtasks /Create /TN "KB-Weekly-Ingest" /SC WEEKLY /D MON /ST 07:30 ^
#     /TR "powershell -NoProfile -ExecutionPolicy Bypass -File ^
#          C:\Users\Dell\Github\Shipping\kb\run_weekly_local.ps1" /RL HIGHEST
# Note: the /TR path is not quoted here only for the line-wrap; quote it when you create.

param(
    [string]$Db = "",
    [switch]$SkipSiteExport,
    [switch]$SkipSentiment,
    [int]$SinceDays = 14
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$Stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$LogDir = Join-Path $PSScriptRoot "logs"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir "weekly_$Stamp.log"
Start-Transcript -Path $Log -Force

function Fail([string]$step) {
    Write-Output "WEEKLY FAIL [$step] (exit $LASTEXITCODE)"
    Stop-Transcript
    exit 1
}

$Since = (Get-Date).AddDays(-$SinceDays).ToString("yyyy-MM-dd")
$IngestArgs = @("--apply", "--since", $Since)
if ($Db) {
    # dev copy (e.g. "kb/state/_t6/kb.duckdb") — the wrapper NEVER touches the live DB
    # unless $Db is left empty, which is the operator's explicit choice.
    $IngestArgs += @("--db", (Join-Path $Root $Db))
}

Write-Output "=== W3 step 1/3: ingest (since=$Since, db=$(if ($Db) {$Db} else {'LIVE'})) ==="
Push-Location $Root
python -m kb.update @IngestArgs
$rc = $LASTEXITCODE
Pop-Location
if ($rc -ne 0) { Fail "ingest" }
Write-Output "ingest ok"

if (-not $SkipSiteExport) {
    Write-Output "=== W3 step 2/3: site_export --all ==="
    Push-Location $Root
    python -m kb.site_export --all
    $rc = $LASTEXITCODE
    Pop-Location
    if ($rc -ne 0) { Fail "site_export" }
    Write-Output "site_export ok"
}

if (-not $SkipSentiment) {
    Write-Output "=== W3 step 3/3: sentiment run_weekly ==="
    Push-Location $Root
    python -m scripts.sentiment.run_weekly
    $rc = $LASTEXITCODE
    Pop-Location
    if ($rc -ne 0) { Fail "sentiment" }
    Write-Output "sentiment ok"
}

Write-Output "=== W7 step 4/4: desk questions (facts + answers) ==="
Push-Location $Root
python -m kb.desk_facts
$rc = $LASTEXITCODE
if ($rc -eq 0) { python -m kb.desk_questions; $rc = $LASTEXITCODE }
Pop-Location
if ($rc -ne 0) { Fail "desk_questions" }
Write-Output "desk questions ok"

Write-Output "WEEKLY OK"
Stop-Transcript
exit 0
