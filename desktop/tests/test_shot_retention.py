"""Screenshots: small routine shots that auto-delete after 7 days unless Kept, full-res only on demand
(Rakesh, 12 Dec: "make their low like archive ... if i did not save specifically then it should auto delete in 7 days")."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_endpoint as EP  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
AGENT = open(os.path.join(HERE, "..", "..", "endpoint", "networkdoctor-agent.ps1"), encoding="utf-8").read()


def _touch(path, age_days=0.0):
    with open(path, "wb") as f:
        f.write(b"\xff\xd8\xff\xe0jpegish")
    if age_days:
        t = time.time() - age_days * 86400
        os.utime(path, (t, t))


class ShotRetention(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.d = tempfile.mkdtemp()
        self.priv = EP.private_dir(self.d)
        os.makedirs(self.priv, exist_ok=True)

    def test_old_shots_are_deleted_after_7_days(self):
        old = os.path.join(self.priv, "shot-PC1-20260101-100000.jpg")
        new = os.path.join(self.priv, "shot-PC1-20260101-100100.jpg")
        _touch(old, age_days=9)
        _touch(new, age_days=1)
        removed = EP.prune_shots(self.d, days=7)
        self.assertEqual(removed, 1)
        self.assertFalse(os.path.exists(old))   # older than 7 days -> gone
        self.assertTrue(os.path.exists(new))    # within 7 days -> stays

    def test_kept_shot_survives(self):
        p = os.path.join(self.priv, "shot-PC1-20260101-100000.jpg")
        _touch(p, age_days=30)
        self.assertTrue(EP.set_shot_keep("shot-PC1-20260101-100000.jpg", True, self.d))
        removed = EP.prune_shots(self.d, days=7)
        self.assertEqual(removed, 0)
        self.assertTrue(os.path.exists(p))      # explicitly kept -> never auto-deleted

    def test_full_res_on_demand_shot_is_kept_by_default(self):
        p = os.path.join(self.priv, "shot-PC1-20260101-100000-full.jpg")
        _touch(p, age_days=30)
        removed = EP.prune_shots(self.d, days=7)
        self.assertEqual(removed, 0)
        self.assertTrue(os.path.exists(p))      # a deliberate full capture is treated as kept

    def test_unkeep_lets_it_expire_again(self):
        p = os.path.join(self.priv, "shot-PC1-20260101-100000.jpg")
        _touch(p, age_days=30)
        EP.set_shot_keep("shot-PC1-20260101-100000.jpg", True, self.d)
        EP.set_shot_keep("shot-PC1-20260101-100000.jpg", False, self.d)
        self.assertEqual(EP.prune_shots(self.d, days=7), 1)
        self.assertFalse(os.path.exists(p))

    def test_keep_list_is_tidied_when_file_gone(self):
        EP.set_shot_keep("shot-PC1-gone.jpg", True, self.d)
        self.assertIn("shot-PC1-gone.jpg", EP.load_shot_keep(self.d))
        EP.prune_shots(self.d, days=7)
        self.assertNotIn("shot-PC1-gone.jpg", EP.load_shot_keep(self.d))  # no dangling keep entries

    def test_encrypted_shot_respected(self):
        p = os.path.join(self.priv, "shot-PC1-20260101-100000.jpg.enc")
        _touch(p, age_days=30)
        self.assertEqual(EP.prune_shots(self.d, days=7), 1)   # .enc shots age out too
        self.assertFalse(os.path.exists(p))


class AgentFullShotFlag(unittest.TestCase):
    def test_routine_shot_is_small_and_full_is_on_demand(self):
        # the in-session helper picks size from the flag file the agent drops
        self.assertIn("shot-full.flag", AGENT)
        self.assertIn("960.0", AGENT)                    # routine shots capped at 960px wide
        self.assertIn("if ($full)", AGENT)

    def test_on_demand_capture_requests_full(self):
        self.assertIn("Capture-Screen -Full:$wantNow", AGENT)

    def test_full_shots_named_distinctly(self):
        self.assertIn('$suffix = if ($Full) { "-full" }', AGENT)


if __name__ == "__main__":
    unittest.main()
