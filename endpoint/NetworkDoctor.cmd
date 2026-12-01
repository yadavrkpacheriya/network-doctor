<# : --- this block is batch to cmd.exe and a comment to PowerShell ---
@echo off
net session >nul 2>&1
if %errorlevel% neq 0 (
    REM carry /auto across the administrator prompt; without this it was silently dropped
    if "%~1"=="" (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    ) else (
        powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -ArgumentList '%~1' -Verb RunAs"
    )
    exit /b
)
title Network Doctor
cd /d "%~dp0"
set "NDMODE=%~1"
if not "%NDMODE%"=="" goto :gotmode
REM Double-clicked with nothing typed: go unattended unless somebody says otherwise within 10 seconds.
REM That is the difference between walking 23 PCs and standing at each one (Rakesh, 1 Dec).
echo.
echo    Unattended run starts in 10 seconds.
echo    It removes only what is certain - a random-named folder, a program whose file was deleted
echo    while it is still running, and whatever points into one of those. Anything else is reported
echo    and LEFT ALONE for you to look at later.
echo.
choice /C AS /T 10 /D A /N /M "   [A] start unattended (default)   [S] stop and ask me before removing : "
if errorlevel 2 (set "NDMODE=") else (set "NDMODE=/auto")
echo.
:gotmode
powershell -NoProfile -ExecutionPolicy Bypass -Command "& ([ScriptBlock]::Create((Get-Content -Raw -LiteralPath '%~f0')))" "%~dp0" "%NDMODE%"
echo.
if /I "%NDMODE%"=="/auto" exit /b 0
pause
exit /b 0
#>
# ===================================================================================================
#  NETWORK DOCTOR - one file, everything.
#
#  Double-click it. It asks for administrator itself, then:
#
#  Just double-click it: it starts unattended by itself after 10 seconds, so you can walk to the
#  next PC. Press S in that window if you would rather be asked before anything is removed.
#  - no question to answer, no key to press at the end. In /auto it removes LESS than a person would
#    approve: only a random-named folder, a program whose file was deleted while it is still running, and
#    the tasks, services and run keys that point into one of those. Anything else is reported and left.
#
#     1 EVIDENCE  - the agent's own connection logs and this PC's traces     (changes nothing)
#     2 CHECK     - what is on this PC, with a verdict on each program       (changes nothing)
#     3 PLAN      - exactly what would be removed                            (changes nothing)
#     4 REMOVE    - asks you to type YES. Nothing deleted; quarantined, undoable
#     5 AGENT     - installs the Network Doctor agent if this PC has none, or updates it
#
#  Everything lands in ONE file beside this one: NetworkDoctor-<PCNAME>.txt, added to on every run.
#  On a PC you think is breached: unplug the network cable first, leave the PC switched on.
# ===================================================================================================
param([string]$Here = "", [string]$Mode = "")
# /auto - for walking a room full of PCs: no question, no key to press at the end. It removes LESS than a
# person would approve: only a random-named folder, a program whose file was deleted while it runs, and
# whatever points into one of those. Everything else is reported and left alone.
$auto = ($Mode -eq "/auto")
if (-not $Here) { $Here = $PSScriptRoot }
if (-not $Here) { $Here = (Get-Location).Path }
$Here = $Here.TrimEnd('\')
$work = Join-Path $env:TEMP "nd-one"
New-Item -ItemType Directory -Force -Path $work | Out-Null

$NdEvidence = @'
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

'@

$NdCheck = @'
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
$out = Join-Path $OutDir ("NetworkDoctor-" + $env:COMPUTERNAME + ".txt")  # one file per PC, added to
$lines = New-Object System.Collections.ArrayList
function W($t) { [void]$lines.Add($t); Write-Host $t }
# NOT 'H': PowerShell resolves aliases before functions, and H is the built-in alias for Get-History.
# Every header call failed silently and no report ever carried its section titles. Found 1 Dec.
$script:SecStart = Get-Date
$script:SecName = ""
function Section($t) {
    # Time each section. On 23 PCs "it is slow" is useless; "the event log section took 90s" is actionable.
    if ($script:SecName) {
        $took = [math]::Round(((Get-Date) - $script:SecStart).TotalSeconds, 1)
        if ($took -ge 5) { W ("  (that section took {0}s)" -f $took) }
    }
    $script:SecName = $t; $script:SecStart = Get-Date
    W ""; W ("=" * 78); W "  $t"; W ("=" * 78)
}

W "Network Doctor incident check"
W "PC        : $env:COMPUTERNAME"
W "User      : $env:USERNAME"
W "When      : $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
W "Read-only : nothing on this PC is changed by this script"

Section "VERDICT - read this first"
# Rakesh, 1 Dec: "make inspection more better ... is that real breach or anything else". Four PCs produced
# lists that mixed Autodesk and Lenovo in with a real loader, and a list is not an answer. Every program
# running from a user-writable place is scored on the same evidence the real one showed, and each gets a
# verdict with its reasons, its hash and who signed it - so a judgement can be checked rather than trusted.
$verdicts = @()
$script:PtrCache = @{}   # one lookup per address, and never more than 40 of them
foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
    $exe = "$($p.ExecutablePath)"
    if (-not $exe) { continue }
    $low = $exe.ToLower()
    if ($low -notmatch '\\(programdata|appdata|temp|users\\public)\\') { continue }
    if ($low -match '\\programdata\\(microsoft|sophos|package cache|networkdoctor)\\') { continue }

    $score = 0; $why = @(); $sig = "not on disk"; $signer = ""; $hash = ""
    if (-not (Test-Path -LiteralPath $exe)) {
        $score += 4; $why += "its file has been DELETED from disk while it is still running"
    } else {
        $a = Get-AuthenticodeSignature -LiteralPath $exe -ErrorAction SilentlyContinue
        $sig = "$($a.Status)"
        if ($a.SignerCertificate) { $signer = $a.SignerCertificate.Subject -replace '^CN=([^,]+).*', '$1' }
        $hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256 -ErrorAction SilentlyContinue).Hash
        if ($sig -ne "Valid") { $score += 2; $why += "no valid signature ($sig)" }
    }
    $nm = "$($p.Name)".ToLower()
    if (@("find.exe","svchost.exe","csrss.exe","lsass.exe","services.exe","explorer.exe","rundll32.exe",
          "spoolsv.exe","dwm.exe","conhost.exe","taskhostw.exe") -contains $nm) {
        $score += 3; $why += "uses the name of a Windows program but does not run from Windows' own folder"
    }
    if ($exe -match '\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-') { $score += 2; $why += "folder named by a GUID, not by a product" }
    if ($exe -match '\\[0-9a-f]{8,}\\') { $score += 2; $why += "folder of random hex characters" }
    $peers = @()
    foreach ($c in @(Get-NetTCPConnection -OwningProcess $p.ProcessId -State Established -ErrorAction SilentlyContinue)) {
        $r = "$($c.RemoteAddress)"
        if ($r -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.|127\.|::1|fe80)') { continue }
        $ptr = ""
        if ($script:PtrCache.ContainsKey($r)) { $ptr = $script:PtrCache[$r] }
        elseif ($script:PtrCache.Count -lt 40) {
            try { $ptr = (Resolve-DnsName -Name $r -Type PTR -QuickTimeout -ErrorAction SilentlyContinue).NameHost } catch {}
            $script:PtrCache[$r] = $ptr
        }
        $peers += ("{0}:{1}{2}" -f $r, $c.RemotePort, $(if ($ptr) { " ($ptr)" } else { " (no name behind it)" }))
        if (-not $ptr) { $score += 2; $why += "talks to $r with no name behind that address" }
    }
    try {
        $pr = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
        $life = ((Get-Date) - $pr.StartTime).TotalSeconds
        if ($life -gt 600 -and ($pr.CPU / $life) -ge 0.8) { $score += 2; $why += "has been holding a processor core or more" }
    } catch {}

    $verdict = if ($score -ge 5) { "LIKELY MALICIOUS" } elseif ($score -ge 3) { "WORTH CHECKING" }
               elseif ($signer) { "looks fine - signed by $signer" } else { "unremarkable" }
    $verdicts += [pscustomobject]@{ Score = $score; Verdict = $verdict; Name = $p.Name; Path = $exe
                                    Why = $why; Sig = $sig; Signer = $signer; Hash = $hash; Out = $peers
                                    Pid = $p.ProcessId }
}
foreach ($v in ($verdicts | Sort-Object Score -Descending)) {
    if ($v.Score -ge 3) {
        W ""
        W ("  [{0}]  {1}  (PID {2})" -f $v.Verdict, $v.Name, $v.Pid)
        W ("     path   : " + $v.Path)
        W ("     sha256 : " + $(if ($v.Hash) { $v.Hash } else { "-" }))
        W ("     signed : " + $v.Sig + $(if ($v.Signer) { " by " + $v.Signer } else { "" }))
        foreach ($o in $v.Out) { W ("     talks to: " + $o) }
        foreach ($r in $v.Why) { W ("     * " + $r) }
    }
}
$worst = @($verdicts | Where-Object { $_.Score -ge 5 })
$check = @($verdicts | Where-Object { $_.Score -ge 3 -and $_.Score -lt 5 })
$fine  = @($verdicts | Where-Object { $_.Score -lt 3 })
W ""
if ($worst.Count) {
    W ("  ==> {0} program(s) look MALICIOUS on this PC. The reasons are listed above, each one checkable." -f $worst.Count)
} elseif ($check.Count) {
    W ("  ==> Nothing looks malicious. {0} worth a second look (listed above)." -f $check.Count)
} else {
    W "  ==> Nothing on this PC looks like a breach."
}
W ("      {0} other program(s) run from user folders and are unremarkable - most are ordinary software" -f $fine.Count)
W "      that installs per-user (Chrome, Teams, Lenovo, Autodesk and so on). Being in AppData is normal."
W ""
W "  How to read this: 5 or more points is called malicious, 3-4 is worth checking. One signal alone is"
W "  weak - an installer really does run from Temp - so it is the combination that matters. Every hash"
W "  above can be checked on VirusTotal, and every signer name can be looked up."

