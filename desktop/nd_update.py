# -*- coding: utf-8 -*-
"""
Network Doctor - online updates from GitHub Releases (no server needed).

How it works
  * GitHub builds NetworkDoctor.exe for every new version and publishes it as a Release,
    together with NetworkDoctor.exe.sha256.
  * The app asks the public GitHub API once a day: "what is the latest release?"
  * If it is newer, the user is asked. The new exe is downloaded next to the old one, its SHA-256
    checksum is verified, then a tiny helper waits for the app to close, swaps the files and
    starts the new version. Nothing is installed and no server is involved.
  * When running from the .py source files instead of the exe, the source files are updated.
"""

import hashlib
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

REPO = "yadavrkpacheriya/network-doctor"
API_LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_API = f"https://api.github.com/repos/{REPO}/releases?per_page=30"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"


def latest_setup_url(timeout=15):
    """The newest NetworkDoctor-Setup.exe download URL (so the PC app can offer 'Get PC agent' straight from the
    app - Rakesh, 20 Dec). GitHub lists releases newest-first, so the first release that has the installer is the
    latest one. Returns None on any failure (the caller falls back to the releases page)."""
    try:
        req = urllib.request.Request(RELEASES_API, headers=UA)
        rels = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace"))
    except Exception:
        return None
    for r in rels:
        if r.get("draft"):
            continue
        for a in r.get("assets", []):
            if a.get("name") == SETUP_ASSET:
                return a.get("browser_download_url")
    return None
SOURCE_FILES = ["NetworkDoctor.py", "nd_chat.py", "nd_core.py", "nd_diag.py", "nd_monitor.py", "nd_update.py", "nd_share.py", "nd_tools.py", "nd_tabs.py", "nd_net.py", "nd_toolstab.py", "nd_snmp.py", "nd_plugins.py", "nd_linux.py", "nd_dnsfilter.py", "nd_routeros.py", "nd_usage.py", "nd_home.py", "nd_slow.py", "nd_smbinfo.py", "nd_alerts.py", "nd_auth.py", "nd_defense.py", "nd_vuln.py", "nd_capture.py", "nd_expose.py", "nd_protab.py", "nd_license.py", "nd_bandwidth.py", "nd_bwtab.py", "nd_reset.py", "nd_sweep.py", "nd_sweeptab.py", "nd_ranges.py", "nd_tunnel.py", "nd_telemetry.py", "nd_assistant.py", "nd_arpblock.py", "nd_autofix.py", "nd_switchbw.py", "nd_outage.py", "nd_configbak.py", "nd_camline.py", "nd_camlock.py", "nd_ipwatch.py", "nd_remotecheck.py", "nd_otherdhcp.py", "nd_cammissing.py", "nd_phones.py", "nd_tagrestore.py", "nd_xlsx.py", "nd_dpdp.py", "nd_dpdp_compliance.py", "nd_router_reset.py", "nd_gateway_guard.py", "nd_agent_audit.py", "nd_netcontrol.py", "nd_identity.py", "nd_knowledge.py", "nd_loopguard.py", "nd_family.py", "nd_family_filter.py", "nd_ipintel.py", "nd_ipmap.py", "nd_remotedesktop.py", "nd_selfheal.py", "nd_fixerkb.py", "nd_dvrip.py", "nd_pccare.py", "nd_pcengine.py", "nd_endpoint.py", "nd_brain.py", "nd_brainpack.py", "nd_confirm.py", "nd_guests.py", "nd_names.py", "nd_daytimeline.py", "nd_vault.py", "nd_threatbrain.py", "nd_ipfix.py", "nd_agent.py", "nd_deploy.py", "nd_poecheck.py", "nd_camhealth.py", "nd_camreg.py", "nd_report.py", "nd_poe.py", "nd_livecheck.py", "nd_access.py", "nd_snmpcfg.py", "nd_secscan.py", "nd_nvrdup.py", "nd_issues.py", "nd_power.py", "nd_ask.py", "nd_push.py", "nd_nvrcgi.py", "nd_nvrmap.py", "nd_nvrseed.py", "nd_lanhealth.py", "nd_collector.py", "nd_collect.py", "nd_sni.py", "nd_pwreset.py", "nd_owner.py", "nd_threatnews.py", "nd_dhcp.py", "nd_snapshot.py", "nd_agentdrop.py", "nd_theme.py", "nd_view.py", "nd_passkey.py", "nd_pchealth.py", "nd_rescue.py", "nd_carve.py", "nd_progress.py", "nd_rogue.py", "nd_pcreport.py", "nd_threats.py", "nd_pcautofix.py", "nd_homerouter.py"]
UA = {"User-Agent": "NetworkDoctor-updater", "Accept": "application/vnd.github+json"}
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
IS_WIN = not (IS_MAC or IS_LINUX)
# the file each kind of computer downloads from a release
ASSET = "NetworkDoctor-macOS.zip" if IS_MAC else ("NetworkDoctor-Linux" if IS_LINUX else "NetworkDoctor.exe")
# Where the .deb package installs the binary (see linux/build_deb.sh) - owned by root and tracked by dpkg,
# so the in-place self-update the portable NetworkDoctor-Linux build uses (apply_linux() below) must never
# touch it: that copy is kept current with `apt`/a new .deb, the same way the Microsoft Store keeps its
# package current (see core.IS_STORE).
PACKAGED_INSTALL_DIR = "/opt/networkdoctor"


