# -*- coding: utf-8 -*-
"""4.99 (Rakesh, 30 Nov): the phone was told "please sign in" when activating Pro and after every PC update;
the site-block question gave only a count, not the sites."""
import os
import sys
import tempfile
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_auth as AU  # noqa: E402
import nd_core as core  # noqa: E402
import nd_tools as T  # noqa: E402


class SignInSurvivesRestart(unittest.TestCase):
    def setUp(self):
        self._dir = AU._dir
        d = tempfile.mkdtemp()
        AU._dir = lambda: d
        self.d = d

    def tearDown(self):
        AU._dir = self._dir

    def test_a_restart_keeps_the_sign_in_and_the_file_holds_no_token(self):
        a = AU.Accounts()
        a.add_user("Rakesh", "secret-pw-1", "admin")
        tok = a.login("Rakesh", "secret-pw-1")["token"]
        self.assertEqual(a.who(tok)["user"], "Rakesh")
        with open(os.path.join(self.d, "sessions.json"), encoding="utf-8") as f:
            self.assertNotIn(tok, f.read())                     # only a hash is stored
        b = AU.Accounts()                                       # the app was restarted (an update)
        self.assertEqual(b.who(tok)["role"], "admin")
        self.assertTrue(b.may(tok, "scan")[0])
        self.assertIsNone(b.who("someone-elses-guess"))
        self.assertIsNone(b.who(""))
        b.logout(tok)
        self.assertIsNone(AU.Accounts().who(tok))               # signing out is remembered too

    def test_expired_disabled_or_changed_users_are_signed_out(self):
        a = AU.Accounts()
        a.add_user("Rakesh", "secret-pw-1", "admin")
        a.add_user("Anil", "secret-pw-2", "operator")
        t1, t2 = a.login("Rakesh", "secret-pw-1")["token"], a.login("Anil", "secret-pw-2")["token"]
        a.set_password("Anil", "another-pw-3")                  # a changed password ends that user's sign-ins
        self.assertIsNone(a.who(t2))
        self.assertIsNotNone(a.who(t1))
        t2 = a.login("Anil", "another-pw-3")["token"]
        a.set_role("Anil", "viewer")                            # the role is part of the sign-in
        self.assertIsNone(AU.Accounts().who(t2))
        a.sessions[a._key(t1)]["exp"] = time.time() - 1         # 12 hours passed
        a._save_sessions()
        self.assertIsNone(AU.Accounts().who(t1))
        ok, why = a.may(t1, "scan")
        self.assertFalse(ok)
        self.assertIn("sign in", why)                           # the phone keys on these words

    def test_a_damaged_session_file_only_means_signing_in_again(self):
        with open(os.path.join(self.d, "sessions.json"), "w") as f:
            f.write("{not json")
        a = AU.Accounts()
        self.assertEqual(a.sessions, {})
        a.add_user("Rakesh", "secret-pw-1", "admin")
        self.assertTrue(a.login("Rakesh", "secret-pw-1"))


class OwnerActivationNeedsNoUserSignIn(unittest.TestCase):
    def test_pro_login_is_not_stopped_by_the_user_gate(self):
        try:
            import NetworkDoctor as ND
        except ImportError as e:
            raise unittest.SkipTest(str(e))
        asked = []
        accounts = types.SimpleNamespace(has_users=lambda: True,
                                         may=lambda tok, name: (asked.append(name), (False, "please sign in"))[1])
        fake = types.SimpleNamespace(accounts=accounts, audit=None)
        old = core.IS_PRO
        core.IS_PRO = True
        try:
            r = ND.App._remote_cmd(fake, "scan", {})
            self.assertEqual((r["ok"], r.get("login")), (False, True))        # ordinary actions still need it
            r = ND.App._remote_cmd(fake, "pro_login", {"email": "x@example.com", "secret": "wrong"})
            self.assertNotIn("sign in", str(r.get("message", "")).lower())   # judged by the owner secret only
            self.assertFalse(r["ok"])
            self.assertEqual(asked, ["scan"])
        finally:
            core.IS_PRO = old


