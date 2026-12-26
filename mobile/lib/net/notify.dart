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

import 'package:flutter/services.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:workmanager/workmanager.dart';

// 1.136.0: method channel to the native foreground service that keeps the ntfy stream alive even
// when the app is backgrounded or killed. Eliminates the 15-30 min Workmanager delay Rakesh saw
// on 26 Dec ("notifications are more than 30 minutes late from pc alerts").
const _nativeStream = MethodChannel('network_doctor/notify_stream');

const _ntfyBase = 'https://ntfy.sh';
const _topicKey = 'push_topic';
const _sinceKey = 'push_since';          // unix seconds of the last alert we've shown (dedup across polls)
const _bgTask = 'nd-alert-poll';
const _seenKey = 'push_seen_ids';        // ntfy message ids already shown (stream and background poll share it)

final FlutterLocalNotificationsPlugin _plugin = FlutterLocalNotificationsPlugin();
bool _inited = false;

const _historyKey = 'nd_notif_history';   // stored list of past notifications (newest first), JSON strings
const _pendingTapKey = 'nd_notif_tapped'; // set when a notification is tapped, read by the UI to open Alerts

/// A tapped notification sets this so the app can jump straight to the alert when it opens (Rakesh, 10 Dec).
@pragma('vm:entry-point')
void _onTap(NotificationResponse resp) {
  // runs in the UI isolate when the app is open; for a cold start we also read launchNotificationResponse.
  final payload = resp.payload ?? '';
  SharedPreferences.getInstance().then((p) => p.setString(_pendingTapKey, payload));
  NotifyService.onTap?.call(payload);
}

@pragma('vm:entry-point')
void _onTapBg(NotificationResponse resp) {
  // background isolate (app closed): just record it so the UI opens the alert on next launch.
  SharedPreferences.getInstance().then((p) => p.setString(_pendingTapKey, resp.payload ?? ''));
}

Future<void> _ensureInited() async {
  if (_inited) return;
  const android = AndroidInitializationSettings('@mipmap/ic_launcher');
  const ios = DarwinInitializationSettings();
  await _plugin.initialize(const InitializationSettings(android: android, iOS: ios),
      onDidReceiveNotificationResponse: _onTap,
      onDidReceiveBackgroundNotificationResponse: _onTapBg);
  _inited = true;
}

/// Save a shown notification to the on-phone history so the app can list past alerts (Rakesh, 10 Dec: couldn't
/// see notification history). Keeps the last 1000, newest first (9.121 / 1.132.0: 200 was one week of a busy
/// network - Rakesh's 24 Dec report alone had 176 problems, so the cap grew 5x so a month of history survives).
Future<void> _saveToHistory(String title, String body, int ts) async {
  try {
    final p = await SharedPreferences.getInstance();
    final list = p.getStringList(_historyKey) ?? <String>[];
    list.insert(0, jsonEncode({'title': title, 'body': body, 'ts': ts}));
    if (list.length > 1000) list.removeRange(1000, list.length);
    await p.setStringList(_historyKey, list);
  } catch (_) {}
}

/// True the first time an ntfy message id is seen. The live stream (app open) and the background poll (a separate
/// isolate with its own preference cache) both deliver the same message, so the shared list is re-read from disk
/// first - otherwise one alert could ring twice.
Future<bool> _firstSighting(String msgId) async {
  if (msgId.isEmpty) return true;
  try {
    final p = await SharedPreferences.getInstance();
    await p.reload();
    final seen = p.getStringList(_seenKey) ?? <String>[];
    if (seen.contains(msgId)) return false;
    seen.add(msgId);
    if (seen.length > 300) seen.removeRange(0, seen.length - 300);
    await p.setStringList(_seenKey, seen);
  } catch (_) {}
  return true;
}

var _notifSeq = 0;

Future<void> _show(String title, String body) async {
  await _ensureInited();
  final nowMs = DateTime.now().millisecondsSinceEpoch;
  // unique per notification: a seconds-only id made two alerts in the same second replace each other
  final id = ((nowMs ~/ 1000) * 16 + (_notifSeq++ % 16)) & 0x7fffffff;
  await _saveToHistory(title, body, nowMs);  // history stores millis (the UI reads it as millis)
  const details = NotificationDetails(
    android: AndroidNotificationDetails('nd_alerts', 'Network Doctor alerts',
        channelDescription: 'Serious network alerts (breach, internet/router down)',
        importance: Importance.high, priority: Priority.high),
    iOS: DarwinNotificationDetails(),
  );
  // payload = the alert text, so tapping can open the right alert (title|body).
  await _plugin.show(id, title, body, details, payload: '$title\n$body');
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
        final ts = ((m['time'] ?? 0) as num).toInt();
        if (ts < since) continue;              // same-second messages are told apart by id below
        final title = (m['title'] ?? 'Network Doctor alert').toString();
        final body = (m['message'] ?? '').toString();
        if (await _firstSighting('${m['id'] ?? ''}')) await _show(title, body);
        if (ts > newest) newest = ts;
      } catch (_) {}
    }
  } catch (_) {}
  return newest;
}

class NotifyService {
  static StreamSubscription? _sub;
  static http.Client? _client;
  static String _liveTopic = '';
  static Timer? _retry;
  static int _retryDelay = 5;

  /// The app sets this to be told (text payload) when a notification is tapped, so it can open the Alerts screen.
  static void Function(String payload)? onTap;