def is_packaged_install():
    """True for the .deb-installed copy. A call-time check (not a module-load constant) so it can be
    exercised with a patched sys.executable in tests, same as is_frozen() below. Uses posixpath explicitly
    (not os.path) because PACKAGED_INSTALL_DIR is always a POSIX path - this only ever matters when
    IS_LINUX is true, but the test suite also runs on Windows/Mac CI runners, where os.path's backslash
    rules would otherwise mangle the comparison and silently always say False."""
    try:
        return IS_LINUX and posixpath.dirname(posixpath.abspath(sys.executable)) == PACKAGED_INSTALL_DIR
    except Exception:
        return False


SETUP_ASSET = "NetworkDoctor-Setup.exe"      # the installer, used when the app cannot replace its own exe


def install_dir_writable(path=None):
    """Can this copy replace its own .exe where it stands?

    Rakesh, 19 Dec ("auto update both mobile and desktop app"): the installer puts the app in
    C:\\Program Files\\Network Doctor, and the updater's helper does `move /y new old` there. Program Files is
    not writable by an ordinary user, so the move failed 40 times and the update quietly gave up - which is
    why every new version had to be installed by hand. When this returns False the updater fetches the SETUP
    .exe instead and runs it silently, elevated, which is the supported way to update an installed copy."""
    folder = path or os.path.dirname(os.path.abspath(sys.executable))
    probe = os.path.join(folder, ".nd_write_test")
    try:
        with open(probe, "w", encoding="ascii") as f:
            f.write("x")
        os.remove(probe)
        return True
    except Exception:  # noqa: BLE001 - no permission, read-only media, anything: treat as not writable
        return False


_SETUP_MODE = None


def use_setup_installer():
    """True for a frozen Windows copy that cannot overwrite itself (an installed, non-elevated app).
    Worked out once per run - the answer cannot change while the app is open, and the check writes a probe
    file, which is not worth doing on every 20-minute update check."""
    global _SETUP_MODE
    if _SETUP_MODE is None:
        _SETUP_MODE = bool(IS_WIN and is_frozen() and not install_dir_writable())
    return _SETUP_MODE


def deb_asset_name(version):
    """The release asset name build_deb.sh publishes for a given version tag's number (e.g. '3.23.10' ->
    'NetworkDoctor_3.23.10_amd64.deb') - the one filename that varies by version, unlike the other platforms'
    fixed ASSET names."""
    return f"NetworkDoctor_{version}_amd64.deb"


def pkexec_available():
    """True when this Linux desktop has pkexec (ships with policykit-1, a default dependency of GNOME/KDE/
    XFCE desktop sessions on Ubuntu) - what apply_deb() below uses to show the OS's own native password
    prompt for installing the update, without Network Doctor itself ever seeing or handling the password."""
    return shutil.which("pkexec") is not None


class UpdateError(Exception):
    pass


def parse_version(v):
    nums = re.findall(r"\d+", v or "")
    return tuple(int(x) for x in nums[:4]) or (0,)


DAILY_HOUR = 15  # automatic update check every day at 15:00 (local time)


def last_daily(now=None, hour=DAILY_HOUR):
    """Epoch seconds of the most recent hh:00 that has already passed (today or yesterday)."""
    now = time.time() if now is None else now
    lt = time.localtime(now)
    t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, hour, 0, 0, 0, 0, -1))
    if t > now:
        t = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday - 1, hour, 0, 0, 0, 0, -1))
    return t


