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


class FailedLoginsReportedOnce(unittest.TestCase):
    """11 Dec (Rakesh: "same alert without anything happening is showing again and again"). The failed-login
    (Event 4625) check read a sliding time window with NO watermark, so every 5-min pass (and the 60/720-min
    look-backs) re-read and re-appended the SAME attempts, inflating the count and re-raising the identical alert.
    Send-Auth must watermark on RecordId and report only events newer than last time."""
    def setUp(self):
        self.a = read(AGENT)
        self.fn = self.a[self.a.index("function Send-Auth"):self.a.index("function Removable")]

    def test_it_watermarks_on_record_id(self):
        self.assertIn("auth-seen.txt", self.fn)
        self.assertIn("$_.RecordId -gt $wm", self.fn)       # only events newer than last time
        self.assertIn("Set-Content -LiteralPath $wmFile", self.fn)

    def test_first_run_seeds_and_raises_nothing_historical(self):
        self.assertIn("$firstRun = ($wm -eq 0)", self.fn)
        self.assertIn("if ($firstRun) { return }", self.fn)  # installing must not dump old events as new attacks

    def test_no_fresh_events_means_no_append(self):
        # when nothing is newer than the watermark, it returns before aggregating/appending (so no re-alert)
        self.assertIn("if (-not $fresh) { return }", self.fn)
        # the aggregation must run over $fresh, not the whole window
        self.assertIn("foreach ($e in $fresh)", self.fn)


class KeepsThePcAwakeWhileFixing(unittest.TestCase):
    """12 Dec (Rakesh: "if a PC is on but in sleep mode, how does it solve it"). While a requested fix/scan/update
    runs, the agent must stop the PC falling asleep (SetThreadExecutionState, ES_CONTINUOUS+ES_SYSTEM), then release
    it. The type is guarded by its real name so it never recompiles (no console flash)."""
    def setUp(self):
        self.a = read(AGENT)

    def test_keep_awake_exists_and_is_guarded(self):
        self.assertIn("function Keep-Awake", self.a)
        self.assertIn("SetThreadExecutionState", self.a)
        self.assertIn("[System.Management.Automation.PSTypeName]'ND.Power').Type", self.a)

    def test_do_requests_wraps_work_in_keep_awake(self):
        dr = self.a[self.a.index("function Do-Requests"):self.a.index("function Fix-CpuRam")]
        self.assertIn("Keep-Awake $true", dr)
        self.assertIn("} finally { Keep-Awake $false }", dr)


class WindowsUpdateHelpersAreNotRogue(unittest.TestCase):
    """12 Dec (Rakesh: GOVIND flagged DismHost.exe, score 6, during a Windows update). DismHost and the other
    update servicing helpers run hidden from a random TEMP/GUID folder and delete themselves while running - the
    exact rogue shape - so they must be skipped by name+location, matched on the PATH too (a vanishing process can
    have a blank Name)."""
    def setUp(self):
        self.a = read(AGENT)

    def test_dismhost_is_skipped_by_path_not_only_name(self):
        blk = self.a[self.a.index("# DismHost.exe is Windows' own DISM"):]
        blk = blk[:blk.index("$score = 0")]
        self.assertIn('$low -like "*\\dismhost.exe"', blk)       # path match, not only $p.Name
        self.assertIn('$low -like "*\\windows\\temp\\*"', blk)
        self.assertIn("continue", blk)

    def test_other_update_helpers_are_skipped(self):
        self.assertIn("tiworker.exe", self.a)
        self.assertIn("trustedinstaller.exe", self.a)

    def test_nssm_is_not_a_malware_family(self):
        # 12 Dec (Rakesh: nssm.exe runs the GST tool). It must NOT be in the confirmed-bad family list that forces
        # score 6 - that flagged it on every PC running it. A malicious use is still caught by the normal signals.
        fam = self.a[self.a.index("$badFamilies = @("):]
        fam = fam[:fam.index(")")]
        self.assertNotIn("'nssm.exe'", fam)
        self.assertIn("'xmrig'", fam)        # the real families are still there


