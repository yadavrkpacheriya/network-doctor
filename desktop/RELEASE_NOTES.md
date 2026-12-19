## Network Doctor 9.82

#### agent version 2.9.47   ·   mobile 1.95.0

- **The phone app has not been buildable since 17 December - fixed.** One line of broken Dart (`pc_screen.dart` used `_pc`, which belongs to a different class in that file) made `flutter analyze` fail, so the Android workflow stopped before building the APK. Every phone-side change since then - including the phone half of the remote-address auto-adoption, the whole point of the "works on Wi-Fi, not outside" fix - never reached the phone at all. The phone was still running 1.93.0 while the PC was on 9.81.
- **Starting the tunnel now actually saves the PC's own public address.** Pressing "Start tunnel" only set the label on that screen: the address was never written to the settings, never given to the phone-link server, and never cleared from the 5-minute remote-hint cache. So the PC did not know its own public address, /api/state advertised nothing, the phone had nothing to adopt, and the address had to be typed in by hand again after every restart - which is exactly when a quick tunnel changes it. It is now saved in all three places the moment the tunnel reports it (and polled for a minute if cloudflared is slow to print it). Stopping the tunnel forgets the dead address instead of leaving the phone pointed at it.

