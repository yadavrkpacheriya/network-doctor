/// Settings, sending and the tracking loop. The decisions live in geo.dart / report.dart (and are tested);
/// this file is the plumbing that talks to the phone and to Network Doctor.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:battery_plus/battery_plus.dart';
import 'package:flutter/services.dart' show MethodChannel;
import 'package:geolocator/geolocator.dart';
import 'package:http/http.dart' as http;
import 'package:permission_handler/permission_handler.dart' as ph;
import 'package:shared_preferences/shared_preferences.dart';

import 'family.dart';
import 'geo.dart';
import 'parental.dart';
import 'phone_data.dart';
import 'report.dart';
import 'update.dart' as upd;

const agentVersion = '1.21.0';

// Zero-config: the agent ships pre-paired, so it only needs installing + location permission.
// The report key is injected at BUILD time from a CI secret (the repo is public, so it is never
// committed to source). The cloud URL is not secret. Both fall back if a define is not passed.
const String _bakedReportKey = String.fromEnvironment('ND_REPORT_KEY');
const String _bakedServerUrl =
    String.fromEnvironment('ND_CLOUD_URL', defaultValue: 'https://ndcloud.pacheriya.com');

// A stable-per-phone id so the admin app can tell devices apart, with nothing to type.
String _genDeviceId() {
  final t = DateTime.now().microsecondsSinceEpoch.toRadixString(36).toUpperCase();
  return 'Phone-${t.substring(t.length - 5)}';
}

/// What the phone was told once, at setup.
class AgentSettings {
  AgentSettings({this.serverUrl = '', this.lanUrl = '', this.reportKey = '', this.deviceId = '', this.owner = '',
      this.dept = '', this.sites = const [], this.running = false});
  String serverUrl; // https://nd.pacheriya.com - reachable from anywhere (over the internet / tunnel)
  String lanUrl; // optional office-LAN address, e.g. http://192.168.0.70:8787 - works with NO internet on Wi-Fi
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
    // Fill anything blank from the baked-in config so a fresh install is already paired.
    var server = (p.getString('server') ?? '').trim();
    if (server.isEmpty) server = _bakedServerUrl;
    var key = (p.getString('key') ?? '').trim();
    if (key.isEmpty) key = _bakedReportKey;
    var device = (p.getString('device') ?? '').trim();
    if (device.isEmpty) {
      device = _genDeviceId();
      await p.setString('device', device); // keep it stable across launches
    }
    return AgentSettings(
      serverUrl: server,
      lanUrl: p.getString('lan') ?? '',
      reportKey: key,
      deviceId: device,
      owner: p.getString('owner') ?? '',
      dept: p.getString('dept') ?? '',
      sites: sites,
      running: p.getBool('running') ?? false,
    );
  }

  Future<void> save() async {
    final p = await SharedPreferences.getInstance();
    await p.setString('server', serverUrl.trim());
    await p.setString('lan', lanUrl.trim());
    await p.setString('key', reportKey.trim());
    await p.setString('device', deviceId.trim());
    await p.setString('owner', owner.trim());
    await p.setString('dept', dept.trim());
    await p.setString('sites', jsonEncode([for (final s in sites) s.toJson()]));
    await p.setBool('running', running);
  }

  bool get paired =>
      (serverUrl.trim().isNotEmpty || lanUrl.trim().isNotEmpty) &&
      reportKey.trim().isNotEmpty &&
      deviceId.trim().isNotEmpty;
}

/// Sends a report file the way the Windows agent does: POST /api/agent?name=...&replace=1 with X-ND-Report.
class Sender {
  Sender(this.settings, {http.Client? client}) : _c = client ?? http.Client();
  final AgentSettings settings;
  final http.Client _c;
  bool online = false; // last attempt reached a PC (any endpoint) - drives the "working offline" status
  String _lastGood = ''; // the endpoint that worked last time; tried first so a slow link isn't re-probed
  // Diagnostics surfaced on the agent screen so a silent failure is finally visible (Rakesh, 22 Dec: phone
  // "still no data in admin app" - we could never see WHY because every send error was swallowed here).
  String lastDetail = '';
  DateTime? lastOkAt;
  static String _host(String u) { try { return Uri.parse(u).host; } catch (_) { return u; } }

  /// All the ways to reach the PC, best-first: the one that worked last time, then the internet/tunnel
  /// address, then the office-LAN address. The LAN address is what lets the phone keep reporting on the
  /// office Wi-Fi even when the internet is down.
  List<String> _bases() {
    final out = <String>[];
    void add(String u) {
      final b = u.trim().replaceAll(RegExp(r'/+$'), '');
      if (b.isNotEmpty && !out.contains(b)) out.add(b);
    }
    add(settings.serverUrl); // primary (cloud) ALWAYS tried first - don't let a stale _lastGood pin us to a fallback
    add(_lastGood);
    add(settings.lanUrl);
    return out;
  }

  /// POST to each endpoint until one accepts it. [slow] gives big uploads (screenshots) a longer timeout than
  /// the small, latency-sensitive reports, so a stuck screenshot never holds up a location update.
  Future<bool> _post(String path, Object body, String contentType, {bool slow = false}) async {
    final bases = _bases();
    if (bases.isEmpty) { lastDetail = 'not set up (no office address or key)'; online = false; return false; }
    final timeout = Duration(seconds: slow ? 45 : 12);
    String why = '';
    for (final base in bases) {
      try {
        final r = await _c
            .post(Uri.parse('$base$path'),
                headers: {'X-ND-Report': settings.reportKey.trim(), 'Content-Type': contentType}, body: body)
            .timeout(timeout);
        if (r.statusCode >= 200 && r.statusCode < 300) {
          _lastGood = base;
          online = true;
          lastOkAt = DateTime.now();
          lastDetail = 'sent to ${_host(base)}';
          return true;
        }
        why = '${_host(base)} replied ${r.statusCode}${r.statusCode == 403 ? " (wrong key)" : ""}';
      } catch (e) {
        // keep the reason instead of swallowing it, so the screen can show why nothing is arriving
        why = "can't reach ${_host(base)} (${e.runtimeType})";
      }
    }
    online = false;
    lastDetail = why.isEmpty ? 'send failed' : why;
    return false;
  }

