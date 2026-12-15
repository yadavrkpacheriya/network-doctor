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

    def test_it_collects_what_answers_the_anti_virus_question(self):
        # "how did it bypass Sophos" has a small number of possible answers; each leaves its own trace
        for trace in ("Sophos services", "Exclusions", "SophosTamperProtection", "AutoUpdate",
                      "AMSI\\Providers", "Get-MpComputerStatus", "ExclusionPath"):
            self.assertIn(trace, self.s)

    def test_it_collects_where_it_came_from(self):
        for trace in ("Prefetch", "Zone.Identifier", "Downloads", "Id=4688"):
            self.assertIn(trace, self.s)

    def test_one_file_per_pc_added_to_each_run(self):
        # Rakesh asked three times: one PC, one file, every run kept in it
        self.assertIn('"NetworkDoctor-" + $env:COMPUTERNAME', self.s)
        self.assertIn("Add-Content -LiteralPath $try", self.s)
        self.assertNotIn('"incident-" + $env:COMPUTERNAME + "-"', self.s)

    def test_it_saves_a_file_to_carry_back(self):
        self.assertIn("$PSScriptRoot", self.s)      # next to itself on the pen drive, not on the sick PC

    def test_a_write_protected_pen_drive_is_never_reported_as_saved(self):
        # it used to print "Saved to..." whether or not the write worked, because errors were suppressed
        self.assertIn("-ErrorAction Stop", self.s)
        self.assertIn("Test-Path -LiteralPath $try", self.s)
        self.assertIn("COULD NOT SAVE THE REPORT", self.s)
        self.assertIn('GetFolderPath("Desktop")', self.s)      # falls back before giving up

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




class BreachFix(unittest.TestCase):
    """The pen-drive fix for the 1 Dec intrusion. It changes a PC, so its limits are the tests."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-breach-fix.ps1"), encoding="utf-8") as f:
            self.s = f.read()

    def test_it_never_uses_the_reserved_pid_variable(self):
        # $Pid is PowerShell's own; assigning it makes the script fail the moment it starts
        self.assertNotRegex(self.s, r"param\([^)]*\$Pid\b")
        self.assertIn("$TargetPid", self.s)

    def test_no_file_is_deleted_only_moved_to_quarantine(self):
        # Files are only ever moved. The one Remove-Item is a REGISTRY key, and only after reg export.
        for line in self.s.splitlines():
            if "Remove-Item " in line and not line.strip().startswith("#"):
                self.assertIn("PSPath", line, f"a file deletion slipped in: {line.strip()}")
        self.assertIn("Move-Item -LiteralPath", self.s)
        self.assertIn("quarantine", self.s)

    def test_a_registry_key_is_exported_before_it_is_removed(self):
        step = self.s[self.s.index("6 of 7 -"):]
        self.assertLess(step.index("reg export"), step.index("Remove-Item -Path $sub.PSPath"))
        self.assertIn('U ("reg import', step)

    def test_windows_and_program_files_are_refused(self):
        self.assertIn("function Never-Touch", self.s)
        self.assertIn(r"^[A-Za-z]:\\Windows\\", self.s)
        self.assertIn("Program Files", self.s)
        body = self.s[self.s.index("foreach ($f in $folders) {", self.s.index("5 of 7")):]
        self.assertIn("REFUSING to touch", body[:400])

    def test_it_only_looks_inside_the_places_a_dropper_uses(self):
        safe = self.s[self.s.index("$SAFE = @("):self.s.index("function In-Scope")]
        for place in ("ProgramData", "LOCALAPPDATA", "APPDATA", "TEMP", "Users\\Public"):
            self.assertIn(place, safe)

    def test_it_asks_before_changing_anything(self):
        ask = self.s.index('Read-Host "  Type YES to go ahead"')
        for change in ("Stop-Process -Id $b.Pid", "Unregister-ScheduledTask", "sc.exe delete",
                       "Remove-ItemProperty", "Move-Item -LiteralPath $f.FullName"):
            self.assertLess(ask, self.s.index(change), f"{change} runs before the question")

    def test_a_plan_run_changes_nothing(self):
        self.assertIn("if ($WhatIf)", self.s)
        plan = self.s.index("-WhatIf: stopping here")
        self.assertLess(plan, self.s.index("netsh advfirewall firewall add rule"))

    def test_it_cuts_the_connection_before_it_stops_the_process(self):
        self.assertLess(self.s.index("3 of 7 - blocking"), self.s.index("4 of 7 - stopping"))

    def test_the_fix_also_checks_its_report_really_saved(self):
        self.assertIn("function Save-Beside", self.s)
        self.assertIn("COULD NOT SAVE THE UNDO FILE", self.s)
        self.assertNotIn("Set-Content -LiteralPath $report", self.s)   # every exit path, not just the last
        self.assertLess(self.s.index("function Save-Beside"), self.s.index("[void](Save-Beside"))
        # every exit path, not only the last one: an unchecked Set-Content of the report must not remain
        self.assertNotIn("Set-Content -LiteralPath $report", self.s)
        self.assertLess(self.s.index("function Save-Beside"), self.s.index("[void](Save-Beside"))

    def test_it_writes_an_undo_file(self):
        self.assertIn("undo-", self.s)
        self.assertIn("$u = Save-Beside $undoLines $undo", self.s)
        for restore in ("schtasks /Create", "sc.exe create", "reg add", "Move-Item -LiteralPath `\"$dst`\""):
            self.assertIn(restore, self.s)

    def test_it_admits_what_it_cannot_do(self):
        low = self.s.lower()
        self.assertIn("cannot prove", low)
        self.assertIn("rebuild", low)

    def test_an_empty_environment_variable_cannot_widen_what_it_touches(self):
        # "$env:X + \\*" with X empty matches any UNC path; empties are filtered and have fallbacks
        scope = self.s[self.s.index("$SAFE = @("):self.s.index("function In-Scope")]
        self.assertIn("Where-Object { $_ -and $_ -match", scope)
        self.assertIn('"C:\\ProgramData"', scope)

    def test_its_own_folder_is_never_a_target(self):
        self.assertIn("$OURS", self.s)
        self.assertIn('if ($OURS -and $path -like ($OURS + "\\*")) { return $false }', self.s)

    def test_the_private_network_is_not_blocked_by_accident(self):
        self.assertIn("192\\.168\\.", self.s)       # office addresses are excluded from the firewall block

    def test_the_launcher_offers_a_plan_mode(self):
        with open(os.path.join(self.d, "nd-breach-fix.cmd"), encoding="utf-8") as f:
            c = f.read()
        self.assertIn("/plan", c)
        self.assertIn("-WhatIf", c)

    def test_the_readme_puts_the_check_before_the_fix(self):
        with open(os.path.join(self.d, "README-PENDRIVE.txt"), encoding="utf-8") as f:
            r = f.read()
        self.assertLess(r.index("nd-incident-check.cmd"), r.index("nd-breach-fix.cmd"))
        self.assertIn("UNPLUG THE NETWORK CABLE FIRST", r)




class SingleFileRescue(unittest.TestCase):
    """Rakesh, 1 Dec: "provide me a single cmd which run and do everything at once". One .cmd on the pen
    drive carries both PowerShell scripts inside it."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "NetworkDoctor-Rescue.cmd"), encoding="utf-8") as f:
            self.s = f.read()

    def _payload(self, tag):
        import base64
        b64 = "".join(re.findall(r"^#%s#(.*)$" % tag, self.s, re.M))
        return base64.b64decode(b64).decode("utf-8")

    def test_both_scripts_decode_back_to_the_real_files(self):
        for tag, name in (("CHECK", "nd-incident-check.ps1"), ("FIX", "nd-breach-fix.ps1")):
            with open(os.path.join(self.d, name), encoding="utf-8") as f:
                self.assertEqual(self._payload(tag), f.read(), name)

    def test_it_looks_before_it_plans_and_plans_before_it_acts(self):
        look = self.s.index("STEP 1 of 4")
        plan = self.s.index("STEP 2 of 4")
        act = self.s.index("STEP 3 of 4")
        self.assertLess(look, plan)
        self.assertLess(plan, act)
        self.assertIn("-WhatIf", self.s[plan:act])          # step 2 really is the no-change run
        self.assertNotIn("-WhatIf", self.s[act:self.s.index("STEP 4 of 4")])

    def test_reports_land_beside_the_cmd_not_in_temp(self):
        self.assertIn("%TEMP%\\nd-rescue", self.s)              # the scripts are staged in temp...
        self.assertEqual(self.s.count('-OutDir "%ND_OUT%"'), 3)   # ...but all three runs write beside the .cmd

    def test_the_output_path_has_its_trailing_backslash_stripped(self):
        # "%~dp0" ends in \, and "...\" makes PowerShell treat the closing quote as escaped - the argument
        # is mangled and the report goes nowhere. This is how the first run produced no file at all.
        self.assertIn('set "ND_OUT=%~dp0"', self.s)
        self.assertIn('if "%ND_OUT:~-1%"=="\\" set "ND_OUT=%ND_OUT:~0,-1%"', self.s)
        self.assertNotIn('-OutDir "%~dp0"', self.s)

    def test_it_elevates_and_cleans_up_after_itself(self):
        self.assertIn("RunAs", self.s)
        self.assertIn('del /q "%ND_WORK%\\check.ps1"', self.s)

    def test_the_decoder_sits_after_the_final_exit(self):
        # it used to be possible to fall into :decode; the exit must come first
        label = re.search(r"^:decode\s*$", self.s, re.M)
        self.assertIsNotNone(label)
        self.assertLess(self.s.index("exit /b 0"), label.start())

    def test_it_is_a_windows_batch_file_throughout(self):
        with open(os.path.join(self.d, "NetworkDoctor-Rescue.cmd"), "rb") as f:
            b = f.read()
        self.assertTrue(b.startswith(b"@echo off\r\n"))
        self.assertEqual(b.count(b"\n"), b.count(b"\r\n"))     # no bare LF anywhere
        self.assertLess(max(len(x) for x in b.split(b"\r\n")), 8000)   # cmd's command-line limit

    def test_the_agent_step_uses_no_parenthesised_blocks(self):
        step = self.s[self.s.index("STEP 4 of 4"):self.s.index("exit /b 0")]
        self.assertIn("goto :noagent", step)
        self.assertNotIn("(\r\n", step)      # a quoted ")" inside a block can be mis-parsed by cmd

    def test_it_warns_about_the_network_cable(self):
        self.assertIn("UNPLUG THE NETWORK CABLE", self.s)


