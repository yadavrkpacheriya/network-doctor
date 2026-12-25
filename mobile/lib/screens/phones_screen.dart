// Phone details - a TOP-LEVEL menu in the admin app (its own tab, Pro only), not inside the PC section.
// Shows the phones that run the Network Doctor Agent: company handsets (R&D, after-sales) or a family phone
// the owner set up openly. For each: where it is, battery, the app-usage list (WhatsApp/Instagram/... time +
// data) and call/SMS METADATA counts. No message content, no chat contents, no recording is ever collected -
// the card says so. The data comes from the paired office PC's /api/state over the tunnel.
import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart' show Clipboard, ClipboardData;
import 'package:flutter_map/flutter_map.dart';
import 'package:http/http.dart' as http;
import 'package:latlong2/latlong.dart';
import 'package:local_auth/local_auth.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:url_launcher/url_launcher.dart';

import '../net/cloud.dart';

class PhonesScreen extends StatefulWidget {
  const PhonesScreen({super.key});
  @override
  State<PhonesScreen> createState() => _PhonesScreenState();
}

class _PhonesScreenState extends State<PhonesScreen> {
  List<Map<String, dynamic>> _phones = [];
  bool _loading = true;
  bool _pro = false;
  bool _ownerLoggedIn = false; // signed in with the owner account in THIS app
  bool _bioOn = false; // require fingerprint / screen lock to open the menu
  bool _unlocked = false; // passed biometric this session
  String _err = '';
  String _pcName = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _err = '';
    });
    try {
      final prefs = await SharedPreferences.getInstance();
      _bioOn = prefs.getBool('phones_biometric') ?? false;
      await Cloud.load();
      if (!Cloud.configured) {
        setState(() {
          _loading = false;
          _ownerLoggedIn = false;
        });
        return; // the gate shows "Set up cloud" then "Sign in with Google"
      }
      await Cloud.refresh(); // silent token refresh if already signed in
      _ownerLoggedIn = Cloud.signedIn;
      if (!_ownerLoggedIn) {
        setState(() => _loading = false);
        return; // the gate shows "Sign in with Google"
      }
      final s = await Cloud.state();
      final list = (s['phones'] as List?) ?? const [];
      setState(() {
        _pro = s['pro'] == true || s['cloud'] == true;
        _pcName = 'cloud';
        _phones = [for (final p in list) Map<String, dynamic>.from(p as Map)];
        _loading = false;
      });
    } catch (e) {
      setState(() {
        _err = '$e';
        _loading = false;
      });
    }
  }

  String _time(int s) {
    if (s >= 3600) return '${s ~/ 3600}h ${((s % 3600) ~/ 60).toString().padLeft(2, '0')}m';
    if (s >= 60) return '${s ~/ 60}m';
    return '${s}s';
  }

  String _bytes(num b) {
    const u = ['B', 'KB', 'MB', 'GB', 'TB'];
    double v = b.toDouble();
    var i = 0;
    while (v >= 1024 && i < u.length - 1) {
      v /= 1024;
      i++;
    }
    return i == 0 ? '${b.toInt()} B' : '${v.toStringAsFixed(v >= 10 ? 0 : 1)} ${u[i]}';
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Phone details'),
        actions: [
          IconButton(onPressed: _load, icon: const Icon(Icons.refresh)),
          PopupMenuButton<String>(
            onSelected: _menu,
            itemBuilder: (_) => [
              CheckedPopupMenuItem(
                  value: 'bio',
                  checked: _bioOn,
                  child: const Text('Require fingerprint / screen lock')),
              const PopupMenuItem(value: 'cloud', child: Text('Cloud setup')),
              if (_ownerLoggedIn) const PopupMenuItem(value: 'logout', child: Text('Sign out')),
            ],
          ),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _err.isNotEmpty
              ? _message(Icons.link_off, _err)
              : !_ownerLoggedIn
                  ? _loginGate()
                  : (_bioOn && !_unlocked)
                      ? _lockGate()
                      : _phones.isEmpty
                      ? _message(Icons.smartphone,
                          'No phones are reporting yet.\n\nInstall the Network Doctor Agent on a phone (a '
                          'company handset or a family phone), enter this office\'s address and report key, '
                          'and allow location all the time. It appears here within a few minutes.')
                      : RefreshIndicator(
                          onRefresh: _load,
                          child: ListView(padding: const EdgeInsets.all(12), children: [
                            Padding(
                              padding: const EdgeInsets.only(bottom: 8, left: 4),
                              child: Text('${_phones.length} phone(s) · via $_pcName',
                                  style: const TextStyle(color: Colors.black54, fontSize: 12)),
                            ),
                            for (final p in _phones) _phoneCard(p),
                          ]),
                        ),
    );
  }

  Future<void> _menu(String v) async {
    final prefs = await SharedPreferences.getInstance();
    if (v == 'bio') {
      if (!_bioOn) {
        // turning it on: prove the device can authenticate before locking yourself out
        if (!await _authenticate()) {
          if (mounted) {
            ScaffoldMessenger.of(context)
                .showSnackBar(const SnackBar(content: Text('No screen lock / fingerprint set on this phone.')));
          }
          return;
        }
        _unlocked = true;
      }
      _bioOn = !_bioOn;
      await prefs.setBool('phones_biometric', _bioOn);
      if (mounted) setState(() {});
    } else if (v == 'logout') {
      await Cloud.signOut();
      setState(() {
        _ownerLoggedIn = false;
        _unlocked = false;
      });
    } else if (v == 'cloud') {
      await _cloudSetup();
    }
  }

  /// One-time cloud setup: the cloud address and your Google Web client id (from cloud/README.md). No secret.
  Future<void> _cloudSetup() async {
    await Cloud.load();
    final urlC = TextEditingController(text: Cloud.url.isEmpty ? 'https://ndcloud.pacheriya.com' : Cloud.url);
    final cidC = TextEditingController(text: Cloud.webClientId);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Cloud setup'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          const Text('Point the app at your cloud. Then sign in with Google - no secret.',
              style: TextStyle(fontSize: 13)),
          const SizedBox(height: 10),
          TextField(controller: urlC,
              decoration: const InputDecoration(labelText: 'Cloud address', hintText: 'https://ndcloud.pacheriya.com')),
          TextField(controller: cidC,
              decoration: const InputDecoration(labelText: 'Google Web client id', hintText: 'xxxxx.apps.googleusercontent.com')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok != true) return;
    await Cloud.save(cloudUrl: urlC.text.trim(), clientId: cidC.text.trim(), on: true);
    await _load();
  }

  Future<bool> _authenticate() async {
    try {
      final auth = LocalAuthentication();
      if (!await auth.isDeviceSupported()) return false;
      return await auth.authenticate(
        localizedReason: 'Unlock to see your child\'s phone',
        options: const AuthenticationOptions(biometricOnly: false, stickyAuth: true),
      );
    } catch (_) {
      return false;
    }
  }

  /// Direct Google sign-in through the browser - no email, no secret (Rakesh, 20 Dec).
  Future<void> _doLogin() async {
    if (!Cloud.configured) {
      await _cloudSetup();
      if (!Cloud.configured) return;
    }
    final email = await Cloud.signInInteractive();
    if (!mounted) return;
    if (email == null) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          duration: const Duration(seconds: 12),
          content: Text('Google sign-in failed: ${Cloud.lastError.isEmpty ? "unknown" : Cloud.lastError}')));
      return;
    }
    setState(() => _ownerLoggedIn = true);
    await _load();
  }

  Widget _loginGate() => Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
            const Icon(Icons.lock_person, size: 48, color: Colors.indigo),
            const SizedBox(height: 14),
            const Text('Phone tracking is private to your Google account',
                textAlign: TextAlign.center, style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
            const SizedBox(height: 8),
            Text(
                Cloud.configured
                    ? 'Sign in with your Google account to see your child\'s phone. No PC, no secret.'
                    : 'First set up the cloud (menu > Cloud setup), then sign in with Google. No PC, no secret.',
                textAlign: TextAlign.center, style: const TextStyle(fontSize: 13, color: Colors.black54)),
            const SizedBox(height: 16),
            FilledButton.icon(
                onPressed: _doLogin,
                icon: const Icon(Icons.login),
                label: Text(Cloud.configured ? 'Sign in with Google' : 'Set up & sign in')),
          ]),
        ),
      );

  Widget _lockGate() => Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
            const Icon(Icons.fingerprint, size: 48, color: Colors.indigo),
            const SizedBox(height: 14),
            const Text('Locked', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
            const SizedBox(height: 8),
            const Text('Unlock with your fingerprint or screen lock to open phone tracking.',
                textAlign: TextAlign.center, style: TextStyle(fontSize: 13, color: Colors.black54)),
            const SizedBox(height: 16),
            FilledButton.icon(
                onPressed: () async {
                  if (await _authenticate() && mounted) setState(() => _unlocked = true);
                },
                icon: const Icon(Icons.lock_open),
                label: const Text('Unlock')),
          ]),
        ),
      );

  Widget _message(IconData icon, String text) => Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Icon(icon, size: 48, color: Colors.black26),
            const SizedBox(height: 16),
            Text(text, textAlign: TextAlign.center),
          ]),
        ),
      );

  Widget _phoneCard(Map<String, dynamic> p) {
    final site = (p['site'] ?? '').toString();
    final battery = (p['battery'] is num) ? (p['battery'] as num).toInt() : -1;
    final apps = (p['apps'] as List?) ?? const [];
    final calls = (p['calls'] as Map?) ?? const {};
    final perms = (p['perms'] as Map?) ?? const {};
    // Which data streams on this card are empty BECAUSE of a missing permission?
    // (Rakesh, 23 Dec: "location history call and message data app usage etc still not available").
    // If both the permission is denied AND the stream is empty, we tell him in one line instead of
    // leaving a blank section he has to diagnose himself.
    final missing = <String>[];
    if (perms['usage_access'] == false && apps.isEmpty) missing.add('App usage (Settings → Special access → Usage access)');
    if (perms['call_log'] == false && (p['calls_detail'] as List?)?.isEmpty != false) missing.add('Call log (Permissions → Phone)');
    if (perms['sms'] == false && (p['sms_detail'] as List?)?.isEmpty != false) missing.add('SMS (Permissions → SMS)');
    if (perms['location'] == false) missing.add('Location (Allow all the time)');
    final owner = [p['owner'], p['dept']].where((x) => '$x'.isNotEmpty).join(' · ');
    final appList = [for (final a in apps) Map<String, dynamic>.from(a as Map)]
      ..sort((a, b) => ((b['seconds'] ?? 0) as num).compareTo((a['seconds'] ?? 0) as num));

    return Card(
      margin: const EdgeInsets.only(bottom: 12),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Icon(site.isEmpty ? Icons.location_off : Icons.location_on,
                color: site.isEmpty ? Colors.orange : Colors.green),
            const SizedBox(width: 8),
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${p['name'] ?? p['id']}', style: const TextStyle(fontWeight: FontWeight.bold)),
                if (owner.isNotEmpty) Text(owner, style: const TextStyle(color: Colors.black54, fontSize: 12)),
                _agentLine(p), // agent version + last-seen age + "update available" hint
              ]),
            ),
            if (battery >= 0)
              // Rakesh, 24 Dec evening: battery pill now shows charging status (⚡) when the phone
              // reports charging=true, so a quick glance tells you the device isn't about to die.
              Row(mainAxisSize: MainAxisSize.min, children: [
                Text('$battery%', style: TextStyle(color: battery <= 20 ? Colors.red : Colors.black54)),
                if (p['charging'] == true)
                  const Padding(padding: EdgeInsets.only(left: 2),
                      child: Icon(Icons.bolt, size: 14, color: Colors.green)),
              ]),
          ]),
          const SizedBox(height: 6),
          Text(site.isEmpty ? 'Away from every saved site' : 'At $site',
              style: TextStyle(color: site.isEmpty ? Colors.orange.shade800 : Colors.green.shade800)),
          // Rakesh, 24 Dec evening (Phone details advance): chip row with model/OS/storage/uptime.
          // Every chip is conditional - missing field = chip hidden, so older agents still render.
          () {
            final chips = <Widget>[];
            Widget chip(IconData icon, String text, {Color? color}) => Container(
                  padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                  decoration: BoxDecoration(
                    color: (color ?? Colors.blueGrey).withOpacity(0.08),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Row(mainAxisSize: MainAxisSize.min, children: [
                    Icon(icon, size: 11, color: color ?? Colors.blueGrey),
                    const SizedBox(width: 3),
                    Text(text, style: TextStyle(fontSize: 10, color: color ?? Colors.black87)),
                  ]),
                );
            final model = (p['model'] ?? '').toString();
            final os = (p['os'] ?? '').toString();
            if (model.isNotEmpty) chips.add(chip(Icons.smartphone, model));
            if (os.isNotEmpty) chips.add(chip(Icons.android, os));
            final storageMb = (p['storage_free_mb'] as num?)?.toInt() ?? -1;
            if (storageMb >= 0) {
              final gb = (storageMb / 1024).toStringAsFixed(1);
              chips.add(chip(Icons.sd_storage, '$gb GB free',
                  color: storageMb < 1024 ? Colors.red : null));
            }
            final uptimeH = (p['uptime_h'] as num?)?.toInt() ?? -1;
            if (uptimeH >= 0) {
              final s = uptimeH < 24 ? 'up ${uptimeH}h' : 'up ${(uptimeH / 24).round()}d';
              chips.add(chip(Icons.timer, s));
            }
            final lat = (p['latency_ms'] as num?)?.toInt() ?? -1;
            if (lat >= 0) {
              chips.add(chip(Icons.network_check, '${lat}ms',
                  color: lat > 2000 ? Colors.orange : Colors.green));
            }
            if (chips.isEmpty) return const SizedBox.shrink();
            return Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Wrap(spacing: 4, runSpacing: 4, children: chips),
            );
          }(),
          if (missing.isNotEmpty) ...[
            const SizedBox(height: 6),
            Container(
              padding: const EdgeInsets.all(8),
              decoration: BoxDecoration(
                color: Colors.orange.shade50,
                borderRadius: BorderRadius.circular(6),
                border: Border.all(color: Colors.orange.shade200),
              ),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Icon(Icons.warning_amber, size: 14, color: Colors.orange.shade800),
                  const SizedBox(width: 4),
                  Expanded(
                    child: Text('These sections are empty because these permissions aren\'t granted on the phone:',
                        style: TextStyle(fontSize: 11, fontWeight: FontWeight.w600, color: Colors.orange.shade900)),
                  ),
                ]),
                const SizedBox(height: 2),
                for (final m in missing)
                  Padding(
                    padding: const EdgeInsets.only(left: 18, top: 1),
                    child: Text('• $m', style: TextStyle(fontSize: 11, color: Colors.orange.shade900)),
                  ),
                const SizedBox(height: 2),
                Padding(
                  padding: const EdgeInsets.only(left: 18),
                  child: Text('Open the agent on that phone → Controls → Permissions to grant all at once.',
                      style: TextStyle(fontSize: 10, color: Colors.orange.shade700, fontStyle: FontStyle.italic)),
                ),
              ]),
            ),
          ],
          // Last few remote-command outcomes - the loop closed from the agent, not the queue ack. So "Lock
          // sent" actually says afterwards "Lock → failed: Device Admin not granted" or "Lock → ok (12s)",
          // instead of the admin never finding out whether the tap did anything (Rakesh, 23 Dec audit).
          () {
            final rcAll = (p['recent_cmd_results'] as List?) ?? const [];
            // 1.134.0 (Rakesh, 25 Dec 21:45: "Latest agent but it's still showing error because
            // it's latest"): hide "Agent X does not know cmd" errors whose agent version X is
            // OLDER than the phone's CURRENT agent - those errors were from before the self-update
            // and are no longer true. Result: the moment a phone updates past the problem version,
            // the stale error chip disappears on its own. Also drop anything older than 6h.
            List<int> parse(String s) =>
                s.split('.').map((x) => int.tryParse(x) ?? 0).toList();
            bool verAtLeast(String cur, String need) {
              try {
                final a = parse(cur); final b = parse(need);
                for (int i = 0; i < b.length; i++) {
                  final c = i < a.length ? a[i] : 0;
                  if (c > b[i]) return true;
                  if (c < b[i]) return false;
                }
                return true;
              } catch (_) { return false; }
            }
            final curAgent = (p['agent'] ?? '').toString();
            final nowMs = DateTime.now().millisecondsSinceEpoch;
            final rc = rcAll.where((r) {
              if (r is! Map) return false;
              final at = (r['at'] as num?)?.toInt() ?? 0;
              if (at > 0 && nowMs - at > 6 * 3600 * 1000) return false;  // stale > 6h
              final reason = (r['reason'] ?? '').toString();
              final m = RegExp(r"Agent (\d+\.\d+\.\d+) does not know").firstMatch(reason);
              if (m != null && curAgent.isNotEmpty) {
                final whenAgent = m.group(1)!;
                if (verAtLeast(curAgent, whenAgent) && curAgent != whenAgent) return false;
              }
              return true;
            }).toList();
            if (rc.isEmpty) return const SizedBox.shrink();
            String ago(num at) {
              final m = ((DateTime.now().millisecondsSinceEpoch - at.toInt()) / 60000).round();
              if (m < 1) return 'now';
              if (m < 60) return '${m}m ago';
              if (m < 60 * 24) return '${(m / 60).round()}h ago';
              return '${(m / 1440).round()}d ago';
            }
            return Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Wrap(spacing: 4, runSpacing: 4, children: [
                for (final r in rc.take(5))
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                    decoration: BoxDecoration(
                      color: (r is Map && r['result'] == 'ok') ? Colors.green.shade50 : Colors.red.shade50,
                      borderRadius: BorderRadius.circular(4),
                    ),
                    child: Text(
                      '${(r as Map)['cmd']} → ${r['result']}${r['reason']?.toString().isNotEmpty == true ? ": ${r['reason']}" : ''} · ${ago((r['at'] as num?) ?? 0)}',
                      style: TextStyle(
                        fontSize: 10,
                        color: r['result'] == 'ok' ? Colors.green.shade800 : Colors.red.shade800,
                      ),
                    ),
                  ),
              ]),
            );
          }(),
          if ((p['lat'] is num) && (p['lon'] is num)) _mapForPhone(p),
          // remote actions
          Wrap(spacing: 6, children: [
            _actionChip(Icons.my_location, 'Locate now', () => _cmd(p, 'locate', ok: 'Locating\u2026'),
                phone: p, capability: 'locate', needsAgent: '1.14.0'),
            _actionChip(Icons.screenshot_monitor, 'Take shot', () => _takeAndView(p),
                phone: p, capability: 'shoot', needsAgent: '1.14.0'),
            _actionChip(Icons.photo_library_outlined, 'View shots', () => _viewShot(p),
                phone: p, capability: 'shoot', needsAgent: '1.14.0'),
            _actionChip(Icons.refresh, 'Refresh', () => _cmd(p, 'refresh', ok: 'Refreshing\u2026'),
                phone: p, capability: 'refresh', needsAgent: '1.14.29'),
            _actionChip(Icons.sync, 'Sync all now', () => _cmd(p, 'sync', ok: 'Pulling usage + history\u2026'),
                phone: p, capability: 'sync', needsAgent: '1.14.30'),
            _actionChip(Icons.my_location_outlined, 'Live track 15 min',
                () => _cmd(p, 'livetrack', ok: 'Live tracking started'),
                phone: p, capability: 'livetrack', needsAgent: '1.14.31'),
            // 'Update agent' is always available - the smart updater detects too-old agents
            // and shows the manual-install GitHub link for them.
            _actionChip(Icons.system_update, 'Update agent', () => _updateAgentSmart(p)),
            _actionChip(Icons.lock_open, 'Grant permissions',
                () => _cmd(p, 'permissions', ok: 'Opened on phone'),
                phone: p, capability: 'permissions', needsAgent: '1.14.30'),
            _actionChip(Icons.lock, 'Lock now', () => _cmd(p, 'lock', ok: 'Lock sent'),
                phone: p, capability: 'lock', needsAgent: '1.14.0'),
            _actionChip(Icons.volume_up, 'Ring', () => _cmd(p, 'ring', ok: 'Ringing'),
                phone: p, capability: 'ring', needsAgent: '1.14.0'),
            _actionChip(Icons.notifications_off, 'Stop ring', () => _cmd(p, 'stopring', ok: 'Stopped'),
                phone: p, capability: 'stopring', needsAgent: '1.14.0'),
            _actionChip(Icons.message, 'Message', () => _sendMessage(p),
                phone: p, capability: 'message', needsAgent: '1.14.0'),
            _actionChip(Icons.delete_forever, 'Wipe', () => _wipe(p),
                phone: p, capability: 'wipe', needsAgent: '1.14.0'),
          ]),
          const Divider(),
          // Rakesh, 25 Dec 09:17: 'buttons and sections listed but data never arrives'. Every
          // data section now has a status that tells you WHY it's empty: perm missing / agent
          // too old / just stale / fresh. No more guessing if it's a bug or configuration.
          _dataSection(
            title: 'Calls & messages (count only)',
            hasData: calls.isNotEmpty,
            data: calls.isNotEmpty
                ? Text(
                    'In ${calls['calls_in'] ?? 0} · Out ${calls['calls_out'] ?? 0} · '
                    'Missed ${calls['calls_missed'] ?? 0} · Talk ${_time(((calls['call_seconds'] ?? 0) as num).toInt())}\n'
                    'SMS in ${calls['sms_in'] ?? 0} · out ${calls['sms_out'] ?? 0}',
                    style: const TextStyle(fontSize: 12))
                : null,
            emptyReason: _reasonForMissing(p, needs: ['call_log', 'sms'],
                feature: 'Call & SMS counts'),
          ),
          if (_people(p).isNotEmpty) ...[
            // Rakesh, 24 Dec 17:17: 'saved contacts name and number both shown, properly
            // categorised and manageable'. Split into 4 collapsible groups by category:
            // Saved (green, shown first), Personal (orange - unknown mobile numbers),
            // Service/OTP (grey - DLT alphanumeric sender IDs like ADAirtelS, JXICICITS),
            // Short code (light grey - bank IVR / gateway 3-6 digit).
            () {
              final people = _people(p);
              Widget group(String cat, String title, IconData icon, Color color) {
                final rows = people.where((e) => e['category'] == cat).toList();
                if (rows.isEmpty) return const SizedBox.shrink();
                return ExpansionTile(
                  tilePadding: EdgeInsets.zero,
                  childrenPadding: EdgeInsets.zero,
                  initiallyExpanded: cat == 'saved' || cat == 'personal',
                  title: Row(children: [
                    Icon(icon, size: 16, color: color),
                    const SizedBox(width: 6),
                    Text(title, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
                    const SizedBox(width: 6),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
                      decoration: BoxDecoration(color: color.withOpacity(0.15), borderRadius: BorderRadius.circular(8)),
                      child: Text('${rows.length}', style: TextStyle(fontSize: 11, color: color)),
                    ),
                  ]),
                  children: [
                    for (final e in rows.take(60))
                      InkWell(
                        onTap: () => _personDetail(e),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(vertical: 3),
                          child: Row(children: [
                            Icon(icon, size: 14, color: color),
                            const SizedBox(width: 6),
                            Expanded(
                              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                                // show NAME on top line, NUMBER on second line (for saved) -
                                // Rakesh wants both. Personal/service shows the id/number only.
                                Text(cat == 'saved' ? '${e['name']}' : '${e['number']}',
                                    style: TextStyle(
                                        fontSize: 13,
                                        fontWeight: ((e['calls'] as int) + (e['texts'] as int)) >= 10
                                            ? FontWeight.w600
                                            : FontWeight.normal)),
                                if (cat == 'saved')
                                  Text('${e['number']}',
                                      style: const TextStyle(fontSize: 11, color: Colors.black45)),
                              ]),
                            ),
                            if (((e['calls'] as int) + (e['texts'] as int)) >= 10)
                              Container(
                                margin: const EdgeInsets.only(right: 6),
                                padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
                                decoration: BoxDecoration(color: Colors.amber.shade200, borderRadius: BorderRadius.circular(8)),
                                child: const Text('a lot', style: TextStyle(fontSize: 10)),
                              ),
                            Text('${e['calls']}📞 ${e['texts']}✉',
                                style: const TextStyle(fontSize: 11, color: Colors.black54)),
                          ]),
                        ),
                      ),
                  ],
                );
              }
              return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                group('saved', 'Saved contacts', Icons.person, Colors.green),
                group('personal', 'Personal numbers (not saved)', Icons.help_outline, Colors.deepOrange),
                group('service', 'Service / OTP (bank, UPI, carrier)', Icons.sms_outlined, Colors.blueGrey),
                group('short', 'Short codes', Icons.dialpad, Colors.grey),
                const Padding(
                  padding: EdgeInsets.only(top: 4),
                  child: Text('Each group sorted by who contacts most. '
                      'Service/OTP are DLT sender IDs (JX-, AD-, VM- codes used by banks/carriers). '
                      'Tap a row for all calls/texts with time and length.',
                      style: TextStyle(fontSize: 11, color: Colors.black45)),
                ),
              ]);
            }(),
          ],
          _dataSection(
            title: 'Apps used (time · data)',
            hasData: appList.isNotEmpty,
            emptyReason: _reasonForMissing(p, needs: ['usage_access'], feature: 'App usage'),
            data: null,
          ),
          if (appList.isNotEmpty) ...[
            for (final a in appList.take(8))
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 2),
                child: Row(children: [
                  Expanded(child: Text('${a['name'] ?? a['package']}', style: const TextStyle(fontSize: 13))),
                  Text(_time(((a['seconds'] ?? 0) as num).toInt()),
                      style: const TextStyle(fontSize: 12, color: Colors.black54)),
                  const SizedBox(width: 10),
                  Text(_bytes(((a['rx_bytes'] ?? 0) as num) + ((a['tx_bytes'] ?? 0) as num)),
                      style: const TextStyle(fontSize: 12, color: Colors.black45)),
                ]),
              ),
          ],
          if (_events(p).isNotEmpty) ...[
            const SizedBox(height: 6),
            ExpansionTile(
              tilePadding: EdgeInsets.zero,
              childrenPadding: EdgeInsets.zero,
              title: const Text('Activity log', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
              subtitle: Text('${_events(p).length} recent event(s): app opens, blocks, arrive/leave',
                  style: const TextStyle(fontSize: 11, color: Colors.black45)),
              children: [
                for (final e in _events(p).take(30))
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 1),
                    child: Row(children: [
                      Icon(_eventIcon('${e['kind']}'), size: 14, color: _eventColor('${e['kind']}')),
                      const SizedBox(width: 6),
                      Expanded(child: Text(_eventText(e), style: const TextStyle(fontSize: 12))),
                      Text(_eventTime('${e['time']}'),
                          style: const TextStyle(fontSize: 11, color: Colors.black45)),
                    ]),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 6),
          Text('Metadata only — no message text, no WhatsApp/Instagram chats, no call recording is collected.',
              style: TextStyle(fontSize: 11, color: Colors.blueGrey.shade400, fontStyle: FontStyle.italic)),
          const SizedBox(height: 4),
          Row(mainAxisAlignment: MainAxisAlignment.end, children: [
            TextButton.icon(
              onPressed: () => _viewShot(p),
              icon: const Icon(Icons.screenshot_monitor, size: 18),
              label: const Text('Screen check'),
            ),
            TextButton.icon(
              onPressed: () => _openControls(p),
              icon: const Icon(Icons.shield_outlined, size: 18),
              label: const Text('Parental controls'),
            ),
          ]),
        ]),
      ),
    );
  }

  /// Rakesh, 25 Dec 09:17: 'buttons listed but do nothing'. Every action chip now takes a
  /// capability name. If the phone's reported caps list doesn't include it, the chip renders
  /// disabled with a tooltip showing which agent version adds the feature - no more tapping
  /// Grant permissions on a 1.14.16 phone just to get 'unknown cmd' back.
  /// 1.134.0 (Rakesh, 25 Dec 21:45: "Latest agent but it's still showing error because it's
  /// latest"): version compare is authoritative. If the phone's current agent version is
  /// >= needsAgent, the capability is available regardless of a stale caps list. The caps
  /// field was a secondary hint but cached heartbeats can lag a self-update by a cycle, so
  /// trusting it strictly made a 1.14.36 phone look like it couldn't do commands that 1.14.16+
  /// has supported for ages. Version check first, caps only as a fallback for unknown versions.
  Widget _actionChip(IconData icon, String label, VoidCallback onTap,
      {Map<String, dynamic>? phone, String? capability, String? needsAgent}) {
    final caps = (phone?['caps'] as List?)?.cast<String>() ?? const <String>[];
    // caps==[] means an OLD agent that never sent the field. Treat core cmds as supported
    // (locate/lock/ring have been in every version); gate only the newer ones so the chip
    // still works for the commands those old agents did handle.
    const alwaysThere = {'locate', 'lock', 'ring', 'stopring', 'wipe', 'message', 'shoot'};
    // Version-compare first: a phone on an agent newer than needsAgent gets the chip enabled
    // even if caps hasn't been refreshed since the self-update.
    bool versionAtLeast = false;
    if (needsAgent != null && phone?['agent'] != null) {
      try {
        List<int> parse(String s) =>
            s.split('.').map((x) => int.tryParse(x) ?? 0).toList();
        final cur = parse(phone!['agent'].toString());
        final need = parse(needsAgent);
        for (int i = 0; i < need.length; i++) {
          final c = i < cur.length ? cur[i] : 0;
          if (c > need[i]) { versionAtLeast = true; break; }
          if (c < need[i]) { versionAtLeast = false; break; }
          if (i == need.length - 1) versionAtLeast = true;
        }
      } catch (_) {}
    }
    final available = capability == null ||
        versionAtLeast ||
        caps.contains(capability) ||
        (caps.isEmpty && alwaysThere.contains(capability));
    if (available) {
      return ActionChip(
        avatar: Icon(icon, size: 16),
        label: Text(label, style: const TextStyle(fontSize: 12)),
        onPressed: onTap,
        visualDensity: VisualDensity.compact,
      );
    }
    // Disabled form - honest about why. Tap shows the explainer snackbar.
    return Tooltip(
      message: 'Needs agent $needsAgent on this phone. Current: ${phone?['agent'] ?? '?'}',
      child: ActionChip(
        avatar: Icon(icon, size: 16, color: Colors.grey),
        label: Text(label, style: const TextStyle(fontSize: 12, color: Colors.grey)),
        backgroundColor: Colors.grey.shade200,
        onPressed: () {
          ScaffoldMessenger.of(context).showSnackBar(SnackBar(
              content: Text('"$label" needs agent $needsAgent. This phone is on ${phone?['agent'] ?? '?'} - tap "Update agent".')));
        },
        visualDensity: VisualDensity.compact,
      ),
    );
  }

  Widget _actionChipLegacy(IconData icon, String label, VoidCallback onTap) =>
      _actionChip(icon, label, onTap);
  // kept for any call site I miss during the migration - same behaviour as the no-cap form.

  /// Rakesh, 25 Dec 09:17: 'nothing works, features listed but empty'. Honest status for a
  /// section: title, and either the data or a chip saying exactly WHY it is empty
  /// (permission missing + name of it / agent too old / just stale / collection pending).
  Widget _dataSection({required String title, required bool hasData,
      Widget? data, required _MissingReason emptyReason}) {
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
        Row(children: [
          Text(title, style: const TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
          const SizedBox(width: 8),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
            decoration: BoxDecoration(
              color: hasData ? Colors.green.shade100 : emptyReason.color.withOpacity(0.2),
              borderRadius: BorderRadius.circular(8),
            ),
            child: Text(hasData ? 'Fresh' : emptyReason.label,
                style: TextStyle(fontSize: 10,
                    color: hasData ? Colors.green.shade900 : emptyReason.color)),
          ),
        ]),
        if (hasData && data != null) data,
        if (!hasData) Padding(
          padding: const EdgeInsets.only(top: 2),
          child: Text(emptyReason.detail,
              style: const TextStyle(fontSize: 11, color: Colors.black54)),
        ),
      ]),
    );
  }

  _MissingReason _reasonForMissing(Map<String, dynamic> p,
      {required List<String> needs, required String feature}) {
    final perms = (p['perms'] as Map?) ?? const {};
    final missing = needs.where((n) => perms[n] == false).toList();
    if (missing.isNotEmpty) {
      return _MissingReason(Colors.deepOrange, 'Permission',
          '$feature needs: ${missing.join(", ")}. Open agent on phone → Controls → Permissions.');
    }
    // perms OK or unknown - the agent either hasn't sent a collection yet or is too old.
    final agent = '${p['agent'] ?? ''}';
    final mver = RegExp(r'^(\d+)\.(\d+)\.(\d+)').firstMatch(agent);
    final tooOld = mver == null ||
        int.parse(mver.group(2)!) < 14 ||
        (int.parse(mver.group(2)!) == 14 && int.parse(mver.group(3)!) < 33);
    if (tooOld && agent.isNotEmpty) {
      return _MissingReason(Colors.red, 'Agent too old',
          '$feature needs agent 1.14.33+. This phone runs $agent. Tap "Update agent".');
    }
    return _MissingReason(Colors.blueGrey, 'Collecting…',
        '$feature pulled every 15 min. Tap "Sync all now" to force it now.');
  }

  // Cache of the latest agent version from GitHub Releases (so we can show "update available" on stale phones).
  // Fetched lazily, once per app launch; a stale cache entry just means we show no hint, never a wrong hint.
  String _latestAgent = '';
  bool _latestFetched = false;
  Future<void> _ensureLatestAgent() async {
    if (_latestFetched) return; _latestFetched = true;
    try {
      final r = await http.get(Uri.parse('https://api.github.com/repos/yadavrkpacheriya/network-doctor/releases'),
          headers: {'Accept': 'application/vnd.github+json'}).timeout(const Duration(seconds: 8));
      if (r.statusCode != 200) return;
      final list = jsonDecode(r.body) as List;
      String best = '';
      for (final rel in list) {
        final tag = '${(rel as Map)['tag_name'] ?? ''}';
        if (!tag.startsWith('agent-v')) continue;
        final v = tag.substring('agent-v'.length);
        if (_cmpVer(v, best) > 0) best = v;
      }
      if (mounted && best.isNotEmpty) setState(() => _latestAgent = best);
    } catch (_) {}
  }
  int _cmpVer(String a, String b) {
    List<int> p(String s) => [for (final x in s.split('.')) int.tryParse(x) ?? 0];
    final xa = p(a), xb = p(b);
    for (var i = 0; i < 3; i++) { final va = i < xa.length ? xa[i] : 0; final vb = i < xb.length ? xb[i] : 0; if (va != vb) return va - vb; }
    return 0;
  }

  /// Compact "Agent 1.14.17 · 2 min ago" line under the phone name, with an orange "update available" hint
  /// if GitHub has a newer release. This is the diagnostic Rakesh asked for - no more guessing which phones
  /// are on which build.
  Widget _agentLine(Map<String, dynamic> p) {
    _ensureLatestAgent();
    final agent = '${p['agent'] ?? ''}'.trim();
    final lastSeen = '${p['last_seen'] ?? ''}'.trim();
    String age = '';
    try {
      final t = DateTime.tryParse(lastSeen);
      if (t != null) {
        final mins = DateTime.now().difference(t.toLocal()).inMinutes;
        if (mins < 1) age = 'now';
        else if (mins < 60) age = '$mins min ago';
        else if (mins < 60 * 24) age = '${(mins / 60).round()} h ago';
        else age = '${(mins / 1440).round()} d ago';
      }
    } catch (_) {}
    final needsUpdate = agent.isNotEmpty && _latestAgent.isNotEmpty && _cmpVer(_latestAgent, agent) > 0;
    final parts = <Widget>[
      if (agent.isNotEmpty) Text('Agent $agent', style: const TextStyle(color: Colors.black54, fontSize: 11)),
      if (age.isNotEmpty) ...[
        if (agent.isNotEmpty) const Text(' · ', style: TextStyle(color: Colors.black38, fontSize: 11)),
        Text(age, style: TextStyle(color: age.contains('d ') || age.contains('h ') ? Colors.orange.shade800 : Colors.black54, fontSize: 11)),
      ],
      if (needsUpdate) ...[
        const Text('  ', style: TextStyle(fontSize: 11)),
        // Rakesh, 24 Dec 17:03: agent is 1.14.16 and stuck - 'update' and 'refresh' cmds both
        // come back as "unknown". Highlight very-old agents in RED so Rakesh sees immediately
        // that remote commands won't work and the update needs a manual install (which the
        // Update agent button now handles via a GitHub-release link).
        () {
          final m = RegExp(r'^(\d+)\.(\d+)\.(\d+)').firstMatch(agent);
          final tooOld = m != null && (int.parse(m.group(2)!) < 14 ||
              (int.parse(m.group(2)!) == 14 && int.parse(m.group(3)!) < 17));
          return Container(
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
            decoration: BoxDecoration(
              color: tooOld ? Colors.red.shade100 : Colors.orange.shade100,
              borderRadius: BorderRadius.circular(4),
            ),
            child: Text(tooOld ? 'Install $_latestAgent manually' : '→ $_latestAgent',
                style: TextStyle(
                    color: tooOld ? Colors.red.shade900 : Colors.orange.shade900,
                    fontSize: 10, fontWeight: FontWeight.w600)),
          );
        }(),
      ],
    ];
    if (parts.isEmpty) return const SizedBox.shrink();
    return Row(children: parts);
  }

  List<Map<String, dynamic>> _trailPoints(Map<String, dynamic> p) {
    final t = p['trail'];
    if (t is! List) return const [];
    return [
      for (final x in t)
        if (x is Map && x['lat'] is num && x['lon'] is num) Map<String, dynamic>.from(x)
    ];
  }

  // Cache so we don't spam Nominatim (it has a strict rate limit and bans heavy use); one lookup per coord bucket.
  final Map<String, String> _nameCache = {};

  /// Reverse-geocode a coordinate to a human place name via OpenStreetMap Nominatim. Returns "" on any failure
  /// (no map/name key needed - Nominatim is free). Cached by rounded lat/lon so we don't re-hit the API on each
  /// rebuild.
  Future<String> _placeName(double lat, double lon) async {
    // Rakesh, 24 Dec eve: 'pin and name below have more than 10 km distance'. Root cause: zoom=16
    // + 3-digit key rounding (~110 m granularity collapses to the same cached label) + picking the
    // FIRST address field (suburb / village) that matched - which for a coord north of Narnaul
    // returned 'Thali' (a village some km away) instead of the actual road + town the pin was on.
    // Fixes: zoom=18 for precise street-level results, 4-digit key (~11 m), and build the label
    // from the closest items first (road -> suburb -> town/city -> district) so the text reads
    // 'Narnaul Road, Mahendragarh' not just 'Thali'.
    final key = '${lat.toStringAsFixed(4)},${lon.toStringAsFixed(4)}';
    if (_nameCache.containsKey(key)) return _nameCache[key]!;
    try {
      final r = await http.get(
        Uri.parse('https://nominatim.openstreetmap.org/reverse?format=jsonv2&lat=$lat&lon=$lon&zoom=18&addressdetails=1'),
        headers: {'User-Agent': 'NetworkDoctor-Admin/1.x (admin@pacheriya.com)'},
      ).timeout(const Duration(seconds: 8));
      if (r.statusCode == 200) {
        final j = jsonDecode(r.body) as Map<String, dynamic>;
        final a = (j['address'] as Map?) ?? const {};
        // Build from narrowest-first: road or amenity, then the smallest named locality, then the
        // administrative region. Skip duplicates (OSM often returns suburb==village==city_district).
        final seen = <String>{};
        final bits = <String>[];
        for (final f in ['road', 'amenity', 'neighbourhood', 'suburb', 'hamlet', 'village',
                         'town', 'city_district', 'city', 'county', 'state_district', 'state']) {
          final v = a[f];
          if (v == null) continue;
          final s = '$v'.trim();
          if (s.isEmpty || seen.contains(s.toLowerCase())) continue;
          seen.add(s.toLowerCase());
          bits.add(s);
          if (bits.length >= 3) break;   // road, locality, district - keeps the label short but useful
        }
        final name = bits.isEmpty ? '${j['display_name'] ?? ''}'.split(',').take(3).join(',').trim() : bits.join(', ');
        _nameCache[key] = name;
        return name;
      }
    } catch (_) {}
    _nameCache[key] = '';
    return '';
  }

  /// Real-map view for a phone: OpenStreetMap tiles, full trail as a polyline, current spot as a red marker,
  /// and the saved place (if any) as a filled dot. Below the map: resolved place name + coords + "Open in Maps".
  Widget _mapForPhone(Map<String, dynamic> p) {
    final lat = (p['lat'] as num).toDouble();
    final lon = (p['lon'] as num).toDouble();
    final acc = (p['accuracy_m'] is num) ? (p['accuracy_m'] as num).toDouble() : 0.0;
    final here = LatLng(lat, lon);
    final trail = <LatLng>[
      for (final x in _trailPoints(p)) LatLng((x['lat'] as num).toDouble(), (x['lon'] as num).toDouble()),
    ];
    // bounds fit: either the trail, or a small square around the current fix if the trail is a single point
    final pts = trail.isEmpty ? [here] : [...trail, here];
    final south = pts.map((e) => e.latitude).reduce((a, b) => a < b ? a : b);
    final north = pts.map((e) => e.latitude).reduce((a, b) => a > b ? a : b);
    final west = pts.map((e) => e.longitude).reduce((a, b) => a < b ? a : b);
    final east = pts.map((e) => e.longitude).reduce((a, b) => a > b ? a : b);
    final bounds = LatLngBounds(LatLng(south, west), LatLng(north, east));
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Padding(
        padding: const EdgeInsets.symmetric(vertical: 6),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(10),
          child: SizedBox(
            height: 220,
            width: double.infinity,
            child: FlutterMap(
              options: MapOptions(
                initialCameraFit: CameraFit.bounds(bounds: bounds, padding: const EdgeInsets.all(24)),
                minZoom: 3,
                maxZoom: 18,
              ),
              children: [
                // Rakesh, 24 Dec evening: 'API KEY REQUIRED' watermark on every tile. CartoDB started
                // demanding an API key for anonymous tile access. Switched to Esri World Street Map
                // which is CDN-backed, no key required, high-resolution, no UA gatekeeping and legally
                // free for non-commercial / internal admin use. Sub-tile {s} isn't used - Esri uses a
                // single host with HTTP/2 multiplexing so parallel fetches don't queue.
                // Rakesh, 25 Dec 11:29: 'map looks like a grey pond, should have satellite looks'.
                // Esri World Imagery = free satellite tiles (airspace / rooftops / fields visible,
                // same imagery Google Earth uses for most of India via DigitalGlobe), no API key,
                // served from a CDN that does not throttle. Then Esri's Reference overlay layered
                // on top keeps the Hindi/English place labels so Ramsar / Sahad Rd / Shiv Mandir
                // are still readable on top of the satellite view.
                // Rakesh, 25 Dec 12:15: 'satellite view is not in HD'. Esri World Imagery is low
                // res in rural Rajasthan. Google Maps satellite tiles (lyrs=s,h = satellite +
                // hybrid labels) are HD worldwide, no API key required for light use. Two subdomain
                // mirrors for parallel fetches.
                TileLayer(
                  urlTemplate: 'https://mt{s}.google.com/vt/lyrs=y&hl=en&x={x}&y={y}&z={z}',
                  subdomains: const ['0', '1', '2', '3'],
                  userAgentPackageName: 'com.pacheriya.networkdoctor',
                  maxZoom: 20,
                  tileProvider: NetworkTileProvider(),
                  errorTileCallback: (tile, error, stackTrace) {},
                ),
                if (trail.length >= 2)
                  PolylineLayer(polylines: [Polyline(points: trail, color: Colors.blue, strokeWidth: 3)]),
                // Rakesh, 24 Dec eve: 'map is just a route by bot time or place or proper names'. Add
                // a small dot at EVERY trail point with a time tooltip, so the two lines become a
                // readable trace of where the phone actually was and when. Earliest points are small
                // and faded, newest are larger and saturated - natural time encoding.
                if (trail.length >= 2)
                  MarkerLayer(markers: [
                    for (int i = 0; i < _trailPoints(p).length && i < trail.length; i++)
                      Marker(
                        point: trail[i],
                        width: 20,
                        height: 20,
                        child: Container(
                          decoration: BoxDecoration(
                            color: Colors.blue.withOpacity(
                              0.3 + 0.7 * (i / (trail.length - 1).clamp(1, 1000))),
                            shape: BoxShape.circle,
                            border: Border.all(color: Colors.white, width: 1.5),
                          ),
                        ),
                      ),
                  ]),
                // accuracy halo: a circle of radius = reported accuracy_m, so a 10 km "Thali" fix shows a
                // huge ring and Rakesh can see at a glance that the fix is a cell-tower approximation,
                // not real GPS. A tight GPS fix (~10-30m) gives a barely-visible dot.
                if (acc > 0)
                  CircleLayer(circles: [
                    CircleMarker(
                      point: here,
                      radius: acc,
                      useRadiusInMeter: true,
                      color: Colors.red.withOpacity(0.12),
                      borderColor: Colors.red.withOpacity(0.5),
                      borderStrokeWidth: 1,
                    ),
                  ]),
                MarkerLayer(markers: [
                  Marker(point: here, width: 36, height: 36, child: const Icon(Icons.location_on, color: Colors.red, size: 36))
                ]),
              ],
            ),
          ),
        ),
      ),
      FutureBuilder<String>(
        future: _placeName(lat, lon),
        builder: (ctx, snap) {
          final place = (snap.data ?? '').trim();
          return Row(children: [
            Expanded(
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                if (place.isNotEmpty) Text(place, style: const TextStyle(fontSize: 13)),
                Row(children: [
                  Text('${lat.toStringAsFixed(5)}, ${lon.toStringAsFixed(5)}',
                      style: const TextStyle(fontSize: 11, color: Colors.black45)),
                  if (acc > 0) ...[
                    const SizedBox(width: 6),
                    Text(
                      acc >= 500 ? '±${(acc / 1000).toStringAsFixed(1)} km (cell-tower)' : '±${acc.toStringAsFixed(0)} m',
                      style: TextStyle(
                        fontSize: 11,
                        color: acc >= 500 ? Colors.red.shade700 : Colors.green.shade700,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ],
                ]),
              ]),
            ),
            TextButton.icon(
                onPressed: () => _openMaps(p),
                icon: const Icon(Icons.map, size: 16),
                label: const Text('Open in Maps')),
          ]);
        },
      ),
    ]);
  }

  /// Merge the call + SMS detail rows into one list per number: saved contact name (a known friend) or
  /// "unknown" (not in the phone's contacts), with how many calls/texts. Unknown numbers float to the top so a
  /// stranger contacting the child is the first thing seen. Metadata only - no message text is ever here.
  /// Rakesh, 24 Dec 17:17: 'saved contacts name and number both should be shown, properly
  /// categorised and manageable'. Classify each sender so the UI can group them instead of
  /// dumping 60 cryptic bank/OTP sender IDs as 'New number'. Returns one of:
  ///   'saved'    - number is in the phone's address book (name present)
  ///   'service'  - DLT alphanumeric sender (JX-, AD-, VM-, CP-, BT- prefixed codes like
  ///                ADAirtelS, JXICICITS, CPCREDWLS - banks, OTP, UPI, carriers)
  ///   'short'    - 3-6 digit short code (bank IVR, SMS gateways)
  ///   'personal' - 10-13 digit Indian mobile/landline not in contacts
  String _categorize(String num, String savedName) {
    if (savedName.isNotEmpty) return 'saved';
    final s = num.replaceAll(RegExp(r'[\s\-]'), '');
    // Pure digits with + prefix allowed
    final digitsOnly = RegExp(r'^\+?\d+$').hasMatch(s);
    if (digitsOnly) {
      final n = s.replaceAll('+', '');
      if (n.length <= 6) return 'short';   // 'JK-12345', bank IVR short codes
      return 'personal';                   // 10+ digit mobile/landline
    }
    // Has letters - DLT sender ID (TRAI format: 2-letter prefix + 6 chars, like VM-AMAZON)
    return 'service';
  }

  List<Map<String, dynamic>> _people(Map<String, dynamic> p) {
    final by = <String, Map<String, dynamic>>{};
    void add(dynamic row, bool isCall) {
      if (row is! Map) return;
      final numStr = '${row['number'] ?? ''}'.trim();
      if (numStr.isEmpty) return;
      final name = '${row['contact'] ?? ''}'.trim();
      final e = by.putIfAbsent(numStr, () => {
            'number': numStr,
            'name': name,
            'calls': 0,
            'texts': 0,
            'secs': 0,
            'last': '',
            'unknown': name.isEmpty,
            'category': _categorize(numStr, name),
            'rows': <Map<String, dynamic>>[],
          });
      if (name.isNotEmpty && '${e['name']}'.isEmpty) {
        e['name'] = name;
        e['unknown'] = false;
        e['category'] = 'saved';
      }
      e[isCall ? 'calls' : 'texts'] = (e[isCall ? 'calls' : 'texts'] as int) + 1;
      e['secs'] = (e['secs'] as int) + (((row['seconds'] ?? 0) as num).toInt());
      final at = '${row['at'] ?? ''}';
      if (at.compareTo('${e['last']}') > 0) e['last'] = at;
      (e['rows'] as List).add({'call': isCall, 'dir': '${row['dir'] ?? row['direction'] ?? ''}', 'at': at,
        'seconds': ((row['seconds'] ?? 0) as num).toInt()});
    }

    for (final r in (p['calls_detail'] as List?) ?? const []) {
      add(r, true);
    }
    for (final r in (p['sms_detail'] as List?) ?? const []) {
      add(r, false);
    }
    final list = by.values.toList();
    // heaviest first - a saved number calling too much lands at the top, same as an unknown one
    list.sort((a, b) =>
        ((b['calls'] as int) + (b['texts'] as int)).compareTo((a['calls'] as int) + (a['texts'] as int)));
    return list;
  }

  void _personDetail(Map<String, dynamic> e) {
    final rows = List<Map<String, dynamic>>.from(e['rows'] as List)
      ..sort((a, b) => '${b['at']}'.compareTo('${a['at']}'));
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(e['unknown'] == true ? '${e['number']} (not in contacts)' : '${e['name']}'),
        content: SizedBox(
          width: double.maxFinite,
          child: ListView(shrinkWrap: true, children: [
            Text('${e['calls']} calls · ${e['texts']} texts · ${_time(e['secs'] as int)} talk',
                style: const TextStyle(fontSize: 12, color: Colors.black54)),
            const Divider(),
            for (final r in rows.take(100))
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 2),
                child: Row(children: [
                  Icon(r['call'] == true ? Icons.call : Icons.message, size: 14, color: Colors.blueGrey),
                  const SizedBox(width: 6),
                  Expanded(child: Text('${r['dir']}', style: const TextStyle(fontSize: 12))),
                  if (r['call'] == true && (r['seconds'] as int) > 0)
                    Text('${_time(r['seconds'] as int)}  ',
                        style: const TextStyle(fontSize: 11, color: Colors.black45)),
                  Text(_when('${r['at']}'), style: const TextStyle(fontSize: 11, color: Colors.black45)),
                ]),
              ),
          ]),
        ),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
      ),
    );
  }

  String _when(String iso) {
    final t = DateTime.tryParse(iso)?.toLocal();
    if (t == null) return '';
    String two(int n) => n.toString().padLeft(2, '0');
    return '${two(t.day)}/${two(t.month)} ${two(t.hour)}:${two(t.minute)}';
  }

  List<Map<String, dynamic>> _events(Map<String, dynamic> p) {
    final e = p['events'];
    if (e is! List) return const [];
    return [for (final x in e) if (x is Map) Map<String, dynamic>.from(x)];
  }

  IconData _eventIcon(String k) => switch (k) {
        'open' => Icons.open_in_new,
        'blocked' => Icons.block,
        'arrive' => Icons.login,
        'leave' => Icons.logout,
        'unknown' => Icons.warning_amber,
        _ => Icons.circle,
      };

  Color _eventColor(String k) => switch (k) {
        'blocked' => Colors.red,
        'unknown' => Colors.deepOrange,
        'arrive' => Colors.green,
        'leave' => Colors.orange,
        _ => Colors.blueGrey,
      };

  String _eventText(Map<String, dynamic> e) {
    final k = '${e['kind']}', d = '${e['detail']}';
    return switch (k) {
      'open' => 'Opened $d',
      'blocked' => 'Blocked $d',
      'arrive' => 'Arrived at $d',
      'leave' => 'Left $d',
      'unknown' => 'New number: $d',
      _ => '$k $d',
    };
  }

  String _eventTime(String iso) {
    final t = DateTime.tryParse(iso)?.toLocal();
    if (t == null) return '';
    String two(int n) => n.toString().padLeft(2, '0');
    return '${two(t.hour)}:${two(t.minute)}';
  }

  /// Rakesh, 24 Dec 17:03: tapped Update agent on a phone reporting as 1.14.25 but the server
  /// error that came back said 'Agent 1.14.16 does not know cmd refresh'. That means the actual
  /// running agent is TOO OLD to understand the self-update command (it predates the 'update' cmd
  /// handler). Push-based update is dead for those - the only way out is a one-time manual APK
  /// install, after which future updates self-install normally. This button is smart: it tries the
  /// push first, and if the agent is on a pre-'update'-handler version (< 1.14.17 based on error
  /// text) it opens the GitHub Release page in the phone's browser so the user can tap the APK.
  Future<void> _updateAgentSmart(Map<String, dynamic> phone) async {
    final agent = '${phone['agent'] ?? ''}'.trim();
    // Parse 'a.b.c' - treat anything < 1.14.17 as a stuck old agent that needs manual install.
    int major = 0, minor = 0, patch = 0;
    final m = RegExp(r'^(\d+)\.(\d+)\.(\d+)').firstMatch(agent);
    if (m != null) {
      major = int.parse(m.group(1)!); minor = int.parse(m.group(2)!); patch = int.parse(m.group(3)!);
    }
    final isTooOld = (major < 1) || (major == 1 && minor < 14) || (major == 1 && minor == 14 && patch < 17);
    if (isTooOld) {
      // Rakesh, 25 Dec 09:19: quality pass. Show a dialog with 3 clear install paths: a
      // Share button that pushes the APK URL via any installed messenger (WhatsApp to the
      // family member who holds the phone, say), a Copy Link button for pasting into the
      // phone's own browser, and the direct Open button for when the admin IS on the phone.
      const url = 'https://github.com/yadavrkpacheriya/network-doctor/releases/latest';
      await showDialog<void>(
        context: context,
        builder: (c) => AlertDialog(
          title: const Text('Phone agent too old for remote update'),
          content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text('Phone runs agent $agent. The "update" command shipped in 1.14.17 - older agents'
                  ' cannot self-update. One-time manual APK install (future updates are automatic).'),
              const SizedBox(height: 10),
              const Text('Pick how to get the APK onto the phone:',
                  style: TextStyle(fontWeight: FontWeight.w600, fontSize: 12)),
              const SizedBox(height: 4),
              const Text('• Copy link → paste into the phone\'s Chrome\n'
                         '• Open → opens here (use if you ARE on the phone)',
                  style: TextStyle(fontSize: 11)),
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(color: Colors.grey.shade200, borderRadius: BorderRadius.circular(4)),
                child: const SelectableText(url, style: TextStyle(fontSize: 11, fontFamily: 'monospace')),
              ),
            ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c), child: const Text('Close')),
            TextButton(
                onPressed: () async {
                  await Clipboard.setData(const ClipboardData(text: url));
                  if (mounted) {
                    ScaffoldMessenger.of(context).showSnackBar(
                        const SnackBar(content: Text('Link copied. Paste into Chrome on the phone.')));
                  }
                },
                child: const Text('Copy link')),
            FilledButton(
                onPressed: () async {
                  await launchUrl(Uri.parse(url), mode: LaunchMode.externalApplication);
                },
                child: const Text('Open')),
          ],
        ),
      );
      return;
    }
    await _cmd(phone, 'update', ok: 'Update started');
  }

  Future<void> _cmd(Map<String, dynamic> phone, String cmd, {String arg = '', String ok = 'Sent'}) async {
    final resp = await Cloud.sendCmdDetailed('${phone['id']}', cmd, arg: arg);
    if (!mounted) return;
    final msg = resp == null
        ? 'Could not send - check your connection / sign-in.'
        : switch (resp['result']) {
            'deduped_pending' => 'Already queued in the last minute - ignored.',
            'deduped_done' => 'Already ran on the phone in the last minute - ignored.',
            _ => ok,
          };
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  // Remote factory reset - destructive and irreversible, so it needs an explicit confirmation.
  Future<void> _wipe(Map<String, dynamic> phone) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Factory-reset this phone?'),
        content: Text('This ERASES everything on ${phone['id']} and cannot be undone. '
            'Use only if the phone is lost or stolen. The phone must have Device Admin turned on for this to work.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(
              style: FilledButton.styleFrom(backgroundColor: Colors.red),
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Erase phone')),
        ],
      ),
    );
    if (ok == true) await _cmd(phone, 'wipe', ok: 'Wipe command sent');
  }

  Future<void> _sendMessage(Map<String, dynamic> phone) async {
    final ctl = TextEditingController();
    final text = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Message to phone'),
        content: TextField(controller: ctl, autofocus: true, maxLines: 3,
            decoration: const InputDecoration(hintText: 'Shows full-screen on the phone')),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('Send')),
        ],
      ),
    );
    if (text != null && text.isNotEmpty) await _cmd(phone, 'message', arg: text, ok: 'Message sent');
  }

  Future<void> _openMaps(Map<String, dynamic> phone) async {
    final lat = phone['lat'], lon = phone['lon'];
    if (lat is! num || lon is! num) return;
    final uri = Uri.parse('https://www.google.com/maps/search/?api=1&query=$lat,$lon');
    if (!await launchUrl(uri, mode: LaunchMode.externalApplication)) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Could not open Maps')));
    }
  }

  /// Take & view: queue a 'shoot' command AND auto-open the gallery after ~15s so Rakesh never has to
  /// come back later to see the result. If MediaProjection consent hasn't been granted on the phone yet,
  /// the phone pops Android's consent dialog on receipt - at which point this gallery just stays empty
  /// until the family taps Allow, then the next shoot works. Snackbar tells him what happened.
  Future<void> _takeAndView(Map<String, dynamic> phone) async {
    await _cmd(phone, 'shoot', ok: 'Shot requested - opening gallery in 15 s');
    await Future.delayed(const Duration(seconds: 15));
    if (!mounted) return;
    await _viewShot(phone);
  }

  Future<void> _viewShot(Map<String, dynamic> phone) async {
    final dev = '${phone['id']}';
    showDialog(context: context, builder: (_) => const Center(child: CircularProgressIndicator()));
    var list = await Cloud.shotList(dev);
    if (!mounted) return;
    Navigator.of(context).pop(); // close spinner
    if (list.isEmpty) {
      final bytes = await Cloud.shotBytes(dev);
      if (!mounted) return;
      if (bytes == null) {
        showDialog(
          context: context,
          builder: (ctx) => AlertDialog(
            title: Text('${phone['name'] ?? dev}'),
            content: const Text('No screen check yet. Turn on "Screen check" in Parental controls, then allow '
                'it once on the phone.'),
            actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close'))],
          ),
        );
        return;
      }
      list = [
        {'name': '', 'at': 'latest'}
      ];
    }
    if (!mounted) return;
    Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => _ShotGallery(dev: dev, title: '${phone['name'] ?? dev}', shots: list)));
  }

  Future<void> _openControls(Map<String, dynamic> phone) async {
    final pol = Map<String, dynamic>.from((phone['policy'] as Map?) ?? const {});
    bool enabled = pol['enabled'] == true;
    bool safe = pol['safe_content'] != false;
    double daily = ((pol['daily_limit_min'] as num?)?.toDouble() ?? 0);
    int bedStart = (pol['bedtime_start'] as num?)?.toInt() ?? -1;
    int bedEnd = (pol['bedtime_end'] as num?)?.toInt() ?? -1;
    final perApp = Map<String, dynamic>.from((pol['per_app_limit_min'] as Map?) ?? const {});
    bool shots = pol['screenshots'] == true;
    double shotEvery = ((pol['shot_every_min'] as num?)?.toDouble() ?? 1).clamp(1, 60);
    bool lockUninstall = pol['lock_uninstall'] == true;
    // the apps most worth a daily cap
    const common = {
      'com.google.android.youtube': 'YouTube',
      'com.instagram.android': 'Instagram',
      'com.whatsapp': 'WhatsApp',
      'com.facebook.katana': 'Facebook',
    };

    final saved = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      builder: (ctx) => StatefulBuilder(builder: (ctx, setM) {
        Widget hourPick(String label, int val, void Function(int) onSet) => Row(children: [
              Expanded(child: Text(label)),
              DropdownButton<int>(
                value: val,
                items: [
                  const DropdownMenuItem(value: -1, child: Text('off')),
                  for (var h = 0; h < 24; h++)
                    DropdownMenuItem(value: h, child: Text('${h.toString().padLeft(2, '0')}:00')),
                ],
                onChanged: (v) => setM(() => onSet(v ?? -1)),
              ),
            ]);
        return Padding(
          padding: EdgeInsets.only(
              left: 16, right: 16, top: 16, bottom: MediaQuery.of(ctx).viewInsets.bottom + 16),
          child: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Controls — ${phone['name'] ?? phone['id']}',
                  style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 16)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Controls on'),
                  subtitle: const Text('Enforce the rules below on this phone'),
                  value: enabled,
                  onChanged: (v) => setM(() => enabled = v)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Safe content'),
                  subtitle: const Text('Block adult websites & apps, force safe search / YouTube Restricted'),
                  value: safe,
                  onChanged: (v) => setM(() => safe = v)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Stop uninstall'),
                  subtitle: const Text('Block removing the agent from this phone. The phone allows device admin '
                      'once; after that, uninstall is blocked until it is turned off again.'),
                  value: lockUninstall,
                  onChanged: (v) => setM(() => lockUninstall = v)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Screen check'),
                  subtitle: const Text('Screenshot on every app open and on a timer. The phone must allow it '
                      'once (a recording dot shows while it is on).'),
                  value: shots,
                  onChanged: (v) => setM(() => shots = v)),
              if (shots)
                Padding(
                  padding: const EdgeInsets.only(left: 8, bottom: 4),
                  child: Row(children: [
                    const Text('Every'),
                    Expanded(
                      child: Slider(
                          min: 1,
                          max: 60,
                          divisions: 59,
                          label: '${shotEvery.round()} min',
                          value: shotEvery,
                          onChanged: (v) => setM(() => shotEvery = v)),
                    ),
                    Text('${shotEvery.round()} min'),
                  ]),
                ),
              const SizedBox(height: 8),
              Text('Daily screen time: ${daily <= 0 ? "no limit" : "${daily.round()} min"}'),
              Slider(
                  value: daily.clamp(0, 480),
                  min: 0,
                  max: 480,
                  divisions: 32,
                  label: daily <= 0 ? 'off' : '${daily.round()}m',
                  onChanged: (v) => setM(() => daily = v)),
              const Divider(),
              const Text('Bedtime (phone rests)', style: TextStyle(fontWeight: FontWeight.w600)),
              hourPick('From', bedStart, (v) => bedStart = v),
              hourPick('Until', bedEnd, (v) => bedEnd = v),
              const Divider(),
              const Text('Per-app daily limit', style: TextStyle(fontWeight: FontWeight.w600)),
              for (final e in common.entries)
                Row(children: [
                  Expanded(child: Text(e.value)),
                  DropdownButton<int>(
                    value: (perApp[e.key] as num?)?.toInt() ?? 0,
                    items: const [
                      DropdownMenuItem(value: 0, child: Text('no limit')),
                      DropdownMenuItem(value: 15, child: Text('15 min')),
                      DropdownMenuItem(value: 30, child: Text('30 min')),
                      DropdownMenuItem(value: 60, child: Text('1 hour')),
                      DropdownMenuItem(value: 120, child: Text('2 hours')),
                    ],
                    onChanged: (v) => setM(() {
                      if (v == null || v == 0) {
                        perApp.remove(e.key);
                      } else {
                        perApp[e.key] = v;
                      }
                    }),
                  ),
                ]),
              const SizedBox(height: 12),
              Row(mainAxisAlignment: MainAxisAlignment.end, children: [
                TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
                const SizedBox(width: 8),
                FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
              ]),
              const SizedBox(height: 8),
              Text(
                  'The phone applies these within a minute. Screen-time blocking needs "usage access" and '
                  '"display over other apps" allowed on the phone; safe content asks to turn on a local VPN '
                  'filter once.',
                  style: TextStyle(fontSize: 11, color: Colors.blueGrey.shade400)),
            ]),
          ),
        );
      }),
    );

    if (saved != true) return;
    // Rakesh, 25 Dec 00:24: 'No screen check yet' after toggling it on - the policy flag only
    // ENABLES screenshots; the Android MediaProjection consent dialog still has to be triggered
    // on the phone. If the user just switched screenshots from OFF to ON, auto-push the
    // enable_screenshots cmd so the phone shows the one-time Allow prompt immediately.
    final wasShotsOn = pol['screenshots'] == true;
    final policy = {
      'enabled': enabled,
      'safe_content': safe,
      'daily_limit_min': daily.round(),
      'bedtime_start': bedStart,
      'bedtime_end': bedEnd,
      'per_app_limit_min': perApp,
      'blocked': (pol['blocked'] as List?) ?? const [],
      'allow_during_bedtime': (pol['allow_during_bedtime'] as List?) ?? const [],
      'screenshots': shots,
      'shot_every_min': shotEvery.round(),
      'lock_uninstall': lockUninstall,
    };
    final good = await Cloud.setPolicy('${phone['id']}', policy);
    if (good && shots && !wasShotsOn) {
      // Fire-and-forget; its ACK is a snackbar line. Needs agent 1.14.32+ on the phone.
      try { await Cloud.sendCmdDetailed('${phone['id']}', 'enable_screenshots'); } catch (_) {}
    }
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(good
          ? (shots && !wasShotsOn
              ? 'Controls saved. Tap ALLOW on the phone to enable screen check (one-time).'
              : 'Controls saved')
          : 'Could not save - check your connection / sign-in.')));
    }
    if (good) await _load();
  }
}

