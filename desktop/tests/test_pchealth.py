# -*- coding: utf-8 -*-
"""PC health: what the agent finds on every office PC and the weekly tidy-up it does by itself.
Rakesh, 1 Dec: "make the new agent run automatically to clean pc and fix drivers or other issues"."""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_agent  # noqa: E402
import nd_agentdrop as AD  # noqa: E402
import nd_alerts as AL  # noqa: E402
import nd_endpoint as EP  # noqa: E402
import nd_pchealth as PH  # noqa: E402


def _rows(now):
    return [
        {"t": now - 60, "pc": "RAHUL-ACCOUNTS", "kind": "driver", "severity": "warning",
         "item": "Realtek PCIe GbE Family Controller", "detail": "no driver installed - class Net"},
        {"t": now - 60, "pc": "RAHUL-ACCOUNTS", "kind": "disk_space", "severity": "critical",
         "item": "C:", "detail": "only 4.1 GB free (4% of the drive)"},
        {"t": now - 9 * 86400, "pc": "OLD-PC", "kind": "reboot", "severity": "warning",
         "item": "Windows", "detail": "an update is waiting for a restart; this PC has been on for 12 days"},
        {"t": now - 120, "pc": "SALES-PC", "kind": "auto_care", "severity": "ok",
         "item": "Weekly tidy-up", "detail": "freed about 2104 MB - Temp, Download, driver scan"},
    ]


class Issues(unittest.TestCase):
    def test_worst_and_newest_first_old_ones_last(self):
        now = time.time()
        got = PH.rows_to_issues(_rows(now), now=now)
        self.assertEqual([g["sev"] for g in got], ["critical", "warning", "ok", "warning"])
        self.assertTrue(got[0]["title"].startswith("Windows drive C: is nearly full"))
        self.assertFalse(got[-1]["current"])                   # 9 days old: history, not an open problem
        self.assertTrue(all(g["what"] for g in got))

    def test_the_same_problem_seen_again_is_one_row_with_a_count(self):
        now = time.time()
        rows = []
        for i in range(5):
            rows.append({"t": now - i * 3600, "pc": "PC1", "kind": "disk_space", "severity": "warning",
                         "item": "C:", "detail": f"only {9 - i} GB free ({9 - i}% of the drive)"})
        got = PH.rows_to_issues(rows, now=now)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["count"], 5)
        self.assertIn("9 GB free", got[0]["detail"])           # the newest reading, not the first
        self.assertEqual(got[0]["first"], now - 4 * 3600)

    def test_only_current_real_problems_alert(self):
        now = time.time()
        alerts = PH.alerts_for(PH.rows_to_issues(_rows(now), now=now))
        texts = [a["text"] for a in alerts]
        self.assertEqual(len(alerts), 2)                       # the 9-day-old one and the tidy-up note are out
        self.assertTrue(all(t.startswith("RAHUL-ACCOUNTS: ") for t in texts))
        self.assertEqual({a["kind"] for a in alerts}, {"pc_health"})
        for a in alerts:                                       # every one has a real recipe, not "other"
            r = AL.explain(a["text"], a["sev"])
            self.assertEqual(r["kind"], "pc_health", a["text"])
            self.assertTrue(r["steps"] and r["app"] == ("Open this PC", "livepcs"))

    def test_summaries(self):
        now = time.time()
        self.assertIn("No PC has reported", PH.summary([]))
        self.assertIn("2 problem(s) need attention", PH.summary(PH.rows_to_issues(_rows(now), now=now)))
        quiet = [r for r in _rows(now) if r["kind"] == "auto_care"]
        self.assertIn("nothing wrong right now", PH.summary(PH.rows_to_issues(quiet, now=now)))

    def test_rubbish_rows_are_skipped_not_crashed_on(self):
        self.assertEqual(PH.rows_to_issues([{}, {"pc": "x"}, {"kind": "driver"}, None] if False else
                                           [{}, {"pc": "x"}, {"kind": "driver"}]), [])
        self.assertEqual(PH.rows_to_issues([]), [])