def daily_due(last_check, now=None, hour=DAILY_HOUR):
    """True when no check happened since the most recent 15:00 (also catches a PC that was off at 15:00)."""
    return (last_check or 0) < last_daily(now, hour)


# Rakesh, 11 Dec: "update of agent is still too much slow". The once-a-day 15:00 check meant a fix released after
# 15:00 only reached the IT PC the NEXT day, and agents only move after the IT PC app does - so fixes took a day+
# to appear. Check HOURLY during office hours so a new release is picked up within ~1 h automatically, with no
# button press. (The daily 15:00 check stays as a catch-all for a PC that was off, and is what reaches a PC outside
# office hours on its next start.)
UPDATE_INTERVAL = 1200  # seconds between automatic update checks (~20 min, so a new build reaches the IT PC fast)


def interval_due(last_check, now=None, interval=UPDATE_INTERVAL):
    """True when the last automatic check was more than `interval` seconds ago - an hourly top-up on the daily one
    so a fix released any time of day reaches the PC within about an hour, not the next day."""
    now = time.time() if now is None else now
    return (now - (last_check or 0)) >= interval


def is_frozen():
    return bool(getattr(sys, "frozen", False))


def check(current_version, timeout=15):
    """Returns info dict if a newer release exists, None if up to date. Raises UpdateError on problems."""
    try:
        req = urllib.request.Request(API_LATEST, headers=UA)
        data = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise UpdateError("No version has been published on GitHub yet.")
        if e.code == 403:
            raise UpdateError("GitHub is limiting requests right now - try again in an hour.")
        raise UpdateError(f"GitHub answered {e.code}.")
    except Exception as e:
        if "getaddrinfo" in str(e) or "11001" in str(e) or "Name or service" in str(e):
            raise UpdateError("Could not reach GitHub: this PC cannot look up internet names (DNS), and the public "
                              "DNS servers 1.1.1.1 / 8.8.8.8 did not answer either. Check that this PC has internet "
                              "and that its DNS server (ipconfig /all) is the office router - a second Wi-Fi router "
                              "handing out its own DNS causes this. Network Doctor tries again in 6 hours.")
        raise UpdateError(f"Could not reach GitHub ({e}).")
    tag = data.get("tag_name", "")
    if parse_version(tag) <= parse_version(current_version):
        return None
    version = tag.lstrip("v")
    # the .deb-installed copy downloads and installs the .deb itself (apply_deb), not the bare
    # NetworkDoctor-Linux binary - its asset name carries the version number, unlike every other ASSET
    if IS_LINUX and is_packaged_install():
        asset_name = deb_asset_name(version)
    elif use_setup_installer():
        asset_name = SETUP_ASSET      # an installed copy updates itself by running the installer, silently
    else:
        asset_name = ASSET
    assets = {a.get("name"): a for a in data.get("assets", [])}
    exe = assets.get(asset_name)
    sha = assets.get(asset_name + ".sha256")
    return {"version": version, "tag": tag, "notes": (data.get("body") or "").strip(),
            "page": data.get("html_url") or RELEASES_PAGE, "asset_name": asset_name,
            "exe_url": exe and exe.get("browser_download_url"), "exe_size": exe and exe.get("size"),
            "sha_url": sha and sha.get("browser_download_url"), "published": data.get("published_at", "")}


def _get(url, timeout=60):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA["User-Agent"]}), timeout=timeout)


