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
    "android.permission.WAKE_LOCK",
    # metadata only: call log + sms headers + app-usage/data. No body, no audio (see MainActivity.kt).
    "android.permission.READ_CALL_LOG",
    "android.permission.READ_SMS",
    "android.permission.READ_PHONE_STATE",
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
    MANIFEST.write_text(text, encoding="utf-8")
    print("manifest patched")

    # Drop our MethodChannel MainActivity into the generated package path (overwrites the template one).
    src = Path("android_src/MainActivity.kt")
    if src.exists():
        dst_dir = Path("android/app/src/main/kotlin/com/pacheriya/nd_agent")
        dst_dir.mkdir(parents=True, exist_ok=True)
        (dst_dir / "MainActivity.kt").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        # remove any MainActivity the template generated under a different org path, so there is only one
        for p in Path("android/app/src/main/kotlin").rglob("MainActivity.kt"):
            if p.resolve() != (dst_dir / "MainActivity.kt").resolve():
                p.unlink()
        print("MainActivity.kt installed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
