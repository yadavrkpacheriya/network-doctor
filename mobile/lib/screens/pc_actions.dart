import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../ml/alert_brain.dart';
import '../net/notify.dart';
import '../net/pc_link.dart';
import 'common.dart';
import 'day_timeline_screen.dart';
import 'disk_health_screen.dart';

/// Everything the phone can DO on the office PC (PC app 3.16+): alerts with Troubleshoot, the network map,
/// health checks, tools (slow website, ping / traceroute, network guard, router commands) and device actions.

List<Map<String, dynamic>> _ms(Object? v) =>
    ((v as List?) ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();

Color prioColor(num? p) => switch ((p ?? 3).toInt()) {
      1 => Colors.red.shade700,
      2 => Colors.deepOrange.shade700,
      3 => Colors.blue.shade700,
      _ => Colors.grey.shade600,
    };

void _snack(BuildContext context, String text) {
  ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
}

Future<bool> _confirm(BuildContext context, String title, String body) async {
  final r = await showDialog<bool>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: Text(body),
      actions: [
        TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
        FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Yes, do it')),
      ],
    ),
  );
  return r == true;
}

/// Runs an action on the PC. Short ones show a message; long ones (jobs) open a result page that fills in.
/// Actions a standby (backup) PC can run while the main office PC is off: scan + quarantine/release only. Anything
/// else needs the main PC (router changes, deep fixes) - mirrors the agent + nd_brainpack safe set.
const _standbySafe = {'quickscan', 'fullscan', 'quick', 'contain', 'contain_limited', 'uncontain', 'netshield_off'};

Future<void> runOnPc(BuildContext context, String action, Map<String, dynamic> args, {String? title}) async {
  final pc = PcLink.current;
  if (pc == null) {
    _snack(context, 'Open the Office PC tab first.');
    return;
  }
  if (PcLink.onStandby.contains(pc.host) && !_standbySafe.contains(action)) {
    _snack(context, 'Your main office PC is off. In standby mode only scans and quarantine work — '
        'this needs the main PC back on.');
    return;
  }
  try {
    final r = await PcLink.action(pc, action, args);
    if (!context.mounted) return;
    if (r['job'] != null) {
      await Navigator.of(context).push(MaterialPageRoute(
          builder: (_) => JobPage(pc: pc, id: '${r['job']}', title: title ?? '${r['message'] ?? 'Working'}')));
    } else if (r['commands'] is List && (r['commands'] as List).isNotEmpty) {
      await _showCommands(context, title ?? 'Commands', (r['commands'] as List).cast<Map<String, dynamic>>());
    } else {
      _snack(context, '${r['message'] ?? (r['ok'] == true ? 'Done' : 'Failed')}');
    }
  } on PcError catch (e) {
    if (context.mounted) _snack(context, e.message);
  }
}

/// Show a list of {label, cmd} the PC returned (e.g. the hardening commands), each copyable.
Future<void> _showCommands(BuildContext context, String title, List<Map<String, dynamic>> cmds) async {
  await showDialog<void>(
    context: context,
    builder: (ctx) => AlertDialog(
      title: Text(title),
      content: SizedBox(
        width: double.maxFinite,
        child: ListView(shrinkWrap: true, children: [
          for (final c in cmds)
            ListTile(
              dense: true,
              contentPadding: EdgeInsets.zero,
              title: Text('${c['label'] ?? ''}'),
              subtitle: Text('${c['cmd'] ?? ''}',
                  style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
              trailing: IconButton(
                icon: const Icon(Icons.copy, size: 18),
                tooltip: 'Copy',
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: '${c['cmd'] ?? ''}'));
                  _snack(ctx, 'Copied');
                },
              ),
            ),
        ]),
      ),
      actions: [
        TextButton(
          onPressed: () {
            Clipboard.setData(ClipboardData(
                text: cmds.map((c) => '${c['label']}\n${c['cmd']}').join('\n\n')));
            _snack(ctx, 'All copied');
          },
          child: const Text('Copy all'),
        ),
        FilledButton(onPressed: () => Navigator.pop(ctx), child: const Text('Close')),
      ],
    ),
  );
}

class JobPage extends StatefulWidget {
  const JobPage({super.key, required this.pc, required this.id, required this.title});
  final PairedPc pc;
  final String id;
  final String title;

  @override
  State<JobPage> createState() => _JobPageState();
}

class _JobPageState extends State<JobPage> {
  Map<String, dynamic>? _j;
  String _err = '';

  @override
  void initState() {
    super.initState();
    PcLink.waitJob(widget.pc, widget.id, onTick: (j) {
      if (mounted) setState(() => _j = j);
    }).then((j) {
      if (mounted) setState(() => _j = j);
    }).catchError((e) {
      if (mounted) setState(() => _err = '$e');
    });
  }

  @override
  Widget build(BuildContext context) {
    final j = _j;
    final done = j?['done'] == true;
    final text = '${j?['text'] ?? j?['message'] ?? ''}';
    return Scaffold(
      appBar: AppBar(title: Text(widget.title, overflow: TextOverflow.ellipsis), actions: [
        if (text.isNotEmpty)
          IconButton(
              tooltip: 'Copy',
              icon: const Icon(Icons.copy),
              onPressed: () {
                Clipboard.setData(ClipboardData(text: text));
                _snack(context, 'Copied');
              }),
      ]),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        if (!done && _err.isEmpty) const LinearProgressIndicator(),
        const SizedBox(height: 8),
        Text(
            _err.isNotEmpty
                ? _err
                : !done
                    ? 'The PC is working on it...'
                    : j?['ok'] == false
                        ? 'Did not work'
                        : 'Finished',
            style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        SelectableText(text, style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
      ]),
    );
  }
}

// ------------------------------------------------------------------ alerts
class AlertsTab extends StatefulWidget {
  const AlertsTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  State<AlertsTab> createState() => _AlertsTabState();
}

// Which filter the user is viewing. "Needs you" = manual, still-open alerts the brain can't fix by itself;
// "Auto" = ones the brain is handling or has fixed; "Fixed" = resolved; "All" = everything (Rakesh, 30 Nov:
// the flat list was a wall of errors - group by priority, let me filter and fold the noise away).
enum _AlertFilter { needsYou, auto, fixed, all }

class _AlertsTabState extends State<AlertsTab> {
  _AlertFilter _filter = _AlertFilter.needsYou;
  final Set<int> _collapsed = {}; // priorities the user folded shut
  AlertBrain _brain = AlertBrain.empty(); // on-phone ML tree that learns which alerts are real here
  bool _showNoise = false;
  Future<int>? _unreadFuture; // memoized so AlertsTab's own poll-driven rebuilds don't re-read SharedPrefs

  @override
  void initState() {
    super.initState();
    _loadBrain();
  }

  Future<void> _loadBrain() async {
    final b = await AlertBrain.load();
    if (mounted) setState(() => _brain = b);
  }

  /// Open, not a fix-now (P1), and the alert brain is confident it's noise here - folded into its own section
  /// at the bottom of "Needs you" instead of hidden (a wrong guess costs one tap, never a missed alert).
  bool _probablyNoise(Map a, Map<String, String> cats) =>
      ((a['prio'] as num?) ?? 3).toInt() != 1 && _brain.score(a, deviceCat: cats).likelyNoise;

  bool _isAuto(Map a) =>
      a['status'] == 'fixed' || a['autofix'] == 'trying' || a['autofix'] == 'done' || a['auto_safe'] == true;

  bool _matches(Map a) {
    switch (_filter) {
      case _AlertFilter.all:
        return true;
      case _AlertFilter.fixed:
        return a['status'] == 'fixed';
      case _AlertFilter.auto:
        return a['status'] != 'fixed' && _isAuto(a);
      case _AlertFilter.needsYou:
        // real issues only: hide likely-false alarms (warm SSD, signed app, cloud 'beacon', power-cut restarts)
        // so the few that truly need you aren't buried (Rakesh, 10 Dec).
        return a['status'] == 'open' && !_isAuto(a) && a['verdict'] != 'likely_false';
    }
  }

  static const _prioName = {1: 'Fix now', 2: 'Fix today', 3: 'This week'};

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final all = _ms(widget.s['alerts']);
    final cats = deviceCategories(widget.s);
    final open = all.where((a) => a['status'] == 'open').toList();
    final needsYouAll = open.where((a) => !_isAuto(a) && a['verdict'] != 'likely_false').toList();
    final noise = needsYouAll.where((a) => _probablyNoise(a, cats)).toList();
    final needsYou = needsYouAll.length - noise.length;
    final autoCount = all.where((a) => a['status'] != 'fixed' && _isAuto(a)).length;
    final fixedCount = all.where((a) => a['status'] == 'fixed').length;

    // group the filtered alerts by priority (1/2/3), each sorted newest-first inside
    final shown = all
        .where(_matches)
        .where((a) => _filter != _AlertFilter.needsYou || !_probablyNoise(a, cats))
        .toList();
    final byPrio = <int, List<Map<String, dynamic>>>{};
    for (final a in shown) {
      (byPrio[((a['prio'] as num?) ?? 3).toInt()] ??= []).add(a);
    }
    // most-likely-real first (the alert brain's score), then newest first
    final scoreOf = {for (final a in shown) a: _brain.score(a, deviceCat: cats).p};
    for (final list in byPrio.values) {
      list.sort((a, b) {
        final d = (scoreOf[b]! - scoreOf[a]!);
        if (d.abs() > 0.05) return d > 0 ? 1 : -1;
        return ((b['t'] as num?) ?? 0).compareTo((a['t'] as num?) ?? 0);
      });
    }
    final prios = byPrio.keys.toList()..sort();