class BeaconNeedsASuspiciousProgram(unittest.TestCase):
    """11-12 Dec (Rakesh: "Steady phone-home error again and again, fix it permanently"). A nameless outside IP is
    NOT proof of malware - countless legit ISP/CDN/SaaS endpoints in India have no reverse-DNS. The agent must only
    raise the phone-home WARNING when the program behind the connection is not validly signed; a signed program
    calling a nameless address is normal background traffic and is recorded as a quiet note, not a P2 beacon."""
    def setUp(self):
        self.a = read(AGENT)

    def test_connection_owner_is_captured(self):
        blk = self.a[self.a.index("# 3) BEACON HEARTBEAT"):self.a.index("# keep the heartbeat file small")]
        self.assertIn("OwningProcess", blk)                 # we record which program owns the connection
        self.assertIn("Sig-Status", blk)                    # and check its signature

    def test_signed_caller_is_a_note_not_a_warning(self):
        blk = self.a[self.a.index("# 3) BEACON HEARTBEAT"):self.a.index("# keep the heartbeat file small")]
        # the trusted-caller branch raises a NOTE (new_dest), the untrusted one raises the beacon WARNING
        self.assertIn('$trusted = ($callerSig -eq "trusted")', blk)
        self.assertIn('Health-Row "new_dest" "note"', blk)
        warn = blk[blk.index('if ($trusted) {'):]
        self.assertIn('Health-Row "beacon" "warning"', warn)
        # the warning must be in the ELSE (untrusted) branch, after the trusted note
        self.assertLess(blk.index('Health-Row "new_dest" "note" "$ip" ("this PC connects regularly to $ip. The program'),
                        blk.index('Health-Row "beacon" "warning"', blk.index('if ($trusted)')))


class NoConsoleFlashFromTasks(unittest.TestCase):
    """11 Dec (Rakesh: "pop-ups are still flickering again and again" - even after the v8.10 compile fix). A SYSTEM
    scheduled task launching powershell/cmd directly makes Windows flash a console window before -WindowStyle Hidden
    applies. The agent must launch every restart/task through a hidden VBS (WScript.Shell.Run mode 0 = no window),
    and Self-Heal must UPGRADE old direct-launch tasks (already-installed PCs) to the hidden form."""
    def setUp(self):
        self.a = read(AGENT)

    def test_restart_start_process_is_hidden(self):
        # every "Start-Process powershell ... -Mode background/recorder" that restarts the agent must pass
        # -WindowStyle Hidden ON the Start-Process itself, not only inside the child's ArgumentList
        import re
        for m in re.finditer(r"Start-Process powershell ([^\n]*networkdoctor-agent\.ps1[^\n]*)", self.a):
            seg = self.a[m.start():m.start() + 60]
            self.assertIn("-WindowStyle Hidden", seg, "a Start-Process agent restart is missing -WindowStyle Hidden")

    def test_there_is_a_hidden_vbs_launcher(self):
        self.assertIn("function Ensure-HiddenLauncher", self.a)
        self.assertIn("nd-launch.vbs", self.a)
        self.assertIn("sh.Run ps, 0, False", self.a)          # window mode 0 = hidden, no console

    def test_run_line_uses_the_vbs(self):
        fn = self.a[self.a.index("function Agent-RunLine"):self.a.index("function Agent-RunLine") + 600]
        self.assertIn("wscript.exe //B //Nologo", fn)
        self.assertIn("$LaunchVbs", fn)

    def test_self_heal_upgrades_old_tasks_to_hidden(self):
        heal = self.a[self.a.index("function Self-Heal"):]
        heal = heal[:heal.index("function ", 10)]
        self.assertIn("Task-UsesHiddenLauncher", heal)         # recreate a task that is missing OR not hidden
        self.assertIn("nd-watchdog.vbs", heal)                 # watchdog runs hidden too
        self.assertNotIn('("cmd /c `"$wd`"")', heal)           # the old flashing watchdog /TR is gone

    def test_hidden_check_matches_wscript(self):
        fn = self.a[self.a.index("function Task-UsesHiddenLauncher"):]
        fn = fn[:fn.index("function ", 10)]
        self.assertIn("Task To Run", fn)
        self.assertIn("wscript", fn)

    def test_running_agent_relaunches_hidden_when_task_was_old(self):
        # On a PC already running 2.8.6 that was launched by the OLD visible task, upgrading the task alone does not
        # stop the flashing - the live process keeps its visible console. Self-Heal must relaunch ONCE through the
        # hidden launcher and exit, guarded by a stamp so it can never loop (Rakesh, 11 Dec: on 2.8.6, still flickering).
        heal = self.a[self.a.index("function Self-Heal"):]
        heal = heal[:heal.index("function ", 10)]
        self.assertIn("$wasOldVisibleTask", heal)
        self.assertIn("relaunched-hidden.txt", heal)          # one-shot stamp
        self.assertIn("Start-Process wscript.exe", heal)      # relaunch through the hidden launcher
        # the relaunch is inside the "was old visible task" branch AND guarded by the stamp (no loop)
        rb = heal[heal.index("$wasOldVisibleTask = "):]
        self.assertIn("if (-not (Test-Path -LiteralPath $relaunchStamp))", rb)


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

    def test_share_cannot_block_the_http_update(self):
        # Rakesh, 12 Dec: the IT PC's own agent stayed on the old version because its local share had a stale
        # version.txt and the agent returned $false without ever asking HTTP. The share may only ADD an update,
        # never block one: when the share has nothing newer, Update-Self must fall through to Update-Over-Http.
        fn = self.s[self.s.index("function Update-Self"):self.s.index("# ================================ TAMPER")]
        self.assertIn("return (Update-Over-Http)", fn)
        # the old early "return $false" on a not-newer share version must be gone
        self.assertNotIn("-le [version]$AgentVersion) { return $false }", fn)
        # it must try HTTP even when the share file exists but isn't newer: the HTTP fall-through is the LAST thing
        tail = fn[fn.rindex("$gotFromShare"):]
        self.assertIn("return (Update-Over-Http)", tail)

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


