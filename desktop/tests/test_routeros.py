# -*- coding: utf-8 -*-
"""MikroTik API client: wire format, login, scripts, terminal output (v7 and v6), password storage."""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import nd_routeros as R  # noqa: E402
from fake_routeros import FakeRouter  # noqa: E402


class CleanHost(unittest.TestCase):
    def test_bare_ip_is_untouched(self):
        self.assertEqual(R.clean_host("192.168.1.1"), "192.168.1.1")
        self.assertEqual(R.clean_host("  192.168.1.1  "), "192.168.1.1")

    def test_hostname_is_untouched(self):
        self.assertEqual(R.clean_host("router.lan"), "router.lan")

    def test_a_pasted_web_url_is_reduced_to_the_host(self):
        # the exact mistake that produced "cannot connect to 192.168.1.1/80:8728" - the stray "/80"
        # (a path, not a port) was handed to DNS as part of the hostname.
        self.assertEqual(R.clean_host("192.168.1.1/80"), "192.168.1.1")
        self.assertEqual(R.clean_host("http://192.168.1.1/80"), "192.168.1.1")
        self.assertEqual(R.clean_host("https://192.168.1.1/webfig?x=1"), "192.168.1.1")
        self.assertEqual(R.clean_host("192.168.1.1#frag"), "192.168.1.1")

    def test_a_typed_port_is_dropped_since_the_ssl_checkbox_already_picks_one(self):
        self.assertEqual(R.clean_host("192.168.1.1:8728"), "192.168.1.1")
        self.assertEqual(R.clean_host("router.lan:8729"), "router.lan")

    def test_empty_or_none_is_empty(self):
        self.assertEqual(R.clean_host(""), "")
        self.assertEqual(R.clean_host(None), "")
        self.assertEqual(R.clean_host("   "), "")


class Wire(unittest.TestCase):
    def test_length_encoding_round_trip(self):
        for n in (0, 1, 0x7F, 0x80, 0x3FFF, 0x4000, 0x1FFFFF, 0x200000, 0xFFFFFFF, 0x10000000):
            b = R.enc_len(n)
            it = iter([b[i:i + 1] for i in range(len(b))])
            buf = bytearray(b)

            def recv(k):
                out = bytes(buf[:k])
                del buf[:k]
                return out
            self.assertEqual(R.read_len(recv), n, n)

    def test_quote(self):
        self.assertEqual(R.ros_quote('a "b" $c\\d'), '"a \\"b\\" \\$c\\\\d"')

    def test_endless_commands_get_a_limit(self):
        self.assertEqual(R.bounded("/tool torch interface=ether2"), "/tool torch interface=ether2 duration=10s")
        self.assertEqual(R.bounded("/ping 1.1.1.1"), "/ping 1.1.1.1 count=10")
        self.assertEqual(R.bounded("/ping 1.1.1.1 count=3"), "/ping 1.1.1.1 count=3")
        self.assertEqual(R.bounded("/interface ethernet monitor ether2"), "/interface ethernet monitor ether2 once")

    def test_password_storage(self):
        self.assertEqual(R.unprotect(R.protect("s3cr3t ü")), "s3cr3t ü")
        self.assertEqual(R.unprotect(""), "")


