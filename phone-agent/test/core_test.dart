// The rules a staff phone follows, checked here instead of on the phone.
import 'package:flutter_test/flutter_test.dart';
import 'package:nd_agent/core/geo.dart';
import 'package:nd_agent/core/report.dart';

// the office (Ghiloth) and a second site far enough away to be unambiguous
const office = Site('Office', 27.8120, 76.4350);
const branch = Site('Branch', 28.1900, 76.6100);

Fix at(double lat, double lon, {int minute = 0, double acc = 10, String site = ''}) =>
    Fix(DateTime(2026, 12, 20, 10, minute), lat, lon, accuracyM: acc, battery: 80, site: site);

void main() {
  group('where the phone is', () {
    test('a known distance comes out right', () {
      // one degree of latitude is ~111 km anywhere on Earth
      final d = metresBetween(27.0, 76.0, 28.0, 76.0);
      expect(d, closeTo(111195, 500));
      expect(metresBetween(27.812, 76.435, 27.812, 76.435), 0);
    });

    test('inside the office is the office, a kilometre away is elsewhere', () {
      expect(siteFor([office, branch], 27.8121, 76.4351)?.name, 'Office');
      expect(siteFor([office, branch], 27.8220, 76.4350), isNull);
      expect(siteFor([], 27.8121, 76.4351), isNull);
    });

    test('when two sites overlap the closer one wins', () {
      const a = Site('Client A', 27.8120, 76.4350, radiusM: 900);
      const b = Site('Client B', 27.8160, 76.4350, radiusM: 900);
      expect(siteFor([a, b], 27.8158, 76.4350)?.name, 'Client B');
      expect(siteFor([a, b], 27.8122, 76.4350)?.name, 'Client A');
    });
  });

  group('what is worth sending', () {
    test('the first fix always goes', () {
      expect(worthSending(null, at(27.812, 76.435)), isTrue);
    });

    test('a phone sitting on a desk does not report every minute', () {
      final last = at(27.812, 76.435, minute: 0, site: 'Office');
      expect(worthSending(last, at(27.8121, 76.4351, minute: 5, site: 'Office')), isFalse);
    });

    test('but a still phone still checks in every half hour', () {
      final last = at(27.812, 76.435, minute: 0, site: 'Office');
      expect(worthSending(last, at(27.812, 76.435, minute: 35, site: 'Office')), isTrue);
    });

    test('a real move is reported', () {
      final last = at(27.812, 76.435, minute: 0);
      expect(worthSending(last, at(27.8160, 76.4350, minute: 10)), isTrue);
    });

    test('arriving at or leaving a site is always reported', () {
      final last = at(27.812, 76.435, minute: 0, site: '');
      expect(worthSending(last, at(27.8121, 76.4351, minute: 3, site: 'Office')), isTrue);
    });

    test('a GPS wobble indoors is not a journey', () {
      final last = at(27.812, 76.435, minute: 0, site: 'Office');
      // claims to have moved ~200 m, but the fix is only accurate to 400 m
      expect(worthSending(last, at(27.8138, 76.435, minute: 10, acc: 400, site: 'Office')), isFalse);
      // and a hopeless fix is dropped outright
      expect(worthSending(last, at(27.9, 76.5, minute: 10, acc: 3000)), isFalse);
    });

    test('a clock that jumps backwards cannot flood the outbox', () {
      final last = at(27.812, 76.435, minute: 30);
      expect(worthSending(last, at(27.900, 76.500, minute: 5)), isFalse);
    });
  });

  group('off-site during working hours', () {
    const hours = WorkHours();
    test('away from every site in the middle of a working day raises it', () {
      expect(offSiteAlert(Fix(DateTime(2026, 12, 21, 11), 27.9, 76.5), hours), isTrue); // Monday
    });
    test('at a site it does not', () {
      expect(offSiteAlert(Fix(DateTime(2026, 12, 21, 11), 27.812, 76.435, site: 'Office'), hours), isFalse);
    });
    test('and outside working hours or on Sunday it does not', () {
      expect(offSiteAlert(Fix(DateTime(2026, 12, 21, 21), 27.9, 76.5), hours), isFalse);
      expect(offSiteAlert(Fix(DateTime(2026, 12, 20, 11), 27.9, 76.5), hours), isFalse); // Sunday
    });
  });

  test('a day at one desk thins to a few rows', () {
    final day = [for (var m = 0; m < 60; m++) at(27.812, 76.435, minute: m, site: 'Office')];
    expect(thinTrail(day).length, 1);
    final out = thinTrail([...day, at(28.19, 76.61, minute: 59, site: 'Branch')]);
    expect(out.length, 2);
    expect(out.last.site, 'Branch');
  });

  group('files the app will accept', () {
    final allowed = RegExp(r'^(pc|usage|activity)-[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}\.(json|csv)$');

    test('an awkward phone name is made safe', () {
      expect(safeDeviceId("Rakesh's Pixel 8a"), 'Rakeshs_Pixel_8a');
      expect(safeDeviceId('__9x'), '9x');
      expect(safeDeviceId('!!!'), 'phone');
      expect(safeDeviceId('a' * 200).length, 63);
    });

    test('every report name matches what nd_agentdrop allows', () {
      for (final n in [
        reportFileName('pc', "Rakesh's Pixel 8a"),
        reportFileName('usage', 'सेल्स फ़ोन'),
        reportFileName('activity', 'Field Phone (Sales)', ext: 'csv'),
      ]) {
        expect(allowed.hasMatch(n), isTrue, reason: n);
      }
    });

    test('the device report carries the place, not just the name', () {
      final r = deviceReport(
          deviceId: 'Pixel 8a',
          agentVersion: '1.0.0',
          battery: 71,
          site: 'Office',
          lastFix: at(27.812, 76.435),
          now: DateTime.utc(2026, 12, 20, 10));
      expect(r['pc'], 'Pixel_8a');
      expect(r['kind'], 'phone');
      expect(r['site'], 'Office');
      expect(r['battery'], 71);
      expect(r['lat'], closeTo(27.812, 0.0001));
    });

    test('the trail csv quotes a site name with a comma', () {
      final csv = trailCsv([at(27.812, 76.435, site: 'Client, Neemrana')]);
      expect(csv.split('\n').first, 'time,lat,lon,accuracy_m,site,battery');
      expect(csv, contains('"Client, Neemrana"'));
      expect(trailCsv([at(27.812, 76.435)]), contains('elsewhere'));
    });

    test('app usage reports seconds and bytes per app', () {
      final r = usageReport(deviceId: 'Pixel 8a', apps: [
        const AppUse('com.instagram.android', name: 'Instagram', seconds: 3600, rxBytes: 900000000),
      ], day: DateTime(2026, 12, 20));
      expect(r['day'], '2026-12-20');
      expect((r['apps'] as List).first['name'], 'Instagram');
      expect((r['apps'] as List).first['seconds'], 3600);
    });
  });

  group('nothing is lost while the phone has no signal', () {
    test('the outbox keeps what could not be sent', () {
      final box = Outbox(max: 3);
      for (var i = 0; i < 5; i++) {
        box.add(Pending('activity-p$i.csv', 'x'));
      }
      expect(box.items.length, 3);
      expect(box.items.first.name, 'activity-p2.csv', reason: 'oldest is dropped, newest kept');
    });

    test('only the newest registration is kept, every trail is kept', () {
      final box = Outbox();
      box.addLatest(Pending('pc-phone.json', 'one'));
      box.addLatest(Pending('pc-phone.json', 'two'));
      box.add(Pending('activity-phone.csv', 'a'));
      box.add(Pending('activity-phone.csv', 'b'));
      expect(box.items.where((p) => p.name == 'pc-phone.json').length, 1);
      expect(box.items.firstWhere((p) => p.name == 'pc-phone.json').body, 'two');
      expect(box.items.where((p) => p.name == 'activity-phone.csv').length, 2);
    });

    test('it survives being written to disk and read back', () {
      final box = Outbox()..add(Pending('pc-phone.json', '{"pc":"phone"}'));
      final other = Outbox()..decode(box.encode());
      expect(other.items.single.name, 'pc-phone.json');
      expect(other.items.single.body, '{"pc":"phone"}');
    });

    test('a corrupted outbox file is dropped, not crashed on', () {
      final box = Outbox()..decode('not json at all');
      expect(box.items, isEmpty);
    });
  });
}
