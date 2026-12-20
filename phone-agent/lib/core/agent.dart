/// Settings, sending and the tracking loop. The decisions live in geo.dart / report.dart (and are tested);
/// this file is the plumbing that talks to the phone and to Network Doctor.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:battery_plus/battery_plus.dart';
import 'package:geolocator/geolocator.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'geo.dart';
import 'parental.dart';
import 'phone_data.dart';
import 'report.dart';

const agentVersion = '1.7.0';

/// What the phone was told once, at setup.
class AgentSettings {
  AgentSettings({this.serverUrl = '', this.reportKey = '', this.deviceId = '', this.owner = '', this.dept = '',
      this.sites = const [], this.running = false});
  String serverUrl; // https://nd.pacheriya.com  (or http://192.168.0.70:8787 on the office LAN)
  String reportKey;
  String deviceId;
  String owner;
  String dept;
  List<Site> sites;
  bool running;

  static Future<AgentSettings> load() async {
    final p = await SharedPreferences.getInstance();
    List<Site> sites = const [];
    try {
      sites = [
        for (final s in (jsonDecode(p.getString('sites') ?? '[]') as List))
          Site.fromJson(Map<String, dynamic>.from(s as Map))
      ];
    } catch (_) {}
    return AgentSettings(
      serverUrl: p.getString('server') ?? '',
      reportKey: p.getString('key') ?? '',
      deviceId: p.getString('device') ?? '',
      owner: p.getString('owner') ?? '',
      dept: p.getString('dept') ?? '',
      sites: sites,
      running: p.getBool('running') ?? false,
    );
  }

  Future<void> save() async {
    final p = await SharedPreferences.getInstance();
    await p.setString('server', serverUrl.trim());
    await p.setString('key', reportKey.trim());
    await p.setString('device', deviceId.trim());
    await p.setString('owner', owner.trim());
    await p.setString('dept', dept.trim());
    await p.setString('sites', jsonEncode([for (final s in sites) s.toJson()]));
    await p.setBool('running', running);
  }

  bool get paired => serverUrl.trim().isNotEmpty && reportKey.trim().isNotEmpty && deviceId.trim().isNotEmpty;
}

/// Sends a report file the way the Windows agent does: POST /api/agent?name=...&replace=1 with X-ND-Report.
class Sender {
  Sender(this.settings, {http.Client? client}) : _c = client ?? http.Client();
  final AgentSettings settings;
  final http.Client _c;

  Future<bool> send(Pending p) async {
    final base = settings.serverUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return false;
    final uri = Uri.parse('$base/api/agent?name=${Uri.encodeQueryComponent(p.name)}&replace=1');
    try {
      final r = await _c
          .post(uri,
              headers: {'X-ND-Report': settings.reportKey.trim(), 'Content-Type': p.contentType},
              body: utf8.encode(p.body))
          .timeout(const Duration(seconds: 20));
      return r.statusCode >= 200 && r.statusCode < 300;
    } catch (_) {
      return false; // no signal, PC asleep, tunnel down: it stays in the outbox
    }
  }

  /// Upload one screenshot (raw JPEG) to the PC. The office end stores it as shot-<dev>-<ts>.jpg.
  Future<bool> sendShot(List<int> jpeg) async {
    final base = settings.serverUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return false;
    final uri = Uri.parse('$base/api/phone-shot?dev=${Uri.encodeQueryComponent(settings.deviceId.trim())}');
    try {
      final r = await _c
          .post(uri,
              headers: {'X-ND-Report': settings.reportKey.trim(), 'Content-Type': 'image/jpeg'}, body: jpeg)
          .timeout(const Duration(seconds: 30));
      return r.statusCode >= 200 && r.statusCode < 300;
    } catch (_) {
      return false;
    }
  }