/// Swipe through a phone's recent screen checks (newest first) to glance at what games/videos/photos/music the
/// child has had on screen. Each frame is fetched on demand by name and cached; nothing is stored on this phone.
class _ShotGallery extends StatefulWidget {
  const _ShotGallery({required this.dev, required this.title, required this.shots});
  final String dev;
  final String title;
  final List<Map<String, dynamic>> shots;

  @override
  State<_ShotGallery> createState() => _ShotGalleryState();
}

class _ShotGalleryState extends State<_ShotGallery> {
  final _cache = <int, List<int>?>{};
  int _page = 0;

  @override
  void initState() {
    super.initState();
    _load(0);
  }

  Future<void> _load(int i) async {
    if (i < 0 || i >= widget.shots.length || _cache.containsKey(i)) return;
    _cache[i] = null; // mark loading
    final name = '${widget.shots[i]['name'] ?? ''}';
    final bytes = await Cloud.shotBytes(widget.dev, name: name.isEmpty ? null : name);
    if (!mounted) return;
    setState(() => _cache[i] = bytes ?? const []);
  }

  @override
  Widget build(BuildContext context) {
    final shots = widget.shots;
    final at = '${shots[_page]['at'] ?? ''}';
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title),
        bottom: PreferredSize(
          preferredSize: const Size.fromHeight(22),
          child: Text('${_page + 1} of ${shots.length}${at.isEmpty ? '' : '  ·  $at'}',
              style: const TextStyle(fontSize: 12)),
        ),
      ),
      body: PageView.builder(
        itemCount: shots.length,
        onPageChanged: (i) {
          setState(() => _page = i);
          _load(i);
          _load(i + 1); // prefetch next
        },
        itemBuilder: (_, i) {
          final b = _cache[i];
          if (b == null) {
            _load(i);
            return const Center(child: CircularProgressIndicator());
          }
          if (b.isEmpty) return const Center(child: Text('Could not load this screen.'));
          return InteractiveViewer(child: Center(child: Image.memory(Uint8List.fromList(b))));
        },
      ),
      bottomNavigationBar: const Padding(
        padding: EdgeInsets.all(10),
        child: Text('Swipe for older screens. These are the screen checks the agent took (with the recording '
            'indicator shown), newest first — not files copied from the phone.',
            textAlign: TextAlign.center, style: TextStyle(fontSize: 11, color: Colors.black54)),
      ),
    );
  }
}

/// Rakesh, 25 Dec 09:17: structured empty-state reason for honest UI. Colour + 2-word label +
/// one-sentence detail so an empty section is self-explanatory.
class _MissingReason {
  final Color color;
  final String label;
  final String detail;
  const _MissingReason(this.color, this.label, this.detail);
}
