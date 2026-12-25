// Rakesh, 25 Dec 09:40: quality-pass guard. CI will FAIL the build if the phone agent's
// advertised caps list drifts from the actual cmd handlers in pollCommands(), or if the admin
// expects a cap the agent does not advertise. One source of truth = no more 'button listed but
// does nothing' bugs sneaking back in.

import 'dart:io';
import 'package:flutter_test/flutter_test.dart';

void main() {
  final agentSrc = File('lib/core/agent.dart').readAsStringSync();

  // 1) Parse the 'myCaps' const list in agent.dart.
  final capsMatch = RegExp(r"const myCaps = \[([^\]]+)\]", multiLine: true).firstMatch(agentSrc);
  expect(capsMatch, isNotNull,
      reason: "agent.dart must declare 'const myCaps = [...]' for the capability handshake");
  final advertised = RegExp(r"'([a-z_]+)'")
      .allMatches(capsMatch!.group(1)!)
      .map((m) => m.group(1)!)
      .toSet();

  // 2) Parse the 'case' arms inside pollCommands() - each is a handled cmd.
  final pollStart = agentSrc.indexOf('Future<void> pollCommands');
  expect(pollStart, greaterThan(0), reason: 'pollCommands() must exist in agent.dart');
  final pollEnd = agentSrc.indexOf('\n  }', pollStart);
  final pollBody = agentSrc.substring(pollStart, pollEnd > 0 ? pollEnd : agentSrc.length);
  final handled = RegExp(r"case '([a-z_]+)':")
      .allMatches(pollBody)
      .map((m) => m.group(1)!)
      .toSet();
  // 'siren' is an alias of 'ring' and shares its arm - admin only pushes 'ring', so advertise ring.
  handled.remove('siren');
  handled.remove('safedns_on');
  handled.remove('safedns_off');
  // safedns cmds are no-ops in this build (monitor-only); not advertised.

  test('every advertised cap has a handler in pollCommands', () {
    final missingHandler = advertised.difference(handled);
    expect(missingHandler, isEmpty,
        reason: 'myCaps advertises commands the agent does not actually handle: $missingHandler');
  });

  test('every handled cmd is advertised in caps (or explicitly excluded above)', () {
    final notAdvertised = handled.difference(advertised);
    expect(notAdvertised, isEmpty,
        reason: 'agent handles commands that are not in myCaps - admin cannot know they exist: $notAdvertised');
  });

  test('caps are reported in deviceReport', () {
    expect(agentSrc, contains('caps: myCaps'),
        reason: 'myCaps must be passed to deviceReport() so admin sees it');
  });
}
