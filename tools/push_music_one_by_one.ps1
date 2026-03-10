param(
    [string]$SourceDir = 'F:\music\27.中文DJ',
    [string]$TargetDir = '/sdcard/Music/27_CN_DJ',
    [string]$AdbPath = 'C:\Users\Y.x\AppData\Local\Android\Sdk\platform-tools\adb.exe'
)

$ErrorActionPreference = 'Stop'

function Invoke-Adb {
    param([string]$Args)
    & $AdbPath $Args
}

if (!(Test-Path $SourceDir)) {
    throw "Source directory not found: $SourceDir"
}
if (!(Test-Path $AdbPath)) {
    throw "adb not found: $AdbPath"
}

$audioFiles = Get-ChildItem $SourceDir -File -Recurse | Where-Object {
    $_.Extension -match '^(?i)\.(mp3|flac|wav|m4a|aac|ogg|opus|wma|ape)$'
} | Sort-Object FullName

if ($audioFiles.Count -eq 0) {
    throw "No audio files found in: $SourceDir"
}

$deviceList = & $AdbPath devices
if ($deviceList -notmatch "\tdevice") {
    throw "No authorized Android device found."
}

& $AdbPath shell "mkdir -p '$TargetDir'" | Out-Null
& $AdbPath shell "tar --help" | Out-Null

$failed = New-Object System.Collections.Generic.List[string]
$total = $audioFiles.Count
$index = 0

Write-Host "Target: $TargetDir"
Write-Host "Files: $total"
Write-Host "Starting one-by-one transfer..."

foreach ($file in $audioFiles) {
    $index++
    $percent = [math]::Round(($index / $total) * 100, 1)
    $relativePath = [System.IO.Path]::GetRelativePath($SourceDir, $file.FullName).Replace('\\', '/')

    Write-Host ("[{0}/{1} {2}%] {3}" -f $index, $total, $percent, $relativePath)

    $cmd = 'chcp 65001>nul & cd /d "{0}" & tar -cf - -- "{1}" | "{2}" shell "cd {3} && tar -xf -"' -f $SourceDir, $relativePath, $AdbPath, $TargetDir
    cmd.exe /d /c $cmd | Out-Host

    if ($LASTEXITCODE -ne 0) {
        Write-Host "  FAILED" -ForegroundColor Red
        $failed.Add($relativePath)
        continue
    }

    Write-Host "  OK" -ForegroundColor Green
}

$remoteCount = (& $AdbPath shell "cd '$TargetDir' && find . -type f | wc -l").Trim()

Write-Host ""
Write-Host "Transfer finished."
Write-Host "Source file count: $total"
Write-Host "Remote file count: $remoteCount"
Write-Host "Failed count: $($failed.Count)"

if ($failed.Count -gt 0) {
    $failedLog = Join-Path $PSScriptRoot 'push_music_one_by_one_failed.txt'
    $failed | Set-Content $failedLog -Encoding UTF8
    Write-Host "Failed list saved to: $failedLog" -ForegroundColor Yellow
    exit 1
}

