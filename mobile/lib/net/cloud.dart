import 'dart:convert';
import 'dart:typed_data';

import 'package:google_sign_in/google_sign_in.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

/// Cloud mode: read the phones straight from the Cloudflare backend, signed in with the owner's Google account -
/// no office PC involved (Rakesh, 20 Dec). The ID token Google gives us is sent as X-ND-User; the Worker only
/// accepts the owner email + our OAuth client. Configure the cloud URL and the Google Web client id once in the
/// app (see cloud/README.md); nothing needs a rebuild to point it at your deployment.
class Cloud {
  static const _urlKey = 'cloud_url';
  static const _cidKey = 'cloud_client_id';
  static const _onKey = 'cloud_mode';

  // Verified project config, hardcoded so a typo in the Cloud-setup fields can never
  // break Google sign-in again. The Web client id is this app's serverClientId (the
  // ID token's aud); it is the single correct value for this Google Cloud project.
  static const String _fixedWebClientId =
      '7220622647-gr6lf5s7l7p2g8n5q8te1kr2l45e499h.apps.googleusercontent.com';
  static const String _fixedUrl = 'https://ndcloud.pacheriya.com';

  static String url = _fixedUrl;
  static String webClientId = _fixedWebClientId;
  static bool enabled = false;
  static String _idToken = '';
  static String lastError = ''; // surfaced in the UI so sign-in failures are diagnosable
  static bool _gsiInit = false;

  static Future<void> load() async {
    final p = await SharedPreferences.getInstance();
    final savedUrl = (p.getString(_urlKey) ?? '').trim();
    // Ignore a blank or the old PC-tunnel URL; always force the correct web client id.
    url = (savedUrl.isEmpty || !savedUrl.contains('ndcloud.')) ? _fixedUrl : savedUrl;
    webClientId = _fixedWebClientId;
    enabled = p.getBool(_onKey) ?? false;
  }

  static Future<void> save({String? cloudUrl, String? clientId, bool? on}) async {
    final p = await SharedPreferences.getInstance();
    if (cloudUrl != null) {
      url = cloudUrl.trim();
      await p.setString(_urlKey, url);
    }
    if (clientId != null) {
      webClientId = clientId.trim();
      await p.setString(_cidKey, webClientId);
    }
    if (on != null) {
      enabled = on;
      await p.setBool(_onKey, on);
    }
  }

  static bool get configured => url.isNotEmpty && webClientId.isNotEmpty;
  static bool get signedIn => _idToken.isNotEmpty;

  /// 1.133.1 (Rakesh, 25 Dec 14:16: "account is refreshing again and again"): Google ID tokens expire
  /// ~1h after issue. Sending a stale token on every PC call made the server-side tokeninfo lookup
  /// fail and triggered a visible re-auth cycle. Decode the token's own 'exp' claim and only report
  /// signedIn when it's still in the future with a 60s cushion. The JWT is three base64url segments
  /// separated by '.' - we only need the middle payload, not signature verification (the PC verifies
  /// with Google). On any decode error we fall back to the plain _idToken-not-empty check.
  static bool get tokenFresh {
    if (_idToken.isEmpty) return false;
    try {
      final parts = _idToken.split('.');
      if (parts.length < 2) return false;
      String p = parts[1];
      p = p.replaceAll('-', '+').replaceAll('_', '/');
      switch (p.length % 4) { case 2: p += '=='; break; case 3: p += '='; break; case 1: return false; }
      final payload = jsonDecode(utf8.decode(base64.decode(p))) as Map<String, dynamic>;
      final exp = (payload['exp'] as num?)?.toInt() ?? 0;
      final nowSec = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      return exp > nowSec + 60;
    } catch (_) {
      return true; // can't decode: assume fresh; _get's 401 retry will catch stale
    }
  }

  // google_sign_in 7.x (Credential Manager) - initialize once per process with the Web client id.
  static Future<void> _ensureInit() async {
    if (_gsiInit) return;
    await GoogleSignIn.instance.initialize(serverClientId: _fixedWebClientId);
    _gsiInit = true;
  }

  /// Interactive Google sign-in (Credential Manager sheet). Returns the signed-in email, or null.
  static Future<String?> signInInteractive() async {
    lastError = '';
    try {
      await _ensureInit();
      if (!GoogleSignIn.instance.supportsAuthenticate()) {
        lastError = 'This device does not support Google sign-in.';
        return null;
      }
      final acct = await GoogleSignIn.instance.authenticate(scopeHint: const ['email']);
      final idt = acct.authentication.idToken ?? '';
      if (idt.isEmpty) {
        lastError = 'Signed in as ${acct.email} but Google returned no ID token - check the Web client id / consent screen.';
        return null;
      }
      _idToken = idt;
      return acct.email;
    } on GoogleSignInException catch (e) {
      lastError = 'GoogleSignInException ${e.code.name}: ${e.description ?? ''}';
      return null;
    } catch (e) {
      lastError = e.toString();
      return null;
    }
  }

