param([ValidateSet('setup','start','check','stop')][string]$Action, [string]$Python, [int]$Port = 8765)
$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$venv = Join-Path $root '.venv\Scripts\python.exe'
if ($env:COMPTAFLOW_VENV_PYTHON) { $venv = (Resolve-Path -LiteralPath $env:COMPTAFLOW_VENV_PYTHON).Path }
$data = Join-Path $root 'data'
$db = Join-Path $data 'demo.sqlite3'
$keyFile = Join-Path $data 'storage.key'
$pidFile = Join-Path $data "workspace.windows.$Port.pid"
$baseUrl = "http://127.0.0.1:$Port"
$previousKey = $env:COMPTAFLOW_STORAGE_KEY

function Invoke-Python {
    & $venv @args
    if ($LASTEXITCODE -ne 0) { throw "Python command failed (exit $LASTEXITCODE)." }
}
function Get-OwnedWorkspace {
    if (-not (Test-Path -LiteralPath $pidFile)) { return }
    $serverId = 0
    if (-not [int]::TryParse((Get-Content -LiteralPath $pidFile -Raw), [ref]$serverId)) { return }
    $candidate = Get-CimInstance Win32_Process -Filter "ProcessId = $serverId"
    $expected = '-m app.web --db "' + $db + '" serve --port ' + $Port + ' --pid-file "' + $pidFile + '"'
    if ($candidate -and $candidate.Name -ieq 'python.exe' -and
        $candidate.CommandLine.EndsWith($expected, [StringComparison]::OrdinalIgnoreCase) -and
        (Get-Item -LiteralPath $pidFile).LastWriteTime -ge $candidate.CreationDate) {
        Get-Process -Id $serverId -ErrorAction SilentlyContinue
    }
}

Push-Location $root
try {
    if ($Action -eq 'setup') {
        if (-not (Test-Path -LiteralPath $venv)) {
            if ($Python) { & $Python -m venv .venv } else { & py -3.12 -m venv .venv }
            if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 is required.' }
        }
        Invoke-Python -c 'import sys; sys.exit(sys.version_info[:2] != (3, 12))'
        Invoke-Python -m pip install -r requirements.txt
        Invoke-Python -m pip check
        New-Item -ItemType Directory -Path $data -Force | Out-Null
        if (-not (Test-Path -LiteralPath $keyFile)) {
            $key = $previousKey
            if (-not $key -and (Test-Path -LiteralPath $db)) {
                throw 'Set the existing COMPTAFLOW_STORAGE_KEY before adopting this database.'
            }
            if (-not $key) {
                $bytes = New-Object byte[] 32
                $random = [Security.Cryptography.RandomNumberGenerator]::Create()
                try { $random.GetBytes($bytes) } finally { $random.Dispose() }
                $key = [Convert]::ToBase64String($bytes)
            }
            if ([Convert]::FromBase64String($key).Length -ne 32) { throw 'Expected a 32-byte storage key.' }
            $stream = [IO.File]::Open($keyFile, [IO.FileMode]::CreateNew)
            $stream.Dispose()
            try {
                $acl = Get-Acl -LiteralPath $keyFile
                $identity = [Security.Principal.WindowsIdentity]::GetCurrent().User
                $acl.SetAccessRuleProtection($true, $false)
                foreach ($rule in $acl.Access) { $acl.RemoveAccessRuleAll($rule) }
                $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($identity, 'FullControl', 'Allow'))
                Set-Acl -LiteralPath $keyFile -AclObject $acl
                $encoded = [Text.Encoding]::ASCII.GetBytes($key + "`n")
                $stream = [IO.File]::Open($keyFile, [IO.FileMode]::Open)
                try { $stream.Write($encoded, 0, $encoded.Length) } finally { $stream.Dispose() }
            } catch {
                Remove-Item -LiteralPath $keyFile
                throw
            }
        }
    }
    if ($Action -ne 'stop') {
        $env:COMPTAFLOW_STORAGE_KEY = (Get-Content -LiteralPath $keyFile -Raw).Trim()
        Invoke-Python -m app.web --db $db check
    }
    switch ($Action) {
        'setup' {
            Invoke-Python -m scripts.probe_demo local
            Invoke-Python -m scripts.probe_demo ocr
        }
        'start' {
            $lockFile = Join-Path $data 'startup.windows.lock'
            $lock = [IO.File]::Open($lockFile, [IO.FileMode]::OpenOrCreate, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
            try {
                if (Get-OwnedWorkspace) { Write-Output "ComptaFlow is running at $baseUrl"; return }
                if (Test-Path -LiteralPath $pidFile) { Remove-Item -LiteralPath $pidFile }
                $arguments = '-m app.web --db "' + $db + '" serve --port ' + $Port + ' --pid-file "' + $pidFile + '"'
                $process = Start-Process -FilePath $venv -ArgumentList $arguments -WorkingDirectory $root -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $data "workspace.windows.$Port.log") -RedirectStandardError (Join-Path $data "workspace.windows.$Port.err")
                for ($attempt = 0; $attempt -lt 25; $attempt++) {
                    if ($process.HasExited) { break }
                    if (Test-Path -LiteralPath $pidFile) {
                        if (Get-OwnedWorkspace) { Write-Output "ComptaFlow is running at $baseUrl"; return }
                    }
                    Start-Sleep -Milliseconds 400
                }
                throw "The workspace failed to start. See data/workspace.windows.$Port.err."
            } finally { $lock.Dispose() }
        }
        'check' {
            Invoke-Python -m pip check
            Invoke-Python -c "import urllib.request; print(urllib.request.build_opener(urllib.request.ProxyHandler({})).open('$baseUrl/health/readiness', timeout=10).read().decode())"
        }
        'stop' {
            $workspace = Get-OwnedWorkspace
            if ($workspace) {
                Stop-Process -InputObject $workspace
                $workspace.WaitForExit(5000) | Out-Null
                Remove-Item -LiteralPath $pidFile
            }
            Write-Output 'ComptaFlow workspace stopped.'
        }
    }
} finally {
    $env:COMPTAFLOW_STORAGE_KEY = $previousKey
    Pop-Location
}
