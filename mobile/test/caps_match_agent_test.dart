// Rakesh, 25 Dec 09:40: quality-pass drift guard - admin side. Every button in phones_screen
// that declares a capability must match a cap the phone agent actually advertises. If the two
// drift apart, the admin would grey out a button the agent CAN handle, or offer a button it
// CAN'T - the exact 'buttons listed but do nothing' bug we spent today killing. CI blocks it.

import 'dart:io';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final phonesSrc = File('lib/screens/phones_screen.dart').readAsStringSync();
  // The agent source sits in the sibling phone-agent/ dir in the monorepo. If a CI runs the
  // mobile tests without the sibling checked out, skip the cross-ref rather than hard-failing.
  final agentFile = File('../phone-agent/lib/core/agent.dart');
  if (!agentFile.existsSync()) {
    test('caps-match cross-check skipped: phone-agent/ not in this checkout', () {});
    return;
  }
  final agentSrc = agentFile.readAsStringSync();

  // Parse the phone agent's cap list.
  final capsMatch =
      RegExp(r"const myCaps = \[([^\]]+)\]", multiLine: true).firstMatch(agentSrc);
  expect(capsMatch, isNotNull, reason: 'phone agent must declare const myCaps');
  final agentCaps = RegExp(r"'([a-z_]+)'")
      .allMatches(capsMatch!.group(1)!)
      .map((m) => m.group(1)!)
      .toSet();

  // Parse every capability: 'X' in phones_screen.dart (_actionChip and anywhere else).
  final adminCaps = RegExp(r"capability:\s*'([a-z_]+)'")
      .allMatches(phonesSrc)
      .map((m) => m.group(1)!)
      .toSet();

  test('every admin capability: ... references a cap the agent advertises', () {
    final orphan = adminCaps.difference(agentCaps);
    expect(orphan, isEmpty,
        reason: 'admin UI gates buttons on caps the phone agent does not advertise: $orphan');
  });

  test('needsAgent versions are plausible (not higher than current agent)', () {
    final currentMatch =
        RegExp(r"const agentVersion = '([0-9.]+)'").firstMatch(agentSrc);
    expect(currentMatch, isNotNull);
    final current = currentMatch!.group(1)!.split('.').map(int.parse).toList();
    final needs = RegExp(r"needsAgent:\s*'([0-9.]+)'").allMatches(phonesSrc);
    for (final m in needs) {
      final parts = m.group(1)!.split('.').map(int.parse).toList();
      // major.minor.patch comparison - needs must be <= current
      final gtCurrent = parts[0] > current[0] ||
          (parts[0] == current[0] && parts[1] > current[1]) ||
          (parts[0] == current[0] && parts[1] == current[1] && parts[2] > current[2]);
      expect(gtCurrent, isFalse,
          reason: 'admin says a button needs ${m.group(1)} but agent is only ${currentMatch.group(1)}');
    }
  });
}