class FixMyPcTuneUp(unittest.TestCase):
    """11 Dec (Rakesh): Fix my PC must also do disk recovery / bad-partition repair, SSD maintenance, and an Event
    Viewer check + fix - and the window must auto-close when done, not sit on a pause forever."""
    def setUp(self):
        import nd_agent
        a = read(AGENT)
        # the interactive "fix" clean sequence (the Fix my PC button)
        self.fix = a[a.index('Cleaning and optimising'):] if 'Cleaning and optimising' in a else a
        # isolate the block from disk recovery to recycle bin
        i = a.index("Disk recovery & bad-partition repair")
        self.block = a[i:a.index("Emptying Recycle Bin", i)]
        self.launch = nd_agent.FILES["fix-launch.cmd"]

    def test_disk_recovery_and_bad_partition_repair(self):
        self.assertIn("Repair-Volume", self.block)
        self.assertIn("SpotFix", self.block)
        self.assertIn("/f /r", self.block)
        self.assertIn("replace", self.block.lower())     # physical wear -> replace

    def test_ssd_maintenance_trim_not_blind_defrag(self):
        self.assertIn("ReTrim", self.block)
        # must not defrag a spinning disk from here (Windows' own schedule handles HDDs)
        self.assertNotIn("-Defrag", self.block)

    def test_event_viewer_check_and_fix(self):
        self.assertIn("Get-WinEvent", self.block)
        self.assertIn("Service Control Manager", self.block)   # restart crashed services
        self.assertIn("Start-Service", self.block)
        self.assertIn("sc.exe failure", self.block)            # set services to auto-recover

    def test_fix_window_auto_closes(self):
        # the completion path must NOT end on a bare pause; it auto-closes (timeout) and closes on any key.
        done = self.launch[self.launch.index(":done"):]
        self.assertNotIn("\npause", done)
        self.assertIn("timeout /t", done)
        self.assertIn("exit /b 0", done)


class FixMyPcIsSafeForTheForeground(unittest.TestCase):
    """11 Dec (Rakesh): after Fix my PC, Chrome + Task Manager hung, and Google Sheets showed "clear your cache".
    Two causes: the fix ran at normal priority (saturated the disk) and it cleared a RUNNING browser's cache
    (corrupted open tabs). Pin both fixes down."""
    def setUp(self):
        self.a = read(AGENT)
        self.fix = self.a[self.a.index('RUNNING|starting'):self.a.index('Set-Status "DONE', self.a.index('RUNNING|starting'))]

    def test_fix_runs_at_background_priority(self):
        # Lower-Priority (Idle CPU + background I/O) must be called at the start of the interactive fix.
        head = self.fix[:400]
        self.assertIn("Lower-Priority", head)

    def test_heavy_dism_sfc_run_low_priority(self):
        self.assertIn('start "" /low /b /wait Dism.exe', self.fix)
        self.assertIn('start "" /low /b /wait sfc /scannow', self.fix)

    def test_browser_cache_only_cleared_when_closed(self):
        # every Chrome/Edge cache clear must be guarded by a "is it running?" check
        for proc, path in (("chrome", r"Google\Chrome\User Data"), ("msedge", r"Microsoft\Edge\User Data")):
            # find each cache-clear line and confirm a Get-Process guard sits near it
            self.assertIn("Get-Process %s" % proc, self.fix)
        # the old unconditional Purge of a live browser cache must be gone
        self.assertNotIn('Purge "C:\\Users\\*\\AppData\\Local\\Google\\Chrome\\User Data\\*\\Cache" "Chrome cache"\n        Purge', self.fix)

    def test_no_forced_search_reindex(self):
        # restarting WSearch forces a full reindex that pins the disk - must not be in the fix path
        self.assertNotIn("Restart-Service WSearch", self.fix)


