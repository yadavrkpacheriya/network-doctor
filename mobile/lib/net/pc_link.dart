import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart' show rootBundle;
import 'package:http/http.dart' as http;

import 'cloud.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// Talks to the Network Doctor PC app on the office LAN (see desktop/nd_share.py).
const pcPort = 8787;
const discoveryPort = 8788;

class PcError implements Exception {
  PcError(this.message);
  final String message;
  @override
  String toString() => message;
}

class PairedPc {
  PairedPc({required this.name, required this.host, required this.port, required this.token,
      this.user = '', this.userToken = '', this.role = '', this.remote = ''});
  String name;
  String host;      // LAN host/IP
  int port;
  String token;     // pairing token (identifies this phone)
  String user;      // signed-in user name (Pro)
  String userToken; // sign-in token (Pro)
  String role;      // admin / operator / viewer
  String remote;    // optional remote address (host:port) to reach the PC from outside the office

  Map<String, dynamic> toJson() =>
      {'name': name, 'host': host, 'port': port, 'token': token, 'user': user, 'role': role, 'remote': remote};
  factory PairedPc.fromJson(Map<String, dynamic> j) => PairedPc(
      name: (j['name'] ?? 'PC') as String,
      host: (j['host'] ?? '') as String,
      port: (j['port'] ?? pcPort) as int,
      token: (j['token'] ?? '') as String,
      user: (j['user'] ?? '') as String,
      role: (j['role'] ?? '') as String,
      remote: (j['remote'] ?? '') as String);

  /// The base address to use now: the remote one when set and we're told to use it, else the LAN host.
  Uri uriVia(String path, bool useRemote) {
    if (useRemote && remote.isNotEmpty) return _remoteUri(path);
    return uri(path);
  }

  Uri uri(String path) {
    if (PcLink.viaRemote.contains(host) && remote.isNotEmpty) return _remoteUri(path);
    return Uri.parse('http://$host:$port$path');
  }

  /// Build the remote base URL. A scheme the user typed (http:// or https://) is always kept. Otherwise pick the
  /// right one by what the address IS (Rakesh, 12 Dec: "reach from outside is added but still not connecting"):
  ///  - a DIRECT address - a bare IP, or any host:port - is a router port-forward to the app's own server, which
  ///    speaks plain HTTP, so it MUST be http:// (forcing https:// there fails the TLS handshake and the phone
  ///    reports "not reachable" even though the port is open);
  ///  - a bare TUNNEL hostname (Cloudflare Tunnel / Tailscale / a domain, no :port) terminates TLS itself, so https://.
  Uri _remoteUri(String path) {
    var r = remote.trim();
    if (!r.contains('://')) {
      final hostPart = r.split('/').first;                 // "1.2.3.4:8787" or "abc.trycloudflare.com"
      final isIp = RegExp(r'^\d{1,3}(\.\d{1,3}){3}(:\d+)?$').hasMatch(hostPart);
      final hasPort = RegExp(r':\d+$').hasMatch(hostPart);
      // direct port-forward (IP, or any host with an explicit :port) -> http; a bare tunnel hostname -> https
      r = ((isIp || hasPort) ? 'http://' : 'https://') + r;
    }
    final u = Uri.parse(r);
    return u.replace(path: u.path + path);
  }
}

class FoundPc {
  FoundPc(this.name, this.host, this.port, this.version);
  final String name;
  final String host;
  final int port;
  final String version;
}

/// Decodes a JSON object answer. Another web server on the same address (a printer, the router) answers with
/// HTML, which used to surface as a raw "FormatException" - say what actually happened instead.
Map<String, dynamic> _jsonMap(String body, String what) {
  try {
    final j = jsonDecode(body);
    if (j is Map) return j.cast<String, dynamic>();
  } catch (_) {}
  throw PcError('Could not $what - something other than Network Doctor answered at that address.');
}

class PcLink {
  static const _key = 'paired_pcs';

  /// Hosts we are currently reaching through their remote address (set after the LAN fails, cleared on the LAN).
  /// Persisted so that reopening the app OUTSIDE the office starts remote-first instead of wasting a LAN timeout
  /// on every launch - the single biggest cause of "connection keeps dropping out of the office" (Rakesh, 12 Dec).
  static final Set<String> viaRemote = {};
  static const _viaRemoteKey = 'nd_via_remote';
  static bool _viaRemoteLoaded = false;