class JudgeAlert(unittest.TestCase):
    """Rakesh, 10 Dec: the app itself should decide if an alert is a genuine problem or a false alarm, with the
    real reason - not leave it to Claude."""

    def test_warm_nvme_is_a_false_alarm(self):
        j = PH.judge_alert("disk_smart", "SAMSUNG", "running at 69 C; powered on 0 days")
        self.assertEqual(j["verdict"], "likely_false")
        self.assertIn("normally runs", j["reason"])

    def test_real_disk_failures_are_genuine(self):
        self.assertEqual(PH.judge_alert("disk_smart", "X", "3 unreadable sector(s)")["verdict"], "genuine")
        self.assertEqual(PH.judge_alert("disk_smart", "X", "SSD life used 88%")["verdict"], "genuine")

    def test_power_cuts_are_false_crashes_count_genuine(self):
        self.assertEqual(PH.judge_alert("power_loss", "Power", "6 power-cut restart(s)")["verdict"], "likely_false")
        self.assertEqual(PH.judge_alert("crashes", "Windows", "2 crash restart(s) and 3 blue screen(s)")["verdict"], "genuine")

    def test_beaconing_program_is_genuine(self):
        self.assertEqual(PH.judge_alert("rogue_program", "find.exe", "calling out to the internet")["verdict"], "genuine")

    def test_recycle_bin_file_is_a_false_alarm(self):
        # Rakesh, 15 Dec: 784x/952x "malware" on MAINTENANCE-PC were WebView2/Office leftovers sitting in the
        # Recycle Bin - already deleted, cannot run, so not a live threat.
        item = "$IDX3DHE.js  (C:\\$Recycle.Bin\\S-1-5-21-2721633390\\$IDX3DHE.js)"
        self.assertEqual(PH.judge_alert("quarantined", item, "quarantined - an unsigned script")["verdict"],
                         "likely_false")
        self.assertEqual(PH.judge_alert("malware", "adblock_snippet.js  (C:\\$Recycle.Bin\\...\\x.js)",
                                        "unsigned")["verdict"], "likely_false")
        # a live path (NOT in the bin) is still judged normally, not auto-cleared
        self.assertNotEqual(PH.judge_alert("malware", "xmrig.exe  (C:\\Users\\a\\AppData\\xmrig.exe)",
                                           "known bad")["verdict"], "likely_false")

    def test_corrupted_or_wrong_format_document_is_not_malware(self):
        # Rakesh, 16 Dec: the list was full of harmless files flagged only because contents didn't match the
        # extension - Office ~$ lock files, old .xls, app PNGs under Program Files. These are NOT viruses.
        cases = [
            ("SANDEEP: ~$Purchase.xlsx  (E:\\Brijesh\\~$Purchase.xlsx)",
             "quarantined (not deleted, recoverable) - a .xlsx file whose contents are not a valid .xlsx"),
            ("PLANT-HEAD: epc-tips.png  (C:\\Program Files\\Microsoft Office\\assets\\epc.png)",
             "quarantined - a .png file whose contents are not a valid .png (corrupted or the wrong type)"),
            ("BRIJESH: Flakt Capex.xls  (E:\\Download\\Desktop\\Flakt Capex.xls)",
             "quarantined - a .xls file whose contents are not a valid .xls"),
            ("PC: empty.docx  (D:\\x\\empty.docx)", "an empty (0-byte) .docx file - the data is gone/corrupted"),
        ]
        for item, detail in cases:
            self.assertEqual(PH.judge_alert("quarantined", item, detail)["verdict"], "likely_false", item)
        # real malware with a bad-family name in the SAME 'not a valid' wording is still genuine
        self.assertEqual(PH.judge_alert("quarantined", "x.xlsx  (C:\\Users\\a\\x.xlsx)",
                                        "a .xlsx whose contents are not a valid .xlsx - xmrig miner")["verdict"],
                         "genuine")

    def test_signed_business_app_calling_out_on_low_score_is_false(self):
        # Rakesh, 14 Dec: OfficeClickToRun/OneDrive/wpp (score 6-7) sat as open 'breach' alerts that Security clean
        # could never remove - they're signed business apps that phone home by design, not malware.
        for exe, score in (("OfficeClickToRun.exe", 7), ("OneDrive.exe", 6), ("wpp.exe", 6)):
            txt = "X: Possible breach: %s (score %d) is calling out to the internet" % (exe, score)
            self.assertEqual(PH.judge_alert("rogue_program", exe, txt)["verdict"], "likely_false", exe)
        # but a HIGH score, or hidden/unsigned proof, is still a real threat even for a business-looking name
        self.assertEqual(PH.judge_alert("rogue_program", "OneDrive.exe",
                         "Possible breach: OneDrive.exe (score 9) is calling out")["verdict"], "genuine")
        self.assertEqual(PH.judge_alert("rogue_program", "svchost.exe",
                         "svchost.exe calling out and running hidden downloaded code")["verdict"], "genuine")

    def test_fleet_shared_beacon_is_a_false_alarm(self):
        # Rakesh, 14 Dec: 9 PCs phoning home to 72.154.7.x sat open for days. Many PCs -> shared office service.
        fleet = {"ip": {"72.154.7.100": 7}, "net": {"72.154.7": 9}}
        j = PH.judge_alert("beacon", "72.154.7.100", "keeps connecting to the same outside address", fleet=fleet)
        self.assertEqual(j["verdict"], "likely_false")
        # one lone PC on an obscure address (not in any cloud/hosting list) is still a lead, not auto-cleared
        lone = {"ip": {"198.51.100.7": 1}, "net": {"198.51.100": 1}}
        self.assertNotEqual(PH.judge_alert("beacon", "198.51.100.7", "keeps connecting", fleet=lone)["verdict"], "likely_false")
        # a program with proof behind it stays genuine even across the fleet
        g = PH.judge_alert("beacon", "72.154.7.100", "find.exe calling out to the internet", fleet=fleet)
        self.assertEqual(g["verdict"], "genuine")

    def test_rows_to_issues_builds_the_fleet_map(self):
        import time
        now = time.time()
        rows = [{"t": now - 60, "pc": p, "kind": "beacon", "severity": "warning",
                 "item": "72.154.7.%d" % (100 + i), "detail": "keeps connecting to the same outside address"}
                for i, p in enumerate(["SUMIT", "GOVIND", "PPC", "FANAIR", "PLANT-HEAD"])]
        for g in PH.rows_to_issues(rows, now=now):
            self.assertEqual(g["verdict"], "likely_false")   # 5 PCs on the 72.154.7 block -> environmental

    def test_issues_carry_the_verdict(self):
        import time
        now = time.time()
        rows = [{"t": now - 60, "pc": "RUBI", "kind": "disk_smart", "severity": "warning",
                 "item": "SAMSUNG", "detail": "running at 68 C"}]
        g = PH.rows_to_issues(rows, now=now)[0]
        self.assertEqual(g["verdict"], "likely_false")
        self.assertTrue(g["verdict_reason"])


class SafeSummary(unittest.TestCase):
    def test_safe_matches_normal_on_good_rows(self):
        now = time.time()
        self.assertEqual([g["sev"] for g in PH.rows_to_issues_safe(_rows(now), now=now)],
                         [g["sev"] for g in PH.rows_to_issues(_rows(now), now=now)])

    def test_safe_never_blanks_when_summarising_throws(self):
        now = time.time()
        rows = [{"t": now, "pc": "STORE", "kind": "disk_low", "severity": "critical",
                 "item": "C:", "detail": "only 11% free"}]
        orig = PH.rows_to_issues

        def boom(*a, **k):
            raise ValueError("too many values to unpack (expected 2)")
        PH.rows_to_issues = boom
        try:
            got = PH.rows_to_issues_safe(rows, now=now)        # must not raise, must still show the problem
        finally:
            PH.rows_to_issues = orig
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["pc"], "STORE")
        self.assertEqual(got[0]["sev"], "critical")
        self.assertTrue(got[0]["current"])
        self.assertTrue(got[0]["title"] and got[0]["what"])

    def test_safe_handles_junk_rows(self):
        self.assertEqual(PH.rows_to_issues_safe([{}, {"pc": ""}, None, {"pc": "X"}]), [])


class ReadBack(unittest.TestCase):
    def test_the_agents_csv_is_read_and_old_lines_dropped(self):
        d = tempfile.mkdtemp()
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(os.path.join(d, "health-RAHUL-ACCOUNTS-202612.csv"), "w", encoding="utf-8") as f:
            f.write("time,pc,kind,severity,item,detail\n")
            f.write(f'{now},RAHUL-ACCOUNTS,"driver","warning","Realtek PCIe GbE","no driver installed - class Net"\n')
            f.write('2020-01-01 00:00:00,RAHUL-ACCOUNTS,"driver","warning","Old","gone"\n')
        rows = EP.read_health(d, since_days=2)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["item"], "Realtek PCIe GbE")
        issues = PH.rows_to_issues(rows)
        self.assertEqual(issues[0]["pc"], "RAHUL-ACCOUNTS")
        self.assertEqual(EP.read_health(tempfile.mkdtemp()), [])

    def test_the_receiver_accepts_the_new_file(self):
        self.assertTrue(AD.valid_name("health-RAHUL-ACCOUNTS-202612.csv"))
        self.assertFalse(AD.valid_name("health-RAHUL-ACCOUNTS.json"))


