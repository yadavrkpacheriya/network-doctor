# -*- coding: utf-8 -*-
"""Regression: a Windows PC that happens to answer on RTSP port 554 must NOT be filed under cameras.
Real case (26 Nov): 'SAURABH' laptop (Windows RPC/NetBIOS/file-sharing) showed up under CCTV cameras because
port 554 was open. A camera never runs SMB file sharing or answers with a Windows computer name, so strong
Windows evidence wins over a lone 554."""
import unittest
import nd_core as core


def dev(ports=(), vendor="", name="", netbios=None, smb=None, ttl=None, upnp=None, http=None, random=False):
    return {"ip": "192.168.0.88", "ports": list(ports), "vendor": vendor, "name": name,
            "upnp": upnp or {}, "http": http or {}, "random": random, "ttl": ttl,
            "names": {k: v for k, v in (("netbios", netbios), ("smb", smb)) if v}}


class PcVsCamera(unittest.TestCase):
    def cat(self, **kw):
        return core.categorize(dev(**kw), "192.168.0.1")

    def test_windows_pc_with_rtsp_554_is_a_pc_not_a_camera(self):
        # the SAURABH case: SMB + RPC + NetBIOS name, and 554 open
        c, why = self.cat(ports=(135, 139, 445, 554), netbios="SAURABH", vendor="Intel Corporate")
        self.assertEqual(c, core.CAT_PC)
        self.assertIn("Windows", why)

    def test_rdp_box_with_554_is_a_pc(self):
        c, why = self.cat(ports=(3389, 554), netbios="DESK-01")
        self.assertEqual(c, core.CAT_PC)

    def test_real_camera_on_554_only_is_still_a_camera(self):
        # no Windows ports, no computer name -> genuine camera
        c, why = self.cat(ports=(554, 80), vendor="Hikvision")
        self.assertEqual(c, core.CAT_CAM)

    def test_nvr_on_34567_is_still_a_camera_even_if_smb_seen(self):
        # a camera-only DVR port (34567/37777) or camera brand outranks a stray SMB guess
        c, why = self.cat(ports=(34567,), vendor="Hikvision", netbios="NVR1")
        self.assertEqual(c, core.CAT_CAM)

    def test_camera_brand_with_smb_false_positive_stays_camera(self):
        c, why = self.cat(ports=(445, 554), vendor="Dahua")
        self.assertEqual(c, core.CAT_CAM)

    def test_plain_windows_pc_unaffected(self):
        c, why = self.cat(ports=(445, 139), netbios="RAKESH")
        self.assertEqual(c, core.CAT_PC)


class PcConfidence(unittest.TestCase):
    """Cross-check whether a device filed as a PC really is one (Rakesh, 16 Dec)."""

    def test_agent_report_is_confirmed(self):
        d = dict(dev(name="rakesh-it"), category=core.CAT_PC)
        lvl, _ = core.pc_confidence(d, has_agent=True)
        self.assertEqual(lvl, "confirmed")

    def test_windows_ports_are_strong(self):
        d = dict(dev(ports=(445, 139), netbios="HR"), category=core.CAT_PC)
        lvl, why = core.pc_confidence(d, has_agent=False)
        self.assertEqual(lvl, "strong")
        self.assertIn("Windows", why)

    def test_soft_signal_only_is_weak(self):
        d = dict(dev(name="desktop-abc"), category=core.CAT_PC, reason="computer-style name")
        lvl, _ = core.pc_confidence(d, has_agent=False)
        self.assertEqual(lvl, "weak")

    def test_non_pc_category_returns_not_pc(self):
        d = dict(dev(), category=core.CAT_CAM)
        lvl, _ = core.pc_confidence(d, has_agent=True)
        self.assertEqual(lvl, "not_pc")