  Future<String?> _get(String path) async {
    final bases = _bases();
    for (final base in bases) {
      try {
        final r = await _c
            .get(Uri.parse('$base$path'), headers: {'X-ND-Report': settings.reportKey.trim()})
            .timeout(const Duration(seconds: 12));
        if (r.statusCode == 200) {
          _lastGood = base;
          online = true;
          return utf8.decode(r.bodyBytes);
        }
      } catch (_) {}
    }
    online = false;
    return null;
  }

  Future<bool> send(Pending p) =>
      _post('/api/agent?name=${Uri.encodeQueryComponent(p.name)}&replace=1', utf8.encode(p.body), p.contentType);

  /// Report what happened when the agent ran a command, so the admin stops seeing "delivered" when the
  /// action actually failed silently (Rakesh, 23 Dec - 10 stop-rings shown as "sent" while the siren kept
  /// playing was exactly this blind-spot).
  Future<void> reportCommandResult(String dev, String cmd, String result, String reason) async {
    // Same safe-id normalization as all other routes - admin writes cmd_results against the safe id
    // in /api/state join, so result-posts under the raw id would never surface in the admin's chip row.
    final body = jsonEncode({'dev': safeDeviceId(dev.trim()), 'cmd': cmd, 'result': result, 'reason': reason});
    try { await _post('/api/phone-cmd-result', utf8.encode(body), 'application/json'); } catch (_) {}
  }

  /// Upload one screenshot (raw JPEG). Marked slow so it never starves the small location reports.
  Future<bool> sendShot(List<int> jpeg) =>
      _post('/api/phone-shot?dev=${Uri.encodeQueryComponent(safeDeviceId(settings.deviceId.trim()))}', jpeg, 'image/jpeg',
          slow: true);

  /// Fetch and clear the pending remote commands for this phone. The PC pops them, so each runs once.
  Future<List<Map<String, dynamic>>> fetchCommands() async {
    final body = await _get('/api/phone-cmd?dev=${Uri.encodeQueryComponent(safeDeviceId(settings.deviceId.trim()))}');
    if (body == null) return const [];
    try {
      final j = jsonDecode(body);
      final list = (j is Map ? j['commands'] : j) as List?;
      if (list == null) return const [];
      return [for (final c in list) Map<String, dynamic>.from(c as Map)];
    } catch (_) {
      return const [];
    }
  }