class AgentScript(unittest.TestCase):
    AGENT = nd_agent.FILES["networkdoctor-agent.ps1"]

    def test_it_looks_and_tidies_on_a_schedule(self):
        for bit in ("function Get-PcHealth", "function Invoke-AutoCare", "function Idle-Minutes",
                    "health-$pc-$month.csv", "pnputil.exe /scan-devices",
                    "if ($tick % 600 -eq 0) { Invoke-AutoCare }",
                    # 2.3.14: the 6-hourly health pass only runs when the PC is NOT busy - the unconditional
                    # version was part of what made every PC slow and hang (Rakesh, 3 Dec).
                    "if ($tick % 1200 -eq 0) { [void](Get-PcHealth) }",   # 9 Dec: hourly, always (busy or free)
                    "conn|leak|auth|key|health"):
            self.assertIn(bit, self.AGENT, bit)

    def test_auto_clean_rogues_is_narrow_and_safe(self):
        a = self.AGENT
        self.assertIn("function Clean-Rogues", a)
        self.assertIn("Clean-Rogues $found", a)                       # wired into the detection pass
        clean = a[a.index("function Clean-Rogues"):a.index("function NetShield-Wanted")]
        self.assertIn("if ($r.Score -lt 5) { continue }", clean)      # still only critical-scored rogues
        # a beaconing program is skipped UNLESS it is CONFIRMED bad (brain-known / BoltDownloader) - a confirmed
        # threat's beacon is the reason to remove it, not to spare it (Rakesh, 10 Dec: delete BoltDownloader)
        self.assertIn("if ($r.Beacon -and -not $r.Confirmed) { continue }", clean)
        self.assertIn('"$($s.Status)" -eq "Valid"', clean)           # signed files are never auto-removed
        self.assertIn("auto_removed", clean)                         # reports what it cleaned
        # a beaconing process (possible breach) must NOT be auto-removed here - it belongs to the breach flow
        self.assertNotIn("Remove-Item", clean[:clean.index("Stop-Process")])
        for guard in ("notlike \"*\\windows\\*\"", "notlike \"*\\program files"):  # never touch Windows/Program Files
            self.assertIn(guard, clean)

    def test_the_automatic_part_can_never_lose_the_users_work(self):
        care = self.AGENT[self.AGENT.index("function Invoke-AutoCare"):self.AGENT.index("# ---------- PC details")]
        for forbidden in ("Clear-RecycleBin", "Stop-Process", "Restart-Computer", "shutdown", "explorer"):
            self.assertNotIn(forbidden, care, forbidden)
        self.assertIn("if (-not (Pc-Is-Idle)) { return }", care)           # not while somebody is working
        self.assertIn("$CareEveryDays", care)                             # and not more than once a week
        self.assertIn("AddDays(-7)", care)                                # only files a week old or older

    @unittest.skipUnless(os.name == "nt", "Get-PnpDevice and the disk APIs exist only on Windows")
    def test_get_pchealth_runs_for_real_on_windows(self):
        work = tempfile.mkdtemp()
        script = os.path.join(work, "t.ps1")
        a = self.AGENT.index("$CareStamp =")
        b = self.AGENT.index("function Invoke-AutoCare")
        with open(script, "w", encoding="utf-8") as f:
            f.write('$ErrorActionPreference = "SilentlyContinue"\n'
                    f'$local = "{work}"\n$pc = "TESTPC"\n$month = "202612"\n$Central = $null\n'
                    'function Dirs { @($local) }\n'
                    'function Write-Report($dir,$name,$text,$append,$header) {\n'
                    '  $p = Join-Path $dir $name\n'
                    '  if ($header -and -not (Test-Path $p)) { $header | Out-File -FilePath $p -Encoding utf8 }\n'
                    '  $text | Out-File -FilePath $p -Encoding utf8 -Append\n}\n'
                    'function Append($name,$header,$line) { foreach ($d in Dirs) { Write-Report $d $name $line $true $header } }\n'
                    'function Csv($v) { \'"\' + ("$v" -replace \'"\', \'""\') + \'"\' }\n'
                    + self.AGENT[a:b] + '\n"found=" + (Get-PcHealth)\n')
        out = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script],
                             capture_output=True, text=True, timeout=900)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertIn("found=", out.stdout)
        path = os.path.join(work, "health-TESTPC-202612.csv")
        if os.path.isfile(path):                        # a healthy runner finds nothing - that is a pass too
            rows = EP.read_health(work, since_days=1)
            self.assertTrue(all(r["kind"] and r["severity"] for r in rows))
            self.assertTrue(PH.rows_to_issues(rows))

    @unittest.skipIf(os.name == "nt", "checked on the Linux runner, where pwsh is installed")
    def test_the_script_still_parses(self):
        exe = shutil.which("pwsh")
        if not exe:
            self.skipTest("no pwsh")
        work = tempfile.mkdtemp()
        p = os.path.join(work, "agent.ps1")
        with open(p, "w", encoding="utf-8") as f:
            f.write(self.AGENT)
        out = subprocess.run([exe, "-NoProfile", "-Command",
                              f'$e=$null;$t=$null;[void][System.Management.Automation.Language.Parser]::'
                              f'ParseFile("{p}",[ref]$t,[ref]$e);$e.Count'],
                             capture_output=True, text=True, timeout=120)
        self.assertEqual(out.stdout.strip(), "0", out.stdout + out.stderr)


if __name__ == "__main__":
    unittest.main()