# >>> THREAT-RULES (generated by tools/gen_threat_rules.py - do not edit between the markers)
$NdThreatRules = @(
    @{ Key = 'lolbin_mshta'; Points = 4; Scope = 'startup'; Pattern = 'mshta(\.exe)?\s+(https?:|javascript:|vbscript:)'; What = 'mshta running a script straight from a URL'; Why = 'mshta is a Windows program that runs HTML applications. Nothing legitimate on an office PC asks it to fetch and run a script from the internet.' }
    @{ Key = 'lolbin_ps_encoded'; Points = 5; Scope = 'startup'; Pattern = 'powershell[^\n]*\s-(e|ec|enc|encodedcommand)\s'; What = 'PowerShell started with a base64-encoded command'; Why = 'Encoding a command hides what it does from anyone reading the task. Administrators write readable scripts; droppers encode them.' }
    @{ Key = 'lolbin_ps_hidden_download'; Points = 5; Scope = 'startup'; Pattern = 'powershell[^\n]*(downloadstring|downloadfile|invoke-webrequest|iwr |iex |invoke-expression)'; What = 'PowerShell fetching code and running it'; Why = 'This is the single most common way a foothold pulls its next stage.' }
    @{ Key = 'lolbin_certutil'; Points = 4; Scope = 'startup'; Pattern = 'certutil[^\n]*(-decode|-urlcache|-f\s+-decode)'; What = 'certutil used to download or decode a file'; Why = 'certutil is a certificate tool. Used to fetch or unpack a payload, it is a known malware technique - it is also why Sophos blocked an earlier version of this very toolkit.' }
    @{ Key = 'lolbin_bitsadmin'; Points = 4; Scope = 'startup'; Pattern = 'bitsadmin[^\n]*(/transfer|/addfile)'; What = 'bitsadmin transferring a file'; Why = 'A background-transfer tool used to pull a payload without opening a browser.' }
    @{ Key = 'lolbin_regsvr32'; Points = 4; Scope = 'startup'; Pattern = 'regsvr32[^\n]*(scrobj\.dll|/i:\s*https?:)'; What = 'regsvr32 running a remote script'; Why = 'The ''Squiblydoo'' technique: a Windows registration tool made to execute a script from a URL.' }
    @{ Key = 'lolbin_rundll_js'; Points = 4; Scope = 'startup'; Pattern = 'rundll32[^\n]*(javascript:|\.dll,\s*#\d+\s+https?:)'; What = 'rundll32 running JavaScript'; Why = 'rundll32 exists to call functions in a DLL, not to run script from a command line.' }
    @{ Key = 'lolbin_msiexec_url'; Points = 4; Scope = 'startup'; Pattern = 'msiexec[^\n]*\s/i\s+\"?https?://'; What = 'msiexec installing from a URL'; Why = 'A silent install pulled straight off the internet.' }
    @{ Key = 'script_in_user_folder'; Points = 3; Scope = 'startup'; Pattern = '(wscript|cscript)[^\n]*\\(AppData|ProgramData|Temp|Users\\Public)\\[^\n]*\.(vbs|js|wsf)'; What = 'a VBScript or JScript running from a user folder'; Why = 'Script files in AppData that start with Windows are a classic foothold.' }
    @{ Key = 'winlogon_shell'; Points = 5; Scope = 'registry'; Pattern = 'Winlogon\.Shell\s*=\s*(?!explorer\.exe\s*$)\S'; What = 'the Winlogon Shell value changed'; Why = 'This decides what Windows starts as your desktop. It should be explorer.exe and nothing else.' }
    @{ Key = 'winlogon_userinit'; Points = 5; Scope = 'registry'; Pattern = 'Winlogon\.Userinit\s*=\s*(?!C:\\Windows\\system32\\userinit\.exe,?\s*$)\S'; What = 'the Winlogon Userinit value changed'; Why = 'Runs at every logon, before anything you see. A second program added here starts with every login.' }
    @{ Key = 'ifeo_debugger'; Points = 5; Scope = 'registry'; Pattern = 'Image File Execution Options.*Debugger'; What = 'a Debugger set on a program'; Why = 'Windows will launch the ''debugger'' instead of the program. Used to hijack a common program, and to stop anti-virus from starting.' }
    @{ Key = 'appinit_dlls'; Points = 4; Scope = 'registry'; Pattern = 'AppInit_DLLs'; What = 'AppInit_DLLs is not empty'; Why = 'Every program that loads user32.dll also loads whatever is listed here.' }
    @{ Key = 'com_hijack'; Points = 4; Scope = 'registry'; Pattern = 'CLSID\\.*InprocServer32.*\\(AppData|ProgramData)\\'; What = 'a COM object pointing into a user folder'; Why = 'COM hijacking: Windows is told to load the attacker''s DLL whenever a common component is used.' }
    @{ Key = 'startup_script'; Points = 3; Scope = 'file'; Pattern = '\\Start Menu\\Programs\\Startup\\.*\.(vbs|js|bat|cmd|ps1|lnk)'; What = 'a script in the Startup folder'; Why = 'Runs at every logon for that user.' }
    @{ Key = 'shadow_delete'; Points = 5; Scope = 'startup'; Pattern = '(vssadmin[^\n]*delete\s+shadows|wmic[^\n]*shadowcopy\s+delete)'; What = 'shadow copies being deleted'; Why = 'Windows'' own restore points are being destroyed. This is what ransomware does minutes before it encrypts, so that nothing can be rolled back.' }
    @{ Key = 'recovery_off'; Points = 5; Scope = 'startup'; Pattern = 'bcdedit[^\n]*(recoveryenabled\s+no|bootstatuspolicy\s+ignoreallfailures)'; What = 'Windows recovery switched off'; Why = 'Another ransomware preparation step: stop the PC from offering repair options.' }
    @{ Key = 'backup_delete'; Points = 5; Scope = 'startup'; Pattern = 'wbadmin[^\n]*delete\s+(catalog|systemstatebackup)'; What = 'the backup catalogue being deleted'; Why = 'Destroying the record of backups so they cannot be restored.' }
    @{ Key = 'av_exclusion_wide'; Points = 4; Scope = 'av'; Pattern = 'Add-MpPreference[^\n]*ExclusionPath[^\n]*\b[A-Za-z]:\\?(\"|\s|$)'; What = 'a whole drive added to the anti-virus exclusions'; Why = 'Excluding C:\ from scanning is not a maintenance step; it is how malware buys itself safety.' }
    @{ Key = 'lsass_dump'; Points = 5; Scope = 'file'; Pattern = '\\(lsass|lsa)[^\\]*\.(dmp|dump)$'; What = 'a memory dump of lsass'; Why = 'lsass holds the passwords of everyone logged in. A dump of it exists to be taken away and cracked.' }
    @{ Key = 'cred_tool'; Points = 5; Scope = 'file'; Pattern = '\\(mimikatz|procdump|lazagne|pwdump|wce)[^\\]*\.exe$'; What = 'a credential-stealing tool on disk'; Why = 'These have one purpose. None of them belongs on an accounts PC.' }
    @{ Key = 'hive_copy'; Points = 4; Scope = 'file'; Pattern = '\\(sam|system|security)\.(hiv|save|bak)$'; What = 'a copy of a registry hive'; Why = 'The SAM and SYSTEM hives together contain the local password hashes.' }
    @{ Key = 'stratum'; Points = 5; Scope = 'startup'; Pattern = 'stratum\+(tcp|ssl)://'; What = 'a mining pool address in a command line'; Why = 'stratum is the protocol mining pools use. There is no innocent reading of this on an office PC.' }
    @{ Key = 'miner_names'; Points = 4; Scope = 'file'; Pattern = '\\(xmrig|nbminer|phoenixminer|lolminer|t-rex|nicehash)[^\\]*\.exe$'; What = 'a known mining program on disk'; Why = 'Mining software installed on a company PC is either theft of electricity or a sign of intrusion.' }
    @{ Key = 'new_local_admin'; Points = 4; Scope = 'startup'; Pattern = 'net\s+localgroup\s+administrators[^\n]*/add'; What = 'a local administrator being added from a script'; Why = 'A second administrator account is how an intruder keeps access after the first hole is closed.' }
    @{ Key = 'rdp_enabled'; Points = 3; Scope = 'setting'; Pattern = 'fDenyTSConnections.*0'; What = 'Remote Desktop switched on'; Why = 'Fine if you meant it. On a PC that never needed it, it is a door someone opened.' }
    @{ Key = 'firewall_off'; Points = 4; Scope = 'setting,startup'; Pattern = 'netsh[^\n]*advfirewall[^\n]*set[^\n]*state\s+off'; What = 'the Windows firewall switched off'; Why = 'Nothing legitimate turns the firewall off and leaves it off.' }
    @{ Key = 'defender_disabled'; Points = 5; Scope = 'setting,startup'; Pattern = '(DisableAntiSpyware.*1|Set-MpPreference[^\n]*-DisableRealtimeMonitoring\s+\$?true)'; What = 'real-time protection switched off'; Why = 'The first thing many intrusions do, and the reason they then go unnoticed.' }
)
# <<< THREAT-RULES

