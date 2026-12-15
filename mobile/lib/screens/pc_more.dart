import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:open_filex/open_filex.dart';

import 'package:url_launcher/url_launcher.dart';

import '../net/pc_link.dart';
import '../net/notify.dart';
import 'common.dart';
import 'pc_actions.dart' show runOnPc;

/// Office PC tabs added in 1.3: Summary (cards + setup checklist), Usage (apps, websites, productivity, advice)
/// and Inventory. All data comes from the PC's /api/state snapshot.

const catColors = {'work': Color(0xFF2A78D6), 'neutral': Color(0xFF1BAF7A), 'personal': Color(0xFFEB6834)};
const catLabels = {'work': 'Productive', 'neutral': 'Neutral', 'personal': 'Unproductive'};

Color catColor(String c) => catColors[c] ?? Colors.grey;

String fmtMin(num? m) {
  final v = (m ?? 0).round();
  return v < 60 ? '$v min' : '${v ~/ 60} h ${(v % 60).toString().padLeft(2, '0')}';
}

List<Map<String, dynamic>> _maps(Object? v) =>
    ((v as List?) ?? const []).map((e) => Map<String, dynamic>.from(e as Map)).toList();

// ------------------------------------------------------------------ summary
class SummaryTab extends StatelessWidget {
  const SummaryTab({super.key, required this.s, required this.onRefresh, required this.goTo});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;
  final void Function(int tab) goTo;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final devs = _maps(s['devices']);
    final online = devs.where((d) => d['online'] == true).length;
    final issues = _maps(s['issues']);
    final crit = issues.where((i) => i['sev'] == 'critical').length;
    final warn = issues.where((i) => i['sev'] == 'warning').length;
    final usage = s['usage'] as Map?;
    final today = usage?['today'] as Map?;
    final cats = Map<String, dynamic>.from((today?['cats'] as Map?) ?? const {});
    final total = cats.values.fold<num>(0, (a, b) => a + (b as num));
    num work = 0, pers = 0;
    for (final d in _maps(today?['devices'])) {
      work += (d['work'] as num?) ?? 0;
      pers += (d['personal'] as num?) ?? 0;
    }
    final score = work + pers > 0 ? (100 * work / (work + pers)).round() : null;
    final topApps = _maps(today?['apps']);
    final checklist = _maps(s['checklist']);
    // Setup is "done enough" to collapse the one-time section: push notifications are configured and nothing in the
    // checklist is still failing (a null/unknown item doesn't count as a failure). While still setting up, the
    // section stays open so a fresh install is guided.
    final pushDone = '${s['push_topic'] ?? ''}'.isNotEmpty;
    final checklistOk = checklist.isNotEmpty && !checklist.any((c) => c['ok'] == false);
    final setupLooksDone = pushDone && checklistOk;
    final st = Map<String, dynamic>.from(((s['monitor'] as Map?)?['status'] as Map?) ?? const {});
    final feeds = ['flows', 'syslog'].where((k) => '${st[k] ?? ''}'.contains('receiving')).length;
    final cats2 = <String, int>{};
    for (final d in devs.where((d) => d['online'] == true)) {
      final c = '${d['category'] ?? ''}'.split(' (').first.split(' /').first;
      cats2[c] = (cats2[c] ?? 0) + 1;
    }
    final catLine = (cats2.entries.toList()..sort((a, b) => b.value.compareTo(a.value)))
        .take(4)
        .map((e) => '${e.key}: ${e.value}')
        .join('  ');