  /// Fetch and clear the pending remote commands for this phone (report key auth). The PC pops them, so each
  /// command runs once. Returns a list of {cmd, arg}; empty on any failure.
  Future<List<Map<String, dynamic>>> fetchCommands() async {
    final base = settings.serverUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return const [];
    final uri = Uri.parse('$base/api/phone-cmd?dev=${Uri.encodeQueryComponent(settings.deviceId.trim())}');
    try {
      final r = await _c
          .get(uri, headers: {'X-ND-Report': settings.reportKey.trim()}).timeout(const Duration(seconds: 15));
      if (r.statusCode != 200) return const [];
      final j = jsonDecode(utf8.decode(r.bodyBytes));
      final list = (j is Map ? j['commands'] : j) as List?;
      if (list == null) return const [];
      return [for (final c in list) Map<String, dynamic>.from(c as Map)];
    } catch (_) {
      return const [];
    }
  }

  /// Fetch this phone's parental/screen-time policy from the PC. Returns null on any failure (keep the last
  /// policy running - a dropped connection must not quietly lift a child's controls).
  Future<Policy?> fetchPolicy() async {
    final base = settings.serverUrl.trim().replaceAll(RegExp(r'/+$'), '');
    if (base.isEmpty) return null;
    final uri = Uri.parse('$base/api/phone-policy?dev=${Uri.encodeQueryComponent(settings.deviceId.trim())}');
    try {
      final r = await _c
          .get(uri, headers: {'X-ND-Report': settings.reportKey.trim()}).timeout(const Duration(seconds: 15));
      if (r.statusCode != 200) return null;
      final j = jsonDecode(utf8.decode(r.bodyBytes));
      if (j is! Map) return null;
      return Policy.fromJson(Map<String, dynamic>.from(j));
    } catch (_) {
      return null;
    }
  }
}

/// Keeps the outbox on disk so nothing is lost when the phone or the app restarts.
class OutboxStore {
  static const _k = 'outbox';
  final Outbox box = Outbox();

  Future<void> load() async {
    final p = await SharedPreferences.getInstance();
    box.decode(p.getString(_k) ?? '[]');
  }

  Future<void> save() async {
    final p = await SharedPreferences.getInstance();
    await p.setString(_k, box.encode());
  }
}

/// The agent itself: watch where the phone is, decide what is worth sending, send it, keep the rest.
class Agent {
  Agent(this.settings, {Sender? sender}) : sender = sender ?? Sender(settings);
  final AgentSettings settings;
  final Sender sender;
  final OutboxStore store = OutboxStore();
  final _battery = Battery();
  StreamSubscription<Position>? _sub;
  Timer? _usageTimer;
  Timer? _guardTimer;
  Timer? _policyTimer;
  Timer? _shotTimer;
  Timer? _cmdTimer;
  DateTime _lastShot = DateTime.fromMillisecondsSinceEpoch(0);
  String _lastFg = '';
  Policy _policy = const Policy();
  bool _safeDnsOn = false;
  bool get needsScreenConsent => _policy.enabled && _policy.screenshots && !_captureOn;
  bool _captureOn = false;
  bool get needsAdmin => _policy.enabled && _policy.lockUninstall && !_adminOn;
  bool _adminOn = false;
  bool _batteryExempt = true;
  bool get needsBattery => !_batteryExempt; // on-phone UI prompts once to exempt from battery optimisation
  final List<List<String>> _events = []; // [isoTime, kind, detail] - app opens, blocks, arrive/leave
  Map<String, int> _usedTodaySec = {}; // package -> seconds today (refreshed each minute)
  int _totalTodaySec = 0;
  Fix? _last;
  final List<Fix> _today = [];
  void Function(String)? onStatus;

  Policy get policy => _policy;

  Future<bool> hasPermission() async {
    var p = await Geolocator.checkPermission();
    if (p == LocationPermission.denied) p = await Geolocator.requestPermission();
    return p == LocationPermission.always || p == LocationPermission.whileInUse;
  }

