# Week 7 assignment, E3: make all four evidence files in one go.
# Run on the LAPTOP, in PowerShell, from your week7 folder:
#
#   $env:LAB_USERNAME = "netops"; $env:LAB_PASSWORD = "netops-pass"   # environment only, never in a file
#   powershell -ExecutionPolicy Bypass -File .\evidence.ps1 -Id NNNN    # NNNN = last 4 digits of your student ID
#
# Needs: the apilab network and the client container running (lab Step 0), with
# 'pip install requests pyyaml' done inside it. For each file it restarts the API fresh,
# then runs evidence.sh inside the client.
param([Parameter(Mandatory = $true)][ValidatePattern('^\d{4}$')][string]$Id)

if (-not $env:LAB_USERNAME -or -not $env:LAB_PASSWORD) {
    Write-Host 'Set the credentials first:  $env:LAB_USERNAME = "netops"; $env:LAB_PASSWORD = "netops-pass"' -ForegroundColor Red
    exit 1
}
docker inspect client *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "The client container isn't running. Start it in another PowerShell window (lab Step 0) and run 'pip install requests pyyaml' in it." -ForegroundColor Red
    exit 1
}

$lab = "${PSScriptRoot}:/lab"

function Start-FreshApi([string[]]$Extra = @()) {
    docker rm -f api *> $null
    docker run -d --name api --network apilab -v $lab -w /lab python:3.12 python3 labapi.py --id $Id @Extra | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "Could not start the API." -ForegroundColor Red; exit 1 }
    Start-Sleep -Seconds 2
}

function Invoke-Evidence([string]$Mode) {
    Write-Host "`n########## $Mode ##########" -ForegroundColor Cyan
    # tr strips Windows line endings, in case evidence.sh was saved with CRLF
    docker exec -e LAB_USERNAME -e LAB_PASSWORD client bash -c "tr -d '\r' < evidence.sh | bash -s $Mode"
    if ($LASTEXITCODE -ne 0) { Write-Host "$Mode failed: read the output above." -ForegroundColor Red; exit 1 }
}

Start-FreshApi
Invoke-Evidence "dry-run"

Start-FreshApi
Invoke-Evidence "apply"
Invoke-Evidence "second-run"          # same API, chaos still on

Start-FreshApi @("--token-ttl", "3", "--rate", "2")
Invoke-Evidence "expiry"

docker rm -f api *> $null
Write-Host "`nDone. Check evidence\dry-run.txt, apply.txt, second-run.txt and expiry.txt, then commit them." -ForegroundColor Green
