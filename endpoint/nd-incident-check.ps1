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