    Widget card(String title, String value, String sub, Color? col, int tab) => Expanded(
          child: Card(
            child: InkWell(
              onTap: () => goTo(tab),
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(title, style: t.labelMedium),
                  Text(value, style: t.headlineSmall?.copyWith(fontWeight: FontWeight.w600, color: col)),
                  Text(sub, style: t.bodySmall, maxLines: 3, overflow: TextOverflow.ellipsis),
                ]),
              ),
            ),
          ),
        );

    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Text('PC ${s['pc']} (${s['pc_ip']}) · version ${s['version']}', style: t.bodySmall),
        if (((s['brain'] as Map?)?['summary'] ?? '').toString().isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Row(children: [
              Icon(Icons.shield_outlined, size: 16, color: Colors.teal.shade700),
              const SizedBox(width: 4),
              Expanded(child: Text('${(s['brain'] as Map)['summary']}',
                  style: t.bodySmall?.copyWith(color: Colors.teal.shade800))),
            ]),
          ),
        const SizedBox(height: 6),
        Row(children: [
          card('Devices online', '$online', catLine, null, 2),
          card('Problems', '${crit + warn}', crit + warn == 0 ? 'nothing serious' : '$crit critical, $warn warnings',
              crit > 0 ? Colors.red.shade700 : (warn > 0 ? Colors.orange.shade800 : Colors.green.shade700), 1),
        ]),
        Row(children: [
          card('Internet today', total > 0 ? fmtBytes(total) : '-',
              total > 0
                  ? '${score == null ? '' : 'productivity $score% · '}${topApps.isNotEmpty ? 'most: ${topApps.first['app']}' : ''}'
                  : 'needs traffic data from the router',
              null, 3),
          card('Router data', '$feeds of 2', feeds == 2 ? 'traffic data and router log arriving' : 'see checklist below',
              feeds == 2 ? Colors.green.shade700 : Colors.orange.shade800, 5),
        ]),
        const SizedBox(height: 8),
        Text('Open alerts (priority, fix, steps)', style: t.titleMedium),
        if (_maps(s['alerts']).where((a) => a['status'] == 'open').isEmpty)
          const Card(child: ListTile(dense: true, title: Text('No open alerts'))),
        for (final a in _maps(s['alerts']).where((a) => a['status'] == 'open').take(25))
          Card(
            child: ExpansionTile(
              dense: true,
              leading: Icon(Icons.warning_amber_rounded,
                  color: (a['prio'] as num? ?? 3) <= 1
                      ? Colors.red.shade700
                      : (a['prio'] as num? ?? 3) == 2
                          ? Colors.orange.shade800
                          : Colors.blue.shade700),
              title: Text('${a['text']}', maxLines: 3, overflow: TextOverflow.ellipsis),
              subtitle: Text('${a['prio_text']} · '
                  '${DateTime.fromMillisecondsSinceEpoch((((a['t'] as num?) ?? 0) * 1000).round()).toString().substring(0, 16)}'
                  '${(a['count'] as num? ?? 1) > 1 ? ' · ${a['count']}×' : ''}\nFix: ${a['fix']}'),
              childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final (i, step) in ((a['steps'] as List?) ?? const []).indexed)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 2),
                    child: Text('${i + 1}. $step'),
                  ),
                const SizedBox(height: 4),
                Text('Automatic fixes: PC app > Alerts > Troubleshoot.', style: t.bodySmall),
              ],
            ),
          ),
        const SizedBox(height: 8),
        const _ThreatNewsCard(),
        const SizedBox(height: 8),
        // One-time setup (push notifications, agent install, setup checklist) lives in a single collapsible section
        // at the BOTTOM of Home, so it doesn't push the daily view down (Rakesh, 15 Dec). It starts collapsed once
        // setup looks done - push is configured and no checklist item is still failing - and expands itself while
        // there's still something to set up, so a new install is still guided.
        Card(
          child: Theme(
            // hide the ExpansionTile's default divider lines for a cleaner card
            data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
            child: ExpansionTile(
              initiallyExpanded: !setupLooksDone,
              leading: Icon(setupLooksDone ? Icons.check_circle : Icons.settings_outlined,
                  color: setupLooksDone ? Colors.green.shade700 : null),
              title: Text('Setup & install', style: t.titleMedium),
              subtitle: Text(setupLooksDone ? 'All set - tap to view' : 'One-time setup steps',
                  style: t.bodySmall),
              childrenPadding: const EdgeInsets.fromLTRB(4, 0, 4, 8),
              children: [
                _PushSetupCard(topic: '${s['push_topic'] ?? ''}'),
                const SizedBox(height: 8),
                const _SetupDownloadCard(),
                const SizedBox(height: 8),
                Padding(
                  padding: const EdgeInsets.only(left: 8, bottom: 4),
                  child: Text('Setup checklist', style: t.titleMedium),
                ),
                if (checklist.isEmpty)
                  const Card(child: ListTile(title: Text('Update Network Doctor on the PC to 3.13 or newer to see this.'))),
                for (final c in checklist)
                  Card(
                    child: ListTile(
                      dense: true,
                      leading: Icon(
                          c['ok'] == true
                              ? Icons.check_circle
                              : c['ok'] == null
                                  ? Icons.radio_button_unchecked
                                  : Icons.cancel,
                          color: c['ok'] == true ? Colors.green.shade700 : (c['ok'] == null ? Colors.grey : Colors.red.shade700)),
                      title: Text('${c['title']}'),
                      subtitle: Text('${c['detail']}'),
                    ),
                  ),
                const SizedBox(height: 4),
                Padding(
                  padding: const EdgeInsets.only(left: 8),
                  child: Text('Fix the red lines on the PC: Network Doctor > Home.', style: t.bodySmall),
                ),
              ],
            ),
          ),
        ),
      ]),
    );
  }
}