class OutDir(unittest.TestCase):
    def test_both_scripts_accept_where_to_write(self):
        d = os.path.dirname(PS1)
        for name in ("nd-incident-check.ps1", "nd-breach-fix.ps1"):
            with open(os.path.join(d, name), encoding="utf-8") as f:
                s = f.read()
            self.assertIn("$OutDir", s, name)
            self.assertIn('if (-not $OutDir) { $OutDir = $PSScriptRoot }', s, name)




class ProtectedFromItself(unittest.TestCase):
    """1 Dec, RAHUL-ACCOUNTS: the fix removed WinDefend, WdNisSvc and MDCoreSvc, because Defender's platform
    binaries live under C:\\ProgramData\\Microsoft\\Windows Defender\\ and the only exclusions were C:\\Windows
    and C:\\Program Files. "Not in C:\\Windows" is not the same as "not part of Windows". It also removed
    Opera's own updater because the task rule matched anything under AppData."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-breach-fix.ps1"), encoding="utf-8") as f:
            self.s = f.read()

    def test_defender_sophos_and_our_own_folders_are_refused_by_path(self):
        prot = self.s[self.s.index("$PROTECTED = @("):self.s.index("$PROTECTED_NAMES")]
        for place in ("ProgramData\\\\Microsoft", "ProgramData\\\\Sophos", "Package Cache",
                      "ProgramData\\\\NetworkDoctor", "Opera"):
            self.assertIn(place, prot)

    def test_security_services_are_refused_by_name_too(self):
        names = self.s[self.s.index("$PROTECTED_NAMES = @("):self.s.index("function Never-Touch")]
        for n in ("windefend", "wdnissvc", "mdcoresvc", "sophos", "securityhealthservice",
                  "trustedinstaller"):
            self.assertIn(n, names)

    def test_a_service_must_look_planted_to_qualify(self):
        svc = self.s[self.s.index("$svcs = @("):self.s.index("foreach ($s in $svcs)")]
        self.assertIn("Protected-Name", svc)
        self.assertIn("Looks-Planted", svc)


    def test_the_folder_sweep_only_acts_on_a_dropper_name(self):
        # It asked Looks-Planted about "x.exe", a file that never exists, so every folder came back
        # "planted". Then the replacement judged folders by unsigned contents, which took CamScanner and
        # the FanAir app on BRIJESH. Now: the name, and nothing else.
        sweep = self.s[self.s.index("$folders += @(Get-ChildItem $root"):self.s.index("$folders = @($folders")]
        self.assertNotIn('Join-Path $_.FullName "x.exe"', sweep)
        self.assertNotIn("Get-AuthenticodeSignature", sweep)
        self.assertIn("[0-9a-f]{8}", sweep)
        self.assertIn("Never-Touch", sweep)

    def test_the_sweep_checks_protection_before_anything_else(self):
        sweep = self.s[self.s.index("$folders += @(Get-ChildItem $root"):self.s.index("$folders = @($folders")]
        self.assertLess(sweep.index("Never-Touch"), sweep.index("[0-9a-f]{8}"))

    def test_registry_and_firewall_entries_are_exported_before_removal(self):
        step = self.s[self.s.index("6 of 7 -"):self.s.index("7 of 7 -")]
        self.assertIn("reg export", step)
        self.assertIn("reg import", step)                         # the undo line
        self.assertIn("Remove-ItemProperty", step)
        self.assertIn("Remove-NetFirewallRule", step)
        self.assertLess(step.index("reg export"), step.index("Remove-Item -Path $sub.PSPath"))

    def test_registry_matching_uses_only_names_already_identified(self):
        step = self.s[self.s.index("6 of 7 -"):self.s.index("7 of 7 -")]
        self.assertIn("$needles", step)
        self.assertIn("$_.Length -gt 5", step)      # no short strings that would match half the registry
        self.assertIn("Never-Touch", step)

    def test_an_empty_path_is_refused_rather_than_allowed(self):
        self.assertIn("if (-not $path) { return $true }", self.s)




class EvidenceCollector(unittest.TestCase):
    """One pen-drive file that gathers the dated record and the local traces into one report to send on.
    Rakesh, 1 Dec: "which can get everything at once and make a file at same folder"."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-evidence.ps1"), encoding="utf-8") as f:
            self.ps = f.read()
        with open(os.path.join(self.d, "NetworkDoctor-Evidence.cmd"), encoding="utf-8") as f:
            self.cmd = f.read()

    def test_it_changes_nothing(self):
        for bad in ("Remove-Item", "Stop-Process", "Set-ItemProperty", "Unregister-", "sc.exe delete",
                    "Move-Item", "netsh advfirewall"):
            self.assertNotIn(bad, self.ps)

    def test_it_reads_the_agents_own_month_files(self):
        self.assertIn('conn-$Pc-*.csv', self.ps)
        self.assertIn("central.txt", self.ps)          # finds the share without being told
        self.assertIn("Import-Csv", self.ps)

    def test_it_summarises_and_also_keeps_every_line(self):
        self.assertIn("Group-Object process, remote_ip, remote_port", self.ps)
        self.assertIn("-- By day", self.ps)
        self.assertIn("this is the evidence", self.ps)

    def test_it_learns_new_names_from_quarantine(self):
        # so it keeps working for the next one without being edited
        self.assertIn("$quarRoot", self.ps)
        self.assertIn("$SUSPECT += $n", self.ps)

    def test_it_does_not_learn_a_date_as_a_suspect_name(self):
        # the quarantine folders are named 20261201-1400; that matched dates inside unrelated filenames
        self.assertIn("$n -notmatch '^\\d+$'", self.ps)

    def test_it_states_that_byte_counts_do_not_exist(self):
        low = self.ps.lower()
        self.assertIn("never how many bytes", low)
        self.assertIn("sophos central", low)

    def test_it_checks_the_report_really_saved(self):
        self.assertIn("-ErrorAction Stop", self.ps)
        self.assertIn("COULD NOT SAVE", self.ps)
        self.assertIn('GetFolderPath("Desktop")', self.ps)

    def test_the_payload_decodes_back_to_the_script(self):
        import base64
        b64 = "".join(re.findall(r"^#EVID#(.*)$", self.cmd, re.M))
        self.assertEqual(base64.b64decode(b64).decode("utf-8"), self.ps)

    def test_the_launcher_strips_the_trailing_backslash(self):
        self.assertIn('if "%ND_OUT:~-1%"=="\\" set "ND_OUT=%ND_OUT:~0,-1%"', self.cmd)
        self.assertIn('-OutDir "%ND_OUT%"', self.cmd)
        self.assertNotIn('-OutDir "%~dp0"', self.cmd)

    def test_it_is_crlf_and_the_decoder_follows_the_final_exit(self):
        with open(os.path.join(self.d, "NetworkDoctor-Evidence.cmd"), "rb") as f:
            b = f.read()
        self.assertEqual(b.count(b"\n"), b.count(b"\r\n"))
        label = re.search(r"^:decode\s*$", self.cmd, re.M)
        self.assertIsNotNone(label)
        self.assertLess(self.cmd.index("exit /b 0"), label.start())