  /// Load the remembered remote-first hosts once per app run. Safe to call repeatedly.
  static Future<void> _loadViaRemote() async {
    if (_viaRemoteLoaded) return;
    _viaRemoteLoaded = true;
    try {
      final p = await SharedPreferences.getInstance();
      viaRemote.addAll((p.getStringList(_viaRemoteKey) ?? const <String>[]));
    } catch (_) {}
  }

  static Future<void> _saveViaRemote() async {
    try {
      final p = await SharedPreferences.getInstance();
      await p.setStringList(_viaRemoteKey, viaRemote.toList());
    } catch (_) {}
  }

  /// host -> standby agent IP (from the last good snapshot's "standby"), tried when the main PC does not answer.
  static final Map<String, String> standbyOf = {};

  /// Hosts we are currently reaching through their STANDBY agent (main PC is off). Drives the "Standby mode" banner.
  static final Set<String> onStandby = {};
  static void preferRemote(PairedPc pc, bool on) {
    if (on && pc.remote.isNotEmpty) {
      viaRemote.add(pc.host);
    } else {
      viaRemote.remove(pc.host);
    }
  }

  /// Save a remote address for this PC and keep the in-memory copy in step. Used to auto-adopt the stable address
  /// the PC advertises (its Tailscale IP), so the user never has to paste an address that later expires.
  static Future<void> setRemote(PairedPc pc, String remote) async {
    pc.remote = remote;
    final pcs = await load();
    for (final p in pcs) {
      if (p.token == pc.token) p.remote = remote;
    }
    await save(pcs);
  }

  /// Demo / automatic screen test: --dart-define=ND_DEMO=true shows a recorded office PC (no network needed).
  static const demo = bool.fromEnvironment('ND_DEMO');
  static PairedPc demoPc() => PairedPc(name: 'OFFICE-PC (demo)', host: 'demo', port: pcPort, token: 'demo');

  static Future<List<PairedPc>> load() async {
    final p = await SharedPreferences.getInstance();
    final raw = p.getString(_key);
    if (raw == null) return [];
    try {
      return (jsonDecode(raw) as List).map((e) => PairedPc.fromJson(Map<String, dynamic>.from(e as Map))).toList();
    } catch (_) {
      return [];
    }
  }

  static Future<void> save(List<PairedPc> pcs) async {
    final p = await SharedPreferences.getInstance();
    await p.setString(_key, jsonEncode(pcs.map((e) => e.toJson()).toList()));
  }

  /// Broadcasts on the Wi-Fi and collects every Network Doctor PC that answers.
  static Future<List<FoundPc>> discover({String? broadcast, Duration wait = const Duration(seconds: 2)}) async {
    final out = <String, FoundPc>{};
    RawDatagramSocket? sock;
    try {
      final s = await RawDatagramSocket.bind(InternetAddress.anyIPv4, 0);
      sock = s;
      s.broadcastEnabled = true;
      s.listen((ev) {
        if (ev != RawSocketEvent.read) return;
        final dg = s.receive();
        if (dg == null) return;
        try {
          final j = jsonDecode(utf8.decode(dg.data)) as Map<String, dynamic>;
          if (j['app'] == 'network-doctor') {
            out[dg.address.address] = FoundPc((j['name'] ?? 'PC').toString(), dg.address.address,
                (j['port'] ?? pcPort) as int, (j['version'] ?? '').toString());
          }
        } catch (_) {}
      });
      final msg = utf8.encode('NETWORK-DOCTOR-DISCOVER');
      final targets = {'255.255.255.255', if (broadcast != null) broadcast};
      for (var i = 0; i < 2; i++) {
        for (final t in targets) {
          try {
            s.send(msg, InternetAddress(t), discoveryPort);
          } catch (_) {}
        }
        await Future.delayed(const Duration(milliseconds: 400));
      }
      await Future.delayed(wait);
    } catch (_) {
    } finally {
      sock?.close();
    }
    return out.values.toList();
  }

