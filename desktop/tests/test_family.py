import tempfile, time, unittest
import nd_family as F


def _tue_10am():
    # Tuesday (weekday=1), 10:00 local - inside a normal work day
    return time.mktime((2026, 12, 29, 10, 0, 0, 0, 0, -1))


def _tue_23_30():
    return time.mktime((2026, 12, 29, 23, 30, 0, 0, 0, -1))


def _sat_10am():
    # Saturday (weekday=5)
    return time.mktime((2026, 12, 27, 10, 0, 0, 0, 0, -1))


class ProfileCRUD(unittest.TestCase):
    def setUp(self): self.d = tempfile.mkdtemp()

    def test_create_and_list(self):
        r = F.create(self.d, "Riya", 12)
        self.assertTrue(r["ok"])
        self.assertEqual(1, len(F.list_profiles(self.d)))

    def test_empty_name_rejected(self):
        self.assertFalse(F.create(self.d, "")["ok"])

    def test_unique_id_on_duplicate_name(self):
        a = F.create(self.d, "Riya")["id"]
        b = F.create(self.d, "Riya")["id"]
        self.assertNotEqual(a, b)

    def test_delete(self):
        pid = F.create(self.d, "Riya")["id"]
        self.assertTrue(F.delete(self.d, pid))
        self.assertFalse(F.delete(self.d, "nope"))


class DeviceLinking(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya")["id"]

    def test_link_mac(self):
        r = F.link_device(self.d, self.pid, "mac", "AA:BB:CC:DD:EE:FF")
        self.assertTrue(r["ok"])

    def test_bad_kind_rejected(self):
        self.assertFalse(F.link_device(self.d, self.pid, "oops", "x")["ok"])

    def test_double_link_is_idempotent(self):
        F.link_device(self.d, self.pid, "mac", "AA:BB:CC:00:00:01")
        r = F.link_device(self.d, self.pid, "mac", "AA:BB:CC:00:00:01")
        self.assertEqual("already linked", r["action"])

    def test_unlink(self):
        F.link_device(self.d, self.pid, "mac", "AA:BB:CC:00:00:01")
        self.assertTrue(F.unlink_device(self.d, self.pid, "AA:BB:CC:00:00:01"))


class SchedulingLogic(unittest.TestCase):

    def test_no_schedule_means_no_block(self):
        p = {"blocked_hours": [], "weekend_hours": [], "sleep_days": [0,1,2,3,4]}
        self.assertFalse(F.in_blocked_hours(p, _tue_10am()))

    def test_simple_window_during(self):
        p = {"blocked_hours": [{"from": "09:00", "to": "12:00"}], "weekend_hours": [], "sleep_days": [0,1,2,3,4]}
        self.assertTrue(F.in_blocked_hours(p, _tue_10am()))

    def test_simple_window_outside(self):
        p = {"blocked_hours": [{"from": "14:00", "to": "16:00"}], "weekend_hours": [], "sleep_days": [0,1,2,3,4]}
        self.assertFalse(F.in_blocked_hours(p, _tue_10am()))

    def test_overnight_window_wraps(self):
        p = {"blocked_hours": [{"from": "22:00", "to": "07:00"}], "weekend_hours": [], "sleep_days": [0,1,2,3,4]}
        self.assertTrue(F.in_blocked_hours(p, _tue_23_30()))         # 23:30 in 22-07 → blocked
        self.assertFalse(F.in_blocked_hours(p, _tue_10am()))          # 10:00 outside

    def test_weekend_uses_weekend_schedule(self):
        p = {"blocked_hours": [{"from": "22:00", "to": "07:00"}],
             "weekend_hours": [{"from": "00:00", "to": "12:00"}], "sleep_days": [0,1,2,3,4]}
        self.assertTrue(F.in_blocked_hours(p, _sat_10am()))           # Sat 10:00 falls in 00-12 weekend
        self.assertFalse(F.in_blocked_hours(p, _tue_10am()))          # Tue 10:00 free

    def test_daily_cap_counts(self):
        p = {"daily_cap_mins": 60, "usage_today": {"date": time.strftime("%Y-%m-%d"), "mins": 59}}
        self.assertFalse(F.over_daily_cap(p))
        p["usage_today"]["mins"] = 60
        self.assertTrue(F.over_daily_cap(p))

    def test_daily_cap_resets_on_new_day(self):
        p = {"daily_cap_mins": 60, "usage_today": {"date": "2000-01-01", "mins": 300}}
        self.assertFalse(F.over_daily_cap(p))

    def test_unlock_covers_block(self):
        p = {"blocked_hours": [{"from": "09:00", "to": "12:00"}], "weekend_hours": [],
             "sleep_days": [0,1,2,3,4],
             "unlocks": [{"until": "11:30", "site": "*"}]}
        # Tue 10:00 is in blocked hours but 10 < 11:30 unlock-until
        block, _ = F.should_block_now(p, _tue_10am())
        self.assertFalse(block)


class UnlockGrant(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya")["id"]

    def test_grant_adds_an_unlock_entry(self):
        r = F.grant_unlock(self.d, self.pid, minutes=30)
        self.assertTrue(r["ok"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(1, len(p["unlocks"]))

    def test_grants_capped_to_last_10(self):
        for _ in range(15):
            F.grant_unlock(self.d, self.pid, minutes=5)
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(10, len(p["unlocks"]))


class UsageRecording(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya")["id"]

    def test_record_accumulates(self):
        F.record_usage(self.d, self.pid, 15)
        F.record_usage(self.d, self.pid, 20)
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(35, p["usage_today"]["mins"])


if __name__ == "__main__":
    unittest.main()