// ------------------------------------------------------------------ usage
class UsageTab extends StatefulWidget {
  const UsageTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  State<UsageTab> createState() => _UsageTabState();
}

class _UsageTabState extends State<UsageTab> {
  bool _week = false;
  String _q = '';

  bool _hit(Map x) => _q.isEmpty || x.values.join(' ').toLowerCase().contains(_q.toLowerCase());

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final usage = widget.s['usage'] as Map?;
    if (usage == null) {
      return const Center(
          child: Padding(
              padding: EdgeInsets.all(24),
              child: Text('No usage data from the PC yet. It needs Network Doctor 3.13 or newer on the PC, '
                  'and traffic data (NetFlow) from the router.')));
    }
    final sm = Map<String, dynamic>.from((usage[_week ? 'week' : 'today'] as Map?) ?? const {});
    final cats = Map<String, dynamic>.from((sm['cats'] as Map?) ?? const {});
    final total = cats.values.fold<num>(0, (a, b) => a + (b as num));
    final apps = _maps(sm['apps']).where(_hit).toList();
    final sites = _maps(sm['sites']).where(_hit).toList();
    final devs = _maps(sm['devices']).where(_hit).toList();
    final insights = _maps(usage['insights']);
    final double maxApp = apps.isEmpty ? 1.0 : math.max(1.0, ((apps.first['bytes'] as num?) ?? 1).toDouble());
    num work = 0, pers = 0;
    for (final d in devs) {
      work += (d['work'] as num?) ?? 0;
      pers += (d['personal'] as num?) ?? 0;
    }
    final score = work + pers > 0 ? (100 * work / (work + pers)).round() : null;
    return RefreshIndicator(
      onRefresh: widget.onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        SegmentedButton<bool>(
          segments: const [ButtonSegment(value: false, label: Text('Today')), ButtonSegment(value: true, label: Text('7 days'))],
          selected: {_week},
          onSelectionChanged: (v) => setState(() => _week = v.first),
        ),
        const SizedBox(height: 6),
        TextField(
          decoration: const InputDecoration(
              prefixIcon: Icon(Icons.search), hintText: 'Find a user, app or website', isDense: true),
          onChanged: (v) => setState(() => _q = v),
        ),
        const SizedBox(height: 8),
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('${fmtBytes(total)} internet traffic', style: t.titleMedium),
              Text('Productive ${fmtMin(work)} · unproductive ${fmtMin(pers)}'
                  '${score == null ? '' : ' · productivity $score%'}', style: t.bodySmall),
              const SizedBox(height: 8),
              if (total > 0) _CatBar(cats: cats, total: total),
              const SizedBox(height: 6),
              Wrap(spacing: 12, children: [
                for (final c in ['work', 'neutral', 'personal'])
                  Row(mainAxisSize: MainAxisSize.min, children: [
                    Container(width: 10, height: 10, decoration: BoxDecoration(color: catColor(c), borderRadius: BorderRadius.circular(3))),
                    const SizedBox(width: 4),
                    Text(catLabels[c]!, style: t.bodySmall),
                  ]),
              ]),
            ]),
          ),
        ),
        const SizedBox(height: 8),
        Text('Apps', style: t.titleMedium),
        if (apps.isEmpty) const Card(child: ListTile(title: Text('No app traffic recorded for this period yet'))),
        for (final a in apps.take(15))
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 4),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Row(children: [
                Expanded(child: Text('${a['app']}', overflow: TextOverflow.ellipsis)),
                Text('${fmtBytes(a['bytes'] as num?)} · ${fmtMin(a['minutes'] as num?)}', style: t.bodySmall),
                IconButton(
                  tooltip: a['trusted'] == true
                      ? 'Trusted - tap to stop ignoring its usage spikes'
                      : 'Mark trusted: stop flagging its usage spikes as problems',
                  visualDensity: VisualDensity.compact,
                  icon: Icon(a['trusted'] == true ? Icons.verified : Icons.verified_outlined,
                      color: a['trusted'] == true ? Colors.green : null, size: 20),
                  onPressed: () async {
                    await runOnPc(context, 'set_trusted', {'app': a['app'], 'trusted': a['trusted'] != true});
                    await widget.onRefresh();
                  },
                ),
              ]),
              const SizedBox(height: 2),
              ClipRRect(
                borderRadius: BorderRadius.circular(4),
                child: LinearProgressIndicator(
                  value: math.min(1.0, math.max(0.02, ((a['bytes'] as num?) ?? 0).toDouble() / maxApp)),
                  minHeight: 8,
                  color: catColor('${a['cat']}'),
                  backgroundColor: Theme.of(context).colorScheme.surfaceContainerHighest,
                ),
              ),
              Text('${a['group'] ?? ''} · ${catLabels['${a['cat']}'] ?? ''}', style: t.labelSmall),
            ]),
          ),
        const SizedBox(height: 8),
        Text('People / devices', style: t.titleMedium),
        for (final d in devs.take(40))
          Card(
            child: ListTile(
              dense: true,
              title: Text('${d['name']}${'${d['dept'] ?? ''}'.isEmpty ? '' : '  ·  ${d['dept']}'}'),
              subtitle: Text('${fmtBytes(d['bytes'] as num?)} · productive ${fmtMin(d['work'] as num?)} · '
                  'unproductive ${fmtMin(d['personal'] as num?)}'
                  '${'${d['top'] ?? ''}'.isEmpty ? '' : '\nmost unproductive: ${d['top']}'}'),
              trailing: Text(d['score'] == null ? '-' : '${d['score']}%',
                  style: t.titleMedium?.copyWith(
                      color: d['score'] == null
                          ? null
                          : ((d['score'] as num) >= 70
                              ? Colors.green.shade700
                              : ((d['score'] as num) >= 40 ? Colors.orange.shade800 : Colors.red.shade700)))),
            ),
          ),
        const SizedBox(height: 8),
        Text('Websites', style: t.titleMedium),
        for (final x in sites.take(25))
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            leading: Container(width: 10, height: 10, decoration: BoxDecoration(color: catColor('${x['cat']}'), shape: BoxShape.circle)),
            title: Text('${x['site']}'),
            subtitle: Text('${x['app']}'),
            trailing: Text(
                '${fmtBytes(x['bytes'] as num?)}${((x['visits'] as num?) ?? 0) > 0 ? '\n${x['visits']} visits' : ''}',
                textAlign: TextAlign.right,
                style: t.bodySmall),
          ),
        const SizedBox(height: 8),
        // Occasional heavy-download sites (movie/game/big files) - large data in few hours. Mirrors the PC
        // dashboard's "Heavy downloads to review" so IT can spot + block them from the phone too.
        if (_maps(usage['heavy']).isNotEmpty) ...[
          Text('Heavy downloads to review', style: t.titleMedium),
          Text('Movie / game / big-file sites used briefly but pulling large data', style: t.bodySmall),
          for (final hd in _maps(usage['heavy']).where(_hit))
            Card(
              color: hd['suggest_block'] == true ? Colors.red.withValues(alpha: 0.10) : null,
              child: ListTile(
                dense: true,
                title: Text('${hd['site']}'),
                subtitle: Text('${hd['name'] ?? hd['dev']} · ${hd['days']} day(s)'
                    '${hd['suggest_block'] == true ? ' · block suggested' : ''}'),
                trailing: Text(
                    '${((hd['down_mb'] as num?) ?? 0) >= 1024 ? '${(((hd['down_mb'] as num) / 1024).toStringAsFixed(1))} GB' : '${hd['down_mb']} MB'}'
                    '\nin ${hd['hours']} h',
                    textAlign: TextAlign.right, style: t.bodySmall),
              ),
            ),
          const SizedBox(height: 4),
          Text('To block these: on the PC, Security > Block sites (paste the site names).', style: t.bodySmall),
          const SizedBox(height: 8),
        ],
        Text('What the advisor learned', style: t.titleMedium),
        for (final i in insights)
          Card(
            color: i['sev'] == 'warning' ? Colors.orange.withValues(alpha: 0.12) : null,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('${i['title']}', style: t.titleSmall),
                Text('${i['text']}'),
                if ('${i['action'] ?? ''}'.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(top: 4),
                    child: Text('What to do: ${i['action']}', style: TextStyle(color: Colors.green.shade700)),
                  ),
              ]),
            ),
          ),
        const SizedBox(height: 4),
        Text('Change categories on the PC: Usage > App list (per department too).', style: t.bodySmall),
      ]),
    );
  }
}

