// Phone details - the staff company phones (R&D, after-sales, other sensitive-data handsets) that run the
// Network Doctor Agent. Rakesh wanted this on his MOBILE admin app (19 Dec): where each phone is, battery,
// the app-usage list (WhatsApp/Instagram/... time + data), and the call/SMS METADATA tally. It never shows
// message content or a recording, because the agent never collects any - the card says so plainly.
import 'package:flutter/material.dart';

import '../net/pc_link.dart';

class PhonesScreen extends StatefulWidget {
  const PhonesScreen({super.key, required this.pc});
  final PairedPc pc;
  @override
  State<PhonesScreen> createState() => _PhonesScreenState();
}

class _PhonesScreenState extends State<PhonesScreen> {
  List<Map<String, dynamic>> _phones = [];
  bool _loading = true;
  String _err = '';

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
      final s = await PcLink.state(widget.pc);
      final list = (s['phones'] as List?) ?? const [];
      setState(() {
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
              ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_err)))
              : _phones.isEmpty
                  ? const Center(
                      child: Padding(
                      padding: EdgeInsets.all(24),
                      child: Text(
                          'No company phones are reporting yet.\n\nInstall the Network Doctor Agent on a '
                          'phone, enter this office\'s address and report key, and allow location all the '
                          'time. It will appear here.',
                          textAlign: TextAlign.center),
                    ))
                  : RefreshIndicator(
                      onRefresh: _load,
                      child: ListView(padding: const EdgeInsets.all(12), children: [
                        for (final p in _phones) _phoneCard(p),
                      ]),
                    ),
    );
  }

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
              Text('$battery%',
                  style: TextStyle(color: battery <= 20 ? Colors.red : Colors.black54)),
          ]),
          const SizedBox(height: 6),
          Text(site.isEmpty ? 'Away from every office site' : 'At $site',
              style: TextStyle(color: site.isEmpty ? Colors.orange.shade800 : Colors.green.shade800)),
          if ((p['lat'] is num) && (p['lon'] is num))
            Text('${(p['lat'] as num).toStringAsFixed(5)}, ${(p['lon'] as num).toStringAsFixed(5)}',
                style: const TextStyle(fontSize: 12, color: Colors.black45)),
          const Divider(),
          // calls / sms metadata
          if (calls.isNotEmpty) ...[
            Text('Calls & messages (count only)', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
            Text(
                'In ${calls['calls_in'] ?? 0} · Out ${calls['calls_out'] ?? 0} · '
                'Missed ${calls['calls_missed'] ?? 0} · Talk ${_time(((calls['call_seconds'] ?? 0) as num).toInt())}\n'
                'SMS in ${calls['sms_in'] ?? 0} · out ${calls['sms_out'] ?? 0}',
                style: const TextStyle(fontSize: 12)),
            const SizedBox(height: 8),
          ],
          // app usage
          if (appList.isNotEmpty) ...[
            Text('Apps used (time · data)', style: TextStyle(fontWeight: FontWeight.w600, fontSize: 13)),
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
          Text(
              'Metadata only — no message text, no WhatsApp/Instagram chats, no call recording is collected.',
              style: TextStyle(fontSize: 11, color: Colors.blueGrey.shade400, fontStyle: FontStyle.italic)),
        ]),
      ),
    );
  }
}
