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

    def test_win10_without_tpm_flags_replace_as_hardware(self):
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "none",
                      "cpu": "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz"}, today=TODAY)
        self.assertEqual(a["verdict"], "REPLACE")        # supported CPU but no TPM 2.0 -> still replace
        self.assertTrue(any("TPM" in f for f in a["fixes"]))

    def test_win10_with_tpm2_and_modern_cpu_is_upgrade(self):
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "2.0",
                      "secure_boot": "on", "cpu": "Intel(R) Core(TM) i5-8250U CPU @ 1.60GHz"}, today=TODAY)
        self.assertEqual(a["verdict"], "UPGRADE")        # can upgrade to Win11 in place - keep the PC
        self.assertTrue(a["win11_capable"])

    def test_win10_old_cpu_is_replace_even_with_tpm(self):
        # 4th-gen Intel cannot run Win11 whatever the TPM says -> hardware replace.
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "2.0",
                      "secure_boot": "on", "cpu": "Intel(R) Core(TM) i5-4590 CPU @ 3.30GHz"}, today=TODAY)
        self.assertEqual(a["verdict"], "REPLACE")
        self.assertFalse(a["win11_capable"])
        self.assertEqual(a["checks"]["cpu_win11"], "fail")

    def test_upgrade_pc_with_low_ram_and_hdd_gets_smooth_use_advice(self):
        # Win11-capable but 4 GB RAM + HDD -> UPGRADE, plus clear "add RAM / add SSD" advice so it won't hang.
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "2.0", "secure_boot": "on",
                      "cpu": "Intel Core i5-8250U", "ram_gb": 4, "disks": [{"media": "HDD"}]}, today=TODAY)
        self.assertEqual(a["verdict"], "UPGRADE")
        self.assertEqual(a["checks"]["ram_ok"], "fail")
        self.assertEqual(a["checks"]["ssd_ok"], "fail")
        self.assertTrue(any("16 GB" in f for f in a["fixes"]))
        self.assertTrue(any("SSD" in f for f in a["fixes"]))
        self.assertTrue(a["smooth_fixes"])

    def test_upgrade_pc_with_good_ram_and_ssd_has_no_smooth_warnings(self):
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "2.0", "secure_boot": "on",
                      "cpu": "Intel Core i5-8250U", "ram_gb": 16, "disks": [{"media": "SSD"}],
                      "disk_free_gb": 120}, today=TODAY)
        self.assertEqual(a["verdict"], "UPGRADE")
        self.assertEqual(a["checks"]["ram_ok"], "pass")
        self.assertEqual(a["checks"]["ssd_ok"], "pass")
        self.assertEqual(a["smooth_fixes"], [])

    def test_ddr3_old_cpu_is_replace_with_ddr_note(self):
        # A DDR3-era CPU (Intel 4th-gen) can't run Win11 and adding RAM won't modernise it -> REPLACE + DDR note.
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "cpu": "Intel Core i5-4590",
                      "ram_gb": 8}, today=TODAY)
        self.assertEqual(a["verdict"], "REPLACE")
        self.assertEqual(a["checks"]["ddr4_plus"], "fail")

    def test_8gb_on_modern_cpu_still_wants_16gb(self):
        # 8 GB is no longer "ok" - a Win11-capable PC with 8 GB is told to go to 16 GB.
        a = D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "2.0", "secure_boot": "on",
                      "cpu": "Intel Core i5-8250U", "ram_gb": 8, "disks": [{"media": "SSD"}],
                      "disk_free_gb": 100}, today=TODAY)
        self.assertEqual(a["checks"]["ram_ok"], "fail")
        self.assertEqual(a["checks"]["ddr4_plus"], "pass")
        self.assertTrue(any("16 GB" in f for f in a["smooth_fixes"]))

    def test_reported_ram_just_under_16_counts_as_16(self):
        # Windows shows ~15.9 GB on a 16 GB PC (hardware-reserved RAM); must not be a false "NO" (Rakesh, 15 Dec).
        for ram, ok in ((15.9, "pass"), (16.0, "pass"), (31.9, "pass"), (7.8, "fail"), (8.0, "fail")):
            a = D.assess({"os_name": "Windows 11", "os_version": "10.0.22631",
                          "cpu": "Intel Core i5-8250U", "ram_gb": ram}, today=TODAY)
            self.assertEqual(a["checks"]["ram_ok"], ok, "ram=%s" % ram)

    def test_min_requirements_text_is_present(self):
        a = D.assess({"os_name": "Windows 11", "os_version": "10.0.22631"}, today=TODAY)
        self.assertIn("TPM 2.0", a["min_requirements"])
        self.assertIn("16 GB", a["min_requirements"])

    def test_cpu_generation_detection(self):
        self.assertEqual(D.cpu_win11_ready("Intel(R) Core(TM) i7-11700")[0], "yes")
        self.assertEqual(D.cpu_win11_ready("Intel(R) Core(TM) i5-7200U")[0], "no")
        self.assertEqual(D.cpu_win11_ready("AMD Ryzen 5 3600")[0], "yes")
        self.assertEqual(D.cpu_win11_ready("AMD Ryzen 7 1700")[0], "no")
        self.assertEqual(D.cpu_win11_ready("")[0], "unknown")

    def test_autologin_and_unactivated_fail_on_supported_os(self):
        a = D.assess({"os_name": "Windows 11", "os_version": "10.0.22631", "auto_login": "on",
                      "activated": "no", "encrypted": "on", "firewall": "on", "screen_lock": "on"}, today=TODAY)
        self.assertEqual(a["verdict"], "FIX")
        self.assertEqual(a["checks"]["no_autologin"], "fail")
        self.assertEqual(a["checks"]["activated"], "fail")

    def test_tpm_alone_does_not_fail_a_safe_supported_pc(self):
        # supported OS, all safeguards on, but TPM missing -> still OK (TPM is readiness info, not a DPDP fail)
        a = D.assess({"os_name": "Windows 11", "os_version": "10.0.22631", "encrypted": "on", "firewall": "on",
                      "windows_update": "on", "screen_lock": "on", "activated": "yes", "updates": "current",
                      "auto_login": "off", "tpm": "none"}, today=TODAY)
        self.assertEqual(a["verdict"], "OK")

    def test_summary_counts(self):
        res = [D.assess({"os_name": "Windows 10", "os_version": "10.0.19045", "tpm": "none",
                         "cpu": "Intel(R) Core(TM) i5-4590"}, today=TODAY),        # old CPU, no TPM -> REPLACE
               D.assess({"os_name": "Windows 10 Pro", "os_version": "10.0.19045", "tpm": "2.0", "secure_boot": "on",
                         "cpu": "Intel(R) Core(TM) i5-8250U"}, today=TODAY),        # modern + TPM -> UPGRADE
               D.assess({"os_name": "Windows 11", "os_version": "10.0.22631", "encrypted": "off"}, today=TODAY),
               D.assess({"os_name": "Windows 11", "os_version": "10.0.22631", "encrypted": "on",
                         "firewall": "on", "windows_update": "on", "screen_lock": "on"}, today=TODAY)]
        s = D.summary(res)
        self.assertEqual((s["REPLACE"], s["UPGRADE"], s["FIX"], s["OK"]), (1, 1, 1, 1))


if __name__ == "__main__":
    unittest.main()