Section "KNOWN ATTACK TECHNIQUES"
# Rakesh, 1 Dec: "i want these plus more known malwares trojans and any other patterns to find by it".
# These are techniques, not signatures: the ways intrusions actually hide, persist, steal and mine on
# Windows. Each hit says what it is and why it matters. This is NOT an anti-virus - no signature feed, no
# sandbox - which is exactly why it found a loader Sophos missed, and why it will miss things Sophos catches.
$NdHits = @()
function Test-Rules($scope, $text, $where) {
    if (-not $text) { return }
    foreach ($r in $NdThreatRules) {
        if (($r.Scope -split ",").Trim() -notcontains $scope) { continue }
        if ($text -match $r.Pattern) {
            $script:NdHits += [pscustomobject]@{ Points = $r.Points; What = $r.What; Why = $r.Why; Where = $where }
        }
    }
}

# what starts by itself: tasks, run keys, services
foreach ($t in @(Get-ScheduledTask -ErrorAction SilentlyContinue)) {
    $line = ($t.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -join " "
    Test-Rules "startup" $line ("task " + $t.TaskPath + $t.TaskName)
}
foreach ($k in @("HKCU:\Software\Microsoft\Windows\CurrentVersion\Run",
                 "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run",
                 "HKCU:\Software\Microsoft\Windows\CurrentVersion\RunOnce",
                 "HKLM:\Software\Microsoft\Windows\CurrentVersion\RunOnce")) {
    $v = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
    if (-not $v) { continue }
    $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } |
        ForEach-Object { Test-Rules "startup" ([string]$_.Value) ("run key " + $_.Name) }
}
foreach ($svc in @(Get-CimInstance Win32_Service -ErrorAction SilentlyContinue)) {
    Test-Rules "startup" $svc.PathName ("service " + $svc.Name)
}
foreach ($p in @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)) {
    Test-Rules "startup" $p.CommandLine ("running: " + $p.Name)
}