class _CatBar extends StatelessWidget {
  const _CatBar({required this.cats, required this.total});
  final Map<String, dynamic> cats;
  final num total;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(5),
      child: SizedBox(
        height: 14,
        child: Row(children: [
          for (final c in ['work', 'neutral', 'personal'])
            if (((cats[c] as num?) ?? 0) > 0)
              Expanded(
                flex: math.max(1, (1000 * ((cats[c] as num?) ?? 0) / total).round()),
                child: Container(color: catColor(c)),
              ),
        ]),
      ),
    );
  }
}

// ------------------------------------------------------------------ inventory
class InventoryTab extends StatefulWidget {
  const InventoryTab({super.key, required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  State<InventoryTab> createState() => _InventoryTabState();
}

class _InventoryTabState extends State<InventoryTab> {
  String _q = '';
  bool _onlyPcs = false;
  bool _onlyAttention = false;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final rows = _maps(widget.s['inventory']).where((r) {
      if (_onlyPcs && '${r['model'] ?? ''}'.isEmpty) return false;
      if (_onlyAttention && '${r['flag_text'] ?? ''}'.isEmpty) return false;
      if (_q.isEmpty) return true;
      return r.values.join(' ').toLowerCase().contains(_q.toLowerCase());
    }).toList();
    return RefreshIndicator(
      onRefresh: widget.onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        TextField(
          decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search name, IP, MAC, serial, user', isDense: true),
          onChanged: (v) => setState(() => _q = v),
        ),
        Row(children: [
          Checkbox(value: _onlyPcs, onChanged: (v) => setState(() => _onlyPcs = v ?? false)),
          const Flexible(child: Text('PCs with details')),
          Checkbox(value: _onlyAttention, onChanged: (v) => setState(() => _onlyAttention = v ?? false)),
          const Flexible(child: Text('Needs attention')),
          const Spacer(),
          Text('${rows.length} devices', style: t.bodySmall),
        ]),
        if (_maps(widget.s['inventory']).isEmpty)
          const Card(child: ListTile(title: Text('No inventory from the PC yet (Network Doctor 3.14 or newer on the PC).'))),
        for (final r in rows.take(400))
          Card(
            child: ExpansionTile(
              leading: Icon(r['online'] == true ? Icons.circle : Icons.circle_outlined,
                  size: 12, color: r['online'] == true ? Colors.green.shade700 : Colors.grey),
              title: Text('${'${r['name'] ?? ''}'.isEmpty ? r['ip'] : r['name']}'),
              subtitle: Text('${r['ip']} · ${r['category'] ?? ''}${'${r['dept'] ?? ''}'.isEmpty ? '' : ' · ${r['dept']}'}'
                  '${'${r['flag_text'] ?? ''}'.isEmpty ? '' : '\n⚠ ${r['flag_text']}'}'),
              childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              children: [
                for (final f in const [
                  ['MAC', 'mac'], ['Maker', 'vendor'], ['Host name', 'host'], ['Location', 'location'],
                  ['Status', 'status'], ['First seen', 'first_seen'], ['Windows', 'os'], ['Model', 'model'],
                  ['Serial no.', 'serial'], ['CPU', 'cpu'], ['RAM GB', 'ram_gb'], ['Disk GB', 'disk_gb'],
                  ['Free GB', 'disk_free_gb'], ['User', 'user'], ['RAM sticks', 'ram_detail'],
                  ['Disks', 'disks'], ['Graphics', 'gpu'], ['Monitors', 'monitors'], ['Keyboard', 'keyboards'],
                  ['Mouse', 'mice'], ['Printers', 'printers'], ['Antivirus', 'antivirus'], ['Firewall', 'firewall'],
                  ['Drivers', 'driver_problems'], ['Last update', 'last_update'], ['BIOS', 'bios'],
                  ['Programs', 'software_count'], ['Attention', 'flag_text'],
                ])
                  if ('${r[f[1]] ?? ''}'.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 1),
                      child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        SizedBox(width: 92, child: Text(f[0], style: t.labelMedium)),
                        Expanded(child: SelectableText('${r[f[1]]}')),
                      ]),
                    ),
              ],
            ),
          ),
      ]),
    );
  }
}