  /// Owner Pro sign-in: send the owner email + activation secret to the PC's /api/pro_login. On success the PC
  /// turns on Pro + remote access. Works even before remote access was on (that endpoint is allowed pre-auth,
  /// since it only succeeds with the correct owner secret). Returns the PC's {ok, message}.
  static Future<Map<String, dynamic>> proLogin(PairedPc pc, String email, String secret) async {
    final r = await _withFallback(
        (base) => http.post(base,
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode({'email': email, 'secret': secret})),
        pc, '/api/pro_login', 'activate Pro');
    Map<String, dynamic> j = {};
    try {
      j = Map<String, dynamic>.from(jsonDecode(utf8.decode(r.bodyBytes)) as Map);
    } catch (_) {}
    if (r.statusCode != 200) {
      throw PcError((j['message'] ?? 'Could not activate Pro (${r.statusCode}).').toString());
    }
    return j;
  }

  /// Sign out of Pro on EVERY device at once (from this phone). Uses the normal action channel while still
  /// authorized; afterwards remote access is off until the owner signs in again.
  static Future<Map<String, dynamic>> proLogout(PairedPc pc) async {
    return action(pc, 'pro_logout');
  }

  static Future<Map<String, dynamic>> hello(String host, {int port = pcPort}) async {
    final r = await _send(() => http.get(Uri.parse('http://$host:$port/api/hello')), 'reach the PC');
    return _jsonMap(r.body, 'reach the PC');
  }

  static Future<PairedPc> pair(String host, String code, String phoneName, {int port = pcPort}) async {
    final r = await _send(
        () => http.post(Uri.parse('http://$host:$port/api/pair'),
            headers: {'Content-Type': 'application/json'}, body: jsonEncode({'code': code, 'phone': phoneName})),
        'pair');
    final j = _jsonMap(r.body, 'pair');
    if (r.statusCode != 200) throw PcError((j['error'] ?? 'pairing failed').toString());
    final token = '${j['token'] ?? ''}';
    if (token.isEmpty) throw PcError('The PC did not send a pairing key - update Network Doctor on the PC and try again.');
    return PairedPc(name: (j['name'] ?? host).toString(), host: host, port: port, token: token);
  }

  /// Turn a non-200 reply into the clearest possible message. A 403 carries the PC's real reason in the body
  /// (e.g. "remote access is off on this PC") - show THAT, not a bare "PC answered 403", so the user knows the
  /// exact fix. A 403 about remote access gets a step-by-step hint (Rakesh, 27 Nov: Tailscale connects but
  /// Network Doctor refused because remote access wasn't turned on).
  static Never _raiseHttp(http.Response r, String pcName) {
    if (r.statusCode == 401) throw PcError('This phone is no longer paired with $pcName. Pair again.');
    String reason = '';
    try {
      final m = jsonDecode(r.body) as Map;
      // the PC returns {"error": ...} or {"ok": false, "message": ...}; show whichever is present so a real reason
      // is surfaced instead of a bare "PC answered 500" (Rakesh, 11 Dec).
      reason = (m['error'] ?? m['message'] ?? '').toString();
    } catch (_) {}
    if (r.statusCode == 403) {
      if (reason.toLowerCase().contains('remote access')) {
        throw PcError('Remote access is turned OFF on the PC. On the PC open Network Doctor > Setup > Users & '
            'sign-in, turn ON remote access and create a sign-in account, then connect again and sign in. '
            '(On the office Wi-Fi it works without this.)');
      }
      if (reason.toLowerCase().contains('sign in')) {
        throw PcError('This PC needs you to sign in for remote access. Enter the username and password you set '
            'on the PC (Setup > Users & sign-in).');
      }
      throw PcError(reason.isEmpty ? 'The PC refused the request (403).' : reason);
    }
    throw PcError(reason.isEmpty ? 'PC answered ${r.statusCode}' : reason);
  }

  static final Map<String, String> _stateEtag = {};   // in-memory per-PC ETag for /api/state