class AllInOne(unittest.TestCase):
    """One file for every PC: evidence, check, plan, remove, agent. Rakesh, 1 Dec: "a single file that can
    do everything with evidence etc so that now I can run directly on second pc"."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "NetworkDoctor-All.cmd"), encoding="utf-8") as f:
            self.s = f.read()

    def test_all_three_scripts_decode_back_to_the_real_files(self):
        import base64
        for tag, name in (("EVID", "nd-evidence.ps1"), ("CHECK", "nd-incident-check.ps1"),
                          ("FIX", "nd-breach-fix.ps1")):
            b64 = "".join(re.findall(r"^#%s#(.*)$" % tag, self.s, re.M))
            with open(os.path.join(self.d, name), encoding="utf-8") as f:
                self.assertEqual(base64.b64decode(b64).decode("utf-8"), f.read(), name)

    def test_everything_read_only_happens_before_anything_that_changes(self):
        order = [self.s.index("STEP %d of 5" % n) for n in range(1, 6)]
        self.assertEqual(order, sorted(order))
        # the plan run carries -WhatIf; the removal run does not
        plan = self.s.index("STEP 3 of 5")
        remove = self.s.index("STEP 4 of 5")
        agent = self.s.index("STEP 5 of 5")
        self.assertIn("-WhatIf", self.s[plan:remove])
        self.assertNotIn("-WhatIf", self.s[remove:agent])

    def test_every_run_writes_beside_the_cmd(self):
        self.assertEqual(self.s.count('-OutDir "%ND_OUT%"'), 4)
        self.assertIn('if "%ND_OUT:~-1%"=="\\" set "ND_OUT=%ND_OUT:~0,-1%"', self.s)
        self.assertNotIn('-OutDir "%~dp0"', self.s)

    def test_it_says_it_is_safe_on_a_clean_pc(self):
        self.assertIn("Safe to run on every PC", self.s)
        self.assertIn("UNPLUG THE NETWORK CABLE FIRST", self.s)

    def test_it_says_so_when_it_cannot_unpack_itself(self):
        # one office PC ran the .cmd and nothing happened: certutil could not write the scripts and the
        # launcher went on regardless, handing PowerShell files that were not there
        self.assertIn("goto :nodecode", self.s)
        self.assertIn("COULD NOT UNPACK THE TOOLS ON THIS PC", self.s)
        self.assertLess(self.s.index(":nodecode"), self.s.index("STEP 1 of 5"))
        self.assertIn("exit /b 1", self.s)

    def test_it_cleans_up_its_staged_scripts(self):
        self.assertIn('del /q "%ND_WORK%\\evidence.ps1"', self.s)

    def test_the_agent_step_uses_goto_not_blocks(self):
        step = self.s[self.s.index("STEP 5 of 5"):self.s.index("exit /b 0")]
        self.assertIn("goto :noagent", step)
        self.assertNotIn("(\r\n", step)

    def test_it_is_crlf_with_no_line_near_the_cmd_limit(self):
        with open(os.path.join(self.d, "NetworkDoctor-All.cmd"), "rb") as f:
            b = f.read()
        self.assertEqual(b.count(b"\n"), b.count(b"\r\n"))
        self.assertLess(max(len(x) for x in b.split(b"\r\n")), 8000)




class FourOfficePcs(unittest.TestCase):
    """1 Dec, the first run across MUKESH-DESIGN, PPC, DESKTOP-M4QT7AO and FANAIR listed Autodesk Genuine
    Service, Lenovo Service Bridge, Windows' own DismHost, the Microsoft Edge updater and the installer
    cache as suspect. Nothing was removed - none of them was approved - but every one of those was my bug."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-breach-fix.ps1"), encoding="utf-8") as f:
            self.s = f.read()

    def test_a_running_program_must_also_look_planted(self):
        # the process list applied no evidence test at all - being in AppData was treated as enough
        blk = self.s[self.s.index("foreach ($p in @(Get-CimInstance Win32_Process))"):
                     self.s.index("foreach ($pidWanted in $TargetPid)")]
        self.assertIn("if (-not (Looks-Planted $exe)) { continue }", blk)

    def test_the_installer_cache_is_protected_under_appdata_too(self):
        prot = self.s[self.s.index("$PROTECTED = @("):self.s.index("$PROTECTED_NAMES")]
        self.assertIn("AppData\\\\Local\\\\Package Cache", prot)

    def test_the_edge_updater_folder_matches(self):
        prot = self.s[self.s.index("$PROTECTED = @("):self.s.index("$PROTECTED_NAMES")]
        self.assertIn("EdgeUpdate", prot)      # 'Edge\\' did not match 'EdgeUpdate\\'

    def test_vendor_folders_under_programs_are_protected(self):
        prot = self.s[self.s.index("$PROTECTED = @("):self.s.index("$PROTECTED_NAMES")]
        for vendor in ("Autodesk", "Lenovo"):
            self.assertIn(vendor, prot)

    def test_every_user_profile_is_in_scope_not_only_the_current_one(self):
        fn = self.s[self.s.index("function In-Scope"):self.s.index("# 1 Dec, learnt the hard way")]
        self.assertIn("Users\\\\[^\\\\]+\\\\AppData", fn)




