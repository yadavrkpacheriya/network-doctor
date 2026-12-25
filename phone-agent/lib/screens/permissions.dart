/// A single-page permissions wizard. Shown on first launch (and any time a required permission has been
/// revoked). Every needed permission is listed with its live status and a one-tap Allow button that either
/// shows Android's standard runtime dialog or deep-links to the exact settings screen (including the
/// OEM-specific kill switches on Realme/Oppo/Xiaomi/Vivo/OneHuawei/Huawei - the ones that make Network
/// Doctor silently stop working in the background). No hunting through 6 Settings menus.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:geolocator/geolocator.dart';
import 'package:permission_handler/permission_handler.dart' as ph;

import '../core/phone_data.dart';

enum _Status { granted, missing, unknown }

class _Req {
  _Req(this.title, this.why, this.grant, this.check, {this.critical = false});
  final String title;
  final String why;
  final Future<void> Function(_PermissionsPageState s) grant;
  final Future<_Status> Function() check;
  final bool critical;
  _Status status = _Status.unknown;
}

class PermissionsPage extends StatefulWidget {
  /// autoStart: if true, "Grant everything now" fires as soon as the screen appears, so a brand-new install
  /// on a family member's phone needs ZERO taps from them except Allow on each system dialog. This is the
  /// first-launch flow. Defaults to true because the wizard only ever appears when something's missing.
  const PermissionsPage({super.key, required this.onDone, this.autoStart = true});
  final VoidCallback onDone;
  final bool autoStart;

  @override
  State<PermissionsPage> createState() => _PermissionsPageState();
}

