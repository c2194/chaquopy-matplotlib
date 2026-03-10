param(
    [string]$SourceDir = '',
    [string]$TargetDir = '/sdcard/Music/27_CN_DJ',
    [string]$AdbPath = 'C:\Users\Y.x\AppData\Local\Android\Sdk\platform-tools\adb.exe',
    [int]$MaxFiles = 0,
    [int]$RetryCount = 1,
    [string]$LogPath = ''
)

$ErrorActionPreference = 'Stop'

function Write-Log {
    param([string]$Message)
    $timestamp = Get-Date -Format 'yyyy-MM-dd HH:mm:ss'
    $line = "[$timestamp] $Message"
    Write-Host $line
    if ($LogPath) {
        Add-Content -Path $LogPath -Value $line -Encoding UTF8
    }
}

function Resolve-DefaultSourceDir {
    $musicRoot = 'F:\music'
    if (!(Test-Path $musicRoot)) {
        return $null
    }

    $match = Get-ChildItem $musicRoot -Directory | Where-Object {
        $_.Name -like '27.*DJ'
    } | Select-Object -First 1

    if ($match) {
        return $match.FullName
    }
    return $null
}

function Escape-CmdArg {
    param([string]$Value)
    return $Value.Replace('"', '""')
}

function Escape-ShellSingleQuoted {
    param([string]$Value)
    return $Value.Replace("'", "'\\''")
}

function Get-RemoteFileSize {
    param([string]$RemotePath)
    $escaped = Escape-ShellSingleQuoted $RemotePath
    $result = & $AdbPath shell "sh -c \"wc -c < '$escaped'\"" 2>$null
    if (-not $result) {
        return ''
    }
    return (($result | Select-Object -First 1).ToString() -replace '[^0-9]', '')
}

if ([string]::IsNullOrWhiteSpace($SourceDir)) {
    $SourceDir = Resolve-DefaultSourceDir
}
if (!(Test-Path $SourceDir)) {
    throw "Source directory not found: $SourceDir"
}
if (!(Test-Path $AdbPath)) {
    throw "adb not found: $AdbPath"
}
if ([string]::IsNullOrWhiteSpace($LogPath)) {
    $LogPath = Join-Path $PSScriptRoot 'push_music_one_by_one_run.log'
}

$logDir = Split-Path -Parent $LogPath
if ($logDir -and !(Test-Path $logDir)) {
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
}
Set-Content -Path $LogPath -Value '' -Encoding UTF8

$audioFiles = @(Get-ChildItem $SourceDir -File -Recurse | Where-Object {
    $_.Extension -match '^(?i)\.(mp3|flac|wav|m4a|aac|ogg|opus|wma|ape)$'
} | Sort-Object FullName)

if ($MaxFiles -gt 0) {
    $audioFiles = @($audioFiles | Select-Object -First $MaxFiles)
}
if ($audioFiles.Count -eq 0) {
    throw "No audio files found in: $SourceDir"
}

$deviceState = (& $AdbPath get-state 2>$null).Trim()
if ($deviceState -ne 'device') {
    throw 'No authorized Android device found.'
}

& $AdbPath shell "mkdir -p '$(Escape-ShellSingleQuoted $TargetDir)'" | Out-Null
& $AdbPath shell 'tar --help' | Out-Null

$failed = New-Object System.Collections.Generic.List[string]
$total = $audioFiles.Count
$index = 0
$sourceRoot = ((Resolve-Path $SourceDir).Path).TrimEnd('\\') + '\\'

Write-Log "Source: $SourceDir"
Write-Log "Target: $TargetDir"
Write-Log "Files: $total"
Write-Log 'Starting one-by-one transfer...'

foreach ($file in $audioFiles) {
    $index++
    $percent = [math]::Round(($index / $total) * 100, 1)
    $relativePath = $file.FullName.Substring($sourceRoot.Length).Replace('\\', '/')
    $relativeDir = Split-Path -Parent $relativePath
    $remotePath = "$TargetDir/$relativePath"

    Write-Log ("[{0}/{1} {2}%] {3}" -f $index, $total, $percent, $relativePath)

    $success = $false
    for ($attempt = 1; $attempt -le ($RetryCount + 1); $attempt++) {
        if ($relativeDir -and $relativeDir -ne '.') {
            $remoteDir = "$TargetDir/$($relativeDir.Replace('\\', '/'))"
            & $AdbPath shell "mkdir -p '$(Escape-ShellSingleQuoted $remoteDir)'" | Out-Null
        }

        if ($attempt -gt 1) {
            Write-Log "  retry $attempt/$($RetryCount + 1)"
        }

adb shell "cd /sdcard/Music && mv 27.* 27_CN_DJ"        $cmd = 'chcp 65001>nul & cd /d "{0}" & tar -cf - -- "{1}" | "{2}" shell "cd ''{3}'' && tar -xf -"' -f (Escape-CmdArg $SourceDir), (Escape-CmdArg $relativePath), (Escape-CmdArg $AdbPath), (Escape-ShellSingleQuoted $TargetDir)

        cmd.exe /d /c $cmd | Out-Host
        $exitCode = $LASTEXITCODE
        if ($exitCode -ne 0) {
            Write-Log "  adb/tar exit code: $exitCode"
            continue
        }

        $remoteSize = Get-RemoteFileSize $remotePath
        if ($remoteSize -eq [string]$file.Length) {
            $success = $true
            break
        }

        Write-Log "  size mismatch local=$($file.Length) remote=$remoteSize"
    }

    if (-not $success) {
        Write-Log '  FAILED'
        $failed.Add($relativePath)
        continue
    }

    Write-Log "  OK size=$($file.Length)"
}

$escapedTarget = Escape-ShellSingleQuoted $TargetDir
$remoteCountCmd = 'sh -c "cd ''{0}''; find . -type f | wc -l"' -f $escapedTarget
$remoteCountRaw = & $AdbPath shell $remoteCountCmd 2>$null | Select-Object -First 1
$remoteCount = (($remoteCountRaw | Out-String).Trim() -replace '[^0-9]', '')
if (-not $remoteCount) {
    $remoteCount = '0'
}

Write-Log ''
Write-Log 'Transfer finished.'
Write-Log "Source file count: $total"
Write-Log "Remote file count: $remoteCount"
Write-Log "Failed count: $($failed.Count)"

if ($failed.Count -gt 0) {
    $failedLog = Join-Path $PSScriptRoot 'push_music_one_by_one_failed.txt'
    $failed | Set-Content $failedLog -Encoding UTF8
    Write-Log "Failed list saved to: $failedLog"
    exit 1
}