    return RefreshIndicator(
      onRefresh: widget.onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        // one-line headline so the most important number is obvious at a glance
        Card(
          color: needsYou > 0 ? Colors.red.withValues(alpha: 0.08) : Colors.green.withValues(alpha: 0.08),
          child: ListTile(
            leading: Icon(needsYou > 0 ? Icons.priority_high : Icons.check_circle,
                color: needsYou > 0 ? Colors.red.shade700 : Colors.green.shade700),
            title: Text(needsYou > 0 ? '$needsYou need your attention' : 'Nothing needs you',
                style: t.titleMedium),
            subtitle: Text((needsYou > 0
                    ? 'The brain is handling the rest automatically.'
                    : 'The brain is handling everything it can on its own.') +
                (noise.isNotEmpty ? ' ${noise.length} more look like noise (folded below).' : '')),
          ),
        ),
        const SizedBox(height: 8),
        // Fix all open alerts in one tap (Rakesh, 10 Dec): auto-fix the safe ones, close the false alarms, leave
        // the real ones. Same action the desktop 'Fix all' button runs.
        FilledButton.icon(
          icon: const Icon(Icons.auto_fix_high),
          label: const Text('Fix all alerts'),
          onPressed: () async {
            final go = await _confirm(context, 'Fix all alerts',
                'Auto-fix every safe alert, close the false alarms, and leave only the ones that need you '
                '(a real breach, a failing disk). Continue?');
            if (go && context.mounted) await runOnPc(context, 'fix_all', const {}, title: 'Fix all alerts');
          },
        ),
        const SizedBox(height: 8),
        // Notification history - the alerts that were pushed to this phone, viewable even when the office PC is
        // off or unreachable (Rakesh, 10 Dec: couldn't see notification history on mobile; 25 Dec 12:27: "use
        // notification history more better" - 9.121 adds unread badge, day grouping, search, filter chips,
        // mark-all-read, long-press copy and 1000-item cap so a month survives).
        // 1.133.1 (Rakesh, 25 Dec 14:16: "account is refreshing again and again in the app which are
        // making data refresh reset from agents"): the FutureBuilder was recomputing on every parent
        // rebuild - and AlertsTab rebuilds on every state poll - which cascaded SharedPreferences reads
        // into visible 'refreshing' churn. Memoize the future in a field so it only re-runs when the
        // sheet closes (_unreadFuture is set once in initState + reset in the onTap callback).
        FutureBuilder<int>(
          future: _unreadFuture ??= NotifyService.unreadCount(),
          builder: (ctx, snap) {
            final unread = snap.data ?? 0;
            return Card(
              child: ListTile(
                leading: Stack(clipBehavior: Clip.none, children: [
                  Icon(Icons.history, color: Colors.indigo.shade400),
                  if (unread > 0) Positioned(
                    right: -6, top: -4,
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 5, vertical: 1),
                      decoration: BoxDecoration(color: Colors.orange.shade700, borderRadius: BorderRadius.circular(8)),
                      constraints: const BoxConstraints(minWidth: 16, minHeight: 16),
                      child: Text(unread > 99 ? '99+' : '$unread',
                          style: const TextStyle(color: Colors.white, fontSize: 10, fontWeight: FontWeight.bold),
                          textAlign: TextAlign.center),
                    ),
                  ),
                ]),
                title: const Text('Notification history'),
                subtitle: Text(unread > 0
                    ? '$unread unread · tap to search and filter'
                    : 'Search, filter, group by day'),
                trailing: const Icon(Icons.chevron_right),
                onTap: () async {
                  await showModalBottomSheet(
                      context: context, isScrollControlled: true, builder: (_) => const _NotifHistorySheet());
                  if (context.mounted) setState(() => _unreadFuture = NotifyService.unreadCount());
                },
              ),
            );
          },
        ),
        const SizedBox(height: 8),
        // filter chips - default to "Needs you" so the screen isn't a wall of noise
        Wrap(spacing: 8, children: [
          _chip('Needs you', needsYou, _AlertFilter.needsYou, Colors.red.shade700),
          _chip('Auto-handled', autoCount, _AlertFilter.auto, Colors.blue.shade700),
          _chip('Fixed', fixedCount, _AlertFilter.fixed, Colors.green.shade700),
          _chip('All', all.length, _AlertFilter.all, Colors.grey.shade700),
        ]),
        const SizedBox(height: 8),
        if (_ms(widget.s['pending_approval']).isNotEmpty) ...[
          Text('Needs your approval', style: t.titleMedium?.copyWith(color: Colors.orange.shade800)),
          const Text('The brain found a fix but wants your OK before changing the router.',
              style: TextStyle(fontSize: 12, color: Colors.grey)),
          for (final p in _ms(widget.s['pending_approval']))
            Card(
              color: Colors.orange.withValues(alpha: 0.08),
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text('${p['title'] ?? p['text']}', style: const TextStyle(fontWeight: FontWeight.bold)),
                  const SizedBox(height: 4),
                  Text('Fix: ${p['fix']}', style: t.bodySmall),
                  const SizedBox(height: 8),
                  Wrap(spacing: 8, children: [
                    FilledButton.icon(
                      icon: const Icon(Icons.check, size: 18),
                      label: const Text('Approve'),
                      onPressed: () async {
                        if (!await _confirm(context, 'Approve fix',
                            '${p['fix']}.\n\nThe PC applies this on the router now.')) return;
                        if (context.mounted) {
                          await _brain.teach(p, true, how: 'approve', deviceCat: deviceCategories(widget.s));
                          if (!context.mounted) return;
                          await runOnPc(context, 'alert_fix', {'id': p['id'], 'n': 0}, title: '${p['fix']}');
                          await widget.onRefresh();
                        }
                      },
                    ),
                    OutlinedButton.icon(
                      icon: const Icon(Icons.close, size: 18),
                      label: const Text('Reject'),
                      onPressed: () async {
                        await _brain.teach(p, false, how: 'reject', deviceCat: deviceCategories(widget.s));
                        if (!context.mounted) return;
                        await runOnPc(context, 'approve_reject', {'id': p['id']});
                        await widget.onRefresh();
                      },
                    ),
                    TextButton.icon(
                      icon: const Icon(Icons.copy, size: 18),
                      label: const Text('Ask Claude'),
                      onPressed: () {
                        Clipboard.setData(ClipboardData(
                            text: 'Network Doctor alert needs a decision:\n'
                                '${p['title'] ?? p['text']}\n${p['why'] ?? ''}\nProposed fix: ${p['fix']}'));
                        _snack(context, 'Copied - paste it to Claude');
                      },
                    ),
                  ]),
                ]),
              ),
            ),
          const Divider(),
        ],
        if (all.isNotEmpty && all.first['id'] == null)
          const Card(child: ListTile(title: Text('Update Network Doctor on the PC to 3.16 to fix alerts from the phone.'))),
        if (shown.isEmpty)
          const Card(child: ListTile(leading: Icon(Icons.check_circle, color: Colors.green), title: Text('Nothing here'))),
        // grouped by priority, each a collapsible section - P1 open, lower ones foldable so the list stays short
        for (final p in prios) ...[
          _sectionHeader(p, byPrio[p]!.length),
          if (!_collapsed.contains(p))
            for (final a in byPrio[p]!) _alertCard(context, a, t, cats),
        ],
        if (_filter == _AlertFilter.needsYou && noise.isNotEmpty) ...[
          InkWell(
            onTap: () => setState(() => _showNoise = !_showNoise),
            child: Padding(
              padding: const EdgeInsets.only(top: 14, bottom: 4, left: 4, right: 4),
              child: Row(children: [
                Icon(Icons.psychology_alt, size: 18, color: Colors.grey.shade600),
                const SizedBox(width: 8),
                Expanded(
                  child: Text('Probably noise (${noise.length}) - learned from your answers',
                      style: TextStyle(fontWeight: FontWeight.bold, color: Colors.grey.shade700)),
                ),
                Icon(_showNoise ? Icons.expand_less : Icons.expand_more, size: 20, color: Colors.grey),
              ]),
            ),
          ),
          if (_showNoise)
            for (final a in noise) _alertCard(context, a, t, cats),
        ],
        const SizedBox(height: 12),
        _brainCard(t),
      ]),
    );
  }

  Widget _chip(String label, int n, _AlertFilter f, Color c) {
    final sel = _filter == f;
    return ChoiceChip(
      label: Text(n > 0 ? '$label ($n)' : label),
      selected: sel,
      selectedColor: c.withValues(alpha: 0.18),
      onSelected: (_) => setState(() => _filter = f),
    );
  }

  Widget _sectionHeader(int prio, int count) {
    final folded = _collapsed.contains(prio);
    final c = prioColor(prio);
    return InkWell(
      onTap: () => setState(() => folded ? _collapsed.remove(prio) : _collapsed.add(prio)),
      child: Padding(
        padding: const EdgeInsets.only(top: 10, bottom: 4, left: 4, right: 4),
        child: Row(children: [
          Container(width: 10, height: 10, decoration: BoxDecoration(color: c, shape: BoxShape.circle)),
          const SizedBox(width: 8),
          Text('${_prioName[prio] ?? 'Other'}  ($count)',
              style: TextStyle(fontWeight: FontWeight.bold, color: c)),
          const Spacer(),
          Icon(folded ? Icons.expand_more : Icons.expand_less, size: 20, color: Colors.grey),
        ]),
      ),
    );
  }

  Widget _brainCard(TextTheme t) {
    final acc = _brain.accuracy;
    final n = _brain.answers;
    return Card(
      child: ListTile(
        leading: Icon(Icons.psychology, color: Colors.purple.shade400),
        title: const Text('Alert brain (learns on this phone)'),
        subtitle: Text(n == 0
            ? 'Open an alert and answer "Real problem" or "False alarm" - it learns what matters in your office.'
            : 'Learned from $n answer${n == 1 ? '' : 's'}'
                '${acc != null ? ' · right ${(acc * 100).round()}% of the time on your past answers' : ''}'
                '${_brain.trained ? '' : ' · needs a few real and false answers to start'}'),
        trailing: n == 0
            ? null
            : IconButton(
                tooltip: 'Forget what it learned',
                icon: const Icon(Icons.restart_alt),
                onPressed: () async {
                  if (!await _confirm(context, 'Forget the alert brain?',
                      'Deletes the $n answers stored on this phone. Alerts are not changed.')) return;
                  await _brain.forget();
                  if (mounted) setState(() {});
                },
              ),
      ),
    );
  }

  Widget _alertCard(BuildContext context, Map<String, dynamic> a, TextTheme t, Map<String, String> cats) {
    final bs = _brain.score(a, deviceCat: cats);
    final bc = bs.p >= 0.7 ? Colors.red.shade700 : (bs.p >= 0.3 ? Colors.orange.shade800 : Colors.grey.shade600);
    final fixed = a['status'] == 'fixed';
    final trying = a['autofix'] == 'trying';
    final auto = _isAuto(a);
    // a small badge tells the user at a glance who's handling it
    final (badgeText, badgeColor) = fixed
        ? ('Fixed', Colors.green.shade700)
        : trying
            ? ('Auto-fixing', Colors.blue.shade700)
            : auto
                ? ('Auto', Colors.blue.shade400)
                : ('Needs you', Colors.red.shade700);
    final count = ((a['count'] as num?) ?? 1).toInt();
    return Card(
      child: ListTile(
        leading: Icon(fixed ? Icons.check_circle : (trying ? Icons.autorenew : Icons.warning_amber_rounded),
            color: fixed ? Colors.green : prioColor(a['prio'] as num?)),
        title: Text('${a['title'] ?? a['text']}', maxLines: 2, overflow: TextOverflow.ellipsis),
        subtitle: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          const SizedBox(height: 2),
          Wrap(spacing: 6, runSpacing: 2, crossAxisAlignment: WrapCrossAlignment.center, children: [
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 1),
              decoration: BoxDecoration(color: badgeColor.withValues(alpha: 0.14), borderRadius: BorderRadius.circular(4)),
              child: Text(badgeText, style: TextStyle(fontSize: 11, color: badgeColor, fontWeight: FontWeight.w600)),
            ),
            Text(hhmm((a['t'] as num?) ?? 0), style: t.bodySmall),
            if (count > 1) Text('· $count×', style: t.bodySmall),
            if (!fixed)
              Tooltip(
                message: bs.reason,
                child: Text('· ${bs.learned ? 'AI' : 'est.'} ${bs.percent}% real',
                    style: t.bodySmall?.copyWith(color: bc, fontWeight: FontWeight.w600)),
              ),
          ]),
          const SizedBox(height: 2),
          Text('Fix: ${a['fix']}', style: t.bodySmall, maxLines: 2, overflow: TextOverflow.ellipsis),
          if ((a['auto_note'] ?? '').toString().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 2),
              child: Text('${a['auto_note']}',
                  style: t.bodySmall?.copyWith(color: Colors.orange.shade800, fontStyle: FontStyle.italic)),
            ),
        ]),
        isThreeLine: true,
        trailing: const Icon(Icons.chevron_right),
        onTap: () => Navigator.of(context)
            .push(MaterialPageRoute(builder: (_) => TroubleshootPage(alert: a, s: widget.s)))
            .then((_) async {
          await _loadBrain(); // pick up an answer given on that page
          await widget.onRefresh();
        }),
      ),
    );
  }
}

// ------------------------------------------------------------------ auto-fixes (with Undo)
class AutoFixesTab extends StatelessWidget {
  const AutoFixesTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  Color _statusColor(String st) => switch (st) {
        'applied' => Colors.blue.shade700,
        'ok' => Colors.green.shade700,
        'undone' => Colors.grey.shade600,
        'auto_undone' => Colors.deepOrange.shade700,
        'failed' => Colors.red.shade700,
        _ => Colors.grey,
      };

  String _statusText(String st) => switch (st) {
        'applied' => 'Applied - watching for a new problem',
        'ok' => 'Applied - no new problem since',
        'undone' => 'Undone',
        'auto_undone' => 'Undone automatically (a new issue appeared)',
        'failed' => 'Failed',
        _ => st,
      };

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final fixes = _ms(s['fixes']);
    final stats = _ms(s['fix_stats']);
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        if (stats.isNotEmpty) ...[
          Text('How reliable each kind of fix has been', style: t.titleSmall),
          const SizedBox(height: 4),
          Wrap(spacing: 8, runSpacing: 8, children: [
            for (final r in stats)
              Chip(label: Text('${r['kind']}: ${r['confidence']}% (${r['tries']} tries, ${r['undone']} undone)')),
          ]),
          const SizedBox(height: 12),
        ],
        if (fixes.isEmpty)
          const Card(child: ListTile(leading: Icon(Icons.auto_fix_high), title: Text('No auto-fixes applied yet'))),
        for (final f in fixes)
          Card(
            child: ListTile(
              leading: Icon(Icons.build_circle, color: _statusColor('${f['status']}')),
              title: Text('${f['title']}', maxLines: 2, overflow: TextOverflow.ellipsis),
              subtitle: Text('${f['kind']} · ${f['mac'] ?? f['ip'] ?? ''} · ${hhmm((f['at'] as num?) ?? 0)}\n'
                  '${_statusText('${f['status']}')}${'${f['note'] ?? ''}'.isNotEmpty ? ' - ${f['note']}' : ''}',
                  style: t.bodySmall),
              isThreeLine: true,
              trailing: f['undoable'] == true && (f['status'] == 'applied' || f['status'] == 'ok')
                  ? TextButton(
                      onPressed: () async {
                        if (!await _confirm(context, 'Undo this fix?', '${f['title']}')) return;
                        if (!context.mounted) return;
                        await runOnPc(context, 'undo_fix', {'id': f['id']}, title: 'Undoing ${f['title']}');
                        await onRefresh();
                      },
                      child: const Text('Undo'))
                  : null,
            ),
          ),
      ]),
    );
  }
}

class TroubleshootPage extends StatefulWidget {
  const TroubleshootPage({super.key, required this.alert, this.s = const {}});
  final Map<String, dynamic> alert;
  final Map<String, dynamic> s;

  @override
  State<TroubleshootPage> createState() => _TroubleshootPageState();
}

class _TroubleshootPageState extends State<TroubleshootPage> {
  final _done = <int>{};
  AlertBrain? _brain;

  @override
  void initState() {
    super.initState();
    AlertBrain.load().then((b) {
      if (mounted) setState(() => _brain = b);
    });
  }

  Future<void> _teach(bool real, String how) async {
    final b = _brain ?? await AlertBrain.load();
    await b.teach(widget.alert, real, how: how, deviceCat: deviceCategories(widget.s));
    if (mounted) setState(() => _brain = b);
  }

