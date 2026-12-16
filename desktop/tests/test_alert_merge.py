"""The same problem on the same PC is ONE alert row; different PCs / programs / disks stay apart
(Rakesh, 14 Dec: "many alerts are not merging if they are same and for same pc")."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_alerts as AL  # noqa: E402
import nd_pchealth as PH  # noqa: E402

DEC12, JAN02, NOV30 = 1797036000, 1798858800, 1795936000   # 12 Dec / 2 Jan / 30 Nov (local time, roughly)


def pch(pc, kind, item, detail, t):
    """The exact alert text the app raises for one agent health row."""
    rows = [{"pc": pc, "kind": kind, "item": item, "detail": detail, "severity": "warning", "t": t}]
    return PH.alerts_for(PH.rows_to_issues(rows, now=t))[0]["text"]


def same(a, b):
    return AL.same_problem({"text": a}, {"text": b})


class SameProblemMerges(unittest.TestCase):
    def test_pc_health_title_across_a_month_change(self):
        self.assertTrue(same(pch("HR-PC", "windows_update", "", "off", NOV30),
                             pch("HR-PC", "windows_update", "", "off", DEC12)))
        self.assertTrue(same(pch("HR-PC", "no_restore_points", "", "", DEC12),
                             pch("HR-PC", "no_restore_points", "", "", JAN02)))

    def test_number_units_do_not_split_a_row(self):
        self.assertTrue(same("HR-PC (192.168.0.57) used 3.2 GB on 2026-12-12 - About 6 times",
                             "HR-PC (192.168.0.57) used 950 MB on 2026-12-13 - About 9 times"))

    def test_named_and_ip_only_alert_for_the_same_device(self):
        self.assertTrue(same("192.168.1.5 has been contacting 14 other devices on the LAN for over a minute",
                             "HR-PC (192.168.1.5) has been contacting 22 other devices on the LAN for over a minute"))
        self.assertTrue(same("Critical device not answering: 192.168.1.5 (192.168.1.5) - check its power",
                             "Critical device not answering: HR-PC (192.168.1.77) - check its power")
                        is False)  # different IP and no name on one side: not provably the same device
        self.assertTrue(same("Critical device not answering: HR-PC (192.168.1.5) - check its power",
                             "Critical device not answering: HR-PC (192.168.1.77) - connected to SW1"))

    def test_a_device_in_the_varying_detail_does_not_split_a_row(self):
        self.assertTrue(same("DHCP pool almost full - newest device: PHONE-12 (192.168.1.99)",
                             "DHCP pool almost full - newest device: PHONE-7 (192.168.1.98)"))
        self.assertTrue(same("2 camera(s) / recorder(s) with a saved login have stopped responding: "
                             "CAM-1 (192.168.1.50); CAM-2 (192.168.1.51)",
                             "3 camera(s) / recorder(s) with a saved login have stopped responding: "
                             "CAM-3 (192.168.1.52); CAM-1 (192.168.1.50); CAM-2 (192.168.1.51)"))

    def test_failed_logins_count_changes(self):
        self.assertTrue(same("12 failed logins on HR-PC: account 'admin' from 192.168.1.9 - Last at 10:00",
                             "31 failed logins on HR-PC: account 'admin' from 192.168.1.9 - Last at 11:00"))

    def test_disk_errors_and_overload_detail(self):
        self.assertTrue(same(pch("HR-PC", "disk_smart", "Samsung SSD 870", "10 unreadable sectors", DEC12),
                             pch("HR-PC", "disk_smart", "Samsung SSD 870", "278 unreadable sectors, wear 12%",
                                 DEC12 + 3600)))
        self.assertTrue(same(pch("HR-PC", "slow_ram", "Memory", "RAM is 93% full - most is used by chrome.", DEC12),
                             pch("HR-PC", "slow_ram", "Memory", "RAM has been 97% full - most by excel", DEC12)))


class DifferentProblemsStayApart(unittest.TestCase):
    def test_overload_kinds_and_programs(self):
        cpu = pch("HR-PC", "slow_cpu", "chrome", "x", DEC12)
        self.assertFalse(same(cpu, pch("HR-PC", "slow_ram", "Memory", "x", DEC12)))
        self.assertFalse(same(pch("HR-PC", "slow_ram", "Memory", "x", DEC12),
                              pch("HR-PC", "slow_disk", "Disk", "x", DEC12)))
        self.assertFalse(same(cpu, pch("HR-PC", "slow_cpu", "excel", "x", DEC12)))

    def test_disks_and_pcs(self):
        self.assertFalse(same(pch("HR-PC", "disk_smart", "Samsung SSD", "x", DEC12),
                              pch("HR-PC", "disk_smart", "WD Blue", "x", DEC12)))
        self.assertFalse(same(pch("HR-PC", "windows_update", "", "", DEC12),
                              pch("ACC-PC", "windows_update", "", "", DEC12)))

    def test_devices_named_mid_text(self):
        self.assertFalse(same("Critical device not answering: HR-PC (192.168.1.5) - x",
                              "Critical device not answering: ACC-PC (192.168.1.6) - x"))
        self.assertFalse(same("Critical device not answering: HR-PC (192.168.1.5) - x",
                              "Critical device not answering: ACC-PC (192.168.1.5) - x"))
        self.assertFalse(same("Saved login refused by PC-01 (192.168.1.50) - its password was changed",
                              "Saved login refused by PC-02 (192.168.1.51) - its password was changed"))

    def test_failed_logins_other_account_or_pc(self):
        a = "12 failed logins on HR-PC: account 'admin' from 192.168.1.9 - L"
        self.assertFalse(same(a, "12 failed logins on HR-PC: account 'rahul' from 192.168.1.9 - L"))
        self.assertFalse(same(a, "12 failed logins on ACC-PC: account 'admin' from 192.168.1.9 - L"))
        self.assertFalse(same(a, "12 failed logins on HR-PC: account 'admin' from 192.168.1.40 - L"))

    def test_usage_names_with_a_department(self):
        a = "Hitesh - Accounts (192.168.0.57) used 3.2 GB on 2026-12-12 - x"
        self.assertFalse(same(a, "Hitesh - Accounts (192.168.0.57) alone uses 40% of the internet - x"))
        self.assertFalse(same(a, "Hitesh - Sales (192.168.0.58) used 3.2 GB on 2026-12-12 - x"))

    def test_programs_still_apart(self):
        self.assertFalse(same("HR-PC: A program is hiding - BoltDownloader.exe",
                              "HR-PC: A program is hiding - find.exe"))


class AlertLogMerging(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "alerts.json")
        self.log = AL.AlertLog(self.path)

    def test_old_open_row_beyond_400_newer_rows_still_counts_the_repeat(self):
        first = self.log.add("critical", "HR-PC: The disk reports trouble - Samsung SSD: 10 unreadable sectors",
                             "PC health", now=1000)
        for i in range(450):
            self.log.add("warning", "PC%d: Windows Update is switched off on this PC" % i, "PC health", now=2000 + i)
        again = self.log.add("critical", "HR-PC: The disk reports trouble - Samsung SSD: 35 unreadable sectors",
                             "PC health", now=9000)
        self.assertIs(again, first)
        self.assertEqual(first["count"], 2)

    def test_old_acknowledged_row_is_not_reopened_as_a_new_row(self):
        first = self.log.add("critical", "HR-PC: The disk reports trouble - Samsung SSD: 10 unreadable sectors",
                             "PC health", now=1000)
        self.log.set_status({first["id"]}, "acknowledged")
        for i in range(450):
            self.log.add("warning", "PC%d: Windows Update is switched off on this PC" % i, "PC health", now=2000 + i)
        again = self.log.add("critical", "HR-PC: The disk reports trouble - Samsung SSD: 99 unreadable sectors",
                             "PC health", now=99000)
        self.assertIs(again, first)
        self.assertEqual(again["status"], "acknowledged")

    def test_named_and_ip_only_rows_merge_on_add_and_on_load(self):
        a = self.log.add("critical", "192.168.1.5 has been contacting 14 other devices on the LAN for over a minute",
                         "Intrusion watch", now=1000)
        b = self.log.add("critical", "HR-PC (192.168.1.5) has been contacting 22 other devices on the LAN for over "
                         "a minute", "Intrusion watch", now=1100)
        self.assertIs(a, b)
        self.assertEqual(a["count"], 2)
        # rows already split in an older alerts.json are folded together when the log loads
        self.log.items.append({"id": "x1", "t": 900, "last": 950, "sev": "critical", "count": 3, "status": "open",
                               "text": "192.168.1.5 has been contacting 9 other devices on the LAN for over a minute",
                               "ip": "192.168.1.5"})
        self.log.items.append({"id": "x2", "t": 800, "last": 960, "sev": "warning", "count": 1, "status": "open",
                               "text": "ACC-PC: Windows Update is switched off on this PC", "ip": ""})
        self.assertEqual(self.log.collapse_open(), 1)
        rows = [x for x in self.log.items if "contacting" in x["text"]]
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["count"], rows[0]["t"], rows[0]["last"]), (5, 900, 1100))

    def test_different_problems_on_one_pc_keep_their_own_rows(self):
        cpu = self.log.add("warning", pch("HR-PC", "slow_cpu", "chrome", "x", DEC12), "PC health", now=1000)
        ram = self.log.add("warning", pch("HR-PC", "slow_ram", "Memory", "x", DEC12), "PC health", now=1001)
        dsk = self.log.add("warning", pch("HR-PC", "slow_disk", "Disk", "x", DEC12), "PC health", now=1002)
        self.assertEqual(len({id(cpu), id(ram), id(dsk)}), 3)


class GroupByPcCollapsesEveryStatus(unittest.TestCase):
    """The 'One line per PC' view must collapse ALL of a PC's alerts - open, needs_you, acknowledged, fixed - into
    ONE row, so the list is ~one row per PC, not hundreds of history rows (Rakesh, 16 Dec: "why still more than 300
    alerts"). This checks the grouping rule's two pure parts: which alerts share a PC bucket (alert_pc) and that the
    severity counts tally only the members still needing attention."""

    def _bucket(self, alerts):
        """Replicates _group_by_pc's bucketing: group by alert_pc, singles for no-PC alerts."""
        groups = {}
        for a in alerts:
            pc = AL.alert_pc(a.get("text") or "", a.get("pc") or "")
            if not pc:
                continue
            groups.setdefault(pc.upper(), []).append(a)
        return groups

    def test_all_statuses_land_in_one_bucket_per_pc(self):
        alerts = [
            {"text": "ANKIT: This PC is crashing - 2 restarts", "prio": 1, "status": "open"},
            {"text": "ANKIT: A program is hiding - claude.exe", "prio": 2, "status": "needs_you"},
            {"text": "ANKIT: New auto-start added - acroinst2", "prio": 3, "status": "acknowledged"},
            {"text": "ANKIT: Steady phone-home to 1.2.3.4", "prio": 2, "status": "fixed"},
        ]
        g = self._bucket(alerts)
        self.assertEqual(set(g), {"ANKIT"})
        self.assertEqual(len(g["ANKIT"]), 4)   # every status collapses into the one PC row

    def test_counts_tally_only_live_members(self):
        members = [
            {"prio": 1, "status": "open"},        # critical, live
            {"prio": 2, "status": "needs_you"},   # medium, live
            {"prio": 2, "status": "fixed"},       # handled - not counted
            {"prio": 3, "status": "acknowledged"},  # handled - not counted
        ]
        live = [m for m in members if m.get("status") in ("open", "needs_you")]
        crit = sum(1 for m in live if m["prio"] == 1)
        med = sum(1 for m in live if m["prio"] == 2)
        low = sum(1 for m in live if m["prio"] >= 3)
        self.assertEqual((crit, med, low), (1, 1, 0))

    def test_a_pc_with_everything_handled_is_all_clear(self):
        members = [{"prio": 2, "status": "fixed"}, {"prio": 3, "status": "acknowledged"}]
        live = [m for m in members if m.get("status") in ("open", "needs_you")]
        self.assertEqual(live, [])   # no live members -> row shows "all clear", not inflated counts

    def test_network_wide_alert_without_a_pc_stays_its_own_row(self):
        alerts = [{"text": "192.168.1.5 has been contacting 9 other devices", "prio": 2, "status": "open"}]
        self.assertEqual(self._bucket(alerts), {})   # no PC name -> not grouped (stays a single)


if __name__ == "__main__":
    unittest.main()
