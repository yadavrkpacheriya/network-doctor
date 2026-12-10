import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_threatbrain as B
import nd_agent


def _write(folder, name, rows, header="time,pc,key,sha,name,score,action"):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        f.write(header + "\n")
        for r in rows:
            f.write(",".join(str(x) for x in r) + "\n")


class CentralThreatBrain(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.now = time.time()
        self.t = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.now))

    def test_confirmed_threats_are_learned_and_published(self):
        _write(self.d, "brainlog-STORE.csv",
               [(self.t, "STORE", "find.exe|programdata", "abc123", "find.exe", 7, "auto_removed")])
        _write(self.d, "brainlog-HR.csv",
               [(self.t, "HR", "find.exe|programdata", "abc123", "find.exe", 8, "auto_removed")])
        bad = B.learned_bad([self.d], now=self.now)
        self.assertEqual(len(bad), 1)                       # same signature across 2 PCs = one learned pattern
        self.assertEqual(bad[0]["pcs"], {"STORE", "HR"})
        n = B.write_shared_brain([self.d], self.d, now=self.now)
        self.assertGreaterEqual(n, 1)
        published = open(os.path.join(self.d, "brain", "brain-bad.txt")).read().lower()
        self.assertIn("find.exe|programdata", published)
        self.assertIn("abc123", published)                  # the hash is published too

    def test_low_score_rows_are_not_learned(self):
        _write(self.d, "brainlog-A.csv",
               [(self.t, "A", "thing.exe|temp", "", "thing.exe", 3, "auto_removed")])
        self.assertEqual(B.learned_bad([self.d], now=self.now), [])

    def test_old_rows_age_out(self):
        old = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(self.now - 200 * 86400))
        _write(self.d, "brainlog-A.csv",
               [(old, "A", "x.exe|temp", "", "x.exe", 9, "auto_removed")])
        self.assertEqual(B.learned_bad([self.d], now=self.now), [])

    def test_mark_safe_removes_from_bad_and_blocks_republish(self):
        _write(self.d, "brainlog-A.csv",
               [(self.t, "A", "chrome.exe|program files", "sha1", "chrome.exe", 6, "auto_removed")])
        B.write_shared_brain([self.d], self.d, now=self.now)
        self.assertTrue(B.mark_safe(self.d, "chrome.exe|program files"))
        bad = open(os.path.join(self.d, "brain", "brain-bad.txt")).read().lower()
        self.assertNotIn("chrome.exe|program files", bad)
        B.write_shared_brain([self.d], self.d, now=self.now)
        bad2 = open(os.path.join(self.d, "brain", "brain-bad.txt")).read().lower()
        self.assertNotIn("chrome.exe|program files", bad2)   # ok-list keeps it from coming back

    def test_junk_rows_never_crash(self):
        _write(self.d, "brainlog-A.csv", [("", "", "", "", "", "", "")])
        self.assertEqual(B.learned_bad([self.d], now=self.now), [])
        self.assertEqual(B.write_shared_brain([self.d], self.d, now=self.now), 0)

    def test_summary_reads_clean(self):
        self.assertIn("still learning", B.summary([self.d], now=self.now))
        _write(self.d, "brainlog-A.csv", [(self.t, "A", "k|temp", "", "n", 9, "auto_removed")])
        self.assertIn("Learned", B.summary([self.d], now=self.now))