  static Future<Map<String, dynamic>> state(PairedPc pc, {Duration timeout = const Duration(seconds: 20)}) async {
    if (pc.host == 'demo') {
      return Map<String, dynamic>.from(jsonDecode(await rootBundle.loadString('assets/demo_state.json')) as Map);
    }
    try {
      // 1.135.0 (Make-it-fast: browser caching). Send If-None-Match with the last ETag we got from
      // this PC. On 304 the body is empty and we return the last cached state - near-zero bandwidth
      // when nothing changed. Rakesh's fleet polls /api/state constantly; most polls show no change.
      final headers = Map<String, String>.from(_h(pc));
      final lastTag = _stateEtag[pc.token];
      if (lastTag != null && lastTag.isNotEmpty) headers['If-None-Match'] = lastTag;
      final r = await _withFallback((base) => http.get(base, headers: headers), pc, '/api/state', 'load data',
          timeout: timeout);
      if (r.statusCode == 304) {
        final cached = await _cachedState(pc);
        if (cached != null) return cached;
        // cache missed - force a full fetch next time
        _stateEtag.remove(pc.token);
      }
      if (r.statusCode != 200 && r.statusCode != 304) _raiseHttp(r, pc.name);
      final tag = r.headers['etag'];
      if (tag != null && tag.isNotEmpty) _stateEtag[pc.token] = tag;
      final data = jsonDecode(utf8.decode(r.bodyBytes)) as Map<String, dynamic>;
      await _cacheState(pc, data);          // keep the last good view so we can show it when nothing answers
      return data;
    } on PcError {
      // Nothing reachable (PC off, no internet, remote not set up). Rather than a blank error screen, hand back
      // the last data this phone saw, tagged stale, so Rakesh can still read the office state from outside
      // (9 Dec: "if I can't connect I still want to check my office network"). Re-throws if we have no cache.
      final cached = await _cachedState(pc);
      if (cached != null) {
        cached['_cached'] = true;
        cached['_cached_at'] = (await _cachedAt(pc)) ?? '';
        return cached;
      }
      rethrow;
    }
  }

  static String _cacheKey(PairedPc pc) => 'state_cache_${pc.token}';

  static Future<void> _cacheState(PairedPc pc, Map<String, dynamic> data) async {
    try {
      // Adopt the PC's CURRENT remote address whenever we reached it on the LAN, so the saved address never goes
      // stale after a tunnel-URL change and the phone still connects from outside (Rakesh, 17 Dec). Only when we
      // are NOT already going through the remote address (i.e. we're on the LAN) and the PC actually sent one.
      final adv = (data['remote'] ?? '').toString().trim();
      if (adv.isNotEmpty && adv != pc.remote && !PcLink.viaRemote.contains(pc.host)) {
        await setRemote(pc, adv);
      }
      // remember the standby agent IP so we can fail over to it when the main PC goes offline
      final sb = (data['standby'] ?? '').toString();
      if (sb.isNotEmpty) {
        standbyOf[pc.host] = sb;
        final p0 = await SharedPreferences.getInstance();
        await p0.setString('standby_${pc.token}', sb);
      }
      final p = await SharedPreferences.getInstance();
      await p.setString(_cacheKey(pc), jsonEncode(data));
      await p.setString('${_cacheKey(pc)}_at', DateTime.now().toIso8601String());
    } catch (_) {}
  }

  /// Load saved standby IPs at startup so failover works on the very first connect attempt after an app restart.
  static Future<void> loadStandbys() async {
    try {
      final p = await SharedPreferences.getInstance();
      for (final pc in await load()) {
        final sb = p.getString('standby_${pc.token}');
        if (sb != null && sb.isNotEmpty) standbyOf[pc.host] = sb;
      }
    } catch (_) {}
  }

  static Future<Map<String, dynamic>?> _cachedState(PairedPc pc) async {
    try {
      final p = await SharedPreferences.getInstance();
      final raw = p.getString(_cacheKey(pc));
      if (raw == null) return null;
      return Map<String, dynamic>.from(jsonDecode(raw) as Map);
    } catch (_) {
      return null;
    }
  }

  static Future<String?> _cachedAt(PairedPc pc) async {
    try {
      final p = await SharedPreferences.getInstance();
      return p.getString('${_cacheKey(pc)}_at');
    } catch (_) {
      return null;
    }
  }

