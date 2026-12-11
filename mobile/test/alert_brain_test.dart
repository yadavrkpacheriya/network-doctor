import 'package:flutter_test/flutter_test.dart';
import 'package:network_doctor/ml/alert_brain.dart';
import 'package:network_doctor/ml/decision_tree.dart';
import 'package:shared_preferences/shared_preferences.dart';

Map<String, dynamic> alert(String id,
        {int prio = 2, String title = 'x', String verdict = '', int count = 1, String ip = '', double? t}) =>
    {
      'id': id,
      'prio': prio,
      'title': title,
      'text': title,
      'verdict': verdict,
      'count': count,
      'ip': ip,
      't': t ?? DateTime(2026, 12, 11, 11).millisecondsSinceEpoch / 1000,
      'status': 'open',
    };

void main() {
  group('Decision tree', () {
    test('learns a one-feature rule and explains it', () {
      final data = [
        for (var i = 0; i < 6; i++) Sample([i.toDouble(), 0], i >= 3 ? 1 : 0),
      ];
      final t = DecisionTree.fit(data);
      expect(t.predict([5, 0]).p, greaterThan(0.6));
      expect(t.predict([0, 0]).p, lessThan(0.4));
      final path = t.predict([5, 0]).path;
      expect(path.single.feature, 0);
      expect(path.single.threshold, 2.5);
    });

    test('learns an AND of two features (needs depth 2)', () {
      final data = <Sample>[
        for (var r = 0; r < 3; r++) ...[
          Sample([0, 0], 0),
          Sample([0, 1], 0),
          Sample([1, 0], 0),
          Sample([1, 1], 1),
        ]
      ];
      final t = DecisionTree.fit(data, minLeaf: 1);
      expect(t.predict([1, 1]).p, greaterThan(0.7));
      expect(t.predict([1, 0]).p, lessThan(0.3));
      expect(t.predict([0, 1]).p, lessThan(0.3));
      expect(t.depth, 2);
    });

    test('never claims certainty from a tiny leaf (Laplace smoothing)', () {
      final t = DecisionTree.fit([Sample([0], 0), Sample([1], 1)], minLeaf: 1);
      final p = t.predict([1]).p;
      expect(p, lessThan(1));
      expect(p, greaterThan(0.5));
    });

    test('sample weights move the split', () {
      final data = [Sample([0], 0, 5), Sample([0], 1, 1), Sample([1], 1, 5)];
      final t = DecisionTree.fit(data, minLeaf: 1);
      expect(t.predict([0]).p, lessThan(0.5));
    });

    test('survives a JSON round trip', () {
      final data = [for (var i = 0; i < 8; i++) Sample([i.toDouble(), (i % 2).toDouble()], i > 4 ? 1 : 0)];
      final t = DecisionTree.fit(data);
      final back = DecisionTree.fromJson(t.toJson());
      for (var i = 0; i < 8; i++) {
        expect(back.predict([i.toDouble(), 0]).p, t.predict([i.toDouble(), 0]).p);
      }
    });

    test('leave-one-out accuracy is high on a clean rule, null on too little data', () {
      final data = [for (var i = 0; i < 12; i++) Sample([i.toDouble()], i >= 6 ? 1 : 0)];
      expect(DecisionTree.looAccuracy(data), greaterThanOrEqualTo(0.8));
      expect(DecisionTree.looAccuracy(data.sublist(0, 4)), isNull);
    });

    test('rejects mismatched feature counts', () {
      expect(() => DecisionTree.fit([Sample([1, 2], 1), Sample([1], 0)]), throwsArgumentError);
      final t = DecisionTree.fit([Sample([1, 2], 1), Sample([0, 2], 0)]);
      expect(() => t.predict([1]), throwsArgumentError);
    });
  });

  group('Alert features', () {
    test('kinds, verdict and device category become features', () {
      final x = alertFeatures(
          alert('1', prio: 1, title: 'DVR is reachable from the internet', verdict: 'genuine', ip: '10.0.0.9'),
          deviceCat: {'10.0.0.9': 'CCTV cameras / DVR / NVR'});
      expect(x.length, featureNames.length);
      expect(x[featureNames.indexOf('priority')], 1);
      expect(x[featureNames.indexOf('pc_verdict')], 2);
      expect(x[featureNames.indexOf('dev_camera')], 1);
      expect(x[featureNames.indexOf('kind_exposure')], 1);
      expect(x[featureNames.indexOf('kind_disk')], 0);
    });

    test('bad or missing fields never throw', () {
      final x = alertFeatures({'prio': 'high', 'count': null, 't': 'soon', 'title': 42});
      expect(x.length, featureNames.length);
      expect(x.every((v) => v.isFinite), isTrue);
    });
  });

  group('Alert brain', () {
    setUp(() => SharedPreferences.setMockInitialValues({}));

    test('before any answers it follows the PC verdict', () {
      final b = AlertBrain.empty();
      expect(b.score(alert('1', verdict: 'likely_false')).likelyNoise, isTrue);
      expect(b.score(alert('2', prio: 1, title: 'malware found on PC')).p, greaterThan(0.8));
      expect(b.score(alert('3')).learned, isFalse);
    });

    test('learns that one kind of alert is noise in this office, and remembers it', () async {
      final b = await AlertBrain.load();
      for (var i = 0; i < 8; i++) {
        await b.teach(alert('cam$i', title: 'Camera 192.168.0.${50 + i} went dark', ip: '192.168.0.${50 + i}'), false);
        await b.teach(alert('dup$i', title: 'IP conflict on 192.168.0.${70 + i}'), true);
      }
      expect(b.trained, isTrue);
      final s = b.score(alert('new', title: 'Camera 192.168.0.99 went dark', ip: '192.168.0.99'));
      expect(s.likelyNoise, isTrue);
      expect(s.learned, isTrue);
      expect(s.reason, contains('false alarm'));
      expect(b.score(alert('new2', title: 'IP conflict on 192.168.0.80')).p, greaterThan(0.6));
      expect(b.accuracy, greaterThanOrEqualTo(0.8));

      final again = await AlertBrain.load(); // stored on the phone
      expect(again.answers, 16);
      expect(again.score(alert('new', title: 'Camera 192.168.0.99 went dark', ip: '192.168.0.99')).likelyNoise,
          isTrue);
      // the split it chose is on the kind of alert, not the incidental "has an IP"
      expect(s.reason, contains(' alert'));
    });

    test('an explicit answer wins over a later implicit one, and is shown for that alert', () async {
      final b = await AlertBrain.load();
      final a = alert('42', title: 'Disk is hot');
      await b.teach(a, false);
      await b.teach(a, true, how: 'fix');
      expect(b.answerFor('42'), 0);
      expect(b.score(a).reason, 'you said false alarm');
      await b.teach(a, true); // changing your own answer is allowed
      expect(b.answerFor('42'), 1);
      expect(b.answers, 1);
    });

    test('forget clears everything', () async {
      final b = await AlertBrain.load();
      await b.teach(alert('1'), true);
      await b.forget();
      expect((await AlertBrain.load()).answers, 0);
    });

    test('deviceCategories reads the snapshot device list', () {
      expect(deviceCategories({
        'devices': [
          {'ip': '1.2.3.4', 'category': 'Router'},
          'junk',
        ]
      }), {'1.2.3.4': 'Router'});
    });
  });
}
