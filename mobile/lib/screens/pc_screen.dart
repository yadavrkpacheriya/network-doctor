import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:network_info_plus/network_info_plus.dart';

import '../net/cloud.dart';
import '../net/model.dart';
import '../net/notify.dart';
import '../net/pc_link.dart';
import '../net/probe.dart';
import '../net/telemetry.dart';
import 'common.dart';
import 'pc_actions.dart';
import 'day_timeline_screen.dart';
import 'fixer_screen.dart';
import 'pc_more.dart';

/// "Office PC": pair with the Network Doctor PC app and show its results.
class PcScreen extends StatefulWidget {
  const PcScreen({super.key});

  @override
  State<PcScreen> createState() => _PcScreenState();
}

class _PcScreenState extends State<PcScreen> with AutomaticKeepAliveClientMixin {
  List<PairedPc> _pcs = [];
  PairedPc? _pc;
  bool _loaded = false;

  @override
  bool get wantKeepAlive => true;

  @override
  void initState() {
    super.initState();
    if (PcLink.demo) {
      _pcs = [PcLink.demoPc()];
      _pc = _pcs.first;
      _loaded = true;
      return;
    }
    PcLink.load().then((l) => setState(() {
          _pcs = l;
          _pc = l.isNotEmpty ? l.first : null;
          _loaded = true;
        }));
  }

  Future<void> _paired(PairedPc pc) async {
    _pcs.removeWhere((p) => p.host == pc.host);
    _pcs.insert(0, pc);
    await PcLink.save(_pcs);
    Telemetry.instance.note('pc_pair');
    setState(() => _pc = pc);
  }

  Future<void> _unpair() async {
    final pc = _pc;
    if (pc == null) return;
    _pcs.removeWhere((p) => p.host == pc.host);
    await PcLink.save(_pcs);
    setState(() => _pc = _pcs.isNotEmpty ? _pcs.first : null);
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    if (!_loaded) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    final pc = _pc;
    if (pc == null) return PairView(onPaired: _paired);
    return PcDashboard(
      key: ValueKey(pc.host),
      pc: pc,
      others: _pcs,
      onSwitch: (p) => setState(() => _pc = p),
      onUnpair: _unpair,
      onAddPc: () => setState(() => _pc = null),
    );
  }
}

// ------------------------------------------------------------------ pairing
class PairView extends StatefulWidget {
  const PairView({super.key, required this.onPaired});
  final Future<void> Function(PairedPc) onPaired;

  @override
  State<PairView> createState() => _PairViewState();
}

class _PairViewState extends State<PairView> {
  List<FoundPc> _found = [];
  bool _searching = false;
  String _msg = '';
  // Rakesh, 24 Dec: 'rakesh pc is my own it pc ... its latest data should be available there'. The PC
  // app's cloud publisher (desktop 9.101+) uploads every known PC's report to cloud every ~60s. The
  // admin app now reads the same /api/pc-state so his whole fleet is visible from anywhere on Earth,
  // not just when his phone is on the office Wi-Fi. Pairing stays the way to get the rich live LAN
  // dashboard; this list is the quick-glance "is my fleet alive" view.
  List<Map<String, dynamic>> _cloudPcs = [];
  bool _cloudLoading = true;

  @override
  void initState() {
    super.initState();
    _search();
    _loadCloudPcs();
  }

  Future<void> _loadCloudPcs() async {
    try {
      final r = await http.get(Uri.parse('${Cloud.url}/api/pc-state'), headers: Cloud.authHeaders());
      if (r.statusCode != 200) {
        if (mounted) setState(() { _cloudPcs = []; _cloudLoading = false; });
        return;
      }
      final body = jsonDecode(r.body) as Map;
      final pcs = (body['pcs'] as List?) ?? [];
      if (mounted) setState(() {
        _cloudPcs = [for (final p in pcs) Map<String, dynamic>.from(p as Map)];
        _cloudLoading = false;
      });
    } catch (_) {
      if (mounted) setState(() => _cloudLoading = false);
    }
  }

  Future<void> _search() async {
    setState(() {
      _searching = true;
      _msg = '';
    });
    String? bcast;
    try {
      final info = NetworkInfo();
      final ip = await info.getWifiIP();
      final mask = await info.getWifiSubmask();
      if (ip != null) bcast = broadcastOf(ip, maskToPrefix(mask));
    } catch (_) {}
    final f = await PcLink.discover(broadcast: bcast);
    if (!mounted) return;
    setState(() {
      _found = f;
      _searching = false;
      if (f.isEmpty) {
        _msg = 'No Network Doctor PC answered. On the PC open Setup > Phone app link and tick '
            '"Allow the Network Doctor phone app to connect", then search again - or enter the PC address.';
      }
    });
  }

  Future<void> _pair(String host, {int port = pcPort, String? name}) async {
    final code = await _askCode(name ?? host);
    if (code == null) return;
    setState(() => _msg = 'Pairing...');
    try {
      final pc = await PcLink.pair(host, code, _phoneName(), port: port);
      await widget.onPaired(pc);
    } on PcError catch (e) {
      setState(() => _msg = e.message);
    }
  }

  String _phoneName() {
    try {
      return '${Platform.operatingSystem} phone';
    } catch (_) {
      return 'phone';
    }
  }