  /// Downloads the 1-file agent setup (Setup-NetworkDoctor.cmd) from the PC and saves it on the phone.
  /// Returns the saved file path so the caller can open/share it. Works on the LAN and remotely (same gate
  /// as other calls). The file is a Windows .cmd - meant to be copied to an office PC and run there.
  static Future<String> downloadSetup(PairedPc pc) async {
    if (pc.host == 'demo') {
      throw PcError('Connect to your office PC first - the setup file comes from it.');
    }
    final r = await _withFallback((base) => http.get(base, headers: _h(pc)), pc, '/api/setup-cmd',
        'download the setup file');
    if (r.statusCode == 404) {
      throw PcError('The PC app is too old for this - update Network Doctor on the PC (4.92 or newer).');
    }
    if (r.statusCode != 200) _raiseHttp(r, pc.name);
    Directory dir;
    try {
      dir = await getExternalStorageDirectory() ?? await getApplicationDocumentsDirectory();
    } catch (_) {
      dir = await getApplicationDocumentsDirectory();
    }
    final f = File('${dir.path}/Setup-NetworkDoctor.cmd');
    await f.writeAsBytes(r.bodyBytes, flush: true);
    return f.path;
  }

  /// Latest cyber-threat headlines from the PC's daily feed, with the ones affecting Rakesh's own stack flagged.
  /// Returns the decoded JSON {generated, items:[{title,summary,link,source,tags,affects_you}], affecting:[...]}.
  static Future<Map<String, dynamic>> threatNews(PairedPc pc) async {
    if (pc.host == 'demo') {
      return {'items': [], 'affecting': []};
    }
    final r = await _withFallback((base) => http.get(base, headers: _h(pc)), pc, '/api/threat-news',
        'get threat news');
    if (r.statusCode == 404) {
      throw PcError('Update Network Doctor on the PC (4.93 or newer) to get threat news.');
    }
    if (r.statusCode != 200) _raiseHttp(r, pc.name);
    final j = jsonDecode(r.body);
    return (j is Map<String, dynamic>) ? j : {'items': [], 'affecting': []};
  }

  static Future<String> startScan(PairedPc pc) async {
    if (pc.host == 'demo') return '(demo) scan started';
    final r = await _withFallback((base) => http.post(base, headers: _h(pc)), pc, '/api/scan', 'start a scan');
    if (r.statusCode != 200) _raiseHttp(r, pc.name);
    return ((jsonDecode(r.body) as Map)['result'] ?? '').toString();
  }

  /// The PC the dashboard is showing (device pages use it for the "Office PC actions").
  static PairedPc? current;
  static int apiLevel = 1;

  /// Runs an action on the PC (tag, bind, block, fix an alert, ping, slow-site check...).
  /// Answers {ok, message} or {ok, job} for long work (see [waitJob]).
  static Future<Map<String, dynamic>> action(PairedPc pc, String action, [Map<String, dynamic> args = const {}]) async {
    if (pc.host == 'demo') {
      return action == 'job'
          ? {'ok': true, 'done': true, 'text': '(demo) the office PC would show the result here'}
          : {'ok': true, 'message': '(demo) $action sent to the office PC'};
    }
    final r = await _withFallback(
        (base) => http.post(base,
            headers: {..._h(pc), 'Content-Type': 'application/json'},
            body: jsonEncode({'action': action, 'args': args})),
        pc,
        '/api/action',
        'reach the PC');
    if (r.statusCode == 404) {
      throw PcError('The PC app is too old for this - update Network Doctor on the PC (3.16 or newer).');
    }
    if (r.statusCode != 200) _raiseHttp(r, pc.name);
    final j = Map<String, dynamic>.from(jsonDecode(utf8.decode(r.bodyBytes)) as Map);
    // The PC says this phone's user sign-in has ended (12 hours, or the user was changed on the PC). Forget
    // it here too, so the menu offers "Sign in" instead of still showing "Sign out (name)" (Rakesh, 30 Nov).
    if (j['login'] == true && pc.userToken.isNotEmpty) {
      pc.userToken = '';
      pc.role = '';
      pc.user = '';
    }
    return j;
  }

  /// Polls a background job on the PC until it is finished (or [limit] passes).
  static Future<Map<String, dynamic>> waitJob(PairedPc pc, String id,
      {Duration limit = const Duration(minutes: 3), void Function(Map<String, dynamic>)? onTick}) async {
    final end = DateTime.now().add(limit);
    while (DateTime.now().isBefore(end)) {
      final j = await action(pc, 'job', {'id': id});
      onTick?.call(j);
      if (j['done'] == true || j['ok'] == false && j['message'] != null) return j;
      await Future.delayed(const Duration(seconds: 2));
    }
    return {'done': true, 'ok': false, 'text': 'The PC is still working on it - look again in a minute.'};
  }

