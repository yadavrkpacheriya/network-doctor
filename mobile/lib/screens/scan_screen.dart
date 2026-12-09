import 'dart:io';

import 'package:flutter/material.dart';
import 'package:network_info_plus/network_info_plus.dart';
import 'package:permission_handler/permission_handler.dart';

import '../net/known_devices.dart';
import '../net/model.dart';
import '../net/probe.dart';
import '../net/scanner.dart';
import '../net/speedtest.dart';
import '../net/telemetry.dart';
import '../net/wifi_security.dart';
import 'common.dart';

/// "This network": the phone scans the Wi-Fi it is connected to, entirely on its own - no pairing or
/// connection to the office PC needed. The advanced option for checking an unfamiliar network (home,
/// a client's office, a hotel, a café) before trusting it with anything, including a Wi-Fi safety
/// check (is this network even password-protected?).
class ScanScreen extends StatefulWidget {
  const ScanScreen({super.key});

  @override
  State<ScanScreen> createState() => _ScanScreenState();
}

class _ScanScreenState extends State<ScanScreen>
    with AutomaticKeepAliveClientMixin, WidgetsBindingObserver {
  String? _ip, _gw, _mask;
  String _error = '';
  Scanner? _scanner;
  double _pct = 0;
  String _progress = '';
  ScanResult? _result;
  int _newCount = 0;
  String _query = '';
  WifiSecurity? _security;
  final List<double?> _gwPing = [];
  late final Ticker _gwTicker = Ticker(const Duration(seconds: 2), _pingGateway);

  SpeedTest? _speed;
  double _mbps = 0;
  double _upMbps = 0;
  bool _upPhase = false; // true while the upload half of the test is running
  bool _speedRunning = false;
  String _speedErr = '';
  final List<double?> _speedHist = [];
  final List<double?> _upHist = [];

  @override
  bool get wantKeepAlive => true;

  double get _speedPeak =>
      _speedHist.isEmpty ? 0 : _speedHist.whereType<double>().fold(0.0, (a, b) => a > b ? a : b);

  /// An honest read of a finished Wi-Fi speed test: is a low number the Wi-Fi hop or the internet line? A phone
  /// on Wi-Fi rarely gets the full wired plan - distance, 2.4GHz and congestion cap it - so a result well under a
  /// typical plan usually means Wi-Fi, and the real test is a WIRED PC. We can't know the plan, so we guide, not
  /// accuse. (Rakesh, 27 Nov: 50/16 on a 100 Mbps plan over Wi-Fi.)
  String _speedVerdict() {
    final d = _mbps;
    if (d >= 80) return 'Good speed on Wi-Fi. The line and Wi-Fi are both fine here.';
    if (d >= 40) {
      return 'This is a normal Wi-Fi speed for a phone - usually the Wi-Fi hop, not the line. To check the line '
          'itself, run a speed test on a PC plugged in by cable; if that is also low, it is the internet plan.';
    }
    return 'Low for a phone. Most likely weak Wi-Fi (move closer to the router, or use the 5 GHz Wi-Fi name). '
        'Test a cabled PC too - if that is full speed, the line is fine and only the Wi-Fi needs work.';
  }

  bool _bg = false; // app is in the background: stop pinging and don't record that gap as "lost"

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _readWifi();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _gwTicker.stop();
    _scanner?.cancel();
    _speed?.cancel();
    super.dispose();
  }

  // When the app is minimised the OS suspends the network, so the router ping times out every time and the chart
  // filled with a red "lost" line that is really just "we weren't watching" (Rakesh, 29 Nov). Fix: stop the
  // monitor while backgrounded and resume clean when the app comes back, so loss% reflects only live monitoring.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _bg = false;
      if (_gw != null) {
        _gwPing.clear();      // drop stale samples so loss% restarts from live data, not the paused gap
        _gwTicker.start();
      }
    } else if (state == AppLifecycleState.paused || state == AppLifecycleState.hidden) {
      _bg = true;
      _gwTicker.stop();       // no pinging while suspended -> no false "disconnected" red line
    }
  }

  /// Live download-speed test. Works on Wi-Fi or mobile data (unlike the device scan).
  Future<void> _runSpeed() async {
    if (_speedRunning) {
      _speed?.cancel();
      return;
    }
    final s = SpeedTest();
    setState(() {
      _speed = s;
      _speedRunning = true;
      _upPhase = false;
      _mbps = 0;
      _upMbps = 0;
      _speedErr = '';
      _speedHist.clear();
      _upHist.clear();
    });
    Telemetry.instance.note('speed_test');
    final result = await s.downloadMbps(onProgress: (m, sec) {
      if (mounted) {
        setState(() {
          _mbps = m;
          _speedHist.add(m);
          if (_speedHist.length > 60) _speedHist.removeAt(0);
        });
      }
    });
    if (!mounted) return;
    setState(() => _mbps = result);
    // Upload half - skip only if the user cancelled or there's no internet at all (download got nothing AND no
    // other host answered). Upload matters for cloud backups, sending files and video calls, so it's worth it.
    double up = 0;
    if (!s.cancelled && !(result <= 0 && !s.otherHostReachable)) {
      setState(() => _upPhase = true);
      up = await s.uploadMbps(onProgress: (m, sec) {
        if (mounted) {
          setState(() {
            _upMbps = m;
            _upHist.add(m);
            if (_upHist.length > 60) _upHist.removeAt(0);
          });
        }
      });
    }
    if (!mounted) return;
    setState(() {
      _speedRunning = false;
      _upPhase = false;
      _speed = null;
      _mbps = result;
      _upMbps = up;
      if (result <= 0) {
        _speedErr = s.otherHostReachable
            ? 'Could not reach any of the ${SpeedTest.serverCount} speed-test servers tried, but another site answered fine - '
                'this network does have internet, it may just be blocking or slow to those specific '
                'servers right now. Try again.'
            : 'Could not measure - this network may have no internet.';
      }
    });
  }

  Future<void> _readWifi() async {
    // Android won't return the Wi-Fi gateway/IP/SSID until location (or NEARBY_WIFI_DEVICES on 13+) is granted.
    // Ask once here; without it the scan, router and tools screens all come back empty (Rakesh, 9 Dec).
    await ensureWifiPermission();
    final info = NetworkInfo();
    String? ip, gw, mask;
    try {
      ip = await info.getWifiIP();
      gw = await info.getWifiGatewayIP();
      mask = await info.getWifiSubmask();
    } catch (_) {}
    if (ip == null || ip.isEmpty) {
      try {
        for (final ni in await NetworkInterface.list(type: InternetAddressType.IPv4)) {
          for (final a in ni.addresses) {
            if (a.address.startsWith('192.168.') || a.address.startsWith('10.') || a.address.startsWith('172.')) {
              ip ??= a.address;
            }
          }
        }
      } catch (_) {}
    }
    if (gw == null || gw.isEmpty || gw == '0.0.0.0') {
      gw = ip == null ? null : '${ip.substring(0, ip.lastIndexOf('.'))}.1';
    }
    setState(() {
      _ip = ip;
      _gw = gw;
      _mask = mask;
      _error = ip == null ? 'Not connected to Wi-Fi. Connect to the office Wi-Fi and pull down to retry.' : '';
    });
    if (ip != null) {
      _gwTicker.start();
      WifiSecurityCheck.check().then((s) {
        if (mounted) setState(() => _security = s);
      });
    } else {
      setState(() => _security = null);
    }
  }

  Future<void> _pingGateway() async {
    final gw = _gw;
    if (gw == null || !mounted || _bg) return;
    final ms = await tcpPing(gw, const [80, 443, 53, 8291, 22], timeout: const Duration(milliseconds: 1200));
    if (!mounted || _bg) return;   // app went to background mid-ping: don't record this as a loss
    setState(() {
      _gwPing.add(ms?.toDouble());
      if (_gwPing.length > 60) _gwPing.removeAt(0);
    });
  }

  Future<void> _scan() async {
    final ip = _ip;
    if (ip == null) return _readWifi();
    Telemetry.instance.note('scan_this_network');
    final s = Scanner();
    setState(() {
      _scanner = s;
      _pct = 0;
      _newCount = 0;
      _progress = 'Starting...';
    });
    try {
      final r = await s.run(
        myIp: ip,
        gateway: _gw,
        prefix: maskToPrefix(_mask),
        onProgress: (p, t) {
          if (mounted) {
            setState(() {
              _pct = p;
              _progress = t;
            });
          }
        },
      );
      _newCount = await KnownDevices.markAndRemember(r.network, r.devices);
      if (mounted) setState(() => _result = r);
    } on ScanCancelled {
      // stopped by the user
    } catch (e) {
      if (mounted) setState(() => _error = 'Scan failed: $e');
    } finally {
      if (mounted) setState(() => _scanner = null);
    }
  }

  void _showSecurityInfo(BuildContext context, WifiSecurity s) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Row(children: [Icon(s.icon, color: s.color(ctx)), const SizedBox(width: 8), Text(s.label)]),
        content: Text(s.advice),
        actions: [TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('OK'))],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    super.build(context);
    final r = _result;
    final scanning = _scanner != null;
    final ok = _gwPing.whereType<double>().toList();
    final loss = _gwPing.isEmpty ? 0 : 100 * (_gwPing.length - ok.length) / _gwPing.length;
    final header = Column(children: [
      Card(
        margin: const EdgeInsets.fromLTRB(12, 8, 12, 4),
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              const Icon(Icons.wifi),
              const SizedBox(width: 8),
              Expanded(child: Text(_ip == null ? 'Wi-Fi: not connected' : 'This phone $_ip   ·   router $_gw')),
            ]),
            if (_security != null) ...[
              const SizedBox(height: 6),
              InkWell(
                onTap: () => _showSecurityInfo(context, _security!),
                child: Row(children: [
                  Icon(_security!.icon, size: 18, color: _security!.color(context)),
                  const SizedBox(width: 6),
                  Expanded(
                      child: Text(_security!.label,
                          style: TextStyle(color: _security!.color(context), fontWeight: FontWeight.w600))),
                  Icon(Icons.info_outline, size: 16, color: Colors.grey.shade600),
                ]),
              ),
            ],
            if (_gwPing.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(ok.isEmpty
                  ? (isCgnatAddress(_ip)
                      ? 'Router not answering - this looks like a mobile/4G Wi-Fi hotspot, which usually '
                        'keeps connected devices from seeing each other on purpose, not a fault.'
                      : 'Router not answering')
                  : 'Router: ${ok.last.toStringAsFixed(0)} ms now, avg ${(ok.reduce((a, b) => a + b) / ok.length).toStringAsFixed(0)} ms, '
                      'lost ${loss.toStringAsFixed(0)}%'),
              LineChart(height: 60, series: [ChartSeries('router', _gwPing, Colors.orange, unit: 'ms')]),
            ],
            if (_error.isNotEmpty) Padding(
              padding: const EdgeInsets.only(top: 6),
              child: Text(_error, style: TextStyle(color: Colors.red.shade700)),
            ),
          ]),
        ),
      ),
      Card(
        margin: const EdgeInsets.fromLTRB(12, 4, 12, 4),
        child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
            Row(children: [
              Icon(Icons.speed, color: _mbps > 0 && !_speedRunning ? Colors.green.shade700 : null),
              const SizedBox(width: 8),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(
                    _speedRunning
                        ? (_upPhase
                            ? 'Testing upload...  now ${_upMbps.toStringAsFixed(1)} Mbps'
                            : 'Testing download...  now ${_mbps.toStringAsFixed(1)} Mbps  ·  peak ${_speedPeak.toStringAsFixed(1)} Mbps')
                        : (_mbps > 0
                            ? 'Download  ${_mbps.toStringAsFixed(1)} Mbps'
                                '${_upMbps > 0 ? '   ·   Upload  ${_upMbps.toStringAsFixed(1)} Mbps' : ''}'
                            : 'Internet speed'),
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  if (_speedErr.isNotEmpty)
                    Text(_speedErr, style: TextStyle(color: Colors.red.shade700, fontSize: 12))
                  else if (!_speedRunning && _mbps > 0)
                    Text(_speedVerdict(), style: Theme.of(context).textTheme.bodySmall)
                  else if (!_speedRunning && _mbps == 0)
                    Text('Live download speed - works on Wi-Fi or mobile data',
                        style: Theme.of(context).textTheme.bodySmall),
                ]),
              ),
              FilledButton.tonal(
                onPressed: _runSpeed,
                child: Text(_speedRunning ? 'Stop' : 'Test'),
              ),
            ]),
            if (_speedHist.isNotEmpty) ...[
              const SizedBox(height: 6),
              LineChart(height: 70, series: [
                ChartSeries('download', _speedHist, Colors.blue, unit: 'Mbps'),
                if (_upHist.isNotEmpty) ChartSeries('upload', _upHist, Colors.orange, unit: 'Mbps'),
              ]),
            ],
          ]),
        ),
      ),
      if (scanning)
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 6),
          child: Column(children: [LinearProgressIndicator(value: _pct), const SizedBox(height: 4), Text(_progress)]),
        ),
      if (r != null && !scanning)
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 6, 16, 0),
          child: Text(
            isCgnatAddress(_ip) && r.devices.length <= 1
                ? '${r.devices.length} devices on ${r.network}  ·  scan took ${r.seconds} s  ·  this address '
                    '(100.64-127.x) is typical of a mobile/4G hotspot, which isolates devices from each other - '
                    'that is why only the router shows up here, not a scan problem'
                : '${r.devices.length} devices on ${r.network}  ·  scan took ${r.seconds} s',
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ),
      if (r != null && _newCount > 0)
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 8, 12, 0),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: Colors.green.withValues(alpha: 0.12),
              borderRadius: BorderRadius.circular(8),
              border: Border.all(color: Colors.green.shade600),
            ),
            child: Row(children: [
              Icon(Icons.fiber_new, color: Colors.green.shade700),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  '$_newCount new device${_newCount == 1 ? '' : 's'} since the last scan - shown first, marked NEW',
                  style: TextStyle(color: Colors.green.shade800, fontWeight: FontWeight.w600),
                ),
              ),
              TextButton(
                onPressed: () async {
                  await KnownDevices.reset(r.network, r.devices);
                  if (mounted) setState(() => _newCount = 0);
                },
                child: const Text('Mark all known'),
              ),
            ]),
          ),
        ),
      if (r != null)
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 6, 12, 0),
          child: TextField(
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search name, IP, service', isDense: true),
            onChanged: (v) => setState(() => _query = v),
          ),
        ),
      if (r == null && !scanning)
        Padding(
          padding: const EdgeInsets.all(24),
          child: Text(
            'The advanced option for any network - no connection to your office PC needed, so this works away '
            'from the office too (home, a client\'s site, a hotel). Scan finds the devices on this Wi-Fi, sorts '
            'them into categories and lets you ping them or open them in the browser.\n\nPhones cannot see MAC '
            'addresses or other devices\' traffic. For the complete picture (IP conflicts, loops, bandwidth per '
            'device) pair with the Network Doctor PC app in the "Office PC" tab.',
            style: Theme.of(context).textTheme.bodyMedium,
          ),
        ),
    ]);
    return Scaffold(
      appBar: AppBar(title: const Text('This network')),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: scanning ? () => _scanner?.cancel() : _scan,
        icon: Icon(scanning ? Icons.stop : Icons.radar),
        label: Text(scanning ? 'Stop' : (r == null ? 'Scan' : 'Scan again')),
      ),
      body: RefreshIndicator(
        onRefresh: _readWifi,
        child: DeviceList(
            devices: r?.devices ?? const <Device>[], query: _query, header: header, showEmpty: r != null),
      ),
    );
  }
}
