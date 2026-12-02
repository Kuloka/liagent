# liagent installer for Windows
# Run:  powershell -ExecutionPolicy Bypass -File install.ps1
$ErrorActionPreference = "Stop"
$Dir = $PSScriptRoot

Write-Host ">> virtual environment"
python -m venv "$Dir\.venv"
& "$Dir\.venv\Scripts\python.exe" -m pip install -q --upgrade pip
& "$Dir\.venv\Scripts\python.exe" -m pip install -q -r "$Dir\requirements.txt"

Write-Host ">> voice (optional)"
& "$Dir\.venv\Scripts\python.exe" -m pip install -q -r "$Dir\requirements-voice.txt"
if ($LASTEXITCODE -ne 0) { Write-Host "   voice packages failed - everything else works" }

Write-Host ">> launcher liagent.cmd"
$launcher = "@echo off`r`nset PYTHONUTF8=1`r`n`"%~dp0.venv\Scripts\python.exe`" `"%~dp0agent.py`" %*`r`nif errorlevel 1 pause`r`n"
[IO.File]::WriteAllText("$Dir\liagent.cmd", $launcher)

$userPath = [Environment]::GetEnvironmentVariable("Path", "User")
if (-not $userPath) { $userPath = "" }
if (($userPath -split ";") -notcontains $Dir) {
    [Environment]::SetEnvironmentVariable("Path", (($userPath.TrimEnd(";")) + ";" + $Dir), "User")
    Write-Host ">> added $Dir to user PATH (open a new terminal)"
}

Write-Host ""
Write-Host "Done. In a NEW terminal:"
Write-Host "  liagent --key   (pick a provider, paste its key; input is hidden)"
Write-Host "  liagent"