# the quiet corners of the registry
foreach ($k in @("HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Winlogon",
                 "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Windows")) {
    $v = Get-ItemProperty -Path $k -ErrorAction SilentlyContinue
    if (-not $v) { continue }
    foreach ($n in @("Shell", "Userinit", "AppInit_DLLs", "AppCertDlls")) {
        $val = [string]$v.$n
        if (-not $val) { continue }
        $ok = ($n -eq "Shell" -and $val -match '^explorer\.exe\s*$') -or
              ($n -eq "Userinit" -and $val -match '^C:\\Windows\\system32\\userinit\.exe,?\s*$')
        if (-not $ok) { Test-Rules "registry" ("Winlogon." + $n + " = " + $val) ($k + " " + $n) }
    }
}
foreach ($k in @(Get-ChildItem "HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion\Image File Execution Options" -ErrorAction SilentlyContinue)) {
    $d = (Get-ItemProperty -Path $k.PSPath -ErrorAction SilentlyContinue).Debugger
    if ($d) { Test-Rules "registry" ("Image File Execution Options Debugger " + $d) $k.PSChildName }
}
foreach ($k in @(Get-ChildItem "HKCU:\Software\Classes\CLSID" -ErrorAction SilentlyContinue |
                 Select-Object -First 400)) {
    $ip = Join-Path $k.PSPath "InprocServer32"
    $d = (Get-ItemProperty -Path $ip -ErrorAction SilentlyContinue)."(default)"
    if ($d) { Test-Rules "registry" ("CLSID\" + $k.PSChildName + "\InprocServer32 " + $d) $k.PSChildName }
}

# files that have only one reason to exist.
# Testing 28 rules against thousands of paths took minutes; across 23 PCs that is an evening. One combined
# pattern decides in a single pass whether a path is worth the full test, so almost every file costs one
# comparison instead of twenty-eight.
$fileRules = @($NdThreatRules | Where-Object { ($_.Scope -split ",").Trim() -contains "file" })
$quick = ($fileRules | ForEach-Object { "(" + $_.Pattern + ")" }) -join "|"
foreach ($d in @("$env:TEMP", "$env:windir\Temp", "$env:ProgramData", "$env:LOCALAPPDATA",
                 "$env:ProgramData\Microsoft\Windows\Start Menu\Programs\StartUp",
                 "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\Startup")) {
    foreach ($f in @(Get-ChildItem $d -File -Force -Recurse -Depth 2 -ErrorAction SilentlyContinue |
                     Select-Object -First 4000)) {
        if ($f.FullName -match $quick) { Test-Rules "file" $f.FullName $f.FullName }
    }
}

# settings an intruder changes
$fw = Get-NetFirewallProfile -ErrorAction SilentlyContinue
foreach ($pf in @($fw)) { if ($pf -and -not $pf.Enabled) { Test-Rules "setting" "netsh advfirewall set state off" ($pf.Name + " firewall is OFF") } }
$rdp = (Get-ItemProperty "HKLM:\System\CurrentControlSet\Control\Terminal Server" -ErrorAction SilentlyContinue).fDenyTSConnections
if ($rdp -eq 0) { Test-Rules "setting" "fDenyTSConnections 0" "Remote Desktop is enabled" }
$mp = Get-MpPreference -ErrorAction SilentlyContinue
if ($mp) {
    foreach ($x in @($mp.ExclusionPath)) {
        if ($x -match '^[A-Za-z]:\\?$') { Test-Rules "av" ("Add-MpPreference -ExclusionPath " + $x) ("exclusion " + $x) }
    }
    if ($mp.DisableRealtimeMonitoring) { Test-Rules "setting" "Set-MpPreference -DisableRealtimeMonitoring $true" "Defender real-time protection" }
}

if (-not $NdHits) {
    W "  None of the known attack techniques were found on this PC."
} else {
    foreach ($h in ($NdHits | Sort-Object Points -Descending)) {
        W ""
        W ("  [{0}]  {1}" -f $(if ($h.Points -ge 5) { "SERIOUS" } else { "CHECK" }), $h.What)
        W ("     found in : " + $h.Where)
        W ("     why      : " + $h.Why)
    }
    W ""
    W ("  {0} known technique(s) found. These are not guesses - each one names what it saw." -f $NdHits.Count)
}

Section "Busiest processes (CPU seconds since they started)"
Get-Process | Sort-Object CPU -Descending | Select-Object -First 15 Name, Id,
    @{N='CPU_sec';E={[int]$_.CPU}}, @{N='RAM_MB';E={[int]($_.WorkingSet64/1MB)}}, Path |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

Section "Programs running from places programs do not normally live"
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

Section "Where things start themselves: scheduled tasks"
Get-ScheduledTask | Where-Object {
    ($_.Actions | ForEach-Object { "$($_.Execute) $($_.Arguments)" }) -match
    'ProgramData|AppData|\\Temp\\|powershell|mshta|wscript|cscript|rundll32|curl|bitsadmin|certutil' } |
    ForEach-Object {
        W ("{0}{1}" -f $_.TaskPath, $_.TaskName)
        foreach ($a in $_.Actions) { W ("   runs : " + $a.Execute + " " + $a.Arguments) }
        W ("   state: " + $_.State)
    }

Section "Where things start themselves: services"
Get-CimInstance Win32_Service | Where-Object {
    $_.PathName -match 'ProgramData|AppData|\\Temp\\|\\Users\\' } |
    Select-Object Name, State, StartMode, PathName | Format-List | Out-String -Width 200 |
    ForEach-Object { W $_ }

Section "Where things start themselves: WMI subscriptions (a favourite hiding place)"
Get-CimInstance -Namespace root\subscription -Class __EventFilter |
    Select-Object Name, Query | Format-List | Out-String | ForEach-Object { W $_ }
Get-CimInstance -Namespace root\subscription -Class CommandLineEventConsumer |
    Select-Object Name, CommandLineTemplate | Format-List | Out-String | ForEach-Object { W $_ }

Section "Where things start themselves: Run keys and Startup folders"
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

Section "Suspicious folders in ProgramData / AppData (newest 40)"
Get-ChildItem "$env:ProgramData", "$env:LOCALAPPDATA", "$env:APPDATA" -Directory -Force |
    Sort-Object LastWriteTime -Descending | Select-Object -First 40 FullName, LastWriteTime |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

Section "Connections out of this PC right now"
$procs = @{}; Get-Process | ForEach-Object { $procs[$_.Id] = $_.ProcessName }
Get-NetTCPConnection -State Established | ForEach-Object {
    [pscustomobject]@{ Remote = $_.RemoteAddress; Port = $_.RemotePort
                       Process = $procs[[int]$_.OwningProcess]; PID = $_.OwningProcess } } |
    Sort-Object Remote | Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

Section "Anti-virus: what it is, and what it has been told to ignore"
Get-CimInstance -Namespace root\SecurityCenter2 -Class AntiVirusProduct |
    Select-Object displayName, productState | Format-List | Out-String | ForEach-Object { W $_ }
$pref = Get-MpPreference
if ($pref) {
    W "Defender exclusions - paths:"
    $pref.ExclusionPath | ForEach-Object { W ("   " + $_) }
    W "Defender exclusions - processes:"
    $pref.ExclusionProcess | ForEach-Object { W ("   " + $_) }
}

Section "Recently created programs where droppers land (last 14 days, newest 40)"
# Deliberately NOT the whole of C:. A full-disk sweep takes many minutes and hammers the disk on an office
# PC, and everything found today - and everything this script looks at above - was in these folders anyway.
$hunt = @("$env:ProgramData", "$env:LOCALAPPDATA", "$env:APPDATA", "$env:windir\Temp",
          "C:\Users\Public", "C:\") | Where-Object { Test-Path $_ }
Get-ChildItem $hunt -Include *.exe, *.dll, *.ps1, *.bat, *.vbs, *.js -Recurse -Depth 4 -Force -ErrorAction SilentlyContinue |
    Where-Object { $_.CreationTime -gt (Get-Date).AddDays(-14) -and
                   $_.FullName -notmatch '\\Windows\\(WinSxS|servicing|SoftwareDistribution|Installer)\\' } |
    Sort-Object CreationTime -Descending | Select-Object -First 40 FullName, Length, CreationTime |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

Section "WHY THE ANTI-VIRUS DID NOT STOP IT"
# Rakesh, 1 Dec: "also found out how it can bypass Sophos". There are only a handful of ways, and each one
# leaves a different trace. This collects all of them so the answer is read off the PC, not guessed.
W "-- Sophos services (a stopped or missing one is the simplest answer of all)"
Get-Service | Where-Object { $_.Name -match 'Sophos|SAVService|HitmanPro|SntpService' } |
    Select-Object Name, Status, StartType | Format-Table -Auto | Out-String -Width 200 |
    ForEach-Object { W $_ }

W "-- Sophos version and when it last updated (an engine months out of date knows nothing recent)"
foreach ($k in @("HKLM:\SOFTWARE\Sophos\SAVService\Application",
                 "HKLM:\SOFTWARE\WOW6432Node\Sophos\SAVService\Application",
                 "HKLM:\SOFTWARE\Sophos\AutoUpdate\UpdateStatus",
                 "HKLM:\SOFTWARE\WOW6432Node\Sophos\AutoUpdate\UpdateStatus")) {
    $v = Get-ItemProperty -Path $k
    if ($v) { W $k; $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } |
              ForEach-Object { W ("   {0} = {1}" -f $_.Name, $_.Value) } }
}
Get-ChildItem "C:\Program Files\Sophos","C:\Program Files (x86)\Sophos" -Filter *.exe -Recurse `
    -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 3 `
    FullName, LastWriteTime | Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

W "-- Sophos exclusions (something told it to ignore a folder - this is the usual answer)"
foreach ($k in @("HKLM:\SOFTWARE\Sophos\SAVService\Application\Exclusions",
                 "HKLM:\SOFTWARE\WOW6432Node\Sophos\SAVService\Application\Exclusions",
                 "HKLM:\SOFTWARE\Sophos\Sophos Endpoint Defense\Exclusions",
                 "HKLM:\SOFTWARE\Sophos\Management\Policy")) {
    Get-ChildItem -Path $k -Recurse -ErrorAction SilentlyContinue | ForEach-Object {
        W ("   " + $_.Name)
        (Get-ItemProperty -Path $_.PSPath).PSObject.Properties |
            Where-Object { $_.Name -notlike 'PS*' } | ForEach-Object { W ("      {0} = {1}" -f $_.Name, $_.Value) }
    }
}

W "-- Sophos tamper protection (if it is off, anything can switch Sophos off too)"
foreach ($k in @("HKLM:\SOFTWARE\Sophos\SophosTamperProtection",
                 "HKLM:\SOFTWARE\WOW6432Node\Sophos\SophosTamperProtection")) {
    $v = Get-ItemProperty -Path $k
    if ($v) { $v.PSObject.Properties | Where-Object { $_.Name -notlike 'PS*' } |
              ForEach-Object { W ("   {0} = {1}" -f $_.Name, $_.Value) } }
}

W "-- What Sophos DID say recently (did it see it and get overruled?)"
# Named directly: "Get-WinEvent -ListLog *" walks every log on the PC and can take minutes.
foreach ($ln in @("Sophos Endpoint", "Sophos Endpoint Defense/Service",
                  "Sophos Endpoint Defense/Operational", "SophosED")) {
    Get-WinEvent -LogName $ln -MaxEvents 15 -ErrorAction SilentlyContinue |
        Select-Object TimeCreated, Id, LevelDisplayName, Message |
        Format-List | Out-String -Width 200 | ForEach-Object { W $_ }
}

W "-- Windows Defender: is it also off, and what has it been told to ignore?"
$mp = Get-MpComputerStatus
if ($mp) { $mp | Select-Object AMServiceEnabled, RealTimeProtectionEnabled, AntivirusSignatureLastUpdated,
                               IsTamperProtected | Format-List | Out-String | ForEach-Object { W $_ } }
$pref = Get-MpPreference
if ($pref) {
    W "Defender exclusions - paths:";     $pref.ExclusionPath | ForEach-Object { W ("   " + $_) }
    W "Defender exclusions - processes:"; $pref.ExclusionProcess | ForEach-Object { W ("   " + $_) }
    W "Defender exclusions - extensions:";$pref.ExclusionExtension | ForEach-Object { W ("   " + $_) }
}

W "-- AMSI providers (a scanner can be blinded by unregistering these)"
Get-ChildItem "HKLM:\SOFTWARE\Microsoft\AMSI\Providers" -ErrorAction SilentlyContinue |
    ForEach-Object { W ("   " + $_.Name) }

Section "WHERE IT CAME FROM"
# A program started by explorer.exe was started by a person or by something a person opened. These are the
# traces that survive even when the file itself is gone.
W "-- Prefetch: every program Windows has run, when, and how often (survives the file being deleted)"
Get-ChildItem "$env:windir\Prefetch" -Filter *.pf -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending | Select-Object -First 25 Name, LastWriteTime |
    Format-Table -Auto | Out-String -Width 200 | ForEach-Object { W $_ }

W "-- Downloads in the last 14 days, and which ones came from the internet"
foreach ($d in @("$env:USERPROFILE\Downloads", "C:\Users\*\Downloads")) {
    Get-ChildItem $d -File -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-14) } |
        ForEach-Object {
            $zone = Get-Content -LiteralPath ($_.FullName + ":Zone.Identifier") -ErrorAction SilentlyContinue
            $from = ($zone | Where-Object { $_ -like "HostUrl=*" }) -replace '^HostUrl=', ''
            W ("   {0}  {1}  {2}" -f $_.LastWriteTime.ToString("dd-MMM HH:mm"), $_.Name,
               $(if ($from) { "downloaded from " + $from } else { "" }))
        }
}