  Widget _brainBox(Map<String, dynamic> a, TextTheme t) {
    final b = _brain;
    if (b == null || a['id'] == null) return const SizedBox.shrink();
    final bs = b.score(a, deviceCat: deviceCategories(widget.s));
    final mine = b.answerFor('${a['id']}');
    return Card(
      color: Colors.purple.withValues(alpha: 0.06),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            Icon(Icons.psychology, color: Colors.purple.shade400),
            const SizedBox(width: 8),
            Expanded(child: Text('Alert brain: ${bs.percent}% likely a real problem', style: t.titleSmall)),
          ]),
          const SizedBox(height: 4),
          Text('Why: ${bs.reason}', style: t.bodySmall),
          const SizedBox(height: 8),
          Text(mine == null ? 'Is this a real problem in your office? Your answer teaches it.' : 'Thanks - it learned this.',
              style: t.bodySmall),
          const SizedBox(height: 6),
          Wrap(spacing: 8, children: [
            ChoiceChip(
              avatar: const Icon(Icons.thumb_up_alt_outlined, size: 18),
              label: const Text('Real problem'),
              selected: mine == 1,
              onSelected: (_) => _teach(true, 'answer'),
            ),
            ChoiceChip(
              avatar: const Icon(Icons.thumb_down_alt_outlined, size: 18),
              label: const Text('False alarm'),
              selected: mine == 0,
              onSelected: (_) => _teach(false, 'answer'),
            ),
          ]),
        ]),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final a = widget.alert;
    final t = Theme.of(context).textTheme;
    final steps = ((a['steps'] as List?) ?? const []).map((e) => '$e').toList();
    final fixes = ((a['fixes'] as List?) ?? const []).map((e) => '$e').toList();
    final pcFixes = ((a['pc_fixes'] as List?) ?? const []).map((e) => '$e').toList();
    return Scaffold(
      appBar: AppBar(title: const Text('Troubleshoot')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Wrap(spacing: 8, crossAxisAlignment: WrapCrossAlignment.center, children: [
          Chip(
              label: Text('${a['prio_text']}', style: const TextStyle(color: Colors.white)),
              backgroundColor: prioColor(a['prio'] as num?)),
          Text(hhmm((a['t'] as num?) ?? 0), style: t.bodySmall),
        ]),
        Text('${a['title'] ?? a['text']}', style: t.titleLarge),
        const SizedBox(height: 4),
        Text('${a['text']}', style: t.bodySmall),
        const SizedBox(height: 10),
        if ('${a['why'] ?? ''}'.isNotEmpty) Text('${a['why']}'),
        const SizedBox(height: 8),
        _brainBox(a, t),
        const SizedBox(height: 8),
        Text('Fix: ${a['fix']}', style: t.titleSmall),
        const SizedBox(height: 8),
        // The REAL fix for this kind of alert, run on the office PC it is about (Rakesh, 11 Dec: Fix now didn't
        // work - the only button was a dead-end "Open Root cause"). For a disk/slow/crash/breach alert this sends
        // the matching repair (Free & check disk, Security clean, Blue-screen repair...) to that PC's agent.
        // A flagged risky download: keep-or-remove, decided with the user (Rakesh, 12 Dec).
        if (a['pc_choices'] is List && (a['pc_choices'] as List).isNotEmpty) ...[
          for (final ch in (a['pc_choices'] as List).cast<Map<String, dynamic>>())
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: FilledButton.icon(
                icon: Icon('${ch['job']}'.startsWith('approve') ? Icons.check_circle : Icons.delete_forever),
                label: Text('${ch['label']} on ${a['pc'] ?? 'the PC'}'),
                style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
                onPressed: () async {
                  final pcName = '${a['pc'] ?? ''}';
                  if (!await _confirm(context, '${ch['label']}',
                      '${'${ch['job']}'.startsWith('approve') ? 'Keep the flagged download(s) on this PC and stop flagging them' : 'Remove the flagged download(s) (moved to quarantine, undoable)'}. Continue?')) return;
                  if (context.mounted) {
                    await runOnPc(context, '${ch['job']}', {if (pcName.isNotEmpty) 'pc': pcName},
                        title: '${ch['label']}');
                  }
                },
              ),
            ),
          const SizedBox(height: 8),
        ],
        if ('${a['pc_job'] ?? ''}'.isNotEmpty) ...[
          FilledButton.icon(
            icon: const Icon(Icons.build_circle),
            label: Text('${a['pc_job_label'] ?? 'Fix'} on ${a['pc'] ?? 'the PC'}'),
            style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(48)),
            onPressed: () async {
              final pcName = '${a['pc'] ?? ''}';
              if (!await _confirm(context, '${a['pc_job_label']} on ${pcName.isEmpty ? 'the PC' : pcName}',
                  'The PC agent runs this safe repair within ~2 minutes. Continue?')) return;
              await _teach(true, 'fix');
              if (context.mounted) {
                await runOnPc(context, '${a['pc_job']}', {if (pcName.isNotEmpty) 'pc': pcName},
                    title: '${a['pc_job_label']}');
              }
            },
          ),
          const SizedBox(height: 8),
        ],
        // Root cause: the full fixer summary + appearance patterns (secondary now that the real fix is above).
        OutlinedButton.icon(
          icon: const Icon(Icons.travel_explore),
          label: const Text('Open Root cause'),
          onPressed: () => Navigator.of(context)
              .push(MaterialPageRoute(builder: (_) => RootCausePage(s: widget.s, focusItem: '${a['title'] ?? a['text'] ?? ''}'))),
        ),
        const SizedBox(height: 12),
        if (fixes.isNotEmpty) ...[
          Text('Fix it automatically', style: t.titleMedium),
          for (var i = 0; i < fixes.length; i++)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 4),
              child: FilledButton.icon(
                icon: const Icon(Icons.build),
                label: Text(fixes[i]),
                onPressed: () async {
                  if (!await _confirm(context, fixes[i], 'The PC sends this to the router now. Continue?')) return;
                  await _teach(true, 'fix');
                  if (context.mounted) await runOnPc(context, 'alert_fix', {'id': a['id'], 'n': i}, title: fixes[i]);
                },
              ),
            ),
        ],
        for (final f in pcFixes)
          Card(
              child: ListTile(
                  dense: true,
                  title: const Text('On a PC (copy and run in Command Prompt)'),
                  subtitle: SelectableText(f, style: const TextStyle(fontFamily: 'monospace', fontSize: 12)))),
        const SizedBox(height: 12),
        Text('Step by step', style: t.titleMedium),
        for (var i = 0; i < steps.length; i++)
          CheckboxListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            controlAffinity: ListTileControlAffinity.leading,
            value: _done.contains(i),
            onChanged: (v) => setState(() => v == true ? _done.add(i) : _done.remove(i)),
            title: Text('${i + 1}. ${steps[i]}'),
          ),
        const SizedBox(height: 12),
        Wrap(spacing: 8, runSpacing: 8, children: [
          OutlinedButton.icon(
              icon: const Icon(Icons.refresh),
              label: const Text('Re-check now'),
              onPressed: () => runOnPc(context, 'quick', {})),
          if (a['id'] != null)
            FilledButton.tonalIcon(
              icon: Icon(a['status'] == 'fixed' ? Icons.undo : Icons.check),
              label: Text(a['status'] == 'fixed' ? 'Re-open' : 'Mark fixed'),
              onPressed: () async {
                if (a['status'] != 'fixed') await _teach(true, 'fixed');
                if (!context.mounted) return;
                await runOnPc(context, 'alert_status', {'id': a['id'], 'status': a['status'] == 'fixed' ? 'open' : 'fixed'});
                if (context.mounted) Navigator.pop(context);
              },
            ),
          // A worn SSD / failing disk can't be fixed by software - acknowledge it (disk being replaced) so it
          // stops re-alerting but stays on record (Rakesh, 11 Dec).
          if (a['id'] != null &&
              RegExp(r'disk|ssd|sector|wear|smart|life used', caseSensitive: false)
                  .hasMatch('${a['text'] ?? ''}${a['title'] ?? ''}'))
            OutlinedButton.icon(
              icon: const Icon(Icons.inventory_2_outlined),
              label: const Text('Replacing disk — acknowledge'),
              onPressed: () async {
                if (!await _confirm(context, 'Acknowledge this disk',
                    'Mark this disk as being replaced? The alert stops repeating (physical wear can\'t be fixed '
                    'by software), but stays on record. Use the "Disk health (all PCs)" list to plan replacements.')) {
                  return;
                }
                if (!context.mounted) return;
                await runOnPc(context, 'ack_alert', {'id': a['id']});
                if (context.mounted) Navigator.pop(context);
              },
            ),
          OutlinedButton.icon(
            icon: const Icon(Icons.copy),
            label: const Text('Copy steps'),
            onPressed: () {
              Clipboard.setData(ClipboardData(
                  text: '${a['prio_text']}: ${a['title'] ?? a['text']}\nFix: ${a['fix']}\n'
                      '${[for (var i = 0; i < steps.length; i++) '${i + 1}. ${steps[i]}'].join('\n')}'));
              _snack(context, 'Copied');
            },
          ),
        ]),
      ]),
    );
  }
}

// ------------------------------------------------------------------ Root cause (full screen, phone-first)
/// A dedicated, full-screen Root cause / fixer summary for the phone - deliberately richer than the Windows app:
/// a headline bar, false-alarm vs genuine split, per-signal appearance patterns across all PCs, the auto-fixer's
/// learned track record, and recent auto-fixes. Reads s['fixer_summary'] from the live snapshot (Rakesh, 10 Dec:
/// "Root cause not even available" + "I want my phone app more advanced than the Windows app").
class RootCausePage extends StatelessWidget {
  const RootCausePage({super.key, required this.s, this.focusItem = ''});
  final Map<String, dynamic> s;
  final String focusItem;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final fx = Map<String, dynamic>.from((s['fixer_summary'] as Map?) ?? const {});
    final signals = ((fx['signals'] as List?) ?? const []).cast<Map>();
    final fixer = ((fx['fixer'] as List?) ?? const []).cast<Map>();
    final recent = ((fx['fixer_recent'] as List?) ?? const []).cast<Map>();
    final falseSig = signals.where((x) => x['verdict'] == 'likely_false').toList();
    final genuine = signals.where((x) => x['verdict'] == 'genuine').toList();
    final check = signals.where((x) => x['verdict'] == 'check').toList();

    Widget sigCard(Map x, {bool muted = false}) {
      final pcs = (x['pcs'] as List?) ?? const [];
      final burst = (x['burst'] is num) ? (x['burst'] as num).toInt() : 0;
      return Card(
        child: ListTile(
          leading: Icon(
            x['verdict'] == 'genuine'
                ? Icons.gpp_bad
                : x['verdict'] == 'likely_false'
                    ? Icons.verified_user
                    : Icons.help_outline,
            color: x['verdict'] == 'genuine'
                ? Colors.red.shade700
                : x['verdict'] == 'likely_false'
                    ? Colors.grey
                    : Colors.orange.shade800,
          ),
          title: Text('${x['kind']}: ${x['item']}',
              style: muted ? t.bodyMedium?.copyWith(color: Colors.grey) : null),
          subtitle: Text(
            'on ${x['pc_count']} PC(s) · ${x['count']}× · ${x['first']}→${x['last']}'
            '${burst > 1 ? ' · $burst in one minute' : ''}'
            '${(pcs.isNotEmpty && (x['pc_count'] ?? 0) <= 8) ? '\nPCs: ${pcs.join(', ')}' : ''}'
            '${(x['sample_detail'] ?? '').toString().isNotEmpty ? '\n${x['sample_detail']}' : ''}',
            style: t.bodySmall,
          ),
          isThreeLine: true,
        ),
      );
    }

    return Scaffold(
      appBar: AppBar(title: const Text('Root cause'), actions: [
        IconButton(
            tooltip: 'How this is decided',
            icon: const Icon(Icons.info_outline),
            onPressed: () => showDialog(
                context: context,
                builder: (_) => AlertDialog(
                      title: const Text('How Root cause decides'),
                      content: const Text(
                          'The same signal on many PCs at once is almost never a real breach — it is marked a '
                          'likely false alarm. A program calling out to the internet on one PC is the strongest '
                          'sign of a real breach and is marked REAL. The auto-fixer learns from every fix it '
                          'applies, so its confidence per problem type improves over time.'),
                      actions: [TextButton(onPressed: () => Navigator.pop(context), child: const Text('OK'))],
                    ))),
      ]),
      body: fx.isEmpty
          ? const Center(
              child: Padding(
                  padding: EdgeInsets.all(24),
                  child: Text('No root-cause data from the PC yet. The PC app needs to be running (it is off at '
                      'night). Pull to refresh on the previous screen once it is on.',
                      textAlign: TextAlign.center)))
          : ListView(padding: const EdgeInsets.all(12), children: [
              Card(
                color: Theme.of(context).colorScheme.surfaceContainerHighest,
                child: Padding(
                  padding: const EdgeInsets.all(14),
                  child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Text('Across ${fx['total_pcs'] ?? '?'} PCs', style: t.titleMedium),
                    const SizedBox(height: 4),
                    Text('${fx['total_signals'] ?? 0} distinct signals · fixer auto-solved ${fx['solved'] ?? 0} · '
                        '${fx['open'] ?? 0} need a look · ${fx['false'] ?? 0} likely false alarms'),
                  ]),
                ),
              ),
              if (genuine.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text('Real / needs attention', style: t.titleMedium),
                for (final x in genuine) sigCard(x),
              ],
              if (check.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text('Worth checking', style: t.titleMedium),
                for (final x in check) sigCard(x),
              ],
              if (falseSig.isNotEmpty) ...[
                const SizedBox(height: 6),
                Text('Likely false alarms (${falseSig.length})', style: t.titleMedium),
                Text('Same signal fired on many PCs at once — not real breaches.', style: t.bodySmall),
                for (final x in falseSig) sigCard(x, muted: true),
              ],
              if (fixer.isNotEmpty) ...[
                const SizedBox(height: 10),
                Text('Auto-fixer track record', style: t.titleMedium),
                for (final r in fixer)
                  Card(
                    child: ListTile(
                      dense: true,
                      leading: const Icon(Icons.auto_fix_high, color: Colors.indigo),
                      title: Text('${r['kind']}'),
                      subtitle: Text('tried ${r['tries']} · solved ${r['ok']} · undone ${r['undone']}'),
                      trailing: Text('${r['confidence']}%',
                          style: t.titleMedium?.copyWith(
                              color: (r['confidence'] is num && (r['confidence'] as num) >= 80)
                                  ? Colors.green.shade700
                                  : Colors.orange.shade800)),
                    ),
                  ),
              ],
              if (recent.isNotEmpty) ...[
                const SizedBox(height: 10),
                Text('Recent auto-fixes', style: t.titleMedium),
                for (final r in recent)
                  Card(
                    child: ListTile(
                      dense: true,
                      leading: Icon(
                          '${r['status']}' == 'ok' || '${r['status']}' == 'done'
                              ? Icons.check_circle
                              : '${r['status']}'.contains('undone')
                                  ? Icons.undo
                                  : Icons.schedule,
                          color: '${r['status']}' == 'ok' ? Colors.green.shade700 : Colors.grey),
                      title: Text('${r['kind']}: ${r['title']}'),
                      subtitle: Text('${r['at']} · ${r['status']}'),
                    ),
                  ),
              ],
            ]),
    );
  }
}