  /// Quiet refresh of the token (it expires ~1h). Called before/after a 403. Returns true if we have a token.
  static Future<bool> refresh() async {
    try {
      await _ensureInit();
      final fut = GoogleSignIn.instance.attemptLightweightAuthentication();
      final acct = fut == null ? null : await fut;
      final idt = acct?.authentication.idToken ?? '';
      if (idt.isNotEmpty) _idToken = idt;
      return _idToken.isNotEmpty;
    } catch (_) {
      return _idToken.isNotEmpty;
    }
  }

  static Future<void> signOut() async {
    _idToken = '';
    try {
      await _ensureInit();
      await GoogleSignIn.instance.signOut();
    } catch (_) {}
  }

  static Map<String, String> get _h => {'X-ND-User': _idToken};
  /// Public accessor for the chat screen and any other caller that needs to build an authed request itself.
  static Map<String, String> authHeaders() => {'X-ND-User': _idToken};

  static Uri _u(String path) => Uri.parse('${url.replaceAll(RegExp(r'/+$'), '')}$path');

  /// GET with one silent re-auth on 401/403 (token expired).
  static Future<http.Response?> _get(String path) async {
    try {
      var r = await http.get(_u(path), headers: _h).timeout(const Duration(seconds: 20));
      if (r.statusCode == 401 || r.statusCode == 403) {
        if (await refresh()) r = await http.get(_u(path), headers: _h).timeout(const Duration(seconds: 20));
      }
      return r;
    } catch (_) {
      return null;
    }
  }

  static Future<http.Response?> _post(String path, Map<String, dynamic> body) async {
    try {
      final h = {..._h, 'Content-Type': 'application/json'};
      var r = await http.post(_u(path), headers: h, body: jsonEncode(body)).timeout(const Duration(seconds: 20));
      if (r.statusCode == 401 || r.statusCode == 403) {
        if (await refresh()) {
          r = await http.post(_u(path), headers: h, body: jsonEncode(body)).timeout(const Duration(seconds: 20));
        }
      }
      return r;
    } catch (_) {
      return null;
    }
  }

  static Future<Map<String, dynamic>> state() async {
    final r = await _get('/api/state');
    if (r == null || r.statusCode != 200) return {'pro': false, 'phones': []};
    try {
      return Map<String, dynamic>.from(jsonDecode(r.body) as Map);
    } catch (_) {
      return {'pro': false, 'phones': []};
    }
  }

  static Future<List<Map<String, dynamic>>> shotList(String dev) async {
    final r = await _get('/api/phone-shot?list=1&dev=${Uri.encodeQueryComponent(dev)}');
    if (r == null || r.statusCode != 200) return const [];
    try {
      final j = jsonDecode(r.body);
      final list = (j is Map ? j['shots'] : j) as List?;
      return list == null ? const [] : [for (final s in list) Map<String, dynamic>.from(s as Map)];
    } catch (_) {
      return const [];
    }
  }

  static Future<List<int>?> shotBytes(String dev, {String? name}) async {
    final q = name == null ? '' : '&name=${Uri.encodeQueryComponent(name)}';
    final r = await _get('/api/phone-shot?dev=${Uri.encodeQueryComponent(dev)}$q');
    if (r == null || r.statusCode != 200 || r.bodyBytes.isEmpty) return null;
    return r.bodyBytes;
  }

  static Future<bool> setPolicy(String dev, Map<String, dynamic> policy) async {
    final r = await _post('/api/phone-policy', {'dev': dev, 'policy': policy});
    return r != null && r.statusCode == 200;
  }

  static Future<bool> sendCmd(String dev, String cmd, {String arg = ''}) async {
    final r = await _post('/api/phone-cmd', {'dev': dev, 'cmd': cmd, 'arg': arg});
    return r != null && r.statusCode == 200;
  }

  /// Like sendCmd but returns the server's JSON body - lets the admin see "deduped_pending" /
  /// "deduped_done" responses from the 60-second dedupe gate and show the real outcome.
  static Future<Map<String, dynamic>?> sendCmdDetailed(String dev, String cmd, {String arg = ''}) async {
    final r = await _post('/api/phone-cmd', {'dev': dev, 'cmd': cmd, 'arg': arg});
    if (r == null) return null;
    try { return Map<String, dynamic>.from(jsonDecode(r.body) as Map); } catch (_) { return {}; }
  }
}
