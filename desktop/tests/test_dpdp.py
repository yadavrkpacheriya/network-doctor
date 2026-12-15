"""DPDP device-readiness cross-check (nd_dpdp.py)."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_dpdp as D  # noqa: E402

TODAY = datetime.date(2026, 12, 15)   # after Windows 10 end-of-support (14 Oct 2025)


class OsSupport(unittest.TestCase):
    def test_win11_supported(self):
        self.assertEqual(D.os_support("Windows 11 Pro", "10.0.22631", TODAY)[0], "supported")

    def test_win10_is_eol_after_oct_2025(self):
        self.assertEqual(D.os_support("Windows 10 Pro", "10.0.19045", TODAY)[0], "eol")

    def test_win10_supported_before_eol(self):
        self.assertEqual(D.os_support("Windows 10 Pro", "10.0.19045", datetime.date(2025, 1, 1))[0], "supported")

    def test_win7_eol(self):
        self.assertEqual(D.os_support("Windows 7", "6.1.7601", TODAY)[0], "eol")

    def test_blank_os_is_unknown(self):
        self.assertEqual(D.os_support("", "", TODAY)[0], "unknown")


class Assess(unittest.TestCase):
    def test_eol_os_is_replace(self):
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045",
                      "encrypted": "on", "firewall": "on", "screen_lock": "on", "antivirus": "Defender"}, today=TODAY)
        self.assertEqual(a["verdict"], "REPLACE")

    def test_supported_but_unencrypted_is_fix(self):
        a = D.assess({"os_name": "Windows 11", "os_version": "10.0.22631",
                      "encrypted": "off", "firewall": "on", "screen_lock": "on", "antivirus": "Defender"}, today=TODAY)
        self.assertEqual(a["verdict"], "FIX")
        self.assertTrue(any("BitLocker" in f for f in a["fixes"]))

    def test_all_safeguards_on_is_ok(self):
        a = D.assess({"os_name": "Windows 11 Pro", "os_version": "10.0.22631", "encrypted": "on",
                      "firewall": "on", "windows_update": "on", "screen_lock": "on", "antivirus": "Defender"}, today=TODAY)
        self.assertEqual(a["verdict"], "OK")

    def test_unknown_fields_do_not_fail_a_pc(self):
        # a PC that only reports a supported OS and nothing else must not be marked FIX on blanks
        a = D.assess({"os_name": "Windows 11", "os_version": "10.0.22631"}, today=TODAY)
        self.assertEqual(a["verdict"], "OK")
        self.assertEqual(a["checks"]["encrypted"], "unknown")

    def test_summary_counts(self):
        res = [D.assess({"os_name": "Windows 10", "os_version": "10.0.19045"}, today=TODAY),
               D.assess({"os_name": "Windows 11", "os_version": "10.0.22631", "encrypted": "off"}, today=TODAY),
               D.assess({"os_name": "Windows 11", "os_version": "10.0.22631", "encrypted": "on",
                         "firewall": "on", "windows_update": "on", "screen_lock": "on"}, today=TODAY)]
        s = D.summary(res)
        self.assertEqual((s["REPLACE"], s["FIX"], s["OK"]), (1, 1, 1))


if __name__ == "__main__":
    unittest.main()