// ------------------------------------------------------------------ network map
class MapTab extends StatelessWidget {
  const MapTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final root = s['map'] as Map?;
    if (root == null) {
      return const Center(
          child: Padding(
              padding: EdgeInsets.all(24),
              child: Text('No network map from the PC yet (Network Doctor 3.16 or newer on the PC, after a scan).')));
    }
    final tops = _ms(root['children']);
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(8), children: [
        const Padding(
          padding: EdgeInsets.all(8),
          child: Text('Router → ports / switches / access points → devices. Red = problem, orange = warning. '
              'Tag a device with "Connected to" on the PC to place it.'),
        ),
        for (final n in tops) _MapNode(n: n, depth: 0),
      ]),
    );
  }
}

class _MapNode extends StatelessWidget {
  const _MapNode({required this.n, required this.depth});
  final Map<String, dynamic> n;
  final int depth;

  @override
  Widget build(BuildContext context) {
    final kids = _ms(n['children']);
    final bad = '${n['bad'] ?? ''}';
    final col = bad == 'critical'
        ? Colors.red.shade700
        : bad == 'warning'
            ? Colors.orange.shade800
            : null;
    final icon = switch ('${n['kind']}') {
      'router' => Icons.router,
      'port' => Icons.settings_input_hdmi,
      'gear' => Icons.hub,
      'group' => Icons.folder_open,
      'off' => Icons.power_off,
      _ => Icons.devices_other,
    };
    final title = Text('${n['label']}', style: TextStyle(color: col, fontWeight: kids.isEmpty ? null : FontWeight.w600));
    final sub = '${n['sub'] ?? ''}'.isEmpty ? null : Text('${n['sub']}', style: Theme.of(context).textTheme.bodySmall);
    if (kids.isEmpty) {
      return Padding(
        padding: EdgeInsets.only(left: 12.0 * depth),
        child: ListTile(dense: true, leading: Icon(icon, size: 18, color: col), title: title, subtitle: sub),
      );
    }
    return Padding(
      padding: EdgeInsets.only(left: 12.0 * depth),
      child: ExpansionTile(
        initiallyExpanded: depth < 1,
        leading: Icon(icon, color: col),
        title: Row(children: [Flexible(child: title), Text('  (${kids.length})')]),
        subtitle: sub,
        children: [
          // many devices on one port: a compact grid of chips instead of a long list
          if (kids.every((k) => _ms(k['children']).isEmpty) && kids.length > 6)
            Padding(
              padding: EdgeInsets.only(left: 12.0 * (depth + 1), right: 8, bottom: 8),
              child: Wrap(spacing: 6, runSpacing: 6, children: [
                for (final k in kids)
                  Chip(
                    visualDensity: VisualDensity.compact,
                    side: BorderSide(
                        color: '${k['bad']}' == 'critical'
                            ? Colors.red.shade700
                            : '${k['bad']}' == 'warning'
                                ? Colors.orange.shade800
                                : Colors.grey.shade400),
                    label: Text('${k['label']}\n${k['sub'] ?? ''}', style: const TextStyle(fontSize: 11)),
                  ),
              ]),
            )
          else
            for (final k in kids) _MapNode(n: k, depth: depth + 1),
        ],
      ),
    );
  }
}

// ------------------------------------------------------------------ health checks
class HealthTab extends StatelessWidget {
  const HealthTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final checks = _ms(s['checks']);
    final watch = _ms(s['watch']);
    final auto = Map<String, dynamic>.from((s['auto'] as Map?) ?? const {});
    final t = Theme.of(context).textTheme;
    IconData ic(String r) {
      final x = r.toLowerCase();
      if (x.startsWith('ok') || x.startsWith('pass') || x.startsWith('good')) return Icons.check_circle;
      if (x.startsWith('fail') || x.startsWith('problem') || x.startsWith('bad')) return Icons.cancel;
      return Icons.info_outline;
    }

    Color? co(String r) {
      final x = r.toLowerCase();
      if (x.startsWith('ok') || x.startsWith('pass') || x.startsWith('good')) return Colors.green.shade700;
      if (x.startsWith('fail') || x.startsWith('problem') || x.startsWith('bad')) return Colors.red.shade700;
      if (x.startsWith('warn')) return Colors.orange.shade800;
      return null;
    }

    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Card(
          child: ListTile(
            leading: const Icon(Icons.schedule),
            title: const Text('Automatic checks'),
            subtitle: Text('${auto['summary'] ?? ''}'),
            trailing: TextButton(onPressed: () => runOnPc(context, 'quick', {}), child: const Text('Check now')),
          ),
        ),
        Card(
          child: ListTile(
            leading: const Icon(Icons.history_edu),
            title: const Text('Router config backup'),
            subtitle: const Text('Saves the router\'s own settings (read-only) and shows what changed'),
            trailing: TextButton(
                onPressed: () => runOnPc(context, 'config_backup', {}, title: 'Router config backup'),
                child: const Text('Backup now')),
          ),
        ),
        if (watch.isNotEmpty) ...[
          Text('Watched devices', style: t.titleMedium),
          for (final w in watch)
            ListTile(
              dense: true,
              leading: Icon(w['down'] == true ? Icons.cancel : Icons.check_circle,
                  color: w['down'] == true ? Colors.red.shade700 : Colors.green.shade700),
              title: Text('${w['name'] ?? w['ip']}'),
              subtitle: Text('${w['ip']} · ${w['rtt'] == null ? '-' : '${w['rtt']} ms'} · down ${w['downs'] ?? 0}×'),
            ),
        ],
        Text('Health checks (last scan)', style: t.titleMedium),
        if (checks.isEmpty) const Card(child: ListTile(title: Text('Scan on the PC first'))),
        for (final c in checks)
          Card(
            child: ExpansionTile(
              leading: Icon(ic('${c['result']}'), color: co('${c['result']}')),
              title: Text('${c['name']}'),
              subtitle: Text('${c['result']}', maxLines: 2, overflow: TextOverflow.ellipsis),
              childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              children: [Text('${c['detail'] ?? ''}')],
            ),
          ),
      ]),
    );
  }
}

// ------------------------------------------------------------------ tools
class PcToolsTab extends StatefulWidget {
  const PcToolsTab({super.key, required this.s, this.only});
  final Map<String, dynamic> s;

  /// Which tools to show (slow, ping, guard, router, library); null = all. A single tool opens expanded.
  final List<String>? only;

  @override
  State<PcToolsTab> createState() => _PcToolsTabState();
}

class _PcToolsTabState extends State<PcToolsTab> {
  final _url = TextEditingController(text: 'https://docs.google.com/spreadsheets/');
  final _ip = TextEditingController();
  String? _devIp;
  String _cq = '';
  final _sites = TextEditingController(); // custom domains to block, one/comma per line
  final _siteGroups = <String>{}; // chosen groups: social / chat / video / shopping