W "-- Programs started around the time it appeared (needs process auditing; often empty, worth a look)"
Get-WinEvent -FilterHashtable @{LogName='Security'; Id=4688; StartTime=(Get-Date).AddDays(-2)} `
    -MaxEvents 40 -ErrorAction SilentlyContinue |
    Where-Object { $_.Message -match 'ProgramData|AppData|Temp' } |
    Select-Object TimeCreated, Message | Format-List | Out-String -Width 200 | ForEach-Object { W $_ }

Section "Network Doctor agent on this PC"
$a = Join-Path $env:ProgramData "NetworkDoctor\networkdoctor-agent.ps1"
if (Test-Path $a) { W ((Select-String '\$AgentVersion = ' $a | Select-Object -First 1).Line) }
else { W "  not installed" }
schtasks /Query /TN "NetworkDoctor Agent" /V /FO LIST 2>$null |
    Select-String "Status|Last Run|Last Result|Run As" | ForEach-Object { W ("  " + $_.Line.Trim()) }

# Write it, then CHECK it is really there. A pen drive can be write-protected, and with errors suppressed
# the old version printed "Saved to..." either way - which is how a report can be reported and not exist.
$saved = ""
$failed = @()
$banner = @("", ("#" * 90), ("#  {0}  -  {1}  -  {2}" -f "CHECK   (what is on this PC, and the verdict)", $env:COMPUTERNAME, (Get-Date -Format "yyyy-MM-dd HH:mm:ss")), ("#" * 90), "")
$leaf = Split-Path -Leaf $out
$cands = @()
foreach ($d in @($OutDir, [Environment]::GetFolderPath("Desktop"), $env:ProgramData, $env:TEMP)) {
    if (-not $d) { continue }
    try { $cands += (Join-Path $d $leaf) } catch {}
}
foreach ($try in $cands) {
    try {
        # ADD to the PC's file, never replace it: every run this PC has ever had stays in one place.
        ($banner + $lines) | Add-Content -LiteralPath $try -Encoding UTF8 -ErrorAction Stop
        if ((Test-Path -LiteralPath $try) -and (Get-Item -LiteralPath $try).Length -gt 0) { $saved = $try; break }
        $failed += ("{0}  (wrote nothing)" -f $try)
    } catch { $failed += ("{0}  ({1})" -f $try, $_.Exception.Message) }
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
    if ($saved -ne $out) {
        Write-Host "  (the first choice could not be written to - a write-protected pen drive does this)" -ForegroundColor Yellow
    }
    Write-Host "  Copy that file back and send it." -ForegroundColor Green
} else {
    Write-Host "  COULD NOT SAVE THE REPORT ANYWHERE. Nothing above was lost - scroll up and photograph it." -ForegroundColor Red
    foreach ($f in $failed) { Write-Host ("    tried " + $f) -ForegroundColor Red }
}

'@

$NdFix = @'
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

'@


# ---------------------------------------------------------------------------- write them out and run them
$parts = @{ "evidence.ps1" = $NdEvidence; "check.ps1" = $NdCheck; "fix.ps1" = $NdFix }
foreach ($k in $parts.Keys) {
    Set-Content -LiteralPath (Join-Path $work $k) -Value $parts[$k] -Encoding UTF8
}
# whichever PowerShell is actually on this machine - Windows PowerShell normally, pwsh if that is all
# there is. Hard-coding "powershell" meant the steps silently ran nothing where it does not exist.
$psExe = (Get-Command powershell -ErrorAction SilentlyContinue).Source
if (-not $psExe) { $psExe = (Get-Command pwsh -ErrorAction SilentlyContinue).Source }
function Run($file, $extra) {
    $a = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $work $file), "-OutDir", $Here)
    if ($extra) { $a += $extra }
    & $psExe @a
}
function Banner($n, $t) {
    Write-Host ""
    Write-Host ("  " + ("=" * 58)) -ForegroundColor DarkGray
    Write-Host ("   STEP $n of 5 - $t") -ForegroundColor Cyan
    Write-Host ("  " + ("=" * 58)) -ForegroundColor DarkGray
}

Banner 1 "EVIDENCE   (nothing is changed)"; Run "evidence.ps1"
Banner 2 "CHECK      (nothing is changed)"; Run "check.ps1"
Banner 3 "PLAN       (nothing is changed)"; Run "fix.ps1" "-WhatIf"
Banner 4 $(if ($auto) { "REMOVE  (unattended - only what is certain)" } else { "REMOVE" })
Write-Host "  Nothing is deleted. Anything found is MOVED to C:\ProgramData\NetworkDoctor\quarantine\,"
Write-Host "  and an undo file is written beside this one with the command to reverse every change."
Run "fix.ps1" $(if ($auto) { "-Yes" } else { $null })

Banner 5 "AGENT"
$nd = Join-Path $env:ProgramData "NetworkDoctor"
schtasks /Query /TN "NetworkDoctor Agent" 2>$null | Out-Null
$have = ($LASTEXITCODE -eq 0)
$src = Join-Path $Here "networkdoctor-agent.ps1"
if (-not (Test-Path $src)) { $src = "\\RAKESH-IT\LeakLog\agent-dist\networkdoctor-agent.ps1" }
if (-not $have) {
    $inst = Join-Path $Here "install-agent.cmd"
    if (Test-Path $inst) {
        Write-Host "  No agent on this PC yet - installing it (adds the 'Fix my PC' button)." -ForegroundColor Yellow
        & cmd /c "`"$inst`"" "<nul"
    } else {
        Write-Host "  This PC has no agent, and install-agent.cmd is not beside this file - skipped." -ForegroundColor Yellow
    }
} elseif (Test-Path $src) {
    schtasks /End /TN "NetworkDoctor Agent" 2>$null | Out-Null
    Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -like '*networkdoctor-agent.ps1*' } |
        ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
    New-Item -ItemType Directory -Force -Path $nd | Out-Null
    Copy-Item -LiteralPath $src -Destination (Join-Path $nd "networkdoctor-agent.ps1") -Force
    schtasks /Run /TN "NetworkDoctor Agent" 2>$null | Out-Null
    Write-Host ("  " + (Select-String '\$AgentVersion = ' (Join-Path $nd "networkdoctor-agent.ps1") |
                        Select-Object -First 1).Line) -ForegroundColor Green
} else {
    Write-Host "  The agent file is not beside this one and the share is not reachable - skipped." -ForegroundColor Yellow
}

Remove-Item -LiteralPath (Join-Path $work "*.ps1") -Force -ErrorAction SilentlyContinue
Write-Host ""
Write-Host "  ============================================================" -ForegroundColor DarkGray
Write-Host ("   Done. ONE file to send:  " + (Join-Path $Here ("NetworkDoctor-" + $env:COMPUTERNAME + ".txt"))) -ForegroundColor Green
Write-Host "  ============================================================" -ForegroundColor DarkGray
