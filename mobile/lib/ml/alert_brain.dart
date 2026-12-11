// Alert brain: an on-phone machine-learning decision tree that learns which Network Doctor alerts are REAL
// problems in this office and which are noise, from the owner's own answers (Rakesh, 11 Dec: "make it more
// advanced with an intelligent ML tree for mobile").
//
// Why this target: the PC's checks (judge verdict, confirmation rules) are the same for every office, but what
// counts as noise is local - one office's cloud backup "beacons" every hour, another office's camera goes dark
// every night. Only the person who answers the alerts knows that, so the phone learns it from them.
//
// How it learns, all on the phone (nothing leaves it):
//  - Explicit answers on an alert's page: "Real problem" / "False alarm".
//  - Implicit answers: pressing a Fix / Approve (real), Mark fixed (real), Reject a proposed fix (false alarm).
//  - Each answer stores the alert's features + the label. The tree is re-trained on the spot (milliseconds).
//
// How it scores: before it has enough answers it uses a built-in rule prior (the PC's own verdict, priority,
// how serious the kind of alert is). As answers come in, the learned tree's weight grows (n / (n + 8)), so a few
// odd answers can't flip it, but 20+ answers make it truly the owner's own model.
//
// Safety: it never hides a "Fix now" (P1) alert and never touches notifications - it only sorts and folds the
// "Needs you" list and shows its reason, so a wrong guess costs a tap, never a missed breach.

import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

import 'decision_tree.dart';

/// Kinds of alert, matched on the alert's title + text. Order = feature order (one 0/1 feature each).
const List<(String, String)> alertKinds = [
  ('exposure', r'internet|port forward|upnp|reachable from|exposed|open to'),
  ('beacon', r'beacon|outside address|calls home|unknown server|outside'),
  ('malware', r'malware|virus|trojan|ransom|miner|infect|breach|hack'),
  ('ip_conflict', r'conflict|duplicate ip|typed by hand|dhcp'),
  ('camera', r'camera|cctv|nvr|dvr|frozen|dark|video'),
  ('disk', r'disk|ssd|smart|drive|storage|temperature|hot'),
  ('down', r'\bdown\b|offline|unreachable|no internet|lost|restart|reboot|power'),
  ('slow', r'slow|latency|speed|bandwidth|packet loss|jitter'),
  ('login', r'password|login|default|weak|brute'),
];

final List<RegExp> _kindRe = [for (final k in alertKinds) RegExp(k.$2, caseSensitive: false)];

/// Feature names, in order - used to explain a prediction in plain words.
final List<String> featureNames = [
  'priority', // 0: 1 = fix now .. 3 = this week
  'pc_verdict', // 1: 0 likely false, 1 unknown/check, 2 genuine
  'repeats', // 2: how many times it fired
  'hours_open', // 3: hours since first seen
  'hours_active', // 4: hours between first and last sighting
  'hour_of_day', // 5: when it first fired (phone's clock)
  'night', // 6: fired between 21:00 and 07:00
  'auto', // 7: the PC brain is handling it
  'has_device', // 8: names one device (IP)
  'dev_camera', // 9
  'dev_pc', // 10
  'dev_network', // 11: router / switch / AP
  for (final k in alertKinds) 'kind_${k.$1}', // 12..
];

/// Tie-break order for splits: what the alert IS, then what the PC thinks, then the device, then timing.
final List<int> _prefer = [
  for (var i = 12; i < featureNames.length; i++) i,
  1, 0, 9, 10, 11, 2, 7, 6, 3, 4, 5, 8,
];

double _num(Object? v, [double d = 0]) => v is num ? v.toDouble() : (double.tryParse('${v ?? ''}') ?? d);

/// Turns one alert (as the PC sends it) into the numeric feature vector the tree uses.
/// [deviceCat] maps an IP to the phone's device category text (see model.dart Cat), used for the dev_* features.
List<double> alertFeatures(Map a, {Map<String, String> deviceCat = const {}, DateTime? now}) {
  final nowS = (now ?? DateTime.now()).millisecondsSinceEpoch / 1000;
  final t = _num(a['t'], nowS), last = _num(a['last'], t);
  final verdict = '${a['verdict'] ?? ''}';
  final first = DateTime.fromMillisecondsSinceEpoch((t * 1000).round());
  final hour = first.hour.toDouble();
  final ip = '${a['ip'] ?? ''}';
  final cat = (deviceCat[ip] ?? '').toLowerCase();
  final text = '${a['title'] ?? ''} ${a['text'] ?? ''}';
  final auto = a['autofix'] == 'trying' || a['autofix'] == 'done' || a['auto_safe'] == true;
  return [
    _num(a['prio'], 3).clamp(1, 3).toDouble(),
    verdict == 'likely_false' ? 0 : (verdict == 'genuine' ? 2 : 1),
    _num(a['count'], 1).clamp(1, 999).toDouble(),
    ((nowS - t) / 3600).clamp(0, 24 * 60).toDouble(),
    ((last - t) / 3600).clamp(0, 24 * 60).toDouble(),
    hour,
    (hour >= 21 || hour < 7) ? 1 : 0,
    auto ? 1 : 0,
    ip.isNotEmpty ? 1 : 0,
    cat.startsWith('cctv') ? 1 : 0,
    cat.startsWith('computer') ? 1 : 0,
    (cat.startsWith('router') || cat.startsWith('network')) ? 1 : 0,
    for (final re in _kindRe) re.hasMatch(text) ? 1 : 0,
  ];
}

