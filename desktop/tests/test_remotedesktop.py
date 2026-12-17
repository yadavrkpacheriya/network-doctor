import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_remotedesktop as RD  # noqa: E402


class Security(unittest.TestCase):
    def setUp(self):
        self.r = RD.RemoteDesktop(data_dir=tempfile.mkdtemp())

    def test_no_control_without_allowlist(self):
        s = self.r.open("PC1", control=True)
        self.assertFalse(s["control"])

    def test_input_refused_without_control(self):
        self.r.open("PC1", control=True)       # control denied (not allowed)
        self.assertFalse(self.r.queue_input("PC1", [{"t": "move", "x": 1, "y": 2}]))

    def test_control_after_allowlist(self):
        self.r.set_allowed("PC1", True)
        s = self.r.open("PC1", control=True)
        self.assertTrue(s["control"])
        self.assertTrue(self.r.queue_input("PC1", [{"t": "move", "x": 1, "y": 2}]))

    def test_bad_token_rejected(self):
        self.r.open("PC1")
        self.assertEqual(self.r.agent_poll("PC1", "wrong"), {"active": False})

    def test_agent_gets_and_clears_input(self):
        self.r.set_allowed("PC1", True)
        s = self.r.open("PC1", control=True)
        self.r.queue_input("PC1", [{"t": "click", "btn": "left", "x": 5, "y": 6}])
        p = self.r.agent_poll("PC1", s["token"])
        self.assertEqual(len(p["inputs"]), 1)
        p2 = self.r.agent_poll("PC1", s["token"])
        self.assertEqual(len(p2["inputs"]), 0)

    def test_frame_roundtrip(self):
        s = self.r.open("PC1")
        self.assertTrue(self.r.agent_frame("PC1", s["token"], b"JPEG", {"w": 800, "h": 600}))
        fr, meta = self.r.latest_frame("PC1")
        self.assertEqual(fr, b"JPEG")
        self.assertEqual(meta["w"], 800)

    def test_oversized_frame_rejected(self):
        s = self.r.open("PC1")
        self.assertFalse(self.r.agent_frame("PC1", s["token"], b"x" * (RD._FRAME_MAX + 1)))

    def test_revoke_kills_live_control(self):
        self.r.set_allowed("PC1", True)
        self.r.open("PC1", control=True)
        self.r.set_allowed("PC1", False)
        self.assertFalse(self.r.sessions["PC1"].control)
        self.assertFalse(self.r.queue_command("PC1", "fix"))

    def test_close(self):
        self.r.open("PC1")
        self.assertTrue(self.r.close("PC1"))
        self.assertFalse(self.r.close("PC1"))

    def test_command_needs_control(self):
        self.r.open("PC1")           # view only
        self.assertFalse(self.r.queue_command("PC1", "fix"))

    def test_audit_written(self):
        self.r.set_allowed("PC1", True)
        self.r.open("PC1", control=True)
        self.assertTrue(any("open control" in ln for ln in self.r.audit_tail()))


if __name__ == "__main__":
    unittest.main()
