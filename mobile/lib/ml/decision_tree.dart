// A small CART decision tree that trains and runs entirely on the phone (pure Dart, no packages, no cloud).
//
// Used by alert_brain.dart to learn, from Rakesh's own answers, which Network Doctor alerts are real problems in
// HIS office and which are noise. Trees suit this job: they learn from a few dozen examples, they run in
// microseconds, and every prediction can be explained as a short rule ("seen 5x and the PC says likely false").
//
// Binary classification (label 1 = real problem, 0 = false alarm), Gini impurity, per-sample weights, numeric
// features with threshold splits (booleans are 0/1). Leaves hold Laplace-smoothed probabilities so a leaf built
// from two examples never claims 100%.

import 'dart:math' as math;

class Sample {
  Sample(this.x, this.y, [this.w = 1.0]);
  final List<double> x;
  final int y; // 1 = real, 0 = false alarm
  final double w;
}

class _Node {
  _Node.leaf(this.p, this.n)
      : feature = -1,
        threshold = 0,
        left = null,
        right = null;
  _Node.split(this.feature, this.threshold, this.left, this.right, this.p, this.n);

  final int feature; // -1 = leaf
  final double threshold; // go left when x[feature] <= threshold
  final _Node? left;
  final _Node? right;
  final double p; // smoothed probability of "real" at this node
  final double n; // total sample weight that reached this node

  bool get isLeaf => feature < 0;

  Map<String, dynamic> toJson() => isLeaf
      ? {'p': p, 'n': n}
      : {'f': feature, 't': threshold, 'p': p, 'n': n, 'l': left!.toJson(), 'r': right!.toJson()};

  static _Node fromJson(Map<String, dynamic> j) {
    final p = (j['p'] as num).toDouble(), n = (j['n'] as num).toDouble();
    if (!j.containsKey('f')) return _Node.leaf(p, n);
    return _Node.split((j['f'] as num).toInt(), (j['t'] as num).toDouble(),
        fromJson((j['l'] as Map).cast<String, dynamic>()), fromJson((j['r'] as Map).cast<String, dynamic>()), p, n);
  }
}

/// One step of the path a prediction took - used to explain a score in plain words.
class PathStep {
  PathStep(this.feature, this.threshold, this.wentLeft);
  final int feature;
  final double threshold;
  final bool wentLeft; // true: x[feature] <= threshold
}

class Prediction {
  Prediction(this.p, this.path, this.support);
  final double p; // probability the alert is real (0..1)
  final List<PathStep> path;
  final double support; // sample weight at the leaf - how much evidence backs this answer
}

class DecisionTree {
  DecisionTree._(this._root, this.nFeatures);

  final _Node _root;
  final int nFeatures;

  static const _alpha = 1.0; // Laplace smoothing

  static double _prob(double pos, double total) => (pos + _alpha) / (total + 2 * _alpha);

  /// Trains a tree. [maxDepth] keeps it small and explainable; a split needs [minLeaf] weight on each side.
  /// [prefer] lists feature indexes to try first: when two features split the data equally well, the earlier one
  /// wins, so the tree explains itself with the more meaningful feature (e.g. "camera alert" over "has an IP").
  static DecisionTree fit(List<Sample> data,
      {int maxDepth = 4, double minLeaf = 2, double minGain = 1e-6, List<int> prefer = const []}) {
    if (data.isEmpty) throw ArgumentError('no training data');
    final nf = data.first.x.length;
    for (final s in data) {
      if (s.x.length != nf) throw ArgumentError('every sample needs $nf features');
    }
    final order = [...prefer.where((f) => f >= 0 && f < nf), for (var f = 0; f < nf; f++) if (!prefer.contains(f)) f];
    return DecisionTree._(_grow(data, 0, maxDepth, minLeaf, minGain, order), nf);
  }

  static double _gini(double pos, double total) {
    if (total <= 0) return 0;
    final q = pos / total;
    return 2 * q * (1 - q);
  }

  static _Node _grow(List<Sample> d, int depth, int maxDepth, double minLeaf, double minGain, List<int> order) {
    var total = 0.0, pos = 0.0;
    for (final s in d) {
      total += s.w;
      if (s.y == 1) pos += s.w;
    }
    final p = _prob(pos, total);
    if (depth >= maxDepth || pos == 0 || pos == total || total < 2 * minLeaf) return _Node.leaf(p, total);

    final parent = _gini(pos, total);
    var bestGain = minGain, bestF = -1, bestT = 0.0;
    for (final f in order) {
      final sorted = [...d]..sort((a, b) => a.x[f].compareTo(b.x[f]));
      var lw = 0.0, lp = 0.0;
      for (var i = 0; i < sorted.length - 1; i++) {
        lw += sorted[i].w;
        if (sorted[i].y == 1) lp += sorted[i].w;
        final a = sorted[i].x[f], b = sorted[i + 1].x[f];
        if (a == b) continue; // only split between different values
        final rw = total - lw, rp = pos - lp;
        if (lw < minLeaf || rw < minLeaf) continue;
        final gain = parent - (lw / total) * _gini(lp, lw) - (rw / total) * _gini(rp, rw);
        if (gain > bestGain + 1e-12) {
          bestGain = gain;
          bestF = f;
          bestT = (a + b) / 2;
        }
      }
    }
    if (bestF < 0) return _Node.leaf(p, total);
    final l = <Sample>[], r = <Sample>[];
    for (final s in d) {
      (s.x[bestF] <= bestT ? l : r).add(s);
    }
    return _Node.split(bestF, bestT, _grow(l, depth + 1, maxDepth, minLeaf, minGain, order),
        _grow(r, depth + 1, maxDepth, minLeaf, minGain, order), p, total);
  }

  Prediction predict(List<double> x) {
    if (x.length != nFeatures) throw ArgumentError('expected $nFeatures features, got ${x.length}');
    var node = _root;
    final path = <PathStep>[];
    while (!node.isLeaf) {
      final left = x[node.feature] <= node.threshold;
      path.add(PathStep(node.feature, node.threshold, left));
      node = left ? node.left! : node.right!;
    }
    return Prediction(node.p, path, node.n);
  }

  int get depth {
    int d(_Node n) => n.isLeaf ? 0 : 1 + math.max(d(n.left!), d(n.right!));
    return d(_root);
  }

  Map<String, dynamic> toJson() => {'nf': nFeatures, 'root': _root.toJson()};

  static DecisionTree fromJson(Map<String, dynamic> j) =>
      DecisionTree._(_Node.fromJson((j['root'] as Map).cast<String, dynamic>()), (j['nf'] as num).toInt());

  /// Leave-one-out accuracy (0..1) - an honest "how often would the tree have been right" figure for small data.
  /// Only the [last] most recent samples are tested so it stays fast on a phone.
  static double? looAccuracy(List<Sample> data,
      {int last = 60, int maxDepth = 4, double minLeaf = 2, List<int> prefer = const []}) {
    if (data.length < 6) return null;
    final start = math.max(0, data.length - last);
    var right = 0, tested = 0;
    for (var i = start; i < data.length; i++) {
      final train = [...data.sublist(0, i), ...data.sublist(i + 1)];
      if (!train.any((s) => s.y == 1) || !train.any((s) => s.y == 0)) continue;
      final t = fit(train, maxDepth: maxDepth, minLeaf: minLeaf, prefer: prefer);
      if ((t.predict(data[i].x).p >= 0.5 ? 1 : 0) == data[i].y) right++;
      tested++;
    }
    return tested == 0 ? null : right / tested;
  }
}
