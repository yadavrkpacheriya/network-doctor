<#
  Network Doctor - Evidence collector (read-only)
  --------------------------------------------------------------------------------------------------
  One job: gather everything that says WHEN this PC talked to the outside and WHAT is still on it, into a
  single file you can send on. It changes nothing, anywhere.

  Run it on the IT PC (where the share is) to get the full history, or on the affected PC to get the local
  traces. It works on either, and says which parts it could not reach.

  Rakesh, 1 Dec 2026: RAHUL-ACCOUNTS carried a loader from 26 May that pulled down a new module roughly
  every month. The agent's own conn-<PC>-<month>.csv files record every outside connection it saw, minute
  by minute - that is the dated record. They hold no byte counts, so this can show when and how often, and
  to where, but never how much. It says so in the report rather than leaving a gap to be guessed at.
#>
param([string]$OutDir = "", [string]$Share = "", [string]$Pc = "")

$ErrorActionPreference = "SilentlyContinue"
$ProgressPreference = "SilentlyContinue"
if (-not $OutDir) { $OutDir = $PSScriptRoot }
if (-not $Pc) { $Pc = "*" }
$lines = New-Object System.Collections.ArrayList
function W($t) { [void]$lines.Add($t); Write-Host $t }
# NOT 'H': PowerShell resolves aliases before functions, and H is the built-in alias for Get-History.
# Every header call failed silently and no report ever carried its section titles. Found 1 Dec.
function Section($t) { W ""; W ("=" * 90); W "  $t"; W ("=" * 90) }

# Names and addresses worth tracing. Anything found in the quarantine folder is added automatically, so
# this keeps working for the next one without being edited.
$SUSPECT = @('find', 'DriveRenovator', 'OptimalTuner', 'QuickEditStudio', 'VirtuContainer',
             'VisualFusion', 'WebDesignMaster', 'opera_autoupdate', 'worldview', 'msiexec')
$quarRoot = Join-Path $env:ProgramData "NetworkDoctor\quarantine"
if (Test-Path $quarRoot) {
    foreach ($d in (Get-ChildItem $quarRoot -Directory -Recurse -Depth 1)) {
        $n = ($d.Name -split '-')[0]
        # skip the quarantine's own date folders (20261201) and anything purely numeric - they match
        # dates in filenames and would drag in unrelated lines
        if ($n -and $n.Length -gt 3 -and $n -notmatch '^\d+$' -and $SUSPECT -notcontains $n) { $SUSPECT += $n }
    }
}

W "Network Doctor - evidence collection"
W "Run on   : $env:COMPUTERNAME  by  $env:USERNAME"
W "When     : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
W "Read-only: nothing is changed on this PC or in the share"
W "Tracing  : $($SUSPECT -join ', ')"

# ---------------------------------------------------------------- 1. the dated record, from the share
Section "1. EVERY OUTSIDE CONNECTION THE AGENT SAW  (the dated record)"
$shares = @()
if ($Share) { $shares += $Share }
$cfg = Join-Path $env:ProgramData "NetworkDoctor\central.txt"
if (Test-Path $cfg) { $shares += (Get-Content -LiteralPath $cfg -TotalCount 1).Trim() }
$shares += (Join-Path $env:ProgramData "NetworkDoctor\agent")
$shares = @($shares | Where-Object { $_ } | Select-Object -Unique)

$files = @()
foreach ($s in $shares) {
    if (-not (Test-Path $s)) { W "  (cannot reach $s)"; continue }
    W "  reading $s"
    $files += @(Get-ChildItem -LiteralPath $s -Filter "conn-$Pc-*.csv" -ErrorAction SilentlyContinue)
}
if (-not $files) {
    W "  No conn-*.csv found. Run this on the IT PC, or pass -Share \\SERVER\LeakLog."
} else {
    W ("  {0} month file(s): {1}" -f $files.Count, (($files | ForEach-Object { $_.Name }) -join ", "))
    $rows = @()
    foreach ($f in $files) {
        foreach ($r in (Import-Csv -LiteralPath $f.FullName -ErrorAction SilentlyContinue)) {
            foreach ($s in $SUSPECT) {
                if ($r.process -and $r.process -like "*$s*") { $rows += $r; break }
            }
        }
    }
    if (-not $rows) {
        W "  Nothing matching those names in any month file - the agent never saw them connect."
    } else {
        W ""
        W "  -- Summary: each program, each address it reached, first and last time, how many sightings"
        W "     (one sighting = it was connected when the agent looked, which it does every ~60 seconds)"
        $rows | Group-Object process, remote_ip, remote_port | ForEach-Object {
            $t = @($_.Group | ForEach-Object { [datetime]$_.time } | Sort-Object)
            [pscustomobject]@{
                Process = $_.Group[0].process; Remote = $_.Group[0].remote_ip
                Port = $_.Group[0].remote_port; Sightings = $_.Count
                First = $t[0].ToString("yyyy-MM-dd HH:mm"); Last = $t[-1].ToString("yyyy-MM-dd HH:mm")
                Minutes = [int](($t[-1] - $t[0]).TotalMinutes)
            }
        } | Sort-Object First | Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

        W "  -- By day: how many sightings each day, so a pattern is visible"
        $rows | Group-Object { ([datetime]$_.time).ToString("yyyy-MM-dd") } |
            Sort-Object Name | ForEach-Object {
                [pscustomobject]@{ Day = $_.Name; Sightings = $_.Count
                                   Programs = (($_.Group | ForEach-Object { $_.process } | Select-Object -Unique) -join " ") }
            } | Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

        W "  -- Every line, in full (this is the evidence; the summaries above are only a view of it)"
        $rows | Sort-Object time | ForEach-Object {
            W ("     {0}  {1,-22} -> {2}:{3}  (user {4})" -f $_.time, $_.process, $_.remote_ip, $_.remote_port, $_.user)
        }
    }
}
W ""
W "  NOTE, and it matters: these files record THAT a connection existed, never how many bytes crossed it."
W "  Windows keeps no per-process byte history, and the traffic was encrypted, so no tool can now say how"
W "  much data left this PC. Sophos Central's event journal (about 30 days) and router traffic accounting,"
W "  if it was switched on, are the only places a volume figure could still exist."