  Future<void> start() async {
    if (_sub != null) return;
    await store.load();
    if (!await hasPermission()) {
      onStatus?.call('Location permission is needed - choose "Allow all the time".');
      return;
    }
    settings.running = true;
    await settings.save();
    // distanceFilter does the first, cheapest filter in the OS itself; worthSending() does the rest.
    final opts = AndroidSettings(
      accuracy: LocationAccuracy.medium,
      distanceFilter: 100,
      intervalDuration: const Duration(minutes: 2),
      foregroundNotificationConfig: const ForegroundNotificationConfig(
        notificationTitle: 'Network Doctor Agent',
        notificationText: 'Reporting this company phone to the office',
        enableWakeLock: true,
      ),
    );
    _sub = Geolocator.getPositionStream(locationSettings: opts).listen(_onPosition);
    // app usage + call/SMS metadata are collected on a slow timer (not per-GPS-fix): once at start, then hourly.
    _usageTimer?.cancel();
    _usageTimer = Timer.periodic(const Duration(hours: 1), (_) => collectUsage());
    // parental controls: refresh the policy + today's usage each minute, enforce every ~2s
    _policyTimer?.cancel();
    _policyTimer = Timer.periodic(const Duration(minutes: 1), (_) => refreshPolicy());
    _guardTimer?.cancel();
    _guardTimer = Timer.periodic(const Duration(seconds: 2), (_) => enforce());
    _shotTimer?.cancel();
    _shotTimer = Timer.periodic(const Duration(minutes: 1), (_) => maybeShoot());
    // remote actions: pick up pending commands from the admin app every ~15s
    _cmdTimer?.cancel();
    _cmdTimer = Timer.periodic(const Duration(seconds: 15), (_) => pollCommands());
    onStatus?.call('Running.');
    await _report();
    await collectUsage();
    await refreshPolicy();
  }

  Future<void> stop() async {
    await _sub?.cancel();
    _sub = null;
    _usageTimer?.cancel();
    _usageTimer = null;
    _guardTimer?.cancel();
    _guardTimer = null;
    _policyTimer?.cancel();
    _policyTimer = null;
    _shotTimer?.cancel();
    _shotTimer = null;
    _cmdTimer?.cancel();
    _cmdTimer = null;
    settings.running = false;
    await settings.save();
    onStatus?.call('Stopped.');
  }

  /// Pull the latest policy from the PC, refresh today's per-app usage, and switch the safe-content DNS filter
  /// to match. The decision of WHAT to block stays in parental.decide(); this only keeps the inputs current.
  Future<void> refreshPolicy() async {
    final p = await sender.fetchPolicy();
    if (p != null) _policy = p;
    try {
      final apps = await PhoneData.appUsage(hours: 24);
      final used = <String, int>{};
      var total = 0;
      for (final a in apps) {
        used[a.package] = a.seconds;
        total += a.seconds;
      }
      _usedTodaySec = used;
      _totalTodaySec = total;
    } catch (_) {}
    // safe-content DNS follows the policy
    if (_policy.enabled && _policy.safeContent && !_safeDnsOn) {
      _safeDnsOn = await PhoneData.safeDnsOn();
    } else if ((!_policy.enabled || !_policy.safeContent) && _safeDnsOn) {
      await PhoneData.safeDnsOff();
      _safeDnsOn = false;
    }
    // uninstall lock: note whether device admin is on (the on-phone UI prompts when it is needed)
    _adminOn = await PhoneData.adminActive();
    // reliability: note whether we are exempt from battery optimisation (prompt once if not)
    _batteryExempt = await PhoneData.ignoringBattery();
    // screen check: stop the capture session if the policy no longer wants it
    _captureOn = await PhoneData.captureOn();
    if (_captureOn && !(_policy.enabled && _policy.screenshots)) {
      await PhoneData.stopCapture();
      _captureOn = false;
    }
  }