class PlainVersion(unittest.TestCase):
    """FANAIR (Sophos Intercept X) would not run the packed .cmd. The answer is not to find a way past the
    anti-virus - it is to ship a version with nothing packed inside, so the product can read every script
    before it runs."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-all-plain.cmd"), encoding="utf-8") as f:
            self.s = f.read()

    def test_nothing_is_packed_inside_it(self):
        self.assertNotIn("certutil", self.s)
        self.assertNotIn("FromBase64String", self.s)
        self.assertNotIn(":decode", self.s)

    def test_it_runs_the_scripts_that_sit_beside_it(self):
        for name in ("nd-evidence.ps1", "nd-incident-check.ps1", "nd-breach-fix.ps1"):
            self.assertIn(name, self.s)
            self.assertTrue(os.path.isfile(os.path.join(self.d, name)), name)

    def test_it_stops_if_a_script_is_missing(self):
        self.assertIn("goto :missing", self.s)
        self.assertIn("All four must be together", self.s)

    def test_same_safe_order_as_the_packed_one(self):
        order = [self.s.index("STEP %d of 5" % n) for n in range(1, 6)]
        self.assertEqual(order, sorted(order))
        self.assertIn("-WhatIf", self.s[self.s.index("STEP 3 of 5"):self.s.index("STEP 4 of 5")])
        self.assertNotIn("-WhatIf", self.s[self.s.index("STEP 4 of 5"):self.s.index("STEP 5 of 5")])

    def test_reports_land_beside_the_cmd(self):
        self.assertIn('if "%ND_OUT:~-1%"=="\\" set "ND_OUT=%ND_OUT:~0,-1%"', self.s)
        self.assertEqual(self.s.count('-OutDir "%ND_OUT%"'), 4)

    def test_the_evidence_pair_exists_too(self):
        with open(os.path.join(self.d, "nd-evidence.cmd"), encoding="utf-8") as f:
            c = f.read()
        self.assertIn("nd-evidence.ps1", c)
        self.assertNotIn("certutil", c)




class HeadersActuallyPrint(unittest.TestCase):
    """Every section header was missing from every report ever produced: the helper was called H, and
    PowerShell resolves ALIASES before functions - H is the built-in alias for Get-History. Each call threw
    "Cannot bind parameter 'Id'" into a suppressed error stream and wrote nothing. Found 1 Dec from
    MUKESH-DESIGN's report, which jumped straight from the header block to the findings."""

    SCRIPTS = ("nd-incident-check.ps1", "nd-evidence.ps1", "nd-breach-fix.ps1")
    # names PowerShell already uses as aliases - a header helper must not be called any of these
    # verified with Get-Alias: these resolve to cmdlets in Windows PowerShell and/or pwsh. "w" does not,
    # which is why the W helper has always worked while H never did.
    ALIASES = {"h", "r", "gc", "cd", "pwd", "ft", "fl", "ls", "cp", "mv", "rm", "ps",
               "gi", "si", "gp", "sp", "gl", "sl", "ni", "ri", "cat", "cls", "echo"}

    def test_no_script_defines_a_function_whose_name_is_an_alias(self):
        d = os.path.dirname(PS1)
        for name in self.SCRIPTS:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                s = f.read()
            for fn in re.findall(r"^function\s+([A-Za-z][A-Za-z0-9_-]*)\s*\(", s, re.M):
                self.assertNotIn(fn.lower(), self.ALIASES,
                                 f"{name} defines function {fn}, which PowerShell resolves as an alias")

    def test_the_headers_are_called_through_the_renamed_helper(self):
        d = os.path.dirname(PS1)
        for name in self.SCRIPTS:
            with open(os.path.join(d, name), encoding="utf-8") as f:
                s = f.read()
            self.assertIn("function Section(", s, name)
            self.assertNotRegex(s, r"(?m)^\s*H \"", name)