class SitesAreNamed(unittest.TestCase):
    def test_plan_names_every_site_and_respects_always_allow(self):
        p = T.site_plan(["social", "video"], ["example.com, MySite.in"], ["linkedin.com", "www.youtube.com"])
        self.assertIn("facebook.com", p["all"])
        self.assertNotIn("linkedin.com", p["all"])              # 'Always allow' wins
        self.assertNotIn("youtube.com", p["all"])
        self.assertNotIn("whatsapp.com", p["all"])              # group not ticked
        self.assertEqual(p["typed"], ["example.com", "mysite.in"])
        text = "\n".join(t for t, _ in T.site_plan_lines(p))
        for word in ("WILL BE BLOCKED", "facebook.com", "left open by 'Always allow': linkedin.com",
                     "NOT blocked (group not ticked)", "whatsapp.com", "Every other website stays open"):
            self.assertIn(word, text)
        apply, _ = T.site_block_commands(p["all"])
        self.assertIn("name=facebook.com", apply)
        self.assertNotIn("linkedin", apply)

    def test_compact_table_has_one_row_per_ticked_app_in_a_fixed_order(self):
        p = T.site_plan(apps=["youtube", "facebook"], allowed=["ytimg.com"])
        rows = T.site_plan_rows(p)
        self.assertEqual([r[0] for r in rows][:2], ["Facebook", "YouTube"])      # APPS order, not click order
        self.assertTrue(all(r[1] == "BLOCKED" for r in rows[:2]))
        yt = rows[1]
        self.assertEqual(yt[2], str(len(yt[5])))
        self.assertIn("left open: ytimg.com", yt[3])
        self.assertNotIn("ytimg.com", yt[5])
        self.assertEqual(T.site_plan_rows(T.site_plan()), [])                    # nothing ticked, nothing listed
        rows = T.site_plan_rows(T.site_plan(extra=["example.com"]))
        self.assertEqual(rows[-1][:3], ("Your 'Also block' list", "BLOCKED", "1"))

    def test_check_a_site(self):
        p = T.site_plan(["social"], ["example.com"], ["linkedin.com"])
        self.assertEqual(T.site_status("https://m.facebook.com/page?x=1", p)[0], "blocked")
        self.assertIn("under instagram.com", T.site_status("i.instagram.com", p)[1])
        self.assertEqual(T.site_status("WWW.Example.com", p)[0], "blocked")
        self.assertIn("Always allow", T.site_status("in.linkedin.com", p)[1])
        self.assertIn("not ticked", T.site_status("discord.com", p)[1])
        self.assertEqual(T.site_status("sap.com", p)[0], "open")
        self.assertEqual(T.site_status("notfacebook.com", p)[0], "open")      # a look-alike name is not a subdomain
        self.assertEqual(T.site_status("", p), ("", ""))
        self.assertEqual(T.site_plan([], [], [])["all"], [])



