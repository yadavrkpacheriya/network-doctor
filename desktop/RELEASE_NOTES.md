## Network Doctor 9.83

#### agent version 2.9.47   ·   mobile 1.95.0

- **The installed app can now update itself - the reason every build had to be installed by hand.** The updater always downloaded NetworkDoctor.exe and had a helper replace the running one where it stands. That is right for the portable copy and impossible for the installed copy: the installer puts the app in `C:\Program Files\Network Doctor`, which an ordinary user cannot write to, so the download failed, the swap failed 40 times, and the update gave up without saying anything. An installed copy now fetches **NetworkDoctor-Setup.exe** instead, to the temp folder, and runs it with `/VERYSILENT /SUPPRESSMSGBOXES /NORESTART` after the app closes - Windows asks for permission once, the files are replaced properly (Start menu and uninstall entry stay correct) and the new version starts itself. The portable copy keeps the old, faster swap; Linux and macOS are untouched.
- **The phone app updates itself too - and could not before, because no new build existed.** The in-app updater (check on launch, on resume, and every day; download, checksum, install) has been there all along, but the Android build had been failing since 17 December, so there was never a newer release for it to find. With 1.95.0 published, a phone on an older build now offers the update by itself.