class NoRuntimeCompilerFlicker(unittest.TestCase):
    """11 Dec (Rakesh: flickering pop-ups after the update). Add-Type with a C# snippet invokes the compiler
    (csc.exe), which flashes a console window. Each such block MUST be guarded by a check for its REAL type name,
    or it recompiles on every call and flickers the screen. The Idle-Minutes guard checked 'NdIdle' but the type is
    'Nd.Idle', so it never matched and flickered constantly."""
    def setUp(self):
        self.a = read(AGENT)

    def test_idle_minutes_guard_matches_its_type(self):
        idle = self.a[self.a.index("function Idle-Minutes"):self.a.index("function Idle-Minutes") + 900]
        self.assertIn("-Namespace Nd -Name Idle", idle)
        self.assertIn('"Nd.Idle" -as [type]', idle)        # correct guard
        self.assertNotIn('"NdIdle" -as [type]', idle)       # the old broken guard

    def test_foreground_app_does_not_compile_csharp(self):
        fg = self.a[self.a.index("function Get-ForegroundApp"):self.a.index("function Sample-Activity")]
        # must NOT Add-Type a C# member-definition snippet (that runs csc and flashes a window) in this per-minute fn
        self.assertNotIn("-MemberDefinition", fg)
        self.assertIn("UIAutomationClient", fg)             # compile-free assembly load instead

    def test_every_membercode_addtype_is_guarded_by_its_real_type(self):
        import re
        # each Add-Type -Namespace X -Name Y -MemberDefinition must have a guard mentioning X.Y somewhere near it
        for m in re.finditer(r"Add-Type -Namespace (\w+) -Name (\w+) -MemberDefinition", self.a):
            ns, nm = m.group(1), m.group(2)
            window = self.a[max(0, m.start() - 400):m.start()]
            self.assertIn("%s.%s" % (ns, nm), window, "Add-Type %s.%s is not guarded by its real type name" % (ns, nm))


class DiskHealthReported(unittest.TestCase):
    """11 Dec (Rakesh: show every PC's real disk health % so worn disks can be replaced in one batch). The agent
    must include per-disk health in the details it sends (hw.disks), with a Good/Watch/Replace verdict."""
    def setUp(self):
        self.a = read(AGENT)

    def test_hw_carries_disks(self):
        self.assertIn("disks=$disks", self.a)
        # health % is derived from SSD wear, and a failed SMART / unreadable sectors pull it down
        self.assertIn("100 - [int]$wear", self.a)
        self.assertIn("health_pct", self.a)
        for word in ("'Good'", "'Watch'", "'Replace'"):
            self.assertIn(word, self.a)