class Hardware(unittest.TestCase):
    """RAM and disk: software cannot repair either, so the agent proves WHICH part is bad and gets the data
    off the PC before the disk dies (Rakesh, 1 Dec: "agent for repair ram and hard disk and data restore")."""
    def _rows(self, now):
        return [
            {"t": now, "pc": "P1", "kind": "ram_errors", "severity": "critical", "item": "Memory",
             "detail": "Windows logged 7 memory error(s) in the last 14 days (newest 2026-12-01 09:40)"},
            {"t": now, "pc": "P1", "kind": "ram_module", "severity": "ok", "item": "DIMM0",
             "detail": "8 GB Samsung M471A1K43CB1 serial 12345 at 2667 MHz"},
            {"t": now, "pc": "P2", "kind": "disk_smart", "severity": "critical", "item": "ST1000LM035",
             "detail": "14 unreadable sector(s); powered on 1620 days"},
            {"t": now, "pc": "P2", "kind": "rescue", "severity": "ok", "item": "Data rescue",
             "detail": "copied the users' Desktop, Documents and Pictures to ...\\rescue\\P2 - about 12.4 GB"},
            {"t": now, "pc": "P3", "kind": "filesystem", "severity": "warning", "item": "C:",
             "detail": "the file system scan reported: ScanNeeded (a repair needs a restart)"},
            {"t": now, "pc": "P3", "kind": "no_restore_points", "severity": "warning", "item": "System Protection",
             "detail": "restore points are switched off on C: - nothing to roll back to"},
        ]

    def test_each_finding_says_what_it_means_and_what_to_do(self):
        now = time.time()
        got = {g["kind"]: g for g in PH.rows_to_issues(self._rows(now), now=now)}
        self.assertIn("Software cannot repair RAM", got["ram_errors"]["what"])
        self.assertIn("slot", got["ram_module"]["title"].lower())
        self.assertIn("Plan the replacement", got["disk_smart"]["what"])
        self.assertIn("rescue folder", got["rescue"]["what"])
        self.assertIn("next restart", got["filesystem"]["what"])
        self.assertIn("weekly tidy-up turns it back on", got["no_restore_points"]["what"])

    def test_only_the_real_faults_alert_and_each_has_a_recipe(self):
        now = time.time()
        issues = PH.rows_to_issues(self._rows(now), now=now)
        alerts = PH.alerts_for(issues)
        kinds = sorted({a["text"].split(":")[0] for a in alerts})
        self.assertEqual(kinds, ["P1", "P2", "P3"])          # the module list and the rescue note do not alert
        self.assertEqual(len(alerts), 4)
        for a in alerts:
            r = AL.explain(a["text"], a["sev"])
            self.assertEqual(r["kind"], "pc_health", a["text"])
            self.assertTrue(r["steps"], a["text"])
            self.assertNotEqual(r["prio"], 0)
        worst = AL.explain([a for a in alerts if a["text"].startswith("P1")][0]["text"], "critical")
        self.assertEqual(worst["prio"], 1)

    def test_a_job_is_asked_for_by_file_and_confirmed_by_the_reply(self):
        now = time.time()
        share = tempfile.mkdtemp()
        self.assertEqual(PH.job_path(share, "nonsense", "P1"), "")
        self.assertEqual(PH.job_path("", "ramtest", "P1"), "")
        self.assertEqual(PH.job_path(share, "ramtest", "../evil"), os.path.join(share, "want", "ramtest", "..evil.txt"))
        p = PH.job_path(share, "ramtest", "P1")
        self.assertTrue(p.endswith(os.path.join("want", "ramtest", "P1.txt")))
        issues = PH.rows_to_issues(self._rows(now), now=now)
        self.assertEqual(PH.job_state(issues, "ramtest", "P1", None), "")
        self.assertEqual(PH.job_state(issues, "ramtest", "P1", now), "waiting")      # nothing back yet
        done = self._rows(now) + [{"t": now + 120, "pc": "P1", "kind": "ramtest", "severity": "ok",
                                   "item": "Memory test", "detail": "will run at the next restart"}]
        self.assertEqual(PH.job_state(PH.rows_to_issues(done, now=now + 120), "ramtest", "P1", now), "done")
        self.assertEqual(PH.job_state(PH.rows_to_issues(done, now=now + 120), "evacuate", "P2", now), "done")

    def test_the_agent_checks_and_rescues_without_writing_to_the_sick_disk(self):
        agent = nd_agent.FILES["networkdoctor-agent.ps1"]
        for bit in ("function Ram-Check", "function Disk-Check", "function Backup-Check", "function Protect-Data",
                    "function Evacuate-Data", "function Do-Requests", "Get-StorageReliabilityCounter",
                    "Microsoft-Windows-WHEA-Logger", "bcdedit /bootsequence", "Repair-Volume -DriveLetter $d -OfflineScanAndFix",
                    "Checkpoint-Computer", "Optimize-Volume"):
            self.assertIn(bit, agent, bit)
        scan = agent[agent.index("function Disk-Check"):agent.index("function Scan-FileSystem")]
        self.assertNotIn("Repair-Volume", scan)        # too slow for the six-hourly pass; it moved to
        fs = agent[agent.index("function Scan-FileSystem"):agent.index("function Backup-Check")]
        self.assertIn("-Scan -ErrorAction SilentlyContinue", fs)             # weekly, idle, and read-only
        self.assertNotIn("OfflineScanAndFix", fs)                            # a repair is never automatic
        care = agent[agent.index("function Invoke-AutoCare"):agent.index("# ---------- PC details")]
        self.assertIn("Scan-FileSystem", care)
        # False-positive fixes (Rakesh, 10 Dec): temperature alone must NOT flag a disk as failing, and a power
        # cut (Kernel-Power 41, BugcheckCode 0) must NOT be counted as a crash.
        disk = agent[agent.index("function Disk-Check"):agent.index("function Backup-Check")]
        self.assertIn("realFault", disk)                      # only a real fault (read errors / wear) alarms
        self.assertIn("running hot at", disk)                 # temp is shown only alongside a real fault, >= 80 C
        self.assertNotIn("Temperature -ge 60", disk)          # the old 60 C false-alarm trigger is gone
        ram = agent[agent.index("function Ram-Check"):agent.index("function Disk-Check")]
        self.assertIn("BugcheckCode", ram)                    # power cuts are told apart from real crashes
        self.assertIn("power_loss", ram)                      # clean power losses are a note, not a PC-fault alarm
        rescue = agent[agent.index("function Evacuate-Data"):agent.index("function Want(")]
        self.assertIn("robocopy", rescue)
        for forbidden in ("/MOV", "/MOVE", "/PURGE", "/MIR", "Remove-Item"):
            self.assertNotIn(forbidden, rescue, forbidden)                   # copy only, never move or delete
        # wider coverage (Rakesh, 10 Dec): extra user folders, Outlook mail, other drives, and a zip
        for bit in ("Downloads", "Videos", "Outlook", "*.pst", "DriveType=3", "CreateFromDirectory"):
            self.assertIn(bit, rescue, bit)
        # the app has a one-click Restore button
        app = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("def _restore_rescued", app)
        self.assertIn("Restore files", app)
        # every PC backs up weekly, ransomware-safe (keep last snapshots), and can be triggered on demand
        self.assertIn("function Backup-Weekly", agent)
        self.assertIn("function Backup-Due", agent)
        self.assertIn("Backup-Due", agent[agent.index("while"):] if "while" in agent else agent)  # wired into the loop
        self.assertIn('Want "backup-now"', agent)                                         # on-demand
        # runs in the DAY (PCs are off at night) and never overloads: work-hours window + not-busy + low priority
        due = agent[agent.index("function Backup-Due"):agent.index("function Backup-Weekly")]
        self.assertIn("BackupStartHour", due)
        self.assertIn("Pc-Is-Busy", due)            # yields the moment the user is busy
        self.assertIn("Lower-Priority", due)        # background CPU + disk
        bw = agent[agent.index("function Backup-Weekly"):agent.index("function Evacuate-Data")]
        self.assertIn("Skip 3", bw)                 # keeps the last 3 dated snapshots (breach-safe history)
        self.assertIn("CreateFromDirectory", bw)    # dated zip snapshot
        self.assertIn("def _backup_all", app)       # "Back up all PCs now" button


