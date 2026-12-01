"""The standalone Disk Rescue script that runs from a pen drive on a PC with no Network Doctor.

Rakesh, 1 Dec: "can you make the agent separate also because that pc don't have network doctor installed
due to SSD crash ... which I can directly enter in pan drive and run on affected pc".

These check the two things that must never slip: the destructive step is gated, and the read-only step
really is read-only. On Windows the script is also parsed by PowerShell itself.
"""
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PS1 = os.path.join(os.path.dirname(HERE), "endpoint", "disk-rescue.ps1")
CMD = os.path.join(os.path.dirname(HERE), "endpoint", "disk-rescue.cmd")


def text(path):
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class Shipped(unittest.TestCase):
    def test_both_files_exist(self):
        self.assertTrue(os.path.isfile(PS1))
        self.assertTrue(os.path.isfile(CMD))

    def test_the_launcher_asks_for_administrator_itself(self):
        c = text(CMD)
        self.assertIn("RunAs", c)
        self.assertIn("ExecutionPolicy Bypass", c)
        self.assertIn("%~dp0", c)          # runs from wherever the pen drive is mounted


class Guards(unittest.TestCase):
    def setUp(self):
        self.s = text(PS1)

    def test_destructive_step_needs_the_serial_typed_back(self):
        fn = self.s[self.s.index("function Make-Usable"):self.s.index("function Pick-Disk")]
        self.assertIn("$typed -ne $disk.Serial", fn)
        # the wipe must sit after that check, never before it
        self.assertLess(fn.index("$typed -ne $disk.Serial"), fn.index("clean all"))
        self.assertLess(fn.index("$typed -ne $disk.Serial"), fn.index("Clear-Disk"))

    def test_it_refuses_the_disk_windows_runs_from(self):
        fn = self.s[self.s.index("function Make-Usable"):self.s.index("function Pick-Disk")]
        self.assertIn("$disk.Protected", fn)
        self.assertLess(fn.index("$disk.Protected"), fn.index("$typed"))

    def test_it_refuses_a_disk_with_no_serial_or_no_size(self):
        fn = self.s[self.s.index("function Make-Usable"):self.s.index("function Pick-Disk")]
        self.assertIn("-not $disk.Serial", fn)
        self.assertIn("$disk.SizeGB -le 0", fn)

    def test_looking_at_the_disks_writes_nothing(self):
        fn = self.s[self.s.index("function Show-Disks"):self.s.index("function Invoke-Revive")]
        for bad in ("Clear-Disk", "Format-Volume", "Initialize-Disk", "New-Partition", "Remove-",
                    "clean", "Set-Disk"):
            self.assertNotIn(bad, fn)

    def test_the_imager_opens_the_disk_read_only(self):
        fn = self.s[self.s.index("function Save-Image"):self.s.index("function Make-Usable")]
        self.assertIn('"Open", "Read", "ReadWrite"', fn)   # FileAccess.Read on the source
        self.assertNotIn("Write(", fn.split("$dst")[0])     # nothing is written before the image file exists

    def test_a_bad_spot_is_retried_small_and_then_filled(self):
        fn = self.s[self.s.index("function Save-Image"):self.s.index("function Make-Usable")]
        self.assertIn("64KB", fn)
        self.assertIn("$bad += $step", fn)
        self.assertIn("$dst.Write($small, 0, $step)", fn)   # the gap is written, so offsets do not shift

    def test_it_says_plainly_when_software_has_run_out(self):
        low = self.s.lower()
        for phrase in ("no software anywhere", "lab", "hdparm", "ddrescue", "warranty"):
            self.assertIn(phrase, low)

    def test_protect_only_switches_on_windows_settings(self):
        fn = self.s[self.s.index("function Protect-Disk"):self.s.index("function Pick-Disk")]
        for bad in ("Clear-Disk", "Format-Volume", "Initialize-Disk", "New-Partition", "clean all",
                    "Remove-Item"):
            self.assertNotIn(bad, fn)
        self.assertIn("Enable-ComputerRestore", fn)

    def test_no_credentials_or_office_addresses_leaked_into_it(self):
        self.assertNotRegex(self.s, r"192\.168\.\d+\.\d+")
        self.assertNotRegex(self.s, r"(?i)password\s*=")


class Parses(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "PowerShell parse check runs on Windows")
    def test_powershell_parses_it(self):
        cmd = ("$e=$null; [System.Management.Automation.Language.Parser]::ParseFile("
               f"'{PS1}',[ref]$null,[ref]$e) > $null; if($e){{$e | ForEach-Object {{ $_.Message }}}}")
        r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                           capture_output=True, text=True, timeout=120)
        self.assertEqual((r.stdout or "").strip(), "", r.stdout)




class IncidentCheck(unittest.TestCase):
    """The read-only check run from a pen drive on a PC that is off the network (Rakesh, 1 Dec: he could
    not copy commands onto the PC without the network he had just been told to unplug)."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-incident-check.ps1"), encoding="utf-8") as f:
            self.s = f.read()

    def test_it_changes_nothing(self):
        for bad in ("Remove-Item", "Stop-Process", "Set-ItemProperty", "New-Item", "Clear-",
                    "Unregister-ScheduledTask", "Set-Service", "Format-Volume"):
            self.assertNotIn(bad, self.s)

    def test_it_looks_in_the_places_that_mattered(self):
        for place in ("__EventFilter", "CommandLineEventConsumer", "ScheduledTask", "Win32_Service",
                      "CurrentVersion\\Run", "StartUp", "Get-NetTCPConnection", "ExclusionPath"):
            self.assertIn(place, self.s)

    def test_it_flags_a_running_program_whose_file_is_gone(self):
        self.assertIn("THE FILE IS GONE FROM DISK", self.s)
        self.assertIn("Test-Path -LiteralPath $p.ExecutablePath", self.s)

    def test_it_saves_a_file_to_carry_back(self):
        self.assertIn("Set-Content -LiteralPath $out", self.s)
        self.assertIn("$PSScriptRoot", self.s)      # next to itself on the pen drive, not on the sick PC

    def test_the_launcher_elevates_and_runs_from_the_pen_drive(self):
        with open(os.path.join(self.d, "nd-incident-check.cmd"), encoding="utf-8") as f:
            c = f.read()
        self.assertIn("RunAs", c)
        self.assertIn("%~dp0nd-incident-check.ps1", c)

    def test_the_update_script_prefers_the_pen_drive_then_the_share(self):
        with open(os.path.join(self.d, "update-agent-now.cmd"), encoding="utf-8") as f:
            c = f.read()
        self.assertIn("agent-dist", c)
        self.assertIn('if exist "%~dp0networkdoctor-agent.ps1" set "SRC=%~dp0"', c)
        self.assertLess(c.index("schtasks /End"), c.index("copy /Y"))
        self.assertIn("schtasks /Run", c)


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (Shipped, Guards, Parses, IncidentCheck):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()
