$ErrorActionPreference = 'Stop'

$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$scope = Join-Path $PSScriptRoot '.local-mcp\scope.json'
if (-not (Test-Path -LiteralPath $scope)) {
    throw 'Configure the approved public case scope before starting MCP.'
}

if (-not (Get-NetTCPConnection -LocalPort 8021 -State Listen -ErrorAction SilentlyContinue)) {
    $serverArguments = '-m uvicorn app.public_case_mcp:local_app --factory --host 127.0.0.1 --port 8021 --no-proxy-headers'
    Start-Process -FilePath $python -WorkingDirectory $PSScriptRoot -ArgumentList $serverArguments `
        -WindowStyle Hidden -RedirectStandardError (Join-Path $PSScriptRoot '.local-mcp\server.log')
}

$runningBridge = Get-CimInstance Win32_Process -Filter "Name = 'wsl.exe'" | Where-Object {
    $_.CommandLine -match 'Nexent-Ubuntu.*pathology-mcp-bridge\.py'
}
if (-not $runningBridge) {
    $installedBridge = 'E:\Nexent\pathology-mcp-bridge.py'
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'pathology_relay\local_mcp_bridge.py') -Destination $installedBridge
    $wsl = Join-Path $env:SystemRoot 'System32\wsl.exe'
    Start-Process -FilePath $wsl -ArgumentList '-d Nexent-Ubuntu -u root --cd / -- python3 /mnt/e/Nexent/pathology-mcp-bridge.py' `
        -WindowStyle Hidden -RedirectStandardError 'E:\Nexent\pathology-mcp-bridge.log'
}