  /// Fetch this phone's parental/screen-time policy. Returns null on any failure (keep the last policy running -
  /// a dropped connection must not quietly lift a child's controls; they keep working fully offline).
  Future<Policy?> fetchPolicy() async {
    // Rakesh, 24 Dec: 'parental controls are not updating ... got reset automatically'. Root cause: admin
    // saves policy keyed by the SAFE device id (what /api/state returns), but this agent was fetching by
    // the RAW settings.deviceId - so a phone whose raw id had a space or apostrophe never matched the
    // row the admin wrote, got {} back, and _serverPolicy stayed empty. The phone then kept falling back
    // to _localPolicy (the old values), and the admin's refresh showed the old values - looking like a
    // 'reset'. Normalizing here matches both sides to safeDeviceId().
    final body = await _get('/api/phone-policy?dev=${Uri.encodeQueryComponent(safeDeviceId(settings.deviceId.trim()))}');
    if (body == null) return null;
    try {
      final j = jsonDecode(body);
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
  Timer? _installedAppsTimer;      // 1.21.0 family-controls installed-apps watcher
  Timer? _guardTimer;
  Timer? _policyTimer;
  Timer? _shotTimer;
  Timer? _cmdTimer;
  Timer? _beatTimer;
  bool _started = false; // guards double-start independently of _sub (the position stream only runs with permission)
  DateTime _lastShot = DateTime.fromMillisecondsSinceEpoch(0);
  String _lastFg = '';
  Policy _policy = const Policy();
  Policy? _serverPolicy; // last policy pushed from the office PC (null on a home phone that never connects)
  Policy _localPolicy = const Policy(); // controls set ON THIS PHONE - used when there is no office PC at all
  String _parentPin = ''; // protects the on-phone controls + stopping the agent (home/child phone)
  final Set<String> _knownNumbers = {}; // numbers seen before - a new one that starts contacting is flagged
  bool _numbersSeeded = false; // skip flagging on the very first sync (everything looks "new" then)
  bool _safeDnsOn = false;
  bool get needsScreenConsent => _policy.enabled && _policy.screenshots && !_captureOn;
  bool _captureOn = false;
  bool get needsAdmin => _policy.enabled && _policy.lockUninstall && !_adminOn;
  bool _adminOn = false;
  bool _batteryExempt = true;
  // Rakesh, 24 Dec eve: live-tracking state. Null = off; set by the 'livetrack' cmd.
  DateTime? _liveTrackUntil;
  Timer? _liveTick;
  bool get needsBattery => !_batteryExempt; // on-phone UI prompts once to exempt from battery optimisation
  final List<List<String>> _events = []; // [isoTime, kind, detail] - app opens, blocks, arrive/leave
  Map<String, int> _usedTodaySec = {}; // package -> seconds today (refreshed each minute)
  int _totalTodaySec = 0;
  Fix? _last;
  final List<Fix> _today = [];
  bool _trailLoaded = false;
  void Function(String)? onStatus;

  /// Persist _today to SharedPreferences so the admin's trail survives agent restart (Realme kills us often -
  /// without this the "location history" line on the map was really "since last 30 min" and looked empty).
  /// Keeps at most 500 points, drops anything older than 24h. Tiny enough to re-encode on every new fix.
  Future<void> _loadTrail() async {
    if (_trailLoaded) return;
    _trailLoaded = true;
    try {
      final p = await SharedPreferences.getInstance();
      final raw = p.getString('today_trail');
      if (raw == null || raw.isEmpty) return;
      final cutoff = DateTime.now().toUtc().subtract(const Duration(hours: 24));
      for (final item in (jsonDecode(raw) as List)) {
        final m = item as Map<String, dynamic>;
        final at = DateTime.tryParse('${m['at']}')?.toUtc();
        if (at == null || at.isBefore(cutoff)) continue;
        _today.add(Fix(at, (m['lat'] as num).toDouble(), (m['lon'] as num).toDouble(),
            accuracyM: (m['acc'] as num?)?.toDouble() ?? 0.0,
            battery: (m['bat'] as num?)?.toInt() ?? -1,
            site: '${m['site'] ?? ''}'));
      }
    } catch (_) {}
  }
  Future<void> _saveTrail() async {
    try {
      final p = await SharedPreferences.getInstance();
      final cutoff = DateTime.now().toUtc().subtract(const Duration(hours: 24));
      final keep = _today.where((f) => f.at.toUtc().isAfter(cutoff)).toList();
      if (keep.length > 500) keep.removeRange(0, keep.length - 500);
      final body = jsonEncode([
        for (final f in keep)
          {'lat': f.lat, 'lon': f.lon, 'at': f.at.toUtc().toIso8601String(),
           'acc': f.accuracyM, 'bat': f.battery, 'site': f.site}
      ]);
      await p.setString('today_trail', body);
    } catch (_) {}
  }

  Policy get policy => _policy;

  Future<bool> hasPermission() async {
    var p = await Geolocator.checkPermission();
    if (p == LocationPermission.denied) p = await Geolocator.requestPermission();
    return p == LocationPermission.always || p == LocationPermission.whileInUse;
  }

  // --- on-phone controls that work with NO office network (home / child phone) ---
  Policy get localPolicy => _localPolicy;
  bool get hasPin => _parentPin.isNotEmpty;
  bool checkPin(String pin) => _parentPin.isNotEmpty && pin == _parentPin;

  Future<void> loadLocal() async {
    final p = await SharedPreferences.getInstance();
    _parentPin = p.getString('parent_pin') ?? '';
    _numbersSeeded = p.getBool('numbers_seeded') ?? false;
    _knownNumbers
      ..clear()
      ..addAll(p.getStringList('known_numbers') ?? const []);
    try {
      final s = p.getString('local_policy');
      if (s != null && s.isNotEmpty) _localPolicy = Policy.fromJson(jsonDecode(s) as Map<String, dynamic>);
    } catch (_) {}
  }

  static String _normNum(String n) => n.replaceAll(RegExp(r'[\s\-()]+'), '');

  /// Flag calls/texts from a number this phone has never been in touch with before - the usual shape of a fraud
  /// or grooming first contact. Metadata only (the number and how many times), never message content. The first
  /// sync just seeds the known set so the history does not all look "new".
  Future<void> _flagUnknownContacts(List<String> numbers) async {
    final fresh = <String, int>{};
    for (final raw in numbers) {
      final n = _normNum(raw);
      if (n.isEmpty) continue;
      if (!_knownNumbers.contains(n)) fresh[n] = (fresh[n] ?? 0) + 1;
    }
    if (fresh.isNotEmpty) {
      _knownNumbers.addAll(fresh.keys);
      if (_knownNumbers.length > 3000) {
        final trimmed = _knownNumbers.toList().sublist(_knownNumbers.length - 3000);
        _knownNumbers
          ..clear()
          ..addAll(trimmed);
      }
      final p = await SharedPreferences.getInstance();
      await p.setStringList('known_numbers', _knownNumbers.toList());
      if (_numbersSeeded) {
        fresh.forEach((num, count) => _logEvent('unknown', '$num ($count new contact${count == 1 ? '' : 's'})'));
      } else {
        _numbersSeeded = true;
        await p.setBool('numbers_seeded', true);
      }
    }
  }

  Future<void> setParentPin(String pin) async {
    _parentPin = pin.trim();
    final p = await SharedPreferences.getInstance();
    await p.setString('parent_pin', _parentPin);
  }

  /// Save controls set on the phone itself. Takes effect immediately, even with no internet and no office PC.
  Future<void> setLocalPolicy(Policy pol) async {
    _localPolicy = pol;
    final p = await SharedPreferences.getInstance();
    await p.setString('local_policy', jsonEncode(pol.toJson()));
    if (_serverPolicy == null) {
      _policy = pol; // no office PC in the picture - the on-phone policy is the live one
      await _applyPolicySideEffects();
    }
  }

  Future<void> start() async {
    if (_started) return;
    _started = true;
    await store.load();
    await loadLocal();
    _policy = _serverPolicy ?? _localPolicy; // enforce from the phone's own controls until/unless the PC pushes one
    settings.running = true;
    await settings.save();
    // Start location tracking ONLY if permission is granted - but NEVER bail out when it isn't. Before, a phone
    // without location permission returned here and sent nothing at all, so it never appeared in the admin app and
    // the failure was invisible (Rakesh, 22 Dec). Now the agent always reports (online, battery, usage) and keeps
    // retrying + prompting; location simply fills in once permission is allowed.
    if (await hasPermission()) {
      // distanceFilter does the first, cheapest filter in the OS itself; worthSending() does the rest.
      // accuracy: HIGH (GPS, not cell-tower fallback). Medium was returning fixes ~10 km off real location
      // on the home phone (Thali vs actual) because it accepted network-provider fixes. High forces GPS;
      // if GPS has no fix yet, the stream simply waits rather than sending junk cell-tower coordinates.
      final opts = AndroidSettings(
        accuracy: LocationAccuracy.high,
        distanceFilter: 100,
        intervalDuration: const Duration(minutes: 2),
        foregroundNotificationConfig: const ForegroundNotificationConfig(
          notificationTitle: 'Network Doctor Agent',
          notificationText: 'Reporting this company phone to the office',
          enableWakeLock: true,
        ),
      );
      _sub = Geolocator.getPositionStream(locationSettings: opts).listen(_onPosition);
    } else {
      onStatus?.call('Reporting, but location is OFF - open the app and choose "Allow all the time" to track location.');
    }
    // app usage + call/SMS metadata are collected on a slow timer (not per-GPS-fix): once at start, then hourly.
    _usageTimer?.cancel();
    // Rakesh, 25 Dec 00:38: was hourly; now every 15 min so app usage, calls and SMS history
    // appear in the admin within minutes instead of up to an hour after granting permissions.
    _usageTimer = Timer.periodic(const Duration(minutes: 15), (_) => collectUsage());
    // parental controls: refresh the policy + today's usage each minute, enforce every ~2s
    _policyTimer?.cancel();
    _policyTimer = Timer.periodic(const Duration(minutes: 1), (_) => refreshPolicy());
    _guardTimer?.cancel();
    _guardTimer = Timer.periodic(const Duration(seconds: 2), (_) => enforce());
    _shotTimer?.cancel();
    _shotTimer = Timer.periodic(const Duration(minutes: 1), (_) => maybeShoot());
    // remote actions: pick up pending commands from the admin app every ~15s
    _cmdTimer?.cancel();
    // Poll every 3s for commands (was 15s). Doesn't fix the real "agent killed by OEM" latency, but when
    // the agent IS alive, commands land within ~3 seconds instead of ~15.
    _cmdTimer = Timer.periodic(const Duration(seconds: 3), (_) => pollCommands());
    // 1.21.0 (Rakesh, 31 Dec 04:06 "Build it now"): family-controls installed-apps watcher.
    // Runs on the hourly tick; the shouldReportInstalledApps gate fires at most once every 23 h
    // so we stay cheap, and the admin's own diff reports the "new install" alert.
    _installedAppsTimer?.cancel();
    _installedAppsTimer = Timer.periodic(const Duration(hours: 1),
        (_) => maybeReportInstalledApps());
    // First tick ~60 s after launch so the device_id is settled and we don't race the registration.
    Future.delayed(const Duration(seconds: 60), () => maybeReportInstalledApps());
    // Wake trigger: native BroadcastReceiver pings us on screen-on / user-unlock / network-reconnect, so
    // commands land within ~1 second of the phone waking instead of waiting for the next 3s timer tick.
    // Rakesh, 24 Dec evening: phone still on 1.14.25 even after wake-alarm shipped.
    // Root cause: autoUpdate() only runs at startup + at the daily 15:00 window, and a
    // doze-sleeping agent may never hit that window. Piggyback on every wake tick (15 min)
    // so the alarm's first job is to check for a newer APK. Cheap: the _due() gate still
    // caps it at once per day, so this is one extra no-op boolean check 95 ticks out of 96.
    PhoneData.onWake(() {
      pollCommands();
      heartbeat();
      // Rakesh, 24 Dec eve: 'parental controls still not updating'. Added refreshPolicy to every
      // wake tick so a new policy the admin just saved reaches the phone within 15 min of the
      // next alarm fire (not just at the fetchPolicy heartbeat which only ran every few min).
      unawaited(refreshPolicy());
      // Rakesh, 25 Dec 00:38: 'usage record and phone and message history are not available'.
      // Root cause: collectUsage() was on a 1-hour Timer, so after granting permissions the app
      // sat silent for up to 60 min before pulling app usage / call log / SMS. Now runs on every
      // wake tick (15 min), so history reaches admin within minutes of the first wake after perms.
      unawaited(collectUsage());
      unawaited(upd.autoUpdate(agentVersion));
    });
    // heartbeat: every ~45s resend the latest location (fresh "last seen") and drain the outbox. This is what
    // makes location sharing reliable on a slow or on-and-off link - the newest fix keeps retrying on its own,
    // and a backlog empties the moment any endpoint (internet OR office LAN) comes back.
    _beatTimer?.cancel();
    // Rakesh, 25 Dec 09:46: 'sync live'. Was every 20 s; now every 10 s so the admin pin and
    // chips stay within 10 s of truth. Cheap - heartbeat is a tiny JSON POST.
    _beatTimer = Timer.periodic(const Duration(seconds: 10), (_) => heartbeat());
    // Device Owner path: the one way to make every future update, permission and lockdown truly zero-touch.
    // When enrolled, auto-grant all runtime permissions and hard-block uninstall right now, so nothing is ever
    // asked from the phone's user again (Rakesh, 23 Dec - "don't want to repeat installation series").
    if (await PhoneData.isDeviceOwner()) {
      unawaited(PhoneData.autoGrantAllPermissions());
      unawaited(PhoneData.blockUninstall());
    }
    unawaited(upd.autoUpdate(agentVersion)); // self-update like the PC agent (checks once/day, verifies, installs)
    // Restore yesterday's trail BEFORE the first report, so the admin map shows continuous history even
    // when the agent was just restarted by an OEM power kill.
    await _loadTrail();
    onStatus?.call('Running.');
    await _report();
    await collectUsage();
    await refreshPolicy();
  }

  Future<void> stop() async {
    _started = false;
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
    _beatTimer?.cancel();
    _beatTimer = null;
    _installedAppsTimer?.cancel();
    _installedAppsTimer = null;
    settings.running = false;
    await settings.save();
    onStatus?.call('Stopped.');
  }

  /// Pull the latest policy from the PC, refresh today's per-app usage, and switch the safe-content DNS filter
  /// to match. The decision of WHAT to block stays in parental.decide(); this only keeps the inputs current.
  Future<void> refreshPolicy() async {
    final p = await sender.fetchPolicy();
    if (p != null) _serverPolicy = p; // the office PC is managing this phone
    // Effective policy: the office PC wins when it is managing this phone; otherwise the phone's own on-device
    // controls apply. A home phone that never reaches a PC runs entirely on _localPolicy - fully offline.
    _policy = _serverPolicy ?? _localPolicy;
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
    await _applyPolicySideEffects();
  }

  /// Turn the current policy into device state that must hold even with no network: safe-content DNS on/off,
  /// and stopping the screen-capture session if screenshots were switched off. All of this runs locally.
  Future<void> _applyPolicySideEffects() async {
    // MONITOR-ONLY (Rakesh, 21 Dec): the safe-content VPN is never started - it was breaking YouTube, Play
    // Store and UPI apps. Always make sure any previously-started one is torn down so all apps work normally.
    if (_safeDnsOn) {
      await PhoneData.safeDnsOff();
      _safeDnsOn = false;
    }
    try {
      await PhoneData.safeDnsOff(); // belt-and-braces: stop the VPN even if a stale one is running
    } catch (_) {}
    _adminOn = await PhoneData.adminActive();
    _batteryExempt = await PhoneData.ignoringBattery();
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
      // Capture the real outcome of each command so the admin stops seeing "delivered" when the action
      // silently did nothing (e.g. Lock without Device Admin granted = a false "sent" to the admin).
      String result = 'ok'; String reason = '';
      try {
        switch (cmd) {
          case 'shoot':
            if (await PhoneData.captureOn()) {
              await _shootNow();
            } else {
              // 1.20.0: differentiate "never granted" from "granted earlier, but OS killed the
              // service and token is gone" - the second one needs a re-grant from the phone,
              // NOT an auto-prompt that pops up while the kid is using the phone.
              result = 'failed';
              final sp = await SharedPreferences.getInstance();
              final everGranted = (sp.getInt('last_capture_prompt_ms') ?? 0) > 0;
              reason = everGranted
                  ? 'Screen check session was dropped by the phone OS. Open the agent on the phone '
                    'and tap "Enable screen check" to re-grant (one-time), then shoot again.'
                  : 'Screen check not enabled on this phone (grant it from Controls → Screen check).';
            }
            break;
          case 'locate':
            final f = await currentFix();
            if (f != null) { _last = f; _today.add(f); unawaited(_saveTrail()); await _report(); }
            else { result = 'failed'; reason = 'No location fix - is location set to "Allow all the time"?'; }
            break;
          case 'lock':
            final ok = await PhoneData.deviceLock();
            if (!ok) { result = 'failed'; reason = 'Device Admin not granted. Open the agent → Permissions → Allow uninstall lock.'; }
            break;
          case 'ring':
          case 'siren':
            await PhoneData.ring();
            break;
          case 'stopring':
            await PhoneData.stopRing();
            break;
          case 'wipe':
            final ok = await PhoneData.deviceWipe();
            if (!ok) { result = 'failed'; reason = 'Device Admin not granted - cannot wipe without it.'; }
            break;
          case 'message':
            if (arg.isEmpty) { result = 'noop'; reason = 'Empty message text.'; }
            else await PhoneData.showMessage(arg);
            break;
          case 'safedns_on':
          case 'safedns_off':
            await PhoneData.safeDnsOff();
            _safeDnsOn = false;
            result = 'noop'; reason = 'Content filtering is disabled in this build (monitor-only).';
            break;
          // Rakesh, 24 Dec evening (Phone details advance): admin can now force a self-update push
          // from the Phones tab instead of waiting for the daily / hourly cadence. Useful when the
          // admin sees '→ 1.14.28' badge and wants to speed it up.
          case 'update':
            final v = await upd.manualUpdate(agentVersion);
            if (v == 'none') { result = 'noop'; reason = 'Already on the newest version ($agentVersion).'; }
            else if (v == 'fail') { result = 'failed'; reason = 'Could not reach GitHub to fetch the latest APK.'; }
            else reason = 'Installing agent $v.';
            break;
          // Force an immediate fresh location + full-report push. The admin 'Refresh' button taps this
          // when the card is 2 h old and Rakesh wants to know RIGHT NOW whether the phone is online.
          case 'refresh':
            final f = await currentFix();
            if (f != null) { _last = f; _today.add(f); unawaited(_saveTrail()); }
            await _report();
            break;
          // Rakesh, 24 Dec evening: 'phone history / WhatsApp / SMS usage still not available'.
          // Root cause: Usage Access + SMS perms not granted on the phone, so appUsage() and
          // callLog() return empty. The admin 'Grant permissions' button pushes this cmd; phone
          // shows an on-screen message and opens the Usage Access settings list where the user
          // just toggles Network Doctor Agent on. All in one tap from admin's end.
          case 'permissions':
            try { await PhoneData.showMessage('Admin asked to grant missing permissions. '
                'Please tap "Network Doctor Agent" in the list that opens, then switch it ON.'); } catch (_) {}
            try { await const MethodChannel('nd.agent').invokeMethod('openUsageAccess'); } catch (_) {}
            // After grant, immediately pull app usage + calls + SMS so the admin sees history
            // right away instead of after the next 15-min wake tick.
            unawaited(() async {
              await Future.delayed(const Duration(seconds: 20));   // give user time to tap Allow
              try { await collectUsage(); } catch (_) {}
              unawaited(_report());
            }());
            break;
          // Rakesh, 25 Dec 00:24: 'No screen check yet' still showing after toggling Screen check
          // ON. Android's MediaProjection consent prompt only shows if the agent explicitly asks
          // for it - toggling the policy flag just enables it. This cmd pokes the prompt NOW so
          // the user just taps Allow once, and screenshots start on the next shoot tick.
          //
          // 1.20.0 (Rakesh, 29 Dec 11:50 "screen capture is not properly working its asking
          // permission before every screen capture which is making app works worse and my kids
          // cancel the request every time"). Hard cooldown on the consent prompt: never show
          // Android's "Start recording?" dialog more than once every 6 hours per device. On
          // aggressive OEMs (Realme/Oppo) and even Pixel, the OS kills ScreenCaptureService
          // between shots and MediaProjection tokens are one-time-use on Android 14+, so each
          // admin "shoot" request was bouncing back and re-prompting the kid. Now, if the
          // cooldown is in effect, we skip the prompt and report "consent cooldown" to the admin.
          // The admin then sees "re-grant needed" with a separate explicit button.
          case 'enable_screenshots':
            final sp = await SharedPreferences.getInstance();
            final last = sp.getInt('last_capture_prompt_ms') ?? 0;
            final now = DateTime.now().millisecondsSinceEpoch;
            const cooldownMs = 6 * 60 * 60 * 1000;    // 6 hours
            if (now - last < cooldownMs) {
              result = 'failed';
              reason = 'Consent prompt is on cooldown - last shown ${((now - last) / 60000).round()} min ago. '
                  'Open the agent on the phone and tap "Enable screen check" to re-grant.';
            } else {
              await sp.setInt('last_capture_prompt_ms', now);
              try { await PhoneData.showMessage('Tap ALLOW on the next prompt to enable screen check. '
                  'This is a one-time Android permission.'); } catch (_) {}
              try { await PhoneData.captureConsent(); } catch (_) {}
            }
            unawaited(_report());
            break;
          // Force an immediate fresh pull of app usage + call log + policy so the admin sees
          // current state right now instead of waiting for the next periodic sync (every 2 min).
          case 'sync':
            try { await refreshPolicy(); } catch (_) {}
            // Also pull usage / calls / SMS NOW instead of waiting for the next 15-min tick.
            try { await collectUsage(); } catch (_) {}
            await _report();
            break;
          // Rakesh, 24 Dec eve: 'there is a gap between location shown and live location' - admin
          // showed 6h ago vs Google live-share's 4 min ago. 1.17.0 (Rakesh, 29 Dec 09:18 "live
          // location and current location is not matching need better precision location"):
          // tightened to 15 s so the pin on admin moves in near-real-time (Google live-share has
          // ~15 s latency too), and currentFix now requests LocationAccuracy.best + verifies
          // accuracy < 100 m, so the "Thali instead of Ramsar" ghost pin is retired.
          // Auto-stops after 15 min to protect battery - press again to extend.
          case 'livetrack':
            _liveTrackUntil = DateTime.now().add(const Duration(minutes: 15));
            _liveTick ??= Timer.periodic(const Duration(seconds: 15), (t) async {
              if (DateTime.now().isAfter(_liveTrackUntil ?? DateTime.now())) {
                t.cancel(); _liveTick = null; _liveTrackUntil = null; return;
              }
              try {
                final f = await currentFix();
                if (f != null) { _last = f; _today.add(f); unawaited(_saveTrail()); }
                await _report();
              } catch (_) {}
            });
            reason = 'Live tracking: fresh fix every 15s for 15 min (GPS best accuracy).';
            break;
          default:
            result = 'unknown'; reason = 'Agent $agentVersion does not know cmd "$cmd" - app probably sent a newer command.';
        }
      } catch (e) {
        result = 'error'; reason = '$e';
      }
      unawaited(sender.reportCommandResult(settings.deviceId, cmd, result, reason));
    }
  }

  /// Re-send the latest location with a fresh timestamp and drain the outbox. Cheap (one tiny report) and it
  /// runs on its own timer, so even a stationary phone stays "live" and a queued backlog clears as soon as any
  /// endpoint is reachable again.
  Future<void> heartbeat() async {
    unawaited(upd.autoUpdate(agentVersion)); // daily self-update check (no-ops until the next day's window)
    // ALWAYS refresh pc-<dev>.json (online / battery / time) even with no location fix. Before, a phone whose
    // location was off kept _last == null forever, so the heartbeat only drained an empty outbox and the phone
    // never appeared in the admin app at all (Rakesh, 22 Dec). Now it is always present, location or not.
    await _report();
    final t = sender.lastOkAt;
    final hhmm = t == null ? '' : '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';
    onStatus?.call(sender.online
        ? (t != null ? 'Reporting - last sent $hhmm' : 'Reporting')
        : 'Not reaching the office: ${sender.lastDetail}');
  }

  void _logEvent(String kind, String detail) {
    _events.add([DateTime.now().toIso8601String(), kind, detail]);
    if (_events.length > 500) _events.removeRange(0, _events.length - 500);
  }

  /// Called by the on-phone "Enable screen check" button: asks for the one-time consent.
  Future<void> enableScreenCheck() => PhoneData.captureConsent();

  /// Called by the on-phone "Keep running" button: asks to be exempt from battery optimisation.
  Future<void> enableBatterySaverExempt() => PhoneData.requestIgnoreBattery();

  /// Re-read the one-tap permission states (battery / device-admin / screen capture) after the user
  /// returns from a system settings screen, so the "needs a tap" cards clear once it is granted.
  Future<void> refreshPermissionStates() async {
    _adminOn = await PhoneData.adminActive();
    _batteryExempt = await PhoneData.ignoringBattery();
    _captureOn = await PhoneData.captureOn();
  }

  /// Called by the on-phone "Lock the app" button: asks for the one-time device-admin approval.
  Future<void> enableUninstallLock() => PhoneData.requestAdmin();

  /// One screen check, if the policy asks for it and the one-time consent is in place. The agent never forces
  /// the consent dialog (only the on-phone "Enable screen check" button does); here it just captures and
  /// uploads when a session is already live, no more often than the policy's interval.
  Future<void> maybeShoot() async {
    if (!(_policy.enabled && _policy.screenshots)) return;
    _captureOn = await PhoneData.captureOn();
    if (!_captureOn) return; // waiting for the one-time on-phone approval
    if (!sender.online) return; // link is down - let the small location reports have the pipe; shots resume later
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
        if (_policy.screenshots && _captureOn && sender.online &&
            DateTime.now().difference(_lastShot).inSeconds >= 8) {
          await _shootNow();
        }
      }
      // MONITOR-ONLY (Rakesh, 21 Dec): track & trace usage, never block or lock any app. No app is ever
      // force-stopped or covered by a block screen - YouTube, Play Store, UPI and everything else stay fully
      // usable. We only record which app is open (above); nothing is enforced here.
    } catch (_) {}
  }

  /// Build usage-<device>.json (app time + data) and conn-<device>.json (call + SMS METADATA - never content),
  /// then try to send. Safe to call any time; does nothing harmful when permissions are not granted (the lists
  /// just come back empty).
  // 1.21.0 family-controls: once a day, enumerate installed packages and POST to the admin's
  // /api/family-installed-apps endpoint. The admin diffs against yesterday's list and surfaces
  // new installs (TikTok, dating apps) to Rakesh. No-op if this phone isn't linked under a family
  // profile (the admin answers {"unlinked":true}, we store the timestamp either way so we don't
  // spam). Reuses the agent's own _post so cloud/LAN fallback + report key are handled centrally.
  Future<void> maybeReportInstalledApps() async {
    try {
      final p = await SharedPreferences.getInstance();
      final lastMs = p.getInt('family_installed_last_ms') ?? 0;
      final last = lastMs == 0 ? null : DateTime.fromMillisecondsSinceEpoch(lastMs);
      final now = DateTime.now();
      if (!shouldReportInstalledApps(now: now, lastReportAt: last)) return;
      final List? raw = await const MethodChannel('nd_agent/phone')
          .invokeMethod<List>('listInstalledPackages', {'includeSystem': false});
      if (raw == null) return;
      final pkgs = raw.map((e) => e.toString()).toList();
      final body = jsonEncode({
        'device_id': safeDeviceId(settings.deviceId.trim()),
        'apps': (pkgs.toSet().toList()..sort()),
      });
      final ok = await sender._post('/api/family-installed-apps', body, 'application/json');
      if (ok) await p.setInt('family_installed_last_ms', now.millisecondsSinceEpoch);
    } catch (_) {
      // Keep the tick quiet - next hourly tick retries.
    }
  }

  /// Post an unlock request on behalf of the kid when they tap a blocked app/site. Called from the
  /// UI (a widget on the home screen or an overlay the native side shows over the blocked app).
  Future<bool> requestFamilyUnlock({
    required String blocked,
    String reason = '',
    int minutes = 30,
  }) async {
    final body = jsonEncode({
      'device_id': safeDeviceId(settings.deviceId.trim()),
      'blocked': blocked,
      'reason': reason.length > 200 ? reason.substring(0, 200) : reason,
      'minutes': (minutes <= 0 || minutes > 24 * 60) ? 30 : minutes,
    });
    return sender._post('/api/family-unlock-request', body, 'application/json');
  }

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
        // fraud-safety: flag first-ever contact from a new number (calls + texts), metadata only
        await _flagUnknownContacts([...calls.map((c) => c.number), ...sms.map((s) => s.number)]);
      }
      // 1.17.0: notification history as a separate pending report, metadata only (pkg+title+ts).
      try {
        final notifs = await PhoneData.notifHistory(max: 500);
        if (notifs.isNotEmpty) {
          store.box.addLatest(Pending(
            reportFileName('notif', dev),
            jsonEncode({'kind': 'phone-notif', 'device': dev, 'items': notifs}),
          ));
        }
      } catch (_) {}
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
    unawaited(_saveTrail());
    await _report();
  }

  Future<int> _safeBattery() async {
    try {
      return await _battery.batteryLevel;
    } catch (_) {
      return -1;
    }
  }

  // Rakesh, 24 Dec evening (Phone details advance): collect charging, storage-free, uptime so the
  // admin card can show 83% ⚡ + 23 GB free + up 12 h instead of just the battery %. All swallowed
  // on failure - a report must never fail to send because an OEM blocked one of these reads.
  final DateTime _appStartedAt = DateTime.now();
  Future<bool?> _safeCharging() async {
    try {
      final s = await _battery.batteryState;
      return s == BatteryState.charging || s == BatteryState.full;
    } catch (_) {
      return null;
    }
  }
  Future<int> _safeStorageFreeMb() async {
    try {
      // /data on Android is always writable from the app sandbox; statfs on it gives the user-visible
      // free space. Fall back to -1 silently if the path isn't readable on an oddball OEM.
      final r = await Process.run('df', ['/data']);
      final parts = r.stdout.toString().trim().split('\n');
      if (parts.length < 2) return -1;
      final cols = parts.last.split(RegExp(r'\s+'));
      // df -k: cols 3 = free KB. Convert to MB.
      if (cols.length >= 4) return (int.tryParse(cols[3]) ?? 0) ~/ 1024;
      return -1;
    } catch (_) {
      return -1;
    }
  }
  int _safeUptimeH() {
    try {
      return DateTime.now().difference(_appStartedAt).inHours;
    } catch (_) {
      return -1;
    }
  }

  /// Build the current reports, then try to empty the outbox.
  Future<void> _report() async {
    final dev = settings.deviceId;
    // Snapshot every permission the admin UI cares about. Each call is a cheap native query;
    // failures are swallowed to false so a flaky OEM reading can never block the report.
    final perms = <String, bool>{};
    try { perms['location'] = await hasPermission(); } catch (_) {}
    try { perms['usage_access'] = await PhoneData.hasUsageAccess(); } catch (_) {}
    try { perms['call_log'] = await ph.Permission.phone.isGranted; } catch (_) {}
    try { perms['sms'] = await ph.Permission.sms.isGranted; } catch (_) {}
    try { perms['device_admin'] = await PhoneData.adminActive(); } catch (_) {}
    try { perms['battery_unrestricted'] = await PhoneData.ignoringBattery(); } catch (_) {}
    try { perms['overlay'] = await PhoneData.hasOverlay(); } catch (_) {}
    try { perms['notifications'] = await ph.Permission.notification.isGranted; } catch (_) {}
    try { perms['device_owner'] = await PhoneData.isDeviceOwner(); } catch (_) {}
    // Rakesh, 24 Dec evening: enrich the report. Each read is independent so one slow OEM call
    // can't block the others (all swallowed to -1/null).
    final charging = await _safeCharging();
    final storageFreeMb = await _safeStorageFreeMb();
    final uptimeH = _safeUptimeH();
    // Rakesh, 25 Dec 09:17: 'buttons listed but do nothing on old agents'. Report the exact
     // cmd set THIS build handles. Admin reads this and hides/greys any action not listed, so
     // a 1.14.16 phone no longer shows (then fails) a Live-track button. The set below must
     // match the case: arms in pollCommands() exactly.
    const myCaps = [
      'locate', 'shoot', 'lock', 'ring', 'stopring', 'wipe', 'message',
      'update', 'refresh', 'sync', 'permissions', 'enable_screenshots', 'livetrack',
    ];
    store.box.addLatest(Pending(
      reportFileName('pc', dev),
      jsonEncode(deviceReport(
        deviceId: dev,
        agentVersion: agentVersion,
        owner: settings.owner,
        dept: settings.dept,
        battery: _last?.battery ?? -1,
        charging: charging,
        storageFreeMb: storageFreeMb,
        uptimeH: uptimeH,
        site: _last?.site ?? '',
        lastFix: _last,
        trail: _today,
        perms: perms,
        caps: myCaps,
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
    // Persist the just-added reports BEFORE flushing. flush() begins with store.load(), which reloads the outbox
    // from disk - so without this save the reports added above were wiped out before a single one was ever sent.
    // This is why the cloud always showed zero across every version (Rakesh, 22-23 Dec). (THE core bug.)
    await store.save();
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
    final t = sender.lastOkAt;
    final hhmm = t == null ? '' : '${t.hour.toString().padLeft(2, '0')}:${t.minute.toString().padLeft(2, '0')}';
    onStatus?.call(left.isEmpty
        ? (t != null ? 'Reporting - last sent $hhmm' : 'Reporting')
        : 'Not reaching the office: ${sender.lastDetail}');
  }

  /// "Where is this phone right now" - used by the Check now button.
  Future<Fix?> currentFix() async {
    // 1.17.0 (Rakesh, 29 Dec 09:18: "its still showing thali instead of ramsar and live location
    // and current location is not matching need better precision location for mobile"). Previous
    // code accepted whatever getCurrentPosition returned on first try - on Android that's often a
    // CACHED Wi-Fi/cell fix (accuracy >1km, minutes old) instead of a fresh GNSS fix. Hence the
    // "Thali" ghost pin while actually at Ramsar.
    //
    // Fix:
    //   1. LocationAccuracy.best (requests GNSS/GPS) with a 30 s time limit
    //   2. Verify pos.accuracy - if > 100 m it's a Wi-Fi/cell guess; retry with longer timeout
    //      and return the best of the two.
    //   3. Also ignore any reading whose timestamp is >5 min old (that's the OS handing back a
    //      cached fix when the GNSS chip is warming up).
    Fix? fix;
    if (await hasPermission()) {
      Future<Position?> highAcc(int seconds) async {
        try {
          return await Geolocator.getCurrentPosition(
              locationSettings: LocationSettings(
                  accuracy: LocationAccuracy.best,
                  timeLimit: Duration(seconds: seconds)));
        } catch (_) { return null; }
      }
      Position? pos = await highAcc(30);
      // If cached/weak, try harder once more. 60 s is enough for a cold GPS fix outdoors.
      final now = DateTime.now();
      bool _bad(Position? p) {
        if (p == null) return true;
        if (p.accuracy > 100) return true;
        final ts = p.timestamp;
        if (ts is DateTime && now.difference(ts).inMinutes > 5) return true;
        return false;
      }
      if (_bad(pos)) {
        final second = await highAcc(60);
        if (second != null && (pos == null || second.accuracy < pos.accuracy)) pos = second;
      }
      if (pos != null) {
        final site = siteFor(settings.sites, pos.latitude, pos.longitude);
        final when = (pos.timestamp as DateTime?) ?? DateTime.now();
        fix = Fix(when, pos.latitude, pos.longitude,
            accuracyM: pos.accuracy, battery: await _safeBattery(), site: site?.name ?? '');
        _last = fix;
        _today.add(fix);
        unawaited(_saveTrail());
      }
    }
    // ALWAYS attempt a report on open / "Check now", even with no fresh location fix. Before, a missing
    // location made this return early and send nothing, so the cloud stayed empty and the failure was invisible
    // (Rakesh, 22 Dec). Now a send is always attempted and the real result shows on screen.
    await _report();
    return fix;
  }
}
