import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:network_doctor/main.dart' as app;

/// Opens every screen of the phone app (demo office PC) and takes a screenshot of each.
/// Run: flutter drive --driver=test_driver/integration_test.dart --target=integration_test/screens_test.dart
///      --dart-define=ND_DEMO=true
void main() {
  final binding = IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('every screen opens', (tester) async {
    // The app installs its own FlutterError.onError (crash counting). Inside a test that hook swallows a failure,
    // so the run never ends and CI waits for hours (11 Dec). Put the test's own handler back once the app is up.
    final testOnError = FlutterError.onError;
    app.main();
    // main() awaits a few platform calls before runApp, so wait (up to 30 s) for the first screen to exist instead
    // of assuming 3 s were enough - the first tap found nothing on the CI emulator (11 Dec).
    for (var i = 0; i < 60 && find.byType(NavigationBar).evaluate().isEmpty; i++) {
      await tester.pump(const Duration(milliseconds: 500));
    }
    await tester.pumpAndSettle(const Duration(seconds: 3));
    FlutterError.onError = testOnError; // main() has installed its hook by now (it does so before runApp)
    await binding.convertFlutterSurfaceToImage();
    var n = 0;
    Future<void> shot(String name) async {
      await tester.pumpAndSettle(const Duration(milliseconds: 600));
      n++;
      await binding.takeScreenshot('${n.toString().padLeft(2, '0')}-$name');
    }

    await shot('this-network');
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Tools')));
    await shot('tools');
    await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('Office PC')));
    await tester.pumpAndSettle(const Duration(seconds: 2));
    const sections = ['Home', 'Alerts', 'Devices', 'Internet & Usage', 'Security', 'Fix & Commands'];
    for (final sec in sections) {
      final tab = find.descendant(of: find.byType(TabBar), matching: find.textContaining(sec));
      await tester.ensureVisible(tab.first);
      await tester.pumpAndSettle();
      await tester.tap(tab.first);
      await tester.pumpAndSettle(const Duration(seconds: 1));
      final chips = find.byType(ChoiceChip);
      final count = chips.evaluate().length;
      if (count == 0) {
        await shot(sec.replaceAll(' ', '-').replaceAll('&', 'and'));
        continue;
      }
      // Some views show a different set of chips, so count again on every step instead of trusting the first count
      // (an index past the end used to throw, and with the app's error hook that hung the whole run).
      for (var i = 0; i < count; i++) {
        final now = find.byType(ChoiceChip);
        if (i >= now.evaluate().length) break;
        final chipLabel = (now.at(i).evaluate().first.widget as ChoiceChip).label;
        final label = (chipLabel is Text ? chipLabel.data : null) ?? '$i';
        await tester.ensureVisible(now.at(i));
        await tester.pumpAndSettle();
        await tester.tap(now.at(i));
        await shot('${sec.replaceAll(' ', '-').replaceAll('&', 'and')}-${label.replaceAll(RegExp(r'[^A-Za-z0-9]+'), '-')}');
      }
    }
    // an alert's Troubleshoot page, then About (extra screens: a miss here must not hide the results above)
    try {
      final alertsTab = find.descendant(of: find.byType(TabBar), matching: find.textContaining('Alerts')).first;
      await tester.ensureVisible(alertsTab);
      await tester.pumpAndSettle();
      await tester.tap(alertsTab);
      await tester.pumpAndSettle(const Duration(seconds: 1));
      await tester.tap(find.byType(ChoiceChip).first);
      await tester.pumpAndSettle();
      final first = find.byIcon(Icons.chevron_right);
      if (first.evaluate().isNotEmpty) {
        await tester.tap(first.first);
        await shot('troubleshoot');
        Navigator.of(tester.element(find.text('Troubleshoot'))).pop();
        await tester.pumpAndSettle();
      }
      await tester.tap(find.descendant(of: find.byType(NavigationBar), matching: find.text('About')));
      await shot('about');
    } catch (e) {
      debugPrint('extra screens skipped: $e');
    }
  });
}