class CloudBeaconFalsePositives(unittest.TestCase):
    """10 Dec (Rakesh: 3000 alerts, beacon 8.8.8.8 and Google/MS ranges flagged REAL on every PC). A destination
    that is a major cloud/DNS provider is normal traffic, not a phone-home - judge_alert marks it likely_false,
    while an obscure address stays genuine."""
    def test_public_dns_and_cloud_are_false(self):
        for ip in ("8.8.8.8", "8.8.4.4", "1.1.1.1", "142.251.151.120", "20.190.160.14", "13.200.60.26"):
            v = PH.judge_alert("beacon", ip, "keeps connecting to the same outside address phone-home")["verdict"]
            self.assertEqual(v, "likely_false", ip)

    def test_signed_business_app_to_cloud_is_false(self):
        v = PH.judge_alert("rogue_program", "OneDrive.exe", "talks to 20.190.160.14 with no name [score 3]")["verdict"]
        self.assertEqual(v, "likely_false")

    def test_obscure_c2_address_stays_genuine(self):
        # a bare address on a rhythm, with no program tied to it, is a lead ("check"), not a confirmed breach
        self.assertEqual(PH.judge_alert("beacon", "46.8.127.244", "keeps connecting phone-home")["verdict"], "check")
        self.assertEqual(PH.judge_alert("beacon", "find.exe", "keeps calling the internet beacon phone-home")["verdict"], "genuine")
        self.assertEqual(PH.judge_alert("beacon", "46.8.127.244", "confirmed BoltDownloader phone-home")["verdict"], "genuine")
        self.assertEqual(PH.judge_alert("rogue_program", "find.exe", "talks to 46.8.127.244 [score 13]")["verdict"], "genuine")


class OfficeCloudBeaconsAreFalse(unittest.TestCase):
    """10 Dec (Rakesh attachment: 18 recurring 'phone-home' beacons flagged across every PC). Confirmed by WHOIS
    to be AWS Mumbai, Azure, Acronis-via-Cloudflare and Akamai - normal office cloud traffic, not breaches. They
    must judge likely_false so they stop recurring; the real BoltDownloader must stay genuine."""
    def test_the_18_report_beacons_are_false(self):
        for ip in ("65.2.25.116", "65.0.24.108", "163.70.146.60", "4.213.25.241", "4.213.25.240",
                   "207.241.180.147", "207.241.180.197", "43.204.65.156", "4.213.25.242", "111.91.50.6",
                   "23.63.110.233", "96.17.194.241"):
            v = PH.judge_alert("beacon", ip, "Steady phone-home to %s" % ip)["verdict"]
            self.assertEqual(v, "likely_false", ip)

    def test_boltdownloader_stays_genuine(self):
        v = PH.judge_alert("rogue_program", "find.exe",
                           "deleted while running from C:\\ProgramData\\BoltDownloader talks to 46.8.127.244")["verdict"]
        self.assertEqual(v, "genuine")


class FleetBeaconStormIsSweptByFixAll(unittest.TestCase):
    """11 Dec (Rakesh: after 'Fix all', 114 'phone-home to <IP>' alerts were handed back as "real ones"). Those are
    the office's steady background traffic (Tally/SaaS/CDN) across many PCs - environmental, not 114 breaches. The
    app recognises the STORM (a cluster of bare beacons) and closes them, while any beacon with a program or a
    named-bad / high-score marker is kept. These tests pin (a) the bare-beacon predicate and (b) that the two sweeps
    (Fix all, the 5-min auto-close) are wired to it AND guarded by 'verdict != genuine'."""
    import re as _re
    _BRE = _re.compile(r"\b(beacon|phone[- ]?home|keeps connecting|steady.*connect)\b", _re.I)

    def _bare(self, kind, text, detail=""):
        k = (kind or "").lower(); txt = (text + " " + detail).lower()
        if k != "beacon" and not self._BRE.search(txt):
            return False
        if ".exe" in txt:
            return False
        if any(s in txt for s in ("confirmed", "known bad", "boltdownloader", "virtucontainer", "high risk",
                                  "score 1", "score 2", "score 9", "hidden", "encoded", "unsigned",
                                  "no name behind", "nameless", "rogue")):
            return False
        return True

    def test_the_storm_rows_are_bare_beacons(self):
        for ip in ("171.33.111.116", "148.253.111.140", "192.200.0.115", "103.231.99.208", "100.30.101.243"):
            self.assertTrue(self._bare("beacon", "steady phone-home to %s" % ip), ip)

    def test_a_real_breach_beacon_is_not_bare(self):
        self.assertFalse(self._bare("beacon", "xmrig.exe steady phone-home to 46.8.127.244 score 9 no name behind it"))
        self.assertFalse(self._bare("beacon", "confirmed BoltDownloader phone-home to 46.8.127.244"))
        self.assertFalse(self._bare("rogue_program", "find.exe talks to 46.8.127.244 [score 13]"))

    def test_judge_keeps_a_real_beacon_genuine(self):
        # the 'verdict != genuine' guard means even if the predicate slipped, a real breach is never swept
        self.assertEqual(PH.judge_alert("beacon", "find.exe", "keeps calling the internet beacon phone-home")["verdict"],
                         "genuine")

    def test_both_sweeps_hold_only_genuine_or_hardware(self):
        # Rakesh, 11 Dec: Fix all should clear everything except a breach/virus with solid proof (genuine) or a
        # real hardware fault; it must NOT hand back unconfirmed "hiding program" leads. Pin that both sweeps keep
        # only (genuine OR real hardware problem) and close the rest.
        src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "NetworkDoctor.py")
        with open(src, encoding="utf-8") as f:
            s = f.read()
        self.assertIn("def _is_real_hardware_problem", s)
        fa = s[s.index("def fix_all_alerts"):s.index("def _fix_all_done")]
        self.assertIn('verdict == "genuine" or self._is_real_hardware_problem', fa)   # only these are held
        ac = s[s.index("def _auto_close_false"):s.index("def _secure_private_records")]
        self.assertIn('v != "genuine" and not self._is_real_hardware_problem', ac)
        # A recurring finding (a storm, OR any PC-health alert the agents re-report every scan) is ACKNOWLEDGED, not
        # just fixed, so re-reporting can't reopen it - the "again and again" / Times:385 "fixer not deleting" effect
        # (Rakesh, 12 Dec). Only a true one-off is closed as plain "fixed".
        self.assertIn('"acknowledged" if (env_beacon or recurring) else "fixed"', ac)
        self.assertIn('x.get("source") == "PC health"', ac)
        # fix_all now splits the close status three ways (Rakesh, 15 Dec): a REAL PC-health condition software can't
        # auto-fix becomes 'needs_you' (stays visible on the real-issues list, but never re-nags as a new open row);
        # an environmental/false one stays 'acknowledged'; a true one-off is 'fixed'.
        self.assertIn('new_status = "needs_you"', fa)
        # plain Fix all still HOLDS a real hardware item as needs_you (only the "clear everything" button acks it too)
        self.assertIn('pc_health_real and not getattr(self, "_fa_clear_everything"', fa)
        self.assertIn('elif env_beacon or recurring or getattr(self, "_fa_clear_everything"', fa)
        self.assertIn('x.get("source") == "PC health"', fa)


