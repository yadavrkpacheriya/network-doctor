/// Dart side of the native metadata reader (MainActivity.kt). Turns the raw maps the platform channel returns
/// into the typed records in report.dart / apps.dart. No content is ever requested or returned - see the
/// native file's header.
library;

import 'package:flutter/services.dart';

import 'apps.dart';
import 'report.dart';

class PhoneData {
  static const _ch = MethodChannel('nd_agent/phone');

  /// Register a callback that fires when the native side pings 'wake' (screen on, user unlock, network
  /// reconnect). The agent uses this to trigger an IMMEDIATE pollCommands / heartbeat instead of waiting
  /// for the next 3-second timer tick - making a command land within ~1 second of the phone waking.
  static void onWake(void Function() cb) {
    _ch.setMethodCallHandler((call) async {
      if (call.method == 'wake') { try { cb(); } catch (_) {} }
    });
  }

  /// Has the user granted "usage access" in Settings? App-usage time needs it; without it the list is empty.
  /// True when SYSTEM_ALERT_WINDOW ("Display over other apps") is granted. Used by the admin's missing-perms
  /// panel and by the permissions wizard. Fails closed (false) so a flaky native read never reports a false grant.
  static Future<bool> hasOverlay() async {
    try {
      return (await _ch.invokeMethod<bool>('hasOverlay')) ?? false;
    } catch (_) {
      return false;
    }
  }

