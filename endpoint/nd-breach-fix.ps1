<#
  Network Doctor - Breach fix (contained, reversible)
  --------------------------------------------------------------------------------------------------
  Runs AFTER nd-incident-check. It cuts the intruder off, stops it, removes what restarts it, and puts
  its files in quarantine - and it can all be undone, because:

    * nothing is deleted. Files are MOVED to C:\ProgramData\NetworkDoctor\quarantine\<date>\.
    * every change is written to an undo file next to the report, so a mistake can be put back.
    * only these places are ever touched: ProgramData, AppData, Temp, Users\Public, and a drive root.
      C:\Windows and C:\Program Files are never touched by this script, whatever is found there.
    * nothing happens until you type YES. Run it with -WhatIf to see the plan and change nothing.

  Built 1 Dec 2026 for RAHUL's PC: find.exe from C:\ProgramData\VirtuContainer-<guid>\, its file deleted
  from disk while running, 0% CPU but a TLS session held open to 46.8.127.244:443 in Amsterdam.

  What this CANNOT do, said plainly: it cannot prove a PC is clean afterwards. Something that deleted its
  own file may have left more behind than any script can find. For a PC that holds accounts data, the only
  certain answer is to copy the data off and rebuild Windows from clean media. This buys you a safe PC to
  work on today and the evidence to decide that.
#>
[CmdletBinding()]
# NB: not $Pid - PowerShell owns that name and assigning it fails at launch.
param([switch]$WhatIf, [int[]]$TargetPid = @(), [string[]]$Block = @(), [string]$OutDir = "", [switch]$Yes)