def download_exe(info, progress=lambda done, total: None):
    """Downloads and verifies the new exe (or, for a .deb-packaged Linux install, the new .deb itself).
    Returns the path of the verified file."""
    if not info.get("exe_url") or not info.get("sha_url"):
        raise UpdateError(f"This release has no {info.get('asset_name', ASSET)} yet "
                          "(it may still be building - try in a few minutes).")
    try:
        expected = _get(info["sha_url"], 30).read().decode("ascii", "replace").strip().split()[0].lower()
    except Exception as e:
        raise UpdateError(f"Could not download the checksum ({e}).")
    if not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise UpdateError("The published checksum is not valid - update cancelled for safety.")
    if IS_MAC:
        folder = tempfile.gettempdir()
        dest = os.path.join(folder, "NetworkDoctor-update.zip")
    elif IS_LINUX and is_packaged_install():
        # installed with apt/dpkg, never swapped in place like the portable build below, so this just
        # needs a scratch spot for apply_deb() to hand to 'pkexec apt-get install -y <path>'
        folder = tempfile.gettempdir()
        dest = os.path.join(folder, info.get("asset_name") or deb_asset_name(info["version"]))
    elif info.get("asset_name") == SETUP_ASSET:
        # An installed copy cannot write to its own folder (Program Files), so the installer is downloaded to
        # the temp folder and run from there - see apply_setup.
        folder = tempfile.gettempdir()
        dest = os.path.join(folder, SETUP_ASSET)
    else:
        folder = os.path.dirname(sys.executable) if is_frozen() else tempfile.gettempdir()
        dest = os.path.join(folder, "NetworkDoctor.new" if IS_LINUX else "NetworkDoctor.new.exe")
    h = hashlib.sha256()
    total = info.get("exe_size") or 0
    done = 0
    try:
        with _get(info["exe_url"], 60) as r, open(dest, "wb") as f:
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                progress(done, total)
    except Exception as e:
        _rm(dest)
        raise UpdateError(f"Download failed ({e}).")
    if total and done != total:
        _rm(dest)
        raise UpdateError("Download was incomplete - update cancelled.")
    if h.hexdigest() != expected:
        _rm(dest)
        raise UpdateError("Downloaded file does not match the published checksum - update cancelled for safety.")
    return dest


def mac_bundle():
    """/Applications/Network Doctor.app when running from a built Mac app, else None."""
    p = os.path.abspath(sys.executable)
    for _ in range(4):
        p = os.path.dirname(p)
        if p.endswith(".app"):
            return p
    return None


def apply_mac(zip_path, args=()):
    """Unpacks the verified zip and starts a helper that swaps the .app after this process exits."""
    import zipfile
    bundle = mac_bundle()
    if not bundle:
        raise UpdateError("Could not find the Network Doctor app bundle to replace.")
    work = tempfile.mkdtemp(prefix="nd_update_")
    # ditto keeps the app's permissions and code-signature layout; zipfile is the fallback
    try:
        unpacked = subprocess.call(["ditto", "-x", "-k", zip_path, work]) == 0
    except OSError:
        unpacked = False
    if not unpacked:
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(work)
        for root, _, files in os.walk(work):  # zipfile loses the 'executable' bit
            if os.sep + "MacOS" in root:
                for f in files:
                    os.chmod(os.path.join(root, f), 0o755)
    apps = [os.path.join(work, x) for x in os.listdir(work) if x.endswith(".app")]
    if not apps:
        raise UpdateError("The downloaded update does not contain the app.")
    new_app = apps[0]
    script = os.path.join(work, "swap.sh")
    with open(script, "w") as f:
        f.write(f"""#!/bin/sh
while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done
rm -rf "{bundle}.old"
mv "{bundle}" "{bundle}.old" && mv "{new_app}" "{bundle}" && rm -rf "{bundle}.old"
[ -d "{bundle}" ] || mv "{bundle}.old" "{bundle}"
open "{bundle}"{(" --args " + " ".join(args)) if args else ""}
rm -rf "{work}" "{zip_path}"
""")
    os.chmod(script, 0o755)
    subprocess.Popen(["/bin/sh", script], start_new_session=True, close_fds=True, env=clean_env())


def clean_env():
    """Environment for starting a NEW copy of Network Doctor. A PyInstaller one-file exe passes private _PYI_* /
    _MEIPASS* variables to the copy it unpacks; a fresh start that inherits them takes itself for that copy, looks
    for its parent process - which has already closed - and stops with "Security validation failure: invalid
    originating onefile parent process (PID not found)". Remove them and tell PyInstaller to start fresh."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("_PYI", "_MEIPASS"))}
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
    return env


def apply_update(path, args=()):
    """Platform-independent: replace the running app with the verified download and start it again with <args>.
    Caller must exit."""
    if IS_MAC:
        apply_mac(path, args)
    elif IS_LINUX and is_packaged_install():
        apply_deb(path, args)
    elif IS_LINUX:
        apply_linux(path, args)
    elif str(path).lower().endswith("setup.exe"):
        apply_setup(path, args)
    else:
        apply_exe(path, args)


def apply_setup(path, args=()):
    """Update an INSTALLED copy by running the downloaded installer silently, with a UAC prompt.

    An installed app lives in Program Files, which it cannot write to, so swapping its own .exe never worked
    (see install_dir_writable). The installer can: Inno Setup replaces the files, keeps the Start-menu and
    uninstall entries correct, and /VERYSILENT means the only thing the user sees is Windows asking for
    permission once. A tiny helper runs it AFTER this process exits - the installer cannot replace a running
    .exe either - and then starts the new version. Caller must exit."""
    exe = sys.executable
    bat = os.path.join(tempfile.gettempdir(), f"nd_setup_{int(time.time())}.cmd")
    # /RESTARTAPPLICATIONS is deliberately NOT used: the helper starts the app itself, with our own arguments.
    script = f"""@echo off
