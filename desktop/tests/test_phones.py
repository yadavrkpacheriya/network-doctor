# -*- coding: utf-8 -*-
"""The phone-details data the mobile admin app shows (Rakesh, 19 Dec: a "Phone details" menu on his phone for
the sensitive-data handsets). nd_phones assembles the phone agent's reports; nd_endpoint must keep those
phones OUT of the PC list.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_endpoint as EP  # noqa: E402
import nd_phones as P     # noqa: E402


def _write(folder, name, obj):
    with open(os.path.join(folder, name), "w", encoding="utf-8") as f:
        if isinstance(obj, str):
            f.write(obj)
        else:
            json.dump(obj, f)


class PhoneDetails(unittest.TestCase):
    def _folder(self, tmp):
        _write(tmp, "pc-RnD_Phone_1.json", {
            "pc": "RnD_Phone_1", "kind": "phone", "agent": "1.1.0", "owner": "Arun", "dept": "R&D",
            "battery": 64, "site": "Office", "lat": 27.812, "lon": 76.435, "time": "2026-12-20T05:00:00Z",
            "trail": [{"lat": 27.811, "lon": 76.434, "at": "2026-12-20T04:58:00Z", "site": ""},
                      {"lat": 27.812, "lon": 76.435, "at": "2026-12-20T05:00:00Z", "site": "Office"}]})
        _write(tmp, "events-RnD_Phone_1.csv",
               "time,kind,detail\n2026-12-20T04:59:00Z,arrive,Office\n2026-12-20T05:01:00Z,open,com.whatsapp\n")
        _write(tmp, "usage-RnD_Phone_1.json", {
            "pc": "RnD_Phone_1", "kind": "phone", "apps": [
                {"package": "com.whatsapp", "name": "WhatsApp", "seconds": 5400, "rx_bytes": 800000000},
                {"package": "com.instagram.android", "name": "Instagram", "seconds": 3600}]})
        _write(tmp, "conn-RnD_Phone_1.json", {
            "pc": "RnD_Phone_1", "kind": "phone", "content": "metadata-only",
            "summary": {"calls_in": 3, "calls_out": 5, "calls_missed": 1, "sms_in": 2, "sms_out": 1},
            "calls": [{"number": "9876500000", "direction": "in", "seconds": 120}], "sms": []})
        _write(tmp, "activity-RnD_Phone_1.csv",
               "time,lat,lon,accuracy_m,site,battery\n2026-12-20T05:00:00Z,27.812,76.435,10,Office,64\n")
        # a normal PC report that must NOT appear as a phone
        _write(tmp, "pc-RAKESH-IT.json", {"hostname": "RAKESH-IT", "adapters": [{"ip": "192.168.0.70"}]})

    def test_a_phone_is_assembled_with_apps_and_call_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._folder(tmp)
            ph = P.phones(tmp)
            self.assertEqual(len(ph), 1)
            p = ph[0]
            self.assertEqual(p["id"], "RnD_Phone_1")
            self.assertEqual(p["owner"], "Arun")
            self.assertEqual(p["site"], "Office")
            self.assertEqual(len(p["apps"]), 2)
            self.assertEqual(p["apps"][0]["name"], "WhatsApp")
            self.assertEqual(p["calls"]["calls_out"], 5)
            self.assertEqual(p["content"], "metadata-only")
            # advanced agent: recent trail points + activity events surface to the admin app
            self.assertEqual(len(p["trail"]), 2)
            self.assertEqual(p["trail"][-1]["site"], "Office")
            kinds = [e["kind"] for e in p["events"]]
            self.assertIn("arrive", kinds)
            self.assertIn("open", kinds)
            self.assertEqual(p["events"][0]["kind"], "open")  # newest-first
            self.assertEqual(p["trail_points"], 1)

    def test_the_phone_never_shows_up_in_the_pc_list(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._folder(tmp)
            pcs = EP.read_reports(tmp)
            names = [str(d.get("hostname") or d.get("pc") or "") for d in pcs]
            self.assertIn("RAKESH-IT", names)
            self.assertNotIn("RnD_Phone_1", names)

    def test_no_phone_reports_is_an_empty_list_not_an_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "pc-RAKESH-IT.json", {"hostname": "RAKESH-IT", "adapters": []})
            self.assertEqual(P.phones(tmp), [])

    def test_a_phone_with_no_usage_yet_still_lists(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "pc-New_Phone.json", {"pc": "New_Phone", "kind": "phone", "battery": 90})
            ph = P.phones(tmp)
            self.assertEqual(len(ph), 1)
            self.assertEqual(ph[0]["apps"], [])
            self.assertEqual(ph[0]["calls"], {})

    def test_summary_line_is_plain(self):
        with tempfile.TemporaryDirectory() as tmp:
            self._folder(tmp)
            line = P.summary_line(P.phones(tmp)[0])
            self.assertIn("RnD_Phone_1", line)
            self.assertIn("Office", line)
            self.assertIn("64%", line)

    def test_corrupt_files_never_raise(self):
        with tempfile.TemporaryDirectory() as tmp:
            _write(tmp, "pc-Bad.json", "{ not json")
            _write(tmp, "pc-Ok.json", {"pc": "Ok", "kind": "phone"})
            ph = P.phones(tmp)
            self.assertEqual([p["id"] for p in ph], ["Ok"])


if __name__ == "__main__":
    unittest.main()
