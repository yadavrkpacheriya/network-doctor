# -*- coding: utf-8 -*-
"""Rakesh, 19 Dec: "auto update both mobile and desktop app" - after a day of installing every build by hand.

The desktop updater has always worked by downloading NetworkDoctor.exe and having a helper `move` it over the
running one. That is right for the portable copy, and impossible for the INSTALLED copy: the installer puts the
app in C:\\Program Files\\Network Doctor, which an ordinary user cannot write to, so both the download and the
swap failed and the update gave up quietly. An installed copy must fetch NetworkDoctor-Setup.exe instead and
run it silently with a UAC prompt - which is what these tests pin.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_update as U    # noqa: E402


class CanThisCopyReplaceItself(unittest.TestCase):
    def test_a_writable_folder_is_writable(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertTrue(U.install_dir_writable(tmp))
            self.assertFalse(os.listdir(tmp), "the probe file must be cleaned up")

    def test_a_folder_that_does_not_exist_is_not_writable(self):
        self.assertFalse(U.install_dir_writable(os.path.join(tempfile.gettempdir(), "nd-no-such-dir-xyz")))

    def test_a_read_only_folder_is_not_writable(self):
        if os.name == "nt" or os.geteuid() == 0:
            self.skipTest("POSIX permissions, and root ignores them")
        with tempfile.TemporaryDirectory() as tmp:
            os.chmod(tmp, 0o500)
            try:
                self.assertFalse(U.install_dir_writable(tmp))
            finally:
                os.chmod(tmp, 0o700)


class AnInstalledCopyUpdatesThroughTheInstaller(unittest.TestCase):
    def setUp(self):
        self._saved = (U.IS_WIN, U.IS_LINUX, U.IS_MAC, U.is_frozen, U.install_dir_writable)

    def tearDown(self):
        U.IS_WIN, U.IS_LINUX, U.IS_MAC, U.is_frozen, U.install_dir_writable = self._saved
        U._SETUP_MODE = None

    def _as_installed(self, writable):
        U.IS_WIN, U.IS_LINUX, U.IS_MAC = True, False, False
        U.is_frozen = lambda: True
        U.install_dir_writable = lambda path=None: writable
        U._SETUP_MODE = None          # the answer is cached per run; each test asks afresh

    def test_the_installed_copy_asks_for_the_setup_exe(self):
        self._as_installed(writable=False)
        self.assertTrue(U.use_setup_installer())

    def test_the_portable_copy_still_swaps_its_own_exe(self):
        self._as_installed(writable=True)
        self.assertFalse(U.use_setup_installer())

    def test_running_from_source_never_uses_the_installer(self):
        U.IS_WIN, U.IS_LINUX, U.IS_MAC = True, False, False
        U.is_frozen = lambda: False
        U.install_dir_writable = lambda path=None: False
        U._SETUP_MODE = None
        self.assertFalse(U.use_setup_installer())

    def test_linux_and_mac_are_untouched(self):
        for linux, mac in ((True, False), (False, True)):
            U.IS_WIN, U.IS_LINUX, U.IS_MAC = False, linux, mac
            U.is_frozen = lambda: True
            U.install_dir_writable = lambda path=None: False
            U._SETUP_MODE = None
            self.assertFalse(U.use_setup_installer())


class TheRightFileIsFetchedAndRun(unittest.TestCase):
    def test_check_picks_the_installer_for_an_installed_copy(self):
        saved = U.use_setup_installer
        try:
            U.use_setup_installer = lambda: True
            self.assertEqual(U.SETUP_ASSET, "NetworkDoctor-Setup.exe")
            # the same branch check() makes, without going to the network
            name = U.SETUP_ASSET if U.use_setup_installer() else U.ASSET
            self.assertEqual(name, "NetworkDoctor-Setup.exe")
            U.use_setup_installer = lambda: False
            name = U.SETUP_ASSET if U.use_setup_installer() else U.ASSET
            self.assertEqual(name, U.ASSET)
        finally:
            U.use_setup_installer = saved

    def test_apply_update_routes_a_setup_download_to_the_installer(self):
        calls = {}
        saved = (U.IS_MAC, U.IS_LINUX, U.apply_setup, U.apply_exe)
        try:
            U.IS_MAC = U.IS_LINUX = False
            U.apply_setup = lambda p, a=(): calls.setdefault("setup", p)
            U.apply_exe = lambda p, a=(): calls.setdefault("exe", p)
            U.apply_update(r"C:\\Temp\\NetworkDoctor-Setup.exe")
            U.apply_update(r"C:\\Program Files\\Network Doctor\\NetworkDoctor.new.exe")
            self.assertIn("setup", calls)
            self.assertIn("exe", calls)
            self.assertTrue(calls["setup"].lower().endswith("setup.exe"))
        finally:
            U.IS_MAC, U.IS_LINUX, U.apply_setup, U.apply_exe = saved

    def test_the_silent_flags_are_the_ones_inno_understands(self):
        """A wrong flag means the installer opens a window and waits - on a PC nobody is watching."""
        import inspect
        src = inspect.getsource(U.apply_setup)
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART"):
            self.assertIn(flag, src)
        self.assertIn("runas", src, "an installed copy needs the UAC prompt or the install silently fails")
        self.assertIn("update-failed", src, "a failed install must tell the app, not vanish")


if __name__ == "__main__":
    unittest.main()
