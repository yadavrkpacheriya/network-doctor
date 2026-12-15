"""nd_dpdp.py - a device-level DPDP (India Digital Personal Data Protection Act, 2023) readiness cross-check.

DPDP is not a device certification; it requires a Data Fiduciary to apply "reasonable security safeguards" to
protect personal data (Section 8(5)). On an office PC that handles staff/payroll/customer personal data, that
maps to concrete, checkable controls. This module turns each PC's reported facts into a plain verdict:

  OK      - the checkable safeguards are in place.
  FIX     - a safeguard is missing but can be switched on (encrypt the disk, turn on antivirus / firewall /
            Windows Update / screen lock). No new hardware needed.
  REPLACE - the OS itself is out of security support (e.g. Windows 10 after 14 Oct 2025) and the PC cannot be
            brought back to a supported, patched state without an OS upgrade or, if it can't run a current
            Windows, a new PC.

This is an internal readiness aid, not legal advice. It flags technical gaps; the organisation decides policy.
"""
import datetime
import re

# Microsoft end-of-support dates (security updates stop). Windows 10 (all mainstream editions): 14 Oct 2025.
WIN10_EOL = datetime.date(2025, 10, 14)
WIN7_EOL = datetime.date(2020, 1, 14)
WIN8_EOL = datetime.date(2023, 1, 10)

CHECKS = ["os_supported", "activated", "updates_current", "encrypted", "antivirus", "firewall",
          "windows_update", "screen_lock", "no_autologin", "tpm", "secure_boot"]


def _ver(os_version):
    """Major build from an OS version string like '10.0.22631' -> (10, 0, 22631)."""
    nums = [int(x) for x in re.findall(r"\d+", str(os_version or ""))][:3]
    return tuple(nums + [0] * (3 - len(nums)))


def cpu_win11_ready(cpu):
    """Is this CPU on Microsoft's Windows 11 supported list? ('yes'|'no'|'unknown', human text).
    Microsoft requires, broadly: Intel Core 8th gen or newer (and Celeron/Pentium Gold from the same era),
    AMD Ryzen 2000 or newer (Zen+), or any modern workstation/server chip. This reads the CPU NAME the PC
    reports and checks the generation - the single biggest reason a PC can't take Windows 11 (Rakesh, 15 Dec:
    a PC below 8th-gen can't run Win11, say so clearly)."""
    import re
    c = (cpu or "").strip()
    if not c:
        return "unknown", ""
    low = c.lower()
    # Intel Core iX-NNNN(X): the first digit(s) before the last 3 are the generation (i5-8250U -> 8, i7-11700 -> 11,
    # i5-520M -> 5). 8th gen or newer = supported.
    m = re.search(r"\bi[3579][\- ]?(\d{3,5})[a-z]*\b", low)
    if m:
        num = m.group(1)
        gen = int(num[:-3]) if len(num) >= 4 else int(num[0])   # 8250->8, 11700->11, 520->5
        if gen >= 8:
            return "yes", "Intel Core %dth-gen - supports Windows 11" % gen
        return "no", "Intel Core %dth-gen - too old for Windows 11 (needs 8th-gen or newer)" % gen
    # AMD Ryzen N xxxx: Ryzen 2000+ (Zen+) is supported; Ryzen 1000 is not.
    m = re.search(r"ryzen\s+\d+\s+(\d{4})", low)
    if m:
        series = int(m.group(1))
        if series >= 2000:
            return "yes", "AMD Ryzen %d - supports Windows 11" % series
        return "no", "AMD Ryzen %d - too old for Windows 11 (needs Ryzen 2000 or newer)" % series
    # Known-too-old families, whatever the number
    if re.search(r"\b(core2|core 2|pentium 4|celeron [dn]|atom|core i[3579]-[12][0-9]{2}[a-z]?\b)", low):
        return "no", "This CPU is older than Windows 11 supports"
    # Modern Xeon / Threadripper / Core Ultra - treat as capable
    if "core ultra" in low or re.search(r"xeon.*(gold|silver|platinum|w-)", low) or "threadripper" in low:
        return "yes", "%s - supports Windows 11" % c
    return "unknown", ""