  Future<String?> _askCode(String pcName) {
    final c = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Pair with $pcName'),
        content: Column(mainAxisSize: MainAxisSize.min, crossAxisAlignment: CrossAxisAlignment.start, children: [
          const Text('Enter the 6-digit pairing code shown on the PC in Setup > Phone app link.'),
          TextField(
            controller: c,
            autofocus: true,
            keyboardType: TextInputType.number,
            maxLength: 6,
            decoration: const InputDecoration(labelText: 'Pairing code'),
          ),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, c.text.trim()), child: const Text('Pair')),
        ],
      ),
    );
  }

  Future<void> _manual() async {
    final c = TextEditingController();
    final host = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('PC address'),
        content: TextField(
          controller: c,
          autofocus: true,
          keyboardType: TextInputType.url,
          decoration: const InputDecoration(
              labelText: 'PC address', hintText: 'rakesh-it:8787  or  192.168.0.70'),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, c.text.trim()), child: const Text('Next')),
        ],
      ),
    );
    if (host == null || host.isEmpty) return;
    // Accept whatever the user pastes: "http://rakesh-it:8787", "rakesh-it:8787", or a bare IP. Strip the
    // scheme and any path, then split host:port - so typing the scheme no longer turns into "Failed host
    // lookup: 'http'" (Rakesh, 27 Nov).
    var a = host.replaceFirst(RegExp(r'^https?://', caseSensitive: false), '').split('/').first.trim();
    int port = pcPort;
    if (a.contains(':')) {
      final parts = a.split(':');
      a = parts.first;
      port = int.tryParse(parts.last) ?? pcPort;
    }
    if (a.isEmpty) return;
    try {
      final h = await PcLink.hello(a, port: port);
      await _pair(a, name: (h['name'] ?? a).toString(), port: port);
    } on PcError catch (e) {
      setState(() => _msg = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    return Scaffold(
      appBar: AppBar(title: const Text('PCs')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Text('Connect to the Network Doctor PC app', style: t.titleMedium),
        const SizedBox(height: 8),
        const Text('The PC app watches the network all the time: loops, ports going down, IP conflicts, bandwidth per '
            'device and dangerous sites. Pair once to see all of it here while you are on the office Wi-Fi.'),
        const SizedBox(height: 16),
        if (_searching) const LinearProgressIndicator(),
        for (final f in _found)
          Card(
            child: ListTile(
              leading: const Icon(Icons.computer),
              title: Text(f.name),
              subtitle: Text('${f.host}  ·  version ${f.version}'),
              trailing: const Icon(Icons.chevron_right),
              onTap: () => _pair(f.host, port: f.port, name: f.name),
            ),
          ),
        if (_msg.isNotEmpty) Padding(padding: const EdgeInsets.symmetric(vertical: 12), child: Text(_msg)),
        const SizedBox(height: 8),
        Wrap(spacing: 8, children: [
          FilledButton.icon(onPressed: _searching ? null : _search, icon: const Icon(Icons.search), label: const Text('Search again')),
          OutlinedButton.icon(onPressed: _manual, icon: const Icon(Icons.edit), label: const Text('Enter PC address')),
        ]),
        // --- Cloud fleet: every PC that has reported to cloud recently (works anywhere) ---
        const SizedBox(height: 24),
        Row(children: [
          Icon(Icons.cloud, size: 20, color: Colors.blue.shade700),
          const SizedBox(width: 6),
          Text('Fleet reporting to cloud', style: t.titleMedium),
          const Spacer(),
          IconButton(
            tooltip: 'Refresh',
            icon: const Icon(Icons.refresh, size: 20),
            onPressed: () { setState(() => _cloudLoading = true); _loadCloudPcs(); },
          ),
        ]),
        const SizedBox(height: 4),
        const Text('Every PC your desktop app has reported to the cloud recently. Works from anywhere on the internet, '
            'not just the office Wi-Fi. For deep live monitoring of one PC (bandwidth, ports, alerts) pair above.',
            style: TextStyle(fontSize: 12, color: Colors.black54)),
        const SizedBox(height: 8),
        if (_cloudLoading) const LinearProgressIndicator()
        else if (_cloudPcs.isEmpty)
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(color: Colors.orange.shade50, borderRadius: BorderRadius.circular(6)),
            child: const Text(
              'No PCs in cloud yet. Your desktop app needs to be on v9.101+ with a report_key set - '
              'it then publishes every known PC every minute. Check About -> Updates on the PC.',
              style: TextStyle(fontSize: 12),
            ),
          )
        else
          for (final p in _cloudPcs) _cloudPcTile(p),
      ]),
    );
  }

  Widget _cloudPcTile(Map<String, dynamic> p) {
    final name = '${p['name'] ?? '?'}';
    final user = '${p['user'] ?? ''}';
    final ip = '${p['ip'] ?? ''}';
    final version = '${p['version'] ?? ''}';
    final last = '${p['last_seen'] ?? ''}';
    String ago = '';
    try {
      final t = DateTime.tryParse(last);
      if (t != null) {
        final m = DateTime.now().difference(t.toLocal()).inMinutes;
        if (m < 1) ago = 'now';
        else if (m < 60) ago = '$m min ago';
        else if (m < 60 * 24) ago = '${(m / 60).round()} h ago';
        else ago = '${(m / 1440).round()} d ago';
      }
    } catch (_) {}
    final online = ago == 'now' || ago.endsWith('min ago');
    return Card(
      child: ListTile(
        dense: true,
        leading: CircleAvatar(
          radius: 14,
          backgroundColor: online ? Colors.green.shade100 : Colors.grey.shade300,
          child: Icon(Icons.computer, size: 16, color: online ? Colors.green.shade800 : Colors.grey.shade700),
        ),
        title: Text(name, style: const TextStyle(fontWeight: FontWeight.w600)),
        subtitle: Text([
          if (user.isNotEmpty) user,
          if (ip.isNotEmpty) ip,
          if (version.isNotEmpty) 'agent $version',
          if (ago.isNotEmpty) ago,
        ].join(' · '), style: const TextStyle(fontSize: 11)),
      ),
    );
  }
}

// ------------------------------------------------------------------ dashboard
class PcDashboard extends StatefulWidget {
  const PcDashboard({
    super.key,
    required this.pc,
    required this.others,
    required this.onSwitch,
    required this.onUnpair,
    required this.onAddPc,
  });
  final PairedPc pc;
  final List<PairedPc> others;
  final void Function(PairedPc) onSwitch;
  final Future<void> Function() onUnpair;
  final VoidCallback onAddPc;

  @override
  State<PcDashboard> createState() => _PcDashboardState();
}