class Client(unittest.TestCase):
    def setUp(self):
        self.r = FakeRouter()

    def tearDown(self):
        self.r.close()

    def ros(self, pw="pw"):
        return R.RouterOS("127.0.0.1", "admin", pw, self.r.port, timeout=3)

    def test_login_and_read(self):
        with self.ros() as c:
            self.assertEqual(c.identity(), ("Office-Router", "7.15 (stable)"))
            self.assertEqual(c.leases()[0]["host-name"], "SALES-PC")

    def test_bad_password(self):
        with self.assertRaises(R.RosError) as e:
            self.ros("wrong").connect()
        self.assertIn("login refused", str(e.exception))

    def test_run_script_and_clean_up(self):
        with self.ros() as c:
            self.assertEqual(c.run_script("/ip dhcp-server lease add address=192.168.0.87"), "")
            self.assertIn("lease add", self.r.ran[-1])
            self.assertEqual(self.r.scripts, {})  # the temporary script is removed again
            self.assertIn("syntax error", c.run_script("fail-me"))

    def test_direct_remote_forwards_only_the_app_port(self):
        with self.ros() as c:
            self.assertEqual(c.setup_direct_remote("192.168.0.70", pub_port=8787, pc_port=8787), "")
            ran = " ".join(self.r.ran)
            self.assertIn("ND REMOTE", ran)                 # tagged for clean undo + watch exclusion
            self.assertIn("dst-nat", ran)                   # forwards the port
            self.assertIn("to-addresses=192.168.0.70", ran)
            self.assertIn("dst-port=8787", ran)
            self.assertNotIn("winbox", ran.lower())         # does not open winbox/api
            # undo removes exactly what it added
            self.assertEqual(c.undo_direct_remote(), "")
            self.assertIn("ND REMOTE", self.r.ran[-1])

    def test_direct_remote_needs_a_pc_ip(self):
        with self.ros() as c:
            self.assertIn("No PC IP", c.setup_direct_remote(""))

    def test_vpn_script_has_no_invalid_peer_property(self):
        # Rakesh, 12 Dec: the router refused the VPN setup with "syntax error line 1 column 816" because the
        # /ip ipsec peer add carried send-initial-contact, which is not a peer property in RouterOS 6.49. That one
        # bad token failed the WHOLE script, so no VPN (and the user thought remote access was broken).
        with self.ros() as c:
            c.setup_l2tp_vpn("ndphone", "pw12345", "psk12345")
            ran = " ".join(self.r.ran)
            self.assertNotIn("send-initial-contact", ran)       # the invalid token is gone
            self.assertIn("exchange-mode=main-l2tp", ran)       # the valid peer config stays
            self.assertIn("l2tp-server", ran)
            self.assertIn("ND VPN", ran)

    def test_cli_output_v7(self):
        with self.ros() as c:
            self.assertEqual(c.run_cli("/system resource print"), "uptime: 1d\nversion: 7.15")
            self.assertEqual(c.run_cli("/tool torch interface=ether2"), "ran: /tool torch interface=ether2 duration=10s")

    def test_cli_output_v6_through_file(self):
        self.r.v7 = False
        with self.ros() as c:
            self.assertEqual(c.run_cli("/system resource print"), "uptime: 1d\nversion: 7.15")

    def test_settings(self):
        st = {"router_api": {"host": "", "user": "admin", "pw": R.protect("pw"), "port": self.r.port}}
        c = R.from_settings(st, gw="127.0.0.1")
        with c:
            self.assertEqual(c.identity()[0], "Office-Router")
        self.assertIsNone(R.from_settings({}, "1.1.1.1"))


class WifiPassword(unittest.TestCase):
    def _client(self, responses):
        c = R.RouterOS.__new__(R.RouterOS)
        c.cmd = lambda path, **kw: responses.get(path, [])
        return c

    def test_classic_security_profile_ties_ssid_to_key(self):
        c = self._client({
            "/interface/wireless/security-profiles/print": [
                {"name": "default", "wpa2-pre-shared-key": "office-secret"}],
            "/interface/wireless/print": [{"ssid": "SunHome", "security-profile": "default"}],
        })
        self.assertEqual(c.wifi_passwords(), [("SunHome", "office-secret")])

    def test_newer_wifi_package(self):
        c = self._client({
            "/interface/wifi/print": [{"configuration.ssid": "SunHome5G", "security.passphrase": "newkey123"}]})
        self.assertEqual(c.wifi_passwords(), [("SunHome5G", "newkey123")])

    def test_blank_key_skipped_and_deduped(self):
        c = self._client({
            "/interface/wireless/security-profiles/print": [
                {"name": "default", "wpa2-pre-shared-key": ""},            # blank -> skipped
                {"name": "p2", "wpa2-pre-shared-key": "k"}],
            "/interface/wireless/print": [
                {"ssid": "A", "security-profile": "p2"}, {"ssid": "A", "security-profile": "p2"}],  # dup
        })
        self.assertEqual(c.wifi_passwords(), [("A", "k")])


if __name__ == "__main__":
    unittest.main()
