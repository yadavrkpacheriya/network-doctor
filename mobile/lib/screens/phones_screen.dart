// Phone details - a TOP-LEVEL menu in the admin app (its own tab, Pro only), not inside the PC section.
// Shows the phones that run the Network Doctor Agent: company handsets (R&D, after-sales) or a family phone
// the owner set up openly. For each: where it is, battery, the app-usage list (WhatsApp/Instagram/... time +
// data) and call/SMS METADATA counts. No message content, no chat contents, no recording is ever collected -
// the card says so. The data comes from the paired office PC's /api/state over the tunnel.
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
        ]),
      ),
    );
  }
}
