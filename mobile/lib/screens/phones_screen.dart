// Phone details - a TOP-LEVEL menu in the admin app (its own tab, Pro only), not inside the PC section.
// Shows the phones that run the Network Doctor Agent: company handsets (R&D, after-sales) or a family phone
// the owner set up openly. For each: where it is, battery, the app-usage list (WhatsApp/Instagram/... time +
// data) and call/SMS METADATA counts. No message content, no chat contents, no recording is ever collected -
// the card says so. The data comes from the paired office PC's /api/state over the tunnel.
import 'dart:typed_data';

import 'package:flutter/material.dart';

import '../net/pc_link.dart';

class PhonesScreen extends StatefulWidget {
  const PhonesScreen({super.key});
  @override
  State<PhonesScreen> createState() => _PhonesScreenState();
}

class _PhonesScreenState extends State<PhonesScreen> {
  List<Map<String, dynamic>> _phones = [];
  bool _loading = true;
  bool _pro = false;
  String _err = '';
  String _pcName = '';
  PairedPc? _pc;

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
      final pcs = await PcLink.load();
      final pc = PcLink.current ?? (pcs.isNotEmpty ? pcs.first : null);
      if (pc == null) {
        setState(() {
          _loading = false;
          _err = 'Pair this app with your office PC first (PCs tab), then your phones appear here.';
        });
        return;
      }
      final s = await PcLink.state(pc);
      final list = (s['phones'] as List?) ?? const [];
      setState(() {
        _pc = pc;
        _pro = s['pro'] == true;
        _pcName = '${pc.name}';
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
        actions: [IconButton(onPressed: _load, icon: const Icon(Icons.refresh))],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _err.isNotEmpty
              ? _message(Icons.link_off, _err)
              : !_pro
                  ? _message(Icons.workspace_premium,
                      'Phone details is a Pro feature.\n\nTurn on Pro in the PC app (Setup > Pro / Activate), '
                      'then phones that run the Network Doctor Agent show here.')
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
              ]),
            ),
            if (battery >= 0)
              Text('$battery%', style: TextStyle(color: battery <= 20 ? Colors.red : Colors.black54)),
          ]),
          const SizedBox(height: 6),
          Text(site.isEmpty ? 'Away from every saved site' : 'At $site',
              style: TextStyle(color: site.isEmpty ? Colors.orange.shade800 : Colors.green.shade800)),
          if ((p['lat'] is num) && (p['lon'] is num))
            Text('${(p['lat'] as num).toStringAsFixed(5)}, ${(p['lon'] as num).toStringAsFixed(5)}',
                style: const TextStyle(fontSize: 12, color: Colors.black45)),
          const Divider(),
          if (calls.isNotEmpty) ...[
            const Text('Calls & messages (count only)',
                style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
            Text(
                'In ${calls['calls_in'] ?? 0} · Out ${calls['calls_out'] ?? 0} · '
                'Missed ${calls['calls_missed'] ?? 0} · Talk ${_time(((calls['call_seconds'] ?? 0) as num).toInt())}\n'
                'SMS in ${calls['sms_in'] ?? 0} · out ${calls['sms_out'] ?? 0}',
                style: const TextStyle(fontSize: 12)),
            const SizedBox(height: 8),
          ],
          if (appList.isNotEmpty) ...[
            const Text('Apps used (time · data)', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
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

  Future<void> _viewShot(Map<String, dynamic> phone) async {
    final pc = _pc;
    if (pc == null) return;
    showDialog(
        context: context,
        builder: (_) => const Center(child: CircularProgressIndicator()));
    final bytes = await PcLink.fetchPhoneShot(pc, '${phone['id']}');
    if (!mounted) return;
    Navigator.of(context).pop(); // close the spinner
    showDialog(
      context: context,
      builder: (ctx) => Dialog(
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text('${phone['name'] ?? phone['id']} — latest screen',
                style: const TextStyle(fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            if (bytes == null)
              const Padding(
                padding: EdgeInsets.all(16),
                child: Text('No screen check yet. Turn on "Screen check" in Parental controls, then allow it '
                    'once on the phone.'),
              )
            else
              Flexible(child: InteractiveViewer(child: Image.memory(Uint8List.fromList(bytes)))),
            const SizedBox(height: 8),
            TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('Close')),
          ]),
        ),
      ),
    );
  }

  Future<void> _openControls(Map<String, dynamic> phone) async {
    final pc = _pc;
    if (pc == null) return;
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
    try {
      await PcLink.setPhonePolicy(pc, '${phone['id']}', policy);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Controls saved')));
      }
      await _load();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    }
  }
}
