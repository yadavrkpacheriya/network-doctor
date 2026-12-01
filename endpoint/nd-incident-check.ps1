<#
  Network Doctor - Incident check (read-only)
  --------------------------------------------------------------------------------------------------
  Run this on a PC that is behaving strangely. It CHANGES NOTHING: it only looks, and writes everything
  it finds to a text file next to itself, so the file can be carried back on the pen drive and read.

  Built 1 Dec 2026 for RAHUL's PC: a process calling itself find.exe, running from
  C:\ProgramData\VirtuContainer-<guid>\, with its file already deleted from disk, holding a TLS
  connection to a rented server in Amsterdam. The Run keys were clean, so it restarts from somewhere
  else - that is what this looks for.

  Unplug the network cable BEFORE running it.
#>
param([string]$OutDir = "")
$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference = "SilentlyContinue"
if (-not $OutDir) { $OutDir = $PSScriptRoot }
$out = Join-Path $OutDir ("incident-" + $env:COMPUTERNAME + "-" + (Get-Date -Format "yyyyMMdd-HHmm") + ".txt")
$lines = New-Object System.Collections.ArrayList
function W($t) { [void]$lines.Add($t); Write-Host $t }
function H($t) { W ""; W ("=" * 78); W "  $t"; W ("=" * 78) }

W "Network Doctor incident check"
W "PC        : $env:COMPUTERNAME"
W "User      : $env:USERNAME"
W "When      : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
W "Read-only : nothing on this PC is changed by this script"

H "Busiest processes (CPU seconds since they started)"
Get-Process | Sort-Object CPU -Descending | Select-Object -First 15 Name, Id,
    @{N='CPU_sec';E={[int]$_.CPU}}, @{N='RAM_MB';E={[int]($_.WorkingSet64/1MB)}}, Path |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

H "Programs running from places programs do not normally live"
# ProgramData, AppData, Temp, Public, a bare drive root: where something that installed itself hides.
$odd = Get-CimInstance Win32_Process | Where-Object {
    $_.ExecutablePath -match '\\ProgramData\\|\\AppData\\|\\Temp\\|\\Users\\Public\\|^[A-Z]:\\[^\\]+\.exe$' }
if ($odd) {
    foreach ($p in $odd) {
        W ("PID {0}  {1}" -f $p.ProcessId, $p.Name)
        W ("   path    : " + $p.ExecutablePath)
        W ("   command : " + $p.CommandLine)
        W ("   started : " + $p.CreationDate)
        W ("   parent  : " + $p.ParentProcessId)
        if ($p.ExecutablePath -and -not (Test-Path -LiteralPath $p.ExecutablePath)) {
            W "   *** THE FILE IS GONE FROM DISK WHILE THE PROGRAM IS STILL RUNNING - nothing honest does this"
        } else {
            $h = (Get-FileHash -LiteralPath $p.ExecutablePath -Algorithm SHA256).Hash
            $s = (Get-AuthenticodeSignature -LiteralPath $p.ExecutablePath).Status
            W ("   sha256  : " + $h)
            W ("   signed  : " + $s)
        }
        W ""
    }
} else { W "  none" }

