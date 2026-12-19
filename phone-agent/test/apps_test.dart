import 'package:flutter_test/flutter_test.dart';
import 'package:nd_agent/core/apps.dart';
import 'package:nd_agent/core/report.dart';

void main() {
  group('the app list Rakesh asked for', () {
    test('the chat/social apps he named are known and flagged', () {
      for (final p in ['com.whatsapp', 'com.instagram.android', 'com.facebook.katana']) {
        expect(identify(p).watched, isTrue, reason: p);
      }
      expect(identify('com.whatsapp').name, 'WhatsApp');
      expect(identify('com.whatsapp').category, AppCategory.chat);
      expect(identify('com.instagram.android').category, AppCategory.social);
      expect(identify('com.google.android.youtube').category, AppCategory.video);
    });

    test('work and system apps are not flagged as time-wasting', () {
      expect(identify('com.google.android.gm').watched, isFalse);
      expect(identify('com.android.settings').category, AppCategory.system);
      expect(identify('com.pacheriya.nd_agent').category, AppCategory.system);
    });

    test('an unknown app is still listed with a sensible name', () {
      final a = identify('com.coolgames.puzzle');
      expect(a.category, AppCategory.game); // "game" hint
      final b = identify('com.acme.coolApp');
      expect(b.name, 'Cool App');
      expect(b.category, AppCategory.other);
    });

    test('a reported label beats the guessed one', () {
      expect(identify('com.acme.x', reportedName: 'Acme CRM').name, 'Acme CRM');
    });

    test('human-readable time and data', () {
      expect(humanTime(7500), '2h 05m');
      expect(humanTime(45 * 60), '45m');
      expect(humanTime(30), '30s');
      expect(humanBytes(1500000000), '1.4 GB');
      expect(humanBytes(900), '900 B');
    });
  });

  group('calls and SMS are metadata only', () {
    final day = DateTime(2026, 12, 20);
    test('the report tallies but never carries a body or audio', () {
      final r = callsReport(
        deviceId: 'RnD Phone 1',
        calls: [
          CallRecord('9876500000', 'in', DateTime(2026, 12, 20, 10), seconds: 120),
          CallRecord('9876511111', 'out', DateTime(2026, 12, 20, 11), seconds: 60),
          CallRecord('9876522222', 'missed', DateTime(2026, 12, 20, 12)),
        ],
        sms: [
          SmsRecord('9876533333', 'in', DateTime(2026, 12, 20, 9)),
          SmsRecord('9876544444', 'out', DateTime(2026, 12, 20, 13)),
        ],
        day: day,
      );
      expect(r['content'], 'metadata-only');
      expect(r['summary']['calls_in'], 1);
      expect(r['summary']['calls_out'], 1);
      expect(r['summary']['calls_missed'], 1);
      expect(r['summary']['call_seconds'], 180);
      expect(r['summary']['sms_in'], 1);
      expect(r['summary']['sms_out'], 1);
      // not a single field anywhere holds message text or a recording path
      final flat = r.toString().toLowerCase();
      for (final banned in ['body', 'text', 'message_body', 'recording', 'audio', '.mp3', '.amr', '.wav']) {
        expect(flat.contains(banned), isFalse, reason: 'must never carry $banned');
      }
      expect((r['calls'] as List).first.containsKey('number'), isTrue);
      expect((r['calls'] as List).first.containsKey('body'), isFalse);
    });

    test('the report name is one the app accepts', () {
      final name = reportFileName('conn', 'RnD Phone 1'); // conn- is in nd_agentdrop's allow-list
      expect(RegExp(r'^conn-[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}\.json$').hasMatch(name), isTrue);
    });
  });
}