class BlockFacebookKeepWhatsApp(unittest.TestCase):
    """Rakesh, 30 Nov: "block all fb apps like fb, messenger, instagram, thread but whatsapp will run properly".
    WhatsApp is a Meta app: its servers sit under facebook.com and fbcdn.net, so a whole-domain block of
    facebook.com kills WhatsApp too."""
    def _meta(self, keep=True):
        return T.site_plan([], T.META_SITES, keep_whatsapp=keep)

    def test_facebook_instagram_messenger_threads_are_blocked(self):
        p = self._meta()
        every = set(p["all"])
        for d in ("facebook.com", "www.facebook.com", "m.facebook.com", "web.facebook.com", "instagram.com",
                  "cdninstagram.com", "messenger.com", "m.me", "threads.net", "fb.com", "fb.watch"):
            self.assertIn(d, every, d)
        for d in ("www.instagram.com", "i.instagram.com", "www.messenger.com", "www.threads.net"):
            self.assertEqual(T.site_status(d, p)[0], "blocked", d)     # subdomains go with them

    def test_whatsapp_keeps_working(self):
        p = self._meta()
        for d in ("whatsapp.com", "web.whatsapp.com", "whatsapp.net", "mmg.whatsapp.net", "wa.me",
                  "fbcdn.net", "whatsapp-cdn-shv-01-bom1.fbcdn.net",          # WhatsApp media
                  "graph.facebook.com", "whatsapp-chatd-edge-shv-01.facebook.com"):   # WhatsApp on Meta infra
            kind, why = T.site_status(d, p)
            self.assertEqual(kind, "open", f"{d}: {why}")
            self.assertNotIn(d, p["all"])
        self.assertNotIn("fbcdn.net", p["all"])
        apply, _ = T.site_block_commands(p["all"], p["exact"])
        self.assertNotIn("whatsapp", apply)
        self.assertNotIn("fbcdn", apply)

    def test_facebook_is_blocked_page_by_page_never_as_a_whole_domain(self):
        p = self._meta()
        apply, _ = T.site_block_commands(p["all"], p["exact"])
        fb = [ln for ln in apply.splitlines() if "facebook.com" in ln]
        self.assertTrue(fb)
        for ln in fb:
            self.assertNotIn("match-subdomain", ln)        # a whole-domain block would take WhatsApp with it
            self.assertIn('regexp="^', ln)                 # the RouterOS 6 fallback is anchored at both ends
        for ln in apply.splitlines():
            if "instagram.com" in ln and "name=" in ln:
                self.assertIn("match-subdomain=yes", ln)   # Instagram has nothing WhatsApp needs

    def test_turning_the_option_off_blocks_whatsapp_as_well(self):
        p = self._meta(keep=False)
        self.assertEqual(p["exact"], [])
        self.assertEqual(T.site_status("web.whatsapp.com", T.site_plan(["chat"], [], [], keep_whatsapp=False))[0],
                         "blocked")
        apply, _ = T.site_block_commands(p["all"], p["exact"])
        self.assertIn("match-subdomain=yes", [ln for ln in apply.splitlines() if "name=facebook.com " in ln][0])

    def test_the_table_tells_the_user_whatsapp_stays_open(self):
        rows = T.site_plan_rows(T.site_plan(apps=["facebook", "instagram"]))
        wa = [r for r in rows if r[0].startswith("WhatsApp")]
        self.assertTrue(wa)
        self.assertEqual(wa[0][1], "open")
        self.assertIn("whatsapp.com", wa[0][3])
        self.assertIn("fbcdn.net", wa[0][5])
        self.assertEqual([r for r in T.site_plan_rows(T.site_plan(apps=["youtube"]))
                          if r[0].startswith("WhatsApp")], [])          # nothing Meta ticked: no such row

    def test_ticking_whatsapp_itself_blocks_it_and_facebook_whole(self):
        p = T.site_plan(apps=["facebook", "whatsapp"])
        self.assertFalse(p["keep_whatsapp"])
        self.assertIn("whatsapp.com", p["all"])
        self.assertIn("facebook.com", p["all"])
        self.assertEqual(p["exact"], [])
        self.assertEqual(T.site_status("web.whatsapp.com", p)[0], "blocked")

    def test_the_chat_group_includes_whatsapp_but_single_apps_do_not(self):
        self.assertIn("whatsapp", T.apps_of(["chat"], []))
        self.assertEqual(T.apps_of([], ["telegram", "nonsense"]), ["telegram"])
        self.assertEqual(T.apps_of(["chat"], ["youtube"])[-1], "youtube")
        self.assertFalse(T.site_plan(groups=["chat"])["keep_whatsapp"])
        self.assertTrue(T.site_plan(groups=["social"])["keep_whatsapp"])


class PickApps(unittest.TestCase):
    """Rakesh, 30 Nov: "i want to select some apps which may block and some which will run properly"."""
    def test_each_app_is_its_own_choice(self):
        p = T.site_plan(apps=["instagram", "tiktok"])
        on = {r["label"] for r in p["apps"] if r["on"]}
        self.assertEqual(on, {"Instagram", "TikTok"})
        self.assertIn("instagram.com", p["all"])
        self.assertNotIn("facebook.com", p["all"])              # Facebook was not ticked
        self.assertNotIn("youtube.com", p["all"])
        self.assertIn("Facebook is not ticked", T.site_status("www.facebook.com", p)[1])
        self.assertEqual(len(p["apps"]), len(T.APPS))           # every app is offered, ticked or not

    def test_groups_are_just_all_their_apps(self):
        for key, (label, sites) in T.SITE_GROUPS.items():
            self.assertEqual(sites, sorted({d for k in T.GROUP_APPS[key] for d in T.APP_BY_KEY[k][2]}))
        p = T.site_plan(groups=["shopping"])
        self.assertTrue(all(r["on"] for r in p["apps"] if r["group"] == "shopping"))
        self.assertTrue(all(not r["on"] for r in p["apps"] if r["group"] != "shopping"))
        g = next(x for x in p["groups"] if x["key"] == "shopping")
        self.assertTrue(g["on"])
        self.assertEqual(len(g["apps"]), len(T.GROUP_APPS["shopping"]))

    def test_every_app_has_real_domains_and_no_app_is_listed_twice(self):
        keys = [k for k, _l, _g, _s in T.APPS]
        self.assertEqual(len(keys), len(set(keys)))
        seen = {}
        for k, label, group, sites in T.APPS:
            self.assertTrue(label and group in dict(T.GROUP_LABELS) and sites, k)
            self.assertEqual(T.normalize_sites(sites), sorted(sites), k)   # already clean, lowercase, no www.
            for d in sites:
                self.assertNotIn(d, seen, f"{d} is in both {seen.get(d)} and {k}")
                seen[d] = k


if __name__ == "__main__":
    unittest.main()
