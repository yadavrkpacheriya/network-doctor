# -*- coding: utf-8 -*-
"""Recurring-issue tracker: grouping, top-10, needs-Claude, and the Claude hand-off."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_issues as ISS  # noqa: E402

NOW = 1_700_000_000


def item(kind, ip, count, status, t_ago_h, text="x", title="T"):
    t = NOW - t_ago_h * 3600
    return {"kind": kind, "ip": ip, "count": count, "status": status, "t": t, "last": t,
            "text": text, "title": title, "fix": "reserve it"}


class Issues(unittest.TestCase):
    def setUp(self):
        self.items = [
            item("dhcp_conflict", "192.168.0.74", 2, "open", 1),
            item("dhcp_conflict", "192.168.0.74", 3, "open", 5),      # same problem again
            item("ip_conflict", "192.168.0.39", 1, "fixed", 2),
            item("mtu", "", 1, "fixed", 30 * 24),                     # old, outside the 1-day window
        ]

    def test_group_merges_same_device_and_kind(self):
        rows = ISS.group(self.items, now=NOW, days=1)
        conflict = next(r for r in rows if r["kind"] == "dhcp_conflict")
        self.assertEqual(conflict["count"], 5)          # 2 + 3
        self.assertEqual(conflict["hits"], 2)
        self.assertTrue(conflict["open"])

    def test_recurring_needs_3_plus(self):
        rec = ISS.recurring(self.items, now=NOW, days=1, min_count=3)
        self.assertTrue(any(r["kind"] == "dhcp_conflict" for r in rec))
        self.assertFalse(any(r["kind"] == "ip_conflict" for r in rec))   # only seen once

    def test_old_items_excluded_from_today(self):
        rows = ISS.group(self.items, now=NOW, days=1)
        self.assertFalse(any(r["kind"] == "mtu" for r in rows))

    def test_needs_claude_only_for_open_recurring(self):
        rows = ISS.group(self.items, now=NOW, days=1)
        conflict = next(r for r in rows if r["kind"] == "dhcp_conflict")
        self.assertTrue(ISS.needs_claude(conflict))
        ipc = next(r for r in rows if r["kind"] == "ip_conflict")
        self.assertFalse(ISS.needs_claude(ipc))         # fixed, and not recurring

    def test_claude_report_has_history_and_code(self):
        rows = ISS.group(self.items, now=NOW, days=1)
        conflict = next(r for r in rows if r["kind"] == "dhcp_conflict")
        md = ISS.claude_report(conflict, self.items, code="def fix(): pass", brain_note="keeps coming back", now=NOW)
        self.assertIn("recurring issue for Claude", md)
        self.assertIn("192.168.0.74", md)
        self.assertIn("def fix()", md)
        self.assertIn("ROOT CAUSE", md)


if __name__ == "__main__":
    unittest.main()


def test_false_alarms_drop_off_the_recurring_banner():
    """Rakesh, 10 Dec: the same false crash/disk items kept showing on the 'needs a permanent fix' banner even
    after the app learned they were false. recurring() / needs_claude() must drop likely-false verdicts."""
    import nd_issues as ISS
    import time
    now = time.time()
    def rows(kind, item, detail, n=5):
        return [{"kind": kind, "item": item, "detail": detail, "ip": "", "title": kind,
                 "t": now - 3600, "last": now - 60, "count": 1, "status": "open"} for _ in range(n)]
    # a warm-but-healthy SSD and clean power-cut restarts are FALSE -> must NOT be on the banner
    false_items = rows("disk_smart", "SSD", "running at 69 C, 0 unreadable, life used 2") + \
                  rows("power_loss", "Power", "12 restarts were power losses, not crashes")
    # a genuinely failing disk and real blue screens ARE real -> must stay on the banner
    real_items = rows("disk_smart", "SSD", "5 unreadable sector(s)") + \
                 rows("crashes", "Windows", "3 crash restart(s) and 2 blue screen(s) in 14 days")
    rec = ISS.recurring(false_items + real_items, now=now, days=1, min_count=3)
    kinds = {r["kind"] for r in rec}
    assert "disk_smart" in kinds           # the REAL unreadable-sector disk stays
    assert "crashes" in kinds              # the REAL blue screens stay
    assert "power_loss" not in kinds       # the clean power cuts are gone
    # the warm-but-clean SSD (also disk_smart) is false, but the real disk_smart keeps that kind present; verify
    # the specific false row's detail is not among the recurring details
    details = " ".join(r.get("detail", "") for r in rec)
    assert "life used 2" not in details    # the warm-clean SSD row was dropped
    assert "power losses" not in details


def test_beacons_drop_off_the_send_to_claude_list():
    """Rakesh, 14 Dec: the recurring 'phone-home' beacons kept showing on Send-to-Claude even after I asked to clear
    them. A fleet-wide shared-service beacon, and any bare address-only beacon (no program to fix), must drop off."""
    import nd_issues as ISS
    import time
    now = time.time()

    def beacon(pc, ip):
        return {"kind": "beacon", "ip": ip, "title": "Steady phone-home", "fix": "",
                "text": "%s: Steady 'phone-home' to %s at 12 Dec 09:10" % (pc, ip),
                "item": ip, "detail": "", "t": now - 3600, "last": now - 60, "count": 500, "status": "acknowledged"}

    # 7 PCs on one block = shared service; plus a lone bare beacon to an unknown IP (no program behind it)
    items = [beacon(p, "72.154.7.%d" % (100 + i))
             for i, p in enumerate(["SUMIT", "GOVIND", "PPC", "FANAIR", "PLANT", "HITESH", "MUKESH"])]
    items.append(beacon("3D-EXPERIENCES", "171.33.116.152"))
    fleet = ISS.beacon_fleet(items)
    assert fleet["net"]["72.154.7"] == 7
    rows = ISS.top_issues(items, now=now, days=1, n=20)
    assert not any(ISS.needs_claude(r, fleet) for r in rows)   # NONE of the beacons go to Claude
    assert ISS.recurring(items, now=now) == []

    # a REAL breach with a named program behind it must STILL reach Claude
    real = [{"kind": "beacon", "ip": "5.5.5.5", "title": "breach", "fix": "",
             "text": "X: evil.exe (score 9) calling out to 5.5.5.5", "item": "5.5.5.5",
             "detail": "evil.exe score 9 calling out", "t": now - 3600, "last": now - 60,
             "count": 5, "status": "open"} for _ in range(4)]
    rfleet = ISS.beacon_fleet(real)
    assert any(ISS.needs_claude(r, rfleet) for r in ISS.top_issues(real, now=now, n=20))
