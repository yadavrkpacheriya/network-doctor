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


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (Finding, Reading, ItArrivesLikeEverythingElse, PhoneCanFetchIt):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()