class _PcDashboardState extends State<PcDashboard> with WidgetsBindingObserver {
  Map<String, dynamic>? _s;
  String _err = '';
  bool _loading = false;
  int _fails = 0;              // consecutive failed polls - tolerate a Wi-Fi blip before showing "disconnected"
  static const _failsBeforeErr = 3;
  String _query = '';
  Timer? _timer;
  Timer? _ka;                  // keep-alive: a cheap /api/hello every 3s so the link never idles out
  bool _slowConnect = false;   // first connect is taking a while - show a hint + Retry instead of a bare spinner
  Timer? _slowTimer;
  bool _everConnected = false; // becomes true after the first successful /api/state
  int _firstTries = 0;         // auto-retry counter for the very first connect, so a startup blip self-heals
  TabController? _tabs;        // captured from DefaultTabController so a notification tap can jump to Alerts
  bool _wantAlerts = false;    // a notification was tapped - jump to the Alerts tab once the controller is ready

  // Tapping a push notification should land on the Alerts tab, not just open the app on Home
  // (Rakesh, 10 Dec: "clicked on a notification its only opening the app not the notified alert").
  void _jumpToAlerts() {
    _wantAlerts = true;
    final c = _tabs;
    if (c != null && c.index != 1) {
      c.animateTo(1);
      _wantAlerts = false;
    }
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    PcLink.current = widget.pc;
    _load();
    _startPolling();
    // live tap (app already open) -> jump to Alerts
    NotifyService.onTap = (_) { if (mounted) _jumpToAlerts(); };
    // cold start: the app was launched by tapping a notification
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (await NotifyService.takePendingTap() != null && mounted) _jumpToAlerts();
    });
    // If the very first connect is still spinning after 8s, stop showing a bare spinner and offer a Retry +
    // a hint - so the screen never sits on an endless "connecting" circle with no explanation (Rakesh, 24 Nov).
    _slowTimer = Timer(const Duration(seconds: 8), () {
      if (mounted && _s == null && _err.isEmpty) setState(() => _slowConnect = true);
    });
  }

  void _startPolling() {
    _timer?.cancel();
    _ka?.cancel();
    _timer = Timer.periodic(const Duration(seconds: 6), (_) => _load());
    _ka = Timer.periodic(const Duration(seconds: 3), (_) => _pingAlive());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _timer?.cancel();
    _ka?.cancel();
    _slowTimer?.cancel();
    NotifyService.onTap = null;
    super.dispose();
  }

  // Stop polling the PC while the app is backgrounded (the OS suspends the network, so polls would fail and show
  // a false "disconnected"); resume and refresh immediately when the app returns (Rakesh, 29 Nov).
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _startPolling();
      _load();
    } else if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) {
      _timer?.cancel();
      _ka?.cancel();
    }
  }

  /// Between the 6s data polls, a tiny /api/hello keeps the connection warm and catches a drop early. On a
  /// success it clears the failure count (the link is alive); it never surfaces its own error - the data
  /// poll owns the "disconnected" screen.
  Future<void> _pingAlive() async {
    if (_loading) return;      // a data poll is already in flight - it is the better liveness signal
    final ok = await PcLink.keepAlive(widget.pc);
    if (!mounted) return;
    if (ok) {
      if (_fails != 0 || _err.isNotEmpty) {
        setState(() { _fails = 0; _err = ''; });
        _load();               // link just came back - refresh the data now, don't wait for the next poll
      }
    } else {
      _fails++;                // let the normal threshold decide when to show "disconnected"
    }
  }

  Future<void> _load() async {
    if (_loading) return;
    _loading = true;
    try {
      // Before the first successful connect, use a short per-address budget so a dead LAN/remote address fails fast
      // and the fallback (and the auto-retry below) kicks in quickly, instead of the old 20s silent spin that was
      // the daily "Still connecting..." complaint. After we've connected once, give polls the full budget so a
      // large /api/state transfer is never mistaken for a disconnect.
      final s = await PcLink.state(widget.pc,
          timeout: _everConnected ? const Duration(seconds: 20) : const Duration(seconds: 7));
      // The PC advertises a stable remote address (its Tailscale IP). Adopt it automatically when we have none yet,
      // or when the saved one is an expiring Cloudflare quick-tunnel address - so remote access keeps working
      // without the user pasting a new address each time.
      final hint = (s['remote_hint'] ?? '').toString();
      final cur = widget.pc.remote;
      // Adopt the PC's advertised stable address when ours is empty, an expiring quick-tunnel, OR an old direct
      // IP:port while the PC now offers a proper https:// tunnel (Rakesh, 16 Dec: the phone was stuck on the old
      // unstable direct public IP and never switched to https://nd.pacheriya.com). A bare IP/port remote replaced
      // by an https tunnel is always an upgrade.
      final curIsOldDirect = RegExp(r'^(https?://)?\d{1,3}(\.\d{1,3}){3}(:\d+)?/?$').hasMatch(cur.trim());
      final hintIsTunnel = hint.startsWith('https://');
      if (hint.isNotEmpty && hint != cur &&
          (cur.isEmpty || cur.contains('trycloudflare') || (curIsOldDirect && hintIsTunnel))) {
        await PcLink.setRemote(widget.pc, hint);
      }
      if (mounted) {
        setState(() {
          _s = s;
          _err = '';
          _fails = 0;
          _slowConnect = false;
          _everConnected = true;
          _firstTries = 0;
        });
      }
    } on PcError catch (e) {
      if (mounted) {
        if (e.message.toLowerCase().contains('sign in') && widget.pc.host != 'demo') {
          _loading = false;
          await _signIn();
          return;
        }
        // LAN unreachable but a remote address is set and we're not already using it: switch to remote and retry
        final connErr = e.message.contains('did not answer') || e.message.contains('Could not');
        if (connErr && widget.pc.remote.isNotEmpty && !PcLink.viaRemote.contains(widget.pc.host)) {
          PcLink.preferRemote(widget.pc, true);
          _loading = false;
          _load();
          return;
        }
        // FIRST-CONNECT AUTO-RETRY (Rakesh, 15 Dec: "Still connecting..." sticks daily). The PC agent may still be
        // starting, the Wi-Fi may have just reassociated, or the LAN IP may have just changed. Instead of parking on
        // an error (or an endless spinner) on the very first attempt, retry a few times with a short backoff - most
        // of these clear within a few seconds and the user never sees a failure.
        if (!_everConnected && _firstTries < 4) {
          _firstTries++;
          _loading = false;
          Future.delayed(Duration(milliseconds: 800 * _firstTries), () { if (mounted) _load(); });
          return;
        }
        // A single failed poll is usually just a Wi-Fi blip, not a real disconnect. Count consecutive
        // failures and keep showing the last good data until several in a row fail - this stops the
        // "disconnected" screen from flashing every few seconds (Rakesh, 24 Nov).
        _fails++;
        if (_fails >= _failsBeforeErr || _s == null) {
          final msg = connErr ? await _withCgnatNote(e.message) : e.message;
          if (mounted) setState(() => _err = msg);
        }
      }
    } catch (e) {
      _fails++;
      if (_fails >= _failsBeforeErr || _s == null) {
        if (mounted) setState(() => _err = 'Unexpected answer from the PC: $e');
      }
    } finally {
      _loading = false;
    }
  }

  /// How long ago an ISO timestamp was, in plain words, for the "last-known data from ..." banner.
  String _ago(String iso) {
    try {
      final d = DateTime.now().difference(DateTime.parse(iso));
      if (d.inMinutes < 1) return 'just now';
      if (d.inMinutes < 60) return '${d.inMinutes} min ago';
      if (d.inHours < 24) return '${d.inHours} h ago';
      return '${d.inDays} d ago';
    } catch (_) {
      return 'earlier';
    }
  }

  /// Appends a plain-language note when the phone's own Wi-Fi address looks like a mobile/4G hotspot
  /// (CGNAT range) rather than a normal router - a topology where the phone and PC genuinely cannot see
  /// each other on the LAN, no matter what either app does, so the generic "did not answer" message would
  /// otherwise read as a bug. Falls back to the plain message if the phone's IP can't be read.
  /// The bare host from a saved remote address like "http://100.86.91.63:8787" or "rakesh-it:8787" -> the part
  /// we can test for a Tailscale (100.x) IP. Returns '' if nothing usable.
  String _hostOf(String remote) {
    var r = remote.trim();
    if (r.isEmpty) return '';
    r = r.replaceFirst(RegExp(r'^https?://'), '');
    r = r.split('/').first;         // drop any path
    r = r.split(':').first;         // drop the port
    return r;
  }

  Future<String> _withCgnatNote(String message) async {
    try {
      final ip = await NetworkInfo().getWifiIP();
      if (isCgnatAddress(ip)) {
        // 100.64.0.0/10 is shared by BOTH a 4G hotspot AND Tailscale. If the PC's saved remote address is also a
        // 100.x (a Tailscale IP) - or ends in .ts.net - then the phone is on Tailscale, not a hotspot, and this
        // is almost always just a lost pairing or the PC's remote port not listening. Say that instead of the
        // misleading "4G hotspot" note (Rakesh, 27 Nov: app wrongly called his Tailscale a hotspot).
        final remote = widget.pc.remote;
        final onTailscale = isCgnatAddress(_hostOf(remote)) || remote.toLowerCase().contains('.ts.net');
        if (onTailscale) {
          return '$message\n\nYou are on Tailscale (address $ip) - that is the right way to reach the PC '
              'remotely, so this is not a Wi-Fi problem. It usually means the phone lost its pairing (re-pair '
              'from Office PC), or Network Doctor isn\'t running / its remote port isn\'t listening on the PC. '
              'Check the PC app is open, then Retry.';
        }
        return '$message\n\nThis Wi-Fi looks like a mobile/4G hotspot (address $ip), which usually keeps '
            'connected devices from reaching each other - that would explain this even with both apps set up '
            'correctly. Try the office\'s normal Wi-Fi router, or set up "Reach this PC from outside" below.';
      }
    } catch (_) {}
    return message;
  }

  Future<void> _signIn() async {
    final u = TextEditingController(text: widget.pc.user);
    final p = TextEditingController();
    final ok = await showDialog<bool>(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        title: Text('Sign in to ${widget.pc.name}'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          TextField(controller: u, decoration: const InputDecoration(labelText: 'User name')),
          TextField(controller: p, obscureText: true, decoration: const InputDecoration(labelText: 'Password')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Sign in')),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await PcLink.login(widget.pc, u.text.trim(), p.text);
      await PcLink.save(widget.others);
      if (mounted) setState(() => _err = '');
      _load();
    } on PcError catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
        setState(() => _err = e.message);
      }
    }
  }

  /// Owner Pro sign-in: enter the owner email + the activation secret shown on the PC (Setup > Pro / owner),
  /// and the PC turns on Pro + remote access. This is the "login with my personal email to activate Pro" flow.
  Future<void> _proLogin() async {
    final email = TextEditingController(text: widget.pc.user);
    final secret = TextEditingController();
    final go = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Activate Pro'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          const Text('Sign in with the owner email and the activation secret shown on the PC '
              '(Setup > Pro / owner sign-in > Set / show secret).'),
          const SizedBox(height: 10),
          TextField(controller: email, keyboardType: TextInputType.emailAddress,
              decoration: const InputDecoration(labelText: 'Owner email')),
          TextField(controller: secret, decoration: const InputDecoration(labelText: 'Activation secret')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Activate')),
        ],
      ),
    );
    if (go != true) return;
    try {
      final r = await PcLink.proLogin(widget.pc, email.text.trim(), secret.text.trim());
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('${r['message'] ?? 'Pro activated.'}')));
      }
      await _load();
    } on PcError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> _proLogout() async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Sign out Pro everywhere'),
        content: const Text('This signs out of Pro on this PC and every phone at once. Remote access turns off '
            'until you sign in again with your email + secret. Continue?'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Sign out everywhere')),
        ],
      ),
    );
    if (yes != true) return;
    try {
      final r = await PcLink.proLogout(widget.pc);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            SnackBar(content: Text('${r['message'] ?? 'Signed out everywhere.'}')));
      }
      await _load();
    } on PcError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  Future<void> _setRemote() async {
    final c = TextEditingController(text: widget.pc.remote);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Reach this PC from outside'),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          const Text("When you are NOT on the office Wi-Fi, the app uses this internet address instead.\n\n"
              "You usually don't type anything here. On the PC open 'This PC & Wi-Fi > Remote access without "
              "Tailscale > Turn on direct remote access'. Then open this app once on the office Wi-Fi and it fills "
              "this in by itself - it works from anywhere after that, with nothing to install.\n\n"
              "Only type an address if you set one up yourself. A 100.x address needs the Tailscale app running on "
              "this phone - leave this blank if you are not using Tailscale."),
          const SizedBox(height: 8),
          TextField(controller: c, decoration: const InputDecoration(labelText: 'host or host:port (blank = off)')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(ctx, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok != true) return;
    widget.pc.remote = c.text.trim();
    PcLink.preferRemote(widget.pc, false);
    await PcLink.save(widget.others);
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Remote address saved')));
  }

  Future<void> _scan() async {
    try {
      final r = await PcLink.startScan(widget.pc);
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('PC: $r')));
    } on PcError catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  static const sectionColors = [
    Color(0xFF334155), // Home
    Color(0xFFC2410C), // Alerts
    Color(0xFF1D4ED8), // Devices
    Color(0xFF047857), // Internet & Usage
    Color(0xFF9333EA), // Compliance
    Color(0xFF7C3AED), // Security
    Color(0xFFB45309), // Fix & Commands
  ];

  List<PcSection> _sections(Map<String, dynamic> s, BuildContext ctx) {
    final open = ((s['alerts'] as List?) ?? const []).where((a) => (a as Map)['status'] == 'open').length;
    return [
      PcSection('Home', Icons.home, sectionColors[0], [
        ('Overview', () => SummaryTab(s: s, onRefresh: _load, goTo: (i) => _goOld(ctx, i))),
      ]),
      PcSection(open > 0 ? 'Alerts ($open)' : 'Alerts', Icons.notifications_active, sectionColors[1], [
        ('Alerts', () => AlertsTab(s: s, onRefresh: _load)),
        ('Auto-fixes', () => AutoFixesTab(s: s, onRefresh: _load)),
        ('Problems & root cause', () => _ProblemsTab(s: s, onRefresh: _load)),
        ('Health checks', () => HealthTab(s: s, onRefresh: _load)),
        ('PC health & disks', () => PcHealthTab(s: s, onRefresh: _load)),
      ]),
      PcSection('Devices', Icons.devices, sectionColors[2], [
        ('All devices', () => _devicesTab(s)),
        ('Live PCs', () => LivePcsTab(s: s, onRefresh: _load)),
        ('Inventory', () => InventoryTab(s: s, onRefresh: _load)),
        ('Network map', () => MapTab(s: s, onRefresh: _load)),
      ]),
      PcSection('Internet & Usage', Icons.insights, sectionColors[3], [
        ('Live monitor', () => _MonitorTab(s: s, onRefresh: _load)),
        ('Usage', () => UsageTab(s: s, onRefresh: _load)),
        // Day timeline + SCREENSHOTS, reachable in one tap from a main tab (Rakesh, 16 Dec: "I can't find
        // screenshots in mobile" - they were buried under Devices > Live PCs > a PC). Opens the full screen.
        ('Day timeline & screenshots', () => DayTimelineScreen(pcName: '${s['pc'] ?? ''}')),
        ('Slow website?', () => PcToolsTab(s: s, only: const ['slow'])),
        ('Ping / traceroute', () => PcToolsTab(s: s, only: const ['ping'])),
      ]),
      PcSection('Compliance', Icons.verified_user, sectionColors[4], [
        ('DPDP & IT compliance', () => ComplianceTab(s: s, onRefresh: _load)),
      ]),
      PcSection('Security', Icons.shield, sectionColors[5], [
        if (s['pro'] == true) ('Auto-defense & checks', () => ProSecurityTab(s: s, onRefresh: _load)),
        ('Network guard', () => PcToolsTab(s: s, only: const ['guard'])),
        ('Block sites', () => PcToolsTab(s: s, only: const ['sites'])),
      ]),
      PcSection('Fix & Commands', Icons.build, sectionColors[6], [
        ('Fixer AI / self-heal', () => FixerScreen(pc: widget.pc, embedded: true)),
        ('Router commands', () => PcToolsTab(s: s, only: const ['router'])),
        ('Command library', () => PcToolsTab(s: s, only: const ['library'])),
      ]),
    ];
  }

  /// Summary cards point at: 1 problems, 2 devices, 3 usage, 5 monitor.
  void _goOld(BuildContext ctx, int old) {
    final c = DefaultTabController.of(ctx);
    c.animateTo(switch (old) { 1 => 1, 2 => 2, 3 => 3, 5 => 3, _ => 0 });
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    return DefaultTabController(
      length: 7,
      child: Builder(builder: (ctx) {
        final ctl = DefaultTabController.of(ctx);
        _tabs = ctl;
        // a notification tap arrived before the controller existed - honour it now
        if (_wantAlerts && ctl.index != 1) {
          _wantAlerts = false;
          WidgetsBinding.instance.addPostFrameCallback((_) { if (mounted) ctl.animateTo(1); });
        }
        return AnimatedBuilder(
          animation: ctl,
          builder: (ctx, _) {
            final col = sectionColors[ctl.index];
            final secs = s == null ? null : _sections(s, ctx);
            return Scaffold(
              appBar: AppBar(
                backgroundColor: col,
                foregroundColor: Colors.white,
                title: Text(widget.pc.name, overflow: TextOverflow.ellipsis),
                actions: [
                  IconButton(tooltip: 'Refresh', onPressed: _load, icon: const Icon(Icons.refresh)),
                  IconButton(tooltip: 'Scan on the PC', onPressed: _scan, icon: const Icon(Icons.radar)),
                  PopupMenuButton<String>(
                    onSelected: (v) async {
                      if (v == 'add') widget.onAddPc();
                      if (v == 'unpair') await widget.onUnpair();
                      if (v == 'remote') await _setRemote();
                      if (v == 'prologin') await _proLogin();
                      if (v == 'prologout') await _proLogout();
                      if (v == 'signin') await _signIn();
                      if (v == 'signout') {
                        await PcLink.logout(widget.pc);
                        await PcLink.save(widget.others);
                        _load();
                      }
                      if (v.startsWith('pc:')) {
                        widget.onSwitch(widget.others.firstWhere((p) => p.host == v.substring(3)));
                      }
                    },
                    itemBuilder: (_) => [
                      for (final p in widget.others.where((p) => p.host != widget.pc.host))
                        PopupMenuItem(value: 'pc:${p.host}', child: Text('Switch to ${p.name}')),
                      if (widget.pc.user.isEmpty)
                        const PopupMenuItem(value: 'signin', child: Text('Sign in'))
                      else
                        PopupMenuItem(value: 'signout', child: Text('Sign out (${widget.pc.user})')),
                      const PopupMenuItem(value: 'prologin', child: Text('Activate Pro (owner sign-in)...')),
                      const PopupMenuItem(value: 'prologout', child: Text('Sign out Pro everywhere')),
                      const PopupMenuItem(value: 'remote', child: Text('Reach from outside...')),
                      const PopupMenuItem(value: 'add', child: Text('Pair another PC')),
                      const PopupMenuItem(value: 'unpair', child: Text('Remove this PC')),
                    ],
                  ),
                ],
                bottom: TabBar(
                  isScrollable: true,
                  tabAlignment: TabAlignment.start,
                  indicatorColor: Colors.white,
                  indicatorWeight: 3,
                  labelColor: Colors.white,
                  unselectedLabelColor: Colors.white70,
                  tabs: [
                    for (var i = 0; i < 6; i++)
                      Tab(
                        icon: Icon(secs?[i].icon ?? Icons.circle, size: 20),
                        text: secs?[i].title ??
                            const ['Home', 'Alerts', 'Devices', 'Internet & Usage', 'Security', 'Fix & Commands'][i],
                      ),
                  ],
                ),
              ),
              body: Column(children: [
                if (_err.isNotEmpty)
                  MaterialBanner(
                    content: Text(_err),
                    leading: const Icon(Icons.wifi_off),
                    actions: [TextButton(onPressed: _load, child: const Text('Retry'))],
                  ),
                // Standby mode: the main office PC is off/unreachable, so a backup agent PC is answering. The data
                // is live (not cached), but only scan + quarantine work here (Rakesh, 10 Dec: don't rely on the PC).
                if (s != null && s['_standby'] == true)
                  MaterialBanner(
                    backgroundColor: Colors.indigo.shade50,
                    leading: const Icon(Icons.backup, color: Colors.indigo),
                    // dark text: the theme's light text was unreadable on this light background (11 Dec)
                    content: const Text('Standby mode — your main office PC is off, so a backup PC is answering. '
                        'You can see everything and run scans / quarantine. Router changes and deep fixes need the '
                        'main PC back on.', style: TextStyle(color: Colors.black87)),
                    actions: [TextButton(onPressed: _load, child: const Text('Refresh'))],
                  ),
                // Showing the last data this phone saw because nothing is reachable right now (PC off, no
                // internet, or remote access not set up). Make it obvious so no one acts on stale numbers.
                if (s != null && s['_cached'] == true)
                  MaterialBanner(
                    backgroundColor: Colors.amber.shade100,
                    leading: const Icon(Icons.history, color: Colors.brown),
                    content: Text('Last-known data' +
                        (((s['_cached_at'] ?? '') as String).isNotEmpty ? ' from ${_ago(s['_cached_at'] as String)}' : '') +
                        ' - the office PC is not reachable now. Turn on remote access on the PC, or reconnect.',
                        // Rakesh's screenshot, 11 Dec: light text on this amber banner could not be read.
                        style: const TextStyle(color: Colors.black87)),
                    actions: [TextButton(onPressed: _load,
                        child: const Text('Try now', style: TextStyle(color: Colors.brown)))],
                  ),
                if (s != null && s['scanning'] == true) LinearProgressIndicator(color: col),
                Expanded(
                  child: secs == null
                      ? Center(
                          child: _err.isNotEmpty
                              ? const SizedBox.shrink()
                              : _slowConnect
                                  ? Padding(
                                      padding: const EdgeInsets.all(24),
                                      child: Column(mainAxisSize: MainAxisSize.min, children: [
                                        const CircularProgressIndicator(),
                                        const SizedBox(height: 16),
                                        const Text('Still connecting to the PC...', textAlign: TextAlign.center),
                                        const SizedBox(height: 6),
                                        const Text(
                                          'Make sure the PC is on, Network Doctor is open, and "Phone app link" '
                                          'is switched on. If you are away from the office, a remote address '
                                          '(Setup > Remote access on the PC) is needed.',
                                          textAlign: TextAlign.center,
                                          style: TextStyle(fontSize: 12, color: Colors.grey),
                                        ),
                                        const SizedBox(height: 12),
                                        FilledButton.icon(
                                          onPressed: () {
                                            _loading = false;   // clear any stuck in-flight guard
                                            setState(() => _slowConnect = false);
                                            _load();
                                          },
                                          icon: const Icon(Icons.refresh),
                                          label: const Text('Retry now'),
                                        ),
                                      ]),
                                    )
                                  : const CircularProgressIndicator(),
                        )
                      : TabBarView(children: [for (final sec in secs) SectionView(section: sec)]),
                ),
              ]),
            );
          },
        );
      }),
    );
  }

  Widget _devicesTab(Map<String, dynamic> s) {
    final devs = ((s['devices'] as List?) ?? const [])
        .map((e) => Device.fromPc(Map<String, dynamic>.from(e as Map)))
        .toList();
    return RefreshIndicator(
      onRefresh: _load,
      child: DeviceList(
        devices: devs,
        query: _query,
        header: Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: TextField(
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search name, IP, MAC, vendor', isDense: true),
            onChanged: (v) => setState(() => _query = v),
          ),
        ),
      ),
    );
  }
}

