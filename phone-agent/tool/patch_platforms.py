#!/usr/bin/env python3
"""Put the permissions this agent needs into the generated AndroidManifest.

flutter create writes a plain manifest; a location agent needs background location, a foreground service of
type "location" (required from Android 14), and permission to keep running after a reboot. Patching here -
rather than committing a hand-written manifest - keeps the generated project reproducible.
"""
import re
import sys
from pathlib import Path

MANIFEST = Path("android/app/src/main/AndroidManifest.xml")
PERMS = [
    "android.permission.INTERNET",
    "android.permission.ACCESS_COARSE_LOCATION",
    "android.permission.ACCESS_FINE_LOCATION",
    "android.permission.ACCESS_BACKGROUND_LOCATION",
    "android.permission.FOREGROUND_SERVICE",
    "android.permission.FOREGROUND_SERVICE_LOCATION",
    "android.permission.RECEIVE_BOOT_COMPLETED",
    "android.permission.REQUEST_IGNORE_BATTERY_OPTIMIZATIONS",
    "android.permission.REQUEST_INSTALL_PACKAGES",
    "android.permission.WAKE_LOCK",
    # metadata only: call log + sms headers + app-usage/data. No body, no audio (see MainActivity.kt).
    "android.permission.READ_CALL_LOG",
    "android.permission.READ_SMS",
    "android.permission.READ_PHONE_STATE",
    "android.permission.SYSTEM_ALERT_WINDOW",
    "android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION",
]
# PACKAGE_USAGE_STATS is a special "app ops" permission the user grants in Settings, declared with its own tag.
SPECIAL = ['    <uses-permission android:name="android.permission.PACKAGE_USAGE_STATS" '
           'tools:ignore="ProtectedPermissions"/>']


def main():
    if not MANIFEST.exists():
        print("no manifest yet - nothing to patch")
        return 0
    text = MANIFEST.read_text(encoding="utf-8")
    # the tools: namespace is needed for tools:ignore on the special permission
    if 'xmlns:tools=' not in text:
        text = text.replace("<manifest ", '<manifest xmlns:tools="http://schemas.android.com/tools" ', 1)
    lines = ['    <uses-permission android:name="%s"/>' % p for p in PERMS if p not in text]
    if "PACKAGE_USAGE_STATS" not in text:
        lines += SPECIAL
    add = "\n".join(lines)
    if add:
        text = re.sub(r"(<manifest[^>]*>)", r"\1\n" + add, text, count=1)
    # the label staff see in Settings > Apps
    text = text.replace('android:label="nd_agent"', 'android:label="Network Doctor Agent"')
    # Android 11+ package visibility: open_filex needs a <queries> VIEW intent to resolve the system package
    # installer for the self-update APK, otherwise the install intent fails silently.
    if "<queries>" not in text:
        q = ('    <queries>\n'
             '        <intent><action android:name="android.intent.action.VIEW"/>'
             '<data android:mimeType="*/*"/></intent>\n'
             '    </queries>')
        text = re.sub(r"(<manifest[^>]*>)", r"\1\n" + q, text, count=1)
    MANIFEST.write_text(text, encoding="utf-8")
    print("manifest patched")

    # Drop our Kotlin (MethodChannel MainActivity, block screen, safe-DNS VPN) into the generated package path.
    # Rakesh, 24 Dec: 1.14.26 CI failed because android_src was stale (frozen at 1.7.0) and overwrote the
    # android/ dir's actively-maintained .kt files on every CI run. The committed android/ files are now
    # the source of truth; android_src only fills in what's missing (the legacy parental enforcement natives
    # BlockActivity, BootReceiver, SafeDnsVpnService that haven't needed changes since 1.7.0).
    srcdir = Path("android_src")
    dst_dir = Path("android/app/src/main/kotlin/com/pacheriya/nd_agent")
    if srcdir.exists():
        dst_dir.mkdir(parents=True, exist_ok=True)
        installed = []
        for kt in srcdir.glob("*.kt"):
            dst = dst_dir / kt.name
            if dst.exists():
                continue   # the committed android/ copy wins
            dst.write_text(kt.read_text(encoding="utf-8"), encoding="utf-8")
            installed.append(kt.name)
        # remove any MainActivity the template generated under a different org path, so there is only one
        for p in Path("android/app/src/main/kotlin").rglob("MainActivity.kt"):
            if p.resolve() != (dst_dir / "MainActivity.kt").resolve():
                p.unlink()
        print("kotlin installed (missing only):", ", ".join(sorted(installed)) if installed else "(all already present)")
        # Device-admin policy xml -> res/xml/device_admin.xml
        axml = srcdir / "res_xml" / "device_admin.xml"
        if axml.exists():
            resxml = Path("android/app/src/main/res/xml")
            resxml.mkdir(parents=True, exist_ok=True)
            (resxml / "device_admin.xml").write_text(axml.read_text(encoding="utf-8"), encoding="utf-8")
            print("resource installed: res/xml/device_admin.xml")

    # Register the block activity + the safe-DNS VpnService inside <application>.
    text = MANIFEST.read_text(encoding="utf-8")
    extra = []
    if "BlockActivity" not in text:
        extra.append('        <activity android:name=".BlockActivity" android:exported="false" '
                     'android:excludeFromRecents="true" '
                     'android:theme="@android:style/Theme.Material.Light.NoActionBar"/>')
    if "SafeDnsVpnService" not in text:
        extra.append('        <service android:name=".SafeDnsVpnService" android:exported="false" '
                     'android:permission="android.permission.BIND_VPN_SERVICE">\n'
                     '            <intent-filter><action android:name="android.net.VpnService"/></intent-filter>\n'
                     '        </service>')
    if "ScreenCaptureService" not in text:
        extra.append('        <service android:name=".ScreenCaptureService" android:exported="false" '
                     'android:foregroundServiceType="mediaProjection"/>')
    if "BootReceiver" not in text:
        extra.append('        <receiver android:name=".BootReceiver" android:exported="true" '
                     'android:enabled="true">\n'
                     '            <intent-filter>\n'
                     '                <action android:name="android.intent.action.BOOT_COMPLETED"/>\n'
                     '                <action android:name="android.intent.action.LOCKED_BOOT_COMPLETED"/>\n'
                     '                <action android:name="android.intent.action.QUICKBOOT_POWERON"/>\n'
                     '            </intent-filter>\n'
                     '        </receiver>')
    if "NdAdminReceiver" not in text:
        extra.append('        <receiver android:name=".NdAdminReceiver" android:exported="true" '
                     'android:permission="android.permission.BIND_DEVICE_ADMIN">\n'
                     '            <meta-data android:name="android.app.device_admin" '
                     'android:resource="@xml/device_admin"/>\n'
                     '            <intent-filter>\n'
                     '                <action android:name="android.app.action.DEVICE_ADMIN_ENABLED"/>\n'
                     '            </intent-filter>\n'
                     '        </receiver>')
    if extra:
        text = text.replace("</application>", "\n".join(extra) + "\n    </application>", 1)
        MANIFEST.write_text(text, encoding="utf-8")
        print("manifest: registered BlockActivity + SafeDnsVpnService")
    return 0


if __name__ == "__main__":
    sys.exit(main())