  static Map<String, String> _h(PairedPc pc) => {
        'X-ND-Token': pc.token,
        if (pc.userToken.isNotEmpty) 'X-ND-User': pc.userToken,
        // 1.135.0 (Rakesh, 26 Dec 09:29: "add and test all those for network doctor app and agents" -
        // Make-it-fast reel, HTTP compression): ask the PC for gzip. 9.138 admin honors it on JSON
        // responses - /api/state shrinks ~80% on the wire. http package auto-decodes transparently.
        'Accept-Encoding': 'gzip',
        // 9.122 / 1.133.0 (Rakesh, 25 Dec 13:57: "I already signed in through my email for the phone
        // tab so it should sync with full app and work properly everywhere without needing to sign in
        // again and again"): when Cloud has a FRESH Google ID token for the owner email, send it on
        // every PC call. The PC (nd_auth.google_owner_login) auto-mints an admin session for the owner
        // on local-token failure, so one Google sign-in on Phones tab unlocks the whole app. 1.133.1:
        // tokenFresh (not just signedIn) - a stale Google token made PC-side tokeninfo lookups fail
        // and triggered visible re-auth cycles ("account refreshing again and again", 25 Dec 14:16).
        if (Cloud.tokenFresh) 'X-ND-Owner-Google': Cloud.authHeaders()['X-ND-User'] ?? '',
      };

  /// Set a phone's parental/screen-time policy on the PC (needs a signed-in Pro user). [policy] is the
  /// Policy.toJson() map from the agent's shared model.
  static Future<void> setPhonePolicy(PairedPc pc, String dev, Map<String, dynamic> policy) async {
    final r = await _withFallback(
        (base) => http.post(base,
            headers: {..._h(pc), 'Content-Type': 'application/json'},
            body: jsonEncode({'dev': dev, 'policy': policy})),
        pc,
        '/api/phone-policy',
        'save the phone controls');
    if (r.statusCode == 403) {
      throw PcError('Sign in as a Pro user on the PC first to change phone controls.');
    }
    if (r.statusCode != 200) _raiseHttp(r, pc.name);
  }

  /// Queue a remote action for a phone (needs a signed-in Pro user). cmd: shoot | locate | lock | ring |
  /// stopring | message | safedns_on | safedns_off. [arg] is the text for a 'message'.
  static Future<void> sendPhoneCmd(PairedPc pc, String dev, String cmd, {String arg = ''}) async {
    final r = await _withFallback(
        (base) => http.post(base,
            headers: {..._h(pc), 'Content-Type': 'application/json'},
            body: jsonEncode({'dev': dev, 'cmd': cmd, 'arg': arg})),
        pc,
        '/api/phone-cmd',
        'send the command');
    if (r.statusCode == 403) {
      throw PcError('Sign in as a Pro user on the PC first to control a phone.');
    }
    if (r.statusCode != 200) _raiseHttp(r, pc.name);
  }

  /// Fetch the newest phone screen check (JPEG bytes), or null if there is none / not allowed.
  static Future<List<int>?> fetchPhoneShot(PairedPc pc, String dev) async {
    try {
      final r = await _withFallback(
          (base) => http.get(base, headers: _h(pc)),
          pc,
          '/api/phone-shot?dev=${Uri.encodeQueryComponent(dev)}',
          'load the screen check');
      if (r.statusCode == 200 && r.bodyBytes.isNotEmpty) return r.bodyBytes;
    } catch (_) {}
    return null;
  }

  /// List recent screen checks for a phone (newest first): [{name, at}].
  static Future<List<Map<String, dynamic>>> fetchPhoneShotList(PairedPc pc, String dev) async {
    try {
      final r = await _withFallback(
          (base) => http.get(base, headers: _h(pc)),
          pc,
          '/api/phone-shot?list=1&dev=${Uri.encodeQueryComponent(dev)}',
          'list screen checks');
      if (r.statusCode == 200) {
        final j = jsonDecode(r.body);
        final list = (j is Map ? j['shots'] : j) as List?;
        if (list != null) return [for (final s in list) Map<String, dynamic>.from(s as Map)];
      }
    } catch (_) {}
    return const [];
  }