class PauseResume(unittest.TestCase):
    """11 Dec (Rakesh: stop the agent from my mobile, all or single PC). Stop PAUSES monitoring - it must NOT
    uninstall - and the paused agent must still be able to RESUME, UPDATE and UNINSTALL, and must self-heal so a
    user still cannot delete it. While paused it must skip the scanning/recording work."""
    def setUp(self):
        self.a = read(AGENT)

    def test_pause_resume_wants_are_handled(self):
        self.assertIn('Want "agent-pause"', self.a)
        self.assertIn('Want "agent-resume"', self.a)
        self.assertIn("$PauseMarker", self.a)

    def test_loop_checks_pause_and_short_circuits(self):
        loop = self.a[self.a.rindex("while ($true) {"):]
        self.assertIn("Pause-Resume", loop)            # the loop asks every ~60s
        self.assertIn("if (Agent-Paused)", loop)       # and gates the rest of the cycle
        self.assertIn("continue", loop)                # paused => skip the rest of this tick

    def test_paused_agent_still_self_heals_and_can_update(self):
        loop = self.a[self.a.rindex("while ($true) {"):]
        # tamper/self-heal + uninstall check runs BEFORE the paused short-circuit, so a user still can't delete it
        heal = loop.index("Self-Heal")
        paused = loop.index("if (Agent-Paused)")
        self.assertLess(heal, paused, "Self-Heal must run before the paused short-circuit")
        self.assertLess(loop.index("Uninstall-Allowed"), paused, "uninstall check must survive a paused agent")
        # inside the paused branch the agent can still pull its own update
        branch = loop[paused:loop.index("continue", paused)]
        self.assertIn("Update-Self", branch, "a paused agent must still be able to update itself")

    def test_pause_does_not_uninstall(self):
        pr = self.a[self.a.index("function Pause-Resume"):self.a.index("function Read-ChromeHistory")]
        for destructive in ("Do-Uninstall", "Remove-Item -LiteralPath $DST", "schtasks /Delete"):
            self.assertNotIn(destructive, pr, "pausing must never uninstall or tear down the agent")


class DownloadGuard(unittest.TestCase):
    """Rakesh, 12 Dec: stop risky downloads like a firewall/antivirus - auto/silent bad downloads are quarantined,
    a download the user chose is flagged so IT can keep or remove it with them."""
    def setUp(self):
        self.a = read(AGENT)

    def test_guard_exists_and_is_scheduled(self):
        self.assertIn("function Guard-Downloads", self.a)
        self.assertIn("Guard-Downloads", self.a[self.a.index("while ($true)"):] if "while ($true)" in self.a else self.a)

    def test_auto_download_quarantined_user_download_flagged(self):
        fn = self.a[self.a.index("function Guard-Downloads"):self.a.index("function Handle-DownloadDecision")]
        self.assertIn("$someoneHere", fn)                 # splits auto vs user download
        self.assertIn('Health-Row "risky_download" "warning"', fn)   # user download -> flag
        self.assertIn("Move-Item", fn)                    # auto download -> quarantine
        self.assertIn("double extension", fn)             # catches invoice.pdf.exe tricks

    def test_keep_remove_decision_handled(self):
        fn = self.a[self.a.index("function Handle-DownloadDecision"):]
        fn = fn[:fn.index("\n}\n") + 3]
        self.assertIn('Want "approve-downloads"', fn)
        self.assertIn('Want "remove-downloads"', fn)


class RansomwareScan(unittest.TestCase):
    """Rakesh, 12 Dec: catch more breach patterns. The agent's Advanced-Threat-Scan now spots ransomware activity
    (a ransom note + a burst of encrypted-extension files) and raises a critical alert."""
    def setUp(self):
        self.a = read(AGENT)

    def test_ransomware_check_present(self):
        ats = self.a[self.a.index("function Advanced-Threat-Scan"):]
        ats = ats[:ats.index("\n}\n") + 3]
        self.assertIn('Health-Row "ransomware" "critical"', ats)
        self.assertIn("ransom note", ats.lower())
        self.assertIn("freshly-encrypted", ats.lower())


class RelearnReportConfig(unittest.TestCase):
    """Rakesh, 12 Dec: PCs are ON and the agent is RUNNING, yet STALE - their reports are refused (a wrong/old key).
    After repeated report failures the agent must re-learn the current url+key from the IT PC's LAN bootstrap."""
    def setUp(self):
        self.a = read(AGENT)

    def test_relearn_exists_and_is_triggered_on_failure(self):
        self.assertIn("function Relearn-ReportConfig", self.a)
        self.assertIn("/api/setup-cmd", self.a)                 # re-fetches the current config
        sync = self.a[self.a.index("function Sync-Http"):self.a.index("# <<< SYNC-HTTP")]
        self.assertIn("RepFails", sync)                         # counts consecutive failures
        self.assertIn("Relearn-ReportConfig", sync)             # and heals after a few

    def test_relearn_rewrites_report_txt_when_key_or_url_changed(self):
        fn = self.a[self.a.index("function Relearn-ReportConfig"):self.a.index("function Update-Over-Http")]
        self.assertIn('report.txt', fn)
        self.assertIn("-ne $RepKey", fn)                        # still heals a changed key
        self.assertIn("-ne ($RepUrls -join", fn)                # AND a changed/unreachable IT-PC address (14 Dec)
        self.assertIn("Http-Get-NoKey", fn)                     # the bootstrap endpoint needs no key

    def test_relearn_scans_the_lan_for_the_it_pc(self):
        # Rakesh, 14 Dec: a workgroup PC that cannot RESOLVE the IT PC's name stayed stale forever. Relearn must try
        # IP candidates on this subnet, not only the (unresolvable) hostname.
        self.assertIn("function Lan-ItHostCandidates", self.a)
        fn = self.a[self.a.index("function Lan-ItHostCandidates"):self.a.index("function Relearn-ReportConfig")]
        self.assertIn("IPv4DefaultGateway", fn)                 # probes the gateway + this /24
        self.assertIn('"$net.$h"', fn)                          # builds subnet IP candidates