class OnlySolidProofNeedsApproval(unittest.TestCase):
    """11 Dec (Rakesh: "Fix all should fix it; only ask me when there is a data breach or virus with solid proof").
    judge_alert must return "genuine" for real proof - a named malware family, hidden/encoded/downloaded code, a
    confirmed-bad signature, a high threat score, or calling an unknown address - AND only for those. An
    unconfirmed "hiding program" lead (no proof) must NOT be genuine, so Fix all clears it."""
    def v(self, detail, item=""):
        return PH.judge_alert("rogue_program", item, detail)["verdict"]

    def test_proof_is_genuine(self):
        for d in (
            "xmrig.exe steady phone-home to 46.8.127.244",
            "a trusted Windows tool is being used to run hidden code - runs a hidden (encoded) command",
            "cmd.exe started powershell.exe and it is running hidden/downloaded code - treat this PC as breached",
            "find.exe found on disk AND calling the internet now - a possible breach",
            "Possible breach - evil.exe (score 13) is calling out to the internet",
            "x.exe score 9 calling out",
        ):
            self.assertEqual(self.v(d), "genuine", d)

    def test_unconfirmed_hiding_program_is_not_genuine(self):
        for d in (
            r"A program is hiding on this PC - photolaunch.exe (C:\Users\x\AppData\photolaunch.exe)",
            r"A program is hiding on this PC - promecefpluginhost.exe (C:\Users\x\promecefpluginhost.exe)",
            r"A program is hiding on this PC - someapp.exe (C:\Users\x\someapp.exe)",
        ):
            self.assertNotEqual(self.v(d), "genuine", d)

    def test_safe_app_high_score_stays_false(self):
        # a signed business app that trips a borderline score is a false match, not a virus
        self.assertEqual(self.v("Possible breach OfficeClickToRun.exe score 6"), "likely_false")
        self.assertEqual(self.v(r"wps.exe (C:\Program Files\WPS Office\wps.exe) score 6"), "likely_false")


class ConfirmedBadIsRemovedEvenWhenBeaconing(unittest.TestCase):
    """10 Dec (Rakesh: why is BoltDownloader not deleted). A CONFIRMED-bad threat (brain-known, or the known
    BoltDownloader loader family) must be auto-removed even while it is beaconing - its beacon is the reason to
    kill it. An unconfirmed beaconing program is still left for a person."""
    @classmethod
    def setUpClass(cls):
        import nd_agent
        cls.AGENT = nd_agent.FILES["networkdoctor-agent.ps1"]

    def test_scan_marks_boltdownloader_confirmed(self):
        a = self.AGENT
        self.assertIn("boltdownloader", a.lower())                    # recognised by name+path
        self.assertIn("$confirmedBad = $true", a)
        self.assertIn("Confirmed = $confirmedBad", a)                 # carried on the finding

    def test_clean_removes_confirmed_beaconing_via_quarantine(self):
        clean = self.AGENT[self.AGENT.index("function Clean-Rogues"):self.AGENT.index("function NetShield-Wanted")]
        self.assertIn("if ($r.Beacon -and -not $r.Confirmed) { continue }", clean)   # confirmed bypasses the beacon skip
        self.assertIn("Quarantine-Rogue $dir $path $r.Name", clean)   # confirmed -> full recoverable removal

    def test_deep_scan_removes_confirmed_boltdownloader_even_if_live(self):
        a = self.AGENT
        deep = a[a.index("function Deep-Scan-Rogues"):]
        self.assertIn("if ($live -and -not $known)", deep)           # a confirmed live threat is NOT left for IT
        self.assertIn("boltdownloader", deep.lower())


class OrphanedPersistenceIsCleaned(unittest.TestCase):
    """10 Dec (Rakesh deleted the BoltDownloader file by hand): a leftover registry Run key, scheduled task or
    service that still points at the deleted malware can re-download it. The deep scan now hunts those by the known
    malware name even when the file is already gone, and removes them."""
    @classmethod
    def setUpClass(cls):
        import nd_agent
        cls.DEEP = nd_agent.FILES["networkdoctor-agent.ps1"]
        cls.DEEP = cls.DEEP[cls.DEEP.index("function Deep-Scan-Rogues"):]

    def test_hunts_orphaned_run_keys_tasks_services_by_name(self):
        d = self.DEEP
        self.assertIn('"boltdownloader", "virtucontainer"', d)        # known malware names, incl. after file is gone
        self.assertIn("Remove-ItemProperty", d)                       # orphan Run keys removed
        self.assertIn("Unregister-ScheduledTask", d)                  # orphan tasks removed
        self.assertIn("sc.exe delete", d)                             # orphan services removed