/// The built-in starting point, before any answers: the PC's own judgement plus how serious the kind is.
/// Returns (probability real, reason).
(double, String) priorScore(List<double> x) {
  final prio = x[0], verdict = x[1];
  double kind(String k) => x[12 + alertKinds.indexWhere((e) => e.$1 == k)];
  if (verdict == 0) return (0.2, 'the PC already rates it a likely false alarm');
  if (kind('malware') == 1 || kind('exposure') == 1) return (0.9, 'security alerts are real until proven otherwise');
  if (verdict == 2) return (0.85, 'the PC confirmed it');
  if (prio == 1) return (0.8, 'the PC rates it fix-now');
  if (x[7] == 1) return (0.45, 'the PC brain is already handling it');
  if (prio == 3) return (0.45, 'low priority');
  return (0.6, 'not judged yet');
}

class BrainScore {
  BrainScore(this.p, this.reason, this.learned);
  final double p; // probability real, 0..1
  final String reason; // one short line, plain words
  final bool learned; // true when the owner's answers decided it (not just the built-in prior)

  int get percent => (p * 100).round();
  bool get likelyNoise => p < 0.3;
}

class _Label {
  _Label(this.id, this.x, this.y, this.at, this.how);
  final String id;
  final List<double> x;
  final int y;
  final int at; // ms
  final String how; // 'answer' | 'fix' | 'approve' | 'reject' | 'fixed'

  Map<String, dynamic> toJson() => {'id': id, 'x': x, 'y': y, 'at': at, 'how': how};

  static _Label? fromJson(Object? o) {
    if (o is! Map) return null;
    final x = (o['x'] as List?)?.map((e) => _num(e)).toList();
    if (x == null || x.length != featureNames.length) return null; // older feature layout - drop it
    return _Label('${o['id']}', x, (o['y'] == 1) ? 1 : 0, _num(o['at']).toInt(), '${o['how'] ?? 'answer'}');
  }
}

class AlertBrain {
  AlertBrain._(this._labels);

  static const _key = 'nd_alert_brain_v1';
  static const maxLabels = 400;
  static const _priorWeight = 8.0; // answers needed for the learned tree to count as much as the prior

  final List<_Label> _labels;
  DecisionTree? _tree;
  double? _accuracy;

  /// An empty brain (tests, or before the first answer).
  factory AlertBrain.empty() => AlertBrain._([]);

  static Future<AlertBrain> load() async {
    try {
      final p = await SharedPreferences.getInstance();
      final raw = p.getString(_key);
      if (raw == null) return AlertBrain.empty();
      final list = (jsonDecode(raw) as List).map(_Label.fromJson).whereType<_Label>().toList();
      return AlertBrain._(list).._retrain();
    } catch (_) {
      return AlertBrain.empty();
    }
  }

  Future<void> _save() async {
    try {
      final p = await SharedPreferences.getInstance();
      await p.setString(_key, jsonEncode([for (final l in _labels) l.toJson()]));
    } catch (_) {}
  }

  int get answers => _labels.length;
  int get realAnswers => _labels.where((l) => l.y == 1).length;
  double? get accuracy => _accuracy;
  bool get trained => _tree != null;

  /// The owner's last answer for this alert id: 1 real, 0 false alarm, null none.
  int? answerFor(String id) {
    for (final l in _labels.reversed) {
      if (l.id == id) return l.y;
    }
    return null;
  }

  /// Weight of each answer: explicit answers count most, and recent ones more than old ones (an office changes).
  double _weight(_Label l, int nowMs) {
    final base = l.how == 'answer' ? 1.0 : 0.6;
    final ageDays = (nowMs - l.at) / 86400000;
    return base * (ageDays > 60 ? 0.5 : 1.0);
  }

