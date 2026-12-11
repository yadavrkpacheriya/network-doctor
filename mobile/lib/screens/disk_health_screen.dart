import 'package:flutter/material.dart';

import '../net/pc_link.dart';

/// Every PC's disk health in one list, worst first, so worn disks can be replaced in a batch (Rakesh, 11 Dec:
/// "show the real health percentage of all PCs' disks so I can replace them at once"). Reads from the PC app via
/// the `disk_health` action (needs the office PCs on agent 2.8.7+). Read-only: physical SSD wear cannot be fixed
/// by software, so a "Replace" disk must be swapped (back up first).
class DiskHealthScreen extends StatefulWidget {
  const DiskHealthScreen({super.key});

  @override
  State<DiskHealthScreen> createState() => _DiskHealthScreenState();
}

class _DiskHealthScreenState extends State<DiskHealthScreen> {
  List<Map<String, dynamic>> _rows = [];
  Map<String, dynamic> _summary = const {};
  bool _loading = true;
  String _err = '';

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() { _loading = true; _err = ''; });
    final pc = PcLink.current;
    if (pc == null) { setState(() { _loading = false; _err = 'Open the Office PC tab first.'; }); return; }
    try {
      final r = await PcLink.action(pc, 'disk_health', const {});
      if (!mounted) return;
      if (r['ok'] != true) { setState(() { _loading = false; _err = '${r['message'] ?? 'Could not load.'}'; }); return; }
      _rows = ((r['rows'] as List?) ?? const []).whereType<Map>().map((e) => e.cast<String, dynamic>()).toList();
      _summary = (r['summary'] as Map?)?.cast<String, dynamic>() ?? const {};
      setState(() { _loading = false; });
    } on PcError catch (e) {
      if (mounted) setState(() { _loading = false; _err = e.message; });
    }
  }

  Color _color(String verdict) {
    switch (verdict) {
      case 'Replace': return Colors.red.shade50;
      case 'Watch': return Colors.orange.shade50;
      default: return Colors.green.shade50;
    }
  }

  Color _textColor(String verdict) {
    switch (verdict) {
      case 'Replace': return Colors.red.shade700;
      case 'Watch': return Colors.orange.shade800;
      default: return Colors.green.shade700;
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: const Text('Disk health - all PCs'), actions: [
        IconButton(icon: const Icon(Icons.refresh), onPressed: _loading ? null : _load),
      ]),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _err.isNotEmpty
              ? Center(child: Padding(padding: const EdgeInsets.all(24), child: Text(_err, textAlign: TextAlign.center)))
              : RefreshIndicator(
                  onRefresh: _load,
                  child: ListView(padding: const EdgeInsets.all(12), children: [
                    Card(
                      child: Padding(
                        padding: const EdgeInsets.all(12),
                        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                          Text('${_summary['total'] ?? 0} disk(s): '
                              '${_summary['replace'] ?? 0} to REPLACE, '
                              '${_summary['watch'] ?? 0} to watch, '
                              '${_summary['good'] ?? 0} good',
                              style: t.titleMedium),
                          const SizedBox(height: 6),
                          Text('Physical SSD wear cannot be fixed by software — a "Replace" disk must be swapped '
                              '(back up first). PCs on an older agent appear here once they update to 2.8.7+.',
                              style: t.bodySmall?.copyWith(color: Colors.grey.shade700)),
                        ]),
                      ),
                    ),
                    if (_rows.isEmpty)
                      const Card(child: ListTile(
                        leading: Icon(Icons.info_outline),
                        title: Text('No disk health reported yet'),
                        subtitle: Text('Press "Update agents only" so the PCs move to agent 2.8.7 or newer.'),
                      )),
                    for (final r in _rows)
                      Card(
                        color: _color('${r['verdict']}'),
                        child: Padding(
                          padding: const EdgeInsets.all(12),
                          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                            Row(children: [
                              Expanded(child: Text('${r['pc'] ?? '?'}', style: t.titleSmall)),
                              Text('${r['health_pct'] ?? '-'}%',
                                  style: t.titleMedium?.copyWith(
                                      color: _textColor('${r['verdict']}'), fontWeight: FontWeight.bold)),
                              const SizedBox(width: 8),
                              Container(
                                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                                decoration: BoxDecoration(
                                    color: _textColor('${r['verdict']}'),
                                    borderRadius: BorderRadius.circular(10)),
                                child: Text('${r['verdict']}',
                                    style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.w600)),
                              ),
                            ]),
                            const SizedBox(height: 4),
                            Text('${r['name'] ?? ''}  ·  ${r['media'] ?? ''}'
                                '${r['size_gb'] != null ? '  ·  ${r['size_gb']} GB' : ''}',
                                style: t.bodySmall?.copyWith(color: Colors.grey.shade800)),
                            if (_detail(r).isNotEmpty)
                              Padding(padding: const EdgeInsets.only(top: 2),
                                  child: Text(_detail(r), style: t.bodySmall?.copyWith(color: Colors.grey.shade700))),
                          ]),
                        ),
                      ),
                  ]),
                ),
    );
  }

  String _detail(Map<String, dynamic> r) {
    final bits = <String>[];
    if (r['wear'] != null) bits.add('life used ${r['wear']}%');
    final re = r['read_errors'];
    if (re != null && re != 0) bits.add('$re unreadable sector(s)');
    final smart = '${r['smart'] ?? ''}';
    if (smart.isNotEmpty && smart != 'Healthy') bits.add('SMART: $smart');
    return bits.join(', ');
  }
}