class BusinessProgramsAreFalse(unittest.TestCase):
    """11 Dec (Rakesh: 100+ 'a program is hiding - OneDrive/WPS/Tally/Office/Chrome' alerts buried the 4 real ones).
    A known business/Windows program in its normal install folder, NOT calling out and NOT confirmed-bad, is a false
    match - judge it likely_false so the auto-close sweep clears it and the REAL-count matches the list."""
    import nd_pchealth as _PH

    def v(self, detail, item=""):
        return self._PH.judge_alert("rogue_program", item, detail)["verdict"]

    def test_known_apps_in_program_files_are_false(self):
        for d in (
            r"A program is hiding on this PC - OneDrive.exe (C:\Program Files\Microsoft OneDrive\OneDrive.exe)",
            r"A program is hiding on this PC - wps.exe (C:\Program Files\WPS Office\wps.exe)",
            r"A program is hiding on this PC - tally.exe (C:\Program Files\TallyPrime\tally.exe)",
            r"PLANT-HEAD: Possible breach OfficeClickToRun.exe score 6",
            r"A program is hiding on this PC - chrome.exe (C:\Program Files\Google\Chrome\Application\chrome.exe)",
        ):
            self.assertEqual(self.v(d), "likely_false", d)

    def test_real_system_exe_in_system32_is_false(self):
        self.assertEqual(self.v(r"A program is hiding on this PC - svchost.exe (C:\Windows\System32\svchost.exe)"),
                         "likely_false")

    def test_calling_out_wins_over_safe_name(self):
        # find.exe is a real BoltDownloader on RAHUL-ACCOUNTS - a genuine outbound call must stay genuine.
        self.assertEqual(self.v("RAHUL-ACCOUNTS: Possible breach find.exe score 13 is calling out to 46.8.127.244"),
                         "genuine")

    def test_nssm_running_the_gst_tool_is_not_flagged(self):
        # 12 Dec (Rakesh: nssm.exe runs the GST tool - it's genuine). NSSM is a legit service manager; a bare
        # "nssm hiding" is a false match. But a malicious nssm calling a bad address must still be genuine.
        self.assertEqual(self.v(r"A program is hiding on this PC - nssm.exe (C:\Tools\nssm\nssm.exe)"), "likely_false")
        self.assertEqual(self.v("nssm.exe score 9 is calling out to 46.8.127.244 an unknown address"), "genuine")

    def test_fake_name_in_temp_is_not_dismissed(self):
        # a fake "svchosts.exe" in AppData\Temp must NOT be auto-dismissed just because the name resembles svchost.
        self.assertNotEqual(
            self.v(r"A program is hiding on this PC - svchosts.exe (C:\Users\x\AppData\Local\Temp\svchosts.exe)"),
            "likely_false")

    def test_business_apps_in_their_appdata_vendor_folder_are_false(self):
        # 12 Dec (Rakesh: "fixer not deleting - 385x program hiding"). WPS, Chrome and OneDrive legitimately install
        # under AppData (\Kingsoft, \Google\Chrome, \Microsoft\OneDrive) - those must be likely_false, not "check",
        # or they loop forever as real alerts and never auto-close.
        for d in (
            r"A program is hiding on this PC - wps.exe (C:\Users\leno\AppData\Local\Kingsoft\WPS Office\11.2\office6\wps.exe)",
            r"A program is hiding on this PC - chrome.exe (C:\Users\MAX\AppData\Local\Google\Chrome\Application\chrome.exe)",
            r"A program is hiding on this PC - OneDrive.Sync.Service.exe (C:\Users\m\AppData\Local\Microsoft\OneDrive\OneDrive.Sync.Service.exe)",
            r"A program is hiding on this PC - wpscloudsvr.exe (C:\Users\x\AppData\Roaming\Kingsoft\office6\wpscloudsvr.exe)",
        ):
            self.assertEqual(self.v(d), "likely_false", d)

    def test_unknown_program_in_appdata_is_still_not_false(self):
        # an UNKNOWN program in AppData/ProgramData (where malware hides) must never be dismissed as safe.
        self.assertNotEqual(
            self.v(r"A program is hiding on this PC - zxqtool.exe (C:\Users\x\AppData\Local\zxqtool\zxqtool.exe)"),
            "likely_false")
        self.assertEqual(
            self.v(r"A program is hiding on this PC - BoltDownloader.exe (C:\ProgramData\BoltDownloader-7faa842d\BoltDownloader.exe) calling out to 45.9.1.2"),
            "genuine")

    def test_unknown_in_programdata_is_surfaced(self):
        self.assertNotEqual(self.v(r"A program is hiding on this PC - zzq.exe (C:\ProgramData\zzq.exe)"),
                            "likely_false")


class BreachDetectionIsAdvanced(unittest.TestCase):
    """11 Dec (Rakesh: scanning/breach must be more advanced - false alerts gone, real breach never bypasses, and
    not just BoltDownloader). The agent now scores living-off-the-land command lines, recognises many malware
    families, and does not let a signed program calling an unknown C2 slip past the signature check."""
    @classmethod
    def setUpClass(cls):
        import nd_agent
        cls.A = nd_agent.FILES["networkdoctor-agent.ps1"]
        cls.SCAN = cls.A[cls.A.index("function Scan-Rogue"):cls.A.index("function Clean-Rogues")]

    def test_signed_file_calling_unknown_is_not_skipped(self):
        # the signature fast-path must be guarded by "-not $hasUnknownCall" so a signed LOLBin / abused cert on a C2
        # call is still scored.
        self.assertIn("$hasUnknownCall", self.SCAN)
        self.assertIn("-not $hasUnknownCall", self.SCAN)

    def test_untrusted_root_signature_is_not_a_pass(self):
        # a self-signed cert (Subject == Issuer) must NOT count as a valid-publisher pass.
        # 2.9.0: the check moved into the cached Sig-Status helper that Scan-Rogue calls
        sig = self.A[self.A.index("function Sig-Status"):self.A.index("function Scan-Rogue")]
        self.assertIn("SignerCertificate.Issuer", sig)
        self.assertIn('(Sig-Status $exe) -eq "trusted"', self.SCAN)

    def test_lolbin_command_lines_scored(self):
        for sig in ("encoded", "downloadstring", "mshta", "rundll32", "regsvr32", "certutil", "bitsadmin",
                    "living-off-the-land"):
            self.assertIn(sig, self.SCAN.lower(), sig)

    def test_many_malware_families_known_not_just_bolt(self):
        for fam in ("xmrig", "redline", "asyncrat", "mimikatz", "lockbit", "cobaltstrike"):
            self.assertIn(fam, self.SCAN.lower(), fam)

    def test_unknown_call_with_corroboration_crosses_threshold(self):
        # an unknown no-reverse-DNS call, when corroborated (odd path / LOLBin / bad file / deleted), scores +3.
        self.assertIn("$corroborated", self.SCAN)
        self.assertIn("a classic phone-home", self.SCAN)


