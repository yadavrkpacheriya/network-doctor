# -*- coding: utf-8 -*-
"""A set-up PC must show up even when the shared folder refuses it (Rakesh, 30 Nov: "i just installed the cmd
in a pc but can't find it"): the agent's report files also travel over the app's own LAN port.
Covers the receiver's rules, the HTTP endpoint, the REAL agent PowerShell code against the REAL server
(Windows PowerShell on the Windows CI, pwsh elsewhere), and the 1-file setup's decode routine on Windows."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_agent  # noqa: E402
import nd_agentdrop as AD  # noqa: E402
import nd_deploy as DP  # noqa: E402
import nd_endpoint as EP  # noqa: E402
import nd_share as SH  # noqa: E402

PC_JSON = json.dumps({"hostname": "ACCOUNTS-PC", "user": "anil", "adapters": [{"mac": "00-E0-4C-68-00-48",
                                                                              "ip": "192.168.0.48"}]}).encode()


class Rules(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_only_the_agents_own_file_names(self):
        for good in ("pc-ACCOUNTS-PC.json", "conn-ACCOUNTS-PC-202611.csv", "leak-PC_1-202611.csv", "auth-A.B-202611.csv"):
            self.assertTrue(AD.valid_name(good), good)
        for bad in ("", "pc-A.csv", "conn-A.json", "settings.json", "pc-..json", "pc-a/../../x.json", "pc-a\\b.json",
                    "..\\pc-a.json", "pc-.json", "conn-" + "a" * 80 + ".csv", "pc-a.json.exe", "pc-a b.json",
                    "agent-dist-version.txt", "networkdoctor-agent.ps1"):
            self.assertFalse(AD.valid_name(bad), bad)
            self.assertEqual(AD.accept(self.d, bad, 0, False, b"x")[0], 400)
        self.assertEqual(os.listdir(self.d), [])

    def test_report_json_is_replaced_whole_and_must_be_a_report(self):
        self.assertEqual(AD.accept(self.d, "pc-A.json", 0, True, PC_JSON), (200, {"size": len(PC_JSON)}))
        self.assertEqual(AD.accept(self.d, "pc-A.json", 0, True, b"\xef\xbb\xbf" + PC_JSON)[0], 200)   # PowerShell's BOM
        for junk in (b"not json", b"[1,2]", b'{"x":1}', b"\xff\xfe\x00"):
            self.assertEqual(AD.accept(self.d, "pc-A.json", 0, True, junk)[0], 400)
        with open(os.path.join(self.d, "pc-A.json"), "rb") as f:
            self.assertTrue(f.read().endswith(PC_JSON))                 # the junk never replaced the good report
        self.assertEqual(AD.accept(self.d, "pc-A.json", 0, True, b" " * (AD.MAX_JSON + 1))[0], 413)

    def test_csv_only_grows_in_order_and_a_repeat_is_not_stored_twice(self):
        n = "conn-A-202611.csv"
        self.assertEqual(AD.accept(self.d, n, 0, False, b"h\n1\n"), (200, {"size": 4}))
        self.assertEqual(AD.accept(self.d, n, 4, False, b"2\n"), (200, {"size": 6}))
        code, ans = AD.accept(self.d, n, 4, False, b"2\n")              # the same piece again (answer was lost)
        self.assertEqual((code, ans["size"]), (409, 6))
        code, ans = AD.accept(self.d, n, 99, False, b"9\n")             # a gap
        self.assertEqual((code, ans["size"]), (409, 6))
        with open(os.path.join(self.d, n), "rb") as f:
            self.assertEqual(f.read(), b"h\n1\n2\n")
        self.assertEqual(AD.accept(self.d, n, 0, True, b"h\n"), (200, {"size": 2}))     # sender starts over
        self.assertEqual(AD.accept(self.d, n, 3, True, b"x")[0], 400)

    def test_size_caps(self):
        self.assertEqual(AD.accept(self.d, "conn-A-202611.csv", 0, False, b"x" * (AD.MAX_PIECE + 1))[0], 413)
        old = AD.MAX_CSV, AD.MAX_FILES
        try:
            AD.MAX_CSV = 10
            self.assertEqual(AD.accept(self.d, "leak-A-202611.csv", 0, False, b"12345678")[0], 200)
            code, ans = AD.accept(self.d, "leak-A-202611.csv", 8, False, b"12345678")
            self.assertEqual((code, ans["size"]), (413, 8))
            AD.MAX_FILES = 1
            self.assertEqual(AD.accept(self.d, "leak-B-202611.csv", 0, False, b"1")[0], 507)
            self.assertEqual(AD.accept(self.d, "leak-A-202611.csv", 8, False, b"9")[0], 200)   # existing file still ok
        finally:
            AD.MAX_CSV, AD.MAX_FILES = old


class ReadOnce(unittest.TestCase):
    def test_same_file_from_the_share_and_from_the_port_is_read_once(self):
        a, b = tempfile.mkdtemp(), tempfile.mkdtemp()
        head = "time,pc,user,process,local_ip,remote_ip,remote_port\n"
        import time
        row = time.strftime("%Y-%m-%d %H:%M:%S") + ',P,u,"chrome",192.168.0.5,1.2.3.%d,443\n'
        with open(os.path.join(a, "conn-P-202611.csv"), "w") as f:
            f.write(head + row % 1)
        with open(os.path.join(b, "conn-P-202611.csv"), "w") as f:
            f.write(head + row % 1 + row % 2)                           # the more complete copy
        rows = EP.read_conns([a, b], since_days=1)
        self.assertEqual(sorted(r["remote_ip"] for r in rows), ["1.2.3.1", "1.2.3.2"])


class Endpoint(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.store = {}
        self.srv = SH.ShareServer("ND", "9.9", lambda: {}, lambda *a: None, self.store, lambda: None,
                                  agent_fn=lambda n, o, r, b: AD.accept(self.d, n, o, r, b))
        try:
            self.srv.start()
        except Exception as e:  # pragma: no cover
            self.skipTest(str(e))
        if not self.srv.httpd:
            self.skipTest("server did not start")
        self.base = "http://127.0.0.1:%d" % SH.HTTP_PORT
        self.key = self.store["report_key"]

    def tearDown(self):
        self.srv.stop()

    def post(self, query, body, key=None):
        req = urllib.request.Request(self.base + "/api/agent?" + query, data=body, method="POST",
                                     headers={"X-ND-Report": self.key if key is None else key})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_key_is_required_and_pieces_are_stored(self):
        self.assertEqual(self.post("name=pc-A.json&replace=1", PC_JSON, key="wrong")[0], 403)
        self.assertEqual(self.post("name=pc-A.json&replace=1", PC_JSON, key="")[0], 403)
        self.assertEqual(os.listdir(self.d), [])
        self.assertEqual(self.post("name=pc-A.json&replace=1", PC_JSON), (200, {"size": len(PC_JSON)}))
        self.assertEqual(self.post("name=conn-A-202611.csv&offset=0", b"h\n"), (200, {"size": 2}))
        self.assertEqual(self.post("name=conn-A-202611.csv&offset=0", b"h\n")[0], 409)
        self.assertEqual(self.post("name=..%2Fsettings.json&replace=1", PC_JSON)[0], 400)
        try:                # refused before the body is read: the sender sees 413 or a closed connection
            self.assertEqual(self.post("name=pc-A.json&replace=1", b"x" * (600 * 1024))[0], 413)
        except (urllib.error.URLError, ConnectionError):
            pass
        reps = EP.read_reports(self.d)
        self.assertEqual([r["hostname"] for r in reps], ["ACCOUNTS-PC"])
        self.assertEqual(reps[0]["ip"], "192.168.0.48")

    def test_a_server_without_a_receiver_refuses(self):
        self.srv.agent_fn = None
        self.assertEqual(self.post("name=pc-A.json&replace=1", PC_JSON)[0], 403)

    # ---- the agent's own PowerShell code, run for real against this server
    def _ps(self):
        exe = "powershell" if os.name == "nt" else shutil.which("pwsh")
        if not exe:
            self.skipTest("no PowerShell on this machine")
        return exe

    def _sync(self, local, urls=None):
        ps1 = nd_agent.FILES["networkdoctor-agent.ps1"]
        block = ps1[ps1.index("# >>> SYNC-HTTP"):ps1.index("# <<< SYNC-HTTP")]
        work = os.path.dirname(local)
        with open(os.path.join(work, "report.txt"), "w", encoding="ascii") as f:
            f.write((urls or self.base) + "\n" + self.key + "\n")
        script = os.path.join(work, "run.ps1")
        with open(script, "w", encoding="utf-8") as f:
            f.write('$ErrorActionPreference = "SilentlyContinue"\n$local = "%s"\n%s\nSync-Http\n"good=$RepGood wait=$RepWait"\n'
                    % (local.replace("\\", "\\\\") if os.name != "nt" else local, block))
        env = dict(os.environ, ND_REPORT_FILE=os.path.join(work, "report.txt"))
        argv = [self._ps(), "-NoProfile"] + (["-ExecutionPolicy", "Bypass"] if os.name == "nt" else []) + ["-File", script]
        out = subprocess.run(argv, capture_output=True, text=True, timeout=120, env=env)
        return (out.stdout or "") + (out.stderr or "")

    def _same(self, local, name):
        with open(os.path.join(local, name), "rb") as a, open(os.path.join(self.d, name), "rb") as b:
            return a.read() == b.read()

    def test_real_agent_delivers_resumes_and_never_duplicates(self):
        self._ps()
        work = tempfile.mkdtemp()
        local = os.path.join(work, "agent")
        os.makedirs(local)
        conn = "conn-ACCOUNTS-PC-202611.csv"
        with open(os.path.join(local, "pc-ACCOUNTS-PC.json"), "wb") as f:
            f.write(b"\xef\xbb\xbf" + PC_JSON)
        with open(os.path.join(local, conn), "wb") as f:               # ~700 kB: needs three pieces
            f.write(b"time,pc,user,process,local_ip,remote_ip,remote_port\r\n")
            for i in range(9000):
                f.write(b'2026-11-30 13:%02d:%02d,ACCOUNTS-PC,anil,"chrome",192.168.0.48,142.250.%d.%d,443\r\n'
                        % (i // 60 % 60, i % 60, i // 250, i % 250))
        with open(os.path.join(local, "notes.txt"), "w") as f:         # not a report file: must stay on the PC
            f.write("private")
        out = self._sync(local)
        self.assertIn("good=" + self.base, out, out)
        self.assertEqual(sorted(os.listdir(self.d)), [conn, "pc-ACCOUNTS-PC.json"])
        self.assertTrue(self._same(local, conn) and self._same(local, "pc-ACCOUNTS-PC.json"))
        # more lines later: only the new part travels, the file stays identical
        with open(os.path.join(local, conn), "ab") as f:
            f.write(b'2026-11-30 14:00:00,ACCOUNTS-PC,anil,"tally",192.168.0.48,13.107.4.50,443\r\n')
        self._sync(local)
        self.assertTrue(self._same(local, conn))
        # the app lost the tail (disk full / power cut): the agent continues from what the app really holds
        with open(os.path.join(self.d, conn), "r+b") as f:
            f.truncate(100000)
        self._sync(local)
        self.assertTrue(self._same(local, conn))
        # the app holds an older, longer file of the same name: it is replaced, not appended to
        with open(os.path.join(self.d, conn), "ab") as f:
            f.write(b"stale\r\n" * 5000)
        self._sync(local)
        self.assertTrue(self._same(local, conn))
        # first address dead, second one good: the agent falls through to the one that answers
        out = self._sync(local, urls="http://127.0.0.1:9," + self.base)
        self.assertIn("good=" + self.base, out, out)
        # the app is closed: nothing breaks, the agent waits before trying again
        self.srv.stop()
        out = self._sync(local)
        self.assertIn("wait=4", out, out)
        self.srv.start()


class SetupFile(unittest.TestCase):
    AGENT = nd_agent.FILES["networkdoctor-agent.ps1"]
    FIX = nd_agent.FILES.get("fix-launch.cmd", "")

    def test_report_route_is_written_only_when_safe_for_a_batch_file(self):
        t = DP.single_file_enabler(r"\\RAKESH-IT\LeakLog", self.AGENT, self.FIX, "sec",
                                   ["http://192.168.0.70:8787", "http://RAKESH-IT:8787"], "abcDEF123456_-abcdef7890")
        self.assertIn('> "%ND%\\report.txt" echo http://192.168.0.70:8787,http://RAKESH-IT:8787\r\n', t)
        self.assertIn('>> "%ND%\\report.txt" echo abcDEF123456_-abcdef7890\r\n', t)
        for urls, key in ((["http://a b:1"], "abcDEF123456_-abcdef7890"), (["http://x&calc:8787"], "abcDEF123456_-abcdef7890"),
                          (["http://192.168.0.70:8787"], "short"), (["http://192.168.0.70:8787"], "bad&key|bad&key|bad&key"),
                          ([], "")):
            t = DP.single_file_enabler(r"\\X\Y", self.AGENT, self.FIX, "sec", urls, key)
            self.assertNotIn("report.txt\" echo", t, (urls, key))
            self.assertIn('del /f /q "%ND%\\report.txt"', t)            # an old route is removed, not left behind

    def test_main_flow_ends_before_the_decode_routine_and_pieces_fit_a_command_line(self):
        t = DP.single_file_enabler(r"\\RAKESH-IT\LeakLog", self.AGENT, self.FIX, "sec")
        self.assertIn("exit /b 0\r\n\r\n:decode\r\n", t)                # 4.89-4.97 fell straight into :decode
        self.assertIn("certutil -f -decode", t)
        self.assertLess(max(len(ln) for ln in t.split("\r\n")), 3100)
        import base64
        for tag, want in (("AGENT", self.AGENT), ("FIX", self.FIX)):    # what `for /f "tokens=1,* delims=#"` collects
            got = "".join(ln.split("#", 2)[2] for ln in t.split("\r\n") if ln.startswith("#" + tag + "#"))
            self.assertEqual(base64.b64decode(got).decode("utf-8"), want)
        # no other line of the script may look like a payload line to that `for /f` (first #-token = the tag)
        other = [ln for ln in t.split("\r\n") if "#" in ln and not ln.startswith(("#AGENT#", "#FIX#"))]
        self.assertEqual([ln for ln in other if ln.lstrip("#").split("#")[0] in ("AGENT", "FIX")], [])

    @unittest.skipUnless(os.name == "nt", "cmd.exe + certutil exist only on Windows")
    def test_decode_routine_on_real_windows(self):
        d = tempfile.mkdtemp()
        cmd = os.path.join(d, "t.cmd")
        with open(cmd, "w", encoding="utf-8", newline="") as f:
            f.write('@echo off\r\nsetlocal EnableExtensions\r\n'
                    'call :decode AGENT "%~dp0agent.ps1"\r\ncall :decode FIX "%~dp0fix.cmd"\r\nexit /b 0\r\n'
                    + DP.decode_routine() + DP.embed_payload({"AGENT": self.AGENT, "FIX": self.FIX}))
        for _ in range(2):                                              # the second run must overwrite (-f)
            subprocess.run(["cmd", "/c", cmd], capture_output=True, timeout=120, cwd=d)
            for name, want in (("agent.ps1", self.AGENT), ("fix.cmd", self.FIX)):
                with open(os.path.join(d, name), "rb") as f:
                    self.assertEqual(f.read(), want.encode("utf-8"), name)
        left = [n for n in os.listdir(tempfile.gettempdir()) if n.startswith("nd_AGENT_") and n.endswith(".b64")]
        self.assertEqual(left, [])


if __name__ == "__main__":
    unittest.main()


class ShareRefused(unittest.TestCase):
    """Rakesh, 1 Dec: on RAHUL-ACCOUNTS "Fix my PC" cleaned the PC and then printed "Could not finish: Access
    to the path '\\\\RAKESH-IT\\LeakLog\\pc-RAHUL-ACCOUNTS.json' is denied". The work had succeeded; only the
    report delivery failed, and it took the whole run down with it."""
    AGENT = nd_agent.FILES["networkdoctor-agent.ps1"]

    def test_a_refused_folder_cannot_throw_and_is_dropped_for_the_run(self):
        exe = "powershell" if os.name == "nt" else shutil.which("pwsh")
        if not exe:
            self.skipTest("no PowerShell on this machine")
        work = tempfile.mkdtemp()
        script = os.path.join(work, "t.ps1")
        block = self.AGENT[self.AGENT.index('$SendFail = ""'):self.AGENT.index("function Csv(")]
        with open(script, "w", encoding="utf-8") as f:
            f.write('$ErrorActionPreference = "Stop"\n' + block + f'''
$local = "{os.path.join(work, 'local').replace(chr(92), '/')}"
New-Item -ItemType Directory -Force -Path $local | Out-Null
$Central = "{os.path.join(work, 'no-such-share').replace(chr(92), '/')}"
Append "conn-X-202612.csv" "head" "line1"
Append "conn-X-202612.csv" "head" "line2"
[void](Write-Report (Join-Path $local "pc-X.json") '{{"hostname":"X"}}' $false $null)
"fail=" + [bool]$script:SendFail + " dead=" + [bool]$script:CentralDead + " dirs=" + ((Dirs).Count)
''')
        argv = [exe, "-NoProfile"] + (["-ExecutionPolicy", "Bypass"] if os.name == "nt" else []) + ["-File", script]
        out = subprocess.run(argv, capture_output=True, text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)       # it must not throw
        self.assertIn("fail=True dead=True dirs=1", out.stdout)
        with open(os.path.join(work, "local", "conn-X-202612.csv"), encoding="utf-8-sig") as f:
            rows = [ln for ln in f.read().splitlines() if ln.strip()]
        self.assertEqual(rows, ["head", "line1", "line2"])                 # local copy is complete
        self.assertTrue(os.path.isfile(os.path.join(work, "local", "pc-X.json")))

    def test_fix_mode_reports_a_failed_delivery_as_a_note_not_a_failure(self):
        self.assertIn('Set-Status "DONE|$freed|$(Get-Date -Format \'yyyy-MM-dd HH:mm\')|$note"', self.AGENT)
        self.assertIn("the cleaning itself is done", self.AGENT)
        cmd = nd_agent.FILES.get("fix-launch.cmd", "")
        self.assertIn('tokens=1,2,3,4 delims=|', cmd)                      # the launcher shows that note
        self.assertIn('if not "%%d"=="" echo    Note: %%d', cmd)