  /// Fetch one recent screen check by name (JPEG bytes), or null.
  static Future<List<int>?> fetchPhoneShotNamed(PairedPc pc, String dev, String name) async {
    try {
      final r = await _withFallback(
          (base) => http.get(base, headers: _h(pc)),
          pc,
          '/api/phone-shot?dev=${Uri.encodeQueryComponent(dev)}&name=${Uri.encodeQueryComponent(name)}',
          'load the screen check');
      if (r.statusCode == 200 && r.bodyBytes.isNotEmpty) return r.bodyBytes;
    } catch (_) {}
    return null;
  }

  /// Sign in a user on the PC (Pro). Fills pc.user / userToken / role on success.
  static Future<void> login(PairedPc pc, String user, String password) async {
    final r = await _send(
        () => http.post(pc.uri('/api/login'),
            headers: {'X-ND-Token': pc.token, 'Content-Type': 'application/json'},
            body: jsonEncode({'user': user, 'password': password, 'device': 'phone'})),
        'sign in');
    final j = jsonDecode(r.body) as Map<String, dynamic>;
    if (r.statusCode != 200) throw PcError((j['error'] ?? 'sign-in failed').toString());
    pc.user = (j['user'] ?? user).toString();
    pc.userToken = (j['token'] ?? '').toString();
    pc.role = (j['role'] ?? '').toString();
  }

  static Future<void> logout(PairedPc pc) async {
    try {
      await _send(() => http.post(pc.uri('/api/logout'), headers: _h(pc)), 'sign out');
    } catch (_) {}
    pc.user = '';
    pc.userToken = '';
    pc.role = '';
  }

  /// Lightweight keep-alive: a bare /api/hello against the current best address, no body parsing, never
  /// throws. Returns true if the PC answered. Used on a short timer between data polls so the link does not
  /// idle out and a drop is noticed (and the other address tried) quickly (Rakesh, 24 Nov).
  static Future<bool> keepAlive(PairedPc pc) async {
    await _loadViaRemote();
    final base = viaRemote.contains(pc.host) && pc.remote.isNotEmpty ? pc.uriVia('/api/hello', true) : pc.uri('/api/hello');
    try {
      final r = await http.get(base, headers: _h(pc)).timeout(const Duration(seconds: 4));
      return r.statusCode == 200;
    } catch (_) {
      return false;
    }
  }

  /// State fetch that reports whether the PC wants a sign-in (Pro with accounts).
  static Future<Map<String, dynamic>> hello2(PairedPc pc) async {
    final r = await _send(() => http.get(pc.uri('/api/hello')), 'reach the PC');
    return jsonDecode(r.body) as Map<String, dynamic>;
  }

