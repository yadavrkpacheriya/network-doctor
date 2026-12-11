import 'dart:convert';

import 'package:flutter/material.dart';

import '../net/pc_link.dart';
import 'common.dart';

/// Full-day productivity timeline + screenshots on the phone (Rakesh, 11 Dec: "I want this function on mobile, set
/// the password on mobile, and get screenshot access on mobile too").
///
/// Reads from the PC app (8.03+) via actions: day_timeline_days, day_timeline, day_shot, shot_password_status,
/// set_shot_password. Screenshots are owner-only (admin sign-in) and come back as base64 JPEG, decrypted on the PC
/// with the password typed here (held only for this screen's life).
class DayTimelineScreen extends StatefulWidget {
  const DayTimelineScreen({super.key, required this.pcName});
  final String pcName;

  @override
  State<DayTimelineScreen> createState() => _DayTimelineScreenState();
}

class _DayTimelineScreenState extends State<DayTimelineScreen> {
  List<String> _days = [];
  String? _date;
  Map<String, dynamic>? _rep;
  bool _loading = true;
  String _err = '';
  String? _shotPw; // held for this screen only

  @override
  void initState() {
    super.initState();
    _loadDays();
  }

  Future<Map<String, dynamic>> _act(String action, [Map<String, dynamic> args = const {}]) async {
    final pc = PcLink.current;
    if (pc == null) return {'ok': false, 'message': 'Open the Office PC tab first.'};
    try {
      return await PcLink.action(pc, action, {'pc': widget.pcName, ...args});
    } on PcError catch (e) {
      return {'ok': false, 'message': e.message};
    }
  }

  Future<void> _loadDays() async {
    setState(() { _loading = true; _err = ''; });
    final r = await _act('day_timeline_days');
    if (!mounted) return;
    if (r['ok'] != true) { setState(() { _loading = false; _err = '${r['message'] ?? 'Could not load.'}'; }); return; }
    _days = ((r['days'] as List?) ?? const []).map((e) => '$e').toList();
    _date = _days.isNotEmpty ? _days.first : null;
    await _loadDay();
  }

  Future<void> _loadDay() async {
    if (_date == null) { setState(() { _loading = false; _rep = null; }); return; }
    setState(() { _loading = true; _err = ''; });
    final r = await _act('day_timeline', {'date': _date!});
    if (!mounted) return;
    setState(() {
      _loading = false;
      if (r['ok'] == true) {
        _rep = Map<String, dynamic>.from((r['timeline'] as Map?) ?? const {});
      } else {
        _err = '${r['message'] ?? 'Could not load the day.'}';
      }
    });
  }

  String _fmtDay(String d) => d.length == 8 ? '${d.substring(0, 4)}-${d.substring(4, 6)}-${d.substring(6)}' : d;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final rep = _rep;
    return Scaffold(
      appBar: AppBar(
        title: Text('Day timeline · ${widget.pcName}'),
        actions: [
          IconButton(
            tooltip: 'Screenshot password',
            icon: const Icon(Icons.lock_outline),
            onPressed: _passwordDialog,
          ),
          IconButton(icon: const Icon(Icons.refresh), onPressed: _loadDays),
        ],
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : _err.isNotEmpty
              ? _errorView()
              : rep == null || (rep['samples'] ?? 0) == 0
                  ? _emptyView()
                  : ListView(padding: const EdgeInsets.all(14), children: [
                      _dayPicker(),
                      const SizedBox(height: 10),
                      _summaryCard(rep, t),
                      const SizedBox(height: 10),
                      _productivityCard(rep, t),
                      const SizedBox(height: 10),
                      Text('Apps & sites', style: t.titleMedium),
                      ..._appRows(rep, t),
                      const SizedBox(height: 14),
                      _shotsSection(rep, t),
                    ]),
    );
  }

  Widget _dayPicker() => Row(children: [
        const Text('Day: '),
        const SizedBox(width: 8),
        DropdownButton<String>(
          value: _date,
          items: _days.map((d) => DropdownMenuItem(value: d, child: Text(_fmtDay(d)))).toList(),
          onChanged: (v) { if (v != null) { setState(() => _date = v); _loadDay(); } },
        ),
      ]);