/// Background push setup: shows the ntfy topic the PC will push approvals to, lets the user subscribe in the
/// free ntfy app (which delivers even when Network Doctor is closed) and send a test. (Rakesh, 24 Nov.)
class _PushSetupCard extends StatefulWidget {
  const _PushSetupCard({required this.topic});
  final String topic;
  @override
  State<_PushSetupCard> createState() => _PushSetupCardState();
}

/// Latest cyber-threat headlines from the PC's daily feed; items that can touch Rakesh's own network
/// (SAP, Outlook/M365, MikroTik, cameras, Windows) are flagged at the top (Rakesh, 28 Nov).
class _ThreatNewsCard extends StatefulWidget {
  const _ThreatNewsCard();
  @override
  State<_ThreatNewsCard> createState() => _ThreatNewsCardState();
}

class _ThreatNewsCardState extends State<_ThreatNewsCard> {
  bool _busy = false;
  List<dynamic> _items = const [];
  int _affecting = 0;
  String? _err;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final pc = PcLink.current;
    if (pc == null) return;
    setState(() => _busy = true);
    try {
      final d = await PcLink.threatNews(pc);
      if (!mounted) return;
      setState(() {
        _items = (d['items'] as List?) ?? const [];
        _affecting = ((d['affecting'] as List?) ?? const []).length;
        _err = null;
      });
    } on PcError catch (e) {
      if (mounted) setState(() => _err = e.message);
    } catch (e) {
      if (mounted) setState(() => _err = '$e');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final cs = Theme.of(context).colorScheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.shield_outlined, size: 20),
            const SizedBox(width: 8),
            Expanded(child: Text('Latest security threats', style: t.titleMedium)),
            IconButton(
              visualDensity: VisualDensity.compact,
              onPressed: _busy ? null : _load,
              icon: _busy
                  ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.refresh, size: 20),
            ),
          ]),
          if (_affecting > 0)
            Padding(
              padding: const EdgeInsets.only(top: 2, bottom: 4),
              child: Text('$_affecting can affect your network',
                  style: t.bodySmall?.copyWith(color: cs.error, fontWeight: FontWeight.bold)),
            ),
          if (_err != null)
            Text(_err!, style: t.bodySmall?.copyWith(color: cs.error))
          else if (_items.isEmpty && !_busy)
            Text('No threat news yet.', style: t.bodySmall)
          else
            ..._items.take(8).map((it) {
              final m = Map<String, dynamic>.from(it as Map);
              final affects = m['affects_you'] == true;
              final tags = ((m['tags'] as List?) ?? const []).join(', ');
              final link = '${m['link'] ?? ''}';
              return InkWell(
                onTap: link.isEmpty ? null : () => launchUrl(Uri.parse(link), mode: LaunchMode.externalApplication),
                child: Padding(
                  padding: const EdgeInsets.symmetric(vertical: 3),
                  child: Row(crossAxisAlignment: CrossAxisAlignment.start, children: [
                    Icon(affects ? Icons.warning_amber : Icons.circle,
                        size: affects ? 16 : 7, color: affects ? cs.error : cs.outline),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                        Text('${m['title'] ?? ''}',
                            style: t.bodySmall?.copyWith(
                                fontWeight: affects ? FontWeight.bold : FontWeight.normal,
                                color: affects ? cs.error : null)),
                        if (tags.isNotEmpty)
                          Text(tags, style: t.labelSmall?.copyWith(color: cs.outline)),
                      ]),
                    ),
                  ]),
                ),
              );
            }),
        ]),
      ),
    );
  }
}