  List<Map<String, dynamic>> get _devs =>
      _ms(widget.s['devices']).where((d) => d['online'] == true).toList()
        ..sort((a, b) => '${a['name']}'.toLowerCase().compareTo('${b['name']}'.toLowerCase()));

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final sites = _ms(widget.s['slow_sites']);
    final cmds = _ms(widget.s['commands']).where((c) => c['where'] == 'Router').toList();
    final shownCmds = cmds
        .where((c) => _cq.isEmpty || '${c['group']} ${c['name']} ${c['cmd']}'.toLowerCase().contains(_cq.toLowerCase()))
        .toList();
    final login = widget.s['router_login'] == true;
    final only = widget.only;
    Widget section(String key, String title, IconData icon, List<Widget> children) =>
        only != null && !only.contains(key) ? const SizedBox.shrink() : Card(
          child: ExpansionTile(
            initiallyExpanded: only != null && only.length == 1,
            leading: Icon(icon),
            title: Text(title),
            childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
            expandedCrossAxisAlignment: CrossAxisAlignment.start,
            children: children,
          ),
        );
    final devPicker = Autocomplete<Map<String, dynamic>>(
      displayStringForOption: (d) => '${d['name'] ?? '-'}  ${d['ip']}',
      optionsBuilder: (v) {
        final q = v.text.toLowerCase().split(' ').where((w) => w.isNotEmpty);
        return _devs.where((d) => q.every((w) => '${d['name']} ${d['ip']} ${d['mac']}'.toLowerCase().contains(w))).take(20);
      },
      onSelected: (d) => setState(() => _devIp = '${d['ip']}'),
      fieldViewBuilder: (ctx, c, f, _) => TextField(
        controller: c,
        focusNode: f,
        decoration: const InputDecoration(labelText: 'User / device (type a name, IP or MAC)', isDense: true),
        onChanged: (v) => _devIp = RegExp(r'^\d+\.\d+\.\d+\.\d+$').hasMatch(v.trim()) ? v.trim() : null,
      ),
    );
    return ListView(padding: const EdgeInsets.all(12), children: [
      if (!login && (only == null || only.any((k) => ['guard', 'router', 'sites'].contains(k))))
        const Card(
            child: ListTile(
                leading: Icon(Icons.info_outline),
                title: Text('Router changes need the router login saved on the PC (Setup > Router login).'))),
      section('scan', 'Scan this PC', Icons.radar, [
        const Text('Quick scan reads the event log, health and current usage - fast, a few seconds. '
            'Full scan checks every file and folder and hunts hidden programs - a few minutes, but it runs '
            'at the lowest priority so it never slows anyone down.'),
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 8, children: [
          FilledButton.tonalIcon(
              icon: const Icon(Icons.flash_on), label: const Text('Quick scan'),
              onPressed: () => runOnPc(context, 'quickscan', const {}, title: 'Quick scan')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.search), label: const Text('Full scan'),
              onPressed: () async {
                final go = await _confirm(context, 'Full scan',
                    'Run a deep scan of every file and process on this PC? It can take a few minutes '
                    'but runs at the lowest priority so it will not slow anyone down.');
                if (go && context.mounted) {
                  await runOnPc(context, 'fullscan', const {}, title: 'Full scan');
                }
              }),
        ]),
      ]),
      section('fix', 'Fix this PC', Icons.healing, [
        const Text('One-tap safe repairs the agent runs on this PC. Each is reversible and touches nothing of '
            'the user’s files. Use "Fix everything" to run them all in order.'),
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 8, children: [
          FilledButton.tonalIcon(
              icon: const Icon(Icons.memory), label: const Text('Free CPU/RAM'),
              onPressed: () => runOnPc(context, 'fix-cpuram', const {}, title: 'Free CPU/RAM')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.storage), label: const Text('Free & check disk'),
              onPressed: () => runOnPc(context, 'fix-disk', const {}, title: 'Free & check disk')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.speed), label: const Text('Fix slow/hang'),
              onPressed: () => runOnPc(context, 'fix-slow', const {}, title: 'Fix slow/hang')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.shield), label: const Text('Security'),
              onPressed: () => runOnPc(context, 'fix-security', const {}, title: 'Security hardening')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.healing), label: const Text('Blue-screen repair'),
              onPressed: () async {
                final go = await _confirm(context, 'Blue-screen repair',
                    'Run Windows’ own file repair (SFC + DISM)? It can take several minutes and only '
                    'restores Windows files - nothing of the user’s is touched. The PC may ask to restart.');
                if (go && context.mounted) {
                  await runOnPc(context, 'fix-crash', const {}, title: 'Blue-screen repair');
                }
              }),
          FilledButton.icon(
              icon: const Icon(Icons.auto_fix_high), label: const Text('Fix everything'),
              onPressed: () async {
                final go = await _confirm(context, 'Fix everything',
                    'Run every safe fix in order (CPU/RAM, disk, slow/hang, security, blue-screen)? It can '
                    'take a few minutes and may ask to restart afterwards.');
                if (go && context.mounted) {
                  await runOnPc(context, 'fix-all', const {}, title: 'Fix everything');
                }
              }),
        ]),
      ]),
      section('slow', 'Slow website? Find the cause', Icons.speed, [
        devPicker,
        const SizedBox(height: 8),
        TextField(controller: _url, decoration: const InputDecoration(labelText: 'Website', isDense: true)),
        Wrap(spacing: 6, children: [
          for (final x in sites.take(8))
            ActionChip(label: Text('${x['label']}'), onPressed: () => setState(() => _url.text = '${x['url']}')),
        ]),
        const SizedBox(height: 8),
        FilledButton.icon(
          icon: const Icon(Icons.search),
          label: const Text('Find the cause (about 1 minute)'),
          onPressed: () => runOnPc(context, 'slow', {'url': _url.text, if (_devIp != null) 'ip': _devIp},
              title: 'Slow website: ${_url.text}'),
        ),
      ]),
      section('ping', 'Ping / traceroute from the PC', Icons.network_ping, [
        TextField(
            controller: _ip,
            keyboardType: TextInputType.number,
            decoration: const InputDecoration(labelText: 'IP address (a device, the router, 8.8.8.8...)', isDense: true)),
        const SizedBox(height: 8),
        Wrap(spacing: 8, children: [
          FilledButton(
              onPressed: () => runOnPc(context, 'ping', {'ip': _ip.text.trim()}, title: 'Ping ${_ip.text}'),
              child: const Text('Ping')),
          OutlinedButton(
              onPressed: () => runOnPc(context, 'trace', {'ip': _ip.text.trim()}, title: 'Traceroute ${_ip.text}'),
              child: const Text('Traceroute')),
        ]),
      ]),
      section('guard', 'Network guard (on the router)', Icons.shield, [
        for (final g in const [
          ['torrent', 'Block torrents', 'Torrent traffic and torrent websites for every device'],
          ['dns', 'All DNS through the router', 'Exact website names in Usage; stops DNS bypass'],
          ['dhcp', 'Block rogue DHCP', 'A second router cannot give out IP addresses'],
          ['random', 'Block randomized MACs', 'Phones must use their real MAC on the office Wi-Fi'],
        ])
          ListTile(
            contentPadding: EdgeInsets.zero,
            title: Text(g[1]),
            subtitle: Text(g[2]),
            trailing: FilledButton.tonal(
              onPressed: () async {
                if (!await _confirm(context, g[1], '${g[2]}.\n\nThe PC applies this on the router now.')) return;
                if (context.mounted) await runOnPc(context, 'guard', {'opt': g[0]}, title: g[1]);
              },
              child: const Text('Apply'),
            ),
          ),
        const Text('Undo: Security > Network guard on the PC.'),
      ]),
      section('sites', 'Block distracting sites (whole Wi-Fi)', Icons.block, [
        const Text('Blocks these on the router for every device on the Wi-Fi - no PC needed afterwards.'),
        const SizedBox(height: 6),
        Wrap(spacing: 6, children: [
          for (final g in const [
            ['social', 'Social media'],
            ['chat', 'Chat / messaging'],
            ['video', 'Video / streaming'],
            ['shopping', 'Shopping'],
          ])
            FilterChip(
              label: Text(g[1]),
              selected: _siteGroups.contains(g[0]),
              onSelected: (v) => setState(() => v ? _siteGroups.add(g[0]) : _siteGroups.remove(g[0])),
            ),
        ]),
        const SizedBox(height: 8),
        TextField(
          controller: _sites,
          minLines: 1,
          maxLines: 3,
          decoration: const InputDecoration(
              labelText: 'Also block (domains, comma or new line)',
              hintText: 'e.g. instagram.com, whatsapp.com',
              isDense: true),
        ),
        const SizedBox(height: 8),
        Wrap(spacing: 8, children: [
          FilledButton.icon(
            icon: const Icon(Icons.block),
            label: const Text('Block for the whole network'),
            onPressed: () async {
              if (_siteGroups.isEmpty && _sites.text.trim().isEmpty) {
                ScaffoldMessenger.of(context).showSnackBar(
                    const SnackBar(content: Text('Pick a group or type at least one site.')));
                return;
              }
              if (!await _confirm(context, 'Block sites',
                  'Block the selected sites for EVERY device on the Wi-Fi. The PC applies this on the router now.')) {
                return;
              }
              if (context.mounted) {
                await runOnPc(context, 'block_sites',
                    {'groups': _siteGroups.toList(), 'sites': _sites.text}, title: 'Block sites');
              }
            },
          ),
          OutlinedButton.icon(
            icon: const Icon(Icons.undo),
            label: const Text('Remove block'),
            onPressed: () async {
              if (!await _confirm(context, 'Remove site block', 'Unblock all sites that Network Doctor blocked.')) {
                return;
              }
              if (context.mounted) await runOnPc(context, 'unblock_sites', const {}, title: 'Unblock sites');
            },
          ),
        ]),
        const Text('Note: works for devices using the router as DNS (the normal setup).'),
      ]),
      section('fixes', 'One-tap fixes (run on the router from your phone)', Icons.healing, [
        const Text('These run on the PC\'s router connection - works from the office or remote.'),
        const SizedBox(height: 8),
        Wrap(spacing: 8, runSpacing: 8, children: [
          FilledButton.tonalIcon(
              icon: const Icon(Icons.lan), label: const Text('Check whole LAN'),
              onPressed: () => runOnPc(context, 'lan_health', const {}, title: 'Check whole LAN')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.dns), label: const Text('Fix DNS'),
              onPressed: () => runOnPc(context, 'dns_fix', const {}, title: 'Fix DNS')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.security), label: const Text('Block SMB to internet'),
              onPressed: () => runOnPc(context, 'smb_block', const {}, title: 'Block SMB')),
          FilledButton.tonalIcon(
              icon: const Icon(Icons.dynamic_feed), label: const Text('Reclaim + grow DHCP'),
              onPressed: () => runOnPc(context, 'dhcp_grow', const {}, title: 'Grow DHCP')),
        ]),
      ]),
      section('router', 'Router commands', Icons.terminal, [
        TextField(
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Find a command', isDense: true),
            onChanged: (v) => setState(() => _cq = v)),
        for (final c in shownCmds.take(60))
          ListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: Text('${c['name']}'),
            subtitle: Text('${c['group']}\n${c['cmd']}', maxLines: 3, overflow: TextOverflow.ellipsis),
            isThreeLine: true,
            trailing: IconButton(
              icon: const Icon(Icons.play_arrow),
              tooltip: 'Run on the router',
              onPressed: () => _runCmd(c),
            ),
          ),
      ]),
      section('library', 'Other brands, antivirus, drivers (copy)', Icons.library_books, [
        for (final c in _ms(widget.s['commands']).where((c) => c['where'] != 'Router').take(200))
          ListTile(
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: Text('${c['name']}'),
            subtitle: Text('${c['group']} · ${c['where']}\n${c['cmd']}', maxLines: 3, overflow: TextOverflow.ellipsis),
            isThreeLine: true,
            trailing: IconButton(
                icon: const Icon(Icons.copy),
                onPressed: () {
                  Clipboard.setData(ClipboardData(text: '${c['cmd']}'));
                  _snack(context, 'Copied');
                }),
          ),
      ]),
      Text('Changes are made by the office PC; the router login never leaves it.', style: t.bodySmall),
    ]);
  }

  Future<void> _runCmd(Map<String, dynamic> c) async {
    final needed = RegExp(r'\{(\w+)\}').allMatches('${c['cmd']}').map((m) => m.group(1)!).toSet()
      ..removeAll(['gw', 'lip', 'gw_mac', 'gw_mac_dash']);
    final values = <String, String>{};
    for (final k in needed) {
      final v = await _ask(k);
      if (v == null) return;
      values[k] = v;
    }
    if (!mounted) return;
    final changes = RegExp(r'\b(add|set|remove|disable|enable|reboot)\b').hasMatch('${c['cmd']}');
    if (changes && !await _confirm(context, '${c['name']}', 'This changes the router:\n\n${c['cmd']}')) return;
    if (!mounted) return;
    await runOnPc(context, 'router_cmd', {'i': c['i'], 'values': values, if (values['ip'] != null) 'ip': values['ip']},
        title: '${c['name']}');
  }

  Future<String?> _ask(String k) {
    final ctl = TextEditingController();
    final hint = switch (k) {
      'ip' => 'IP address, e.g. 192.168.0.48',
      'mac' => 'MAC, e.g. AA:BB:CC:DD:EE:FF',
      'port' => 'router port, e.g. ether3',
      'limit' => 'speed, e.g. 5M',
      'host' => 'a name, e.g. google.com',
      _ => k,
    };
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Value for {$k}'),
        content: TextField(controller: ctl, autofocus: true, decoration: InputDecoration(hintText: hint)),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, ctl.text.trim()), child: const Text('OK')),
        ],
      ),
    );
  }
}

// ------------------------------------------------------------------ device actions (on the device page)
class PcDeviceActions extends StatelessWidget {
  const PcDeviceActions({super.key, required this.ip, required this.mac, required this.name});
  final String ip;
  final String mac;
  final String name;

  @override
  Widget build(BuildContext context) {
    if (PcLink.current == null) return const SizedBox.shrink();
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Text('Office PC actions', style: Theme.of(context).textTheme.titleMedium),
          const SizedBox(height: 6),
          Wrap(spacing: 8, runSpacing: 8, children: [
            FilledButton.tonalIcon(icon: const Icon(Icons.label), label: const Text('Tag'), onPressed: () => _tag(context)),
            FilledButton.tonalIcon(
                icon: const Icon(Icons.network_ping),
                label: const Text('Ping from PC'),
                onPressed: () => runOnPc(context, 'ping', {'ip': ip}, title: 'Ping $ip')),
            FilledButton.tonalIcon(
                icon: const Icon(Icons.route),
                label: const Text('Traceroute'),
                onPressed: () => runOnPc(context, 'trace', {'ip': ip}, title: 'Traceroute $ip')),
            if (mac.isNotEmpty)
              FilledButton.tonalIcon(
                icon: const Icon(Icons.link),
                label: const Text('Bind IP'),
                onPressed: () async {
                  if (!await _confirm(context, 'Bind $ip', 'The router always gives $ip to $mac.')) return;
                  if (context.mounted) await runOnPc(context, 'bind', {'macs': [mac]}, title: 'Bind $ip');
                },
              ),
            if (mac.isNotEmpty)
              FilledButton.tonalIcon(
                icon: const Icon(Icons.block),
                label: const Text('Block from internet (keep LAN)'),
                onPressed: () async {
                  if (!await _confirm(context, 'Block ${name.isEmpty ? ip : name} from the internet',
                      'It can\'t reach the internet and can\'t be reached from the internet, but still works on the '
                      'local network. Good for a camera: the NVR / PCs still see it, but no one outside can. '
                      'Unblock any time.')) {
                    return;
                  }
                  if (context.mounted) {
                    await runOnPc(context, 'block', {'mac': mac, 'ip': ip, 'on': true}, title: 'Block $ip');
                  }
                },
              ),
            if (mac.isNotEmpty)
              OutlinedButton(
                  onPressed: () => runOnPc(context, 'block', {'mac': mac, 'on': false}, title: 'Unblock $ip'),
                  child: const Text('Unblock')),
            if (mac.isNotEmpty)
              OutlinedButton(onPressed: () => runOnPc(context, 'wol', {'mac': mac, 'ip': ip}), child: const Text('Wake (WOL)')),
            if (mac.isNotEmpty)
              FilledButton.tonalIcon(
                icon: const Icon(Icons.gpp_bad),
                label: const Text('Quarantine'),
                onPressed: () async {
                  if (!await _confirm(context, 'Quarantine ${name.isEmpty ? ip : name}',
                      'Block ALL this device\'s traffic on the router - full isolation until you release it.')) {
                    return;
                  }
                  if (context.mounted) await runOnPc(context, 'isolate', {'mac': mac, 'ip': ip}, title: 'Quarantine $ip');
                },
              ),
            if (mac.isNotEmpty)
              OutlinedButton(
                  onPressed: () => runOnPc(context, 'unisolate', {'mac': mac, 'ip': ip}, title: 'Release $ip'),
                  child: const Text('Un-quarantine')),
            if (mac.isNotEmpty)
              FilledButton.tonalIcon(
                style: FilledButton.styleFrom(backgroundColor: Colors.red.shade50),
                icon: Icon(Icons.power_settings_new, color: Colors.red.shade700),
                label: Text('Power off', style: TextStyle(color: Colors.red.shade700)),
                onPressed: () async {
                  if (!await _confirm(context, 'Power off ${name.isEmpty ? ip : name}',
                      'Quarantine it now and tell its agent to disconnect / shut down. Admin only.')) {
                    return;
                  }
                  if (context.mounted) await runOnPc(context, 'poweroff', {'mac': mac, 'ip': ip}, title: 'Contain $ip');
                },
              ),
          ]),
        ]),
      ),
    );
  }

  Future<void> _tag(BuildContext context) async {
    final n = TextEditingController(text: name);
    final d = TextEditingController();
    final l = TextEditingController();
    var priority = false;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setState) => AlertDialog(
          title: Text('Tag $ip'),
          content: Column(mainAxisSize: MainAxisSize.min, children: [
            TextField(controller: n, decoration: const InputDecoration(labelText: 'Name')),
            TextField(controller: d, decoration: const InputDecoration(labelText: 'Department')),
            TextField(controller: l, decoration: const InputDecoration(labelText: 'Location / room')),
            CheckboxListTile(
              contentPadding: EdgeInsets.zero,
              value: priority,
              title: const Text('Default device for its IP'),
              subtitle: const Text('Wins IP conflicts - auto-fix binds this one to the IP'),
              onChanged: (v) => setState(() => priority = v ?? false),
            ),
          ]),
          actions: [
            TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
          ],
        ),
      ),
    );
    if (ok != true || !context.mounted) return;
    await runOnPc(context, 'tag', {
      'mac': mac,
      'name': n.text.trim(),
      if (d.text.trim().isNotEmpty) 'dept': d.text.trim(),
      if (l.text.trim().isNotEmpty) 'location': l.text.trim(),
      if (priority) 'priority': 'Yes',
    });
  }
}