class _ProblemsTab extends StatelessWidget {
  const _ProblemsTab({required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final rca = Map<String, dynamic>.from((s['rca'] as Map?) ?? const {});
    final finds = ((rca['findings'] as List?) ?? const []).cast<Map>();
    final missing = ((rca['missing'] as List?) ?? const []).map((e) => e.toString()).toList();
    final issues = ((s['issues'] as List?) ?? const []).cast<Map>();
    final scan = s['scan'] as Map?;
    final fx = Map<String, dynamic>.from((s['fixer_summary'] as Map?) ?? const {});
    final signals = ((fx['signals'] as List?) ?? const []).cast<Map>();
    final fixer = ((fx['fixer'] as List?) ?? const []).cast<Map>();
    final recent = ((fx['fixer_recent'] as List?) ?? const []).cast<Map>();
    final falseSig = signals.where((x) => x['verdict'] == 'likely_false').toList();
    final realSig = signals.where((x) => x['verdict'] != 'likely_false').toList();
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Text('PC ${s['pc']} (${s['pc_ip']}) · network ${s['network']} · '
            '${scan == null ? 'no scan yet' : 'last scan ${scan['finished'] ?? scan['started'] ?? ''}'}',
            style: t.bodySmall),
        const SizedBox(height: 8),
        // Copy the diagnosis for Claude, like the desktop "Send to Claude" (Rakesh, 14 Dec: show diagnosis on mobile
        // and auto-copy for Claude). The desktop snapshot carries a ready-made bundle of the recurring problems the
        // app couldn't fix; here we just show it and copy it so IT can paste it to Claude from the phone.
        if ((s['claude_report'] as String?)?.trim().isNotEmpty ?? false)
          Card(
            color: const Color(0xFFFFF3E0),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Row(children: [
                  const Icon(Icons.auto_awesome, color: Color(0xFFB35C00)),
                  const SizedBox(width: 8),
                  Expanded(child: Text('Problems that need a permanent fix',
                      style: t.titleSmall?.copyWith(color: const Color(0xFFB35C00)))),
                ]),
                const SizedBox(height: 6),
                const Text('These recurring problems need a root-cause fix. Copy them and paste to Claude.'),
                const SizedBox(height: 8),
                Align(
                  alignment: Alignment.centerLeft,
                  child: FilledButton.icon(
                    icon: const Icon(Icons.copy),
                    label: const Text('Copy for Claude'),
                    onPressed: () async {
                      await Clipboard.setData(ClipboardData(text: (s['claude_report'] as String?) ?? ''));
                      if (context.mounted) {
                        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
                            content: Text('Copied. Open Claude and paste to get a permanent fix.')));
                      }
                    },
                  ),
                ),
              ]),
            ),
          ),
        // Fixer summary & appearance patterns across all PCs (Rakesh, 10 Dec: Root cause not even available on
        // mobile). Mirrors the desktop Root cause 'Fixer summary & patterns'.
        if (fx.isNotEmpty) ...[
          Text('Fixer summary & patterns', style: t.titleMedium),
          Card(
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Text(
                'Across ${fx['total_pcs'] ?? '?'} PCs:  ${fx['total_signals'] ?? 0} signals · '
                'fixer solved ${fx['solved'] ?? 0} · ${fx['open'] ?? 0} need a look · '
                '${fx['false'] ?? 0} look like false alarms',
                style: t.bodySmall),
            ),
          ),
          if (falseSig.isNotEmpty)
            Card(
              child: ExpansionTile(
                leading: const Icon(Icons.verified_user, color: Colors.grey),
                title: Text('${falseSig.length} likely FALSE alarm${falseSig.length == 1 ? '' : 's'}'),
                subtitle: const Text('same signal on many PCs — not real breaches'),
                childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                expandedCrossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final x in falseSig)
                    Text('• ${x['kind']}: ${x['item']} — on ${x['pc_count']} PCs, ${x['count']}×, '
                        '${x['first']}→${x['last']}'
                        '${(x['burst'] is num && (x['burst'] as num) > 1) ? '  (${x['burst']} in one minute)' : ''}',
                        style: t.bodySmall?.copyWith(color: Colors.grey)),
                ],
              ),
            ),
          for (final x in realSig)
            Card(
              child: ListTile(
                leading: Icon(x['verdict'] == 'genuine' ? Icons.gpp_bad : Icons.help_outline,
                    color: x['verdict'] == 'genuine' ? Colors.red.shade700 : Colors.orange.shade800),
                title: Text('${x['verdict'] == 'genuine' ? 'REAL' : 'CHECK'} · ${x['kind']}: ${x['item']}'),
                subtitle: Text('on ${x['pc_count']} PC(s), ${x['count']}×, ${x['first']}→${x['last']}'
                    '${(x['pcs'] is List && (x['pcs'] as List).isNotEmpty && (x['pc_count'] ?? 0) <= 6) ? '\nPCs: ${(x['pcs'] as List).join(', ')}' : ''}',
                    style: t.bodySmall),
                isThreeLine: true,
              ),
            ),
          if (fixer.isNotEmpty || recent.isNotEmpty)
            Card(
              child: ExpansionTile(
                leading: const Icon(Icons.auto_fix_high, color: Colors.indigo),
                title: const Text('Auto-fixer track record'),
                childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
                expandedCrossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  for (final r in fixer)
                    Text('• ${r['kind']}: tried ${r['tries']}, solved ${r['ok']}, undone ${r['undone']}, '
                        '${r['confidence']}% confidence', style: t.bodySmall),
                  if (recent.isNotEmpty) ...[
                    const SizedBox(height: 8),
                    Text('Recent auto-fixes', style: t.labelLarge),
                    for (final r in recent)
                      Text('• ${r['at']}  ${r['kind']}: ${r['title']} [${r['status']}]', style: t.bodySmall),
                  ],
                ],
              ),
            ),
          const SizedBox(height: 12),
        ],
        Text('Network root cause', style: t.titleMedium),
        if (finds.isEmpty)
          const Card(child: ListTile(leading: Icon(Icons.check_circle, color: Colors.green), title: Text('No problem pattern found so far'))),
        for (final f in finds)
          Card(
            child: ExpansionTile(
              leading: Icon(Icons.report, color: f['conf'] == 'High' ? Colors.red.shade700 : Colors.orange.shade800),
              title: Text('${f['title']}'),
              subtitle: Text('Confidence: ${f['conf']}'),
              childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('Evidence', style: t.labelLarge),
                for (final e in (f['evidence'] as List? ?? const [])) Text('• $e'),
                const SizedBox(height: 8),
                Text('What to do', style: t.labelLarge),
                for (final a in (f['actions'] as List? ?? const []))
                  Padding(padding: const EdgeInsets.only(top: 2), child: Text('→ $a', style: TextStyle(color: Colors.green.shade700))),
              ],
            ),
          ),
        if (missing.isNotEmpty)
          Card(
            color: Theme.of(context).colorScheme.surfaceContainerHighest,
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text('To make the analysis more complete', style: t.labelLarge),
                for (final m in missing) Text('• $m', style: t.bodySmall),
              ]),
            ),
          ),
        const SizedBox(height: 12),
        Text('Problems found by the scan', style: t.titleMedium),
        if (issues.isEmpty) const Card(child: ListTile(title: Text('No problems found by the last scan'))),
        for (final i in issues)
          Card(
            child: ExpansionTile(
              leading: Icon(Icons.circle, size: 14, color: sevColor(context, '${i['sev']}')),
              title: Text('${i['title']}'),
              subtitle: Text('${i['sev']}'.toUpperCase(), style: TextStyle(color: sevColor(context, '${i['sev']}'))),
              childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
              expandedCrossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text('${i['detail']}'),
                const SizedBox(height: 6),
                Text('Fix: ${i['fix']}', style: TextStyle(color: Colors.green.shade700)),
                for (final it in (i['items'] as List? ?? const []).take(30))
                  Text('• $it', style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
              ],
            ),
          ),
      ]),
    );
  }
}

