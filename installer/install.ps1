#Requires -RunAsAdministrator
[CmdletBinding(DefaultParameterSetName = 'ByName')]
param(
    [Parameter(Mandatory, ParameterSetName = 'ByName')][ValidateNotNullOrEmpty()][string]$ChildAccount,
    [Parameter(Mandatory, ParameterSetName = 'BySid')][ValidateNotNullOrEmpty()][string]$ChildSid,
    [ValidateRange(1, 1440)][int]$AllowanceMinutes = 5,
    [string]$StartTime = '08:00',
    [string]$EndTime = '21:00'
)
$ErrorActionPreference = 'Stop'
$name = 'HomeScreenTime'
$source = Split-Path -Parent $PSScriptRoot
$root = Join-Path $env:ProgramFiles $name
if (-not [Environment]::Is64BitProcess) { throw 'Open 64-bit Windows PowerShell as administrator.' }
if (Get-Service -Name $name -ErrorAction SilentlyContinue) {
    throw 'Screen Time service already exists. Use manage.ps1 for status or recovery.'
}
if (Test-Path -LiteralPath $root) { throw "The installation folder already exists: $root" }
if ($PSCmdlet.ParameterSetName -eq 'BySid') {
    try {
        $sid = [System.Security.Principal.SecurityIdentifier]::new($ChildSid.Trim())
    } catch {
        throw 'Enter the SID from whoami /user while signed in to the child account.'
    }
    $child = Get-LocalUser -SID $sid -ErrorAction SilentlyContinue
} else {
    $account = $ChildAccount.Trim()
    $machinePrefix = "$($env:COMPUTERNAME)\"
    if ($account.StartsWith($machinePrefix, [StringComparison]::OrdinalIgnoreCase)) {
        $account = $account.Substring($machinePrefix.Length)
    }
    $child = Get-LocalUser | Where-Object { $_.Name -eq $account }
}
if (-not $child) {
    throw 'Child account not found. Run whoami /user in the child session and pass its SID with -ChildSid, or pass the exact Name from Get-LocalUser with -ChildAccount.'
}
$targetSid = $child.SID.Value
if (-not $child.Enabled) {
    throw 'The selected Windows account is disabled. Select the account the child signs in with.'
}
if ($targetSid -notmatch '^S-1-5-21-(\d+-){3}\d{4,}$') {
    throw 'The selected SID is not a regular local account. Select the existing standard user.'
}
$installerSid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
if ($targetSid -eq $installerSid) {
    throw 'The selected SID is the account running this installer. Run it from a separate parent administrator account.'
}
$adminGroup = Get-LocalGroup -SID 'S-1-5-32-544'
if (Get-LocalGroupMember -Group $adminGroup | Where-Object { $_.SID.Value -eq $targetSid }) {
    throw 'The selected SID is a member of the local Administrators group. Select the child standard user.'
}
if (-not (Test-Path -LiteralPath (Join-Path $source 'runtime\python.exe'))) {
    throw 'Extract the complete Windows x64 ZIP into a folder controlled by Admin.'
}

function Assert-NativeSuccess([string]$Description) {
    if ($LASTEXITCODE -ne 0) { throw "$Description failed with exit code $LASTEXITCODE." }
}

New-Item -Type Directory -Path $root | Out-Null
$serviceCreated = $false
try {
    & icacls.exe $root /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-32-545:(OI)(CI)RX' | Out-Null
    Assert-NativeSuccess 'Securing the program folder'
    $data = Join-Path $root 'data'
    New-Item -Type Directory -Path $data | Out-Null
    & icacls.exe $data /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
    Assert-NativeSuccess 'Securing the settings and usage folder'

    foreach ($folder in 'runtime', 'screentime', 'installer') {
        Copy-Item -LiteralPath (Join-Path $source $folder) -Destination $root -Recurse
    }
    $python = Join-Path $root 'runtime\python.exe'
    $zone = (Get-TimeZone).Id
    & $python -I -B -m screentime.service prepare $targetSid $StartTime $EndTime $AllowanceMinutes $zone
    Assert-NativeSuccess 'Creating the initial network-only schedule'
    & $python -I -B -m screentime.service probe
    Assert-NativeSuccess 'The temporary Windows Filtering Platform probe'

    $bin = '"{0}" -I -B -m screentime.service run' -f $python
    New-Service -Name $name -BinaryPathName $bin -DisplayName 'Home Screen Time' -StartupType Automatic -DependsOn 'BFE' | Out-Null
    $serviceCreated = $true
    & sc.exe sdset $name 'D:P(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;SY)(A;;CCDCLCSWRPWPDTLOCRSDRCWDWO;;;BA)(A;;LCRC;;;AU)' | Out-Null
    Assert-NativeSuccess 'Securing the Windows service'
    & $python -I -B -m screentime.service recovery
    Assert-NativeSuccess 'Configuring limited service restarts'

    Start-Service -Name $name
    (Get-Service -Name $name).WaitForStatus('Running', [TimeSpan]::FromSeconds(12))
    Write-Host "Installed $name for $($child.Name)."
    Write-Host "Local parent controls: $root\installer\manage.ps1"
} catch {
    $statusFile = Join-Path $root 'data\status.json'
    if (Test-Path -LiteralPath $statusFile) {
        Write-Warning (Get-Content -LiteralPath $statusFile -Raw)
    }
    if ($serviceCreated) {
        Stop-Service -Name $name -ErrorAction SilentlyContinue
        & sc.exe delete $name | Out-Null
    }
    Remove-Item -LiteralPath $root -Force -Recurse -ErrorAction SilentlyContinue
    throw
}
