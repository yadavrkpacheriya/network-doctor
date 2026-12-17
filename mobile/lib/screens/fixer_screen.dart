import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';

import '../net/pc_link.dart';

/// Fixer AI on the phone (Rakesh, 17 Dec): everything inbuilt, free internet only, NO paid AI.
///  - Ask box: type a problem, get cause + fix from a built-in guide (offline, pure text match).
///  - Check outages: the phone itself reaches free status endpoints and your line; says if it's them or you.
///  - What self-healed: asks the IT app what it + the PCs have fixed by themselves.
///  - Run a fix now: tells the IT app to run a self-heal pass.

class _Kb {
  final String id, title, cause, fix, keywords;
  const _Kb(this.id, this.title, this.cause, this.fix, this.keywords);
}

// Mirror of the desktop built-in guide (nd_fixerkb.py). Kept in sync by hand; both are free + offline.
const List<_Kb> _kb = [
  _Kb('dns_fail', 'DNS is not resolving (names don\'t open, IPs do)',
      'This device can reach the internet but can\'t turn names into addresses - a bad/dead DNS server or a stale cache.',
      'Flush DNS and set DNS to 8.8.8.8 / 1.1.1.1 to test; check the router\'s DHCP DNS. The app self-heals this.',
      'dns not working names not resolving cant reach websites err_name_not_resolved site wont open by name'),
  _Kb('gw_down', 'The router (gateway) isn\'t responding',
      'Lost link to the router - a bad cable/Wi-Fi, a stale DHCP lease, or the router rebooting.',
      'Renew the address, check cable/Wi-Fi, confirm the router is on. Self-healing renews the lease automatically.',
      'no internet gateway not reachable router not responding cant ping router default gateway unreachable'),
  _Kb('ip_conflict', 'Two devices are using the same IP',
      'A device got an IP another already uses - they knock each other off.',
      'Bind each to its own IP (IP-MAC binding) or use static IPs outside the DHCP pool.',
      'ip conflict duplicate ip two devices same ip address already in use'),
  _Kb('slow_net', 'The network or a site is slow',
      'Could be the line, one device hogging bandwidth, Wi-Fi, or the site itself.',
      'Run Speed test and "a website is slow" - it separates your line from the site; Live monitor shows the hog.',
      'network slow internet slow sheets slow gmail slow lag high latency buffering'),
  _Kb('cam_offline', 'A camera / NVR is offline',
      'Lost PoE/power, a bad cable, a changed IP, or a reboot.',
      'Check PoE/power and cable; look for the camera at a new IP. Camera health finds moved/offline cameras.',
      'camera offline cctv not showing nvr no video camera disconnected'),
  _Kb('stale_agent', 'A PC isn\'t showing / its agent stopped reporting',
      'The agent stopped (asleep, reboot, service killed) or is on an old version.',
      'The agent self-updates and restarts; self-healing asks stale PCs to restart. Or run the one-line agent command.',
      'pc not showing agent not reporting pc stale no usage data pc missing from list'),
  _Kb('disk_full', 'A PC\'s disk is almost full',
      'Temp files, Windows Update leftovers and old data fill the drive; Windows slows.',
      'The agent\'s weekly care clears temp/update leftovers; empty Recycle Bin and move big files off C:.',
      'disk full low disk space c drive full no space windows slow'),
  _Kb('driver_fail', 'A device has a driver problem',
      'A missing or failed driver (Device Manager code 28 / 43).',
      'The agent re-scans for drivers weekly; the maker\'s driver page (by service tag) has the right one.',
      'driver problem device not working yellow mark device manager code 28 code 43'),
  _Kb('update_stuck', 'Windows Update is stuck or failing',
      'A corrupt update cache or a stopped update service.',
      'The agent\'s care clears the cache; else run the Update troubleshooter and restart the Windows Update service.',
      'windows update stuck not updating update failed 0x8024 update error'),
  _Kb('brute_force', 'Someone is guessing a password (failed logins)',
      'Repeated failed logins - internet (attacker), network, or a user mistyping. Logon type says which.',
      'Login attempts shows who and how. For the router, lock IP > Services to the LAN and rename admin.',
      'someone guessing password failed logins many login failures brute force being hacked'),
  _Kb('no_feeds', 'Router feeds (log / bandwidth) aren\'t arriving',
      'The router isn\'t sending its log/flow here, a firewall blocks the ports, or the monitor stopped.',
      'Check Setup > router syslog/flow points here; allow the UDP ports; self-healing restarts the monitor.',
      'no router log no bandwidth data feeds not arriving monitor not working'),
];

List<_Kb> _ask(String q) {
  final words = q.toLowerCase().split(RegExp(r'[^a-z0-9]+')).where((w) => w.isNotEmpty).toSet();
  if (words.isEmpty) return [];
  final scored = <MapEntry<_Kb, int>>[];
  for (final e in _kb) {
    final hay = (e.keywords + ' ' + e.title).toLowerCase();
    var score = 0;
    for (final w in words) {
      if (hay.contains(w)) score += 1;
      if ((w.startsWith('0x') || w.startsWith('c000') || RegExp(r'^\d+$').hasMatch(w)) && hay.contains(w)) score += 5;
    }
    if (score > 0) scored.add(MapEntry(e, score));
  }
  scored.sort((a, b) => b.value.compareTo(a.value));
  return scored.take(3).map((e) => e.key).toList();
}

class FixerScreen extends StatefulWidget {
  final PairedPc? pc;
  final bool embedded; // true when shown inside a tab (no own AppBar/Scaffold)
  const FixerScreen({super.key, this.pc, this.embedded = false});
  @override
  State<FixerScreen> createState() => _FixerScreenState();
}