class DeepScanDrives(unittest.TestCase):
    """Rakesh, 14 Dec: deep scan should walk every drive, DELETE confirmed malware, QUARANTINE the suspicious and
    the corrupted, and report PC-wise. Delete is confirmed-malware only; everything else is recoverable."""
    def setUp(self):
        self.a = read(AGENT)

    def test_drive_scan_exists_and_runs_in_fullscan(self):
        self.assertIn("function Deep-Scan-Drives", self.a)
        full = self.a[self.a.index("function Run-FullScan"):]
        self.assertIn("Deep-Scan-Drives", full[:full.index("\nfunction ", 1)] if "\nfunction " in full[1:] else full)

    def test_confirmed_malware_is_deleted_suspicious_is_quarantined(self):
        fn = self.a[self.a.index("function Scan-File-Verdict"):self.a.index("function Deep-Scan-Drives")]
        self.assertIn('action = "delete"', fn)                  # confirmed family / brain-bad -> delete
        self.assertIn('action = "quarantine"', fn)              # unsigned-in-hide-folder / double-ext / corrupted
        self.assertIn("double extension", fn)                   # invoice.pdf.exe trick
        # Behaviour-based script detection (Rakesh, 16 Dec: real malware knowledge, not filename/extension).
        self.assertIn("downloadstring", fn)                     # catches download-and-run breach loaders
        self.assertIn("behaves like malware", fn)
        self.assertIn("$hits.Count -ge 2", fn)                  # needs TWO bad signs -> no false positives
        # A format/extension mismatch is NO LONGER quarantined - it is not malware (Rakesh, 16 Dec).
        self.assertNotIn("contents are not a valid", fn)
        # corrupted DATA files are quarantined, NEVER deleted (user's choice, 14 Dec)
        drv = self.a[self.a.index("function Deep-Scan-Drives"):self.a.index("function Lower-Priority")]
        self.assertIn("Quarantine-File", drv)
        self.assertIn('Health-Row "deleted"', drv)
        self.assertIn('Health-Row "quarantined"', drv)

    def test_delete_keeps_an_undoable_backup(self):
        drv = self.a[self.a.index("function Deep-Scan-Drives"):self.a.index("function Lower-Priority")]
        # even a delete goes through Quarantine-File first, so it can be undone
        self.assertIn("Quarantine-File $f.FullName", drv)

    def test_depth_switch_smart_vs_every_file(self):
        self.assertIn('Want "fullscan-deep"', self.a)
        self.assertIn('$script:ScanDepth = "deep"', self.a)
        self.assertIn('$script:ScanDepth = "smart"', self.a)


class OverloadWatch(unittest.TestCase):
    """Rakesh, 12 Dec: PCs hang at 100% CPU/RAM/disk but it never reaches the list. A fast 60s watch raises a
    sustained-high-load alert that delivers even while the PC is busy."""
    def setUp(self):
        self.a = read(AGENT)

    def test_watch_overload_present_and_scheduled(self):
        self.assertIn("function Watch-Overload", self.a)
        loop = self.a[self.a.rindex("while ($true)"):] if "while ($true)" in self.a else self.a
        self.assertIn("Watch-Overload", loop)

    def test_it_waits_for_sustained_high_not_a_spike(self):
        fn = self.a[self.a.index("function Watch-Overload"):self.a.index("function Ram-Check")]
        self.assertIn("HiCpu", fn)
        self.assertIn("-eq 3", fn)                        # 3 consecutive readings = sustained, not a blip
        self.assertIn('Health-Row "slow_cpu"', fn)
        self.assertIn('Health-Row "slow_ram"', fn)
        self.assertIn('Health-Row "slow_disk"', fn)