# ---------------------------------------------------------------- 2. what is still on this PC
Section "2. WHAT IS STILL ON THIS PC"
W "-- The loader's own folder, if it is still there"
foreach ($p in @("$env:LOCALAPPDATA\Programs", "C:\Users\*\AppData\Local\Programs")) {
    Get-ChildItem $p -Force -ErrorAction SilentlyContinue |
        Select-Object FullName, @{N='Kind';E={if($_.PSIsContainer){"folder"}else{"file"}}}, Length, CreationTime, LastWriteTime |
        Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }
}
W "-- Anything left in ProgramData with a random name"
Get-ChildItem "$env:ProgramData" -Directory -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.Name -match '-[0-9a-f]{8}-' -or $_.Name -match '^[0-9a-f]{8,}$' } |
    Select-Object FullName, CreationTime, LastWriteTime |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

W "-- What is in quarantine (kept, not deleted)"
if (Test-Path $quarRoot) {
    Get-ChildItem $quarRoot -Recurse -Force -ErrorAction SilentlyContinue |
        Select-Object FullName, Length, LastWriteTime |
        Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }
} else { W "  (nothing quarantined on this PC)" }

W "-- Prefetch: when each suspect program actually ran"
foreach ($s in $SUSPECT) {
    Get-ChildItem "$env:windir\Prefetch" -Filter "*$s*.pf" -ErrorAction SilentlyContinue |
        Select-Object Name, CreationTime, LastWriteTime |
        Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }
}

W "-- Connections open right now"
$procs = @{}; Get-Process | ForEach-Object { $procs[$_.Id] = $_.ProcessName }
Get-NetTCPConnection -State Established -ErrorAction SilentlyContinue | ForEach-Object {
    [pscustomobject]@{ Process = $procs[[int]$_.OwningProcess]; Remote = $_.RemoteAddress
                       Port = $_.RemotePort; PID = $_.OwningProcess }
} | Sort-Object Process | Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

# ---------------------------------------------------------------- 3. save it, and check that it saved
$saved = ""
$banner = @("", ("#" * 90), ("#  {0}  -  {1}  -  {2}" -f "EVIDENCE  (the dated record of what this PC talked to)", $env:COMPUTERNAME, (Get-Date -Format "yyyy-MM-dd HH:mm:ss")), ("#" * 90), "")
$name = "NetworkDoctor-" + $env:COMPUTERNAME + ".txt"   # one file per PC, added to every run
# Built one at a time: a fallback that cannot be built must never discard the primary path with it.
$cands = @()
foreach ($d in @($OutDir, [Environment]::GetFolderPath("Desktop"), $env:ProgramData, $env:TEMP)) {
    if (-not $d) { continue }
    try { $cands += (Join-Path $d $name) } catch {}
}
foreach ($try in $cands) {
    try {
        ($banner + $lines) | Add-Content -LiteralPath $try -Encoding UTF8 -ErrorAction Stop
        if ((Test-Path -LiteralPath $try) -and (Get-Item -LiteralPath $try).Length -gt 0) { $saved = $try; break }
    } catch {}
}
# Also leave a copy where the agent keeps its reports, if this PC has one. The agent uploads that file to
# Network Doctor by itself, so a run from a pen drive turns up in the app and on the phone with nothing
# more to do (Rakesh, 1 Dec: "can I access all evidence and breach fix files through network doctor").
try {
    $agentDir = Join-Path $env:ProgramData "NetworkDoctor\agent"
    if (Test-Path $agentDir) {
        $mirror = Join-Path $agentDir ("report-" + $env:COMPUTERNAME + ".txt")
        ($banner + $lines) | Add-Content -LiteralPath $mirror -Encoding UTF8 -ErrorAction SilentlyContinue
    }
} catch {}

Write-Host ""
if ($saved) {
    Write-Host ("  Saved to: " + $saved) -ForegroundColor Green
    Write-Host "  Send that one file." -ForegroundColor Green
} else {
    Write-Host "  COULD NOT SAVE - scroll up and photograph it, or use a pen drive that is writable." -ForegroundColor Red
}
