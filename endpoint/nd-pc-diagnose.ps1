# Network Doctor - PC diagnose for "why is ND hanging on MY PC specifically?"
#
# Rakesh, 29 Dec 15:34: "find the real cause in my pc which are making network doctor hangs
# again and again, everything else is working fine but only nd is stop responding again and
# again, i want my pc full diagnose now".
#
# Run this on the IT PC (right-click -> Run with PowerShell). It checks every real-world cause
# of ND-only hangs that cannot be fixed from inside the app:
#   1. Antivirus real-time scanning ND's own files
#   2. Windows Defender exclusions missing
#   3. ND reports folder on a slow network drive
#   4. ND's own folder has too many pc-*.json / CSV files
#   5. Running AV / security product list
#   6. ND process state (CPU, RAM, handles, I/O rate)
#   7. Current CPU / RAM / Disk pressure on this PC
#   8. Windows Search indexing ND's folders (massive I/O)
#   9. Remote access tool hooks (AnyDesk, TeamViewer, UltraViewer)

$ErrorActionPreference = 'SilentlyContinue'
Clear-Host

function Say($t, [ConsoleColor]$c = 'Gray') { Write-Host $t -ForegroundColor $c }
function Head($t) { Say "`n============ $t ============" 'Cyan' }
function Ok($t)  { Say "  OK:   $t" 'Green' }
function Warn($t){ Say "  WARN: $t" 'Yellow' }
function Bad($t) { Say "  BAD:  $t" 'Red' }

Head "NETWORK DOCTOR - PC DIAGNOSE  ($(Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))"
Say "PC: $env:COMPUTERNAME   User: $env:USERNAME"

$issues = New-Object System.Collections.ArrayList
function Issue($level, $text, $fix) { $null = $issues.Add(@{level=$level; text=$text; fix=$fix}) }

# --- 1. ND process state ---------------------------------------------------
Head "1. Network Doctor process"
$nd = Get-Process NetworkDoctor -ErrorAction SilentlyContinue | Select-Object -First 1
if ($nd) {
    $cpuPct = try { [math]::Round(($nd.CPU * 100) / ((Get-Date) - $nd.StartTime).TotalSeconds, 1) } catch { 0 }
    $ramMB  = [math]::Round($nd.WorkingSet64 / 1MB, 0)
    $handles= $nd.HandleCount
    $threads= $nd.Threads.Count
    $prio   = $nd.PriorityClass
    Say ("  PID {0}   CPU {1} s total ({2}% avg)   RAM {3} MB   Handles {4}   Threads {5}   Priority {6}" `
        -f $nd.Id, [int]$nd.CPU, $cpuPct, $ramMB, $handles, $threads, $prio)
    if ($prio -ne 'BelowNormal' -and $prio -ne 'Idle') {
        Issue 'warn' ("ND priority is $prio (should be BelowNormal since 9.161)") "Update ND to 9.161+; the app sets its own priority at startup."
    } else { Ok "Priority is $prio (good)" }
    if ($ramMB -gt 1500) {
        Issue 'warn' "ND using $ramMB MB RAM (high - growing memory)" "Restart ND once a day via the Autostart scheduled task."
    } else { Ok "RAM usage $ramMB MB (healthy)" }
    if ($handles -gt 4000) {
        Issue 'warn' "ND holds $handles handles (handle leak)" "Restart ND - handle leaks slow Tk's event loop."
    } else { Ok "$handles handles (healthy)" }
} else {
    Bad "NetworkDoctor.exe is not running right now."
}

# --- 2. Antivirus / Security products --------------------------------------
Head "2. Antivirus / security products"
$avs = @()
try { $avs = (Get-WmiObject -Namespace 'root\SecurityCenter2' -Class AntiVirusProduct -ErrorAction SilentlyContinue | Select-Object -ExpandProperty displayName) } catch {}
if ($avs) {
    foreach ($av in $avs) {
        if ($av -match 'Sophos|McAfee|Symantec|Kaspersky|Bitdefender|ESET|Trend|Norton') {
            Issue 'bad' "$av is scanning every file ND reads/writes" ("Add these folders to " + $av + "'s real-time scan EXCLUSIONS:`n    - %APPDATA%\NetworkDoctor`n    - %ProgramData%\NetworkDoctor`n    - %LOCALAPPDATA%\NetworkDoctor`n    - the folder NetworkDoctor.exe runs from")
            Warn "$av is active - every pc-*.json read is intercepted"
        } else {
            Ok "$av (checked)"
        }
    }
    if ($avs -notmatch 'Defender|Windows Defender') { Say "  Also running: Windows Defender (always)" }
} else {
    Ok "No third-party AV reported by SecurityCenter2"
}

# Windows Defender exclusions
$excl = try { (Get-MpPreference -ErrorAction SilentlyContinue).ExclusionPath } catch { @() }
$needPaths = @("$env:APPDATA\NetworkDoctor", "$env:ProgramData\NetworkDoctor", "$env:LOCALAPPDATA\NetworkDoctor")
$missing = @()
foreach ($p in $needPaths) {
    if ($excl -and ($excl -icontains $p)) { Ok "Defender excludes: $p" }
    else { $missing += $p }
}
if ($missing) {
    Issue 'warn' "Windows Defender NOT excluding ND folders (every file read is scanned)" (
        "Run as ADMIN in PowerShell:`n    " +
        ($missing | ForEach-Object { "Add-MpPreference -ExclusionPath '$_'" }) -join "`n    ")
    foreach ($p in $missing) { Warn "Not excluded: $p" }
}

