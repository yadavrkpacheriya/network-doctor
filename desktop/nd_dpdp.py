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

CHECKS = ["os_supported", "encrypted", "antivirus", "firewall", "windows_update", "screen_lock"]


def _ver(os_version):
    """Major build from an OS version string like '10.0.22631' -> (10, 0, 22631)."""
    nums = [int(x) for x in re.findall(r"\d+", str(os_version or ""))][:3]
    return tuple(nums + [0] * (3 - len(nums)))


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

    # Verdict: REPLACE if the OS is EOL (can't be patched without an upgrade/new PC); else FIX if any safeguard
    # fails; else OK.
    if checks["os_supported"] == "fail":
        verdict = "REPLACE"
        fixes.insert(0, "Upgrade this PC to a supported Windows (11), or replace it if it cannot run Windows 11.")
    elif any(v == "fail" for v in checks.values()):
        verdict = "FIX"
    else:
        verdict = "OK"
    return {"verdict": verdict, "checks": checks, "reasons": reasons, "fixes": fixes, "os_text": text}


def summary(assessments):
    """Count verdicts across a list of assess() results."""
    out = {"OK": 0, "FIX": 0, "REPLACE": 0}
    for a in assessments:
        out[a["verdict"]] = out.get(a["verdict"], 0) + 1
    return out