$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference = "SilentlyContinue"
$stamp = Get-Date -Format "yyyyMMdd-HHmm"
if (-not $OutDir) { $OutDir = $PSScriptRoot }
# One file per PC, added to on every run - so a PC is one file to send, holding everything ever found
# on it. The undo list stays its own file, because it has to remain a clean list of commands.
$report = Join-Path $OutDir ("NetworkDoctor-" + $env:COMPUTERNAME + ".txt")
$undo = Join-Path $OutDir ("undo-" + $env:COMPUTERNAME + "-" + $stamp + ".txt")
$quar = Join-Path $env:ProgramData ("NetworkDoctor\quarantine\" + $stamp)
$log = New-Object System.Collections.ArrayList
$undoLines = New-Object System.Collections.ArrayList

function W($t, $c = "Gray") { [void]$log.Add($t); Write-Host $t -ForegroundColor $c }
# NOT 'H': PowerShell resolves aliases before functions, and H is the built-in alias for Get-History.
# Every header call failed silently and no report ever carried its section titles. Found 1 Dec.
function Section($t) { W ""; W ("-" * 78) "DarkGray"; W "  $t" "Cyan"; W ("-" * 78) "DarkGray" }
function U($t) { [void]$undoLines.Add($t) }

function Save-Beside($content, $first, [switch]$Append) {
    # one array expression meant a fallback that could not be built threw away the whole list, including
    # the primary path - so a perfectly writable folder got nothing. Built one at a time now.
    $leaf = Split-Path -Leaf $first
    $cands = @()
    foreach ($d in @((Split-Path -Parent $first), [Environment]::GetFolderPath("Desktop"), $env:ProgramData)) {
        if (-not $d) { continue }
        try { $cands += (Join-Path $d $leaf) } catch {}
    }
    foreach ($try in $cands) {
        try {
            if ($Append) {
                $head = @("", ("#" * 90),
                          ("#  FIX  -  {0}  -  {1}" -f $env:COMPUTERNAME, (Get-Date -Format "yyyy-MM-dd HH:mm:ss")),
                          ("#" * 90), "")
                ($head + $content) | Add-Content -LiteralPath $try -Encoding UTF8 -ErrorAction Stop
            } else {
                $content | Set-Content -LiteralPath $try -Encoding UTF8 -ErrorAction Stop
            }
            if (Test-Path -LiteralPath $try) { return $try }
        } catch {}
    }
    return ""
}

# Only these places. A path outside them is reported and left alone, always.
# An empty entry would turn "\*" into a pattern that any UNC path matches, so empties are dropped and each
# one has a literal fallback: an environment variable that is missing must never widen what this touches.
$SAFE = @("$env:ProgramData", "$env:LOCALAPPDATA", "$env:APPDATA", "$env:TEMP", "$env:windir\Temp",
          "C:\ProgramData", "C:\Users\Public") | Where-Object { $_ -and $_ -match '^[A-Za-z]:\\' } |
        Select-Object -Unique
# This tool's own folder is never a target, whatever else matches.
$OURS = if ($env:ProgramData) { $env:ProgramData + "\NetworkDoctor" } else { "C:\ProgramData\NetworkDoctor" }
function In-Scope($path) {
    if (-not $path) { return $false }
    if ($OURS -and $path -like ($OURS + "\*")) { return $false }
    foreach ($s in $SAFE) { if ($path -like ($s + "\*")) { return $true } }
    # ANY user's profile, not only the one running this. On MUKESH-DESIGN the loader sat in the
    # Administrator profile while the script ran as another user, so it was out of scope and invisible.
    if ($path -match '(?i)^[A-Za-z]:\\Users\\[^\\]+\\AppData\\') { return $true }
    return ($path -match '^[A-Za-z]:\\[^\\]+\.(exe|dll|ps1|bat|vbs|js)$')   # dropped at a drive root
}
# 1 Dec, learnt the hard way on RAHUL-ACCOUNTS: this script removed WinDefend, WdNisSvc and MDCoreSvc,
# because Windows Defender's own platform binaries live under C:\ProgramData\Microsoft\Windows Defender\.
# "Not in C:\Windows" is NOT the same as "not part of Windows". Anything security or OS related is refused
# by name now, wherever it lives, and the rule is tested.
$PROTECTED = @(
    '\\ProgramData\\Microsoft\\',          # Defender's platform folder, Windows' own data
    '\\ProgramData\\Sophos\\',             # the anti-virus that is actually guarding these PCs
    '\\ProgramData\\Package Cache\\',      # Microsoft installer cache
    '\\ProgramData\\NetworkDoctor\\',      # ours
    '\\AppData\\Local\\Microsoft\\(Edge|EdgeUpdate|EdgeCore|OneDrive|Teams|WindowsApps)',
    '\\AppData\\Local\\Package Cache\\',     # the installer cache lives here as well as in ProgramData
    '\\AppData\\Local\\Programs\\(Autodesk|Lenovo|Microsoft|Python|Git)\\',
    '\\AppData\\Local\\PowerToys',                 # Microsoft PowerToys
    '\\ProgramData\\Mozilla-1de4eec8-1241-4177-a864-e594e8d1fb38',  # Firefox's updater, same GUID everywhere
    '\\ProgramData\\Mozilla'
)
# NOT a vendor name under AppData. On RAHUL-ACCOUNTS there were two "Opera scheduled Autoupdate" tasks and
# Opera was not installed at all - trusting the folder name would have shielded exactly what mattered.
# Services and tasks belonging to these never qualify, whatever folder they run from.
$PROTECTED_NAMES = @('windefend', 'wdnissvc', 'mdcoresvc', 'wdfilter', 'wdboot', 'wdnisdrv', 'sense',
                     'securityhealthservice', 'sophos', 'savservice', 'hitmanpro', 'sntpservice',
                     'networkdoctor', 'msiexec', 'trustedinstaller', 'wuauserv', 'bits')

function Never-Touch($path) {
    if (-not $path) { return $true }
    if ($path -match '^[A-Za-z]:\\Windows\\' -or $path -match '^[A-Za-z]:\\Program Files') { return $true }
    foreach ($p in $PROTECTED) { if ($path -match $p) { return $true } }
    return $false
}

function Looks-Planted($target) {
    # The evidence that something was planted, rather than installed. Any one of these is enough when the
    # target sits in a user-writable place; a real updater fails all four.
    if (-not $target) { return $false }
    $t = [Environment]::ExpandEnvironmentVariables($target).Trim('"')
    # Both the expanded form and the literal %windir% / %SystemRoot% / %ProgramFiles% spellings: a task
    # that names a Windows program must not look "missing" merely because a variable did not expand.
    if ($t -match '(?i)^"?([A-Za-z]:\\(Windows|Program Files)|%(windir|SystemRoot|ProgramFiles|ProgramW6432)%)') {
        # a Windows or Program Files program: judge it only by what it is TOLD to run, never by itself
        if ($t -notmatch '(?i)\\(AppData|ProgramData|Temp|Users\\Public)\\') { return $false }
    }
    if ($t -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-') { return $true }   # GUID folder
    if ($t -match '\\[0-9a-f]{8,}\\') { return $true }                                 # random hex folder
    if ($t -match '(?i)msiexec.*\.msi' -and $t -match '(?i)\\(AppData|ProgramData|Temp)\\') { return $true }
    $exe = if ($t -match '(?i)^(.*?\.exe)') { $Matches[1] } else { $t }
    if ($exe -match '(?i)\.exe$' -and -not (Test-Path -LiteralPath $exe)) { return $true } # target is gone
    if (Test-Path -LiteralPath $exe) {
        # Fail CLOSED: only a POSITIVE "this is unsigned" counts. An error, a locked file or an empty
        # result must never be read as evidence - that is how PowerToys ended up flagged on BRIJESH.
        $st = $null
        try { $st = "$((Get-AuthenticodeSignature -LiteralPath $exe -ErrorAction Stop).Status)" } catch { return $false }
        if (-not $st) { return $false }
        if ($st -in @("NotSigned", "HashMismatch", "NotTrusted")) { return $true }
    }
    return $false
}

function Protected-Name($name) {
    $n = "$name".ToLower()
    foreach ($p in $PROTECTED_NAMES) { if ($n -like "*$p*") { return $true } }
    return $false
}

W "Network Doctor - breach fix"
W "PC   : $env:COMPUTERNAME"
W "When : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
if ($WhatIf) { W "MODE : plan only - nothing on this PC will be changed" "Yellow" }

# ---------------------------------------------------------------- 1. what is there
Section "1 of 7 - what is running from a place programs do not normally live"
$bad = @()
foreach ($p in @(Get-CimInstance Win32_Process)) {
    $exe = $p.ExecutablePath
    if (-not (In-Scope $exe) -or (Never-Touch $exe)) { continue }
    # 1 Dec, from four office PCs: being in AppData is not evidence. Autodesk Genuine Service, Lenovo
    # Service Bridge and Windows' own DismHost all live there, all signed, all fine. A process has to look
    # planted - deleted file, GUID/hex folder, or no valid signature - exactly like a task or a service.
    if (-not (Looks-Planted $exe)) { continue }
    $gone = -not (Test-Path -LiteralPath $exe)
    $conns = @(Get-NetTCPConnection -OwningProcess $p.ProcessId -State Established)
    $bad += [pscustomobject]@{ Pid = $p.ProcessId; Name = $p.Name; Path = $exe; Gone = $gone
                               Conns = $conns; Dir = (Split-Path -Parent $exe) }
}
foreach ($pidWanted in $TargetPid) {
    if ($bad.Pid -notcontains $pidWanted) {
        $p = Get-CimInstance Win32_Process -Filter "ProcessId=$pidWanted"
        if ($p) { $bad += [pscustomobject]@{ Pid = $p.ProcessId; Name = $p.Name; Path = $p.ExecutablePath
                                             Gone = (-not (Test-Path -LiteralPath $p.ExecutablePath))
                                             Conns = @(Get-NetTCPConnection -OwningProcess $p.ProcessId -State Established)
                                             Dir = (Split-Path -Parent $p.ExecutablePath) } }
    }
}
if (-not $bad) { W "  nothing found" "Green" }
foreach ($b in $bad) {
    W ("  PID {0}  {1}" -f $b.Pid, $b.Name) "Yellow"
    W ("     path : " + $b.Path)
    if ($b.Gone) { W "     *** its file is GONE from disk while it is still running" "Red" }
    foreach ($c in $b.Conns) { W ("     talks to : {0}:{1}" -f $c.RemoteAddress, $c.RemotePort) "Red" }
}

Section "2 of 7 - what would start it again"
$tasks = @(Get-ScheduledTask | Where-Object {
    $line = ($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " "
    # It must point somewhere a user can write AND look planted (see Looks-Planted). That is what caught
    # the "Opera scheduled Autoupdate" tasks on a PC with no Opera installed, and the "worldview" task that
    # silently re-installed an .msi from a random hex folder.
    ($line -match '(?i)\\(AppData|ProgramData|Temp|Users\\Public)\\') -and (Looks-Planted $line) -and
    -not (Never-Touch $line) -and -not (Protected-Name $_.TaskName) })
foreach ($t in $tasks) { W ("  task    : {0}{1}  ->  {2}" -f $t.TaskPath, $t.TaskName, ($t.Actions[0].Execute)) "Yellow" }
$svcs = @(Get-CimInstance Win32_Service | Where-Object {
    $bin = ($_.PathName -replace '^"|".*$','')
    (In-Scope $bin) -and -not (Never-Touch $bin) -and -not (Protected-Name $_.Name) -and (Looks-Planted $bin)
})
foreach ($s in $svcs) { W ("  service : {0}  ->  {1}" -f $s.Name, $s.PathName) "Yellow" }
$runHits = @()
foreach ($k in @('HKCU:\Software\Microsoft\Windows\CurrentVersion\Run',
                 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Run',
                 'HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce',
                 'HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce')) {
    $v = Get-ItemProperty -Path $k
    if (-not $v) { continue }
    $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object {
        $val = [string]$_.Value
        if ((In-Scope ($val -replace '^"|".*$','')) -and -not (Never-Touch $val)) {
            $runHits += [pscustomobject]@{ Key = $k; Name = $_.Name; Value = $val }
            W ("  run key : {0}\{1} = {2}" -f $k, $_.Name, $val) "Yellow"
        }
    }
}
# ProgramData holds the modules; the loader itself sat in AppData\Local\Programs\<random hex>\ with its
# .msi beside it, and a folder borrowing a browser's name. All three shapes, every user profile.
$folders = @()
$where = @("$env:ProgramData") + @(Get-ChildItem "C:\Users" -Directory -Force -ErrorAction SilentlyContinue |
           ForEach-Object { Join-Path $_.FullName "AppData\Local\Programs"; Join-Path $_.FullName "AppData\Local" })
foreach ($root in ($where | Select-Object -Unique)) {
    if (-not (Test-Path $root)) { continue }
    $folders += @(Get-ChildItem $root -Directory -Force -ErrorAction SilentlyContinue | Where-Object {
        if ((Never-Touch $_.FullName) -or (Protected-Name $_.Name)) { return $false }
        # Named like a dropper: Something-<guid>, or a folder of random hex.
        if ($_.Name -match '^[A-Za-z]+-[0-9a-f]{8}-' -or $_.Name -match '^[0-9a-f]{8,}$') { return $true }
        # Nothing else. The rule that judged a folder by its contents being unsigned took CamScanner,
        # a codec pack and Rakesh's own FanAir app on BRIJESH - plenty of honest software ships unsigned
        # helpers. Every loader we have actually seen was named like one: Something-<guid>, or random hex.
        return $false
    })
}
$folders = @($folders | Sort-Object FullName -Unique)
# Last guard: if Windows lists a folder as an installed program's location, it is an installed program.
# On BRIJESH this would have saved CamScanner and the FanAir app even if the name rule had matched them.
$installed = @()
foreach ($r in @("HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
                 "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
                 "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall")) {
    foreach ($k in @(Get-ChildItem -Path $r -ErrorAction SilentlyContinue)) {
        $v = Get-ItemProperty -Path $k.PSPath -ErrorAction SilentlyContinue
        foreach ($f in @($v.InstallLocation, $v.DisplayIcon, $v.UninstallString)) {
            if ($f) { $installed += ([string]$f).Trim('"') }
        }
    }
}
$folders = @($folders | Where-Object {
    $dir = $_.FullName
    $hit = @($installed | Where-Object { $_ -and $_ -like ($dir + "*") })
    if ($hit.Count) { W ("  (leaving " + $dir + " - Windows lists it as an installed program)") "DarkGray" }
    -not $hit.Count
})
foreach ($f in $folders) { W ("  folder  : " + $f.FullName) "Yellow" }
if (-not ($tasks -or $svcs -or $runHits -or $folders)) { W "  nothing found" "Green" }

$ips = @()
foreach ($b in $bad) { foreach ($c in $b.Conns) { if ($c.RemoteAddress -notmatch '^(10\.|192\.168\.|172\.(1[6-9]|2\d|3[01])\.|127\.|0\.0\.0\.0|::)') { $ips += $c.RemoteAddress } } }
$ips = @($ips + $Block | Select-Object -Unique | Where-Object { $_ })

# ---------------------------------------------------------------- the one question
if (-not $bad -and -not $tasks -and -not $svcs -and -not $runHits -and -not $folders) {
    W ""; W "  Nothing to do on this PC." "Green"
    [void](Save-Beside $log $report -Append)
    return
}
W ""
W "  Everything above would be: cut off from the internet, stopped, un-registered, and MOVED to" "Yellow"
W "  $quar" "Yellow"
W "  Nothing is deleted, and $undo records how to put it all back." "Yellow"
if ($WhatIf) { W ""; W "  -WhatIf: stopping here, nothing changed." "Yellow"; [void](Save-Beside $log $report -Append); return }
W ""
if ($Yes) {
    # Unattended, so that 23 PCs do not need 23 people standing over them. It deliberately acts on LESS
    # than a person would approve: only the shape we have never been wrong about - a folder named
    # Something-<guid> or random hex, a program whose file was deleted while it still runs, and the tasks,
    # services and run keys that point into one of those folders. On BRIJESH a wider rule took CamScanner
    # and the FanAir app; unattended is exactly where that must not be possible.
    $sure = { param($path) $path -and ($path -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-' -or
                                       $path -match '\\[0-9a-f]{8,}\\') }
    $keptBad = @($bad | Where-Object { $_.Gone -or (& $sure $_.Path) })
    $keptFolders = @($folders | Where-Object { $_.Name -match '^[A-Za-z]+-[0-9a-f]{8}-' -or $_.Name -match '^[0-9a-f]{8,}$' })
    $names = @($keptFolders | ForEach-Object { $_.Name }) + @($keptBad | ForEach-Object { Split-Path -Leaf $_.Dir })
    $pointsAtOne = {
        param($text)
        foreach ($n in $names) { if ($n -and $text -like "*$n*") { return $true } }
        return (& $sure $text)
    }
    $keptTasks = @($tasks | Where-Object { & $pointsAtOne (($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " ") })
    $keptSvcs = @($svcs | Where-Object { & $pointsAtOne $_.PathName })
    $keptRun = @($runHits | Where-Object { & $pointsAtOne $_.Value })

    $left = ($bad.Count - $keptBad.Count) + ($folders.Count - $keptFolders.Count) +
            ($tasks.Count - $keptTasks.Count) + ($svcs.Count - $keptSvcs.Count) + ($runHits.Count - $keptRun.Count)
    W "  UNATTENDED: acting only on what is certain - a random-named folder, a program whose file was" "Yellow"
    W "  deleted while running, and whatever points into one of those." "Yellow"
    if ($left -gt 0) {
        W ("  {0} other finding(s) are LEFT ALONE for you to look at - they are listed above and in this" -f $left) "Yellow"
        W "  report. Nothing about them was changed." "Yellow"
    }
    $bad = $keptBad; $folders = $keptFolders; $tasks = $keptTasks; $svcs = $keptSvcs; $runHits = $keptRun
    if (-not ($bad -or $folders -or $tasks -or $svcs -or $runHits)) {
        W ""; W "  Nothing certain enough to act on without a person. Nothing was changed." "Green"
        [void](Save-Beside $log $report -Append); return
    }
} else {
    $ans = Read-Host "  Type YES to go ahead"
    if ($ans -cne "YES") { W "  Nothing was changed." "Yellow"; [void](Save-Beside $log $report -Append); return }
}

# ---------------------------------------------------------------- 3. cut the line first
Section "3 of 7 - blocking its connections"
foreach ($ip in $ips) {
    $rule = "ND-breach-$stamp-$ip"
    netsh advfirewall firewall add rule name="$rule" dir=out action=block remoteip=$ip | Out-Null
    netsh advfirewall firewall add rule name="$rule-in" dir=in action=block remoteip=$ip | Out-Null
    U "netsh advfirewall firewall delete rule name=`"$rule`""
    U "netsh advfirewall firewall delete rule name=`"$rule-in`""
    W ("  blocked " + $ip) "Green"
}
if (-not $ips) { W "  no outside addresses to block" }

Section "4 of 7 - stopping it"
foreach ($b in $bad) {
    Stop-Process -Id $b.Pid -Force
    W ("  stopped PID {0} ({1})" -f $b.Pid, $b.Name) "Green"
}

Section "5 of 7 - removing what would start it again"
New-Item -ItemType Directory -Force -Path $quar | Out-Null
foreach ($t in $tasks) {
    $x = Join-Path $quar ("task-" + $t.TaskName + ".xml")
    Export-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath | Set-Content -LiteralPath $x -Encoding UTF8
    Unregister-ScheduledTask -TaskName $t.TaskName -TaskPath $t.TaskPath -Confirm:$false
    U "schtasks /Create /TN `"$($t.TaskPath)$($t.TaskName)`" /XML `"$x`""
    W ("  removed task " + $t.TaskName + "  (saved as " + $x + ")") "Green"
}
foreach ($s in $svcs) {
    U "sc.exe create $($s.Name) binPath= `"$($s.PathName)`" start= $($s.StartMode)"
    Stop-Service -Name $s.Name -Force
    sc.exe delete $s.Name | Out-Null
    W ("  removed service " + $s.Name) "Green"
}
foreach ($r in $runHits) {
    U "reg add `"$($r.Key -replace '^HK(CU|LM):','HKEY_' + $(if($r.Key -like 'HKCU*'){'CURRENT_USER'}else{'LOCAL_MACHINE'}))`" /v `"$($r.Name)`" /d `"$($r.Value)`" /f"
    Remove-ItemProperty -Path $r.Key -Name $r.Name
    W ("  removed run key " + $r.Name) "Green"
}
foreach ($f in $folders) {
    if (Never-Touch $f.FullName) { W ("  REFUSING to touch " + $f.FullName) "Red"; continue }
    $dst = Join-Path $quar $f.Name
    Move-Item -LiteralPath $f.FullName -Destination $dst -Force
    U "Move-Item -LiteralPath `"$dst`" -Destination `"$($f.FullName)`""
    W ("  quarantined " + $f.FullName + "  ->  " + $dst) "Green"
}

Section "6 of 7 - the registry, firewall rules and installer records that point at any of it"
# Everything here is EXPORTED to the quarantine folder before it is removed, so the undo file can put it
# back exactly. Matching is on the paths and names already identified above - nothing is removed because it
# merely looks unusual.
$needles = @()
foreach ($f in $folders) { $needles += $f.Name }
foreach ($b in $bad) { if ($b.Dir) { $needles += (Split-Path -Leaf $b.Dir) } }
$needles = @($needles | Where-Object { $_ -and $_.Length -gt 5 } | Select-Object -Unique)
if (-not $needles) { W "  nothing to match against" }

$regRoots = @("HKCU:\Software\Microsoft\Windows\CurrentVersion\Run",
              "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run",
              "HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce",
              "HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce",
              "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run")
foreach ($k in $regRoots) {
    $v = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
    if (-not $v) { continue }
    $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object {
        $val = [string]$_.Value
        foreach ($n in $needles) {
            if ($val -like "*$n*" -and -not (Never-Touch $val)) {
                U ("reg add `"" + ($k -replace '^HKCU:','HKEY_CURRENT_USER' -replace '^HKLM:','HKEY_LOCAL_MACHINE') +
                   "`" /v `"$($_.Name)`" /d `"$val`" /f")
                Remove-ItemProperty -Path $k -Name $_.Name -ErrorAction SilentlyContinue
                W ("  removed start-up entry " + $_.Name + " = " + $val) "Green"
                break
            }
        }
    }
}

# Uninstall records and Windows Installer product keys left by the silent .msi
$unRoots = @("HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall",
             "HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
             "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall")
foreach ($root in $unRoots) {
    foreach ($sub in @(Get-ChildItem -Path $root -ErrorAction SilentlyContinue)) {
        $p = Get-ItemProperty -Path $sub.PSPath -ErrorAction SilentlyContinue
        $blob = ($p | Out-String)
        foreach ($n in $needles) {
            if ($blob -like "*$n*") {
                $out = Join-Path $quar ("reg-" + $sub.PSChildName + ".reg")
                $native = $sub.Name -replace '^HKEY_', 'HKEY_'
                reg export "$native" "$out" /y | Out-Null
                U ("reg import `"$out`"")
                Remove-Item -Path $sub.PSPath -Recurse -Force -ErrorAction SilentlyContinue
                W ("  removed installer record " + $sub.PSChildName + "  (saved as " + $out + ")") "Green"
                break
            }
        }
    }
}

# Firewall rules it may have added for itself
foreach ($r in @(Get-NetFirewallRule -ErrorAction SilentlyContinue)) {
    $app = (Get-NetFirewallApplicationFilter -AssociatedNetFirewallRule $r -ErrorAction SilentlyContinue).Program
    if (-not $app) { continue }
    foreach ($n in $needles) {
        if ($app -like "*$n*" -and -not (Never-Touch $app)) {
            U ("netsh advfirewall firewall add rule name=`"$($r.DisplayName)`" dir=$($r.Direction) action=$($r.Action) program=`"$app`"")
            Remove-NetFirewallRule -Name $r.Name -ErrorAction SilentlyContinue
            W ("  removed firewall rule " + $r.DisplayName + " (" + $app + ")") "Green"
            break
        }
    }
}

# Anything of theirs still sitting in Temp
foreach ($t in @("$env:TEMP", "$env:windir\Temp")) {
    foreach ($f in @(Get-ChildItem $t -Force -ErrorAction SilentlyContinue)) {
        foreach ($n in $needles) {
            if ($f.Name -like "*$n*" -and -not (Never-Touch $f.FullName)) {
                $dst = Join-Path $quar ("temp-" + $f.Name)
                Move-Item -LiteralPath $f.FullName -Destination $dst -Force -ErrorAction SilentlyContinue
                U ("Move-Item -LiteralPath `"$dst`" -Destination `"$($f.FullName)`"")
                W ("  quarantined " + $f.FullName) "Green"
                break
            }
        }
    }
}

Section "7 of 7 - a full virus scan, and what is left for you"
if (Get-Command Start-MpScan -ErrorAction SilentlyContinue) {
    Start-MpScan -ScanType FullScan -AsJob | Out-Null
    W "  Windows Defender full scan started in the background" "Green"
}
$sophos = "C:\Program Files\Sophos\Sophos Anti-Virus\SAV32CLI.exe"
if (Test-Path $sophos) { W "  Sophos is installed - start a full scan from its own window too" "Yellow" }
W ""
W "  Still yours to do, and none of it is optional:" "Yellow"
W "   1. Change every password typed on this PC - ERP, e-mail, banking, Tally. Assume they were read."
W "   2. Keep this PC off the network until the scan is clean."
W "   3. Send $report and $quar to whoever handles your security, and to Sophos - they missed this."
W "   4. For a PC holding accounts data: copy the data off and rebuild Windows. A script cannot prove"
W "      a PC is clean after something deleted its own file. This made it safe to use today; it did"
W "      not make it provably clean."
W ""
W "  To undo everything this script did: the commands are in $undo" "Green"

$r = Save-Beside $log $report -Append
try {
    $agentDir = Join-Path $env:ProgramData "NetworkDoctor\agent"
    if (Test-Path $agentDir) {
        $mirror = Join-Path $agentDir ("report-" + $env:COMPUTERNAME + ".txt")
        $head = @("", ("#" * 90),
                  ("#  FIX  -  {0}  -  {1}" -f $env:COMPUTERNAME, (Get-Date -Format "yyyy-MM-dd HH:mm:ss")),
                  ("#" * 90), "")
        ($head + $log) | Add-Content -LiteralPath $mirror -Encoding UTF8 -ErrorAction SilentlyContinue
    }
} catch {}
$u = Save-Beside $undoLines $undo
Write-Host ""
if ($r) { Write-Host "  Report: $r" -ForegroundColor Green }
else { Write-Host "  COULD NOT SAVE THE REPORT - scroll up and photograph it." -ForegroundColor Red }
if ($u) { Write-Host "  Undo  : $u" -ForegroundColor Green }
elseif ($undoLines.Count) { Write-Host "  COULD NOT SAVE THE UNDO FILE - photograph the screen before closing it." -ForegroundColor Red }