# --- 3. Reports folder location (network drive?) ---------------------------
Head "3. ND reports folder"
$settings = $null
try { $settings = Get-Content "$env:APPDATA\NetworkDoctor\settings.json" -Raw | ConvertFrom-Json } catch {}
$endpoint = $null
if ($settings) { $endpoint = $settings.endpoint_dir }
if ($endpoint) {
    Say "  endpoint_dir: $endpoint"
    if ($endpoint -match '^\\\\|^[A-Z]:\\' -and $endpoint -notmatch '^C:\\') {
        $drv = ($endpoint -split '\\')[0]
        if ($drv.StartsWith('\\')) {
            Issue 'bad' "Reports folder is on a UNC path ($endpoint) - every read crosses the LAN" "Move endpoint_dir to a LOCAL path (e.g. C:\NetworkDoctor-Reports) in Setup."
            Bad "UNC path - slow"
        }
    }
    # Count files
    if (Test-Path $endpoint) {
        $pcJson = (Get-ChildItem $endpoint -Filter 'pc-*.json' -File -ErrorAction SilentlyContinue).Count
        $csv    = (Get-ChildItem $endpoint -Filter '*.csv'     -File -ErrorAction SilentlyContinue).Count
        $size   = [math]::Round(((Get-ChildItem $endpoint -File -Recurse -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum / 1MB), 0)
        Say "  pc-*.json: $pcJson   CSV: $csv   total: $size MB"
        if ($pcJson -gt 100) { Issue 'warn' "$pcJson pc-*.json files (slow to scan)" "Chat: 'forget stale PCs' or Setup -> Forget offline devices." }
        if ($csv -gt 5000)   { Issue 'warn' "$csv CSV report files (archive old ones)" "Run Fix my PC's weekly deep clean, or move files older than 90 days out of the folder." }
        if ($size -gt 2000)  { Issue 'warn' "Reports folder is $size MB" "Archive older CSV files." }
    }
} else { Warn "No endpoint_dir set in settings.json" }

# --- 4. System pressure right now ------------------------------------------
Head "4. System pressure"
$cpu = (Get-Counter '\Processor(_Total)\% Processor Time' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue
$ram = (Get-CimInstance Win32_OperatingSystem -ErrorAction SilentlyContinue)
$ramPct = if ($ram) { [math]::Round((($ram.TotalVisibleMemorySize - $ram.FreePhysicalMemory) * 100) / $ram.TotalVisibleMemorySize, 0) } else { 0 }
$disk = (Get-Counter '\LogicalDisk(C:)\% Idle Time' -ErrorAction SilentlyContinue).CounterSamples[0].CookedValue
$diskBusy = if ($disk -ne $null) { [math]::Round(100 - $disk, 0) } else { 0 }
Say ("  CPU: {0}%   RAM: {1}%   Disk C: busy {2}%" -f ([int]$cpu), $ramPct, $diskBusy)
if ($cpu -gt 70)      { Issue 'warn' "CPU $([int]$cpu)% (another process is heavy)" "Task Manager -> Details -> sort by CPU. Close the hog." }
if ($ramPct -gt 85)   { Issue 'warn' "RAM $ramPct% (low free memory)" "Close heavy apps (Chrome tabs, Excel files)." }
if ($diskBusy -gt 70) { Issue 'bad'  "Disk $diskBusy% busy (something else is pinning the disk)" "Task Manager -> Details -> sort by Disk. Common culprits: Windows Search, antivirus scan, OneDrive sync." }

# --- 5. Windows Search indexing ND folders ---------------------------------
Head "5. Windows Search indexing"
$searchSvc = Get-Service WSearch -ErrorAction SilentlyContinue
if ($searchSvc -and $searchSvc.Status -eq 'Running') {
    $searchProc = Get-Process SearchIndexer, SearchProtocolHost, SearchFilterHost -ErrorAction SilentlyContinue
    $totalCpu = ($searchProc | Measure-Object CPU -Sum).Sum
    if ($totalCpu -gt 300) {
        Issue 'warn' "Windows Search has used $([int]$totalCpu)s of CPU (heavy indexing)" "Settings -> Searching Windows -> Advanced -> Excluded folders: add NetworkDoctor folders."
        Warn "Search indexer heavy - $([int]$totalCpu)s total CPU"
    } else { Ok "Search indexer quiet ($([int]$totalCpu)s CPU)" }
} else { Ok "Windows Search service not running" }

# --- 6. Remote-access tools (AnyDesk/TeamViewer hook mouse+keyboard) -------
Head "6. Remote-access tools"
$remote = Get-Process AnyDesk, TeamViewer, UltraViewer, 'ultraviewer_service', 'tv_w32', 'ScSvc' -ErrorAction SilentlyContinue
if ($remote) {
    foreach ($p in $remote) {
        Warn ("$($p.ProcessName) running (PID $($p.Id)) - hooks Tk's event queue, can cause input stalls")
        Issue 'warn' "$($p.ProcessName) is running" "If ND hangs match an AnyDesk/TeamViewer session, close that session before using ND, or exit the remote tool when not needed."
    }
} else { Ok "No AnyDesk/TeamViewer/UltraViewer running" }

# --- 7. Scheduled tasks pile-up --------------------------------------------
Head "7. NetworkDoctor scheduled tasks"
$tasks = schtasks /Query /FO CSV /V 2>$null | ConvertFrom-Csv | Where-Object { $_.TaskName -like '*NetworkDoctor*' }
if ($tasks) {
    foreach ($t in $tasks) {
        Say ("  {0}   status: {1}   next: {2}" -f $t.TaskName.PadRight(45), $t.Status, $t.'Next Run Time')
    }
} else { Warn "No NetworkDoctor scheduled tasks found - Fix my PC + agent self-update won't work" }

# --- SUMMARY ---------------------------------------------------------------
Head "SUMMARY"
if ($issues.Count -eq 0) {
    Ok "No real causes of ND-only hangs found on this PC."
    Say "`n  If ND still hangs, run this again DURING the next hang - some causes only show then (e.g. a spike in disk I/O from another process)."
} else {
    Say "  Found $($issues.Count) thing(s) that could cause ND hangs on this PC:" 'Yellow'
    $i = 1
    foreach ($issue in $issues) {
        $tag = switch ($issue.level) { 'bad' {'[CRITICAL]'} 'warn' {'[WARN]   '} default {'[INFO]   '} }
        $col = switch ($issue.level) { 'bad' {'Red'} 'warn' {'Yellow'} default {'Gray'} }
        Say "`n  $i. $tag $($issue.text)" $col
        Say "     Fix: $($issue.fix)" 'White'
        $i++
    }
    Say "`n  Address the CRITICAL first, then WARNs. Restart ND afterwards." 'Cyan'
}

Say "`nDone. Diagnose written above. Copy-paste any section above to Chat (AI) for help."
Say "Window closes in 60 s (press any key to close now)."
$host.UI.RawUI.FlushInputBuffer()
$null = $host.UI.RawUI.ReadKey('NoEcho,IncludeKeyDown')