// ------------------------------------------------------------------ sections (coloured groups of pages)
class PcSection {
  const PcSection(this.title, this.icon, this.color, this.pages);
  final String title;
  final IconData icon;
  final Color color;
  final List<(String, Widget Function())> pages;
}

/// One coloured section: chips for its pages on top, the chosen page below.
class SectionView extends StatefulWidget {
  const SectionView({super.key, required this.section});
  final PcSection section;

  @override
  State<SectionView> createState() => _SectionViewState();
}

class _SectionViewState extends State<SectionView> with AutomaticKeepAliveClientMixin {
  int _i = 0;

  @override
  bool get wantKeepAlive => true;

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final sec = widget.section;
    final pages = sec.pages;
    if (_i >= pages.length) _i = 0;
    return Column(children: [
      if (pages.length > 1)
        Container(
          color: sec.color.withValues(alpha: 0.08),
          child: SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.fromLTRB(8, 6, 8, 6),
            child: Row(children: [
              for (var i = 0; i < pages.length; i++)
                Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: ChoiceChip(
                    label: Text(pages[i].$1),
                    selected: i == _i,
                    showCheckmark: false,
                    selectedColor: sec.color,
                    labelStyle: TextStyle(color: i == _i ? Colors.white : sec.color, fontWeight: FontWeight.w600),
                    side: BorderSide(color: sec.color.withValues(alpha: 0.5)),
                    onSelected: (_) => setState(() => _i = i),
                  ),
                ),
            ]),
          ),
        ),
      Expanded(child: pages[_i].$2()),
    ]);
  }
}

// ------------------------------------------------------------------ Pro: auto-defense, security checks, audit
class ProSecurityTab extends StatelessWidget {
  const ProSecurityTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final def = Map<String, dynamic>.from((s['defense'] as Map?) ?? const {});
    final armed = def['armed'] == true;
    final contained = _ms(def['contained']);
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Card(
          color: armed ? Colors.red.shade50 : null,
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Icon(armed ? Icons.shield : Icons.shield_outlined, color: armed ? Colors.red.shade700 : null),
                const SizedBox(width: 8),
                Expanded(child: Text('Auto-defense', style: t.titleMedium)),
                Switch(
                  value: armed,
                  onChanged: (v) async {
                    await runOnPc(context, 'defense_arm', {'armed': v, 'mode': def['mode'] ?? 'auto'});
                    onRefresh();
                  },
                ),
              ]),
              Text(armed
                  ? 'ARMED - ${def['mode'] == 'alert' ? 'alerting only' : 'contains attackers automatically'}'
                      '${def['night_only'] == true ? ' at night' : ''}'
                  : 'Off - attacks are detected and alerted, but nothing is contained automatically.'),
              const SizedBox(height: 6),
              if (armed)
                SegmentedButton<String>(
                  segments: const [
                    ButtonSegment(value: 'auto', label: Text('Act')),
                    ButtonSegment(value: 'alert', label: Text('Alert only')),
                  ],
                  selected: {(def['mode'] ?? 'auto').toString()},
                  onSelectionChanged: (v) async {
                    await runOnPc(context, 'defense_arm', {'armed': true, 'mode': v.first});
                    onRefresh();
                  },
                ),
            ]),
          ),
        ),
        if (contained.isNotEmpty) ...[
          Text('Quarantined now', style: t.titleMedium),
          for (final c in contained)
            Card(
              child: ListTile(
                leading: Icon(Icons.block, color: Colors.red.shade700),
                title: Text('${c['name'] ?? c['ip']}'),
                subtitle: Text('${c['ip'] ?? ''}  ${c['mac'] ?? ''}\n${c['kind'] ?? ''} · ${c['level'] ?? ''} · by ${c['by'] ?? ''}'),
                isThreeLine: true,
                trailing: TextButton(
                  onPressed: () async {
                    await runOnPc(context, 'defense_release', {'mac': c['mac'] ?? '', 'ip': c['ip'] ?? ''});
                    onRefresh();
                  },
                  child: const Text('Release'),
                ),
              ),
            ),
        ],
        const SizedBox(height: 8),
        Text('Checks', style: t.titleMedium),
        Card(
          child: Column(children: [
            ListTile(
              leading: const Icon(Icons.verified_user),
              title: const Text('Security check'),
              subtitle: const Text('Find open ports, default passwords, poisoners - with fixes'),
              trailing: const Icon(Icons.play_arrow),
              onTap: () => runOnPc(context, 'vuln', {}, title: 'Security check'),
            ),
            ListTile(
              leading: const Icon(Icons.public),
              title: const Text('Internet exposure'),
              subtitle: const Text('What Shodan & Censys see of your office'),
              trailing: const Icon(Icons.play_arrow),
              onTap: () => runOnPc(context, 'exposure', {}, title: 'Internet exposure'),
            ),
            ListTile(
              leading: const Icon(Icons.travel_explore),
              title: const Text('Packet capture'),
              subtitle: const Text('20 seconds of traffic, explained'),
              trailing: const Icon(Icons.play_arrow),
              onTap: () => runOnPc(context, 'capture', {'seconds': 20}, title: 'Packet capture'),
            ),
            ListTile(
              leading: const Icon(Icons.label_important),
              title: const Text('Fix website & app names'),
              subtitle: const Text('Turn on the router DNS log + block secure-DNS so Usage can name sites'),
              trailing: const Icon(Icons.play_arrow),
              onTap: () async {
                if (!await _confirm(context, 'Fix website & app names',
                    'The PC turns on the router DNS log, sends all DNS through the router, and blocks public '
                    'secure-DNS (DoH). After this, Usage names each device\'s sites and apps. Reversible.')) {
                  return;
                }
                if (context.mounted) {
                  await runOnPc(context, 'name_traffic', const {}, title: 'Fix website & app names');
                }
              },
            ),
            ListTile(
              leading: const Icon(Icons.security),
              title: const Text('Hardening commands'),
              subtitle: const Text('The PC/GPO commands that close the common weaknesses (copy)'),
              trailing: const Icon(Icons.play_arrow),
              onTap: () => runOnPc(context, 'hardening', const {}, title: 'Hardening commands'),
            ),
          ]),
        ),
        const SizedBox(height: 8),
        Text('Audit log - who changed what', style: t.titleMedium),
        for (final e in _ms(s['audit']).take(60))
          ListTile(
            dense: true,
            leading: Text('${e['ts'] ?? ''}'.split(' ').last, style: const TextStyle(fontFamily: 'monospace', fontSize: 11)),
            title: Text('${e['user']} · ${e['action']}'),
            subtitle: Text('${e['detail'] ?? ''}  ${e['result'] ?? ''}'),
          ),
      ]),
    );
  }
}

/// Every office PC's own agent report - drivers, disks, memory, backups - as the PC app shows it.
/// Added 1 Dec: a disk that is failing, or an agent that has stopped reporting, should reach the phone
/// without Rakesh having to be at the IT PC.
/// Live PCs - every office PC reporting now, with its real CPU / RAM free / disk free, how fresh the last
/// report is, whether the agent is too old to self-update, and an "Update all agents" button that pushes the
/// newest agent to every PC at once (Rakesh, 2 Dec: "update the phone app also for the same"). Mirrors the
/// desktop Live PCs menu.
// Build the full specs/usage lines for a PC (total+used RAM, total+free disk, Windows, model/serial, CPU), the
// same information the PC app shows in its Live PCs detail pane. Only lines with real data are returned.
List<String> _sysInfoLines(Map<String, dynamic> r) {
  double? asNum(Object? v) {
    if (v is num) return v.toDouble();
    return double.tryParse('${v ?? ''}');
  }

  final lines = <String>[];
  final model = '${r['model'] ?? ''}'.trim();
  final cpuName = '${r['cpu_name'] ?? ''}'.trim();
  if (model.isNotEmpty || cpuName.isNotEmpty) {
    lines.add([model, cpuName].where((x) => x.isNotEmpty).join('   '));
  }
  final ramGb = asNum(r['ram_gb']);
  final memUsed = asNum(r['mem_used_pct']);
  if (ramGb != null && ramGb > 0) {
    var s = 'RAM: ${ramGb.toStringAsFixed(1)} GB total';
    if (memUsed != null) {
      s += ' — ${memUsed.toStringAsFixed(0)}% used (${(ramGb * memUsed / 100).toStringAsFixed(1)} of ${ramGb.toStringAsFixed(1)} GB)';
    }
    lines.add(s);
  }
  final diskGb = asNum(r['disk_gb']);
  final diskFree = asNum(r['disk_free_gb']);
  if (diskGb != null && diskGb > 0) {
    var s = 'Disk C: ${diskGb.toStringAsFixed(0)} GB total';
    if (diskFree != null) {
      final used = diskGb - diskFree;
      s += ' — ${used.toStringAsFixed(0)} GB used, ${diskFree.toStringAsFixed(0)} GB free';
    }
    lines.add(s);
  }
  final os = '${r['os_version'] ?? ''}'.trim().isNotEmpty ? '${r['os_version']}' : '${r['os'] ?? ''}';
  if (os.trim().isNotEmpty) lines.add('Windows: ${os.trim()}');
  final serial = '${r['serial'] ?? ''}'.trim();
  if (serial.isNotEmpty) lines.add('Serial: $serial');
  final uptime = '${r['uptime'] ?? ''}'.trim();
  if (uptime.isNotEmpty) lines.add('Up: $uptime');
  return lines;
}

class LivePcsTab extends StatelessWidget {
  const LivePcsTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final rows = _ms(s['livepcs']);
    final oldCount = (s['livepcs_old'] is num) ? (s['livepcs_old'] as num).toInt() : 0;
    final canUpdate = s['can_update_agents'] == true;
    final needAttention = rows
        .where((r) => r['contained'] != null && '${r['contained']}'.isNotEmpty ||
            r['worst'] == 'critical' ||
            r['worst'] == 'warning')
        .length;

    String pct(Object? v) => (v == null || '$v'.isEmpty) ? '-' : '$v%';
    Color rowColor(Map<String, dynamic> r) {
      if ('${r['contained'] ?? ''}'.isNotEmpty) return Colors.indigo.shade50;
      if (r['worst'] == 'critical') return Colors.red.shade50;
      if (r['worst'] == 'warning') return Colors.orange.shade50;
      if (r['stale'] == true) return Colors.grey.shade200;
      return Colors.green.shade50;
    }

    Widget liveChip(Map<String, dynamic> r) {
      final fresh = '${r['fresh'] ?? ''}';
      final stale = r['stale'] == true;
      return Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
        decoration: BoxDecoration(
          color: stale ? Colors.grey.shade400 : Colors.green.shade600,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Text(fresh.isEmpty ? '?' : fresh,
            style: const TextStyle(color: Colors.white, fontSize: 11, fontWeight: FontWeight.w600)),
      );
    }

