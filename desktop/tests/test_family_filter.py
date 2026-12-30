import tempfile, unittest
import nd_family as F
import nd_family_filter as FF


class CategoryLists(unittest.TestCase):

    def test_known_categories_have_domains(self):
        for c in FF.list_categories():
            self.assertTrue(FF.category_domains(c), f"{c} has no domains")

    def test_unknown_category_returns_empty(self):
        self.assertEqual([], FF.category_domains("made_up"))

    def test_presets_reference_known_categories(self):
        known = set(FF.list_categories())
        for name, cats in [(p, FF.preset_categories(p)) for p in FF.list_presets()]:
            for c in cats:
                self.assertIn(c, known, f"preset {name} references unknown cat {c}")

    def test_resolve_age_bands(self):
        self.assertEqual("under_8",   FF.resolve_age_preset(5))
        self.assertEqual("8_to_12",   FF.resolve_age_preset(10))
        self.assertEqual("13_to_17",  FF.resolve_age_preset(15))
        self.assertEqual("none",      FF.resolve_age_preset(25))
        self.assertEqual("none",      FF.resolve_age_preset(0))

    def test_all_blocked_domains_dedup(self):
        # social + games share no domains, adult + gambling share none, so count = sum
        a = FF.category_domains("adult")
        b = FF.category_domains("gambling")
        combined = FF.all_blocked_domains(["adult", "gambling"])
        self.assertEqual(len(a) + len(b), len(combined))
        self.assertEqual(len(set(combined)), len(combined))     # no dup

    def test_all_blocked_domains_handles_empty(self):
        self.assertEqual([], FF.all_blocked_domains([]))
        self.assertEqual([], FF.all_blocked_domains(None))


class SocialKeywordMatcher(unittest.TestCase):

    def test_clean_message_no_match(self):
        self.assertEqual([], FF.match_keywords("hi mom, picking up groceries"))

    def test_crisis_phrase_matches(self):
        hits = FF.match_keywords("sometimes i want to die")
        self.assertIn("want to die", hits)

    def test_case_insensitive(self):
        self.assertIn("kms", FF.match_keywords("ugh KMS literally"))

    def test_hindi_phrase_matches(self):
        hits = FF.match_keywords("yaar mar jaunga aisa to")
        self.assertIn("mar jaunga", hits)

    def test_custom_keyword_list(self):
        hits = FF.match_keywords("anything about XYZ123", ["xyz123"])
        self.assertEqual(["xyz123"], hits)


class AgePresetAndCategoryBlocks(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya", 10)["id"]     # 8-12 band

    def test_new_profile_auto_gets_age_preset(self):
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual("8_to_12", p["age_preset"])

    def test_apply_age_preset_sets_categories(self):
        r = F.apply_age_preset(self.d, self.pid, "13_to_17")
        self.assertTrue(r["ok"])
        self.assertIn("adult", r["categories"])
        # 13_to_17 should NOT block games (per our preset)
        self.assertNotIn("games", r["categories"])

    def test_apply_unknown_preset_rejected(self):
        self.assertFalse(F.apply_age_preset(self.d, self.pid, "oops")["ok"])

    def test_block_category_adds(self):
        r = F.block_category(self.d, self.pid, "games")
        self.assertTrue(r["ok"])
        self.assertIn("games", r["categories"])

    def test_block_unknown_category_rejected(self):
        self.assertFalse(F.block_category(self.d, self.pid, "bogus")["ok"])

    def test_unblock_category_removes(self):
        F.block_category(self.d, self.pid, "games")
        self.assertTrue(F.unblock_category(self.d, self.pid, "games"))
        p = F.load(self.d)["profiles"][self.pid]
        self.assertNotIn("games", p["blocked_categories"])

    def test_all_blocked_sites_merges_explicit_and_categories(self):
        F.set_blocks(self.d, self.pid, sites=["example.com"])
        F.block_category(self.d, self.pid, "adult")
        p = F.load(self.d)["profiles"][self.pid]
        sites = F.all_blocked_sites(p)
        self.assertIn("example.com", sites)
        self.assertIn("pornhub.com", sites)     # from adult category


class UnlockRequestFlow(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya", 10)["id"]

    def test_request_adds_to_inbox(self):
        r = F.request_unlock(self.d, self.pid, reason="finish video", minutes=15)
        self.assertTrue(r["ok"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(1, len(p["pending_unlock_requests"]))

    def test_approve_removes_from_inbox_and_grants_unlock(self):
        r = F.request_unlock(self.d, self.pid, minutes=20, site="youtube.com")
        req_id = r["request_id"]
        ok = F.approve_unlock_request(self.d, self.pid, req_id)
        self.assertTrue(ok["ok"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(0, len(p["pending_unlock_requests"]))
        self.assertEqual(1, len(p["unlocks"]))

    def test_deny_removes_without_granting(self):
        r = F.request_unlock(self.d, self.pid, minutes=20)
        self.assertTrue(F.deny_unlock_request(self.d, self.pid, r["request_id"]))
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(0, len(p["pending_unlock_requests"]))
        self.assertEqual(0, len(p["unlocks"]))

    def test_approve_unknown_request_rejected(self):
        self.assertFalse(F.approve_unlock_request(self.d, self.pid, "nope")["ok"])


class InstalledAppsTracking(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya", 10)["id"]

    def test_first_report_everything_is_new(self):
        r = F.update_installed_apps(self.d, self.pid, ["com.whatsapp", "com.spotify"])
        self.assertTrue(r["ok"])
        self.assertEqual(sorted(["com.whatsapp", "com.spotify"]), r["new"])

    def test_second_report_only_new_installs(self):
        F.update_installed_apps(self.d, self.pid, ["com.whatsapp"])
        r = F.update_installed_apps(self.d, self.pid, ["com.whatsapp", "com.tiktok"])
        self.assertEqual(["com.tiktok"], r["new"])

    def test_detects_removed(self):
        F.update_installed_apps(self.d, self.pid, ["com.whatsapp", "com.tiktok"])
        r = F.update_installed_apps(self.d, self.pid, ["com.whatsapp"])
        self.assertEqual(["com.tiktok"], r["removed"])


class SocialAlertAndLiveView(unittest.TestCase):

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.pid = F.create(self.d, "Riya", 10)["id"]

    def test_social_alert_stored(self):
        self.assertTrue(F.record_social_alert(self.d, self.pid, "WhatsApp",
                                                "i want to die", ["want to die"]))
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(1, len(p["social_alerts"]))
        self.assertEqual("WhatsApp", p["social_alerts"][0]["app"])

    def test_social_alerts_capped_at_50(self):
        for i in range(70):
            F.record_social_alert(self.d, self.pid, "WhatsApp", f"msg {i}", ["x"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(50, len(p["social_alerts"]))

    def test_live_view_returns_snapshot(self):
        F.record_last_seen(self.d, self.pid, foreground_app="com.tiktok", location="Home")
        F.request_unlock(self.d, self.pid, minutes=10)
        p = F.load(self.d)["profiles"][self.pid]
        v = F.live_view(p)
        self.assertEqual("Riya", v["name"])
        self.assertEqual("com.tiktok", v["foreground_app"])
        self.assertEqual("Home", v["location"])
        self.assertEqual(1, len(v["pending_unlock_requests"]))


if __name__ == "__main__":
    unittest.main()