  static Future<bool> hasUsageAccess() async {
    try {
      return (await _ch.invokeMethod<bool>('hasUsageAccess')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Per-app foreground seconds + data bytes over the last [hours], already named and categorised.
  static Future<List<AppUse>> appUsage({int hours = 24}) async {
    final out = <AppUse>[];
    try {
      final rows = await _ch.invokeMethod<List<dynamic>>('appUsage', {'hours': hours});
      for (final r in rows ?? const []) {
        final m = Map<String, dynamic>.from(r as Map);
        final pkg = (m['package'] ?? '').toString();
        if (pkg.isEmpty) continue;
        // 1.15.0: agent now sends 'label' from Android's PackageManager (the REAL app name the
        // phone shows in Settings). We feed it as reportedName so identify() uses "Play Store"
        // instead of the derived "Vending", "Phone" instead of "Dialer", etc.
        final info = identify(pkg, reportedName: (m['label'] ?? '').toString());
        out.add(AppUse(
          pkg,
          name: info.name,
          seconds: (m['seconds'] as num?)?.toInt() ?? 0,
          rxBytes: (m['rx_bytes'] as num?)?.toInt() ?? 0,
          txBytes: (m['tx_bytes'] as num?)?.toInt() ?? 0,
        ));
      }
    } catch (_) {}
    out.sort((a, b) => b.seconds.compareTo(a.seconds));
    return out;
  }

  /// 1.17.0 notification history (metadata only: pkg + title + ts). Body text is deliberately
  /// NOT captured - the native listener only reads title, per Rakesh's 21-Dec monitor-only policy.
  static Future<bool> notifListenerGranted() async {
    try { return (await _ch.invokeMethod<bool>('notifListenerGranted')) ?? false; }
    catch (_) { return false; }
  }
  static Future<void> openNotifListenerSettings() async {
    try { await _ch.invokeMethod('openNotifListenerSettings'); } catch (_) {}
  }
  static Future<List<Map<String, dynamic>>> notifHistory({int max = 200}) async {
    try {
      final rows = await _ch.invokeMethod<List<dynamic>>('notifHistory', {'max': max});
      return [for (final r in rows ?? const []) Map<String, dynamic>.from(r as Map)];
    } catch (_) { return <Map<String, dynamic>>[]; }
  }

  /// Call-log metadata (number, direction, time, duration). Never audio.
  static Future<List<CallRecord>> callLog({int max = 200}) async {
    final out = <CallRecord>[];
    try {
      final rows = await _ch.invokeMethod<List<dynamic>>('callLog', {'max': max});
      for (final r in rows ?? const []) {
        final m = Map<String, dynamic>.from(r as Map);
        out.add(CallRecord(
          (m['number'] ?? '').toString(),
          (m['direction'] ?? 'other').toString(),
          DateTime.fromMillisecondsSinceEpoch((m['date'] as num?)?.toInt() ?? 0),
          seconds: (m['seconds'] as num?)?.toInt() ?? 0,
          contact: (m['contact'] ?? '').toString(),
        ));
      }
    } catch (_) {}
    return out;
  }

  /// The package in the foreground right now (needs usage access). "" if unknown.
  static Future<String> foregroundApp() async {
    try {
      return (await _ch.invokeMethod<String>('foregroundApp')) ?? '';
    } catch (_) {
      return '';
    }
  }

  /// Show the full-screen block page with [reason] and send the child Home.
  static Future<void> blockNow(String reason) async {
    try {
      await _ch.invokeMethod('blockNow', {'reason': reason});
    } catch (_) {}
  }

  /// Turn the safe-content DNS filter on. Returns false when the VPN still needs the one-time consent
  /// (Android then shows its own "allow VPN" dialog; calling again after the user accepts turns it on).
  static Future<bool> safeDnsOn() async {
    try {
      return (await _ch.invokeMethod<bool>('safeDnsOn')) ?? false;
    } catch (_) {
      return false;
    }
  }

  static Future<void> safeDnsOff() async {
    try {
      await _ch.invokeMethod('safeDnsOff');
    } catch (_) {}
  }

  /// Ask for the ONE-TIME screen-capture consent (the only prompt the phone's user ever sees for this).
  static Future<void> captureConsent() async {
    try {
      await _ch.invokeMethod('captureConsent');
    } catch (_) {}
  }

  /// Is a capture session live (approved and held by the foreground service)?
  static Future<bool> captureOn() async {
    try {
      return (await _ch.invokeMethod<bool>('captureOn')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Is the phone actually in use right now (screen on AND unlocked)? Used to skip screen checks while idle.
  static Future<bool> inUse() async {
    try {
      return (await _ch.invokeMethod<bool>('inUse')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Grab one screenshot; returns the JPEG file path on the phone, or null.
  static Future<String?> captureScreenshot() async {
    try {
      return await _ch.invokeMethod<String>('captureScreenshot');
    } catch (_) {
      return null;
    }
  }

  static Future<void> stopCapture() async {
    try {
      await _ch.invokeMethod('stopCapture');
    } catch (_) {}
  }

  /// Is the uninstall-lock (Device Admin) active?
  static Future<bool> adminActive() async {
    try {
      return (await _ch.invokeMethod<bool>('adminActive')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Ask to turn on the uninstall lock (one-time Device Admin approval).
  static Future<void> requestAdmin() async {
    try {
      await _ch.invokeMethod('requestAdmin');
    } catch (_) {}
  }

  // --- remote actions (triggered by a command from the admin app) ---

  /// Lock the screen now (needs device admin). Returns false if admin isn't on.
  static Future<bool> deviceLock() async {
    try {
      return (await _ch.invokeMethod<bool>('deviceLock')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Is the agent installed as Device Owner? When true, updates install silently + permissions auto-grant +
  /// uninstall is hard-blocked. It is the one way to truly never touch the phone again.
  static Future<bool> isDeviceOwner() async {
    try {
      return (await _ch.invokeMethod<bool>('isDeviceOwner')) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Install an APK silently (Device Owner only). Returns false when not DO, so the caller can fall back to
  /// Android's one-tap installer.
  static Future<bool> silentInstallApk(String path) async {
    try {
      return (await _ch.invokeMethod<bool>('silentInstallApk', {'path': path})) ?? false;
    } catch (_) {
      return false;
    }
  }

  /// Silently grant every runtime permission (Device Owner only). Call once after enrollment / after an update
  /// adds a new permission; afterwards the user is never asked for a permission dialog again.
  static Future<void> autoGrantAllPermissions() async {
    try { await _ch.invokeMethod('autoGrantAllPermissions'); } catch (_) {}
  }

  /// Hard-block uninstall at the OS level (Device Owner only). Beyond what device-admin provides.
  static Future<void> blockUninstall() async {
    try { await _ch.invokeMethod('blockUninstall'); } catch (_) {}
  }

  /// Factory-reset the phone (needs device admin). Only ever called from an explicit admin "wipe" command.
  static Future<bool> deviceWipe() async {
    try {
      return (await _ch.invokeMethod<bool>('deviceWipe')) ?? false;
    } catch (_) {
      return false;
    }
  }

  static Future<void> ring() async {
    try {
      await _ch.invokeMethod('ring');
    } catch (_) {}
  }

  static Future<void> stopRing() async {
    try {
      await _ch.invokeMethod('stopRing');
    } catch (_) {}
  }

  static Future<void> showMessage(String text) async {
    try {
      await _ch.invokeMethod('showMessage', {'text': text});
    } catch (_) {}
  }

  // --- reliability ---

  static Future<bool> ignoringBattery() async {
    try {
      return (await _ch.invokeMethod<bool>('ignoringBattery')) ?? true;
    } catch (_) {
      return true;
    }
  }

  /// Ask Android to show the runtime-permission dialog for every permission the agent declares (location,
  /// notifications, phone state, CALL LOG, SMS). One system dialog cascade - no Settings hunting. Returns
  /// immediately; the user's answers arrive asynchronously (we re-check perms on resume).
  static Future<void> requestRuntimeBatch() async {
    try { await _ch.invokeMethod('requestRuntimeBatch'); } catch (_) {}
  }

  static Future<void> requestIgnoreBattery() async {
    try {
      await _ch.invokeMethod('requestIgnoreBattery');
    } catch (_) {}
  }

  /// SMS metadata (number, direction, time). Never the message body.
  static Future<List<SmsRecord>> smsLog({int max = 200}) async {
    final out = <SmsRecord>[];
    try {
      final rows = await _ch.invokeMethod<List<dynamic>>('smsLog', {'max': max});
      for (final r in rows ?? const []) {
        final m = Map<String, dynamic>.from(r as Map);
        out.add(SmsRecord(
          (m['number'] ?? '').toString(),
          (m['direction'] ?? 'in').toString(),
          DateTime.fromMillisecondsSinceEpoch((m['date'] as num?)?.toInt() ?? 0),
        ));
      }
    } catch (_) {}
    return out;
  }
}
