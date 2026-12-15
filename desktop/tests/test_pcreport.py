"""The full report each PC's agent writes about itself, and the ways to get it.

Rakesh, 1 Dec: "connect it with network doctor agent so everything runs and all data will scan with network
doctor regularly for future safety and i can download the file anytime through my pc or mobile".
"""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_agentdrop as AD  # noqa: E402
import nd_pcreport as PR  # noqa: E402

AGENT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "endpoint", "networkdoctor-agent.ps1")


def make(d, pc, body):
    p = os.path.join(d, "report-%s.txt" % pc)
    with open(p, "w", encoding="utf-8") as f:
        f.write(body)
    return p


class Finding(unittest.TestCase):
    def test_newest_first_and_one_per_pc(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            make(a, "RAHUL", "VERDICT\n  nothing on this PC looks like a breach\n")
            old = make(b, "RAHUL", "old copy")
            os.utime(old, (1000, 1000))
            make(a, "FANAIR", "VERDICT\n  nothing on this PC looks like a breach\n")
            recs = PR.find([a, b])
            self.assertEqual(sorted(r["pc"] for r in recs), ["FANAIR", "RAHUL"])
            rahul = [r for r in recs if r["pc"] == "RAHUL"][0]
            self.assertTrue(rahul["path"].startswith(a))      # the newer copy wins

    def test_only_report_files_count(self):
        with tempfile.TemporaryDirectory() as d:
            make(d, "A", "x")
            open(os.path.join(d, "notes.txt"), "w").close()
            open(os.path.join(d, "report-.txt"), "w").close()
            self.assertEqual([r["pc"] for r in PR.find([d])], ["A"])

    def test_a_missing_folder_is_not_an_error(self):
        self.assertEqual(PR.find(["/no/such/place"]), [])

    def test_silence_is_visible(self):
        self.assertTrue(PR.stale({"when": time.time() - 10 * 86400}))
        self.assertFalse(PR.stale({"when": time.time() - 3600}))
        s = PR.summary([{"pc": "OLDPC", "when": time.time() - 20 * 86400}])
        self.assertIn("silent", s)
        self.assertIn("OLDPC", s)


class Reading(unittest.TestCase):
    def test_the_verdict_line_is_lifted_out(self):
        self.assertEqual(PR.verdict_of("VERDICT\n  nothing on this PC looks like a breach\n"), "clean")
        self.assertIn("MALICIOUS", PR.verdict_of("VERDICT\n  2 program(s) look MALICIOUS on this PC\n"))
        self.assertIn("worth a look", PR.verdict_of("VERDICT\n  nothing malicious; 1 worth a look\n"))
        self.assertIn("no verdict", PR.verdict_of("rubbish"))

    def test_reading_is_case_insensitive_and_safe(self):
        with tempfile.TemporaryDirectory() as d:
            make(d, "RAHUL", "hello")
            self.assertEqual(PR.read([d], "rahul"), "hello")
            self.assertEqual(PR.read([d], "nosuch"), "")
            self.assertEqual(PR.read([d], "../../etc/passwd"), "")

    def test_age_reads_in_plain_words(self):
        now = time.time()
        self.assertIn("min ago", PR.age_text(now - 600, now))
        self.assertIn("hours ago", PR.age_text(now - 7200, now))
        self.assertIn("days ago", PR.age_text(now - 5 * 86400, now))


class ItArrivesLikeEverythingElse(unittest.TestCase):
    def test_the_receiver_accepts_a_report(self):
        self.assertTrue(AD.valid_name("report-RAHUL.txt"))
        self.assertFalse(AD.valid_name("report-RAHUL.ps1"))
        self.assertFalse(AD.valid_name("report-../x.txt"))

    def test_the_agent_writes_and_uploads_it(self):
        with open(AGENT, encoding="utf-8", errors="replace") as f:
            s = f.read()
        self.assertIn("function Write-SelfReport", s)
        self.assertIn('("report-" + $pc + ".txt")', s)
        self.assertIn("(report|NetworkDoctor)-.+\\.txt", s)   # included in the upload scan
        self.assertIn("Write-SelfReport    # and leave a full report", s)
        self.assertIn("(Pc-Is-Idle)) { Write-SelfReport }", s)  # regularly, while nobody is working

    def test_the_report_cannot_grow_for_ever(self):
        with open(AGENT, encoding="utf-8", errors="replace") as f:
            s = f.read()
        fn = s[s.index("function Write-SelfReport"):s.index("function Scan-FileSystem")]
        self.assertIn("400000", fn)
        self.assertIn("Substring(0, 400000)", fn)

    def test_the_scan_feeds_the_report_rather_than_being_copied(self):
        with open(AGENT, encoding="utf-8", errors="replace") as f:
            s = f.read()
        self.assertIn("return $found", s)
        self.assertIn("$found = @(Scan-Rogue)", s)


class PhoneCanFetchIt(unittest.TestCase):
    def test_the_endpoint_exists_and_is_read_only(self):
        d = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(d, "nd_share.py"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn('path == "/api/pc-report" and method == "GET"', s)
        self.assertIn('command_fn("pc_full_report"', s)

    def test_the_app_serves_it_without_a_name_clash(self):
        d = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(d, "NetworkDoctor.py"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn('if name == "pc_full_report":', s)
        self.assertIn('elif k == "pc_report":', s)      # the older, different queue message still there
        # the pc_full_report branch must be REACHABLE (10 Dec: it was wrongly nested inside the setup_cmd branch,
        # so the phone could never download a PC report). It must come before setup_cmd, not inside it.
        self.assertLess(s.index('if name == "pc_full_report":'), s.index('if name == "setup_cmd":'))


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (Finding, Reading, ItArrivesLikeEverythingElse, PhoneCanFetchIt):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()


class PhonePushActuallyFires(unittest.TestCase):
    """Rakesh, 1 Dec: the phone never notified, it only showed alerts when he opened the app. Cause: the
    ntfy push topic was created only on a phone 'push_setup' action that never fired, so push_topic was
    empty and every push silently no-opped; and push was limited to router-approval alerts."""

    def test_push_send_noops_without_a_topic(self):
        import nd_push
        self.assertFalse(nd_push.send("", "t", "m"))

    def test_push_send_posts_when_a_topic_exists(self):
        import nd_push
        calls = {}
        class R:
            status = 200
            def close(self): pass
        def fake(req, timeout=8):
            calls["url"] = req.full_url
            return R()
        self.assertTrue(nd_push.send("mytopic", "title", "body", opener=fake))
        self.assertIn("mytopic", calls["url"])

    def test_topic_is_auto_created_on_snapshot(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        block = src.split("if not st.get(\"push_topic\")", 1)[1][:600]
        self.assertIn("PUSH.new_topic()", block)

    def test_serious_alerts_push_not_only_router_approvals(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn('("critical", "warning")', src)
        self.assertIn("_pushed_alert_id", src)


class ContainmentNotifiesWithButtons(unittest.TestCase):
    """Safe-by-default (autopsy fix, 2 Dec): auto-protect is OFF until IT explicitly ARMS it, so an agent can
    never block/quarantine a PC on its own. It still NOTIFIES on a breach so Rakesh learns of it and can arm
    protection or quarantine from the app."""

    def test_auto_protect_is_off_by_default_in_the_agent(self):
        import os
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                   encoding="utf-8").read()
        ns = ps1.split("function NetShield-Wanted", 1)[1].split("\nfunction ", 1)[0]
        # ARMED only when a netshield.on stamp exists (created by an explicit arm want), not on by default
        self.assertIn('netshield.on', ns)
        self.assertIn('$armed = Test-Path', ns)
        self.assertIn("return ($armed -and -not $legacyOff)", ns)

    def test_breach_still_notifies_when_not_armed(self):
        import os
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                   encoding="utf-8").read()
        cont = ps1.split("function Contain-IfBreached", 1)[1].split("\nfunction ", 1)[0]
        # when not armed it raises a critical 'breach' health row and does NOT run the netsh block
        self.assertIn('Health-Row "breach" "critical"', cont)
        self.assertIn("if (-not $armed)", cont)

    def test_contained_pcs_reads_the_latest_state(self):
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        now = time.time()
        t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 60))
        with open(os.path.join(d, "health-BRIJESH-202612.csv"), "w", encoding="utf-8") as f:
            f.write("time,pc,kind,severity,item,detail\n")
            f.write('%s,BRIJESH,contained,critical,Auto-containment,QUARANTINED calling out to 1.2.3.4\n' % t)
        got = EP.contained_pcs(d, now=now)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["pc"], "BRIJESH")
        self.assertEqual(got[0]["state"], "full")

    def test_a_restored_pc_drops_off_the_list(self):
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        now = time.time()
        older = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 300))
        newer = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 60))
        with open(os.path.join(d, "health-X-202612.csv"), "w", encoding="utf-8") as f:
            f.write("time,pc,kind,severity,item,detail\n")
            f.write('%s,X,contained,critical,Auto-containment,q\n' % older)
            f.write('%s,X,contained,ok,Auto-containment,restored\n' % newer)
        self.assertEqual(EP.contained_pcs(d, now=now), [])

    def test_the_phone_actions_exist_in_the_app(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        for act in ('"uncontain"', '"contain_limited"', '"netshield_off"', '"netshield_on"'):
            self.assertIn(act, src)

    def test_snapshot_carries_the_three_buttons(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        blk = src.split('snap["contained"]', 1)[0][-900:]
        self.assertIn('"action": "uncontain"', blk)
        self.assertIn('"action": "contain_limited"', blk)
        self.assertIn('"action": "netshield_off"', blk)


class LivePcsMenu(unittest.TestCase):
    """Rakesh, 2 Dec: one menu showing every agent PC's live data separately."""

    def _folder(self):
        import tempfile, os, time
        d = tempfile.mkdtemp()
        now = time.time()
        import json
        json.dump({"hostname": "GOVIND", "agent": "2.3.6", "os": "Windows 10",
                   "adapters": [{"ip": "192.168.0.44"}], "cpu_pct": 12, "ram_free_pct": 60, "disk_free_pct": 55},
                  open(os.path.join(d, "pc-GOVIND.json"), "w"))
        json.dump({"hostname": "BRIJESH", "agent": "2.3.6", "adapters": [{"ip": "192.168.0.51"}]},
                  open(os.path.join(d, "pc-BRIJESH.json"), "w"))
        t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 120))
        with open(os.path.join(d, "health-BRIJESH-202612.csv"), "w") as f:
            f.write("time,pc,kind,severity,item,detail\n")
            f.write("%s,BRIJESH,contained,critical,Auto-containment,QUARANTINED calling 1.2.3.4\n" % t)
            f.write("%s,BRIJESH,rogue_program,warning,uTorrent,auto-start\n" % t)
        return d, now

    def test_one_row_per_pc_with_live_fields(self):
        import nd_endpoint as EP
        d, now = self._folder()
        rows = EP.live_pcs(d, now=now)
        self.assertEqual({r["pc"] for r in rows}, {"GOVIND", "BRIJESH"})
        g = next(r for r in rows if r["pc"] == "GOVIND")
        self.assertEqual(g["agent"], "2.3.6")
        self.assertEqual(g["cpu"], 12)

    def test_contained_pc_sorts_first_and_is_flagged(self):
        import nd_endpoint as EP
        d, now = self._folder()
        rows = EP.live_pcs(d, now=now)
        self.assertEqual(rows[0]["pc"], "BRIJESH")          # worst first
        self.assertEqual(rows[0]["contained"], "full")
        self.assertTrue(rows[0]["findings"])                 # carries its findings

    def test_the_menu_section_exists(self):
        # 9 Dec: the standalone "Live PCs" menu was merged into the Computers section (it duplicated it). The
        # Live PCs PAGE still exists and is reachable - now as the first page under Computers.
        import os
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        src = open(os.path.join(here, "nd_tabs.py"), encoding="utf-8").read()
        self.assertIn('("livepcs", "All computers")', src)   # merged into one page under Computers (10 Dec)
        self.assertIn('"computers_s", "Computers"', src)     # under the single Computers section
        self.assertNotIn('("livepcs_s"', src)                # and no longer a duplicate top-level menu

    def test_the_app_builds_the_page(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("def _tab_livepcs", src)
        self.assertIn("self._tab_livepcs()", src)       # it is actually constructed
        self.assertIn("EP.live_pcs(", src)


class LivePcsReadsTheRealReportsFolder(unittest.TestCase):
    """Rakesh, 2 Dec: Live PCs showed 0 even with 20+ agents reporting. Cause: the page passed the raw
    (empty) endpoint_dir to live_pcs instead of reports_dir(), so it read the wrong/empty folder while the
    agent drops land in Downloads\\NetworkDoctor."""

    def test_live_pcs_page_uses_reports_dir(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("EP.live_pcs(EP.reports_dir(", src)
        self.assertNotIn('EP.live_pcs(self._settings().get("endpoint_dir") or "")', src)

    def test_contained_snapshot_uses_reports_dir(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("EP.contained_pcs(EP.reports_dir(", src)

    def test_live_pcs_finds_pcs_in_that_folder(self):
        import nd_endpoint as EP, tempfile, os, json
        d = tempfile.mkdtemp()
        json.dump({"hostname": "SUMIT", "agent": "2.3.6"}, open(os.path.join(d, "pc-SUMIT.json"), "w"))
        rows = EP.live_pcs(d)
        self.assertEqual([r["pc"] for r in rows], ["SUMIT"])


class LiveMetricsAndFreshness(unittest.TestCase):
    """Rakesh, 2 Dec: CPU/RAM/disk were all blank, every PC showed Warning, and agents stayed on old versions.
    The agent writes hw.cpu_load / hw.mem_used_pct / hw.disk_free_gb, not top-level cpu_pct; live_pcs must read
    the real keys, cap routine housekeeping to 'note', and flag staleness + un-updatable agents."""

    def _mk(self, d, name, body, age=0):
        import os, json, time
        p = os.path.join(d, "pc-%s.json" % name)
        json.dump(body, open(p, "w"))
        if age:
            os.utime(p, (time.time() - age, time.time() - age))

    def test_metrics_come_from_hw_keys(self):
        import nd_endpoint as EP, tempfile
        d = tempfile.mkdtemp()
        self._mk(d, "A", {"hostname": "A", "agent": "2.3.6",
                          "hw": {"cpu_load": 12, "mem_used_pct": 63, "disk_gb": 400, "disk_free_gb": 160}})
        r = EP.live_pcs(d)[0]
        self.assertEqual(r["cpu"], 12)
        self.assertEqual(r["ram"], 37)   # 100 - 63 used
        self.assertEqual(r["disk"], 40)  # 160/400

    def test_inventory_columns_eth_diskstatus_and_alert_counts(self):
        # 12 Dec (Rakesh: full system details in one view - ethernet, disk status, total/critical alerts per PC).
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        self._mk(d, "INV", {"hostname": "INV", "agent": "2.9.3",
                            "hw": {"ram_gb": 16, "disk_gb": 500, "disk_free_gb": 120,
                                   "disks": [{"verdict": "Watch"}]},
                            "adapters": [{"name": "Ethernet", "status": "Up", "wifi": False, "speed": "1 Gbps"}]})
        mon = time.strftime("%Y-%m", time.localtime())
        with open(os.path.join(d, "health-INV-%s.csv" % mon), "w", encoding="utf-8") as fh:
            fh.write("time,pc,kind,severity,item,detail\n")
            fh.write("%s,INV,disk_smart,critical,Disk,SSD life used 80%%\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        r = {x["pc"]: x for x in EP.live_pcs(d)}["INV"]
        self.assertIn("Up", r["eth"])
        self.assertEqual(r["disk_status"], "Watch")
        self.assertEqual(r["ram_gb"], 16)
        self.assertEqual(r["nalerts"], 1)
        self.assertEqual(r["ncrit"], 1)

    def test_housekeeping_does_not_make_a_pc_warning(self):
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        self._mk(d, "B", {"hostname": "B", "agent": "2.3.6", "hw": {}})
        mon = time.strftime("%Y-%m", time.localtime())
        with open(os.path.join(d, "health-B-%s.csv" % mon), "w", encoding="utf-8") as fh:
            fh.write("time,pc,kind,severity,item,detail\n")
            fh.write("%s,B,reboot,warning,Windows,restart waiting\n"
                     % time.strftime("%Y-%m-%d %H:%M:%S"))
        r = {x["pc"]: x for x in EP.live_pcs(d)}["B"]
        self.assertEqual(r["worst"], "note")   # not 'warning'

    def test_real_problem_still_flags(self):
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        self._mk(d, "C", {"hostname": "C", "agent": "2.3.6", "hw": {}})
        mon = time.strftime("%Y-%m", time.localtime())
        with open(os.path.join(d, "health-C-%s.csv" % mon), "w", encoding="utf-8") as fh:
            fh.write("time,pc,kind,severity,item,detail\n")
            fh.write("%s,C,disk_health,critical,Disk,failing\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        r = {x["pc"]: x for x in EP.live_pcs(d)}["C"]
        self.assertEqual(r["worst"], "critical")

    def test_environmental_phone_home_does_not_keep_a_pc_red(self):
        # 12 Dec (Rakesh: "need attention" should count only real issues). A beacon finding the app judges a
        # likely-false environmental phone-home must NOT keep the PC flagged warning/critical in the fleet count.
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        self._mk(d, "E", {"hostname": "E", "agent": "2.9.1", "hw": {}})
        mon = time.strftime("%Y-%m", time.localtime())
        with open(os.path.join(d, "health-E-%s.csv" % mon), "w", encoding="utf-8") as fh:
            fh.write("time,pc,kind,severity,item,detail\n")
            fh.write("%s,E,beacon,warning,27.123.42.204,Steady phone-home to 27.123.42.204\n"
                     % time.strftime("%Y-%m-%d %H:%M:%S"))
        r = {x["pc"]: x for x in EP.live_pcs(d)}["E"]
        self.assertIn(r["worst"], ("ok", "note"))     # not warning/critical - it's environmental noise

    def test_a_disk_fault_is_never_downgraded(self):
        # the security-note downgrade must NOT touch a real hardware fault
        import nd_endpoint as EP, tempfile, os, time
        d = tempfile.mkdtemp()
        self._mk(d, "F", {"hostname": "F", "agent": "2.9.1", "hw": {}})
        mon = time.strftime("%Y-%m", time.localtime())
        with open(os.path.join(d, "health-F-%s.csv" % mon), "w", encoding="utf-8") as fh:
            fh.write("time,pc,kind,severity,item,detail\n")
            fh.write("%s,F,disk_smart,critical,Disk,SSD life used 90%%\n" % time.strftime("%Y-%m-%d %H:%M:%S"))
        r = {x["pc"]: x for x in EP.live_pcs(d)}["F"]
        self.assertEqual(r["worst"], "critical")

    def test_freshness_label_and_stale_flag(self):
        import nd_endpoint as EP, tempfile
        d = tempfile.mkdtemp()
        self._mk(d, "D", {"hostname": "D", "agent": "2.3.6", "hw": {}})
        self._mk(d, "E", {"hostname": "E", "agent": "2.3.6", "hw": {}}, age=9000)
        rows = {x["pc"]: x for x in EP.live_pcs(d)}
        self.assertEqual(rows["D"]["fresh"], "live")
        self.assertFalse(rows["D"]["stale"])
        self.assertTrue(rows["E"]["stale"])
        self.assertTrue(rows["E"]["fresh"].startswith("STALE"))

    def test_old_agent_flagged_and_targeted_for_repush(self):
        import nd_endpoint as EP, tempfile
        d = tempfile.mkdtemp()
        self._mk(d, "OLD", {"hostname": "OLD", "agent": "2.2.0", "adapters": [{"ip": "192.168.0.50"}], "hw": {}})
        self._mk(d, "NEW", {"hostname": "NEW", "agent": "2.3.6", "adapters": [{"ip": "192.168.0.90"}], "hw": {}})
        rows = {x["pc"]: x for x in EP.live_pcs(d)}
        self.assertTrue(rows["OLD"]["agent_old"])
        self.assertFalse(rows["NEW"]["agent_old"])
        # old agent must be queued for re-push, and NOT counted as covered by a self-updating agent
        self.assertEqual(EP.stale_agent_ips(d), {"192.168.0.50"})
        self.assertEqual(EP.recent_agent_ips(d, min_version=EP.SELF_UPDATE_FLOOR), {"192.168.0.90"})


class FixResultShown(unittest.TestCase):
    """Rakesh, 10 Dec: clicking Fix on an already-solved issue should open the fix RESULT, not another alert."""

    def test_troubleshoot_shows_fix_result_when_already_fixed(self):
        import os
        d = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        s = open(os.path.join(d, "nd_tabs.py"), encoding="utf-8").read()
        self.assertIn("def _show_fix_result", s)
        tb = s[s.index("def troubleshoot"):s.index("def _show_fix_result")]
        self.assertIn("already_fixed", tb)
        self.assertIn("_show_fix_result(x)", tb)
        res = s[s.index("def _show_fix_result"):]
        self.assertIn("fixed_by", res)            # shows what the fixer actually did
        self.assertIn("What the fixer did", res)


class BreachAlertAndQuarantine(unittest.TestCase):
    """Rakesh, 10 Dec: alert me immediately on a breach, and auto-quarantine the PC in time."""

    def setUp(self):
        self.src = open("NetworkDoctor.py", encoding="utf-8").read()

    def test_breach_fires_an_immediate_phone_push(self):
        self.assertIn("def _push_breach_alerts", self.src)
        self.assertIn("_push_breach_alerts(found)", self.src)      # called from the health-alert handler
        blk = self.src[self.src.index("def _push_breach_alerts"):self.src.index("def _passkey_check")]
        self.assertIn("PUSH.send", blk)
        self.assertIn('priority="urgent"', blk)                   # high-priority so the phone sounds
        self.assertIn("_breach_pushed", blk)                      # de-duped so one breach buzzes once

    def test_health_check_runs_often_enough_to_catch_a_breach(self):
        # must be minutes, not the old 30 min, or a breach sits unseen too long
        self.assertIn("_pch_t\", 0) > 120", self.src)

    def test_office_wide_auto_quarantine_toggle(self):
        self.assertIn("def _toggle_auto_quarantine", self.src)
        self.assertIn("auto_quarantine_all", self.src)
        blk = self.src[self.src.index("def _toggle_auto_quarantine"):self.src.index("def _backup_all")]
        self.assertIn('queue_agent_want(pc, "netshield-arm")', blk)   # arms every PC
        # new PCs that join get armed too
        self.assertIn('self.queue_agent_want(pc, "netshield-arm")', self.src[self.src.index("_armed_pcs"):])


class UpdateAllAgentsButton(unittest.TestCase):
    """Rakesh, 2 Dec: 'update all agent at once'. A one-click Live PCs button must push the newest agent to
    every online Windows PC over the admin share, independent of the auto-deploy opt-in."""

    def test_handler_exists_and_uses_deploy_all(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("def _livepcs_update_all(self, _from_fix_all=False):", src)
        # it must target online Windows PCs and push via the shared deploy_all path
        start = src.index("def _livepcs_update_all(self, _from_fix_all=False):")
        body = src[start:src.index("def _tab_rca")]
        self.assertIn("DP.windows_targets(", body)
        self.assertIn("DP.deploy_all(", body)
        # it must act NOW on every PC: tell self-updating PCs to update now, push to the old ones
        self.assertIn("SELF_UPDATE_FLOOR", body)
        self.assertIn('queue_agent_want(', body)
        self.assertIn('"update-now"', body)

    def test_button_is_on_the_live_pcs_tab(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("Update all agents now", src)
        self.assertIn("command=self._livepcs_update_all", src)

    def test_double_click_opens_a_full_pc_window(self):
        # Rakesh, 10 Dec: double-click a PC -> a window with full details, each issue's single fix, and fix-all.
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn('"<Double-1>", self._livepcs_open_window', src)
        self.assertIn("def _livepcs_open_window", src)
        self.assertIn("def _livepcs_fill_window", src)
        win = src[src.index("def _livepcs_fill_window"):src.index("def _livepcs_quarantine")]
        self.assertIn("Fix this now", win)                 # per-issue single fix button
        self.assertIn("Fix EVERYTHING on this PC", win)    # all at once
        self.assertIn("_ISSUE_FIX", src)                   # maps each issue kind to its fix command
        # breach/security options must be present
        self.assertIn("Quarantine this PC now", win)
        self.assertIn("Arm auto-protect", win)
        self.assertIn("Clean security threats now", win)
        # a failing disk gets real actions, and the window can go full screen
        self.assertIn("Repair disk at next restart", win)
        self.assertIn("Rescue data off it now", win)
        self.assertIn("_DISK_KINDS", src)
        self.assertIn("Full screen (F11)", src)
        self.assertIn("def _livepcs_breach_conns", src)   # breach evidence from conn-*.csv, not 30-min usage

    def test_breach_findings_carry_kind_and_fix(self):
        # the per-issue fix button needs the finding's kind; a breach/rogue must carry it (was missing -> no button)
        import nd_endpoint as EP, json, time, tempfile, os
        d = tempfile.mkdtemp(); now = time.time()
        t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - 600))
        open(os.path.join(d, "pc-X.json"), "w").write(json.dumps({"hostname": "X", "ip": "192.168.0.9", "agent": "2.6.2"}))
        open(os.path.join(d, "health-X-202612.csv"), "w").write(
            "time,pc,kind,severity,item,detail\n" + t + ",X,rogue_program,critical,find.exe,beaconing\n")
        r = {x["pc"]: x for x in EP.live_pcs(d, now=now)}["X"]
        f = r["findings"][0]
        self.assertEqual(f["kind"], "rogue_program")       # kind present -> window shows a fix button
        self.assertTrue(f["fix"])                           # and the fix text


class PhoneLivePcsAndUpdateAction(unittest.TestCase):
    """Rakesh, 2 Dec: 'update the phone app also for the same'. The phone snapshot must carry livepcs rows and
    an old-agent count, and an admin-gated update_all_agents action must exist."""

    def test_snapshot_builds_livepcs_block(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn('snap["livepcs"]', src)
        self.assertIn('snap["livepcs_old"]', src)
        self.assertIn('snap["can_update_agents"]', src)
        # it must use the fixed reader over the real folders
        start = src.index('snap["contained"] = contained')
        block = src[start:start + 1400]
        self.assertIn("EP.live_pcs(", block)
        self.assertIn("EP.default_dirs(", block)

    def test_update_all_agents_action_present(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn('if name == "update_all_agents":', src)
        start = src.index('if name == "update_all_agents":')
        block = src[start:start + 1600]
        self.assertIn("DP.admin_creds(", block)
        self.assertIn("DP.deploy_all(", block)

    def test_update_all_agents_is_admin_only(self):
        import nd_auth
        self.assertEqual(nd_auth.NEEDS.get("update_all_agents"), "admin")


class UpdateAllFeedbackIsRobust(unittest.TestCase):
    """Rakesh, 2 Dec: clicked Update all agents, ~1 of 24 updated, but NO popup appeared. Cause: the queue
    pump ran the result callback with no try/except, so if building the popup raised, the popup never showed
    and the poll loop could stop. The pump must guard each callback, and the result must group failures."""

    def test_poll_guards_call_callbacks(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index('if k == "call":')
        block = src[i:i + 400]
        self.assertIn("try:", block)
        self.assertIn("msg[1]()", block)
        self.assertIn("must never kill the poll loop", block)

    def test_update_all_result_names_the_failing_pcs(self):
        # 12 Dec (Rakesh: "wrong password error but it doesn't say which PC"). The unreachable PCs must be grouped
        # by reason AND named, so IT knows exactly which PC to fix.
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _livepcs_update_all")
        block = src[i:src.index("def _tab_rca")]
        self.assertIn("by_reason", block)                       # groups by reason
        self.assertIn('f.get("name") or f.get("ip")', block)    # and names each PC (ip fallback)
        self.assertIn("one-file setup", block)                  # tells the user the real fallback
        self.assertNotIn('f["ip"]', block)                      # no KeyError-prone access


class FixEverythingButton(unittest.TestCase):
    """Rakesh, 2 Dec: one button in Live PCs that fixes all issues AND updates the agent."""

    def test_button_and_handler_exist(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("Fix everything + update agents", src)
        self.assertIn("def _livepcs_fix_everything", src)

    def test_fix_everything_queues_all_and_pushes(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _livepcs_fix_everything")
        block = src[i:src.index("def _livepcs_update_all")]
        self.assertIn('queue_agent_want("ALL", "fix-all"', block)  # 2.4.0: comprehensive fix, not just fix-now
        self.assertIn("_livepcs_update_all(_from_fix_all=True)", block)



class AllWantReachesEveryPc(unittest.TestCase):
    """A 'fix-now' job queued under ALL must be served to every PC that asks (the Fix-everything path)."""

    def test_all_bucket_served_to_any_pc(self):
        try:
            from NetworkDoctor import App
        except ModuleNotFoundError as e:
            # headless CI without tkinter can't import the GUI module; the real build (and GitHub Actions) can.
            self.skipTest("GUI module unavailable in this environment: %s" % e)

        class Fake:
            def _agent_want_jobs(self):
                return self.j

        m = App._agent_want_token
        f = Fake()
        f.j = {"ALL": {"fix-now": "100"}}
        self.assertEqual(m(f, "PLANT-HEAD", "fix-now"), "100")
        self.assertEqual(m(f, "ANY-OTHER", "fix-now"), "100")
        f.j = {"ALL": {"fix-now": "100"}, "HR": {"fix-now": "200"}}
        self.assertEqual(m(f, "HR", "fix-now"), "200")       # newer per-PC overrides
        self.assertIsNone(m(f, "X", "netshield"))


class NoObsoleteSharedFolderNag(unittest.TestCase):
    """Rakesh, 2 Dec: the 'No shared folder is set (endpoint_dir)... Continue anyway?' popup fired on every
    deploy, nagging about a non-problem (blank endpoint_dir is normal now - reports go to Downloads\\NetworkDoctor
    and over the LAN). It must not come back."""

    def test_the_nag_is_gone(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertNotIn("No shared folder is set", src)
        self.assertNotIn("built-in default share", src)

    def test_deploy_does_not_block_on_blank_endpoint_dir(self):
        # the install/update deploy path must not gate on a non-empty endpoint_dir
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertNotIn('if not central and not messagebox.askyesno', src)


class EndpointDirInterconnectedFixes(unittest.TestCase):
    """Rakesh, 2 Dec: fix the WHOLE cluster around a blank endpoint_dir, not just the one popup - the dead
    LeakLog fallback, the 'set the share first' blockers, and agent-removal needing a share."""

    def test_no_dead_leaklog_fallback_anywhere(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertNotIn(r'endpoint_dir") or r"\\RAKESH-IT\LeakLog"', src)

    def test_recorder_root_defaults_to_reports_dir(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _rec_root")
        block = src[i:i + 500]
        self.assertIn("EP.reports_dir", block)   # blank endpoint_dir no longer yields an empty root

    def test_agent_removal_uses_lan_want(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _allow_agent_removal")
        block = src[i:i + 2200]
        self.assertIn('queue_agent_want(who, "uninstall"', block)
        self.assertNotIn('Set the IT shared folder first', block)  # no longer blocks on blank share

    def test_agent_honours_uninstall_want(self):
        import os
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                   encoding="utf-8").read()
        ua = ps1.split("function Uninstall-Allowed", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn('if (Want "uninstall") { return $true }', ua)


class StandalonePcBootstrapOverLan(unittest.TestCase):
    """Rakesh, 2 Dec: PCs are individual (no domain/workgroup/share), and the C$ push fails 'request not
    supported'. A fresh PC must be able to pull the 1-file agent setup from the app over the LAN WITHOUT being
    paired first, so it can bootstrap itself with one double-click."""

    def test_setup_cmd_served_before_the_pairing_gate(self):
        src = open("nd_share.py", encoding="utf-8").read()
        # the LAN-only setup-cmd handler must appear BEFORE the 'not paired' 401 gate
        i_setup = src.index('/api/setup-cmd" and method == "GET" and _lan_only')
        i_gate = src.index('return self._send(h, 401, {"error": "not paired"})')
        self.assertLess(i_setup, i_gate, "setup-cmd must be reachable before the pairing gate")

    def test_setup_cmd_is_lan_only(self):
        src = open("nd_share.py", encoding="utf-8").read()
        i = src.index('/api/setup-cmd" and method == "GET" and _lan_only')
        self.assertIn("_lan_only(client)", src[i:i + 120])


class FixEverythingTellsTheTruthOnOldAgents(unittest.TestCase):
    """Rakesh, 3 Dec: 'I clicked fix many times but nothing fixed'. On a fleet of 2.3.0 agents the button can't
    do anything (no want-reading, no HTTP self-update, dead admin share). It must say so, not silently no-op."""

    def test_button_counts_old_vs_current_and_sets_up_self_install(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _livepcs_fix_everything")
        block = src[i:src.index("def _mac_for_pc")]
        self.assertIn("agent_old", block)                     # it distinguishes old agents
        # old PCs are now set up to install the current agent by themselves - no command to run on them
        self.assertIn("install the current agent", block)
        self.assertIn("nothing to run on them", block)


class UpdateAllPermanentFix(unittest.TestCase):
    """10 Dec (Rakesh: 'fix this permanently' - the 'request not supported / 16 PCs' wall). _livepcs_update_all
    must (a) send unknown-version PCs over the LAN, not force the admin-share push, and (b) remember dead shares
    so they are never retried over C$ again."""
    def test_unknown_version_and_dead_share_pcs_use_lan_not_admin_share(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _livepcs_update_all")
        b = src[i:src.index("def _tab_rca")]
        # unknown version (cur is None) must be queued over the LAN, not pushed over the share
        self.assertIn("cur is None or cur >= EP.SELF_UPDATE_FLOOR", b)
        # known-dead shares are consulted and newly-dead ones are recorded + persisted
        self.assertIn("deploy_dead_share_ips", b)
        self.assertIn("self._save_settings()", b)
        # error-67 / network-name failures count as a dead share (they must stop being retried)
        self.assertIn("error 67", b)
        self.assertIn("network name cannot be found", b)
        # a dead-share refusal is reframed as the normal LAN path, not surfaced as an alarming failure
        self.assertIn("updating themselves over the LAN", b)
        # 12 Dec (Rakesh: MAYANK on 2.7.3, blank password, got a "wrong password" push error). A PC already on a
        # self-updating agent must ALWAYS go over the LAN - never the admin push - even when it is stale/off, so it
        # is never pushed to (and never shows a password error). The old `and not (is_stale ...)` exception is gone.
        self.assertNotIn("not (is_stale and t.get", b)
        self.assertIn("if cur is None or cur >= EP.SELF_UPDATE_FLOOR:", b)

    def test_blank_password_is_explained_not_called_wrong(self):
        # 1326 / logon failure is also what a BLANK-password account returns; the hint must say so, not just "wrong".
        import nd_deploy as D
        hint = D._net_hint("System error 1326 has occurred. Logon failure: unknown user name or bad password.")
        self.assertIn("blank password", hint)

    def test_stale_pc_is_woken_on_update(self):
        # 12 Dec (Rakesh: a PC on but asleep). Updating the fleet sends a Wake-on-LAN packet to a STALE PC on a
        # self-updating agent, so it wakes and self-updates with no one walking to it.
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("def _wake_pc", src)
        self.assertIn("def _mac_for_pc", src)
        b = src[src.index("def _livepcs_update_all"):src.index("def _tab_rca")]
        self.assertIn("if is_stale:", b)
        self.assertIn("self._wake_pc(", b)
        self.assertIn("NT.wake_on_lan(", src)


class RenameDetection(unittest.TestCase):
    """A reset+renamed PC should auto-retire its OLD name, but a PC that is only switched OFF must stay
    (Rakesh, 12 Dec: differentiate a renamed PC from one that is merely off, so the wrong PC is not removed)."""

    def _write(self, d, name, mid, age_s, now):
        import json
        p = os.path.join(d, "pc-%s.json" % name)
        json.dump({"hostname": name, "agent": "2.9.9", "machine_id": mid,
                   "adapters": [{"ip": "192.168.0.70"}]}, open(p, "w"))
        t = now - age_s
        os.utime(p, (t, t))

    def test_renamed_pc_old_name_is_flagged_retired(self):
        import nd_endpoint as EP
        d = tempfile.mkdtemp()
        now = time.time()
        # same machine_id: OLD name stale (26h), NEW name live (30s)
        self._write(d, "RAHUL-ACCOUNTS", "guid-AAAA", age_s=26 * 3600, now=now)
        self._write(d, "ACCOUNTS-PC", "guid-AAAA", age_s=30, now=now)
        rows = {r["pc"]: r for r in EP.live_pcs(d, now=now)}
        self.assertTrue(rows["RAHUL-ACCOUNTS"].get("renamed_away"))      # old name retired
        self.assertEqual(rows["RAHUL-ACCOUNTS"].get("renamed_to"), "ACCOUNTS-PC")
        self.assertFalse(rows["ACCOUNTS-PC"].get("renamed_away"))        # new name stays

    def test_pc_that_is_only_off_is_not_retired(self):
        import nd_endpoint as EP
        d = tempfile.mkdtemp()
        now = time.time()
        # a different machine_id, stale because it is switched off - must NOT be flagged
        self._write(d, "MAYANK", "guid-BBBB", age_s=26 * 3600, now=now)
        self._write(d, "GOVIND", "guid-CCCC", age_s=30, now=now)
        rows = {r["pc"]: r for r in EP.live_pcs(d, now=now)}
        self.assertFalse(rows["MAYANK"].get("renamed_away"))
        self.assertFalse(rows["GOVIND"].get("renamed_away"))

    def test_blank_machine_id_never_groups(self):
        import nd_endpoint as EP
        d = tempfile.mkdtemp()
        now = time.time()
        # two PCs with NO machine_id (old agents) must never be treated as the same machine
        self._write(d, "PC-OLD", "", age_s=26 * 3600, now=now)
        self._write(d, "PC-NEW", "", age_s=30, now=now)
        rows = {r["pc"]: r for r in EP.live_pcs(d, now=now)}
        self.assertFalse(rows["PC-OLD"].get("renamed_away"))
        self.assertFalse(rows["PC-NEW"].get("renamed_away"))

    def test_agent_reports_machine_id(self):
        agent = open(os.path.join(os.path.dirname(__file__), "..", "..", "endpoint",
                                  "networkdoctor-agent.ps1"), encoding="utf-8").read()
        self.assertIn("MachineGuid", agent)
        self.assertIn("machine_id=$machineId", agent)


if __name__ == "__main__":
    unittest.main()
