#Requires -RunAsAdministrator
[CmdletBinding()]
param(
    [ValidateSet('Status', 'Restore', 'Stop', 'Start')][string]$Action = 'Status',
    [ValidateRange(1, 120)][int]$Minutes = 15
)
$ErrorActionPreference = 'Stop'
$name = 'HomeScreenTime'
$root = Join-Path $env:ProgramFiles $name
$python = Join-Path $root 'runtime\python.exe'

switch ($Action) {
    'Status' {
        Get-Service -Name $name
        & $python -I -B -m screentime.service status
        if ($LASTEXITCODE -ne 0) { throw 'Service status file is unavailable.' }
    }
    'Restore' {
        & $python -I -B -m screentime.service restore $Minutes
        if ($LASTEXITCODE -ne 0) { throw 'Could not grant the temporary restoration.' }
    }
    'Stop' {
        Set-Service -Name $name -StartupType Disabled
        Stop-Service -Name $name
        (Get-Service $name).WaitForStatus('Stopped', [TimeSpan]::FromSeconds(20))
        Write-Host 'The service stopped. Its temporary network filters are released.'
    }
    'Start' {
        Set-Service -Name $name -StartupType Automatic
        Start-Service -Name $name
        (Get-Service $name).WaitForStatus('Running', [TimeSpan]::FromSeconds(20))
    }
}