    Future<void> updateAll() async {
      if (!await _confirm(context, 'Update all agents',
          'Push the latest agent to every online PC at once, using the admin login saved on the PC. '
          'Nothing on the PCs changes except updating the agent. Old agents that cannot update themselves '
          'get fixed in this one pass, and every PC self-updates by itself afterwards.')) {
        return;
      }
      if (context.mounted) {
        await runOnPc(context, 'update_all_agents', const {}, title: 'Update all agents');
        onRefresh();
      }
    }

    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${rows.length} PC(s) reporting · $needAttention need attention', style: t.titleMedium),
              // Disconnected important devices + PCs that dropped off, so nothing important stays down unnoticed
              // (Rakesh, 12 Dec). Hidden when all is connected.
              Builder(builder: (_) {
                final disc = (s['disconnected'] is Map) ? s['disconnected'] as Map : const {};
                final ddev = _ms(disc['devices']);
                final dpcs = (disc['pcs'] is List) ? (disc['pcs'] as List) : const [];
                final appeared = _ms(disc['appeared']);
                if (ddev.isEmpty && dpcs.isEmpty && appeared.isEmpty) return const SizedBox.shrink();
                final parts = <String>[];
                if (ddev.isNotEmpty) {
                  parts.add('${ddev.length} important device(s) offline:\n' +
                      ddev.take(8).map((d) {
                        final nm = '${d['name'] ?? d['ip'] ?? '?'}';
                        final why = '${d['reason'] ?? ''}';
                        return why.isEmpty ? '• $nm' : '• $nm — $why';
                      }).join('\n'));
                }
                if (dpcs.isNotEmpty) {
                  parts.add('${dpcs.length} PC(s) not reporting: ' + dpcs.take(8).join(', '));
                }
                final amber = parts.isEmpty ? null : Container(
                  margin: const EdgeInsets.only(top: 6),
                  padding: const EdgeInsets.all(8),
                  decoration: BoxDecoration(color: Colors.amber.shade100, borderRadius: BorderRadius.circular(6)),
                  child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Icon(Icons.link_off, size: 18, color: Colors.amber.shade900),
                    const SizedBox(width: 6),
                    Expanded(child: Text('Disconnected — check & reconnect:\n' + parts.join('\n'),
                        style: TextStyle(color: Colors.amber.shade900, fontSize: 12.5))),
                  ]),
                );
                // new / returned important devices this week (green) - so a rising count is explained
                final green = appeared.isEmpty ? null : Container(
                  margin: const EdgeInsets.only(top: 6),
                  padding: const EdgeInsets.all(8),
                  decoration: BoxDecoration(color: Colors.green.shade100, borderRadius: BorderRadius.circular(6)),
                  child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Icon(Icons.fiber_new, size: 18, color: Colors.green.shade900),
                    const SizedBox(width: 6),
                    Expanded(child: Text('New on the network:\n' +
                        appeared.take(8).map((d) => '• ${d['name'] ?? d['ip'] ?? '?'} (${d['since'] ?? ''})').join('\n'),
                        style: TextStyle(color: Colors.green.shade900, fontSize: 12.5))),
                  ]),
                );
                return Column(children: [if (amber != null) amber, if (green != null) green]);
              }),
              if (oldCount > 0)
                Padding(
                  padding: const EdgeInsets.only(top: 4),
                  child: Text('$oldCount on an old agent — press "Update all agents" to fix them in one pass.',
                      style: TextStyle(color: Colors.orange.shade800)),
                ),
              const SizedBox(height: 8),
              SizedBox(
                width: double.infinity,
                child: FilledButton.icon(
                  icon: const Icon(Icons.system_update),
                  label: const Text('Update all agents now'),
                  onPressed: canUpdate ? updateAll : null,
                ),
              ),
              if (!canUpdate)
                Padding(
                  padding: const EdgeInsets.only(top: 6),
                  child: Text('Save one admin login on the PC first (Setup → Deploy the PC agent).',
                      style: t.bodySmall?.copyWith(color: Colors.grey)),
                ),
              const SizedBox(height: 8),
              // Stop / resume monitoring on EVERY PC at once (Rakesh, 11 Dec: stop the agent from mobile,
              // all or single PC). Stop pauses scanning/recording but keeps the agent installed and resumable.
              Row(children: [
                Expanded(
                  child: OutlinedButton.icon(
                    icon: const Icon(Icons.pause_circle_outline),
                    label: const Text('Stop all'),
                    style: OutlinedButton.styleFrom(foregroundColor: Colors.red.shade700),
                    onPressed: rows.isEmpty
                        ? null
                        : () async {
                            if (!await _confirm(context, 'Stop monitoring on ALL PCs',
                                'Pause Network Doctor on every PC? Scanning, screen capture and reporting '
                                'stop, but the agent stays installed and cannot be deleted by users. You can '
                                'resume anytime. Takes effect within ~60s.')) {
                              return;
                            }
                            if (context.mounted) {
                              await runOnPc(context, 'agent_power', const {'on': true}, title: 'Stop all monitoring');
                              onRefresh();
                            }
                          },
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    icon: const Icon(Icons.play_circle_outline),
                    label: const Text('Resume all'),
                    style: OutlinedButton.styleFrom(foregroundColor: Colors.green.shade700),
                    onPressed: rows.isEmpty
                        ? null
                        : () async {
                            await runOnPc(context, 'agent_power', const {'on': false}, title: 'Resume all monitoring');
                            onRefresh();
                          },
                  ),
                ),
              ]),
              const SizedBox(height: 8),
              // Every PC's disk health in one list, worst first, so worn disks can be replaced in a batch
              // (Rakesh, 11 Dec).
              SizedBox(
                width: double.infinity,
                child: OutlinedButton.icon(
                  icon: const Icon(Icons.storage),
                  label: const Text('Disk health (all PCs)'),
                  onPressed: () => Navigator.of(context).push(
                      MaterialPageRoute(builder: (_) => const DiskHealthScreen())),
                ),
              ),
            ]),
          ),
        ),
        if (rows.isEmpty)
          const Card(
            child: ListTile(
              leading: Icon(Icons.info_outline),
              title: Text('No PCs reporting yet'),
              subtitle: Text('Install the agent on the office PCs, then they appear here with their live data.'),
            ),
          ),
        for (final r in rows)
          Card(
            color: rowColor(r),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  Expanded(
                    child: Text('${r['pc'] ?? '?'}   ${r['ip'] ?? ''}',
                        style: t.titleSmall, overflow: TextOverflow.ellipsis),
                  ),
                  liveChip(r),
                ]),
                const SizedBox(height: 4),
                Text('CPU ${pct(r['cpu'])}   ·   RAM free ${pct(r['ram'])}   ·   Disk free ${pct(r['disk'])}'),
                // Full specs + usage, same as the PC app's detail pane (Rakesh, 9 Dec: all functions on mobile).
                for (final line in _sysInfoLines(r))
                  Padding(padding: const EdgeInsets.only(top: 2),
                      child: Text(line, style: t.bodySmall?.copyWith(color: Colors.grey.shade700))),
                const SizedBox(height: 2),
                Row(children: [
                  Text('agent ${r['agent'] ?? '?'}', style: t.bodySmall),
                  if (r['agent_old'] == true) ...[
                    const SizedBox(width: 6),
                    Text('(old — will be updated)',
                        style: t.bodySmall?.copyWith(color: Colors.orange.shade800)),
                  ],
                ]),
                if (r['paused'] == true) ...[
                  const SizedBox(height: 4),
                  Row(children: [
                    Icon(Icons.pause_circle_filled, size: 16, color: Colors.red.shade700),
                    const SizedBox(width: 4),
                    Text('Monitoring PAUSED — not scanning or recording',
                        style: t.bodySmall?.copyWith(color: Colors.red.shade700, fontWeight: FontWeight.w600)),
                  ]),
                ],
                const SizedBox(height: 4),
                // Full-day productivity timeline + screenshots for this PC, on the phone (Rakesh, 11 Dec).
                Wrap(spacing: 8, runSpacing: 4, children: [
                  OutlinedButton.icon(
                    icon: const Icon(Icons.timeline, size: 18),
                    label: const Text('Day timeline & screenshots'),
                    onPressed: () => Navigator.of(context).push(MaterialPageRoute(
                        builder: (_) => DayTimelineScreen(pcName: '${r['pc'] ?? ''}'))),
                  ),
                  // Stop / resume monitoring on THIS PC (Rakesh, 11 Dec: all or single PC).
                  if (r['paused'] == true)
                    OutlinedButton.icon(
                      icon: const Icon(Icons.play_arrow, size: 18),
                      label: const Text('Resume'),
                      style: OutlinedButton.styleFrom(foregroundColor: Colors.green.shade700),
                      onPressed: () async {
                        await runOnPc(context, 'agent_power', {'pc': r['pc'], 'on': false},
                            title: 'Resume ${r['pc']}');
                        onRefresh();
                      },
                    )
                  else
                    OutlinedButton.icon(
                      icon: const Icon(Icons.pause, size: 18),
                      label: const Text('Stop'),
                      style: OutlinedButton.styleFrom(foregroundColor: Colors.red.shade700),
                      onPressed: () async {
                        if (!await _confirm(context, 'Stop monitoring on ${r['pc']}',
                            'Pause Network Doctor on this PC? Scanning, screen capture and reporting stop, '
                            'but the agent stays installed and cannot be deleted by the user. Resume anytime.')) {
                          return;
                        }
                        if (context.mounted) {
                          await runOnPc(context, 'agent_power', {'pc': r['pc'], 'on': true},
                              title: 'Stop ${r['pc']}');
                          onRefresh();
                        }
                      },
                    ),
                  // Remove a STALE PC from the list - for one that was renamed, reset or retired (Rakesh, 11 Dec).
                  // Only offered when the PC is stale (not reporting); a live PC would just re-appear.
                  if (r['stale'] == true)
                    OutlinedButton.icon(
                      icon: const Icon(Icons.delete_outline, size: 18),
                      label: const Text('Remove from list'),
                      style: OutlinedButton.styleFrom(foregroundColor: Colors.grey.shade700),
                      onPressed: () async {
                        if (!await _confirm(context, 'Remove ${r['pc']} from the list',
                            'This PC has not reported in a while. Remove its old records from the list? Use this '
                            'when the PC was renamed, reset or retired. It does NOT touch the PC. If its agent is '
                            'still alive, it will simply re-appear on its next report.')) {
                          return;
                        }
                        if (context.mounted) {
                          await runOnPc(context, 'forget_pc', {'pc': r['pc']}, title: 'Remove ${r['pc']}');
                          onRefresh();
                        }
                      },
                    ),
                ]),
                if ('${r['contained'] ?? ''}'.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  Text(
                      r['contained'] == 'full'
                          ? '⛔ Auto-contained — internet blocked on this PC.'
                          : '⚠ Limited — only the bad address is blocked.',
                      style: TextStyle(color: Colors.indigo.shade700, fontWeight: FontWeight.w600)),
                  Wrap(spacing: 6, children: [
                    TextButton(
                        onPressed: () async {
                          await runOnPc(context, 'uncontain', {'pc': r['pc']});
                          onRefresh();
                        },
                        child: const Text('Undo — full internet')),
                    TextButton(
                        onPressed: () async {
                          await runOnPc(context, 'contain_limited', {'pc': r['pc']});
                          onRefresh();
                        },
                        child: const Text('Limited')),
                    TextButton(
                        onPressed: () async {
                          await runOnPc(context, 'netshield_off', {'pc': r['pc']});
                          onRefresh();
                        },
                        child: const Text('Turn off here')),
                  ]),
                ],
                if (_ms(r['findings']).isNotEmpty) ...[
                  const SizedBox(height: 6),
                  for (final f in _ms(r['findings']).take(6))
                    Builder(builder: (_) {
                      final v = (f['verdict'] ?? '').toString();
                      final falseAlarm = v == 'likely_false';
                      final mass = (f['mass'] is num) ? (f['mass'] as num).toInt() : 0;
                      final tag = falseAlarm
                          ? '✓ likely false'
                          : v == 'genuine'
                              ? '⚠ real'
                              : '';
                      return Padding(
                        padding: const EdgeInsets.only(bottom: 2),
                        child: Text(
                          '• [${f['sev'] ?? ''}] ${f['item'] ?? ''}'
                          '${tag.isEmpty ? '' : '  ($tag${mass > 1 ? ', on $mass PCs' : ''})'}'
                          ' — ${f['detail'] ?? ''}',
                          style: t.bodySmall?.copyWith(
                              color: falseAlarm ? Colors.grey : null,
                              fontStyle: falseAlarm ? FontStyle.italic : null),
                        ),
                      );
                    }),
                ],
              ]),
            ),
          ),
      ]),
    );
  }
}

class PcHealthTab extends StatelessWidget {
  const PcHealthTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final rows = _ms(s['pchealth']);
    final t = Theme.of(context).textTheme;
    Color? co(String sev, bool current) {
      if (!current) return Colors.grey;
      if (sev == 'critical') return Colors.red.shade700;
      if (sev == 'warning') return Colors.orange.shade800;
      return Colors.green.shade700;
    }

    IconData ic(String sev) => sev == 'critical'
        ? Icons.error
        : sev == 'warning'
            ? Icons.warning_amber
            : Icons.check_circle;

    final byPc = <String, List<Map<String, dynamic>>>{};
    for (final r in rows) {
      byPc.putIfAbsent((r['pc'] ?? '').toString(), () => []).add(r);
    }
    final pcs = byPc.keys.toList()..sort();
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        if (rows.isEmpty)
          const Card(
            child: ListTile(
              leading: Icon(Icons.info_outline),
              title: Text('Nothing reported yet'),
              subtitle: Text('Each PC with the agent checks itself a few times a day. If this stays empty, '
                  'the agents are not reaching the IT PC.'),
            ),
          ),
        for (final pc in pcs) ...[
          Padding(
            padding: const EdgeInsets.only(top: 8, bottom: 4, left: 4),
            child: Text(pc, style: t.titleMedium),
          ),
          for (final r in byPc[pc]!)
            Card(
              child: ListTile(
                leading: Icon(ic((r['sev'] ?? '').toString()),
                    color: co((r['sev'] ?? '').toString(), r['current'] == true)),
                title: Text((r['title'] ?? '').toString()),
                subtitle: Text((r['what'] ?? '').toString()),
                trailing: (r['count'] ?? 1) is num && (r['count'] as num) > 1
                    ? Text('x${r['count']}', style: t.bodySmall)
                    : null,
                isThreeLine: ((r['what'] ?? '').toString().length > 60),
              ),
            ),
        ],
      ]),
    );
  }
}

/// Bottom sheet listing every push notification this phone received, newest first. Works even when the office PC
/// is off or unreachable, because it reads from the phone's own saved history (Rakesh, 10 Dec).
class _NotifHistorySheet extends StatefulWidget {
  const _NotifHistorySheet();
  @override
  State<_NotifHistorySheet> createState() => _NotifHistorySheetState();
}

// 9.121 / 1.132.0 (Rakesh, 25 Dec 12:27: "you can use notification history more better for mobile
// agent"): the history sheet now holds a month+ of alerts (1000-cap), with search box, filter chips
// (All / Unread / Breach / Fixed / Auto), day-grouped headers, mark-all-read, long-press-to-copy,
// and tap-to-expand the full body for a hungry one-liner that got truncated. Replaces the plain
// scroll list - the daily reports Rakesh shared showed 176 problems in one day and the list was
// unusable without filters.
enum _NotifFilter { all, unread, breach, fixed }