class SaveNeverLosesThePrimaryPath(unittest.TestCase):
    """The four fallback paths were built in one array expression. On a host where Desktop cannot be
    resolved, Join-Path threw and discarded the whole list - so nothing was written at all, including to the
    folder that was perfectly writable."""

    def test_candidates_are_built_one_at_a_time(self):
        d = os.path.dirname(PS1)
        for name in ("nd-incident-check.ps1", "nd-breach-fix.ps1"):
            with open(os.path.join(d, name), encoding="utf-8") as f:
                s = f.read()
            self.assertIn("$cands = @()", s, name)
            self.assertIn("try { $cands += (Join-Path $d $leaf) } catch {}", s, name)
            self.assertNotIn("(Join-Path ([Environment]::GetFolderPath(\"Desktop\")) (Split-Path", s, name)


class AgentGetsInstalledNotJustUpdated(unittest.TestCase):
    """Rakesh ran the tools on 4-5 PCs and none of them ended up with the agent or the "Fix my PC" button:
    step 5 updated an existing agent and did nothing at all when there was none."""

    def test_the_plain_launcher_installs_when_there_is_no_agent(self):
        d = os.path.dirname(PS1)
        with open(os.path.join(d, "nd-all-plain.cmd"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn('schtasks /Query /TN "NetworkDoctor Agent"', s)
        self.assertIn("goto :agentupdate", s)
        self.assertIn('call "%~dp0install-agent.cmd"', s)
        self.assertIn("goto :noinstaller", s)
        self.assertLess(s.index("schtasks /Query"), s.index("call \"%~dp0install-agent.cmd\""))

    def test_the_packed_launcher_does_the_same(self):
        d = os.path.dirname(PS1)
        with open(os.path.join(d, "NetworkDoctor-All.cmd"), encoding="utf-8") as f:
            s = f.read()
        self.assertIn('schtasks /Query /TN "NetworkDoctor Agent"', s)
        self.assertIn('call "%~dp0install-agent.cmd"', s)




class BrijeshFalsePositives(unittest.TestCase):
    """1 Dec, BRIJESH: the fix was approved and quarantined Firefox's updater folder, a codec pack,
    CamScanner and Rakesh's OWN FanAir app, stopped Microsoft PowerToys and removed two installer records.
    Every one of those was wrong, and one rule caused most of it."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "nd-breach-fix.ps1"), encoding="utf-8") as f:
            self.s = f.read()

    def test_the_unsigned_contents_rule_is_gone(self):
        sweep = self.s[self.s.index("$folders += @(Get-ChildItem $root"):self.s.index("$folders = @($folders")]
        self.assertNotIn("Get-AuthenticodeSignature", sweep)
        self.assertIn("return $false", sweep)
        self.assertNotIn("return $true\n    })", sweep + "    })")

    def test_a_folder_windows_calls_an_installed_program_is_left_alone(self):
        self.assertIn("$installed", self.s)
        self.assertIn("InstallLocation", self.s)
        self.assertIn("Windows lists it as an installed program", self.s)

    def test_looks_planted_fails_closed_on_the_signature_check(self):
        fn = self.s[self.s.index("function Looks-Planted"):self.s.index("function Protected-Name")]
        self.assertIn("catch { return $false }", fn)
        self.assertIn('if (-not $st) { return $false }', fn)
        self.assertIn('NotSigned', fn)
        self.assertNotIn('if ("$sig" -ne "Valid") { return $true }', fn)

    def test_firefoxs_updater_folder_is_protected_by_name(self):
        prot = self.s[self.s.index("$PROTECTED = @("):self.s.index("$PROTECTED_NAMES")]
        self.assertIn("Mozilla-1de4eec8-1241-4177-a864-e594e8d1fb38", prot)
        self.assertIn("PowerToys", prot)




class TrulyOneFile(unittest.TestCase):
    """Rakesh asked four times. NetworkDoctor.cmd is a batch/PowerShell hybrid: cmd reads the first lines,
    PowerShell sees them as a comment, and every line of every script is plain readable text - so there is
    one file, and an endpoint product can still scan all of it. No base64, no certutil."""

    def setUp(self):
        self.d = os.path.dirname(PS1)
        with open(os.path.join(self.d, "NetworkDoctor.cmd"), encoding="utf-8") as f:
            self.s = f.read()

    def test_nothing_is_encoded_or_unpacked(self):
        # "certutil" appears once as a STRING the check looks for in suspicious scheduled tasks; what must
        # not appear is this file calling it to unpack itself.
        self.assertNotIn("certutil -f -decode", self.s)
        self.assertNotIn("certutil -decode", self.s)
        self.assertNotIn("FromBase64String", self.s)
        self.assertNotIn("-EncodedCommand", self.s)
        self.assertNotIn(":decode", self.s)

    def test_the_hybrid_header_works_for_both_interpreters(self):
        self.assertTrue(self.s.startswith("<# : "))      # cmd sees a label, PowerShell a comment block
        head = self.s[:self.s.index("#>")]
        self.assertIn("@echo off", head)
        self.assertIn("RunAs", head)
        self.assertIn("ScriptBlock]::Create", head)

    def test_it_carries_all_three_scripts_verbatim(self):
        for var, name in (("NdEvidence", "nd-evidence.ps1"), ("NdCheck", "nd-incident-check.ps1"),
                          ("NdFix", "nd-breach-fix.ps1")):
            with open(os.path.join(self.d, name), encoding="utf-8") as f:
                body = f.read()
            self.assertIn("$%s = @'" % var, self.s)
            self.assertIn(body.strip()[:200], self.s, name)

    def test_the_five_steps_run_in_the_safe_order(self):
        order = [self.s.index("Banner %d " % n) for n in range(1, 6)]
        self.assertEqual(order, sorted(order))
        self.assertIn('Run "fix.ps1" "-WhatIf"', self.s)      # plan before removal
        self.assertLess(self.s.index('Run "fix.ps1" "-WhatIf"'), self.s.rindex('Run "fix.ps1"'))

    def test_it_uses_whichever_powershell_exists(self):
        self.assertIn("Get-Command powershell", self.s)
        self.assertIn("Get-Command pwsh", self.s)
        self.assertNotIn("& powershell @a", self.s)

    def test_it_installs_the_agent_when_there_is_none(self):
        self.assertIn('schtasks /Query /TN "NetworkDoctor Agent"', self.s)
        self.assertIn("install-agent.cmd", self.s)

    def test_a_plain_double_click_goes_unattended_by_itself(self):
        # He has 23 PCs. Typing a switch in the right folder is one more thing to get wrong - the error he
        # actually hit was running it from System32.
        self.assertIn("choice /C AS /T 10 /D A", self.s)
        self.assertIn("start unattended (default)", self.s)
        self.assertIn('if errorlevel 2 (set "NDMODE=") else (set "NDMODE=/auto")', self.s)

    def test_the_switch_survives_the_administrator_prompt(self):
        head = self.s[:self.s.index("#>")]
        self.assertIn("-ArgumentList '%~1' -Verb RunAs", head)

    def test_auto_mode_removes_less_than_a_person_would_approve(self):
        # 23 PCs cannot each have someone standing over them. /auto acts only on the shape we have never
        # been wrong about, and leaves everything else reported but untouched.
        self.assertIn('$auto = ($Mode -eq "/auto")', self.s)
        self.assertIn('Run "fix.ps1" $(if ($auto) { "-Yes" }', self.s)
        d = os.path.dirname(PS1)
        with open(os.path.join(d, "nd-breach-fix.ps1"), encoding="utf-8") as f:
            fix = f.read()
        self.assertIn("if ($Yes) {", fix)
        self.assertIn("UNATTENDED: acting only on what is certain", fix)
        self.assertIn("LEFT ALONE for you to look at", fix)
        # the certain set: a dropper-named folder, or a program whose file is gone
        auto = fix[fix.index("if ($Yes) {"):fix.index("} else {", fix.index("if ($Yes) {"))]
        self.assertIn("$_.Gone", auto)
        self.assertIn("[0-9a-f]{8}", auto)
        self.assertNotIn("Get-AuthenticodeSignature", auto)

    def test_it_names_the_one_file_to_send(self):
        self.assertIn('"NetworkDoctor-" + $env:COMPUTERNAME + ".txt"', self.s)
        self.assertIn("ONE file to send", self.s)


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (Shipped, Guards, Parses, IncidentCheck, BreachFix, SingleFileRescue, OutDir,
              ProtectedFromItself, EvidenceCollector, AllInOne, FourOfficePcs, PlainVersion,
              HeadersActuallyPrint, SaveNeverLosesThePrimaryPath, AgentGetsInstalledNotJustUpdated,
              BrijeshFalsePositives, TrulyOneFile):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()


class OneFileSetupMakesTheDesktopButton(unittest.TestCase):
    """Rakesh, 1 Dec: ran Setup-NetworkDoctor-agent-2.3.0.cmd - it finished, but there was no
    "Fix my PC" icon on the Desktop and the window showed a frozen list with no movement.
    install-agent.cmd always made the button; the one-file setup never did."""

    def setUp(self):
        import nd_deploy
        self.t = nd_deploy.enabler_script(r"\\192.168.0.70\Software", "secret")

    def test_creates_the_fix_my_pc_desktop_shortcut(self):
        self.assertIn("Fix my PC.lnk", self.t)
        self.assertIn(r"$s.TargetPath='%ND%\fix-launch.cmd'", self.t)
        self.assertIn("shell32.dll,222", self.t)

    def test_shortcut_is_only_made_when_the_target_exists(self):
        line = [l for l in self.t.split("\r\n") if "Fix my PC.lnk" in l and not l.startswith("echo")][0]
        self.assertTrue(line.startswith(r'if exist "%ND%\fix-launch.cmd"'), line[:60])

    def test_ordinary_users_may_start_the_fix_task(self):
        self.assertIn("SetSecurityDescriptor", self.t)
        self.assertIn("(A;;GRGX;;;AU)", self.t)

    def test_every_step_prints_a_numbered_line_so_the_window_moves(self):
        steps = [l for l in self.t.split("\r\n") if l.startswith("echo   [")]
        self.assertEqual(len(steps), 7, steps)
        for i, l in enumerate(steps, 1):
            self.assertTrue(l.startswith("echo   [%d/7] " % i), l)

    def test_quotes_stay_balanced_on_every_line(self):
        for l in self.t.split("\r\n"):
            self.assertEqual(l.count('"') % 2, 0, l[:120])

    def test_the_single_file_version_carries_the_button_too(self):
        import nd_deploy
        one = nd_deploy.single_file_enabler(r"\\192.168.0.70\Software", "# agent", "@echo off",
                                            "secret", agent_version="2.3.1")
        self.assertIn("Fix my PC.lnk", one)


class AgentPutsTheButtonBackItself(unittest.TestCase):
    """A PC on 2.3.0 self-updates the agent but never re-runs the setup, so the Desktop button
    fix would never reach it. Self-Heal restores it on the running PC instead."""

    def setUp(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                        encoding="utf-8").read()
        self.heal = self.ps1.split("function Self-Heal {", 1)[1].split("\nfunction ", 1)[0]

    def test_self_heal_creates_the_desktop_shortcut(self):
        self.assertIn("'Fix my PC.lnk'", self.heal)
        self.assertIn("shell32.dll,222", self.heal)

    def test_self_heal_grants_users_the_right_to_start_the_fix_task(self):
        self.assertIn("GRGX;;;AU", self.heal)

    def test_it_only_acts_when_something_is_missing(self):
        # a healthy PC must not rewrite the shortcut or the ACL every 60 seconds
        self.assertIn("if (-not (Test-Path -LiteralPath $lnk))", self.heal)
        self.assertIn("-notmatch 'GRGX;;;AU'", self.heal)

    def test_the_task_folder_is_the_root_not_an_escaped_pair(self):
        self.assertIn("GetFolder('\\')", self.heal)

    def test_no_shortcut_without_a_target(self):
        self.assertIn('if (Test-Path -LiteralPath $fixCmd) {', self.heal)


class PublishingNeverDependsOnOneBlankSetting(unittest.TestCase):
    """Rakesh, 1 Dec: 9 agents reporting, agent-dist missing from the share, RAHUL-ACCOUNTS stuck on
    2.2.0. Cause: endpoint_dir was never set, so the app published nothing and no PC could self-update."""

    def test_publish_falls_back_to_central_txt(self):
        import nd_agent, tempfile, os as _os
        d = tempfile.mkdtemp()
        pd = _os.path.join(d, "pd")
        _os.makedirs(_os.path.join(pd, "NetworkDoctor"))
        share = _os.path.join(d, "share")
        _os.makedirs(share)
        with open(_os.path.join(pd, "NetworkDoctor", "central.txt"), "w", encoding="utf-8") as f:
            f.write(share + "\n")
        old = _os.environ.get("ProgramData")
        _os.environ["ProgramData"] = pd
        try:
            self.assertEqual(nd_agent.publish(""), nd_agent.AGENT_VERSION)
        finally:
            if old is None:
                _os.environ.pop("ProgramData", None)
            else:
                _os.environ["ProgramData"] = old
        self.assertTrue(_os.path.exists(_os.path.join(share, "agent-dist", "version.txt")))

    def test_publish_still_returns_none_with_nothing_to_go_on(self):
        import nd_agent, tempfile, os as _os
        old = _os.environ.get("ProgramData")
        _os.environ["ProgramData"] = tempfile.mkdtemp()
        try:
            self.assertIsNone(nd_agent.publish(""))
        finally:
            if old is None:
                _os.environ.pop("ProgramData", None)
            else:
                _os.environ["ProgramData"] = old

    def test_the_app_no_longer_skips_publishing_when_the_setting_is_blank(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertNotIn('if share and getattr(self, "_agent_pub_share"', src)
        self.assertIn('share or "<central>"', src)


class UpdatesNoLongerNeedTheWindowsShare(unittest.TestCase):
    """Rakesh, 1 Dec: the evidence tool run ON RAKESH-IT printed "(cannot reach \\\\RAKESH-IT\\LeakLog)".
    The share has never worked on this network - which is why every agent sat on its installed version.
    Reports already travel over the app's LAN port; updates now travel the same way."""

    def setUp(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                        encoding="utf-8").read()

    def test_the_app_serves_the_agent_files_over_the_lan_port(self):
        src = open("nd_share.py", encoding="utf-8").read()
        self.assertIn('path == "/api/agent-dist"', src)
        self.assertIn("def _agent_dist", src)

    def test_that_route_needs_the_report_key(self):
        # The report KEY authenticates this route (same as a report upload), so LAN and remote (tunnel) agents can
        # both self-update. The key check is the gate; source IP is not (Rakesh, 15 Dec: remote reporting).
        src = open("nd_share.py", encoding="utf-8").read()
        body = src.split("def _agent_dist", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("hmac.compare_digest", body)
        self.assertIn('X-ND-Report', body)

    def test_the_agent_falls_back_to_http_when_the_share_has_no_version(self):
        self.assertIn("return (Update-Over-Http)", self.ps1)

    def test_it_refuses_a_truncated_or_mislabelled_download(self):
        body = self.ps1.split("function Update-Over-Http {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("$body.Length -lt 4000", body)
        self.assertIn("[regex]::Escape($remote)", body)   # the file must really carry that version

    def test_it_does_nothing_without_a_key(self):
        body = self.ps1.split("function Update-Over-Http {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("if (-not $RepKey -or -not $RepUrls) { return $false }", body)


class OneVisibleFolderForEveryReport(unittest.TestCase):
    """Rakesh, 1 Dec: "all reports should be shared in folder just created in downloads folder.
    No leak or anything else folder." """

    def test_the_default_is_downloads_networkdoctor_on_windows(self):
        import nd_endpoint as EP, nd_core
        if not nd_core.IS_WIN:
            self.skipTest("Windows-only path")
        self.assertTrue(EP.reports_dir("").endswith(os.path.join("Downloads", "NetworkDoctor")))

    def test_a_configured_folder_still_wins(self):
        import nd_endpoint as EP
        self.assertEqual(EP.reports_dir(os.path.join("X", "Y")), os.path.join("X", "Y"))

    def test_adopt_moves_report_files_and_leaves_everything_else(self):
        import nd_endpoint as EP, tempfile
        src, dst = tempfile.mkdtemp(), tempfile.mkdtemp()
        for n in ("conn-ABC-202612.csv", "pc-ABC.json", "report-ABC.txt", "notes.docx", "pc-ABC.csv"):
            open(os.path.join(src, n), "w").write("x")
        self.assertEqual(EP.adopt_into(dst, [src]), 3)
        self.assertTrue(os.path.exists(os.path.join(dst, "conn-ABC-202612.csv")))
        self.assertTrue(os.path.exists(os.path.join(src, "notes.docx")))   # untouched
        self.assertTrue(os.path.exists(os.path.join(src, "pc-ABC.csv")))   # wrong shape, untouched

    def test_adopt_never_overwrites_a_newer_copy(self):
        import nd_endpoint as EP, tempfile, time as _t
        src, dst = tempfile.mkdtemp(), tempfile.mkdtemp()
        open(os.path.join(src, "pc-A.json"), "w").write("old")
        _t.sleep(0.01)
        open(os.path.join(dst, "pc-A.json"), "w").write("new")
        self.assertEqual(EP.adopt_into(dst, [src]), 0)
        self.assertEqual(open(os.path.join(dst, "pc-A.json")).read(), "new")

    def test_adopt_is_a_no_op_onto_itself(self):
        import nd_endpoint as EP, tempfile
        d = tempfile.mkdtemp()
        open(os.path.join(d, "pc-A.json"), "w").write("x")
        self.assertEqual(EP.adopt_into(d, [d]), 0)

    def test_drops_are_written_to_that_folder(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("nd_agentdrop.accept(EP.reports_dir(", src)

    def test_the_old_folders_are_still_read(self):
        import nd_endpoint as EP
        dirs = [os.path.normcase(d) for d in EP.default_dirs("")]
        self.assertIn(os.path.normcase(EP.agent_local_dir()), dirs)


class OneCumulativeFilePerPc(unittest.TestCase):
    """Rakesh, 1 Dec: he wants NetworkDoctor-<PC>.txt from every PC, growing with each scan, arriving in his
    one folder by itself - "no need to upload many files again and again for every user"."""

    def setUp(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                        encoding="utf-8").read()

    def test_the_deep_check_ships_with_the_agent(self):
        import nd_agent
        self.assertIn("nd-incident-check.ps1", nd_agent.FILES)

    def test_the_agent_appends_it_on_every_fix_run(self):
        self.assertIn("Write-FullReport -Force", self.ps1)

    def test_and_once_a_day_on_its_own(self):
        self.assertIn("{ Write-FullReport }", self.ps1)
        body = self.ps1.split("function Write-FullReport {", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("AddHours(24)", body)
        self.assertIn("Pc-Is-Idle", body)

    def test_the_stamp_is_written_before_the_work_not_after(self):
        body = self.ps1.split("function Write-FullReport {", 1)[1].split("\nfunction ", 1)[0]
        self.assertLess(body.index("Set-Content -LiteralPath $stamp"), body.index("-File $script"))

    def test_it_is_uploaded_like_any_other_report(self):
        self.assertIn("(report|NetworkDoctor)-.+\\.txt", self.ps1)

    def test_the_app_accepts_that_name(self):
        import nd_agentdrop
        self.assertTrue(nd_agentdrop.valid_name("NetworkDoctor-RAKESH-IT.txt"))
        self.assertTrue(nd_agentdrop.valid_name("NetworkDoctor-RUBI-QC.txt"))
        self.assertFalse(nd_agentdrop.valid_name("NetworkDoctor-RAKESH-IT.json"))
        self.assertFalse(nd_agentdrop.valid_name("../NetworkDoctor-X.txt"))


class ReleaseNotesMatchTheRelease(unittest.TestCase):
    """Rakesh, 1 Dec: the update prompt offered 7.0 while showing 3.99.0's notes. RELEASE_NOTES.md is
    what the published release carries, and it had not been touched in dozens of versions."""

    def test_the_notes_name_the_version_being_shipped(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        notes = open(os.path.join(here, "RELEASE_NOTES.md"), encoding="utf-8").read()
        app = open(os.path.join(here, "NetworkDoctor.py"), encoding="utf-8").read()
        version = re.search(r'^VERSION = "([0-9.]+)"', app, re.M).group(1)
        first = notes.strip().splitlines()[0].strip()
        self.assertEqual(first, "## Network Doctor " + version,
                         "RELEASE_NOTES.md must open with the version it ships with")


class AutoContainmentIsSafeAndUndoable(unittest.TestCase):
    """Rakesh, 1 Dec: if a breach happens again the agent should cut the PC off itself. Built to never
    isolate a healthy PC: off by default, needs TWO signals (high score AND an external beacon), keeps the
    LAN, and is undoable from the app."""

    def setUp(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                        encoding="utf-8").read()
        self.contain = self.ps1.split("function Contain-IfBreached", 1)[1].split("\nfunction ", 1)[0]

    def test_off_by_default_requires_arming(self):
        # safe-by-default: it only BLOCKS when armed; unarmed it notifies and returns without touching the network
        self.assertIn("$armed = NetShield-Wanted", self.contain)
        self.assertIn("if (-not $armed)", self.contain)

    def test_needs_both_a_high_score_and_a_beacon(self):
        self.assertIn("$_.Score -ge 6 -and $_.Beacon", self.contain)

    def test_it_blocks_outbound_internet_but_keeps_the_lan(self):
        # the allow rule lists the private ranges; the block rule is all of 0.0.0.0/0 outbound
        self.assertIn("action=allow remoteip=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16", self.contain)
        self.assertIn("action=block remoteip=0.0.0.0/0", self.contain)

    def test_it_does_not_re_apply_every_cycle(self):
        self.assertIn('if ($already -eq "on") { return }', self.contain)

    def test_nothing_is_deleted(self):
        self.assertNotIn("Remove-Item", self.contain)
        self.assertNotIn("del ", self.contain.lower())

    def test_it_is_undoable_from_the_app(self):
        self.assertIn("function Lift-Containment", self.ps1)
        lift = self.ps1.split("function Lift-Containment", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn('Want "uncontain"', lift)
        self.assertIn('delete rule name="NetworkDoctor Quarantine"', lift)

    def test_a_known_tally_style_ip_is_not_a_beacon(self):
        # the beacon flag excludes $knownIps, so a whitelisted business server never counts
        sr = self.ps1.split("function Scan-Rogue", 1)[1].split("function NetShield-Wanted", 1)[0]
        self.assertIn("$knownIps -notcontains $c[0]", sr)


class ContainmentControlTravelsOverTheLanPort(unittest.TestCase):
    """The share is dead, so netshield on/off and uncontain must reach the PC over the app's LAN port, the
    same route reports use - otherwise 'undo' would never arrive."""

    def test_the_app_serves_queued_jobs(self):
        src = open("nd_share.py", encoding="utf-8").read()
        self.assertIn('path == "/api/agent-want"', src)
        self.assertIn("def _agent_want", src)

    def test_that_route_needs_the_report_key(self):
        src = open("nd_share.py", encoding="utf-8").read()
        body = src.split("def _agent_want", 1)[1].split("\n    def ", 1)[0]
        self.assertIn("_lan_only(client)", body)
        self.assertIn("hmac.compare_digest", body)

    def test_the_agent_want_reads_http_not_only_the_share(self):
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                   encoding="utf-8").read()
        want = ps1.split("function Want($what)", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("/api/agent-want?pc=", want)

    def test_the_app_can_queue_and_clear_a_job(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        self.assertIn("def queue_agent_want", src)
        self.assertIn("def _agent_want_token", src)


class DiskRescueOnlyOnServerPc(unittest.TestCase):
    """Rakesh, 3 Dec: Disk Rescue must be ONLY on the IT PC - a disk-repair tool on a normal user's desktop
    risks drive corruption. The agent gates the desktop shortcut on Is-ServerPc and removes it elsewhere."""

    def setUp(self):
        import os
        here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        self.ps1 = open(os.path.join(os.path.dirname(here), "endpoint", "networkdoctor-agent.ps1"),
                        encoding="utf-8").read()

    def test_is_server_pc_helper_exists(self):
        self.assertIn("function Is-ServerPc", self.ps1)
        # it decides by matching the report host to this PC's own IPs
        fn = self.ps1.split("function Is-ServerPc", 1)[1].split("\nfunction ", 1)[0]
        self.assertIn("$RepUrls", fn)
        self.assertIn("GetHostAddresses", fn)

    def test_disk_rescue_shortcut_is_gated_and_removed_elsewhere(self):
        # the Disk Rescue block creates the shortcut only under Is-ServerPc and removes it otherwise
        seg = self.ps1.split("Disk Rescue shortcut:", 1)[1][:1600]
        self.assertIn("if (Is-ServerPc)", seg)
        self.assertIn("Remove-Item -LiteralPath $rl", seg)