  /// Past notifications shown on this phone, newest first: each is {title, body, ts}. For the in-app history list.
  static Future<List<Map<String, dynamic>>> history() async {
    try {
      final p = await SharedPreferences.getInstance();
      return (p.getStringList(_historyKey) ?? <String>[])
          .map((s) {
            try {
              return jsonDecode(s) as Map<String, dynamic>;
            } catch (_) {
              return <String, dynamic>{};
            }
          })
          .where((m) => m.isNotEmpty)
          .toList();
    } catch (_) {
      return <Map<String, dynamic>>[];
    }
  }

  static Future<void> clearHistory() async {
    try {
      final p = await SharedPreferences.getInstance();
      await p.remove(_historyKey);
      await p.remove('nd_notif_read_ts');
    } catch (_) {}
  }

  /// 9.121 (Rakesh, 25 Dec 12:27: "you can use notification history more better for mobile agent"):
  /// one 'read watermark' timestamp - anything with ts <= this is read. Simpler and smaller than
  /// a per-item set (no growth, survives reinstalls if cloud-backed).
  static Future<int> readWatermark() async {
    try {
      final p = await SharedPreferences.getInstance();
      return p.getInt('nd_notif_read_ts') ?? 0;
    } catch (_) {
      return 0;
    }
  }

  static Future<void> markAllRead() async {
    try {
      final p = await SharedPreferences.getInstance();
      await p.setInt('nd_notif_read_ts', DateTime.now().millisecondsSinceEpoch);
    } catch (_) {}
  }

  /// Unread count = how many history items have a ts greater than the read watermark. For the
  /// badge on the Alerts tab and on the main nav.
  static Future<int> unreadCount() async {
    try {
      final wm = await readWatermark();
      final h = await history();
      var n = 0;
      for (final m in h) {
        final ts = (m['ts'] is num) ? (m['ts'] as num).toInt() : 0;
        if (ts > wm) n++;
      }
      return n;
    } catch (_) {
      return 0;
    }
  }

  /// If the app was opened by tapping a notification (cold start or background), return its payload once.
  static Future<String?> takePendingTap() async {
    try {
      final p = await SharedPreferences.getInstance();
      final v = p.getString(_pendingTapKey);
      if (v != null) await p.remove(_pendingTapKey);
      // also check the launch-from-notification details for a true cold start
      if (v == null) {
        final d = await _plugin.getNotificationAppLaunchDetails();
        if (d?.didNotificationLaunchApp ?? false) {
          return d?.notificationResponse?.payload ?? '';
        }
      }
      return v;
    } catch (_) {
      return null;
    }
  }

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
    final t = topic.isNotEmpty ? topic : (p.getString(_topicKey) ?? '');
    // 1.136.0: start the native foreground service for instant push even when the UI is closed.
    // The Dart live stream (below) still handles the app-open path and dedups by message id.
    if (t.isNotEmpty) {
      try { await _nativeStream.invokeMethod('start', {'topic': t}); } catch (_) {}
    }
    await _startStream(t);
  }

  /// Stop the native listen service (e.g. user signed out of notifications).
  static Future<void> stopNativeStream() async {
    try { await _nativeStream.invokeMethod('stop'); } catch (_) {}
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
  /// The connection drops whenever the phone changes network or ntfy restarts; it used to stay dead until the
  /// app was restarted, so live alerts silently stopped. Now it reconnects (5 s, doubling to 5 min) and catches
  /// up on anything missed meanwhile with one poll.
  static Future<void> _startStream(String topic) async {
    await stopStream();
    if (topic.isEmpty) return;
    _liveTopic = topic;
    await _connect(topic);
  }

  static void _scheduleReconnect(String topic) {
    if (_liveTopic != topic) return; // stopped or switched topic meanwhile
    _retry?.cancel();
    final wait = _retryDelay;
    _retryDelay = (_retryDelay * 2).clamp(5, 300);
    _retry = Timer(Duration(seconds: wait), () => _connect(topic));
  }

  static Future<void> _connect(String topic) async {
    if (_liveTopic != topic) return;
    try {
      _sub?.cancel();
    } catch (_) {}
    try {
      _client?.close();
    } catch (_) {}
    final p = await SharedPreferences.getInstance();
    try {
      // catch up on what arrived while disconnected (dedup by message id stops repeats)
      await p.reload();
      final since = p.getInt(_sinceKey) ?? 0;
      final newest = await _pollOnce(topic, since);
      if (newest > since) await p.setInt(_sinceKey, newest);
      final client = http.Client();
      _client = client;
      final resp = await client.send(http.Request('GET', Uri.parse('$_ntfyBase/$topic/json')));
      if (resp.statusCode != 200) throw http.ClientException('ntfy ${resp.statusCode}');
      _retryDelay = 5; // connected - reset the back-off
      _sub = resp.stream.transform(utf8.decoder).transform(const LineSplitter()).listen((line) async {
        if (line.trim().isEmpty) return;
        try {
          final m = jsonDecode(line) as Map<String, dynamic>;
          if (m['event'] != 'message') return;
          final ts = ((m['time'] ?? 0) as num).toInt();
          final title = (m['title'] ?? 'Network Doctor alert').toString();
          final body = (m['message'] ?? '').toString();
          if (await _firstSighting('${m['id'] ?? ''}')) await _show(title, body);
          final since = p.getInt(_sinceKey) ?? 0;
          if (ts > since) await p.setInt(_sinceKey, ts);
        } catch (_) {}
      }, onError: (_) => _scheduleReconnect(topic), onDone: () => _scheduleReconnect(topic), cancelOnError: true);
    } catch (_) {
      _scheduleReconnect(topic);
    }
  }

  static Future<void> stopStream() async {
    _liveTopic = '';
    _retry?.cancel();
    _retry = null;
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