/// Download the 1-file agent setup (Setup-NetworkDoctor.cmd) from the PC to this phone, so Rakesh can get it
/// anytime/anywhere and copy it to any office PC (Rakesh, 28 Nov). The file self-elevates and installs the
/// agent, replacing any previous one.
class _SetupDownloadCard extends StatefulWidget {
  const _SetupDownloadCard();
  @override
  State<_SetupDownloadCard> createState() => _SetupDownloadCardState();
}

class _SetupDownloadCardState extends State<_SetupDownloadCard> {
  bool _busy = false;
  String? _path;

  Future<void> _download() async {
    final pc = PcLink.current;
    if (pc == null) {
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Connect to your office PC first.')));
      return;
    }
    setState(() => _busy = true);
    try {
      final path = await PcLink.downloadSetup(pc);
      if (!mounted) return;
      setState(() => _path = path);
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Saved Setup-NetworkDoctor.cmd on this phone.')));
    } on PcError catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not download: ${e.message}')));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Could not download: $e')));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.download_for_offline, size: 20),
            const SizedBox(width: 8),
            Expanded(child: Text('Agent setup file', style: t.titleMedium)),
          ]),
          const SizedBox(height: 4),
          Text('One file to install the Network Doctor agent on any office PC. Download it here, then copy it to '
              'the PC (USB/AnyDesk) and double-click. It replaces any previous agent, so no duplicates.',
              style: t.bodySmall),
          const SizedBox(height: 8),
          Row(children: [
            FilledButton.icon(
              onPressed: _busy ? null : _download,
              icon: _busy
                  ? const SizedBox(width: 16, height: 16, child: CircularProgressIndicator(strokeWidth: 2))
                  : const Icon(Icons.download),
              label: Text(_busy ? 'Downloading...' : 'Download setup (.cmd)'),
            ),
            if (_path != null) ...[
              const SizedBox(width: 8),
              TextButton.icon(
                onPressed: () => OpenFilex.open(_path!),
                icon: const Icon(Icons.folder_open, size: 18),
                label: const Text('Open'),
              ),
            ],
          ]),
          if (_path != null)
            Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text('Saved: $_path', style: t.bodySmall),
            ),
        ]),
      ),
    );
  }
}

