# -*- coding: utf-8 -*-
"""nd_dpdp_compliance.py - DPDP (India's Digital Personal Data Protection Act, 2023) support for Network Doctor.

Rakesh, 16 Dec: "I need every DPDP rule compliance function which can be done through this app". The Act is mostly
organisational (consent, notices, grievance officer, data-processing agreements) - software cannot do those. What a
network/endpoint tool CAN genuinely support is the SECURITY side of the Act: the "reasonable security safeguards"
duty (s.8(5)) and the "personal data breach" notification duty (s.8(6)). This module turns the facts the app already
collects into two things an IT/compliance owner can act on and show:

  1. a FLEET COMPLIANCE SNAPSHOT  - how the whole estate scores on the checkable safeguards (built on nd_dpdp.assess)
  2. a BREACH REGISTER            - every real security incident the app detected, with date/PC/what/action, which is
                                   exactly the record the Act expects you to keep and be able to report within 72h.

This is an INTERNAL READINESS AID, not legal advice or a certificate of compliance. Pure logic, no I/O here beyond
what callers pass in; never raises on bad input.
"""
import time

import nd_dpdp

# The safeguard controls DPDP "reasonable security safeguards" maps to, in plain words, for the dashboard. Each is
# something nd_dpdp.assess() already checks per PC from the agent's report.
SAFEGUARD_CONTROLS = [
    ("encrypted", "Disk encryption (BitLocker)"),
    ("firewall", "Firewall on"),
    ("antivirus", "Antivirus / EDR present"),
    ("screen_lock", "Screen auto-locks"),
    ("os_supported", "OS still gets security updates"),
]

# Alert kinds that represent a genuine security incident worth entering in the breach register. These are the app's
# own confirmed-threat kinds; routine/false ones (environmental, cloud traffic) are excluded.
BREACH_KINDS = ("breach", "rogue_program", "fileless", "bad_parent", "ransomware", "malware", "web_shell")


def fleet_snapshot(assessments):
    """A whole-estate compliance snapshot from a list of (pc_name, assess_result) pairs.

    Returns a dict:
      {total, verdicts: {OK,FIX,UPGRADE,REPLACE}, compliant, compliant_pct,
       controls: [{key, label, pass, fail, unknown, pass_pct}], needs_action: [pc, ...]}
    'compliant' = PCs whose verdict is OK (every checkable safeguard passes and the OS is supported). Never raises."""
    rows = [(p, a) for p, a in (assessments or []) if isinstance(a, dict)]
    total = len(rows)
    verdicts = {"OK": 0, "FIX": 0, "UPGRADE": 0, "REPLACE": 0}
    for _p, a in rows:
        v = a.get("verdict", "")
        if v in verdicts:
            verdicts[v] += 1
    controls = []
    for key, label in SAFEGUARD_CONTROLS:
        p = f = u = 0
        for _pc, a in rows:
            st = (a.get("checks") or {}).get(key)
            if st == "pass":
                p += 1
            elif st == "fail":
                f += 1
            else:
                u += 1
        controls.append({"key": key, "label": label, "pass": p, "fail": f, "unknown": u,
                         "pass_pct": int(round(100.0 * p / total)) if total else 0})
    compliant = verdicts["OK"]
    needs = sorted(p for p, a in rows if a.get("verdict") != "OK")
    return {"total": total, "verdicts": verdicts, "compliant": compliant,
            "compliant_pct": int(round(100.0 * compliant / total)) if total else 0,
            "controls": controls, "needs_action": needs}


def _ts(epoch):
    try:
        return time.strftime("%Y-%m-%d %H:%M", time.localtime(float(epoch)))
    except (TypeError, ValueError):
        return ""


