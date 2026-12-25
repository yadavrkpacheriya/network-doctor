/// The files this agent sends to Network Doctor, in the exact shapes the app already accepts.
///
/// The phone agent deliberately speaks the SAME protocol as the Windows PC agent instead of inventing one:
/// POST /api/agent?name=<file>&replace=1 with the header X-ND-Report: <key>. The app's nd_agentdrop.py only
/// accepts file names matching
///     ^(pc|usage|histlog|activity|screennames|events|prog|conn|leak|auth|key|health|heal|report)-
///      [A-Za-z0-9][A-Za-z0-9_.\-]{0,62}\.(json|csv|txt)$
/// so a phone whose name has a space, a bracket or an apostrophe would be silently dropped. safeDeviceId()
/// below is what keeps that from happening, and it is tested.
library;

import 'dart:convert';

import 'geo.dart';

/// A device id the app's report-name rule accepts: letters, digits, dot, dash and underscore, first character
/// alphanumeric, at most 63 characters. "Rakesh's Pixel 8a" -> "Rakeshs_Pixel_8a".
String safeDeviceId(String raw) {
  final cleaned = raw.replaceAll(RegExp(r"['\u2019]"), '').replaceAll(RegExp(r'[^A-Za-z0-9_.\-]+'), '_');
  var s = cleaned.replaceAll(RegExp(r'_+'), '_');
  while (s.isNotEmpty && !RegExp(r'^[A-Za-z0-9]').hasMatch(s)) {
    s = s.substring(1);
  }
  if (s.isEmpty) s = 'phone';
  if (s.length > 63) s = s.substring(0, 63);
  return s;
}

/// "pc-Rakeshs_Pixel_8a.json" and friends.
String reportFileName(String kind, String deviceId, {String ext = 'json'}) =>
    '$kind-${safeDeviceId(deviceId)}.$ext';

/// The registration / "this device exists" report - the same shape the PC agent sends, so the phone appears
/// in the app's own lists with its current place instead of needing a separate screen.
Map<String, dynamic> deviceReport({
  required String deviceId,
  required String agentVersion,
  String model = '',
  String androidVersion = '',
  String owner = '',
  String dept = '',
  int battery = -1,
  bool? charging,              // Rakesh, 24 Dec: Phone details advance - 83% ⚡ when plugged in
  int storageFreeMb = -1,      //                 shows if a device is nearly full
  int uptimeH = -1,            //                 "up for 12 h" gives context on how long it's been on
  int lastContactLatencyMs = -1, // round-trip to the admin cloud - a '12 s' chip vs '2 min' tells Rakesh the link quality
  List<String> caps = const [],  // Rakesh, 25 Dec 09:17: commands THIS agent version understands;
                                 // admin uses this to hide buttons that would come back 'unknown cmd'.
                                 // Current set: locate,shoot,lock,ring,stopring,wipe,message,
                                 // update,refresh,sync,permissions,enable_screenshots,livetrack
  Fix? lastFix,
  String site = '',
  List<Fix> trail = const [],
  // Rakesh, 23 Dec: when call-log / SMS / app-usage are empty on the admin app it isn't a bug - the
  // special permissions they need were simply never granted on the phone. perms={} tells the admin
  // which runtime grant is missing so the UI can show "Call log needs READ_CALL_LOG - open the
  // permissions wizard in the agent to grant" instead of just a blank section.
  Map<String, bool> perms = const {},
  DateTime? now,
}) {
  final t = (now ?? DateTime.now()).toUtc();
  // a short recent trail so the admin app can plot where the phone has been (last ~20 points)
  final recent = trail.length > 20 ? trail.sublist(trail.length - 20) : trail;
  return {
    'pc': safeDeviceId(deviceId),
    'kind': 'phone',
    'agent': agentVersion,
    'time': t.toIso8601String(),
    'model': model,
    'os': androidVersion.isEmpty ? 'Android' : 'Android $androidVersion',
    'owner': owner,
    'dept': dept,
    'battery': battery,
    if (charging != null) 'charging': charging,
    if (storageFreeMb >= 0) 'storage_free_mb': storageFreeMb,
    if (uptimeH >= 0) 'uptime_h': uptimeH,
    if (lastContactLatencyMs >= 0) 'latency_ms': lastContactLatencyMs,
    if (caps.isNotEmpty) 'caps': caps,
    'site': site,
    if (lastFix != null) ...{
      'lat': lastFix.lat,
      'lon': lastFix.lon,
      'accuracy_m': lastFix.accuracyM,
      'fix_time': lastFix.at.toUtc().toIso8601String(),
    },
    if (recent.isNotEmpty)
      'trail': [
        for (final f in recent)
          {'lat': f.lat, 'lon': f.lon, 'at': f.at.toUtc().toIso8601String(), 'site': f.site}
      ],
    if (perms.isNotEmpty) 'perms': perms,
  };
}

/// Activity events as events-<device>.csv: app opens, blocked attempts, and geofence arrive/leave. One row
/// each: time,kind,detail. Metadata only - an app package or a saved-place name, never message content.
String eventsCsv(List<List<String>> rows) {
  final b = StringBuffer('time,kind,detail\n');
  for (final r in rows) {
    b.writeln([for (final c in r) _csvCell(c)].join(','));
  }
  return b.toString();
}

String _csvCell(String v) {
  final s = v.replaceAll('"', '""');
  return RegExp(r'[",\n\r]').hasMatch(s) ? '"$s"' : s;
}

/// The day's trail as activity-<device>.csv. One row per fix that was worth sending.
String trailCsv(List<Fix> fixes) {
  final b = StringBuffer('time,lat,lon,accuracy_m,site,battery\n');
  for (final f in fixes) {
    b.writeln([
      f.at.toUtc().toIso8601String(),
      f.lat.toStringAsFixed(6),
      f.lon.toStringAsFixed(6),
      f.accuracyM.toStringAsFixed(0),
      _csvCell(f.site.isEmpty ? 'elsewhere' : f.site),
      f.battery.toString(),
    ].join(','));
  }
  return b.toString();
}