class _PushSetupCardState extends State<_PushSetupCard> {
  String _topic = '';
  bool _busy = false;

  @override
  void initState() {
    super.initState();
    _topic = widget.topic;
  }

  Future<void> _setup({bool test = false}) async {
    final pc = PcLink.current;
    if (pc == null) return;
    setState(() => _busy = true);
    try {
      final r = await PcLink.action(pc, 'push_setup', {if (test) 'test': true});
      if (!mounted) return;
      setState(() => _topic = '${r['topic'] ?? _topic}');
      if (test) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(r['test_sent'] == true
                ? 'Test push sent - you should see it on this phone in a moment.'
                : 'Could not send the test (the PC may be offline).')));
      }
    } catch (_) {
      // best-effort
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _subscribe() async {
    if (_topic.isEmpty) return;
    // No second app needed any more (Rakesh, 9 Dec: ntfy app wouldn't install): Network Doctor receives the
    // alerts itself. Starting the service asks for notification permission and begins listening.
    await NotifyService.start(_topic);
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('Notifications turned on in this app - no other app needed.')));
    }
  }

  Future<void> _testLocal() async {
    // A LOCAL test that proves notifications are allowed on this phone, without depending on the PC or network.
    await NotifyService.testLocal();
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
          Row(children: [
            const Icon(Icons.notifications_active, size: 20),
            const SizedBox(width: 8),
            Text('Background alerts (push)', style: t.titleMedium),
          ]),
          const SizedBox(height: 4),
          const Text(
            'Get a notification on this phone for serious alerts (a security breach, the internet or router '
            'going down) and when a fix needs your approval. No other app needed - Network Doctor shows them '
            'itself. Instant while the app is open; when it is closed, it checks every ~15 minutes in the '
            'background (Android limits how often a closed app can run).',
            style: TextStyle(fontSize: 12, color: Colors.grey),
          ),
          const SizedBox(height: 8),
          if (_topic.isEmpty)
            FilledButton.icon(
              onPressed: _busy ? null : () => _setup(),
              icon: const Icon(Icons.add_alert),
              label: const Text('Turn on background push'),
            )
          else ...[
            SelectableText('Topic: $_topic', style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
            const SizedBox(height: 8),
            Wrap(spacing: 8, children: [
              FilledButton.icon(
                onPressed: _busy ? null : _subscribe,
                icon: const Icon(Icons.notifications_active, size: 18),
                label: const Text('Turn on notifications'),
              ),
              OutlinedButton.icon(
                onPressed: _busy ? null : _testLocal,
                icon: const Icon(Icons.notification_add, size: 18),
                label: const Text('Test notification'),
              ),
              TextButton.icon(
                onPressed: _busy ? null : () => _setup(test: true),
                icon: const Icon(Icons.wifi_tethering, size: 18),
                label: const Text('Test from PC'),
              ),
            ]),
            const SizedBox(height: 4),
            const Text('In the ntfy app, this phone stays subscribed in the background. One-time: install ntfy '
                'from the Play Store if asked, then tap Subscribe.', style: TextStyle(fontSize: 11, color: Colors.grey)),
          ],
        ]),
      ),
    );
  }
}
