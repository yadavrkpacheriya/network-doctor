// Rakesh, 25 Dec 09:40: quality-pass guard. CI will FAIL the build if the phone agent's
// advertised caps list drifts from the actual cmd handlers in pollCommands(), or if the admin
// expects a cap the agent does not advertise. One source of truth = no more 'button listed but
// does nothing' bugs sneaking back in.

import 'dart:io';
import 'package:flutter_test/flutter_test.dart';

Set<String> _advertised(String agentSrc) {
  final m = RegExp(r"const myCaps = \[([^\]]+)\]", multiLine: true).firstMatch(agentSrc);
  if (m == null) return <String>{};
  return RegExp(r"'([a-z_]+)'").allMatches(m.group(1)!).map((x) => x.group(1)!).toSet();
}

Set<String> _handled(String agentSrc) {
  final start = agentSrc.indexOf('Future<void> pollCommands');
  if (start < 0) return <String>{};
  final end = agentSrc.indexOf('\n  }', start);
  final body = agentSrc.substring(start, end > 0 ? end : agentSrc.length);
  final all = RegExp(r"case '([a-z_]+)':").allMatches(body).map((x) => x.group(1)!).toSet();
  // Known aliases / monitor-only cmds share arms with others and are NOT advertised:
  all..remove('siren')..remove('safedns_on')..remove('safedns_off');
  return all;
}

void main() {
  final agentSrc = File('lib/core/agent.dart').readAsStringSync();

  test('agent.dart declares const myCaps', () {
    expect(RegExp(r"const myCaps = \[").hasMatch(agentSrc), isTrue,
        reason: "agent.dart must declare 'const myCaps = [...]' for the capability handshake");
  });

  test('pollCommands() exists in agent.dart', () {
    expect(agentSrc.contains('Future<void> pollCommands'), isTrue);
  });

  test('every advertised cap has a handler in pollCommands', () {
    final missing = _advertised(agentSrc).difference(_handled(agentSrc));
    expect(missing, isEmpty,
        reason: 'myCaps advertises commands the agent does not actually handle: $missing');
  });

  test('every handled cmd is advertised in caps (or explicitly excluded in this test)', () {
    final notAdv = _handled(agentSrc).difference(_advertised(agentSrc));
    expect(notAdv, isEmpty,
        reason: 'agent handles commands not in myCaps - admin cannot know they exist: $notAdv');
  });

  test('caps are reported in deviceReport', () {
    expect(agentSrc, contains('caps: myCaps'),
        reason: 'myCaps must be passed to deviceReport() so admin sees it');
  });
}