  void _retrain() {
    _tree = null;
    _accuracy = null;
    if (_labels.length < 3) return;
    final hasBoth = _labels.any((l) => l.y == 1) && _labels.any((l) => l.y == 0);
    if (!hasBoth) return;
    final now = DateTime.now().millisecondsSinceEpoch;
    final data = [for (final l in _labels) Sample(l.x, l.y, _weight(l, now))];
    _tree = DecisionTree.fit(data, maxDepth: 4, minLeaf: 1.5, prefer: _prefer);
    _accuracy = DecisionTree.looAccuracy(data, maxDepth: 4, minLeaf: 1.5, prefer: _prefer);
  }

  /// Records the owner's verdict on an alert and re-trains. A later answer for the same alert replaces the earlier.
  Future<void> teach(Map a, bool real, {String how = 'answer', Map<String, String> deviceCat = const {}}) async {
    final id = '${a['id'] ?? a['title'] ?? a['text']}';
    // an implicit signal never overrides an explicit answer already given for this alert
    if (how != 'answer' && _labels.any((l) => l.id == id && l.how == 'answer')) return;
    _labels.removeWhere((l) => l.id == id);
    _labels.add(_Label(id, alertFeatures(a, deviceCat: deviceCat), real ? 1 : 0,
        DateTime.now().millisecondsSinceEpoch, how));
    if (_labels.length > maxLabels) _labels.removeRange(0, _labels.length - maxLabels);
    _retrain();
    await _save();
  }

  Future<void> forget() async {
    _labels.clear();
    _retrain();
    await _save();
  }

  BrainScore score(Map a, {Map<String, String> deviceCat = const {}, DateTime? now}) {
    final x = alertFeatures(a, deviceCat: deviceCat, now: now);
    final (pp, preason) = priorScore(x);
    final id = '${a['id'] ?? ''}';
    final own = id.isEmpty ? null : answerFor(id);
    if (own != null) return BrainScore(own == 1 ? 0.97 : 0.03, own == 1 ? 'you said real' : 'you said false alarm', true);
    final t = _tree;
    if (t == null) return BrainScore(pp, preason, false);
    final pred = t.predict(x);
    final w = _labels.length / (_labels.length + _priorWeight);
    final p = w * pred.p + (1 - w) * pp;
    final learned = w >= 0.5 && pred.support >= 1.5;
    return BrainScore(p, learned ? explain(pred, x) : preason, learned);
  }

  /// The tree's path in plain words, most telling steps last-first, at most two.
  static String explain(Prediction pred, List<double> x) {
    final parts = <String>[];
    for (final s in pred.path.reversed) {
      final w = _stepWords(s, x);
      if (w != null && !parts.contains(w)) parts.add(w);
      if (parts.length == 2) break;
    }
    final head = pred.p >= 0.5 ? 'like the ones you called real' : 'like your false alarms';
    return parts.isEmpty ? head : '$head: ${parts.join(', ')}';
  }

  static String? _stepWords(PathStep s, List<double> x) {
    final name = featureNames[s.feature];
    final v = x[s.feature];
    final t = s.threshold;
    if (name.startsWith('kind_')) {
      final k = name.substring(5).replaceAll('_', ' ');
      return v >= 0.5 ? '$k alert' : 'not a $k alert';
    }
    switch (name) {
      case 'priority':
        return v <= 1 ? 'fix-now priority' : (v >= 3 ? 'low priority' : 'fix-today priority');
      case 'pc_verdict':
        return v == 0 ? 'PC says likely false' : (v == 2 ? 'PC confirmed it' : null);
      case 'repeats':
        return s.wentLeft ? 'fired ${v.toInt()}x' : 'repeats a lot (${v.toInt()}x)';
      case 'hours_open':
      case 'hours_active':
        return s.wentLeft ? 'short-lived (under ${t.toStringAsFixed(t < 10 ? 1 : 0)} h)' : 'long-running';
      case 'hour_of_day':
        return 'fired around ${v.toInt()}:00';
      case 'night':
        return v >= 0.5 ? 'fired at night' : 'fired in office hours';
      case 'auto':
        return v >= 0.5 ? 'PC is handling it' : null;
      case 'dev_camera':
        return v >= 0.5 ? 'on a camera' : null;
      case 'dev_pc':
        return v >= 0.5 ? 'on a PC' : null;
      case 'dev_network':
        return v >= 0.5 ? 'on network gear' : null;
      case 'has_device':
        return v >= 0.5 ? null : 'no single device';
    }
    return null;
  }
}

/// IP -> device category text, from the PC snapshot's device list.
Map<String, String> deviceCategories(Map s) {
  final out = <String, String>{};
  for (final d in (s['devices'] as List?) ?? const []) {
    if (d is Map && d['ip'] != null) out['${d['ip']}'] = '${d['category'] ?? ''}';
  }
  return out;
}