class _FixerScreenState extends State<FixerScreen> {
  final _q = TextEditingController();
  List<_Kb> _answers = [];
  String _status = '';
  List<Map<String, dynamic>> _heals = [];
  bool _busy = false;

  Future<void> _checkOutages() async {
    setState(() {
      _busy = true;
      _status = 'Checking common services and your line (free, no AI)...';
    });
    const targets = {
      'Internet (Cloudflare)': 'https://cloudflare.com/cdn-cgi/trace',
      'Google': 'https://www.google.com/generate_204',
      'Microsoft 365': 'https://portal.office.com/',
      'GitHub': 'https://github.com/',
    };
    final results = <String, String>{};
    final client = HttpClient()..connectionTimeout = const Duration(seconds: 5);
    for (final e in targets.entries) {
      try {
        final req = await client.getUrl(Uri.parse(e.value)).timeout(const Duration(seconds: 6));
        final resp = await req.close().timeout(const Duration(seconds: 6));
        await resp.drain();
        results[e.key] = 'up';
      } catch (_) {
        results[e.key] = 'down';
      }
    }
    client.close();
    final net = results['Internet (Cloudflare)'];
    String verdict;
    final downs = results.entries.where((r) => r.value == 'down').map((r) => r.key).toList();
    if (net == 'down') {
      verdict = 'Your internet line looks DOWN - it\'s your connection, not the services.';
    } else if (downs.isEmpty) {
      verdict = 'Everything checks out - your line and the common services are all up.';
    } else {
      verdict = 'Looks like an outage at: ${downs.join(", ")} (your line is fine) - it\'s them, not you.';
    }
    final lines = results.entries.map((e) => '  ${e.value == "up" ? "UP  " : "DOWN"}  ${e.key}').join('\n');
    setState(() {
      _busy = false;
      _status = '$verdict\n\n$lines';
    });
  }

  Future<void> _loadHeals() async {
    final pc = widget.pc;
    if (pc == null) return;
    setState(() => _busy = true);
    try {
      final r = await PcLink.action(pc, 'self_heal_log');
      final list = (r['heals'] as List?) ?? [];
      setState(() => _heals = list.map((e) => Map<String, dynamic>.from(e as Map)).toList());
    } catch (_) {}
    setState(() => _busy = false);
  }

  Future<void> _runFix() async {
    final pc = widget.pc;
    if (pc == null) return;
    setState(() => _busy = true);
    try {
      final r = await PcLink.action(pc, 'self_heal_run');
      setState(() => _status = (r['message'] ?? 'Asked the app to run a self-heal check.').toString());
      await Future.delayed(const Duration(seconds: 2));
      await _loadHeals();
    } catch (_) {}
    setState(() => _busy = false);
  }

  @override
  void initState() {
    super.initState();
    if (widget.pc != null) _loadHeals();
  }

  @override
  Widget build(BuildContext context) {
    final body = ListView(
        padding: const EdgeInsets.all(12),
        children: [
          const Text('Ask a problem, check outages, or see what fixed itself. Free internet only, no paid AI.',
              style: TextStyle(color: Colors.grey)),
          const SizedBox(height: 10),
          Row(children: [
            Expanded(
              child: TextField(
                controller: _q,
                decoration: const InputDecoration(
                    border: OutlineInputBorder(), hintText: 'e.g. dns not working, camera offline, code 43'),
                onSubmitted: (_) => setState(() => _answers = _ask(_q.text)),
              ),
            ),
            const SizedBox(width: 8),
            FilledButton(onPressed: () => setState(() => _answers = _ask(_q.text)), child: const Text('Answer')),
          ]),
          const SizedBox(height: 8),
          Wrap(spacing: 8, children: [
            OutlinedButton.icon(
                onPressed: _busy ? null : _checkOutages,
                icon: const Icon(Icons.public), label: const Text('Check outages')),
            if (widget.pc != null)
              OutlinedButton.icon(
                  onPressed: _busy ? null : _runFix,
                  icon: const Icon(Icons.healing), label: const Text('Run a fix now')),
            if (widget.pc != null)
              OutlinedButton.icon(
                  onPressed: _busy ? null : _loadHeals,
                  icon: const Icon(Icons.refresh), label: const Text('What self-healed')),
          ]),
          if (_busy) const Padding(padding: EdgeInsets.all(12), child: LinearProgressIndicator()),
          for (final a in _answers)
            Card(
              margin: const EdgeInsets.symmetric(vertical: 6),
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(a.title, style: const TextStyle(fontWeight: FontWeight.bold)),
                  const SizedBox(height: 4),
                  Text('Likely cause: ${a.cause}', style: const TextStyle(color: Colors.grey)),
                  const SizedBox(height: 4),
                  Text('Fix: ${a.fix}'),
                ]),
              ),
            ),
          if (_status.isNotEmpty)
            Card(
              margin: const EdgeInsets.symmetric(vertical: 6),
              child: Padding(padding: const EdgeInsets.all(12), child: Text(_status)),
            ),
          if (_heals.isNotEmpty) ...[
            const Padding(
                padding: EdgeInsets.only(top: 12, bottom: 4),
                child: Text('Fixed by itself (app + PCs):', style: TextStyle(fontWeight: FontWeight.bold))),
            for (final h in _heals)
              ListTile(
                dense: true,
                leading: Icon(h['ok'] == false ? Icons.info_outline : Icons.check_circle,
                    color: h['ok'] == false ? Colors.orange : Colors.green),
                title: Text('${h['what']}'),
                subtitle: Text('${h['pc']}${h['detail'] != null && "${h['detail']}".isNotEmpty ? " - ${h['detail']}" : ""}'),
              ),
          ],
        ],
      );
    if (widget.embedded) return body;
    return Scaffold(appBar: AppBar(title: const Text('Fixer AI - self heal')), body: body);
  }
}