  /// Run any remote actions the admin app queued. Fire-and-forget: results flow back through the normal
  /// reports (a fresh fix via _report, a screenshot via sendShot), so there is no separate ack.
  Future<void> pollCommands() async {
    final cmds = await sender.fetchCommands();
    for (final c in cmds) {
      final cmd = (c['cmd'] ?? '').toString();
      final arg = (c['arg'] ?? '').toString();
      try {
        switch (cmd) {
          case 'shoot':
            if (await PhoneData.captureOn()) await _shootNow();
            break;
          case 'locate':
            final f = await currentFix();
            if (f != null) {
              _last = f;
              _today.add(f);
              await _report();
            }
            break;
          case 'lock':
            await PhoneData.deviceLock();
            break;
          case 'ring':
            await PhoneData.ring();
            break;
          case 'stopring':
            await PhoneData.stopRing();
            break;
          case 'message':
            if (arg.isNotEmpty) await PhoneData.showMessage(arg);
            break;
          case 'safedns_on':
            _safeDnsOn = await PhoneData.safeDnsOn();
            break;
          case 'safedns_off':
            await PhoneData.safeDnsOff();
            _safeDnsOn = false;
            break;
        }
      } catch (_) {}
    }
  }

  void _logEvent(String kind, String detail) {
    _events.add([DateTime.now().toIso8601String(), kind, detail]);
    if (_events.length > 500) _events.removeRange(0, _events.length - 500);
  }

  /// Called by the on-phone "Enable screen check" button: asks for the one-time consent.
  Future<void> enableScreenCheck() => PhoneData.captureConsent();

  /// Called by the on-phone "Keep running" button: asks to be exempt from battery optimisation.
  Future<void> enableBatterySaverExempt() => PhoneData.requestIgnoreBattery();

  /// Called by the on-phone "Lock the app" button: asks for the one-time device-admin approval.
  Future<void> enableUninstallLock() => PhoneData.requestAdmin();

  /// One screen check, if the policy asks for it and the one-time consent is in place. The agent never forces
  /// the consent dialog (only the on-phone "Enable screen check" button does); here it just captures and
  /// uploads when a session is already live, no more often than the policy's interval.
  Future<void> maybeShoot() async {
    if (!(_policy.enabled && _policy.screenshots)) return;
    _captureOn = await PhoneData.captureOn();
    if (!_captureOn) return; // waiting for the one-time on-phone approval
    if (!await PhoneData.inUse()) return; // idle/locked phone - skip, a lock-screen shot is useless
    final every = _policy.shotEveryMin < 1 ? 1 : _policy.shotEveryMin;
    if (DateTime.now().difference(_lastShot).inMinutes < every) return;
    await _shootNow();
  }

  /// Capture one screen, upload it, delete the local copy. Shared by the every-minute cadence and the
  /// capture-on-app-open trigger; updates _lastShot so the two do not double up.
  Future<void> _shootNow() async {
    try {
      final path = await PhoneData.captureScreenshot();
      if (path == null) return;
      final bytes = await File(path).readAsBytes();
      if (bytes.isEmpty) return;
      if (await sender.sendShot(bytes)) {
        _lastShot = DateTime.now();
        try {
          await File(path).delete(); // nothing is kept on the phone
        } catch (_) {}
      }
    } catch (_) {}
  }

  /// Every couple of seconds: if the app in front should be blocked, show the block screen. Cheap - one
  /// usage-event read; the heavy per-app totals are refreshed once a minute by refreshPolicy().
  Future<void> enforce() async {
    if (!_policy.enabled) return;
    try {
      final pkg = await PhoneData.foregroundApp();
      if (pkg.isEmpty || pkg == 'com.pacheriya.nd_agent') return;
      // Screen check on an app switch: grab a shot whenever the foreground app changes (debounced to 8s so a
      // flurry of switches does not spam). The every-minute cadence is handled by maybeShoot().
      if (pkg != _lastFg) {
        _lastFg = pkg;
        _logEvent('open', pkg); // app-open history for the activity log
        if (_policy.screenshots && _captureOn &&
            DateTime.now().difference(_lastShot).inSeconds >= 8) {
          await _shootNow();
        }
      }
      final d = decide(_policy, pkg,
          hour: DateTime.now().hour,
          usedTodaySec: _usedTodaySec[pkg] ?? 0,
          totalTodaySec: _totalTodaySec);
      if (d.blocked) {
        _logEvent('blocked', pkg);
        await PhoneData.blockNow(d.reason);
      }
    } catch (_) {}
  }

