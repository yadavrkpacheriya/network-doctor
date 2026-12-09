// In-app notifications for Network Doctor - no second app, no Firebase (Rakesh, 9 Dec: ntfy app wouldn't
// install; wants it to work inside the app, reliably).
//
// How it works:
//  - The PC already publishes serious alerts to a secret ntfy.sh topic (desktop/nd_push.py). This file makes
//    Network Doctor ITSELF receive them and show a phone notification, so you don't need the ntfy app.
//  - While the app is open: a streaming connection to ntfy (/json) delivers alerts instantly.
//  - While the app is closed: a WorkManager background task (~every 15 min, Android's floor) polls the same
//    topic for anything new since last seen and shows it. Not instant when fully closed, but reliable for the
//    things that matter (internet/router down, a breach) without Firebase or a second app.
//
// Honest limit: Android throttles background work to save battery, so a closed-app alert can be delayed up to
// ~15-30 min. Instant delivery with the app fully closed needs Firebase (FCM) or a persistent foreground
// service; this path trades a little immediacy for zero setup and no extra app.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:workmanager/workmanager.dart';

const _ntfyBase = 'https://ntfy.sh';
const _topicKey = 'push_topic';
const _sinceKey = 'push_since';          // unix seconds of the last alert we've shown (dedup across polls)
const _bgTask = 'nd-alert-poll';

final FlutterLocalNotificationsPlugin _plugin = FlutterLocalNotificationsPlugin();
bool _inited = false;

Future<void> _ensureInited() async {
  if (_inited) return;
  const android = AndroidInitializationSettings('@mipmap/ic_launcher');
  const ios = DarwinInitializationSettings();
  await _plugin.initialize(settings: const InitializationSettings(android: android, iOS: ios));
  _inited = true;
}

Future<void> _show(String title, String body) async {
  await _ensureInited();
  const details = NotificationDetails(
    android: AndroidNotificationDetails('nd_alerts', 'Network Doctor alerts',
        channelDescription: 'Serious network alerts (breach, internet/router down)',
        importance: Importance.high, priority: Priority.high),
    iOS: DarwinNotificationDetails(),
  );
  await _plugin.show(
      id: DateTime.now().millisecondsSinceEpoch ~/ 1000 & 0x7fffffff,
      title: title,
      body: body,
      notificationDetails: details);
}

/// Pull any alerts newer than [since] from the ntfy topic (poll mode). Returns the newest timestamp seen.
/// Pure-ish: used by both the foreground stream fallback and the background task.
Future<int> _pollOnce(String topic, int since) async {
  if (topic.isEmpty) return since;
  final uri = Uri.parse('$_ntfyBase/$topic/json?poll=1${since > 0 ? '&since=$since' : '&since=5m'}');
  var newest = since;
  try {
    final r = await http.get(uri).timeout(const Duration(seconds: 12));
    if (r.statusCode != 200) return since;
    for (final line in const LineSplitter().convert(r.body)) {
      if (line.trim().isEmpty) continue;
      try {
        final m = jsonDecode(line) as Map<String, dynamic>;
        if (m['event'] != 'message') continue;          // ntfy sends 'open'/'keepalive' too
        final ts = (m['time'] ?? 0) as int;
        if (ts <= since) continue;
        final title = (m['title'] ?? 'Network Doctor alert').toString();
        final body = (m['message'] ?? '').toString();
        await _show(title, body);
        if (ts > newest) newest = ts;
      } catch (_) {}
    }
  } catch (_) {}
  return newest;
}

class NotifyService {
  static StreamSubscription? _sub;
  static http.Client? _client;

  /// Called once at startup and whenever the topic changes. Registers the background poller and, if the app is
  /// open, starts the live stream. Safe to call repeatedly.
  static Future<void> start(String topic) async {
    await _ensureInited();
    final p = await SharedPreferences.getInstance();
    if (topic.isNotEmpty) await p.setString(_topicKey, topic);
    // ask for the Android 13+ notification permission (no-op below 13)
    try {
      await _plugin
          .resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()
          ?.requestNotificationsPermission();
    } catch (_) {}
    await _registerBackground();
    await _startStream(topic.isNotEmpty ? topic : (p.getString(_topicKey) ?? ''));
  }

  static Future<void> _registerBackground() async {
    try {
      await Workmanager().registerPeriodicTask(_bgTask, _bgTask,
          frequency: const Duration(minutes: 15),
          constraints: Constraints(networkType: NetworkType.connected),
          existingWorkPolicy: ExistingPeriodicWorkPolicy.keep);
    } catch (_) {}
  }

  /// Live stream while the app is open: ntfy keeps the /json connection open and pushes each message as a line.
  static Future<void> _startStream(String topic) async {
    await stopStream();
    if (topic.isEmpty) return;
    final p = await SharedPreferences.getInstance();
    try {
      _client = http.Client();
      final req = http.Request('GET', Uri.parse('$_ntfyBase/$topic/json'));
      final resp = await _client!.send(req);
      _sub = resp.stream.transform(utf8.decoder).transform(const LineSplitter()).listen((line) async {
        if (line.trim().isEmpty) return;
        try {
          final m = jsonDecode(line) as Map<String, dynamic>;
          if (m['event'] != 'message') return;
          final ts = (m['time'] ?? 0) as int;
          final title = (m['title'] ?? 'Network Doctor alert').toString();
          final body = (m['message'] ?? '').toString();
          await _show(title, body);
          final since = p.getInt(_sinceKey) ?? 0;
          if (ts > since) await p.setInt(_sinceKey, ts);
        } catch (_) {}
      }, onError: (_) {}, cancelOnError: false);
    } catch (_) {}
  }

  static Future<void> stopStream() async {
    try {
      await _sub?.cancel();
    } catch (_) {}
    _sub = null;
    try {
      _client?.close();
    } catch (_) {}
    _client = null;
  }

  /// Fire a local test notification immediately, so the user can confirm notifications are allowed on this phone
  /// WITHOUT depending on the PC or the network (Rakesh: the old test went PC->ntfy->phone and never arrived).
  static Future<void> testLocal() async {
    await _ensureInited();
    try {
      await _plugin
          .resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()
          ?.requestNotificationsPermission();
    } catch (_) {}
    await _show('Network Doctor', 'Test notification - alerts will appear like this.');
  }
}

/// WorkManager entry point - runs in a separate isolate when the app is closed. Must be a top-level function.
@pragma('vm:entry-point')
void notifyCallbackDispatcher() {
  Workmanager().executeTask((task, _) async {
    if (task != _bgTask) return true;
    try {
      final p = await SharedPreferences.getInstance();
      final topic = p.getString(_topicKey) ?? '';
      if (topic.isEmpty) return true;
      final since = p.getInt(_sinceKey) ?? 0;
      final newest = await _pollOnce(topic, since);
      if (newest > since) await p.setInt(_sinceKey, newest);
    } catch (_) {}
    return true;
  });
}