/// How long each app was in the foreground, and how much data it used - usage-<device>.json.
Map<String, dynamic> usageReport({
  required String deviceId,
  required List<AppUse> apps,
  DateTime? day,
}) {
  final d = (day ?? DateTime.now());
  return {
    'pc': safeDeviceId(deviceId),
    'kind': 'phone',
    'day': '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-'
        '${d.day.toString().padLeft(2, '0')}',
    'apps': [for (final a in apps) a.toJson()],
  };
}

/// One call, as METADATA only - who, which way, when, how long. Never the audio, never a recording. This is
/// the line agreed with Rakesh (19 Dec): a company phone may log that a call happened, not listen to it.
class CallRecord {
  const CallRecord(this.number, this.direction, this.at, {this.seconds = 0, this.contact = ''});
  final String number; // may be masked to the last 4 digits for display; stored as the phone reports it
  final String direction; // in | out | missed | rejected
  final DateTime at;
  final int seconds;
  final String contact;

  Map<String, dynamic> toJson() => {
        'number': number,
        'direction': direction,
        'at': at.toUtc().toIso8601String(),
        'seconds': seconds,
        if (contact.isNotEmpty) 'contact': contact,
      };
}

/// SMS as METADATA only - direction, the other number, when. NEVER the message text. Reading the words of a
/// text would sweep in OTPs, bank codes and the private messages of people who never consented; this records
/// only that a message passed, which is what a company-device policy can legitimately cover.
class SmsRecord {
  const SmsRecord(this.number, this.direction, this.at, {this.contact = ''});
  final String number;
  final String direction; // in | out
  final DateTime at;
  final String contact;

  Map<String, dynamic> toJson() => {
        'number': number,
        'direction': direction,
        'at': at.toUtc().toIso8601String(),
        if (contact.isNotEmpty) 'contact': contact,
      };
}

/// The communications report - calls-<device>.json. Metadata rows plus a tally, so the admin app can show
/// "14 calls, 2 missed, 1h 20m" without ever holding the content of a single one.
Map<String, dynamic> callsReport({
  required String deviceId,
  required List<CallRecord> calls,
  required List<SmsRecord> sms,
  DateTime? day,
}) {
  final d = day ?? DateTime.now();
  int inC = 0, outC = 0, missed = 0, secs = 0;
  for (final c in calls) {
    if (c.direction == 'in') inC++;
    if (c.direction == 'out') outC++;
    if (c.direction == 'missed' || c.direction == 'rejected') missed++;
    secs += c.seconds;
  }
  final smsIn = sms.where((s) => s.direction == 'in').length;
  final smsOut = sms.where((s) => s.direction == 'out').length;
  return {
    'pc': safeDeviceId(deviceId),
    'kind': 'phone',
    'day': '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-'
        '${d.day.toString().padLeft(2, '0')}',
    'summary': {
      'calls_in': inC,
      'calls_out': outC,
      'calls_missed': missed,
      'call_seconds': secs,
      'sms_in': smsIn,
      'sms_out': smsOut,
    },
    'calls': [for (final c in calls) c.toJson()],
    'sms': [for (final s in sms) s.toJson()],
    'content': 'metadata-only', // a marker the app can show: no bodies, no audio were ever collected
  };
}

/// One app's share of the day.
class AppUse {
  const AppUse(this.package, {this.name = '', this.seconds = 0, this.rxBytes = 0, this.txBytes = 0});
  final String package;
  final String name;
  final int seconds;
  final int rxBytes;
  final int txBytes;

  Map<String, dynamic> toJson() => {
        'package': package,
        'name': name.isEmpty ? package : name,
        'seconds': seconds,
        'rx_bytes': rxBytes,
        'tx_bytes': txBytes,
      };
}

/// One thing waiting to be sent. Reports are kept on the phone until the app confirms them, so a field user
/// who spends the morning with no signal still delivers the whole morning when the phone finds a network -
/// losing exactly the hours you most want to see is the failure that makes a tracker pointless.
class Pending {
  Pending(this.name, this.body, {this.contentType = 'application/json'});
  final String name;
  final String body;
  final String contentType;

  Map<String, dynamic> toJson() => {'name': name, 'body': body, 'type': contentType};

  static Pending fromJson(Map<String, dynamic> j) => Pending(
        (j['name'] ?? '').toString(),
        (j['body'] ?? '').toString(),
        contentType: (j['type'] ?? 'application/json').toString(),
      );
}

/// A bounded outbox. Oldest entries are dropped first when it is full, so a phone that has been offline for a
/// week cannot fill its storage; [max] is deliberately small because the trail is thinned before it gets here.
class Outbox {
  Outbox({this.max = 400});
  final int max;
  final List<Pending> items = [];

  void add(Pending p) {
    items.add(p);
    while (items.length > max) {
      items.removeAt(0);
    }
  }

  /// Replace any older copy of the same file name: only the newest pc-<device>.json matters, while every
  /// trail csv is distinct, so this keeps the outbox small without losing history.
  void addLatest(Pending p) {
    items.removeWhere((x) => x.name == p.name);
    add(p);
  }

  String encode() => jsonEncode([for (final p in items) p.toJson()]);

  void decode(String text) {
    items.clear();
    try {
      for (final x in (jsonDecode(text) as List)) {
        items.add(Pending.fromJson(Map<String, dynamic>.from(x as Map)));
      }
    } catch (_) {
      // a corrupted outbox is dropped, never crashes the agent
    }
  }
}