def os_support(os_name, os_version, today=None):
    """('supported'|'eol'|'unknown', human text). Windows 11 = build >= 22000; Windows 10 reached EOL 14 Oct 2025."""
    today = today or datetime.date.today()
    name = (os_name or "").lower()
    v = _ver(os_version)
    if "windows 11" in name or (v[0] == 10 and v[2] >= 22000):
        return "supported", "Windows 11 (in support)"
    if "windows 10" in name or (v[0] == 10 and v[2] < 22000 and v[2] >= 10240):
        if today >= WIN10_EOL:
            return "eol", "Windows 10 - out of security support since 14 Oct 2025"
        return "supported", "Windows 10 (supported until 14 Oct 2025)"
    if "windows 8" in name:
        return "eol", "Windows 8/8.1 - out of support"
    if "windows 7" in name:
        return "eol", "Windows 7 - out of support"
    if "server" in name:
        return "unknown", "Windows Server - check its own lifecycle"
    if not name:
        return "unknown", "OS not reported yet"
    return "unknown", str(os_name)


def assess(hw, today=None):
    """Assess ONE PC from its reported hw dict. Returns a dict:
    {verdict: OK|FIX|REPLACE, checks: {name: 'pass'|'fail'|'unknown'}, reasons: [..], fixes: [..]}.
    'unknown' never fails a PC - we only flag what we can actually see."""
    hw = hw or {}
    checks, reasons, fixes = {}, [], []

    status, text = os_support(hw.get("os_name"), hw.get("os_version"), today=today)
    checks["os_supported"] = {"supported": "pass", "eol": "fail", "unknown": "unknown"}[status]
    if status == "eol":
        reasons.append(text + " - it no longer gets security patches, so personal data on it is at risk.")

    def flag(key, value_on, label, fix_text):
        v = (hw.get(key) or "").lower()
        if v in ("on", "yes", "true", "1", "enabled"):
            checks[key] = "pass"
        elif v in ("off", "no", "false", "0", "disabled", "partial"):
            checks[key] = "fail"
            reasons.append(label)
            fixes.append(fix_text)
        else:
            checks[key] = "unknown"

    # disk encryption at rest
    flag("encrypted", "on", "The system drive is not encrypted - if the PC is lost or stolen, its data can be read.",
         "Turn on BitLocker drive encryption.")
    # antivirus (reported as a string of product names; empty => none)
    av = (hw.get("antivirus") or "").strip()
    if av:
        checks["antivirus"] = "pass"
    else:
        checks["antivirus"] = "unknown"   # SecurityCenter can be blank on domainless PCs; don't hard-fail
    # firewall
    flag("firewall", "on", "The Windows Firewall is off or only partly on.", "Turn the Windows Firewall on for all profiles.")
    # Windows Update
    wu = (hw.get("windows_update") or hw.get("wu") or "").lower()
    if wu in ("on", "running", "manual", "automatic"):
        checks["windows_update"] = "pass"
    elif wu in ("off", "disabled", "stopped"):
        checks["windows_update"] = "fail"
        reasons.append("Windows Update is switched off - the PC is missing security fixes.")
        fixes.append("Turn Windows Update back on (the app can do this from Fix everything).")
    else:
        checks["windows_update"] = "unknown"
    # screen auto-lock
    flag("screen_lock", "on", "The screen does not lock itself when idle - anyone can read personal data on an unattended PC.",
         "Set the screen to lock after a few minutes (a password-protected screen saver or Windows lock).")

    # Windows activated (genuine / licensed). An unactivated PC misses some settings and signals unmanaged software.
    act = (hw.get("activated") or "").lower()
    if act == "yes":
        checks["activated"] = "pass"
    elif act == "no":
        checks["activated"] = "fail"
        reasons.append("Windows is not activated (not genuinely licensed) on this PC.")
        fixes.append("Activate Windows with a valid licence.")
    else:
        checks["activated"] = "unknown"

    # Security updates current (a patch installed in the last ~45 days).
    upd = (hw.get("updates") or "").lower()
    if upd == "current":
        checks["updates_current"] = "pass"
    elif upd == "behind":
        checks["updates_current"] = "fail"
        reasons.append("No security update has installed recently - the PC is behind on patches.")
        fixes.append("Run Windows Update and install the pending security updates.")
    else:
        checks["updates_current"] = "unknown"

    # No auto-login (auto-login stores the password in the registry in clear text - a real data risk).
    al = (hw.get("auto_login") or "").lower()
    if al == "off":
        checks["no_autologin"] = "pass"
    elif al == "on":
        checks["no_autologin"] = "fail"
        reasons.append("Automatic login is on - the account password is stored in plain text and anyone who starts the PC is signed in.")
        fixes.append("Turn off automatic login so the PC asks for a password at start-up.")
    else:
        checks["no_autologin"] = "unknown"

    # TPM 2.0 and Secure Boot - mainly Windows-11 readiness (and needed for strong BitLocker). Treated as INFO:
    # a missing TPM doesn't by itself fail DPDP, but it tells you whether an EOL PC can even be UPGRADED to Win11
    # or must be REPLACED.
    tpm = (hw.get("tpm") or "").lower()
    checks["tpm"] = "pass" if tpm == "2.0" else ("unknown" if tpm in ("", None) else "fail")
    sb = (hw.get("secure_boot") or "").lower()
    checks["secure_boot"] = "pass" if sb == "on" else ("unknown" if sb == "" else "fail")
    # Windows-11 capability = CPU on Microsoft's supported list AND TPM 2.0 AND Secure Boot not disabled. The CPU
    # generation is the one check that usually decides it (Rakesh, 15 Dec: below 8th-gen can't run Win11).
    cpu_rdy, cpu_text = cpu_win11_ready(hw.get("cpu"))
    checks["cpu_win11"] = {"yes": "pass", "no": "fail", "unknown": "unknown"}[cpu_rdy]
    if cpu_rdy == "no":
        win11_capable = False                      # CPU too old -> definitely cannot upgrade in place
    elif cpu_rdy == "yes" and checks["tpm"] == "pass" and checks["secure_boot"] != "fail":
        win11_capable = True                       # all three green -> definitely capable
    elif cpu_rdy == "yes" and tpm in ("", "old", "present"):
        win11_capable = None                       # CPU fine but TPM unclear -> needs a BIOS check (maybe-upgradeable)
    else:
        win11_capable = (checks["tpm"] == "pass" and checks["secure_boot"] != "fail" and cpu_rdy != "no")
    checks["win11_capable"] = ("pass" if win11_capable is True else
                               "fail" if win11_capable is False else "unknown")

    # --- Will it run SMOOTHLY, not just boot? Meeting Microsoft's bare minimum (4 GB RAM, 64 GB disk) makes
    # Windows 11 install, but a PC with 8 GB and an old DDR3-era CPU still hangs and frustrates the user (Rakesh,
    # 15 Dec). Practical recommendation for smooth use: 16 GB+ RAM, an SSD, and a CPU that takes DDR4/DDR5 (a
    # DDR3-only PC is too old to feel fast whatever you add). These never change the DPDP safeguard verdict - they
    # are upgrade/replace advice.
    RAM_SMOOTH_GB = 16
    ram = None
    try:
        ram = float(hw.get("ram_gb") or hw.get("ram_total_gb") or 0)
    except (TypeError, ValueError):
        ram = None
    # Windows reports slightly LESS than the fitted RAM because some is reserved for hardware (a 16 GB PC shows
    # ~15.9 GB, an 8 GB PC ~7.8 GB). Count it as the nearest common size with a ~0.6 GB tolerance, so a real 16 GB
    # machine is 'pass', not a false 'NO' (Rakesh, 15 Dec: 15.9 GB PCs wrongly showed NO). The threshold itself is
    # the nearest-size value, so 15.9 -> 16 passes while a true 8 GB (7.8) still fails.
    ram_eff = None
    if ram:
        ram_eff = ram
        for size in (4, 8, 12, 16, 24, 32, 48, 64, 128):
            if abs(ram - size) <= 0.5:
                ram_eff = float(size)
                break
    checks["ram_ok"] = "unknown" if not ram_eff else ("pass" if ram_eff >= RAM_SMOOTH_GB else "fail")
    # DDR generation the CPU supports. Any Windows-11-capable CPU (Intel 8th-gen+, Ryzen 2000+) is DDR4 or newer,
    # so a DDR3-only machine is one the CPU check already fails - but we say it plainly: a DDR3 PC is a replace,
    # not an upgrade, because adding RAM to a DDR3 board can't make it modern. 'yes' = DDR4/DDR5, 'no' = DDR3/older.
    ddr_ok = "unknown"
    if cpu_rdy == "yes":
        ddr_ok = "yes"                 # Win11-capable CPU => DDR4/DDR5 platform
    elif cpu_rdy == "no":
        ddr_ok = "no"                  # too old for Win11 => DDR3-era (or older) board
    checks["ddr4_plus"] = {"yes": "pass", "no": "fail", "unknown": "unknown"}[ddr_ok]
    # SSD vs HDD, from the reported disks (media field) or the disks text.
    has_ssd = None
    disks = hw.get("disks")
    if isinstance(disks, list) and disks:
        media = " ".join(str((d or {}).get("media", "")).lower() for d in disks if isinstance(d, dict))
        if "ssd" in media:
            has_ssd = True
        elif "hdd" in media and "ssd" not in media:
            has_ssd = False
    checks["ssd_ok"] = "unknown" if has_ssd is None else ("pass" if has_ssd else "fail")
    # free disk space for the upgrade (Win11 needs ~64 GB; keep ~20 GB free to install comfortably)
    free = None
    try:
        free = float(hw.get("disk_free_gb") or 0)
    except (TypeError, ValueError):
        free = None

    smooth_fixes = []
    if checks["ram_ok"] == "fail":
        smooth_fixes.append("Add RAM to at least 16 GB (it has %g GB) - 8 GB or less hangs with Windows 11 plus a "
                            "browser and office apps." % (ram_eff or ram))
    if checks["ddr4_plus"] == "fail":
        smooth_fixes.append("This PC uses old DDR3 memory - adding RAM won't make it fast; replace it with a DDR4/"
                            "DDR5 PC.")
    if checks["ssd_ok"] == "fail":
        smooth_fixes.append("Replace the hard disk with an SSD - an HDD makes Windows 11 feel very slow.")
    if free is not None and 0 < free < 25:        # only when a real low value was reported (0 = not reported)
        smooth_fixes.append("Free up disk space (only %g GB free) - Windows 11 needs about 64 GB and room to "
                            "install." % free)

    # Verdict:
    #  REPLACE - OS out of security support. If it also lacks TPM 2.0, it probably can't even upgrade to Win11,
    #            so it's a hardware replacement; otherwise it can be upgraded in place.
    #  FIX     - supported OS but a DPDP safeguard is off (encryption, antivirus, firewall, updates, lock,
    #            activation, auto-login).
    #  OK      - supported and the safeguards we can see are in place.
    # TPM / Secure Boot alone never force FIX on a supported, otherwise-safe PC - they're readiness info.
    safeguard_fail = any(checks[k] == "fail" for k in
                         ("activated", "updates_current", "encrypted", "firewall", "windows_update",
                          "screen_lock", "no_autologin"))
    if checks["os_supported"] == "fail":
        # OS out of support. Now split by whether the PC can actually run Windows 11:
        #   win11_capable True  -> UPGRADE (upgrade Windows 11 in place, keep the PC)
        #   win11_capable False -> REPLACE (CPU/TPM too old; new PC needed)
        #   win11_capable None  -> UPGRADE? (CPU is fine but TPM/Secure Boot need turning on in BIOS - check first)
        if win11_capable is True:
            verdict = "UPGRADE"
            fixes.insert(0, "Upgrade this PC to Windows 11 - it meets the requirements (%s)." % cpu_text)
        elif win11_capable is False:
            verdict = "REPLACE"
            why = cpu_text if cpu_rdy == "no" else "no TPM 2.0"
            fixes.insert(0, "Replace this PC - it cannot run Windows 11 (%s)." % why)
        else:
            verdict = "UPGRADE"
            fixes.insert(0, "Likely upgradeable to Windows 11 (%s), but turn on TPM 2.0 / Secure Boot in its BIOS "
                            "first, then run the Windows 11 check." % (cpu_text or "CPU looks supported"))
        # For a PC we're going to UPGRADE, add the RAM/SSD/space advice so it runs SMOOTHLY, not just boots. Put it
        # right after the upgrade line so whoever reads the plan buys RAM/SSD at the same time (Rakesh, 15 Dec:
        # upgrading Windows without RAM + storage makes the PC hang and kills productivity).
        if verdict == "UPGRADE" and smooth_fixes:
            for sf in reversed(smooth_fixes):
                fixes.insert(1, "For smooth use: " + sf)
    elif safeguard_fail:
        verdict = "FIX"
    else:
        verdict = "OK"
    # Microsoft Windows 11 minimum requirements, for reference in the UI / export.
    min_req = "Windows 11 minimum: 64-bit CPU (Intel 8th-gen or AMD Ryzen 2000+, which use DDR4/DDR5), 4 GB RAM, 64 GB storage, TPM 2.0, Secure Boot. For smooth use (no hanging): 16 GB+ RAM, an SSD, and a DDR4/DDR5 PC - an old DDR3 machine will frustrate the user whatever you add."
    return {"verdict": verdict, "checks": checks, "reasons": reasons, "fixes": fixes, "os_text": text,
            "win11_capable": win11_capable, "cpu_win11_text": cpu_text, "smooth_fixes": smooth_fixes,
            "min_requirements": min_req}


def summary(assessments):
    """Count verdicts across a list of assess() results."""
    out = {"OK": 0, "FIX": 0, "UPGRADE": 0, "REPLACE": 0}
    for a in assessments:
        out[a["verdict"]] = out.get(a["verdict"], 0) + 1
    return out