ping -n 3 127.0.0.1 >nul
"{path}" /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /NOCANCEL
if errorlevel 1 (
  echo Network Doctor could not install the update - run "{path}" by hand. > "%TEMP%\\NetworkDoctor_update_failed.txt"
  set PYINSTALLER_RESET_ENVIRONMENT=1
  start "" "{exe}" --update-failed
  goto end
)
del "{path}" >nul 2>&1
set PYINSTALLER_RESET_ENVIRONMENT=1
start "" "{exe}" {" ".join(args)}
:end
del "%~f0"
"""
    with open(bat, "w", encoding="ascii", errors="replace") as f:
        f.write(script)
    kw = dict(creationflags=0x08000000, close_fds=True, env=clean_env())
    try:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
        kw["startupinfo"] = si
    except AttributeError:
        pass
    # ShellExecute "runas" so Windows asks for permission once; without it the silent install just fails.
    try:
        import ctypes
        if ctypes.windll.shell32.ShellExecuteW(None, "runas", "cmd.exe", f'/c "{bat}"', None, 0) > 32:
            return
    except Exception:  # noqa: BLE001 - fall back to a plain start (works when already elevated)
        pass
    subprocess.Popen(["cmd", "/c", bat], **kw)


def apply_deb(path, args=()):
    """Installs the downloaded .deb over the current /opt/networkdoctor install - the .deb-packaged
    counterpart to apply_mac/apply_linux/apply_exe above. dpkg can't replace a binary while it's running, so
    (same pattern as apply_exe's helper on Windows) a tiny detached shell script waits for this process to
    exit, then runs the install and restarts the app from the same path dpkg just updated in place.

    The install itself goes through 'pkexec', which pops the desktop's own native password prompt (the same
    one any other installer uses) - Network Doctor never sees, asks for, or stores the password. Needs
    policykit-1, which ships by default with GNOME/KDE/XFCE desktop sessions on Ubuntu; pkexec_available()
    lets the caller check first and fall back to the manual 'sudo apt install' instructions instead."""
    if not pkexec_available():
        _rm(path)
        raise UpdateError("Automatic updates need 'pkexec' (part of policykit-1), which isn't installed here. "
                          "Download the .deb from the Releases page and run "
                          "'sudo apt install ./NetworkDoctor_*_amd64.deb' instead.")
    exe = sys.executable
    helper = os.path.join(tempfile.gettempdir(), f"nd_update_{int(time.time())}.sh")
    log = os.path.join(tempfile.gettempdir(), "NetworkDoctor_update.log")
    script = f"""#!/bin/sh
while kill -0 {os.getpid()} 2>/dev/null; do sleep 1; done
if pkexec apt-get install -y "{path}" > "{log}" 2>&1; then
    rm -f "{path}"
else
    echo "Network Doctor could not install the update automatically - see {log}" >> "{log}"
fi
env PYINSTALLER_RESET_ENVIRONMENT=1 "{exe}" {" ".join(args)} &
rm -f "$0"
"""
    with open(helper, "w") as f:
        f.write(script)
    os.chmod(helper, 0o755)
    subprocess.Popen(["/bin/sh", helper], start_new_session=True, close_fds=True, env=clean_env())


def apply_linux(new_path, args=()):
    """Linux lets a running program's file be replaced: swap it in, then start the new one. Caller must exit.
    Not for the .deb install (see PACKAGED_INSTALL_DIR above) - NetworkDoctor.py never reaches this for one
    (it turns automatic/manual updates off for is_packaged_install(), mirroring core.IS_STORE), but the check
    stays here too in case something else ever calls apply_update() directly."""
    if is_packaged_install():
        _rm(new_path)
        raise UpdateError("This copy was installed from the .deb package, which apt manages - download the "
                           "newest NetworkDoctor_*_amd64.deb from the releases page and run "
                           "'sudo apt install ./NetworkDoctor_*_amd64.deb' to update.")
    exe = sys.executable
    try:
        os.chmod(new_path, 0o755)
        os.replace(new_path, exe)
    except OSError as e:
        _rm(new_path)
        raise UpdateError(f"Could not replace {exe} ({e}). Move Network Doctor to a folder you can write to.")
    subprocess.Popen([exe, *args], start_new_session=True, close_fds=True, env=clean_env())


def apply_exe(new_path, args=()):
    """Starts a helper that swaps the exe after this process exits, then restarts it. Caller must exit."""
    exe = sys.executable
    bat = os.path.join(tempfile.gettempdir(), f"nd_update_{int(time.time())}.cmd")
    script = f"""@echo off
