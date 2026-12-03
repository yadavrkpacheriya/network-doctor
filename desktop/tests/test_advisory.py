"""3 Dec: issues the app can't fix on an unmanaged LAN (loop/storm/multicast/internet_down) must be ADVISORY -
raised with one physical action, never escalated as 'a permanent fix is better than patching again'. That false
promise was the source of the recurring-issue noise (same storm raised 37x)."""
import time, unittest
import nd_brain as B


class AdvisoryIssuesAreNotEscalatedAsFixable(unittest.TestCase):
    def test_classify_kinds(self):
        for k in ("loop", "storm", "multicast", "internet_down", "broadcast_storm"):
            self.assertTrue(B.is_advisory(k), k)
        for k in ("ip_conflict", "dhcp_conflict", "bruteforce", "arp_spoof"):
            self.assertFalse(B.is_advisory(k), k)

    def test_advisory_not_in_auto_safe(self):
        # the app must never try to auto-apply a fix it does not have
        for k in ("loop", "multicast"):
            self.assertNotIn(k, B.AUTO_SAFE, k)

    def test_recurring_report_flags_advisory_and_carries_action(self):
        now = time.time()
        kb = {"recur": {"storm|x": [now - i for i in range(5)],
                        "ip_conflict|y": [now - i for i in range(5)]}}
        rep = {r["kind"]: r for r in B.recurring_report(kb, now=now)}
        self.assertTrue(rep["storm"]["advisory"])
        self.assertIsNone(rep["storm"]["recipe"])
        self.assertTrue(rep["storm"]["action"])            # a real physical instruction
        self.assertFalse(rep["ip_conflict"]["advisory"])   # fixable kinds unchanged
        self.assertIsNotNone(rep["ip_conflict"]["recipe"])

    def test_fixable_sorts_before_advisory(self):
        now = time.time()
        kb = {"recur": {"storm|x": [now - i for i in range(9)],       # higher count
                        "ip_conflict|y": [now - i for i in range(3)]}}  # lower count
        rep = B.recurring_report(kb, now=now)
        self.assertFalse(rep[0]["advisory"])   # fixable first despite lower count

    def test_decide_why_is_honest_for_advisory(self):
        now = time.time()
        kb = B.blank()
        B.learn_text(kb, "broadcast storm flooding the network", "storm")
        for _ in range(4):
            B.recurrence(kb, "storm|", now)
        out = B.decide(kb, "Broadcast storm: 5000 broadcasts/s", recipe_kind="storm", now=now)
        why = " ".join(out.get("why", []))
        if out.get("recurring"):
            self.assertIn("cannot fix it in software", why)
            self.assertNotIn("permanent fix is better", why)


if __name__ == "__main__":
    unittest.main()
