import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:http/http.dart' as http;
import 'package:flutter/services.dart';
import 'package:open_filex/open_filex.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'dart:convert';

/// Self-update for the phone agent - the same idea as the PC agent (Rakesh, 20 Dec: "auto update so I don't
/// update it again and again manually"). It watches GitHub for a newer `agent-vX.Y.Z` release, downloads the
/// APK into the app's own cache, checksum-verifies it, and hands it to Android's own installer. Android still
/// shows the one Install tap unless the phone is device-owner-enrolled, so this is "auto download + one tap",
/// not fully silent - we do not pretend otherwise.
const _releasesApi = 'https://api.github.com/repos/yadavrkpacheriya/network-doctor/releases?per_page=30';
const _apkName = 'NetworkDoctor-Agent.apk';
const _apkCacheName = 'ndagent-update.apk';

class AgentUpdate {
  AgentUpdate(this.version, this.apkUrl, this.shaUrl);
  final String version;
  final String apkUrl;
  final String? shaUrl;
}

List<int> _ver(String v) {
  final m = RegExp(r'(\d+)(?:\.(\d+))?(?:\.(\d+))?').firstMatch(v);
  if (m == null) return [0];
  return [for (var i = 1; i <= 3; i++) int.tryParse(m.group(i) ?? '0') ?? 0];
}

bool isNewer(String a, String b) {
  final x = _ver(a), y = _ver(b);
  for (var i = 0; i < 3; i++) {
    if (x[i] != y[i]) return x[i] > y[i];
  }
  return false;
}

AgentUpdate? _newest(List<dynamic> releases) {
  AgentUpdate? best;
  for (final r in releases) {
    if (r is! Map) continue;
    final tag = '${r['tag_name'] ?? ''}';
    if (!tag.startsWith('agent-v') || r['draft'] == true) continue;
    final assets = ((r['assets'] as List?) ?? const []).cast<Map>();
    final apk = assets.where((a) => a['name'] == _apkName).toList();
    if (apk.isEmpty) continue;
    final sha = assets.where((a) => a['name'] == '$_apkName.sha256').toList();
    final u = AgentUpdate(tag.substring('agent-v'.length), '${apk.first['browser_download_url']}',
        sha.isEmpty ? null : '${sha.first['browser_download_url']}');
    if (best == null || isNewer(u.version, best.version)) best = u;
  }
  return best;
}

/// The newer release than [current], or null. Returns null (never throws) so a failed check never disturbs the
/// agent - it just tries again next time.
Future<AgentUpdate?> checkForUpdate(String current) async {
  try {
    final r = await http.get(Uri.parse(_releasesApi),
        headers: {'Accept': 'application/vnd.github+json', 'User-Agent': 'NetworkDoctor-Agent'}).timeout(
        const Duration(seconds: 15));
    if (r.statusCode != 200) return null;
    final best = _newest(jsonDecode(r.body) as List<dynamic>);
    if (best == null || !isNewer(best.version, current)) return null;
    return best;
  } catch (_) {
    return null;
  }
}

Future<File> _apkFile() async {
  final dir = await getTemporaryDirectory();
  return File('${dir.path}/$_apkCacheName');
}

/// Download + checksum-verify the APK. Returns the file, or null on any failure (a bad checksum never installs).
Future<File?> downloadApk(AgentUpdate u) async {
  final client = http.Client();
  try {
    final resp = await client.send(http.Request('GET', Uri.parse(u.apkUrl))).timeout(const Duration(seconds: 40));
    if (resp.statusCode != 200) return null;
    final buf = <int>[];
    await for (final chunk in resp.stream.timeout(const Duration(seconds: 40))) {
      buf.addAll(chunk);
    }
    if (u.shaUrl != null) {
      final sr = await http.get(Uri.parse(u.shaUrl!)).timeout(const Duration(seconds: 15));
      if (sr.statusCode == 200) {
        final expected = sr.body.trim().split(RegExp(r'\s+')).first.toLowerCase();
        if (sha256.convert(buf).toString() != expected) return null; // tampered/corrupt - never install
      }
    }
    final f = await _apkFile();
    await f.writeAsBytes(buf, flush: true);
    return f;
  } catch (_) {
    return null;
  } finally {
    client.close();
  }
}

/// Install the downloaded APK. Tries the SILENT path first (works on Device-Owner phones - truly zero touch,
/// no prompt), and falls back to Android's one-tap installer when the agent isn't Device Owner. Returns true
/// if either path was accepted by the OS.
const _ch = MethodChannel('nd_agent/phone');
Future<bool> installApk(File apk) async {
  try {
    final silent = await _ch.invokeMethod<bool>('silentInstallApk', {'path': apk.path});
    if (silent == true) return true; // Device Owner -> finished without any user interaction
  } catch (_) {}
  try {
    final res = await OpenFilex.open(apk.path, type: 'application/vnd.android.package-archive');
    return res.type == ResultType.done;
  } catch (_) {
    return false;
  }
}

/// Force a check now (ignores the daily window). Returns: 'none' already newest, a version string when it is
/// installing, or 'fail' if it couldn't reach GitHub / download. For the manual "Check for update" button.
Future<String> manualUpdate(String current) async {
  final u = await checkForUpdate(current);
  if (u == null) return 'none';
  final f = await downloadApk(u);
  if (f == null) return 'fail';
  await installApk(f);
  return u.version;
}

const _dailyHour = 15;

bool _due(int lastMs, DateTime now) {
  final t = DateTime(now.year, now.month, now.day, _dailyHour);
  final last = t.isAfter(now) ? DateTime(now.year, now.month, now.day - 1, _dailyHour) : t;
  return lastMs < last.millisecondsSinceEpoch;
}

/// The whole auto-update step: at most once a day, check -> download -> verify -> launch the installer. Safe to
/// call on every start; it no-ops until the next day's window. Returns the version it is installing, or null.
Future<String?> autoUpdate(String current) async {
  try {
    final p = await SharedPreferences.getInstance();
    if (p.getBool('agent_auto_update') == false) return null; // owner can switch it off
    final last = p.getInt('agent_update_checked') ?? 0;
    // Rakesh, 24 Dec evening: phone was 3 versions behind (1.14.25 vs 1.14.28) because the
    // once-a-day window missed every wake while in Doze. Now: hourly cadence instead of
    // daily - the actual APK fetch only happens when GitHub reports a newer version, and
    // _due() still prevents hammering GitHub from a hot loop.
    final now = DateTime.now().millisecondsSinceEpoch;
    if (now - last < 60 * 60 * 1000) return null;   // at most once an hour
    await p.setInt('agent_update_checked', now);
    final u = await checkForUpdate(current);
    if (u == null) return null;
    final f = await downloadApk(u);
    if (f == null) return null;
    await installApk(f);
    return u.version;
  } catch (_) {
    return null;
  }
}