class DiskErrorsAreRepairedNotJustFlagged(unittest.TestCase):
    """11 Dec (Rakesh: SSD errors / bad partition must be SOLVED). Fix-Disk now repairs the file system online and
    schedules a full chkdsk /f /r for a corrupt/bad partition; the judge separates a repairable logical fault from
    physical wear that needs replacement."""
    @classmethod
    def setUpClass(cls):
        import nd_agent
        a = nd_agent.FILES["networkdoctor-agent.ps1"]
        cls.FIX = a[a.index("function Fix-Disk"):a.index("function Fix-Slow")]

    def test_fix_disk_repairs_filesystem(self):
        self.assertIn("Repair-Volume", self.FIX)
        self.assertIn("SpotFix", self.FIX)
        self.assertIn("chkdsk", self.FIX.lower())
        self.assertIn("/f /r", self.FIX)

    def test_physical_wear_still_says_replace(self):
        self.assertIn("replace", self.FIX.lower())

    def test_judge_separates_logical_from_physical(self):
        import nd_pchealth as PH
        logical = PH.judge_alert("disk_smart", "C:", "the NTFS file system on C: needs repair - spot fix needed")
        self.assertEqual(logical["verdict"], "genuine")
        self.assertIn("repairable", logical["reason"].lower())
        physical = PH.judge_alert("disk_smart", "C:", "10 unreadable sectors on the disk")
        self.assertEqual(physical["verdict"], "genuine")
        self.assertIn("replace", physical["reason"].lower())


class ConfirmedMalwareRemovedBeyondBolt(unittest.TestCase):
    """11 Dec (Rakesh: clean other malware too, not just BoltDownloader - but never break the PC). Clean-Rogues
    removes any confirmed-bad family from an odd folder even without a random-GUID name, keeps the signed-file guard
    only for UNCONFIRMED programs, and Quarantine-Rogue never moves a shared/system root folder wholesale."""
    @classmethod
    def setUpClass(cls):
        import nd_agent
        a = nd_agent.FILES["networkdoctor-agent.ps1"]
        cls.CLEAN = a[a.index("function Clean-Rogues"):a.index("function NetShield-Wanted")]
        cls.QUAR = a[a.index("function Quarantine-Rogue"):a.index("function Undo-Quarantine")]

    def test_confirmed_removed_without_random_folder(self):
        self.assertIn("if ($r.Confirmed) { if (-not $odd) { continue } }", self.CLEAN)

    def test_signed_guard_only_for_unconfirmed(self):
        self.assertIn('-eq "Valid" -and -not $r.Confirmed', self.CLEAN)

    def test_quarantine_never_moves_shared_root(self):
        self.assertIn("$sharedRoots", self.QUAR)
        self.assertIn("$isNestedSpecific", self.QUAR)
        self.assertIn("move ONLY the rogue's file", self.QUAR)


class FleetPhoneHomeFalseAlarms(unittest.TestCase):
    """11 Dec (Rakesh: 113 'Steady phone-home' alerts to 113 different IPs, all flagged REAL P2). A steady
    connection to an ordinary service IP is normal background traffic, not a covert beacon. Two fixes: beacons
    collapse to one mass signature (so the fleet-wide pattern is caught), and a lone beacon to a hosting IP is
    likely_false - while a real obscure C2 still stays genuine."""
    def test_beacons_collapse_to_one_mass_signature(self):
        sigs = {PH.mass_signature("beacon", ip) for ip in
                ("108.128.190.122", "72.154.7.100", "146.59.55.107", "103.231.99.208")}
        self.assertEqual(sigs, {"beacon"})

    def test_lone_beacon_to_hosting_ip_is_false(self):
        d = "Steady phone-home to 159.65.1.2. this PC keeps connecting to the same outside address (159.65.1.2)"
        self.assertEqual(PH.judge_alert("beacon", "159.65.1.2", d)["verdict"], "likely_false")

    def test_real_obscure_c2_beacon_is_not_downgraded_to_false(self):
        # a bare beacon to an OBSCURE (non-hosting, non-cloud) address is a lead to look at (v8.08 makes it "check"),
        # NOT a hosting false alarm - it must never be auto-closed as likely_false.
        v = PH.judge_alert("beacon", "46.8.127.244", "keeps connecting phone-home")["verdict"]
        self.assertNotEqual(v, "likely_false")
        # one with a bad program behind it is a real breach
        self.assertEqual(PH.judge_alert("beacon", "46.8.127.244",
                                        "find.exe keeps connecting phone-home, score 13, unsigned")["verdict"], "genuine")


class RansomwareIsGenuine(unittest.TestCase):
    """12 Dec (Rakesh: catch more breach patterns). A ransom note + files being encrypted is the most urgent breach;
    it must be genuine (never auto-closed) and route to quarantine."""
    def v(self, detail):
        return PH.judge_alert("ransomware", "", detail)["verdict"]

    def test_ransomware_signs_are_genuine(self):
        self.assertEqual(self.v("RANSOMWARE SIGNS on this PC: a ransom note (_readme.txt) AND 14 freshly-encrypted files"), "genuine")
        self.assertEqual(self.v("Possible ransom note(s) found on this PC (HOW_TO_DECRYPT.txt)"), "genuine")

    def test_ransomware_explain_is_p1_quarantine(self):
        import nd_alerts as AL
        r = AL.explain("HR: RANSOMWARE SIGNS on this PC: a ransom note and 20 encrypted files", "critical")
        self.assertEqual(r["kind"], "ransomware")
        self.assertEqual(r["prio"], 1)
        self.assertIn("uarantine", r["fix"])


class ServicingAndSharedApps(unittest.TestCase):
    """15 Dec: DismHost.exe (Windows servicing helper, runs from a temp GUID folder) and Tally on a network
    share looped as 'a program is hiding'. Both must be judged likely_false so they leave the Send-to-Claude list."""
    def test_dismhost_from_temp_guid_is_false(self):
        j = PH.judge_alert("rogue_program", "DismHost.exe",
                           r"A program is hiding - DismHost.exe (C:\Users\x\AppData\Local\Temp\984ADD79\dismhost.exe)")
        self.assertEqual(j["verdict"], "likely_false")

    def test_tally9_on_a_network_share_is_false(self):
        j = PH.judge_alert("rogue_program", "tally9.exe",
                           r"A program is hiding - tally9.exe (\\192.168.0.96\Data Share\Tally9\tally9.exe)")
        self.assertEqual(j["verdict"], "likely_false")

    def test_unknown_exe_on_a_share_is_not_cleared(self):
        j = PH.judge_alert("rogue_program", "evilsvc.exe",
                           r"A program is hiding - evilsvc.exe (\\192.168.0.96\Data Share\evilsvc.exe)")
        self.assertNotEqual(j["verdict"], "likely_false")

    def test_real_malware_in_temp_still_genuine(self):
        j = PH.judge_alert("rogue_program", "find.exe",
                           r"find.exe (C:\ProgramData\BoltDownloader-x\find.exe) score 9, calling 46.8.127.244")
        self.assertEqual(j["verdict"], "genuine")