class AgentThreatBrain(unittest.TestCase):
    AGENT = nd_agent.FILES["networkdoctor-agent.ps1"]

    def test_agent_has_the_learning_brain(self):
        for bit in ("function Brain-Load", "function Brain-Save", "function Brain-Pull", "function File-Threat",
                    "function Clean-Rogues", "Clean-Rogues $found", "baseline-", "brain-bad.txt", "brain-ok.txt",
                    "it has never run on this PC before",
                    "the learning brain has seen this exact thing confirmed bad", "Brain-Save $brain"):
            self.assertIn(bit, self.AGENT, bit)

    def test_content_scan_reads_only_programs_and_never_stores_contents(self):
        ft = self.AGENT[self.AGENT.index("function File-Threat"):self.AGENT.index("function Scan-Rogue")]
        self.assertIn("sha =", ft)
        self.assertIn("bad =", ft)
        self.assertIn(".ps1", ft)
        self.assertIn(".exe", ft)
        self.assertIn("ransom", ft)
        self.assertNotIn("Append", ft)        # never writes the file's text anywhere
        self.assertNotIn("Set-Content", ft)

    def test_agent_diagnoses_slowness_and_links_it_to_the_breach(self):
        a = self.AGENT
        self.assertIn("function Slow-Cause", a)
        self.assertIn("[void](Slow-Cause)", a)                       # Fix my PC runs it
        self.assertIn("$found += Slow-Cause", a)                     # health check runs it
        for k in ("slow_cpu", "slow_ram", "slow_disk", "slow_startup"):
            self.assertIn(k, a, k)
        # it cross-checks whether the CPU hog is the same rogue/adware (breach) or a normal program
        sc = a[a.index("function Slow-Cause"):a.index("function Ram-Check")]
        self.assertIn("SAME as the security problem", sc)
        self.assertIn("not the security issue", sc)
        self.assertIn("AuthenticodeSignature", sc)                   # signed programs are treated as normal

    def test_deep_scan_finds_and_cleans_dropped_rogue_files_safely(self):
        a = self.AGENT
        self.assertIn("function Deep-Scan-Rogues", a)
        self.assertIn("Deep-Scan-Rogues", a[a.index("function Run-FullScan"):])   # wired into Full scan
        self.assertIn("function Quarantine-Rogue", a)                             # removes everywhere, with backup
        ds = a[a.index("function Deep-Scan-Rogues"):a.index("function Quarantine-Rogue")]
        # safe line preserved: a file that IS calling the internet is a possible breach, left for IT (not deleted)
        self.assertIn("possible breach", ds)
        self.assertIn("AuthenticodeSignature", ds)       # signed files are skipped

    def test_removal_is_reversible_everywhere(self):
        # Rakesh, 10 Dec: remove from registry/anywhere, AND an undo button.
        a = self.AGENT
        q = a[a.index("function Quarantine-Rogue"):a.index("function Undo-Quarantine")]
        for piece in ("reg export", "CurrentVersion\\Run", "Winlogon", "Export-ScheduledTask",
                      "Win32_Service", "manifest.txt"):
            self.assertIn(piece, q, piece)               # backs up registry/tasks/services before removing
        self.assertIn("function Undo-Quarantine", a)     # the undo
        self.assertIn('Want "undo-clean"', a)            # reachable from the app
        u = a[a.index("function Undo-Quarantine"):]
        self.assertIn("reg import", u)                   # restores the registry
        self.assertIn("Register-ScheduledTask", u)       # restores tasks

    def test_advanced_detection_covers_the_common_bypasses(self):
        a = self.AGENT
        self.assertIn("function Advanced-Threat-Scan", a)
        self.assertIn("Advanced-Threat-Scan", a[a.index("Clean-Rogues $found"):])   # runs in the rogue scan
        ats = a[a.index("function Advanced-Threat-Scan"):]
        ats = ats[:ats.index("\nfunction ")] if "\nfunction " in ats[20:] else ats
        # 1 fileless/LOLBin, 2 parent-child, 3 beacon heartbeat + new domain, 4 new persistence
        for bit in ("encoded", "downloads and runs code", "bad_parent", "svchost.exe", "beacon", "new_dest",
                    "new_persist", "__EventFilter", "Win32_Service"):
            self.assertIn(bit, ats, bit)
        # balanced: these REPORT, they don't auto-kill (no Stop-Process / Remove-Item in the advanced scan)
        self.assertNotIn("Stop-Process", ats)
        self.assertNotIn("Remove-Item", ats)

    def test_brain_never_overrides_the_safe_auto_clean_rules(self):
        clean = self.AGENT[self.AGENT.index("function Clean-Rogues"):self.AGENT.index("function NetShield-Wanted")]
        # critical score still required; an UNCONFIRMED beaconing program is still left for a person. Only a
        # CONFIRMED-bad one (brain-known / BoltDownloader) is removed while beaconing (Rakesh, 10 Dec).
        self.assertIn("if ($r.Score -lt 5) { continue }", clean)
        self.assertIn("if ($r.Beacon -and -not $r.Confirmed) { continue }", clean)


if __name__ == "__main__":
    unittest.main()