class _NotifHistorySheetState extends State<_NotifHistorySheet> {
  List<Map<String, dynamic>> _items = const [];
  int _readWatermark = 0;
  bool _loading = true;
  String _q = '';
  _NotifFilter _filter = _NotifFilter.all;
  final TextEditingController _qCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    _load();
  }

  @override
  void dispose() {
    _qCtrl.dispose();
    super.dispose();
  }

  Future<void> _load() async {
    final h = await NotifyService.history();
    final wm = await NotifyService.readWatermark();
    if (mounted) setState(() { _items = h; _readWatermark = wm; _loading = false; });
  }

  bool _isBreach(Map m) {
    final t = (m['title'] ?? '').toString().toLowerCase();
    final b = (m['body'] ?? '').toString().toLowerCase();
    return t.contains('⚠') || t.contains('breach') || t.contains('possible malware') ||
           t.contains('guessing') || b.contains('breach') || b.contains('ransom');
  }

  bool _isFixed(Map m) {
    final t = (m['title'] ?? '').toString().toLowerCase();
    final b = (m['body'] ?? '').toString().toLowerCase();
    return t.contains('fixed') || t.contains('auto-fix') || b.contains('fixed') ||
           b.contains('handled') || b.contains('reserved');
  }

  bool _matches(Map m) {
    final ts = (m['ts'] is num) ? (m['ts'] as num).toInt() : 0;
    switch (_filter) {
      case _NotifFilter.unread: if (ts <= _readWatermark) return false; break;
      case _NotifFilter.breach: if (!_isBreach(m)) return false; break;
      case _NotifFilter.fixed:  if (!_isFixed(m)) return false; break;
      case _NotifFilter.all: break;
    }
    if (_q.isEmpty) return true;
    final hay = '${m['title'] ?? ''} ${m['body'] ?? ''}'.toLowerCase();
    return hay.contains(_q);
  }

  String _dayLabel(int ts) {
    final d = DateTime.fromMillisecondsSinceEpoch(ts).toLocal();
    final now = DateTime.now();
    final today = DateTime(now.year, now.month, now.day);
    final that = DateTime(d.year, d.month, d.day);
    final diff = today.difference(that).inDays;
    if (diff == 0) return 'Today';
    if (diff == 1) return 'Yesterday';
    if (diff < 7) return '$diff days ago';
    const mon = ['', 'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
    return '${d.day} ${mon[d.month]}${d.year == now.year ? '' : ' ${d.year}'}';
  }

  String _hm(int ts) {
    final d = DateTime.fromMillisecondsSinceEpoch(ts).toLocal();
    String two(int v) => v.toString().padLeft(2, '0');
    return '${two(d.hour)}:${two(d.minute)}';
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final shown = _items.where(_matches).toList();
    final unreadCount = _items.where((m) {
      final ts = (m['ts'] is num) ? (m['ts'] as num).toInt() : 0;
      return ts > _readWatermark;
    }).length;

    return DraggableScrollableSheet(
      expand: false,
      initialChildSize: 0.85,
      maxChildSize: 0.95,
      builder: (ctx, sc) => Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 14, 8, 2),
            child: Row(children: [
              const Icon(Icons.history),
              const SizedBox(width: 10),
              Expanded(child: Text('Notification history (${_items.length})', style: t.titleMedium)),
              if (unreadCount > 0)
                TextButton.icon(
                  icon: const Icon(Icons.done_all, size: 18),
                  label: Text('Mark $unreadCount read'),
                  onPressed: () async {
                    await NotifyService.markAllRead();
                    await _load();
                  },
                ),
              if (_items.isNotEmpty)
                IconButton(
                  tooltip: 'Clear all',
                  icon: const Icon(Icons.delete_outline),
                  onPressed: () async {
                    final go = await showDialog<bool>(
                      context: context,
                      builder: (dctx) => AlertDialog(
                        title: const Text('Clear notification history?'),
                        content: Text('Removes ${_items.length} saved notifications from this phone.'),
                        actions: [
                          TextButton(onPressed: () => Navigator.pop(dctx, false), child: const Text('Cancel')),
                          FilledButton(onPressed: () => Navigator.pop(dctx, true), child: const Text('Clear')),
                        ],
                      ),
                    );
                    if (go == true) { await NotifyService.clearHistory(); await _load(); }
                  },
                ),
            ]),
          ),
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 4, 16, 6),
            child: TextField(
              controller: _qCtrl,
              decoration: InputDecoration(
                hintText: 'Search PC, alert text...',
                prefixIcon: const Icon(Icons.search, size: 20),
                suffixIcon: _q.isEmpty ? null : IconButton(
                  icon: const Icon(Icons.clear, size: 18),
                  onPressed: () { _qCtrl.clear(); setState(() => _q = ''); },
                ),
                isDense: true,
                border: const OutlineInputBorder(),
                contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
              onChanged: (v) => setState(() => _q = v.trim().toLowerCase()),
            ),
          ),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            padding: const EdgeInsets.symmetric(horizontal: 12),
            child: Row(children: [
              _fChip('All', _items.length, _NotifFilter.all, Colors.grey.shade700),
              const SizedBox(width: 6),
              _fChip('Unread', unreadCount, _NotifFilter.unread, Colors.orange.shade700),
              const SizedBox(width: 6),
              _fChip('Breach', _items.where(_isBreach).length, _NotifFilter.breach, Colors.red.shade700),
              const SizedBox(width: 6),
              _fChip('Fixed', _items.where(_isFixed).length, _NotifFilter.fixed, Colors.green.shade700),
            ]),
          ),
          const Divider(height: 12),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : shown.isEmpty
                    ? ListView(controller: sc, children: [
                        const SizedBox(height: 40),
                        Center(child: Text(_items.isEmpty ? 'No notifications yet.' : 'No matches.',
                            style: t.bodyMedium?.copyWith(color: Colors.grey))),
                      ])
                    : _buildGroupedList(shown, sc, t),
          ),
        ],
      ),
    );
  }

  Widget _fChip(String label, int n, _NotifFilter f, Color c) {
    final sel = _filter == f;
    return FilterChip(
      label: Text(n > 0 ? '$label ($n)' : label,
          style: TextStyle(color: sel ? Colors.white : c, fontSize: 12)),
      selected: sel,
      selectedColor: c,
      backgroundColor: c.withValues(alpha: 0.08),
      side: BorderSide(color: c.withValues(alpha: 0.4)),
      onSelected: (_) => setState(() => _filter = f),
    );
  }

  Widget _buildGroupedList(List<Map<String, dynamic>> items, ScrollController sc, TextTheme t) {
    // Group by day. Items are already newest-first.
    final out = <Widget>[];
    String? lastDay;
    for (final m in items) {
      final ts = (m['ts'] is num) ? (m['ts'] as num).toInt() : 0;
      final day = _dayLabel(ts);
      if (day != lastDay) {
        out.add(Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
          child: Text(day, style: t.labelMedium?.copyWith(
              color: Colors.indigo.shade700, fontWeight: FontWeight.w600)),
        ));
        lastDay = day;
      }
      final title = (m['title'] ?? '').toString();
      final body = (m['body'] ?? '').toString();
      final unread = ts > _readWatermark;
      final breach = _isBreach(m);
      final fixed = _isFixed(m);
      out.add(ListTile(
        dense: false,
        leading: Icon(
          breach ? Icons.gpp_maybe : fixed ? Icons.check_circle : Icons.notifications_outlined,
          color: breach ? Colors.red.shade600 : fixed ? Colors.green.shade600 : Colors.indigo.shade400,
        ),
        title: Text(
          title.isEmpty ? '(no title)' : title,
          style: TextStyle(fontWeight: unread ? FontWeight.w600 : FontWeight.normal),
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        subtitle: body.isEmpty ? null : Text(body, maxLines: 3, overflow: TextOverflow.ellipsis),
        trailing: Column(mainAxisAlignment: MainAxisAlignment.center, crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Text(_hm(ts), style: t.bodySmall),
              if (unread) Container(
                margin: const EdgeInsets.only(top: 4),
                width: 8, height: 8,
                decoration: BoxDecoration(color: Colors.orange.shade700, shape: BoxShape.circle),
              ),
            ]),
        onTap: body.length < 80 ? null : () => showDialog(
          context: context,
          builder: (dctx) => AlertDialog(
            title: Text(title),
            content: SingleChildScrollView(child: SelectableText(body)),
            actions: [
              TextButton(
                onPressed: () async {
                  await Clipboard.setData(ClipboardData(text: '$title\n$body'));
                  if (dctx.mounted) Navigator.pop(dctx);
                },
                child: const Text('Copy'),
              ),
              TextButton(onPressed: () => Navigator.pop(dctx), child: const Text('Close')),
            ],
          ),
        ),
        onLongPress: () async {
          await Clipboard.setData(ClipboardData(text: '$title\n$body'));
          if (mounted) ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Copied'), duration: Duration(seconds: 1)),
          );
        },
      ));
    }
    return ListView(controller: sc, children: out);
  }
}

/// DPDP & IT-compliance view for the phone (Rakesh, 16 Dec: "add all in phone app also"). Reads the `compliance`
/// block the IT PC puts in /api/state - the same cards, per-PC verdict list and breach register the desktop
/// Compliance page shows. A tap on a verdict chip filters the PC list to just those PCs.
class ComplianceTab extends StatefulWidget {
  const ComplianceTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;
  @override
  State<ComplianceTab> createState() => _ComplianceTabState();
}

class _ComplianceTabState extends State<ComplianceTab> {
  String? _filter; // null = all; else OK/FIX/UPGRADE/REPLACE

  @override
  Widget build(BuildContext context) {
    final c = Map<String, dynamic>.from((widget.s['compliance'] as Map?) ?? const {});
    final t = Theme.of(context).textTheme;
    if (c.isEmpty) {
      return RefreshIndicator(
        onRefresh: widget.onRefresh,
        child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(16), children: const [
          Card(child: ListTile(
            leading: Icon(Icons.verified_user),
            title: Text('No compliance data yet'),
            subtitle: Text('Make sure the PCs have the agent installed, then pull to refresh.'),
          )),
        ]),
      );
    }
    final v = Map<String, dynamic>.from((c['verdicts'] as Map?) ?? const {});
    final pcs = _ms(c['pcs']);
    final register = _ms(c['register']);
    final lines = ((c['lines'] as List?) ?? const []).map((e) => '$e').toList();

    int vi(String k) => (v[k] is num) ? (v[k] as num).toInt() : 0;
    final shownPcs = _filter == null ? pcs : pcs.where((p) => '${p['verdict']}' == _filter).toList();

    Color verdictColor(String vd) => switch (vd) {
          'OK' => Colors.green.shade700,
          'FIX' => Colors.amber.shade800,
          'UPGRADE' => Colors.deepOrange.shade700,
          'REPLACE' => Colors.red.shade700,
          _ => Colors.grey.shade700,
        };

    Widget card(String big, String label, Color color, {String? verdict}) {
      final selected = verdict != null && _filter == verdict;
      return InkWell(
        onTap: verdict == null ? null : () => setState(() => _filter = selected ? null : verdict),
        child: Container(
          margin: const EdgeInsets.only(right: 8, bottom: 8),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
          decoration: BoxDecoration(
            color: color,
            borderRadius: BorderRadius.circular(10),
            border: selected ? Border.all(color: Colors.white, width: 2) : null,
          ),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            Text(big, style: const TextStyle(color: Colors.white, fontSize: 20, fontWeight: FontWeight.bold)),
            Text(label, style: const TextStyle(color: Colors.white, fontSize: 11)),
          ]),
        ),
      );
    }

    return RefreshIndicator(
      onRefresh: widget.onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Wrap(children: [
          card('${c['compliant_pct'] ?? 0}%', 'Fully compliant', Colors.green.shade700, verdict: 'OK'),
          card('${vi('FIX')}', 'Need a fix', Colors.amber.shade800, verdict: 'FIX'),
          card('${vi('UPGRADE')}', 'Need upgrade', Colors.deepOrange.shade700, verdict: 'UPGRADE'),
          card('${vi('REPLACE')}', 'Must replace', Colors.red.shade700, verdict: 'REPLACE'),
          card('${c['incidents'] ?? 0}', 'Incidents', Colors.purple.shade700),
          card('${c['incidents_72h'] ?? 0}', 'In 72h', Colors.pink.shade700),
        ]),
        if (_filter != null)
          Padding(
            padding: const EdgeInsets.only(top: 4, bottom: 4),
            child: Row(children: [
              Text('Showing: $_filter', style: t.bodySmall),
              const Spacer(),
              TextButton(onPressed: () => setState(() => _filter = null), child: const Text('Show all')),
            ]),
          ),
        for (final ln in lines)
          Padding(padding: const EdgeInsets.symmetric(vertical: 1), child: Text('• $ln', style: t.bodySmall)),
        const SizedBox(height: 8),
        Text('PCs (${shownPcs.length})', style: t.titleSmall),
        for (final p in shownPcs)
          Card(
            child: ExpansionTile(
              leading: Icon(Icons.computer, color: verdictColor('${p['verdict']}')),
              title: Text('${p['pc']}'),
              subtitle: Text('${p['verdict']}  ·  ${p['os'] ?? ''}',
                  style: TextStyle(color: verdictColor('${p['verdict']}'))),
              children: [
                if ('${p['win11'] ?? ''}'.isNotEmpty)
                  ListTile(dense: true, title: const Text('Windows 11 CPU'), subtitle: Text('${p['win11']}')),
                if ('${p['reason'] ?? ''}'.isNotEmpty)
                  ListTile(dense: true, title: const Text('What to do / why'), subtitle: Text('${p['reason']}')),
              ],
            ),
          ),
        const SizedBox(height: 12),
        Text('Breach register (${register.length})', style: t.titleSmall),
        if (register.isEmpty)
          const Card(child: ListTile(title: Text('No security incidents on record.')))
        else
          for (final r in register)
            Card(
              child: ListTile(
                dense: true,
                leading: const Icon(Icons.warning_amber, color: Colors.red),
                title: Text('${r['pc']}  ·  ${r['severity']}'),
                subtitle: Text('${r['when']}  ·  ${r['action']}\n${r['summary']}'),
                isThreeLine: true,
              ),
            ),
      ]),
    );
  }
}
