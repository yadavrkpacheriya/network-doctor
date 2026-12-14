"""Rakesh, 14 Dec: "still many devices are showing stale till now".

Causes fixed:
  1. Live PCs freshness ignored the one file every running agent sends EVERY MINUTE over HTTP - its day timeline
     (activity-<PC>-<date>.csv in private/) - so a reporting PC with no internet connections open and a details file
     older than an hour went STALE.
  2. The freshness used one copy per file name (the LARGEST .csv), so a big old share copy hid the fresh HTTP copy.
  3. The app's LAN port refused prog-*.json (and threw away usage-*.json, which names its PC "pc", not "hostname").
     A refusal without a "size" makes the agent's Sync-Http abandon the whole pass and back off ~5 min.
  4. A PC IT paused said "agent isn't reporting (restart it)" instead of "paused by IT".
"""
import json
import os
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import nd_agentdrop as AD  # noqa: E402
import nd_endpoint as EP  # noqa: E402


def _write(path, text, mtime):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    os.utime(path, (mtime, mtime))


class LivePcsFreshness(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.now = time.time()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def _pc(self, name, age_s):
        _write(os.path.join(self.d, "pc-%s.json" % name), json.dumps({"hostname": name}), self.now - age_s)

    def _rows(self, folder=None):
        return {r["pc"]: r for r in EP.live_pcs(folder or self.d, now=self.now)}

    def test_activity_timeline_in_private_keeps_a_pc_live(self):
        # details file 2 h old (agent drift), no conn/health - but the per-minute timeline arrived 40 s ago
        self._pc("GOVIND", 7200)
        _write(os.path.join(self.d, "private", "activity-GOVIND-20261214.csv"), "epoch,state\n1,active\n",
               self.now - 40)
        r = self._rows()["GOVIND"]
        self.assertFalse(r["stale"])
        self.assertEqual(r["fresh"], "live")

    def test_really_silent_pc_is_still_stale(self):
        self._pc("OFFPC", 7200)
        _write(os.path.join(self.d, "private", "activity-OFFPC-20261214.csv"), "x\n", self.now - 5400)
        r = self._rows()["OFFPC"]
        self.assertTrue(r["stale"])
        self.assertTrue(r["fresh"].startswith("STALE"))

    def test_hyphenated_names_get_their_own_heartbeat(self):
        self._pc("RAHUL", 7200)
        self._pc("RAHUL-ACCOUNTS", 7200)
        _write(os.path.join(self.d, "private", "activity-RAHUL-ACCOUNTS-20261214.csv"), "x\n", self.now - 30)
        rows = self._rows()
        self.assertFalse(rows["RAHUL-ACCOUNTS"]["stale"])
        self.assertTrue(rows["RAHUL"]["stale"])

    def test_newest_copy_wins_not_the_largest(self):
        share, drop = os.path.join(self.d, "share"), os.path.join(self.d, "drop")
        _write(os.path.join(share, "pc-ANIL.json"), json.dumps({"hostname": "ANIL"}), self.now - 9000)
        _write(os.path.join(share, "conn-ANIL-202612.csv"), "x" * 5000, self.now - 9000)   # big, old
        _write(os.path.join(drop, "conn-ANIL-202612.csv"), "x" * 10, self.now - 60)        # small, fresh (HTTP)
        r = self._rows([share, drop])["ANIL"]
        self.assertFalse(r["stale"])

    def test_text_report_counts_as_alive(self):
        self._pc("HR", 7200)
        _write(os.path.join(self.d, "report-HR-20261214.txt"), "x\n", self.now - 120)
        self.assertFalse(self._rows()["HR"]["stale"])

    def test_newest_report_times_never_raises(self):
        self.assertEqual(EP.newest_report_times(os.path.join(self.d, "missing"), ["A"]), {})
        self.assertEqual(EP.newest_report_times(self.d, []), {})


class AgentDropAcceptsWhatTheAgentSends(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d, ignore_errors=True)

    def test_prog_json_is_a_valid_name(self):
        self.assertTrue(AD.valid_name("prog-GOVIND.json"))
        self.assertTrue(AD.valid_name("usage-GOVIND.json"))
        self.assertTrue(AD.valid_name("pc-GOVIND.json"))
        self.assertFalse(AD.valid_name("prog-GOVIND.csv"))
        self.assertFalse(AD.valid_name("conn-GOVIND-202612.json"))

    def test_prog_json_is_stored(self):
        body = json.dumps({"pc": "GOVIND", "state": "RUNNING", "step": 3}).encode()
        code, ans = AD.accept(self.d, "prog-GOVIND.json", 0, True, body)
        self.assertEqual(code, 200)
        self.assertEqual(ans["size"], len(body))
        self.assertTrue(os.path.isfile(os.path.join(self.d, "prog-GOVIND.json")))

    def test_usage_json_names_its_pc_as_pc(self):
        body = ("﻿" + json.dumps({"pc": "GOVIND", "apps": [], "history": []})).encode("utf-8")
        code, _ = AD.accept(self.d, "usage-GOVIND.json", 0, True, body)
        self.assertEqual(code, 200)
        self.assertTrue(os.path.isfile(os.path.join(self.d, "usage-GOVIND.json")))

    def test_pc_json_still_needs_hostname(self):
        code, ans = AD.accept(self.d, "pc-X.json", 0, True, json.dumps({"pc": "X"}).encode())
        self.assertEqual(code, 400)
        self.assertIn("size", ans)

    def test_big_usage_json_up_to_one_piece_is_kept(self):
        hist = [{"url": "https://example.com/" + "a" * 400, "title": "t" * 100} for _ in range(500)]
        body = json.dumps({"pc": "GOVIND", "history": hist}).encode()
        self.assertGreater(len(body), 256 * 1024)
        self.assertLessEqual(len(body), AD.MAX_PIECE)
        self.assertEqual(AD.accept(self.d, "usage-GOVIND.json", 0, True, body)[0], 200)

    def test_every_json_the_agent_syncs_is_accepted(self):
        # Sync-Http's upload pattern: ((pc|prog|usage)-.+\.json|...). Each must be a valid name, or one refusal
        # without a "size" aborts the agent's whole delivery pass.
        with open(os.path.join(os.path.dirname(__file__), "..", "..", "endpoint", "networkdoctor-agent.ps1"),
                  encoding="utf-8") as f:
            src = f.read()
        self.assertIn("(pc|prog|usage)-.+\\.json", src)
        for kind in ("pc", "prog", "usage"):
            self.assertTrue(AD.valid_name("%s-SOMEPC.json" % kind), kind)


try:
    import NetworkDoctor as _ND
except Exception:                         # tkinter missing on the headless box - the Windows build has it
    _ND = None


@unittest.skipIf(_ND is None, "tkinter not available")
class StaleReasons(unittest.TestCase):
    def test_paused_pc_says_paused_not_restart(self):
        import NetworkDoctor as ND
        rows = [{"pc": "A"}, {"pc": "B"}, {"pc": "C"}]
        ping = {"A": "on the network but its agent isn't reporting", "B": "off, asleep, or off the network"}
        out = ND.stale_reasons(rows, ping, lambda pc: pc == "A")
        self.assertEqual(out["A"], ND.PAUSED_REASON)
        self.assertEqual(out["B"], ping["B"])
        self.assertNotIn("C", out)

    def test_paused_check_failure_falls_back_to_ping(self):
        import NetworkDoctor as ND

        def boom(_pc):
            raise RuntimeError("x")
        out = ND.stale_reasons([{"pc": "A"}], {"A": "off"}, boom)
        self.assertEqual(out["A"], "off")


if __name__ == "__main__":
    unittest.main()