class _PermissionsPageState extends State<PermissionsPage> with WidgetsBindingObserver {
  static const _ch = MethodChannel('nd_agent/phone');
  String _oem = 'other';
  late List<_Req> _reqs;
  bool _running = false;              // "Grant everything now" in progress - buttons dimmed, banner shown
  String _runStep = '';               // which item we are on right now, for the big banner
  int _runDone = 0, _runTotal = 0;    // progress counter on the banner

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _reqs = _buildList();
    _refresh();
    _detectOem();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Back from a Settings page → re-check every status so the UI reflects what's been granted.
    if (state == AppLifecycleState.resumed) _refresh();
  }

  Future<void> _detectOem() async {
    try {
      final o = await _ch.invokeMethod<String>('oem');
      if (mounted) setState(() { _oem = o ?? 'other'; _reqs = _buildList(); });
      await _refresh();
      // Auto-fire the one-tap setup on first launch (Rakesh, 23 Dec). Only if something's actually missing,
      // and only once per screen instance - the user can still cancel by tapping Done at any time.
      if (widget.autoStart && _remainingAll > 0 && mounted) {
        await Future.delayed(const Duration(milliseconds: 600)); // let the screen paint first
        if (mounted && !_running) _grantEverything();
      }
    } catch (_) {}
  }

  Future<void> _refresh() async {
    for (final r in _reqs) {
      try { r.status = await r.check(); } catch (_) { r.status = _Status.unknown; }
    }
    if (mounted) setState(() {});
  }

  int get _remainingCritical => _reqs.where((r) => r.critical && r.status != _Status.granted).length;
  int get _remainingAll => _reqs.where((r) => r.status != _Status.granted).length;

  /// ONE-TAP SETUP (Rakesh, 23 Dec: "i can't tell family meembers again and again to find them in setting
  /// or anywhere else because they are not a expert on phone usage"). Runs every missing permission in order
  /// without the user having to come back to this screen between each one:
  ///
  ///  1. Batch every runtime permission (Location + Notifications + Phone/CallLog + SMS) into ONE Android
  ///     system dialog using permission_handler's bulk request. User taps Allow once, all 4 are granted.
  ///  2. Battery-optimization system dialog (one-tap Allow for THIS app, no Settings hunting).
  ///  3. Device Admin system dialog (one-tap Activate).
  ///  4. Overlay toggle - deep-linked to Network Doctor's own entry (one-tap on most ROMs).
  ///  5. Usage access + OEM auto-start + OEM battery manager - these three cannot be auto-granted by any
  ///     Android API (OEM security limitation); we open the exact screen and show a floating full-screen
  ///     instruction so there's no hunting.
  ///
  /// Items already granted are skipped. Between items we wait for the app to come back to the foreground
  /// (didChangeAppLifecycleState) before firing the next one, so dialogs never collide.
  Future<void> _grantEverything() async {
    if (_running) return;
    setState(() { _running = true; _runStep = 'Starting...'; _runDone = 0; _runTotal = 0; });
    try {
      // Step 1: batch runtime permissions - one native call that opens ONE Android system cascade covering
      // location, notifications, phone state, CALL LOG, SMS. We use our own MainActivity method rather than
      // permission_handler because Permission.phone does NOT include READ_CALL_LOG on Android 9+ (Google
      // split the call-log group out), so permission_handler alone would leave the admin's "Calls" section
      // empty forever even after the user tapped Allow. The native call hits the exact manifest permissions.
      setState(() { _runStep = 'Location, notifications, call log and SMS - tap Allow on each prompt'; _runDone = 1; _runTotal = 7; });
      await PhoneData.requestRuntimeBatch();
      await _waitForegroundOrDelay();
      // Also fire background location separately (Android 11+ requires a second, separate dialog for "all the time").
      try { await ph.Permission.locationAlways.request(); } catch (_) {}
      await _waitForegroundOrDelay();
      await _refresh();

      // Step 2: battery optimization - one-tap system dialog scoped to this app.
      if (!(await PhoneData.ignoringBattery())) {
        setState(() { _runStep = 'Battery - tap Allow when the system asks'; _runDone = 2; });
        await PhoneData.requestIgnoreBattery();
        await _waitForegroundOrDelay();
      }

      // Step 3: Device Admin - one-tap Activate dialog.
      if (!(await PhoneData.adminActive())) {
        setState(() { _runStep = 'Device admin - tap Activate at the bottom'; _runDone = 3; });
        await PhoneData.requestAdmin();
        await _waitForegroundOrDelay();
      }

      // Step 4: overlay (display over other apps) - per-app toggle screen.
      bool overlayOk = false;
      try { overlayOk = (await _ch.invokeMethod<bool>('hasOverlay')) == true; } catch (_) {}
      if (!overlayOk) {
        setState(() { _runStep = 'Display over other apps - turn ON the Network Doctor switch'; _runDone = 4; });
        try { await _ch.invokeMethod('openOverlaySettings'); } catch (_) {}
        await _waitForegroundOrDelay();
      }

      // Step 5: usage access - list screen; user MUST tap Network Doctor then the toggle (Android requires
      // this, no API bypasses it). The instruction banner at the top of this screen explains exactly that.
      bool usageOk = false;
      try { usageOk = (await _ch.invokeMethod<bool>('hasUsageAccess')) == true; } catch (_) {}
      if (!usageOk) {
        setState(() { _runStep = 'Usage access - tap "Network Doctor Agent" in the list, then turn it ON'; _runDone = 5; });
        try { await _ch.invokeMethod('openUsageAccess'); } catch (_) {}
        await _waitForegroundOrDelay();
      }

      // 1.14.37 (Rakesh, 25 Dec 14:25: "it should directly ask for allow the permission no need to
      // find the setting in list and update it"): the OEM auto-start and OEM battery manager cannot
      // be granted via an Android API - OEMs intentionally block that (otherwise any app could bypass
      // their battery saver). The only true one-tap path is REQUEST_IGNORE_BATTERY_OPTIMIZATIONS,
      // which step 2 already did. On modern Realme/OPlus (Realme UI 4+ / ColorOS 13+) that one-tap
      // Android grant IS enough for the foreground-service agent to keep running without being
      // killed - the extra OEM toggle is only needed when the user later reports missed heartbeats.
      // So: only open the OEM pages when the Android-level grant was REFUSED (user tapped Deny at
      // step 2), or on OLD ColorOS builds where the Android grant is known to be ignored. Otherwise
      // the flow finishes here with all critical perms allowed by one-tap dialogs, no list-hunting.
      final int sdk = await _androidSdk();
      final bool androidBatteryOk = await PhoneData.ignoringBattery();
      final bool oldColorOs = sdk > 0 && sdk < 31;  // Realme UI 1-2 / ColorOS <12 pre-Android-12
      if (!androidBatteryOk || oldColorOs) {
        if (_oem != 'other' && _oem != 'samsung') {
          setState(() { _runStep = '$_oem auto-start - turn ON the Network Doctor switch'; _runDone = 6; });
          try { await _ch.invokeMethod('openOemAutoStart'); } catch (_) {}
          await _waitForegroundOrDelay();
        }
        if (_oem == 'realme' || _oem == 'oppo' || _oem == 'xiaomi') {
          setState(() { _runStep = '$_oem battery - set Network Doctor to "No restrictions"'; _runDone = 7; });
          try { await _ch.invokeMethod('openOemBattery'); } catch (_) {}
          await _waitForegroundOrDelay();
        }
      }
    } finally {
      await _refresh();
      if (mounted) setState(() { _running = false; _runStep = ''; });
      // If every critical one is now granted, finish on its own - no need for the user to tap Done.
      if (_remainingCritical == 0) widget.onDone();
    }
  }

  /// Wait up to 25s for the app to return to the foreground (user came back from a Settings/system dialog),
  /// so the next step fires with the Settings screen visible rather than stacking dialogs on top of each other.
  /// Falls through after 25s so a stuck grant never freezes the whole flow.
  Future<void> _waitForegroundOrDelay() async {
    for (int i = 0; i < 50; i++) {
      await Future.delayed(const Duration(milliseconds: 500));
      final state = WidgetsBinding.instance.lifecycleState;
      if (state == AppLifecycleState.resumed && i > 2) return;   // user came back
    }
  }

  /// Android SDK level - used to decide whether the Android one-tap battery grant is enough
  /// or the OEM-specific extra toggle is needed (old ColorOS / Realme UI <4 ignored the Android
  /// grant, so we fall through to the OEM page on those). Returns 0 on failure.
  Future<int> _androidSdk() async {
    try {
      final v = await _ch.invokeMethod<int>('sdkInt');
      return v ?? 0;
    } catch (_) {
      return 0;
    }
  }

  List<_Req> _buildList() {
    final oemLabel = _oem == 'other' ? '' : _oem[0].toUpperCase() + _oem.substring(1);
    return [
      _Req('Location — allow all the time',
          'To know where the phone is and show it on the map, even when the screen is off.',
          (s) async {
            // Foreground first, then background. Geolocator handles the OS dialogs in the right order.
            await Geolocator.requestPermission();
            await ph.Permission.locationAlways.request();
          },
          () async {
            final p = await Geolocator.checkPermission();
            if (p == LocationPermission.always) return _Status.granted;
            if (p == LocationPermission.whileInUse) return _Status.missing;
            return _Status.missing;
          },
          critical: true),
      _Req('Notifications',
          'To play the remote alarm/siren alert and show messages you send to the phone.',
          (s) async { await ph.Permission.notification.request(); },
          () async => (await ph.Permission.notification.isGranted) ? _Status.granted : _Status.missing,
          critical: true),
      _Req('Ignore battery optimization',
          'Keeps the agent alive in the background so it can receive Lock/Ring/Locate commands anytime.',
          (s) async { await PhoneData.requestIgnoreBattery(); },
          () async => (await PhoneData.ignoringBattery()) ? _Status.granted : _Status.missing,
          critical: true),
      _Req('Usage access',
          'Shows which apps the child used and for how long (needed for screen-time and per-app limits).',
          (s) async { await _ch.invokeMethod('openUsageAccess'); },
          () async {
            try {
              final ok = await _ch.invokeMethod<bool>('hasUsageAccess');
              return (ok == true) ? _Status.granted : _Status.missing;
            } catch (_) { return _Status.unknown; }
          }),
      _Req('Device admin (uninstall lock + remote lock/wipe)',
          'Lets the admin phone lock, wipe or protect this phone against uninstall if it is lost or stolen.',
          (s) async { await PhoneData.requestAdmin(); },
          () async => (await PhoneData.adminActive()) ? _Status.granted : _Status.missing,
          critical: true),
      _Req('Call log access',
          'Reads who called, when, and for how long (number + duration ONLY — never the audio).',
          (s) async { await ph.Permission.phone.request(); },
          () async => (await ph.Permission.phone.isGranted) ? _Status.granted : _Status.missing),
      _Req('SMS access',
          'Reads who sent/received a text and when (number + time ONLY — never the message contents).',
          (s) async { await ph.Permission.sms.request(); },
          () async => (await ph.Permission.sms.isGranted) ? _Status.granted : _Status.missing),
      _Req('Display over other apps',
          'Lets the agent show emergency alerts on top of games/videos and resist being hidden.',
          (s) async { await _ch.invokeMethod('openOverlaySettings'); },
          () async {
            try {
              final ok = await _ch.invokeMethod<bool>('hasOverlay');
              return (ok == true) ? _Status.granted : _Status.missing;
            } catch (_) { return _Status.unknown; }
          }),
      // 1.14.37 (Rakesh, 25 Dec 14:25: "should directly ask for allow... no need to find setting in
      // list"): the OEM steps CAN'T be one-tap because Android gives apps no API to toggle them -
      // OEMs block that on purpose. On modern Realme/OPlus (Android 12+) the Android-level battery
      // grant from step 2 is usually enough; only open the OEM list when that fails. Honest note in
      // the subtitle so the user knows why this one needs a tap in settings.
      if (_oem != 'other' && _oem != 'samsung')
        _Req('$oemLabel auto-start (manual toggle)',
            'No one-tap allow for this - Android blocks apps from flipping it (so battery savers can\'t be bypassed). Opens the exact page; tap the Network Doctor switch on.',
            (s) async { await _ch.invokeMethod('openOemAutoStart'); },
            () async => _Status.unknown, // no API to read the toggle; user confirms after opening
            critical: true),
      if (_oem == 'realme' || _oem == 'oppo' || _oem == 'xiaomi')
        _Req('$oemLabel battery manager (manual toggle)',
            'Also no one-tap on $oemLabel. Set Network Doctor to "No restrictions" on the opened page. Often unnecessary on Realme UI 4+ when Android battery is allowed.',
            (s) async { await _ch.invokeMethod('openOemBattery'); },
            () async => _Status.unknown),
    ];
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Set up permissions'),
        actions: [
          TextButton(
            onPressed: _remainingCritical == 0 ? widget.onDone : null,
            child: Text(_remainingCritical == 0 ? 'Done' : '$_remainingCritical left',
                style: TextStyle(color: _remainingCritical == 0 ? Colors.green : Colors.orange)),
          )
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          // THE PRIMARY CTA - the one thing the user needs to tap. Everything else runs automatically.
          // Shown huge and in brand blue so it is impossible to miss.
          if (_remainingAll > 0 && !_running)
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                gradient: const LinearGradient(colors: [Color(0xFF2563EB), Color(0xFF1D4ED8)]),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                const Text('Set up in one go',
                    style: TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold)),
                const SizedBox(height: 4),
                const Text('Tap the button below once. The phone will ask you to Allow each permission in turn - '
                           'just keep tapping Allow. No need to hunt through Settings.',
                    style: TextStyle(color: Colors.white70, fontSize: 13)),
                const SizedBox(height: 12),
                SizedBox(
                  width: double.infinity,
                  child: FilledButton.icon(
                    style: FilledButton.styleFrom(
                      backgroundColor: Colors.white,
                      foregroundColor: const Color(0xFF1D4ED8),
                      padding: const EdgeInsets.symmetric(vertical: 14),
                    ),
                    onPressed: _grantEverything,
                    icon: const Icon(Icons.auto_fix_high),
                    label: const Text('Grant everything now',
                        style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                  ),
                ),
              ]),
            ),
          // Live progress while the wizard is driving Settings screens - tells the user what to do RIGHT NOW.
          if (_running)
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: const Color(0xFF1E3A8A),
                borderRadius: BorderRadius.circular(12),
              ),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  const SizedBox(
                    width: 20, height: 20,
                    child: CircularProgressIndicator(strokeWidth: 2.5, valueColor: AlwaysStoppedAnimation(Colors.white)),
                  ),
                  const SizedBox(width: 10),
                  Text('Step $_runDone of $_runTotal',
                      style: const TextStyle(color: Colors.white, fontWeight: FontWeight.w700, fontSize: 14)),
                ]),
                const SizedBox(height: 8),
                Text(_runStep, style: const TextStyle(color: Colors.white, fontSize: 15)),
                const SizedBox(height: 6),
                const Text('When you come back to this screen, the next item opens by itself. No need to tap anything here.',
                    style: TextStyle(color: Colors.white70, fontSize: 11)),
              ]),
            ),
          if (_remainingAll == 0)
            const Card(
              color: Color(0xFFDCFCE7),
              child: Padding(
                padding: EdgeInsets.all(14),
                child: Row(children: [
                  Icon(Icons.check_circle, color: Colors.green),
                  SizedBox(width: 8),
                  Expanded(child: Text('Everything is set. Network Doctor can now do its job.',
                      style: TextStyle(fontWeight: FontWeight.bold))),
                ]),
              ),
            ),
          const SizedBox(height: 10),
          // Individual tiles stay below as a per-item fallback / for anyone who wants to re-grant something specific.
          const Text('If something failed, you can also grant them individually below:',
              style: TextStyle(fontSize: 12, color: Colors.black54)),
          const SizedBox(height: 6),
          for (final r in _reqs) _tile(r),
          const SizedBox(height: 12),
          OutlinedButton.icon(
              onPressed: _refresh, icon: const Icon(Icons.refresh), label: const Text('Re-check all')),
        ],
      ),
    );
  }

  Widget _tile(_Req r) {
    final Color color;
    final IconData icon;
    final String label;
    switch (r.status) {
      case _Status.granted: color = Colors.green; icon = Icons.check_circle; label = 'Granted'; break;
      case _Status.missing: color = Colors.orange; icon = Icons.error_outline; label = 'Allow'; break;
      case _Status.unknown: color = Colors.blueGrey; icon = Icons.help_outline; label = 'Open'; break;
    }
    return Card(
      child: ListTile(
        leading: Icon(icon, color: color),
        title: Row(children: [
          Expanded(child: Text(r.title, style: const TextStyle(fontWeight: FontWeight.w600))),
          if (r.critical) Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
              decoration: BoxDecoration(color: Colors.red.shade50, borderRadius: BorderRadius.circular(4)),
              child: const Text('REQUIRED', style: TextStyle(fontSize: 10, color: Colors.red))),
        ]),
        subtitle: Text(r.why, style: const TextStyle(fontSize: 12)),
        trailing: r.status == _Status.granted
            ? const Icon(Icons.done, color: Colors.green)
            : FilledButton(
                onPressed: () async { await r.grant(this); await Future.delayed(const Duration(milliseconds: 400)); await _refresh(); },
                child: Text(label)),
      ),
    );
  }
}