H "Where things start themselves: scheduled tasks"
Get-ScheduledTask | Where-Object {
    ($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -match
    'ProgramData|AppData|\\Temp\\|powershell|mshta|wscript|cscript|rundll32|curl|bitsadmin|certutil' } |
    ForEach-Object {
        W ("{0}{1}" -f $_.TaskPath, $_.TaskName)
        foreach ($a in $_.Actions) { W ("   runs : " + $a.Execute + " " + $a.Arguments) }
        W ("   state: " + $_.State)
    }

H "Where things start themselves: services"
Get-CimInstance Win32_Service | Where-Object {
    $_.PathName -match 'ProgramData|AppData|\\Temp\\|\\Users\\' } |
    Select-Object Name, State, StartMode, PathName | Format-List | Out-String -Width 200 |
    ForEach-Object { W $_ }

H "Where things start themselves: WMI subscriptions (a favourite hiding place)"
Get-CimInstance -Namespace root\subscription -Class __EventFilter |
    Select-Object Name, Query | Format-List | Out-String | ForEach-Object { W $_ }
Get-CimInstance -Namespace root\subscription -Class CommandLineEventConsumer |
    Select-Object Name, CommandLineTemplate | Format-List | Out-String | ForEach-Object { W $_ }

H "Where things start themselves: Run keys and Startup folders"
foreach ($k in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
                 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run',
                 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
                 'HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
                 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run')) {
    W $k
    $v = Get-ItemProperty -Path $k
    if ($v) { $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } |
              ForEach-Object { W ("   {0} = {1}" -f $_.Name, $_.Value) } }
}
foreach ($d in @("$env:ProgramData\Microsoft\Windows\Start Menu\Programs\StartUp",
                 "$env:AppData\Microsoft\Windows\Start Menu\Programs\Startup")) {
    W $d
    Get-ChildItem -LiteralPath $d -Force | ForEach-Object { W ("   " + $_.Name) }
}

H "Suspicious folders in ProgramData / AppData (newest 40)"
Get-ChildItem "$env:ProgramData", "$env:LOCALAPPDATA", "$env:APPDATA" -Directory -Force |
    Sort-Object LastWriteTime -Descending | Select-Object -First 40 FullName, LastWriteTime |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

H "Connections out of this PC right now"
$procs = @{}; Get-Process | ForEach-Object { $procs[$_.Id] = $_.ProcessName }
Get-NetTCPConnection -State Established | ForEach-Object {
    [pscustomobject]@{ Remote = $_.RemoteAddress; Port = $_.RemotePort
                       Process = $procs[[int]$_.OwningProcess]; PID = $_.OwningProcess } } |
    Sort-Object Remote | Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

H "Anti-virus: what it is, and what it has been told to ignore"
Get-CimInstance -Namespace root\SecurityCenter2 -Class AntiVirusProduct |
    Select-Object displayName, productState | Format-List | Out-String | ForEach-Object { W $_ }
$pref = Get-MpPreference
if ($pref) {
    W "Defender exclusions - paths:"
    $pref.ExclusionPath | ForEach-Object { W ("   " + $_) }
    W "Defender exclusions - processes:"
    $pref.ExclusionProcess | ForEach-Object { W ("   " + $_) }
}

H "Recently created programs where droppers land (last 14 days, newest 40)"
# Deliberately NOT the whole of C:. A full-disk sweep takes many minutes and hammers the disk on an office
# PC, and everything found today - and everything this script looks at above - was in these folders anyway.
$hunt = @("$env:ProgramData", "$env:LOCALAPPDATA", "$env:APPDATA", "$env:windir\Temp",
          "C:\Users\Public", "C:\") | Where-Object { Test-Path $_ }
Get-ChildItem $hunt -Include *.exe, *.dll, *.ps1, *.bat, *.vbs, *.js -Recurse -Depth 4 -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.CreationTime -gt (Get-Date).AddDays(-14) -and
                   $_.FullName -notmatch '\\Windows\\(WinSxS|servicing|SoftwareDistribution|Installer)\\' } |
    Sort-Object CreationTime -Descending | Select-Object -First 40 FullName, Length, CreationTime |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

H "Network Doctor agent on this PC"
$a = Join-Path $env:ProgramData "NetworkDoctor\networkdoctor-agent.ps1"
if (Test-Path $a) { W ((Select-String '\$AgentVersion = ' $a | Select-Object -First 1).Line) }
else { W "  not installed" }
schtasks /Query /TN "NetworkDoctor Agent" /V /FO LIST 2>$null |
    Select-String "Status|Last Run|Last Result|Run As" | ForEach-Object { W ("  " + $_.Line.Trim()) }

$lines | Set-Content -LiteralPath $out -Encoding UTF8
Write-Host ""
Write-Host "  Saved to: $out" -ForegroundColor Green
Write-Host "  Copy that file back and send it." -ForegroundColor Green