set n=0
:wait
ping -n 2 127.0.0.1 >nul
move /y "{new_path}" "{exe}" >nul 2>&1 && goto done
set /a n+=1
if %n% lss 40 goto wait
echo Network Doctor could not replace "{exe}" - it may still be open. > "%TEMP%\\NetworkDoctor_update_failed.txt"
del "{new_path}" >nul 2>&1
set PYINSTALLER_RESET_ENVIRONMENT=1
start "" "{exe}" --update-failed
goto end
:done
set PYINSTALLER_RESET_ENVIRONMENT=1
start "" "{exe}" {" ".join(args)}
:end
del "%~f0"
"""
    with open(bat, "w", encoding="ascii", errors="replace") as f:
        f.write(script)
    # CREATE_NO_WINDOW only. Combining it with DETACHED_PROCESS makes Windows ignore the no-window
    # flag, so the helper's ping/move loop flashes a console window again and again while it waits
    # for this app to close. A hidden STARTUPINFO makes doubly sure nothing shows. The helper still
    # outlives this process without DETACHED_PROCESS (Windows does not kill it when the parent exits).
    kw = dict(creationflags=0x08000000, close_fds=True, env=clean_env())
    try:  # Windows-only; apply_exe never runs on other platforms (guarded so tests can call it)
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0  # SW_HIDE
        kw["startupinfo"] = si
    except AttributeError:
        pass
    subprocess.Popen(["cmd", "/c", bat], **kw)


def update_sources(info, folder):
    """Source (.py) install: downloads the files of the new version tag, keeping .bak copies."""
    new = {}
    names = list(SOURCE_FILES)
    try:  # newer versions list their own files, so files added later are fetched too
        lst = _get(f"https://raw.githubusercontent.com/{REPO}/{info['tag']}/desktop/SOURCE_FILES.txt", 20).read()
        extra = [x.strip() for x in lst.decode("utf-8", "replace").splitlines()
                 if x.strip().endswith(".py") and "/" not in x and "\\" not in x]
        names = list(dict.fromkeys(names + extra))
    except Exception:
        pass
    for name in names:
        url = f"https://raw.githubusercontent.com/{REPO}/{info['tag']}/desktop/{name}"
        try:
            new[name] = _get(url, 30).read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                continue  # file not part of that version
            raise UpdateError(f"Could not download {name} ({e}).")
        except Exception as e:
            raise UpdateError(f"Could not download {name} ({e}).")
        if not new[name].startswith((b"#", b"\xef\xbb\xbf#", b'"""', b"# -*-")) or b"\x00" in new[name]:
            raise UpdateError(f"{name} from GitHub does not look like a Python file - update cancelled.")
    if "NetworkDoctor.py" not in new:
        raise UpdateError("The new version's files were not found on GitHub.")
    for name, data in new.items():
        path = os.path.join(folder, name)
        if os.path.exists(path):
            try:
                os.replace(path, path + ".bak")
            except OSError:
                pass
        with open(path, "wb") as f:
            f.write(data)


def restart_sources(folder, args=()):
    subprocess.Popen([sys.executable, os.path.join(folder, "NetworkDoctor.py"), *args], cwd=folder, close_fds=True,
                     env=clean_env())


def cleanup_leftovers():
    """Removes a half-downloaded update file left from an earlier attempt."""
    if is_frozen():
        _rm(os.path.join(os.path.dirname(sys.executable), "NetworkDoctor.new" if IS_LINUX else "NetworkDoctor.new.exe"))
    if IS_LINUX and is_packaged_install():
        # the .deb's name carries a version number we don't know ahead of time, so sweep the temp dir
        # instead of a single fixed path - same spirit as the exe/zip cleanup above
        import glob
        for p in glob.glob(os.path.join(tempfile.gettempdir(), "NetworkDoctor_*_amd64.deb")):
            _rm(p)


def _rm(p):
    try:
        os.remove(p)
    except OSError:
        pass
