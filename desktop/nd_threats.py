"""nd_threats.py - the known shapes of an attack, beyond "this folder looks odd" (pure logic).

Rakesh, 1 Dec: "i want these plus more known malwares trojans and any other patterns to find by it".

What this is: a rule table of techniques that are high-signal and public - the ways real intrusions hide,
persist, steal and mine on Windows. Each rule says what it looks for, why that matters, and what it would
mean if it fired. The same table drives the PowerShell check, so the tool and the app agree.

What this is NOT, said plainly so nobody mistakes it: this is not an anti-virus. It has no signature feed,
no behavioural engine, no sandbox, and no team watching new families. It finds TECHNIQUES, which is why it
found a loader Sophos missed - and it will still miss things Sophos catches. Run both.

Severity: 5+ is raised as malicious, 3-4 as worth checking, matching nd_rogue so one scale means one thing.
"""
from __future__ import annotations

import re

# (key, points, where to look, what it is, why it matters)
RULES = [
    # ---- running something that is not a program: the "living off the land" techniques
    ("lolbin_mshta", 4, "startup", r"mshta(\.exe)?\s+(https?:|javascript:|vbscript:)",
     "mshta running a script straight from a URL",
     "mshta is a Windows program that runs HTML applications. Nothing legitimate on an office PC asks it "
     "to fetch and run a script from the internet."),
    ("lolbin_ps_encoded", 5, "startup", r"powershell[^\n]*\s-(e|ec|enc|encodedcommand)\s",
     "PowerShell started with a base64-encoded command",
     "Encoding a command hides what it does from anyone reading the task. Administrators write readable "
     "scripts; droppers encode them."),
    ("lolbin_ps_hidden_download", 5, "startup",
     r"powershell[^\n]*(downloadstring|downloadfile|invoke-webrequest|iwr |iex |invoke-expression)",
     "PowerShell fetching code and running it",
     "This is the single most common way a foothold pulls its next stage."),
    ("lolbin_certutil", 4, "startup", r"certutil[^\n]*(-decode|-urlcache|-f\s+-decode)",
     "certutil used to download or decode a file",
     "certutil is a certificate tool. Used to fetch or unpack a payload, it is a known malware technique "
     "- it is also why Sophos blocked an earlier version of this very toolkit."),
    ("lolbin_bitsadmin", 4, "startup", r"bitsadmin[^\n]*(/transfer|/addfile)",
     "bitsadmin transferring a file",
     "A background-transfer tool used to pull a payload without opening a browser."),
    ("lolbin_regsvr32", 4, "startup", r"regsvr32[^\n]*(scrobj\.dll|/i:\s*https?:)",
     "regsvr32 running a remote script",
     "The 'Squiblydoo' technique: a Windows registration tool made to execute a script from a URL."),
    ("lolbin_rundll_js", 4, "startup", r"rundll32[^\n]*(javascript:|\.dll,\s*#\d+\s+https?:)",
     "rundll32 running JavaScript",
     "rundll32 exists to call functions in a DLL, not to run script from a command line."),
    ("lolbin_msiexec_url", 4, "startup", r"msiexec[^\n]*\s/i\s+\"?https?://",
     "msiexec installing from a URL",
     "A silent install pulled straight off the internet."),
    ("script_in_user_folder", 3, "startup",
     r"(wscript|cscript)[^\n]*\\(AppData|ProgramData|Temp|Users\\Public)\\[^\n]*\.(vbs|js|wsf)",
     "a VBScript or JScript running from a user folder",
     "Script files in AppData that start with Windows are a classic foothold."),

    # ---- persistence in places people rarely look
    ("winlogon_shell", 5, "registry", r"Winlogon\.Shell\s*=\s*(?!explorer\.exe\s*$)\S",
     "the Winlogon Shell value changed",
     "This decides what Windows starts as your desktop. It should be explorer.exe and nothing else."),
    ("winlogon_userinit", 5, "registry",
     r"Winlogon\.Userinit\s*=\s*(?!C:\\Windows\\system32\\userinit\.exe,?\s*$)\S",
     "the Winlogon Userinit value changed",
     "Runs at every logon, before anything you see. A second program added here starts with every login."),
    ("ifeo_debugger", 5, "registry", r"Image File Execution Options.*Debugger",
     "a Debugger set on a program",
     "Windows will launch the 'debugger' instead of the program. Used to hijack a common program, and to "
     "stop anti-virus from starting."),
    ("appinit_dlls", 4, "registry", r"AppInit_DLLs",
     "AppInit_DLLs is not empty",
     "Every program that loads user32.dll also loads whatever is listed here."),
    ("com_hijack", 4, "registry", r"CLSID\\.*InprocServer32.*\\(AppData|ProgramData)\\",
     "a COM object pointing into a user folder",
     "COM hijacking: Windows is told to load the attacker's DLL whenever a common component is used."),
    ("startup_script", 3, "file", r"\\Start Menu\\Programs\\Startup\\.*\.(vbs|js|bat|cmd|ps1|lnk)",
     "a script in the Startup folder",
     "Runs at every logon for that user."),

    # ---- getting ready to do damage
    ("shadow_delete", 5, "startup", r"(vssadmin[^\n]*delete\s+shadows|wmic[^\n]*shadowcopy\s+delete)",
     "shadow copies being deleted",
     "Windows' own restore points are being destroyed. This is what ransomware does minutes before it "
     "encrypts, so that nothing can be rolled back."),
    ("recovery_off", 5, "startup", r"bcdedit[^\n]*(recoveryenabled\s+no|bootstatuspolicy\s+ignoreallfailures)",
     "Windows recovery switched off",
     "Another ransomware preparation step: stop the PC from offering repair options."),
    ("backup_delete", 5, "startup", r"wbadmin[^\n]*delete\s+(catalog|systemstatebackup)",
     "the backup catalogue being deleted",
     "Destroying the record of backups so they cannot be restored."),
    ("av_exclusion_wide", 4, "av", r"Add-MpPreference[^\n]*ExclusionPath[^\n]*\b[A-Za-z]:\\?(\"|\s|$)",
     "a whole drive added to the anti-virus exclusions",
     "Excluding C:\\ from scanning is not a maintenance step; it is how malware buys itself safety."),

    # ---- stealing what is on the PC
    ("lsass_dump", 5, "file", r"\\(lsass|lsa)[^\\]*\.(dmp|dump)$",
     "a memory dump of lsass",
     "lsass holds the passwords of everyone logged in. A dump of it exists to be taken away and cracked."),
    ("cred_tool", 5, "file", r"\\(mimikatz|procdump|lazagne|pwdump|wce)[^\\]*\.exe$",
     "a credential-stealing tool on disk",
     "These have one purpose. None of them belongs on an accounts PC."),
    ("hive_copy", 4, "file", r"\\(sam|system|security)\.(hiv|save|bak)$",
     "a copy of a registry hive",
     "The SAM and SYSTEM hives together contain the local password hashes."),

    # ---- mining
    ("stratum", 5, "startup", r"stratum\+(tcp|ssl)://",
     "a mining pool address in a command line",
     "stratum is the protocol mining pools use. There is no innocent reading of this on an office PC."),
    ("miner_names", 4, "file", r"\\(xmrig|nbminer|phoenixminer|lolminer|t-rex|nicehash)[^\\]*\.exe$",
     "a known mining program on disk",
     "Mining software installed on a company PC is either theft of electricity or a sign of intrusion."),

    # ---- ways in, and ways back in
    ("new_local_admin", 4, "startup", r"net\s+localgroup\s+administrators[^\n]*/add",
     "a local administrator being added from a script",
     "A second administrator account is how an intruder keeps access after the first hole is closed."),
    ("rdp_enabled", 3, "setting", r"fDenyTSConnections.*0",
     "Remote Desktop switched on",
     "Fine if you meant it. On a PC that never needed it, it is a door someone opened."),
    ("firewall_off", 4, "setting,startup", r"netsh[^\n]*advfirewall[^\n]*set[^\n]*state\s+off",
     "the Windows firewall switched off",
     "Nothing legitimate turns the firewall off and leaves it off."),
    ("defender_disabled", 5, "setting,startup", r"(DisableAntiSpyware.*1|Set-MpPreference[^\n]*-DisableRealtimeMonitoring\s+\$?true)",
     "real-time protection switched off",
     "The first thing many intrusions do, and the reason they then go unnoticed."),
]

BY_KEY = {r[0]: r for r in RULES}
CRITICAL, WARNING = 5, 3


def check(where, text):
    """Everything in this table that matches `text` for this kind of place. Returns [(key, points, what,
    why)], worst first. `where` filters the table: startup, registry, file, av, account, setting."""
    out = []
    for key, pts, scope, pattern, what, why in RULES:
        if where and where not in [x.strip() for x in scope.split(",")]:
            continue
        try:
            if re.search(pattern, text or "", re.I):
                out.append((key, pts, what, why))
        except re.error:
            continue
    out.sort(key=lambda r: -r[1])
    return out


def severity(points):
    if points >= CRITICAL:
        return "critical"
    if points >= WARNING:
        return "warning"
    return ""


def scopes():
    out = set()
    for r in RULES:
        out.update(x.strip() for x in r[2].split(","))
    return sorted(out)


def summary(hits):
    """hits: [(key, points, what, why)] already collected from a PC."""
    if not hits:
        return "None of the known attack techniques were found."
    worst = max(h[1] for h in hits)
    return "%d known technique(s) found, worst is %s: %s" % (
        len(hits), severity(worst), sorted(hits, key=lambda h: -h[1])[0][2])
