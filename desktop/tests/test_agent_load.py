"""The agent must never be the heaviest thing on an office PC.

Rakesh, 1 Dec: "previous agent is making systems too slow memory and cpu usage are reaching around 100".
Cause found in agent 1.9.0: Invoke-AutoCare wrote its weekly stamp at the END of the run, so any run that
threw, or a PC switched off part-way, left no stamp - and the whole tidy-up (DISM, defrag, file-system scan)
started again 30 minutes later, for ever. Two more made it worse: idle was judged with GetLastInputInfo from
session 0, where it never changes, so the PC always looked idle; and every NTFS volume was defragmented,
spinning disks included. These tests pin all three down.
"""
import os
import re
import unittest

AGENT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "endpoint", "networkdoctor-agent.ps1")
INSTALL = os.path.join(os.path.dirname(AGENT), "install-agent.cmd")


def read(p):
    with open(p, encoding="utf-8", errors="replace") as f:
        return f.read()


class AutoCare(unittest.TestCase):
    def setUp(self):
        self.s = read(AGENT)
        self.fn = self.s[self.s.index("function Invoke-AutoCare"):self.s.index("function Health-Row")] \
            if "function Health-Row" in self.s[self.s.index("function Invoke-AutoCare"):] \
            else self.s[self.s.index("function Invoke-AutoCare"):]

    def test_the_weekly_stamp_is_written_before_the_work_not_after(self):
        body = self.fn
        stamp = body.index("Set-Content -LiteralPath $CareStamp")
        for heavy in ("Dism.exe", "Optimize-Volume", "Scan-FileSystem"):
            self.assertLess(stamp, body.index(heavy),
                            f"{heavy} runs before the stamp - an interrupted run repeats for ever")

    def test_the_stamp_is_written_exactly_once(self):
        self.assertEqual(self.fn.count("Set-Content -LiteralPath $CareStamp"), 1)

    def test_it_drops_its_own_priority_before_the_heavy_work(self):
        self.assertIn("Lower-Priority", self.fn)
        self.assertLess(self.fn.index("Lower-Priority"), self.fn.index("Dism.exe"))

    def test_a_spinning_disk_is_never_defragmented(self):
        opt = [ln for ln in self.fn.splitlines() if "Optimize-Volume" in ln and not ln.strip().startswith("#")]
        self.assertTrue(opt)
        for ln in opt:
            self.assertIn("-ReTrim", ln)      # TRIM an SSD; never a blind defrag of every volume


class Idle(unittest.TestCase):
    def setUp(self):
        self.s = read(AGENT)

    def test_idle_is_not_judged_by_session_zero_input(self):
        fn = self.s[self.s.index("function Pc-Is-Idle"):self.s.index("function Invoke-AutoCare")]
        code = "\n".join(ln for ln in fn.splitlines() if not ln.strip().startswith("#"))
        self.assertNotIn("GetLastInputInfo", code)
        self.assertIn("quser", fn)
        self.assertIn("explorer", fn)

    def test_it_will_not_work_when_it_cannot_tell(self):
        fn = self.s[self.s.index("function Pc-Is-Idle"):self.s.index("function Invoke-AutoCare")]
        self.assertIn("catch { return $false }", fn)   # unsure means somebody is there

    def test_auto_care_uses_it(self):
        fn = self.s[self.s.index("function Invoke-AutoCare"):]
        self.assertIn("Pc-Is-Idle", fn[:1200])


class LongRun(unittest.TestCase):
    def setUp(self):
        self.s = read(AGENT)

    def test_it_lowers_its_priority_at_startup(self):
        start = self.s.index('Log-Usb "AGENT_START"')
        self.assertIn("Lower-Priority", self.s[start - 400:start])

    def test_it_recycles_itself_daily_and_collects_garbage(self):
        loop = self.s[self.s.index("while ($true) {"):]
        self.assertIn("[System.GC]::Collect()", loop)
        self.assertIn("$tick % 28800", loop)          # ~24 h at 3 s a tick

    def test_only_one_background_agent_can_run(self):
        self.assertIn('Global\\NetworkDoctorAgentBG', self.s)

    def test_a_self_update_also_brings_the_disk_tool(self):
        fn = self.s[self.s.index("function Update-Self"):self.s.index("# ================================ TAMPER")]
        self.assertIn("disk-rescue.ps1", fn)
        self.assertIn("disk-rescue.cmd", fn)
        self.assertIn("fix-launch.cmd", fn)

    def test_version_moved_on(self):
        v = re.search(r'\$AgentVersion = "([\d.]+)"', self.s).group(1)
        self.assertGreaterEqual(tuple(int(x) for x in v.split(".")), (2, 0, 0))


class Installer(unittest.TestCase):
    def setUp(self):
        self.s = read(INSTALL)

    def test_it_stops_an_old_agent_before_installing_the_new_one(self):
        self.assertIn('schtasks /End /TN "NetworkDoctor Agent"', self.s)
        self.assertIn("networkdoctor-agent.ps1*", self.s)
        self.assertLess(self.s.index("schtasks /End"), self.s.index("schtasks /Create"))

    def test_it_carries_the_disk_tool_when_it_is_on_the_pen_drive(self):
        self.assertIn("disk-rescue.ps1", self.s)
        self.assertIn("Disk Rescue.lnk", self.s)




class SetupFileSaysWhatItCarries(unittest.TestCase):
    """Rakesh, 1 Dec: "new agent I download from app setup menu is not fixing the pc". The setup carries the
    agent of the app that BUILT it - an app not yet updated hands out the old agent, and the PC looks
    unfixed. The file now names its agent version, in its name and on screen."""

    def test_the_builder_stamps_the_version(self):
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import nd_deploy as DP
        txt = DP.single_file_enabler(r"\\PC\Share", "# agent", "@echo off", "s3cret",
                                     agent_version="9.9.9")
        self.assertIn("REM Network Doctor PC agent 9.9.9", txt)
        self.assertIn("echo Installing Network Doctor agent 9.9.9", txt)

    def test_without_a_version_nothing_changes(self):
        import sys
        sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        import nd_deploy as DP
        txt = DP.single_file_enabler(r"\\PC\Share", "# agent", "@echo off", "s3cret")
        self.assertNotIn("Network Doctor PC agent", txt)

    def test_every_call_site_passes_it(self):
        app = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "NetworkDoctor.py")
        with open(app, encoding="utf-8") as f:
            s = f.read()
        self.assertEqual(s.count("single_file_enabler("), s.count("agent_version=nd_agent.AGENT_VERSION"))
        self.assertIn('f"Setup-NetworkDoctor-agent-{nd_agent.AGENT_VERSION}.cmd"', s)


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (AutoCare, Idle, LongRun, Installer, SetupFileSaysWhatItCarries):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()
