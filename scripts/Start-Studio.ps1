param([ValidateRange(1,65535)][int]$Port=8765,[switch]$Background)
$ErrorActionPreference='Stop'
$icdRoot=Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $icdRoot
$icdPython=Join-Path $icdRoot '.venv\Scripts\python.exe'
if(-not (Test-Path -LiteralPath $icdPython)){throw 'Install ICD into .venv first; see README.md.'}
$icdWorkspace=Join-Path $icdRoot '.icd'
New-Item -ItemType Directory -Force -Path $icdWorkspace | Out-Null
$icdTokenFile=Join-Path $icdWorkspace 'session.token'
if(Test-Path -LiteralPath $icdTokenFile){$env:ICD_SESSION_TOKEN=[IO.File]::ReadAllText($icdTokenFile).Trim()}
elseif(-not $env:ICD_SESSION_TOKEN){$env:ICD_SESSION_TOKEN=(& $icdPython -c 'import secrets; print(secrets.token_hex(32))').Trim()}
if($env:ICD_SESSION_TOKEN.Length -lt 32){throw 'Session token must contain at least 32 characters.'}
[IO.File]::WriteAllText($icdTokenFile,$env:ICD_SESSION_TOKEN)
Write-Host "ICD Studio: http://127.0.0.1:$Port/"
Write-Host "Session token file: $icdTokenFile"
Write-Host "Copy token with: Get-Content -Raw '$icdTokenFile' | Set-Clipboard"
if($Background){
    $icdServer=Start-Process -FilePath $icdPython -ArgumentList @('-m','icd','studio','--port',$Port) -WorkingDirectory $icdRoot -WindowStyle Hidden -RedirectStandardOutput (Join-Path $icdWorkspace 'studio.stdout.log') -RedirectStandardError (Join-Path $icdWorkspace 'studio.stderr.log') -PassThru
    Write-Host "Background launcher PID: $($icdServer.Id)"
}else{
    Write-Host 'Keep this terminal open. Press Ctrl+C to stop and preserve queued work.'
    & $icdPython -m icd studio --port $Port
    exit $LASTEXITCODE
}
