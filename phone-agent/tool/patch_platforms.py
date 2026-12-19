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
]


def main():
    if not MANIFEST.exists():
        print("no manifest yet - nothing to patch")
        return 0
    text = MANIFEST.read_text(encoding="utf-8")
    add = "\n".join('    <uses-permission android:name="%s"/>' % p for p in PERMS if p not in text)
    if add:
        text = re.sub(r"(<manifest[^>]*>)", r"\1\n" + add, text, count=1)
    # the label staff see in Settings > Apps
    text = text.replace('android:label="nd_agent"', 'android:label="Network Doctor Agent"')
    MANIFEST.write_text(text, encoding="utf-8")
    print("manifest patched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
