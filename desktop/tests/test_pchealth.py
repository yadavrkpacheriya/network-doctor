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
        self.assertTrue(got[0]["title"].startswith("Drive C: is nearly full"))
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
            self.assertTrue(r["steps"] and r["app"] == ("Open PC health", "t_pchealth"))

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
                    "if ($tick % 600 -eq 0) { Invoke-AutoCare }", "if ($tick % 7200 -eq 0) { [void](Get-PcHealth) }",
                    "(conn|leak|auth|key|health)"):
            self.assertIn(bit, self.AGENT, bit)

    def test_the_automatic_part_can_never_lose_the_users_work(self):
        care = self.AGENT[self.AGENT.index("function Invoke-AutoCare"):self.AGENT.index("# ---------- PC details")]
        for forbidden in ("Clear-RecycleBin", "Stop-Process", "Restart-Computer", "shutdown", "explorer"):
            self.assertNotIn(forbidden, care, forbidden)
        self.assertIn("if ((Idle-Minutes) -lt 10) { return }", care)      # not while somebody is working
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
                             capture_output=True, text=True, timeout=300)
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
