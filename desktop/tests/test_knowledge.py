import tempfile
import unittest

import nd_knowledge as K


class SignatureNormalisation(unittest.TestCase):
    def test_pc_hostnames_become_tokens(self):
        self.assertEqual(K._norm("agent stale on RAKESH-PC"), K._norm("agent stale on MAYANK-PC"))

    def test_ips_become_tokens(self):
        self.assertEqual(K._norm("cannot ping 192.168.0.1"), K._norm("cannot ping 10.0.0.5"))

    def test_numbers_become_tokens(self):
        self.assertEqual(K._norm("3 stale PCs"), K._norm("17 stale PCs"))


class LearnAndSuggest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_a_learned_fix_is_suggested_for_the_same_problem(self):
        K.learn(self.d, "agent stale on RAKESH-PC", "Run push_agent_update", worked=True)
        s = K.suggest(self.d, "agent stale on MAYANK-PC")        # different host, same problem
        self.assertIsNotNone(s)
        self.assertEqual("Run push_agent_update", s["fix"])

    def test_confidence_rises_with_repeated_wins(self):
        for _ in range(3):
            K.learn(self.d, "DNS fails", "Flush DNS cache", worked=True)
        s = K.suggest(self.d, "DNS fails")
        self.assertGreater(s["confidence"], 0.7)
        self.assertEqual(3, s["times_used"])

    def test_a_failed_fix_lowers_confidence(self):
        K.learn(self.d, "Router unreachable", "Reboot router", worked=True)
        for _ in range(3):
            K.learn(self.d, "Router unreachable", "Reboot router", worked=False)
        s = K.suggest(self.d, "Router unreachable")
        self.assertIsNone(s, "a repeatedly-failed fix should not be surfaced")

    def test_forget_removes_an_entry(self):
        sig = K.learn(self.d, "Some problem", "Some fix", worked=True)
        self.assertTrue(K.forget(self.d, sig))
        self.assertIsNone(K.suggest(self.d, "Some problem"))

    def test_eviction_keeps_the_kb_bounded(self):
        for i in range(K.MAX_ENTRIES + 20):
            K.learn(self.d, f"Unique problem {i}", f"Fix {i}", worked=True)
        self.assertLessEqual(len(K.load(self.d)), K.MAX_ENTRIES)


if __name__ == "__main__":
    unittest.main()
