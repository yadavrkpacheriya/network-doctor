// phone-agent 1.21.0 (Rakesh, 31 Dec 04:06 "Build it now" after Bundle A desktop shipped as ND 9.182).
//
// Family controls phone-side: the kid's phone collects its installed-apps list once a day and
// sends it to the admin; the admin diffs against yesterday's list and surfaces NEW installs like
// TikTok. When the kid taps a site/app blocked by the family profile, the phone posts an unlock
// request to the admin's inbox - Rakesh approves or denies from his phone/PC, and the next
// enforce-loop tick (within 60 s) applies the grant to the MikroTik.
//
// Pure HTTP logic lives here, testable with a mock http client. The native Kotlin side only has to
// enumerate installed packages via PackageManager; everything else is in Dart.

library;

import 'dart:async';
import 'dart:convert';

/// Thin interface so tests can inject a fake instead of real http.
abstract class HttpPoster {
  Future<HttpResult> post(String url, Map<String, String> headers, List<int> body);
}

class HttpResult {
  const HttpResult(this.status, this.body);
  final int status;
  final String body;
}

/// POST the current installed-apps list to the admin. The admin keeps the previous list, diffs,
/// and returns {new: [...], removed: [...], total: N}. We bubble that up so the phone can show
/// a local "TikTok just got installed on Riya's phone" toast and the admin's own alert fires too.
Future<Map<String, dynamic>> postInstalledApps({
  required HttpPoster http,
  required String baseUrl,
  required String reportKey,
  required String deviceId,
  required List<String> packages,
}) async {
  final body = utf8.encode(json.encode({
    'device_id': deviceId,
    'apps': _dedupSort(packages),
  }));
  final res = await http.post(
    _joinUrl(baseUrl, '/api/family-installed-apps'),
    _reportHeaders(reportKey),
    body,
  );
  if (res.status != 200) return {'ok': false, 'status': res.status};
  try {
    return (json.decode(res.body) as Map).cast<String, dynamic>();
  } catch (_) {
    return {'ok': false, 'error': 'bad json', 'raw': res.body};
  }
}

/// POST an unlock request when the kid taps a blocked thing. `blocked` is the package name or site
/// the kid was trying to open; `reason` is their short message ("homework video"); `minutes` is
/// the requested window (default 30). Admin records to the pending inbox; nothing is unblocked
/// here - Rakesh approves from his end.
Future<Map<String, dynamic>> postUnlockRequest({
  required HttpPoster http,
  required String baseUrl,
  required String reportKey,
  required String deviceId,
  required String blocked,
  String reason = '',
  int minutes = 30,
}) async {
  final body = utf8.encode(json.encode({
    'device_id': deviceId,
    'blocked': blocked,
    'reason': reason.length > 200 ? reason.substring(0, 200) : reason,
    'minutes': minutes <= 0 ? 30 : minutes,
  }));
  final res = await http.post(
    _joinUrl(baseUrl, '/api/family-unlock-request'),
    _reportHeaders(reportKey),
    body,
  );
  if (res.status != 200) return {'ok': false, 'status': res.status};
  try {
    return (json.decode(res.body) as Map).cast<String, dynamic>();
  } catch (_) {
    return {'ok': false, 'error': 'bad json', 'raw': res.body};
  }
}

/// POST a notification snippet flagged by the keyword matcher. Only called on a MATCH - we never
/// send every notification. Per the 21-Dec policy the ND agent captures notification TITLE only,
/// never message body; this endpoint carries the title (and the matched keywords) so Rakesh sees
/// "WhatsApp from Dad - want to die" without the whole conversation.
Future<Map<String, dynamic>> postSocialAlert({
  required HttpPoster http,
  required String baseUrl,
  required String reportKey,
  required String deviceId,
  required String app,
  required String snippet,
  required List<String> keywords,
}) async {
  final body = utf8.encode(json.encode({
    'device_id': deviceId,
    'app': app.length > 40 ? app.substring(0, 40) : app,
    'snippet': snippet.length > 200 ? snippet.substring(0, 200) : snippet,
    'keywords': keywords,
  }));
  final res = await http.post(
    _joinUrl(baseUrl, '/api/family-social-alert'),
    _reportHeaders(reportKey),
    body,
  );
  if (res.status != 200) return {'ok': false, 'status': res.status};
  try {
    return (json.decode(res.body) as Map).cast<String, dynamic>();
  } catch (_) {
    return {'ok': false, 'error': 'bad json'};
  }
}

/// Decide whether it's time to send the daily installed-apps report. Returns true if the last
/// report was more than ~24 h ago (23 h to give slack on sleep/wake), or there is no last report
/// at all. Caller is responsible for persisting the timestamp of the last send.
bool shouldReportInstalledApps({
  required DateTime now,
  DateTime? lastReportAt,
}) {
  if (lastReportAt == null) return true;
  final gap = now.difference(lastReportAt);
  return gap.inHours >= 23;
}

// ---- helpers --------------------------------------------------------

List<String> _dedupSort(List<String> src) {
  final set = <String>{};
  for (final s in src) {
    final t = s.trim();
    if (t.isNotEmpty) set.add(t);
  }
  final out = set.toList()..sort();
  return out;
}

String _joinUrl(String base, String path) {
  final b = base.endsWith('/') ? base.substring(0, base.length - 1) : base;
  return b + path;
}

Map<String, String> _reportHeaders(String key) => {
      'Content-Type': 'application/json',
      'X-ND-Report': key,
    };
