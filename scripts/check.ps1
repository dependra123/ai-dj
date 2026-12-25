# Lint, types, tests, codegen drift and banned-code scan. Exit code 0 means everything passed.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$env:PYTHONUTF8 = '1'

# Codegen rewrites files the other checks read, so it goes first.
$generated = "$root/app/src/shared/contracts.ts", "$root/engine/dj/contracts.py"
$before = $generated | ForEach-Object { (Get-FileHash $_).Hash }
$log = npm --prefix $root run codegen 2>&1 | Out-String
if ($LASTEXITCODE -ne 0) { Write-Host (@($log -split "`r?`n") | Select-Object -Last 15 | Out-String); Write-Host 'FAIL codegen' -ForegroundColor Red; exit 1 }
$after = $generated | ForEach-Object { (Get-FileHash $_).Hash }
uv sync --project "$root/engine" --quiet
if ($LASTEXITCODE -ne 0) { Write-Host 'FAIL uv sync' -ForegroundColor Red; exit 1 }

# Audio stays out of git, so make the click track the tests need.
if (-not (Test-Path "$root/test_audio/_click120.wav")) {
    uv run --project "$root/engine" --no-sync python "$root/scripts/make_click.py"
    if ($LASTEXITCODE -ne 0) { Write-Host 'FAIL make_click' -ForegroundColor Red; exit 1 }
}

$checks = @(
    @{ Name = 'ruff'; Dir = 'engine'; Run = { uv run --no-sync ruff check --output-format concise dj tests recipes ../tests/recipes ../scripts } }
    @{ Name = 'mypy'; Dir = 'engine'; Run = { uv run --no-sync mypy } }
    @{ Name = 'pytest'; Dir = 'engine'; Run = { uv run --no-sync pytest } }
    @{ Name = 'recipes'; Dir = 'engine'; Run = { uv run --no-sync python -m pytest ../tests/recipes -p no:cacheprovider } }
    @{ Name = 'eslint'; Dir = '.'; Run = { npm run --silent lint } }
    @{ Name = 'tsc'; Dir = '.'; Run = { npm run --silent typecheck } }
    @{ Name = 'vitest'; Dir = '.'; Run = { npm run --silent test } }
    @{ Name = 'banned code'; Dir = '.'; Run = {
            git grep --untracked -nIE 'yt-dlp|youtube-dl|yt_dlp|pytube|pytubefix|ytdl' -- . ':!scripts/check.ps1' ':!prompts/'
            # git grep exits 1 when it finds nothing, which is a pass here.
            $global:LASTEXITCODE = $LASTEXITCODE -eq 1 ? 0 : 1
        }
    }
)
$results = @($checks | ForEach-Object -ThrottleLimit 7 -Parallel {
        Set-Location (Join-Path $using:root $_.Dir)
        $output = & ([scriptblock]::Create($_.Run)) 2>&1 | Out-String
        [pscustomobject]@{ Name = $_.Name; Ok = $LASTEXITCODE -eq 0; Output = $output }
    })

# Uncommitted edits to the generated files show up here as well as real drift.
git -C $root diff --exit-code --stat -- contracts app/src/shared/contracts.ts engine/dj/contracts.py | Out-Host
$clean = $LASTEXITCODE -eq 0 -and "$before" -eq "$after"
$results += [pscustomobject]@{ Name = 'codegen drift'; Ok = $clean; Output = 'Generated files changed. Commit the codegen output.' }

# Everything goes to logs/check/; the screen gets one line per check and the first errors of a failed one.
$logs = "$root/logs/check"
New-Item -ItemType Directory -Force $logs | Out-Null
foreach ($result in $results) {
    $file = "$logs/$($result.Name -replace ' ', '-').log"
    Set-Content $file $result.Output
    if ($result.Ok) { Write-Host "ok   $($result.Name)" -ForegroundColor Green; continue }
    Write-Host "FAIL $($result.Name)  (all of it: $file)" -ForegroundColor Red
    $lines = @($result.Output -split "`r?`n" | Where-Object { $_.Trim() })
    $errors = @($lines | Where-Object { $_ -match '^(E  |FAILED|ERROR)|:\d+:\d+:|error|\u00d7|\u276f' } | Select-Object -First 15)
    ($errors.Count ? $errors : @($lines | Select-Object -First 15)) + @($lines | Select-Object -Last 2) |
        Select-Object -Unique | ForEach-Object { Write-Host "     $($_.Substring(0, [Math]::Min(200, $_.Length)))" }
}
exit ($results.Ok -contains $false ? 1 : 0)
