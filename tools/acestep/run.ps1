# Text to instrumental WAV with ACE-Step 1.5 (acestep.cpp), or a local-only server with -Serve.
# See README.md. Nothing here downloads anything.
[CmdletBinding()]
param(
    [string]$Caption,
    [ValidateRange(10, 600)][int]$Seconds = 12,
    [ValidateRange(40, 240)][int]$Bpm = 95,
    [string]$Key = 'A minor',
    [long]$Seed = 1,
    [string]$Out,
    [ValidateSet('Vulkan0', 'CPU')][string]$Device = 'Vulkan0',
    [switch]$Serve,
    [int]$Port = 8085
)
$ErrorActionPreference = 'Stop'
$models = Join-Path $env:LOCALAPPDATA 'ai-dj\models\acestep'
$bin = Join-Path $models 'bin'
$gguf = Join-Path $models 'gguf'

# The binaries are unsigned: run only the exact files whose sums README.md records, and nothing extra.
$sums = @{}
foreach ($line in Get-Content (Join-Path $PSScriptRoot 'README.md')) {
    if ($line -match '^([0-9a-f]{64})  (\S+\.(exe|dll))$') { $sums[$Matches[2]] = $Matches[1] }
}
if ($sums.Count -eq 0) { throw 'README.md lists no SHA-256 sums' }
foreach ($file in Get-ChildItem $bin -File | Where-Object Extension -In '.exe', '.dll') {
    if ((Get-FileHash $file.FullName -Algorithm SHA256).Hash -ne $sums[$file.Name]) {
        throw "$($file.FullName) is not a file listed in README.md, or it changed. Not running."
    }
}
foreach ($name in $sums.Keys) {
    if (-not (Test-Path (Join-Path $bin $name))) { throw "missing $name in $bin" }
}

if ($Serve) {
    # 127.0.0.1 only: the server has no authentication.
    Push-Location $bin
    try { & "$bin\ace-server.exe" --host 127.0.0.1 --port $Port --models $gguf --device $Device --max-batch 1 }
    finally { Pop-Location }
    exit $LASTEXITCODE
}

if (-not $Caption -or -not $Out) { throw 'give -Caption and -Out, or -Serve' }
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
New-Item -ItemType Directory -Force (Split-Path $Out) | Out-Null
$log = [IO.Path]::ChangeExtension($Out, '.log')
$work = Join-Path ([IO.Path]::GetTempPath()) "acestep-$([guid]::NewGuid().ToString('N'))"
New-Item -ItemType Directory $work | Out-Null
try {
    @{
        caption = $Caption; lyrics = '[Instrumental]'; bpm = $Bpm; duration = $Seconds; keyscale = $Key
        timesignature = '4'; seed = $Seed; output_format = 'wav16'
    } | ConvertTo-Json | Set-Content (Join-Path $work 'request.json') -Encoding utf8NoBOM

    Set-Content $log "device requested: $Device"
    $total = [Diagnostics.Stopwatch]::StartNew()
    Push-Location $bin
    try {
        # Stage 1: the language model turns the request into audio codes (request0.json).
        # Stage 2: DiT + VAE render those codes to request00.wav.
        foreach ($stage in @(@('ace-lm', 'request.json'), @('ace-synth', 'request0.json'))) {
            $clock = [Diagnostics.Stopwatch]::StartNew()
            & "$bin\$($stage[0]).exe" --models $gguf --device $Device --request (Join-Path $work $stage[1]) *>&1 |
                ForEach-Object { "$_" } | Add-Content $log
            if ($LASTEXITCODE -ne 0) { throw "$($stage[0]) failed with exit code $LASTEXITCODE, see $log" }
            $line = '{0} took {1:N1} s' -f $stage[0], $clock.Elapsed.TotalSeconds
            Add-Content $log $line
            Write-Host $line
        }
    }
    finally { Pop-Location }

    # acestep.cpp falls back to the CPU on its own, so check the log says what was asked for.
    $used = Select-String -Path $log -Pattern '\[Load\] .* backend: (\S+)' |
        ForEach-Object { $_.Matches[0].Groups[1].Value } | Sort-Object -Unique
    if (-not $used -or ($used | Where-Object { $_ -ne $Device })) {
        throw "asked for $Device but the log shows: $($used -join ', '). See $log"
    }
    Move-Item (Join-Path $work 'request00.wav') $Out -Force
    Write-Host ('wrote {0} on {1} in {2:N1} s, log {3}' -f $Out, $Device, $total.Elapsed.TotalSeconds, $log)
}
finally { Remove-Item $work -Recurse -Force -ErrorAction SilentlyContinue }