class _MonitorTab extends StatelessWidget {
  const _MonitorTab({required this.s, required this.onRefresh});
  final Map<String, dynamic> s;
  final Future<void> Function() onRefresh;

  @override
  Widget build(BuildContext context) {
    final t = Theme.of(context).textTheme;
    final m = s['monitor'] as Map?;
    if (m == null) {
      return const Center(child: Text('The live monitor is not running on the PC.'));
    }
    final st = Map<String, dynamic>.from((m['status'] as Map?) ?? const {});
    final samples = ((m['samples'] as List?) ?? const []).cast<List>();
    final bcast = samples.map((x) => (x[1] as num?)?.toDouble()).toList();
    final ping = samples.map((x) => (x[2] as num?)?.toDouble()).toList();
    final t0 = samples.isNotEmpty ? (samples.first[0] as num).toDouble() : 0.0;
    final t1 = samples.isNotEmpty ? (samples.last[0] as num).toDouble() : 1.0;
    final markers = <double>[];
    final downs = Map<String, dynamic>.from((m['links_down'] as Map?) ?? const {});
    downs.forEach((iface, times) {
      for (final x in (times as List)) {
        final tt = (x as num).toDouble();
        if (tt >= t0 && t1 > t0) markers.add((tt - t0) / (t1 - t0));
      }
    });
    final talkers = ((m['talkers'] as List?) ?? const []).cast<Map>();
    final events = ((m['events'] as List?) ?? const []).cast<Map>();
    String n(dynamic v, [String unit = '']) => v == null ? '?' : '${(v as num).toStringAsFixed(0)}$unit';
    return RefreshIndicator(
      onRefresh: onRefresh,
      child: ListView(physics: const AlwaysScrollableScrollPhysics(), padding: const EdgeInsets.all(12), children: [
        Card(
          child: Padding(
            padding: const EdgeInsets.all(12),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('Right now: broadcasts ${n(st['bcast'], '/s')}  ·  router ${n(st['gw_avg'], ' ms')} avg, '
                  'loss ${n(st['gw_loss'], '%')}', style: t.titleSmall),
              const SizedBox(height: 4),
              Text('Traffic data: ${st['flows'] ?? '?'}', style: t.bodySmall),
              Text('Router log: ${st['syslog'] ?? '?'}', style: t.bodySmall),
              Text('Packet sniffer: ${st['sniffer'] ?? '?'}', style: t.bodySmall),
              const SizedBox(height: 8),
              LineChart(
                height: 150,
                markers: markers,
                series: [
                  ChartSeries('broadcasts', bcast, Colors.blue, unit: '/s'),
                  ChartSeries('router', ping, Colors.orange, unit: 'ms'),
                ],
              ),
              Text('Last 10 minutes · red lines = a router port went down', style: t.bodySmall),
            ]),
          ),
        ),
        const SizedBox(height: 8),
        Text('Top bandwidth users', style: t.titleMedium),
        if (talkers.isEmpty)
          const Card(child: ListTile(title: Text('No traffic data yet - see Setup on the PC'))),
        for (final x in talkers)
          Card(
            child: ListTile(
              dense: true,
              title: Text('${(x['name'] ?? '').toString().isEmpty ? x['ip'] : x['name']}'),
              subtitle: Text('${x['ip']}  ·  last 10 min ${fmtBytes(x['last10'] as num?)}'
                  '${'${x['site'] ?? ''}'.isEmpty ? '' : '\n${x['site']}'}'
                  '${'${x['app'] ?? ''}'.isEmpty ? '' : '  ·  ${x['app']}'}'
                  '${'${x['risk'] ?? ''}'.isEmpty ? '' : '\n⚠ ${x['risk']}'}'),
              trailing: Text('↓ ${fmtRate((x['down_bps'] as num?)?.toDouble())}\n↑ ${fmtRate((x['up_bps'] as num?)?.toDouble())}',
                  textAlign: TextAlign.right),
            ),
          ),
        const SizedBox(height: 8),
        Text('Events', style: t.titleMedium),
        for (final e in events.take(80))
          ListTile(
            dense: true,
            contentPadding: EdgeInsets.zero,
            leading: Text(hhmm(e['t'] as num), style: const TextStyle(fontFamily: 'monospace', fontSize: 12)),
            title: Text('${e['text']}', style: TextStyle(color: sevColor(context, '${e['sev']}'))),
            subtitle: Text('${e['src']}'),
          ),
      ]),
    );
  }
}
