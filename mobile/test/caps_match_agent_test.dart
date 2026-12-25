// Rakesh, 25 Dec 09:40: quality-pass drift guard - admin side. Every button in phones_screen
// that declares a capability must match a cap the phone agent actually advertises.

import 'dart:io';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final phonesFile = File('lib/screens/phones_screen.dart');
  final agentFile = File('../phone-agent/lib/core/agent.dart');

  test('admin capability: ... references caps the phone agent advertises', () {
    if (!phonesFile.existsSync() || !agentFile.existsSync()) return; // sibling repo missing - skip
    final phones = phonesFile.readAsStringSync();
    final agent = agentFile.readAsStringSync();
    final m = RegExp(r"const myCaps = \[([^\]]+)\]", multiLine: true).firstMatch(agent);
    if (m == null) return; // older agent, nothing to check
    final advertised = RegExp(r"'([a-z_]+)'")
        .allMatches(m.group(1)!).map((x) => x.group(1)!).toSet();
    final admin = RegExp(r"capability:\s*'([a-z_]+)'")
        .allMatches(phones).map((x) => x.group(1)!).toSet();
    final orphan = admin.difference(advertised);
    expect(orphan, isEmpty,
        reason: 'admin gates buttons on caps the phone agent does not advertise: $orphan');
  });

  test('needsAgent versions are not higher than the current phone agent', () {
    if (!phonesFile.existsSync() || !agentFile.existsSync()) return;
    final phones = phonesFile.readAsStringSync();
    final agent = agentFile.readAsStringSync();
    final c = RegExp(r"const agentVersion = '([0-9.]+)'").firstMatch(agent);
    if (c == null) return;
    final cur = c.group(1)!.split('.').map(int.parse).toList();
    for (final m in RegExp(r"needsAgent:\s*'([0-9.]+)'").allMatches(phones)) {
      final p = m.group(1)!.split('.').map(int.parse).toList();
      final tooNew = p[0] > cur[0] ||
          (p[0] == cur[0] && p[1] > cur[1]) ||
          (p[0] == cur[0] && p[1] == cur[1] && p[2] > cur[2]);
      expect(tooNew, isFalse,
          reason: 'admin says a button needs ${m.group(1)} but agent is ${c.group(1)}');
    }
  });
}