class DropRelocatedGhosts(unittest.TestCase):
    """A camera relocated to a new IP/MAC shows once (live), not twice (live + offline ghost) - Rakesh, 16 Dec."""

    def test_offline_ghost_with_live_twin_by_name_is_dropped(self):
        devs = [
            {"name": "Back side outer", "ip": "192.168.0.24", "online": True},    # live at new IP
            {"name": "Back side outer", "ip": "192.168.0.28", "online": False},   # stale ghost at old IP
            {"name": "Office NVR", "ip": "192.168.0.12", "online": True},
        ]
        out = core.drop_relocated_ghosts(devs)
        names_offline = [d["name"] for d in out if not d["online"]]
        self.assertEqual(names_offline, [])                       # the ghost is gone
        self.assertEqual(len(out), 2)

    def test_genuinely_dead_device_is_kept(self):
        devs = [
            {"name": "Office NVR", "ip": "192.168.0.12", "online": True},
            {"name": "Motion DVR .133", "ip": "192.168.0.133", "online": False},  # no live twin -> real outage
        ]
        out = core.drop_relocated_ghosts(devs)
        self.assertEqual(len(out), 2)                             # dead device still shown
        self.assertIn("Motion DVR .133", [d["name"] for d in out])

    def test_matched_by_stable_id(self):
        devs = [
            {"name": "A", "ip": "192.168.0.50", "online": True, "stable_id": "mac:aa:bb:cc:00:00:01"},
            {"name": "B", "ip": "192.168.0.28", "online": False, "stable_id": "mac:aa:bb:cc:00:00:01"},
        ]
        out = core.drop_relocated_ghosts(devs)
        self.assertEqual(len(out), 1)
        self.assertTrue(out[0]["online"])


if __name__ == "__main__":
    unittest.main()


class PhoneVsRouter(unittest.TestCase):
    """A phone must not be filed as a router just because a management port (TR-069 7547) looks open.
    Real case (17 Dec): Rakesh's Pixel (Google MAC) showed as 'Network equipment - router management port'."""

    def cat(self, **kw):
        return core.categorize(dev(**kw), "192.168.0.1")

    def test_google_phone_with_tr069_is_a_phone(self):
        c, why = self.cat(ports=(7547,), vendor="Google, Inc.")
        self.assertEqual(c, core.CAT_PHONE)

    def test_apple_phone_with_tr069_is_a_phone(self):
        c, why = self.cat(ports=(7547, 443), vendor="Apple, Inc.")
        self.assertEqual(c, core.CAT_PHONE)

    def test_samsung_phone_plain_is_a_phone(self):
        c, why = self.cat(ports=(), vendor="Samsung Electronics")
        self.assertEqual(c, core.CAT_PHONE)

    def test_real_mikrotik_router_still_a_router(self):
        # MikroTik API/Winbox ports (8291/8728) are real networking gear - a phone never exposes these
        c, why = self.cat(ports=(8291, 8728), vendor="MikroTik")
        self.assertEqual(c, core.CAT_NET)

    def test_tplink_router_still_network_equipment(self):
        c, why = self.cat(ports=(7547,), vendor="TP-LINK Technologies")
        self.assertEqual(c, core.CAT_NET)

    def test_phone_vendor_does_not_override_mikrotik_api(self):
        # defensive: even if a vendor string somehow matched a phone brand, a MikroTik API port keeps it network gear
        c, why = self.cat(ports=(8291,), vendor="Google, Inc.")
        self.assertEqual(c, core.CAT_NET)


class CrossCheckVendorWins(unittest.TestCase):
    """Cross-check layer (17 Dec): a single-purpose brand MAC outranks one stray conflicting port, so a device is
    never flipped into the wrong box by a lone management/web port. Hard type signals still win."""

    def cat(self, **kw):
        return core.categorize(dev(**kw), "192.168.0.1")

    def test_camera_brand_with_only_a_web_port_stays_camera(self):
        c, _ = self.cat(ports=(80,), vendor="CP Plus")
        self.assertEqual(c, core.CAT_CAM)

    def test_printer_brand_with_web_port_stays_printer(self):
        c, _ = self.cat(ports=(80, 443), vendor="Canon")
        self.assertEqual(c, core.CAT_PRN)

    def test_biometric_brand_is_biometric(self):
        c, _ = self.cat(ports=(80,), vendor="ZKTeco")
        self.assertEqual(c, core.CAT_BIO)

    def test_camera_brand_with_smb_stays_camera(self):
        # a camera brand outranks a stray SMB guess (cameras can expose odd ports; the brand is the stronger signal)
        c, _ = self.cat(ports=(445, 554), vendor="Hikvision")
        self.assertEqual(c, core.CAT_CAM)

    def test_phone_brand_with_camera_own_port_is_camera(self):
        # a camera OWN-port (34567) overrules a phone brand string (defensive - phones never open 34567)
        c, _ = self.cat(ports=(34567,), vendor="Samsung Electronics")
        self.assertEqual(c, core.CAT_CAM)