def breach_register(alerts, now=None):
    """Build the breach register from the app's alert log. `alerts` is the list of alert dicts (each with at least
    text, and ideally kind/sev/status/t/last/pc). Returns a list of incident rows, newest first:
      [{when, pc, severity, summary, status, action, kind}]
    Only genuine security incidents are included (BREACH_KINDS, or an alert whose text carries hard breach proof).
    This is the record the Act's 72-hour breach-notification duty expects you to keep. Never raises."""
    import nd_alerts as AL
    out = []
    for x in alerts or []:
        try:
            kind = (x.get("kind") or "").lower()
            text = x.get("text") or ""
            low = text.lower()
            is_breach = kind in BREACH_KINDS
            if not is_breach:
                # hard-proof phrases the app uses for a confirmed compromise, even if the kind wasn't tagged
                for sig in ("treat this pc as breached", "confirmed bad", "known malware", "ransom note",
                            "quarantine", "malware", "breached"):
                    if sig in low:
                        is_breach = True
                        break
            if not is_breach:
                continue
            try:
                pc = AL.alert_pc(text, x.get("pc") or "")
            except Exception:  # noqa: BLE001
                pc = x.get("pc") or ""
            when_ep = x.get("t") or x.get("last") or 0
            status = (x.get("status") or "open").lower()
            # a plain action word from the status
            action = {"fixed": "Remediated", "contained": "Contained / isolated",
                      "acknowledged": "Reviewed - no action needed", "needs_you": "Needs action",
                      "open": "Open - needs action"}.get(status, status.title() or "Open")
            out.append({"when": _ts(when_ep), "when_ep": int(when_ep or 0), "pc": pc or "(network)",
                        "severity": (x.get("sev") or "warning").title(),
                        "summary": text.strip()[:300], "status": status, "action": action, "kind": kind})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda r: r["when_ep"], reverse=True)
    return out


def register_within_hours(register, hours=72, now=None):
    """The incidents from the register in the last `hours` - the window the DPDP breach-notification duty cares about
    (72 hours). Returns (recent_list, count). Never raises."""
    now = float(now if now is not None else time.time())
    cut = now - hours * 3600
    recent = [r for r in (register or []) if r.get("when_ep", 0) >= cut]
    return recent, len(recent)


def readiness_lines(snapshot, register, now=None):
    """A short, plain-words readiness summary for the dashboard header and the export. Returns a list of strings.
    States facts only (counts, percentages) - it never claims the office IS compliant. Never raises."""
    s = snapshot or {}
    total = s.get("total", 0)
    out = []
    if not total:
        return ["No PC reports yet - run the agents, then this fills in."]
    out.append("%d of %d PCs meet every checkable security safeguard (%d%%)."
               % (s.get("compliant", 0), total, s.get("compliant_pct", 0)))
    v = s.get("verdicts", {})
    if v.get("FIX"):
        out.append("%d PC(s) can be made compliant by turning on a setting (encryption, firewall, screen lock)." % v["FIX"])
    if v.get("UPGRADE"):
        out.append("%d PC(s) need a hardware upgrade (RAM/SSD) to run a supported, secure Windows." % v["UPGRADE"])
    if v.get("REPLACE"):
        out.append("%d PC(s) run an OS that no longer gets security updates and should be replaced." % v["REPLACE"])
    recent, n72 = register_within_hours(register or [], 72, now=now)
    total_inc = len(register or [])
    if total_inc:
        out.append("%d security incident(s) on record; %d in the last 72 hours (the DPDP breach-report window)." % (total_inc, n72))
    else:
        out.append("No security incidents detected on record.")
    out.append("This is an internal readiness aid, not legal advice or a certificate of compliance.")
    return out


def csv_rows(snapshot, register):
    """Flat rows for an Excel/CSV export: a controls section then the breach register. Returns (header, rows) where
    each row is a list. Pure; the caller writes the file (nd_xlsx / csv)."""
    header = ["Section", "Item", "Pass", "Fail", "Unknown", "Pass %", "Detail"]
    rows = []
    s = snapshot or {}
    rows.append(["Summary", "PCs fully compliant", s.get("compliant", 0), "",
                 (s.get("total", 0) - s.get("compliant", 0)), s.get("compliant_pct", 0), ""])
    for c in s.get("controls", []):
        rows.append(["Safeguard control", c["label"], c["pass"], c["fail"], c["unknown"], c["pass_pct"], ""])
    for r in register or []:
        rows.append(["Breach register", r["when"], "", "", "", "",
                     "%s | %s | %s | %s" % (r["pc"], r["severity"], r["action"], r["summary"])])
    return header, rows