  /// Build usage-<device>.json (app time + data) and conn-<device>.json (call + SMS METADATA - never content),
  /// then try to send. Safe to call any time; does nothing harmful when permissions are not granted (the lists
  /// just come back empty).
  Future<void> collectUsage() async {
    final dev = settings.deviceId;
    try {
      final apps = await PhoneData.appUsage(hours: 24);
      if (apps.isNotEmpty) {
        store.box.addLatest(Pending(
          reportFileName('usage', dev),
          jsonEncode(usageReport(deviceId: dev, apps: apps)),
        ));
      }
      final calls = await PhoneData.callLog();
      final sms = await PhoneData.smsLog();
      if (calls.isNotEmpty || sms.isNotEmpty) {
        store.box.addLatest(Pending(
          reportFileName('conn', dev),
          jsonEncode(callsReport(deviceId: dev, calls: calls, sms: sms)),
        ));
      }
    } catch (_) {
      // a reader failing must never stop location reporting
    }
    await flush();
  }

  Future<void> _onPosition(Position pos) async {
    final battery = await _safeBattery();
    final site = siteFor(settings.sites, pos.latitude, pos.longitude);
    // geolocator has had this both nullable and not across versions: take it either way
    final when = (pos.timestamp as DateTime?) ?? DateTime.now();
    final fix = Fix(when, pos.latitude, pos.longitude,
        accuracyM: pos.accuracy, battery: battery, site: site?.name ?? '');
    // geofence transitions: log when the phone leaves one saved place or arrives at another
    final was = _last?.site ?? '';
    final now = fix.site;
    if (now != was) {
      if (was.isNotEmpty) _logEvent('leave', was);
      if (now.isNotEmpty) _logEvent('arrive', now);
    }
    if (!worthSending(_last, fix)) return;
    _last = fix;
    _today.add(fix);
    await _report();
  }

  Future<int> _safeBattery() async {
    try {
      return await _battery.batteryLevel;
    } catch (_) {
      return -1;
    }
  }

  /// Build the current reports, then try to empty the outbox.
  Future<void> _report() async {
    final dev = settings.deviceId;
    store.box.addLatest(Pending(
      reportFileName('pc', dev),
      jsonEncode(deviceReport(
        deviceId: dev,
        agentVersion: agentVersion,
        owner: settings.owner,
        dept: settings.dept,
        battery: _last?.battery ?? -1,
        site: _last?.site ?? '',
        lastFix: _last,
        trail: _today,
      )),
    ));
    if (_today.isNotEmpty) {
      store.box.addLatest(Pending(
        reportFileName('activity', dev, ext: 'csv'),
        trailCsv(thinTrail(_today)),
        contentType: 'text/csv',
      ));
    }
    if (_events.isNotEmpty) {
      store.box.addLatest(Pending(
        reportFileName('events', dev, ext: 'csv'),
        eventsCsv(_events),
        contentType: 'text/csv',
      ));
    }
    await flush();
  }

  /// Send everything waiting. Anything that fails stays for the next try.
  Future<void> flush() async {
    await store.load();
    final left = <Pending>[];
    for (final p in List<Pending>.from(store.box.items)) {
      if (!await sender.send(p)) left.add(p);
    }
    store.box.items
      ..clear()
      ..addAll(left);
    await store.save();
    onStatus?.call(left.isEmpty
        ? 'All reports delivered.'
        : '${left.length} report(s) waiting for a connection.');
  }

  /// "Where is this phone right now" - used by the Check now button.
  Future<Fix?> currentFix() async {
    if (!await hasPermission()) return null;
    try {
      final pos = await Geolocator.getCurrentPosition(
          locationSettings: const LocationSettings(accuracy: LocationAccuracy.high));
      final site = siteFor(settings.sites, pos.latitude, pos.longitude);
      final when = (pos.timestamp as DateTime?) ?? DateTime.now();
      return Fix(when, pos.latitude, pos.longitude,
          accuracyM: pos.accuracy, battery: await _safeBattery(), site: site?.name ?? '');
    } catch (_) {
      return null;
    }
  }
}
