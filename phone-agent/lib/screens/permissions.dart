/// A single-page permissions wizard. Shown on first launch (and any time a required permission has been
/// revoked). Every needed permission is listed with its live status and a one-tap Allow button that either
/// shows Android's standard runtime dialog or deep-links to the exact settings screen (including the
/// OEM-specific kill switches on Realme/Oppo/Xiaomi/Vivo/OneHuawei/Huawei - the ones that make Network
/// Doctor silently stop working in the background). No hunting through 6 Settings menus.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:geolocator/geolocator.dart';
import 'package:permission_handler/permission_handler.dart' as ph;

import '../core/phone_data.dart';

enum _Status { granted, missing, unknown }

class _Req {
  _Req(this.title, this.why, this.grant, this.check, {this.critical = false});
  final String title;
  final String why;
  final Future<void> Function(_PermissionsPageState s) grant;
  final Future<_Status> Function() check;
  final bool critical;
  _Status status = _Status.unknown;
}

class PermissionsPage extends StatefulWidget {
  const PermissionsPage({super.key, required this.onDone});
  final VoidCallback onDone;

  @override
  State<PermissionsPage> createState() => _PermissionsPageState();
}

class _PermissionsPageState extends State<PermissionsPage> with WidgetsBindingObserver {
  static const _ch = MethodChannel('nd_agent/phone');
  String _oem = 'other';
  late List<_Req> _reqs;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _reqs = _buildList();
    _refresh();
    _detectOem();
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Back from a Settings page → re-check every status so the UI reflects what's been granted.
    if (state == AppLifecycleState.resumed) _refresh();
  }

  Future<void> _detectOem() async {
    try {
      final o = await _ch.invokeMethod<String>('oem');
      if (mounted) setState(() { _oem = o ?? 'other'; _reqs = _buildList(); });
      await _refresh();
    } catch (_) {}
  }

  Future<void> _refresh() async {
    for (final r in _reqs) {
      try { r.status = await r.check(); } catch (_) { r.status = _Status.unknown; }
    }
    if (mounted) setState(() {});
  }

  int get _remainingCritical => _reqs.where((r) => r.critical && r.status != _Status.granted).length;
  int get _remainingAll => _reqs.where((r) => r.status != _Status.granted).length;

  List<_Req> _buildList() {
    final oemLabel = _oem == 'other' ? '' : _oem[0].toUpperCase() + _oem.substring(1);
    return [
      _Req('Location — allow all the time',
          'To know where the phone is and show it on the map, even when the screen is off.',
          (s) async {
            // Foreground first, then background. Geolocator handles the OS dialogs in the right order.
            await Geolocator.requestPermission();
            await ph.Permission.locationAlways.request();
          },
          () async {
            final p = await Geolocator.checkPermission();
            if (p == LocationPermission.always) return _Status.granted;
            if (p == LocationPermission.whileInUse) return _Status.missing;
            return _Status.missing;
          },
          critical: true),
      _Req('Notifications',
          'To play the remote alarm/siren alert and show messages you send to the phone.',
          (s) async { await ph.Permission.notification.request(); },
          () async => (await ph.Permission.notification.isGranted) ? _Status.granted : _Status.missing,
          critical: true),
      _Req('Ignore battery optimization',
          'Keeps the agent alive in the background so it can receive Lock/Ring/Locate commands anytime.',
          (s) async { await PhoneData.requestIgnoreBattery(); },
          () async => (await PhoneData.ignoringBattery()) ? _Status.granted : _Status.missing,
          critical: true),
      _Req('Usage access',
          'Shows which apps the child used and for how long (needed for screen-time and per-app limits).',
          (s) async { await _ch.invokeMethod('openUsageAccess'); },
          () async {
            try {
              final ok = await _ch.invokeMethod<bool>('hasUsageAccess');
              return (ok == true) ? _Status.granted : _Status.missing;
            } catch (_) { return _Status.unknown; }
          }),
      _Req('Device admin (uninstall lock + remote lock/wipe)',
          'Lets the admin phone lock, wipe or protect this phone against uninstall if it is lost or stolen.',
          (s) async { await PhoneData.requestAdmin(); },
          () async => (await PhoneData.adminActive()) ? _Status.granted : _Status.missing,
          critical: true),
      _Req('Call log access',
          'Reads who called, when, and for how long (number + duration ONLY — never the audio).',
          (s) async { await ph.Permission.phone.request(); },
          () async => (await ph.Permission.phone.isGranted) ? _Status.granted : _Status.missing),
      _Req('SMS access',
          'Reads who sent/received a text and when (number + time ONLY — never the message contents).',
          (s) async { await ph.Permission.sms.request(); },
          () async => (await ph.Permission.sms.isGranted) ? _Status.granted : _Status.missing),
      _Req('Display over other apps',
          'Lets the agent show emergency alerts on top of games/videos and resist being hidden.',
          (s) async { await _ch.invokeMethod('openOverlaySettings'); },
          () async {
            try {
              final ok = await _ch.invokeMethod<bool>('hasOverlay');
              return (ok == true) ? _Status.granted : _Status.missing;
            } catch (_) { return _Status.unknown; }
          }),
      if (_oem != 'other' && _oem != 'samsung')
        _Req('$oemLabel auto-start',
            'CRITICAL on $oemLabel: without this toggle, $oemLabel\'s power manager kills the agent minutes after the screen locks. Enable the Network Doctor switch on the next screen.',
            (s) async { await _ch.invokeMethod('openOemAutoStart'); },
            () async => _Status.unknown, // no API to read the toggle; user confirms after opening
            critical: true),
      if (_oem == 'realme' || _oem == 'oppo' || _oem == 'xiaomi')
        _Req('$oemLabel battery manager',
            'Also required on $oemLabel: set Network Doctor to "No restrictions" in the battery manager.',
            (s) async { await _ch.invokeMethod('openOemBattery'); },
            () async => _Status.unknown),
    ];
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: const Text('Set up permissions'),
        actions: [
          TextButton(
            onPressed: _remainingCritical == 0 ? widget.onDone : null,
            child: Text(_remainingCritical == 0 ? 'Done' : '$_remainingCritical left',
                style: TextStyle(color: _remainingCritical == 0 ? Colors.green : Colors.orange)),
          )
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(14),
        children: [
          Card(
            color: _remainingCritical == 0 ? const Color(0xFFDCFCE7) : const Color(0xFFFFF4E5),
            child: Padding(
              padding: const EdgeInsets.all(14),
              child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                Text(
                    _remainingCritical == 0
                        ? 'All critical permissions are set. You can tap Done.'
                        : '$_remainingCritical critical permission(s) still needed for Network Doctor to work.',
                    style: const TextStyle(fontWeight: FontWeight.bold)),
                const SizedBox(height: 4),
                const Text('Tap Allow on each item below. Each opens the exact Android setting - no searching required.',
                    style: TextStyle(fontSize: 12, color: Colors.black54)),
              ]),
            ),
          ),
          const SizedBox(height: 10),
          for (final r in _reqs) _tile(r),
          const SizedBox(height: 12),
          OutlinedButton.icon(
              onPressed: _refresh, icon: const Icon(Icons.refresh), label: const Text('Re-check all')),
        ],
      ),
    );
  }

  Widget _tile(_Req r) {
    final Color color;
    final IconData icon;
    final String label;
    switch (r.status) {
      case _Status.granted: color = Colors.green; icon = Icons.check_circle; label = 'Granted'; break;
      case _Status.missing: color = Colors.orange; icon = Icons.error_outline; label = 'Allow'; break;
      case _Status.unknown: color = Colors.blueGrey; icon = Icons.help_outline; label = 'Open'; break;
    }
    return Card(
      child: ListTile(
        leading: Icon(icon, color: color),
        title: Row(children: [
          Expanded(child: Text(r.title, style: const TextStyle(fontWeight: FontWeight.w600))),
          if (r.critical) Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
              decoration: BoxDecoration(color: Colors.red.shade50, borderRadius: BorderRadius.circular(4)),
              child: const Text('REQUIRED', style: TextStyle(fontSize: 10, color: Colors.red))),
        ]),
        subtitle: Text(r.why, style: const TextStyle(fontSize: 12)),
        trailing: r.status == _Status.granted
            ? const Icon(Icons.done, color: Colors.green)
            : FilledButton(
                onPressed: () async { await r.grant(this); await Future.delayed(const Duration(milliseconds: 400)); await _refresh(); },
                child: Text(label)),
      ),
    );
  }
}