  Widget _summaryCard(Map rep, TextTheme t) {
    final active = rep['active_min'] ?? 0, idle = rep['idle_min'] ?? 0, off = rep['off_min'] ?? 0;
    final wp = rep['working_pct'] ?? 0;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Working $wp% of the time the PC was on', style: t.titleMedium),
          const SizedBox(height: 6),
          Text('Working $active min · idle $idle min · off $off min'),
          Text('First seen ${rep['first'] ?? '-'} · last ${rep['last'] ?? '-'}', style: t.bodySmall),
        ]),
      ),
    );
  }

  Widget _productivityCard(Map rep, TextTheme t) {
    final p = Map<String, dynamic>.from((rep['productivity'] as Map?) ?? const {});
    final w = (p['work_pct'] ?? 0) as num, pe = (p['personal_pct'] ?? 0) as num, n = (p['neutral_pct'] ?? 0) as num;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Productivity', style: t.titleMedium),
          const SizedBox(height: 8),
          ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: Row(children: [
              if (w > 0) Expanded(flex: w.round(), child: Container(height: 16, color: Colors.green)),
              if (pe > 0) Expanded(flex: pe.round(), child: Container(height: 16, color: Colors.orange)),
              if (n > 0) Expanded(flex: n.round(), child: Container(height: 16, color: Colors.blueGrey)),
            ]),
          ),
          const SizedBox(height: 6),
          Text('Work $w%  ·  personal $pe%  ·  neutral $n%', style: t.bodySmall),
        ]),
      ),
    );
  }

  List<Widget> _appRows(Map rep, TextTheme t) {
    final apps = ((rep['apps'] as List?) ?? const []).cast<Map>();
    if (apps.isEmpty) return [const Text('No apps recorded for this day.')];
    return apps.map((a) => Card(
          child: ListTile(
            dense: true,
            title: Text('${a['app'] ?? ''}${('${a['site'] ?? ''}'.isNotEmpty) ? '  ·  ${a['site']}' : ''}'),
            subtitle: Text('active ${a['active_min'] ?? 0} min · idle ${a['idle_min'] ?? 0} min · opened ${a['sessions'] ?? 0}×'),
            trailing: Text('${a['verdict'] ?? ''}', style: t.bodySmall, textAlign: TextAlign.end),
          ),
        )).toList();
  }

  Widget _shotsSection(Map rep, TextTheme t) {
    final shots = ((rep['shots'] as List?) ?? const []).cast<Map>();
    return Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
      Row(children: [
        Icon(Icons.photo_library, size: 18, color: t.bodyMedium?.color),
        const SizedBox(width: 6),
        Text('Screenshots (${shots.length})', style: t.titleMedium),
      ]),
      const SizedBox(height: 4),
      Text('Stored on the IT PC only. Tap one to open.', style: t.bodySmall),
      const SizedBox(height: 8),
      if (shots.isEmpty)
        const Text('No screenshots for this day yet.')
      else
        Wrap(spacing: 8, runSpacing: 8, children: [
          for (final s in shots)
            ActionChip(
              avatar: const Icon(Icons.image, size: 18),
              label: Text('${s['at'] ?? ''}  ${s['app'] ?? ''}'),
              onPressed: () => _openShot('${s['shot'] ?? ''}', '${s['at'] ?? ''} · ${s['app'] ?? ''}'),
            ),
        ]),
    ]);
  }

  Future<void> _openShot(String file, String caption) async {
    if (file.isEmpty) return;
    showDialog(context: context, barrierDismissible: true, builder: (_) => const Center(child: CircularProgressIndicator()));
    var r = await _act('day_shot', {'file': file, if (_shotPw != null) 'password': _shotPw!});
    // locked and we don't have the password yet (or it was wrong) -> ask, then retry once
    if (r['ok'] != true && r['need_password'] == true) {
      if (mounted) Navigator.of(context).pop();
      final pw = await _askPassword(r['message']?.toString().contains('Wrong') == true ? 'Wrong password - try again' : null);
      if (pw == null) return;
      _shotPw = pw;
      if (!mounted) return;
      showDialog(context: context, barrierDismissible: true, builder: (_) => const Center(child: CircularProgressIndicator()));
      r = await _act('day_shot', {'file': file, 'password': pw});
    }
    if (!mounted) return;
    Navigator.of(context).pop(); // close spinner
    if (r['ok'] != true) { _snack('${r['message'] ?? 'Could not open the screenshot.'}'); return; }
    try {
      final bytes = base64Decode('${r['jpeg_b64']}');
      if (!mounted) return;
      await showDialog<void>(
        context: context,
        builder: (_) => Dialog(
          insetPadding: const EdgeInsets.all(8),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Padding(padding: const EdgeInsets.all(8), child: Text(caption)),
            Flexible(child: InteractiveViewer(child: Image.memory(bytes))),
            TextButton(onPressed: () => Navigator.of(context).pop(), child: const Text('Close')),
          ]),
        ),
      );
    } catch (_) {
      _snack('That screenshot could not be shown.');
    }
  }

  Future<String?> _askPassword([String? hint]) async {
    final c = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Screenshot password'),
        content: TextField(
          controller: c,
          obscureText: true,
          autofocus: true,
          decoration: InputDecoration(hintText: 'Enter password', errorText: hint),
          onSubmitted: (_) => Navigator.of(ctx).pop(c.text),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.of(ctx).pop(c.text), child: const Text('Open')),
        ],
      ),
    );
  }

  Future<void> _passwordDialog() async {
    final st = await _act('shot_password_status');
    if (!mounted) return;
    final on = st['enabled'] == true;
    final c1 = TextEditingController();
    final c2 = TextEditingController();
    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(on ? 'Change screenshot password' : 'Set screenshot password'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(on
              ? 'Screenshots are encrypted. Set a new password, or turn it off for new screenshots.'
              : 'Encrypt every screenshot with a password. It is never stored - only you can open the shots with it.'),
          const SizedBox(height: 8),
          TextField(controller: c1, obscureText: true, decoration: const InputDecoration(labelText: 'Password (min 6)')),
          TextField(controller: c2, obscureText: true, decoration: const InputDecoration(labelText: 'Confirm password')),
        ]),
        actions: [
          if (on)
            TextButton(
              onPressed: () async {
                Navigator.of(ctx).pop();
                final r = await _act('set_shot_password', {'off': true});
                _snack('${r['message'] ?? ''}');
              },
              child: const Text('Turn off'),
            ),
          TextButton(onPressed: () => Navigator.of(ctx).pop(), child: const Text('Cancel')),
          FilledButton(
            onPressed: () async {
              if (c1.text.length < 6) { _snack('Use at least 6 characters.'); return; }
              if (c1.text != c2.text) { _snack('The two entries did not match.'); return; }
              Navigator.of(ctx).pop();
              final r = await _act('set_shot_password', {'password': c1.text});
              if (r['ok'] == true) _shotPw = c1.text;
              _snack('${r['message'] ?? ''}');
            },
            child: const Text('Save'),
          ),
        ],
      ),
    );
  }

  Widget _emptyView() => Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.timeline, size: 48),
            const SizedBox(height: 8),
            Text('No day timeline for ${widget.pcName} yet.', textAlign: TextAlign.center),
            const SizedBox(height: 4),
            const Text('The agent records it once a minute while someone is at the PC (agent 2.8.0+).',
                textAlign: TextAlign.center),
            const SizedBox(height: 12),
            OutlinedButton.icon(onPressed: _loadDays, icon: const Icon(Icons.refresh), label: const Text('Try again')),
          ]),
        ),
      );

  Widget _errorView() => Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.error_outline, size: 40),
            const SizedBox(height: 8),
            Text(_err, textAlign: TextAlign.center),
            const SizedBox(height: 12),
            OutlinedButton.icon(onPressed: _loadDays, icon: const Icon(Icons.refresh), label: const Text('Retry')),
          ]),
        ),
      );

  void _snack(String m) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(m)));
  }
}