  /// Sends a request to the PC against the best address, and recovers when it can't be reached:
  ///  - tries the LAN first (or the remote address if we last succeeded there);
  ///  - on a connection failure, transparently tries the OTHER address, so remote access kicks in by
  ///    itself when the phone leaves the office Wi-Fi, and the LAN is used again when it comes back;
  ///  - if neither answers, the PC's LAN IP may have changed, so it rediscovers the PC on the Wi-Fi,
  ///    updates the saved address, and retries once.
  /// [build] turns a base URI (already including the path) into the actual GET/POST request.
  static Future<http.Response> _withFallback(
      Future<http.Response> Function(Uri base) build, PairedPc pc, String path, String what,
      {Duration timeout = const Duration(seconds: 6)}) async {
    await _loadViaRemote();                  // start on whichever side worked last time, even after a restart
    final lan = Uri.parse('http://${pc.host}:${pc.port}$path');
    final rem = pc.remote.isEmpty ? null : pc.uriVia(path, true);
    final preferRemote = viaRemote.contains(pc.host) && rem != null;
    final tries = <MapEntry<Uri, bool>>[];
    if (preferRemote) {
      tries.add(MapEntry(rem, true));
      tries.add(MapEntry(lan, false));
    } else {
      tries.add(MapEntry(lan, false));
      if (rem != null) tries.add(MapEntry(rem, true));
    }
    // The first leg is a guess at which side we're on; if it's wrong we want to fall through to the other address
    // fast, not sit on a full timeout. So the first of two addresses gets a short probe budget (but never longer
    // than the caller's own timeout), while the address we commit to gets the full budget (Rakesh, 12 Dec).
    final probe = timeout < const Duration(seconds: 3) ? timeout : const Duration(milliseconds: 2500);
    PcError? last;
    for (var i = 0; i < tries.length; i++) {
      final t = tries[i];
      final budget = (tries.length > 1 && i == 0) ? probe : timeout;
      try {
        final r = await _send(() => build(t.key), what, timeout: budget);
        final wasRemote = viaRemote.contains(pc.host);
        if (t.value) {
          viaRemote.add(pc.host);
        } else {
          viaRemote.remove(pc.host);
        }
        if (wasRemote != t.value) _saveViaRemote();   // remember the side that answered for next launch
        onStandby.remove(pc.host);          // the real PC answered -> we are NOT in standby mode
        return r;
      } on PcError catch (e) {
        last = e;
      }
    }
    // STANDBY FAILOVER (Rakesh, 10 Dec: don't rely on the PC). The main PC did not answer. If we know the standby
    // agent's IP (advertised in the last good snapshot), try it - it serves read-only status + safe actions while
    // the main PC is off. Mark this PC as "on standby" so the UI shows the banner and hides unsafe actions.
    final sb = standbyOf[pc.host] ?? '';
    if (sb.isNotEmpty) {
      try {
        final r = await _send(() => build(Uri.parse('http://$sb:${pc.port}$path')), what, timeout: timeout);
        onStandby.add(pc.host);
        return r;
      } on PcError catch (e) {
        last = e;
      }
    }
    // Neither address connected: the PC's LAN IP may have changed - rediscover it and retry once. Skip this when
    // we're reaching the PC from OUTSIDE the office (remote-first): mDNS can't cross the internet, so it only
    // wastes ~2s and could overwrite the saved LAN host with a wrong guess (Rakesh, 12 Dec).
    if (preferRemote) throw last ?? PcError('Could not $what.');
    try {
      final found = await discover();
      FoundPc? pick;
      for (final f in found) {
        if (f.name == pc.name) {
          pick = f;
          break;
        }
      }
      if (pick == null && found.isNotEmpty) pick = found.first;
      if (pick != null) {
        final np = pick;
        pc.host = np.host;
        pc.port = np.port;
        viaRemote.remove(pc.host);
        final pcs = await load();
        for (final p in pcs) {
          if (p.token == pc.token) {
            p.host = np.host;
            p.port = np.port;
          }
        }
        await save(pcs);
        return await _send(() => build(Uri.parse('http://${pc.host}:${pc.port}$path')), what, timeout: timeout);
      }
    } catch (_) {}
    throw last ?? PcError('Could not $what.');
  }

  static Future<http.Response> _send(Future<http.Response> Function() f, String what,
      {Duration timeout = const Duration(seconds: 6)}) async {
    // One quick retry on a transient failure: Wi-Fi drops the odd packet, and without a retry every blip
    // surfaced as a "disconnected" to the user (Rakesh, 24 Nov). The default 6s suits small calls; the full
    // /api/state snapshot is large, so it passes a longer timeout - otherwise a slow transfer looked like a
    // disconnect and the app showed stale "not reachable" data while the PC was answering (Rakesh, 10 Dec).
    Object? lastErr;
    for (var attempt = 0; attempt < 2; attempt++) {
      if (attempt > 0) await Future.delayed(const Duration(milliseconds: 600));
      try {
        return await f().timeout(timeout);
      } on TimeoutException catch (e) {
        lastErr = e;                  // a timeout may be a blip - worth one retry
      } on SocketException catch (e) {
        lastErr = e;
        break;                        // "connection refused": nothing is listening - fail fast, don't retry
      } on http.ClientException catch (e) {
        lastErr = e;
        break;                        // the HTTP client gave up - a retry won't help on this address
      }
    }
    if (lastErr is TimeoutException) {
      throw PcError('The PC did not answer. Is the phone on the office Wi-Fi and the PC app open with '
          '"Phone app link" switched on?');
    } else if (lastErr is http.ClientException) {
      throw PcError('Could not $what (${lastErr.message}).');
    }
    throw PcError('Could not $what. Check that the phone is on the office Wi-Fi and the PC app is running '
        'with "Phone app link" switched on.');
  }
}
