import 'package:flutter_test/flutter_test.dart';
import 'package:nd_agent/core/parental.dart';

void main() {
  group('bedtime window', () {
    test('a window that wraps past midnight', () {
      expect(inBedtime(22, 21, 6), isTrue);
      expect(inBedtime(2, 21, 6), isTrue);
      expect(inBedtime(12, 21, 6), isFalse);
      expect(inBedtime(6, 21, 6), isFalse); // end is exclusive
    });
    test('a normal daytime window and "off"', () {
      expect(inBedtime(10, 9, 17), isTrue);
      expect(inBedtime(18, 9, 17), isFalse);
      expect(inBedtime(10, -1, -1), isFalse);
    });
  });

  group('what gets blocked, in order', () {
    const base = Policy(enabled: true, safeContent: true);

    test('nothing is blocked when controls are off', () {
      const off = Policy(enabled: false, blocked: {'com.whatsapp'});
      expect(decide(off, 'com.whatsapp', hour: 23).blocked, isFalse);
    });

    test('the agent and system UI are never blocked (so the phone is never bricked)', () {
      const p = Policy(enabled: true, bedtimeStartHour: 0, bedtimeEndHour: 23, dailyLimitMin: 1);
      expect(decide(p, 'com.pacheriya.nd_agent', hour: 12, totalTodaySec: 99999).blocked, isFalse);
      expect(decide(p, 'com.android.systemui', hour: 2).blocked, isFalse);
    });

    test('an adult app is blocked when safe content is on, allowed when off', () {
      expect(decide(base, 'com.tinder', hour: 12).blocked, isTrue);
      expect(decide(base, 'com.tinder', hour: 12).reason, contains('adult'));
      const nosafe = Policy(enabled: true, safeContent: false);
      expect(decide(nosafe, 'com.tinder', hour: 12).blocked, isFalse);
    });

    test('a hard-blocked app is always blocked', () {
      const p = Policy(enabled: true, blocked: {'com.supercell.clashofclans'});
      expect(decide(p, 'com.supercell.clashofclans', hour: 12).blocked, isTrue);
    });

    test('bedtime blocks normal apps but the dialer can be kept on for safety', () {
      const p = Policy(
          enabled: true,
          bedtimeStartHour: 21,
          bedtimeEndHour: 6,
          allowDuringBedtime: {'com.google.android.dialer'});
      expect(decide(p, 'com.whatsapp', hour: 23).blocked, isTrue);
      expect(decide(p, 'com.whatsapp', hour: 23).reason, contains('bedtime'));
      expect(decide(p, 'com.google.android.dialer', hour: 23).blocked, isFalse);
    });

    test('the overall daily limit blocks once used up', () {
      const p = Policy(enabled: true, dailyLimitMin: 120);
      expect(decide(p, 'com.whatsapp', hour: 12, totalTodaySec: 60 * 60).blocked, isFalse);
      expect(decide(p, 'com.whatsapp', hour: 12, totalTodaySec: 120 * 60).blocked, isTrue);
      expect(decide(p, 'com.whatsapp', hour: 12, totalTodaySec: 130 * 60).reason, contains('screen time'));
    });

    test('a per-app limit blocks just that app', () {
      const p = Policy(enabled: true, perAppLimitMin: {'com.google.android.youtube': 30});
      expect(decide(p, 'com.google.android.youtube', hour: 12, usedTodaySec: 20 * 60).blocked, isFalse);
      expect(decide(p, 'com.google.android.youtube', hour: 12, usedTodaySec: 35 * 60).blocked, isTrue);
      // a different app is unaffected
      expect(decide(p, 'com.whatsapp', hour: 12, usedTodaySec: 999 * 60).blocked, isFalse);
    });

    test('an always-allowed app still loses to the hard blocklist', () {
      const p = Policy(enabled: true, bedtimeStartHour: 21, bedtimeEndHour: 6,
          allowDuringBedtime: {'com.x'}, blocked: {'com.x'});
      expect(decide(p, 'com.x', hour: 23).blocked, isTrue);
    });
  });

  test('minutes left on the daily limit', () {
    const p = Policy(enabled: true, dailyLimitMin: 120);
    expect(minutesLeft(p, 30 * 60), 90);
    expect(minutesLeft(p, 200 * 60), 0);
    expect(minutesLeft(const Policy(enabled: true), 0), isNull);
  });

  test('a policy survives json round-trip', () {
    const p = Policy(
        enabled: true,
        dailyLimitMin: 90,
        bedtimeStartHour: 21,
        bedtimeEndHour: 6,
        perAppLimitMin: {'com.google.android.youtube': 30},
        blocked: {'com.tinder'},
        allowDuringBedtime: {'com.google.android.dialer'},
        safeContent: true,
        screenshots: true,
        shotEveryMin: 20,
        lockUninstall: true);
    final q = Policy.fromJson(p.toJson());
    expect(q.dailyLimitMin, 90);
    expect(q.bedtimeStartHour, 21);
    expect(q.perAppLimitMin['com.google.android.youtube'], 30);
    expect(q.blocked.contains('com.tinder'), isTrue);
    expect(q.allowDuringBedtime.contains('com.google.android.dialer'), isTrue);
    expect(q.safeContent, isTrue);
    expect(q.screenshots, isTrue);
    expect(q.shotEveryMin, 20);
    expect(q.lockUninstall, isTrue);
    expect(decide(q, 'com.tinder', hour: 12).blocked, isTrue);
  });
}
