# -*- coding: utf-8 -*-
"""The Inventory 'PCs with details' filter must show ONLY computers, never cameras/NVRs/router that also
carry a 'model' from the scan. (Bug: the filter checked for a model but not the category.)"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_tools as T  # noqa: E402

# Cameras/NVR/router can carry a 'model' from the scan, but never a report_time (they never run PC details).
ROUTER = {"name": "MikroTik", "category": "Router / Gateway", "model": "Routerboard.com", "report_time": ""}
NVR = {"name": "Office NVR", "category": "CCTV cameras / DVR", "model": "Millennial Net", "report_time": ""}
CAM = {"name": "Motor Store", "category": "CCTV cameras / DVR", "model": "", "report_time": ""}
# A PC that ran the details report - note: its scan category may even be blank; report_time is what counts.
PC_FULL = {"name": "RAKESH", "category": "Computers / laptops", "model": "ThinkCentre", "report_time": "now"}
PC_NOCAT = {"name": "ACCOUNTS", "category": "", "model": "OptiPlex", "report_time": "now"}
PC_BARE = {"name": "Reception", "category": "Computers / laptops", "model": "", "report_time": ""}
PRINTER = {"name": "HP", "category": "Printer", "model": "HP LaserJet", "report_time": ""}


def shown(rows, which):
    """Rows the Inventory list keeps for a given 'Show' choice (mirrors the tab's keep condition)."""
    out = []
    for r in rows:
        hide = (which == "PCs with details" and not T.pc_has_details(r) or
                which == "PCs without details" and (r["model"] or not T.is_computer(r)))
        if not hide:
            out.append(r["name"])
    return out


class PcsWithDetails(unittest.TestCase):
    def test_only_reporting_pcs_are_shown_not_cameras(self):
        rows = [ROUTER, NVR, CAM, PC_FULL, PC_NOCAT, PC_BARE, PRINTER]
        self.assertEqual(shown(rows, "PCs with details"), ["RAKESH", "ACCOUNTS"])

    def test_a_camera_with_a_model_is_not_a_pc(self):
        self.assertFalse(T.pc_has_details(NVR))        # has a model from the scan, but no report
        self.assertFalse(T.pc_has_details(ROUTER))
        self.assertFalse(T.pc_has_details(PRINTER))
        self.assertTrue(T.pc_has_details(PC_FULL))
        self.assertTrue(T.pc_has_details(PC_NOCAT))    # a PC that reported, even with no scan category

    def test_without_details_lists_only_computers_that_did_not_report(self):
        rows = [NVR, PC_FULL, PC_BARE]
        self.assertEqual(shown(rows, "PCs without details"), ["Reception"])

    def test_count_of_pcs_with_details_excludes_cameras(self):
        rows = [ROUTER, NVR, CAM, PC_FULL, PC_NOCAT, PC_BARE, PRINTER]
        self.assertEqual(sum(1 for r in rows if T.pc_has_details(r)), 2)


class DisksAndFirmware(unittest.TestCase):
    def test_disks_list_becomes_readable_text_not_a_raw_dict(self):
        # Rakesh, 15 Dec: Disks column showed {'smart': 'Healthy', ...}. Must be plain words.
        d = [{"name": "Samsung SSD 870", "media": "SSD", "size_gb": 500, "verdict": "Good"},
             {"name": "ST1000", "media": "HDD", "size_gb": 1000, "health_pct": 55, "read_errors": 10,
              "verdict": "Replace"}]
        txt = T.disks_text(d)
        self.assertNotIn("{", txt)
        self.assertNotIn("'smart'", txt)
        self.assertIn("Samsung SSD 870", txt)
        self.assertIn("Good", txt)
        self.assertIn("Replace", txt)
        self.assertIn("bad sector", txt)

    def test_disks_accepts_old_plain_string_and_none(self):
        self.assertEqual(T.disks_text("SSD 256GB"), "SSD 256GB")
        self.assertEqual(T.disks_text(None), "")

    def test_clean_hw_renders_disks_and_keeps_firmware_and_last_update(self):
        hw = {"disks": [{"name": "WD Blue", "media": "SSD", "size_gb": 250, "verdict": "Good"}],
              "firmware": "1.12.0", "bios": "1.12.0", "last_update": "2026-11-30"}
        out = T.clean_hw(hw)
        self.assertNotIn("{", out["disks"])
        self.assertIn("WD Blue", out["disks"])
        self.assertEqual(out.get("last_update"), "2026-11-30")


if __name__ == "__main__":
    unittest.main()
