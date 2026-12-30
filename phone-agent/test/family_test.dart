import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';

import 'package:nd_agent/core/family.dart';

class _FakeHttp implements HttpPoster {
  final List<_Call> calls = [];
  HttpResult response = const HttpResult(200, '{"ok":true}');
  @override
  Future<HttpResult> post(String url, Map<String, String> headers, List<int> body) async {
    calls.add(_Call(url, headers, utf8.decode(body)));
    return response;
  }
}

class _Call {
  final String url;
  final Map<String, String> headers;
  final String body;
  _Call(this.url, this.headers, this.body);
}

void main() {
  group('postInstalledApps', () {
    test('posts to /api/family-installed-apps with X-ND-Report', () async {
      final h = _FakeHttp();
      await postInstalledApps(
        http: h,
        baseUrl: 'https://nd.example.com',
        reportKey: 'KKK',
        deviceId: 'riya_pixel',
        packages: ['com.whatsapp', 'com.spotify'],
      );
      expect(h.calls, hasLength(1));
      expect(h.calls.first.url, 'https://nd.example.com/api/family-installed-apps');
      expect(h.calls.first.headers['X-ND-Report'], 'KKK');
      final b = json.decode(h.calls.first.body) as Map;
      expect(b['device_id'], 'riya_pixel');
      expect(b['apps'], ['com.spotify', 'com.whatsapp']); // sorted
    });

    test('dedups and drops empty', () async {
      final h = _FakeHttp();
      await postInstalledApps(
        http: h,
        baseUrl: 'https://x',
        reportKey: 'k',
        deviceId: 'd',
        packages: ['com.a', 'com.a', '', '  ', 'com.b'],
      );
      final b = json.decode(h.calls.first.body) as Map;
      expect(b['apps'], ['com.a', 'com.b']);
    });

    test('non-200 returns ok:false', () async {
      final h = _FakeHttp()..response = const HttpResult(401, 'nope');
      final r = await postInstalledApps(
        http: h, baseUrl: 'https://x', reportKey: 'k',
        deviceId: 'd', packages: ['com.a'],
      );
      expect(r['ok'], false);
      expect(r['status'], 401);
    });

    test('returns parsed diff body on success', () async {
      final h = _FakeHttp()..response = HttpResult(200, json.encode({'ok': true, 'new': ['com.tiktok']}));
      final r = await postInstalledApps(
        http: h, baseUrl: 'https://x', reportKey: 'k',
        deviceId: 'd', packages: ['com.a', 'com.tiktok'],
      );
      expect(r['ok'], true);
      expect(r['new'], ['com.tiktok']);
    });

    test('trailing slash in baseUrl does not double-slash', () async {
      final h = _FakeHttp();
      await postInstalledApps(
        http: h, baseUrl: 'https://x/', reportKey: 'k',
        deviceId: 'd', packages: ['com.a'],
      );
      expect(h.calls.first.url, 'https://x/api/family-installed-apps');
    });
  });

  group('postUnlockRequest', () {
    test('posts to /api/family-unlock-request with blocked + reason + minutes', () async {
      final h = _FakeHttp();
      await postUnlockRequest(
        http: h, baseUrl: 'https://nd', reportKey: 'k',
        deviceId: 'riya_pixel', blocked: 'instagram.com',
        reason: 'homework video', minutes: 20,
      );
      expect(h.calls.first.url, 'https://nd/api/family-unlock-request');
      final b = json.decode(h.calls.first.body) as Map;
      expect(b['blocked'], 'instagram.com');
      expect(b['reason'], 'homework video');
      expect(b['minutes'], 20);
    });

    test('defaults minutes to 30 when caller passes 0', () async {
      final h = _FakeHttp();
      await postUnlockRequest(
        http: h, baseUrl: 'https://x', reportKey: 'k',
        deviceId: 'd', blocked: 'a', minutes: 0,
      );
      final b = json.decode(h.calls.first.body) as Map;
      expect(b['minutes'], 30);
    });

    test('truncates very long reasons', () async {
      final h = _FakeHttp();
      await postUnlockRequest(
        http: h, baseUrl: 'https://x', reportKey: 'k',
        deviceId: 'd', blocked: 'a',
        reason: 'x' * 500,
      );
      final b = json.decode(h.calls.first.body) as Map;
      expect((b['reason'] as String).length, 200);
    });
  });

  group('postSocialAlert', () {
    test('posts the matched keywords and snippet to /api/family-social-alert', () async {
      final h = _FakeHttp();
      await postSocialAlert(
        http: h, baseUrl: 'https://nd', reportKey: 'k',
        deviceId: 'riya_pixel', app: 'WhatsApp',
        snippet: 'i want to die sometimes',
        keywords: ['want to die'],
      );
      expect(h.calls.first.url, 'https://nd/api/family-social-alert');
      final b = json.decode(h.calls.first.body) as Map;
      expect(b['app'], 'WhatsApp');
      expect(b['keywords'], ['want to die']);
    });

    test('truncates snippet and app', () async {
      final h = _FakeHttp();
      await postSocialAlert(
        http: h, baseUrl: 'https://x', reportKey: 'k',
        deviceId: 'd', app: 'A' * 60,
        snippet: 's' * 500,
        keywords: [],
      );
      final b = json.decode(h.calls.first.body) as Map;
      expect((b['app'] as String).length, 40);
      expect((b['snippet'] as String).length, 200);
    });
  });

  group('shouldReportInstalledApps', () {
    test('true when there is no last report', () {
      expect(shouldReportInstalledApps(now: DateTime.now()), true);
    });

    test('false when last report was a few hours ago', () {
      final now = DateTime(2026, 12, 31, 12);
      final last = now.subtract(const Duration(hours: 3));
      expect(shouldReportInstalledApps(now: now, lastReportAt: last), false);
    });

    test('true when last report was 23+ hours ago', () {
      final now = DateTime(2026, 12, 31, 12);
      final last = now.subtract(const Duration(hours: 23, minutes: 5));
      expect(shouldReportInstalledApps(now: now, lastReportAt: last), true);
    });
  });
}
