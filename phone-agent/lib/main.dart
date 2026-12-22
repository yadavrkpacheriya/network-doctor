/// Network Doctor Agent - the app a company phone runs.
///
/// Deliberately plain: a staff member opens it once, the IT PC's address and key go in (or are scanned from
/// the office app), permission is granted, and it is never touched again. Everything it reports is listed on
/// this one screen, because a monitoring app that hides what it sends is the kind staff learn to uninstall.
library;

import 'dart:async';

import 'package:flutter/material.dart';

import 'core/agent.dart';
import 'core/geo.dart';
import 'core/parental.dart';
import 'core/update.dart' as upd;

void main() => runApp(const AgentApp());

class AgentApp extends StatelessWidget {
  const AgentApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Network Doctor Agent',
        theme: ThemeData(colorSchemeSeed: const Color(0xFF1D4ED8), useMaterial3: true),
        home: const HomePage(),
      );
}

class HomePage extends StatefulWidget {
  const HomePage({super.key});
  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> with WidgetsBindingObserver {
  AgentSettings? _s;
  Agent? _agent;
  String _status = 'Loading...';
  Fix? _where;
  bool _appUnlocked = false; // the parent has entered the PIN this session (whole-app lock)

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _load();
    // Request permissions + start AFTER the first frame is drawn, so Android actually shows the
    // location/battery dialogs (a request fired during init is silently dropped - the cause of
    // "it never asked for permissions after install").
    WidgetsBinding.instance.addPostFrameCallback((_) => _autoStart());
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    // Re-lock when the app leaves the foreground, so a child can't reopen an already-unlocked session.
    if (state == AppLifecycleState.paused || state == AppLifecycleState.inactive) {
      if (mounted && _appUnlocked) setState(() => _appUnlocked = false);
    }
    // On return to the app, re-check the one-tap permissions so granted cards clear, and send a fresh report
    // so simply opening the app always reports at least once (Rakesh, 22 Dec).
    if (state == AppLifecycleState.resumed) {
      _agent?.refreshPermissionStates().then((_) {
        if (mounted) setState(() {});
      });
      if (_s?.paired ?? false) unawaited(_agent?.currentFix() ?? Future.value());
    }
  }

  Future<void> _load() async {
    final s = await AgentSettings.load();
    final a = Agent(s)..onStatus = (m) => mounted ? setState(() => _status = m) : null;
    setState(() {
      _s = s;
      _agent = a;
      _status = s.paired ? (s.running ? 'Starting...' : 'Set up. Not running.') : 'Not set up yet.';
    });
  }

  // Runs after the first frame (see initState). Prompts for the permissions the agent needs - with
  // the UI up so the dialogs appear - then starts reporting. Also always checks for a newer build,
  // even if permissions are still pending, so future fixes can land on their own.
  Future<void> _autoStart() async {
    for (var i = 0; i < 30 && _agent == null; i++) {
      await Future.delayed(const Duration(milliseconds: 100));
    }
    final a = _agent;
    final s = _s;
    if (a == null || s == null) return;
    unawaited(upd.autoUpdate(agentVersion)); // self-update regardless of permission state
    if (!s.paired) return;
    await a.start(); // requests "Allow all the time" location + starts the foreground service
    if (a.needsBattery) await a.enableBatterySaverExempt(); // then the battery-optimisation exemption
    unawaited(a.currentFix()); // force a report on open, so opening the app always sends at least once
    if (mounted) setState(() {});
  }

  Future<void> _edit() async {
    final s = _s!;
    final server = TextEditingController(text: s.serverUrl);
    final lan = TextEditingController(text: s.lanUrl);
    final key = TextEditingController(text: s.reportKey);
    final device = TextEditingController(text: s.deviceId);
    final owner = TextEditingController(text: s.owner);
    final dept = TextEditingController(text: s.dept);
    final ok = await showDialog<bool>(
      context: context,
      builder: (c) => AlertDialog(
        title: const Text('Office details'),
        content: SingleChildScrollView(
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            _f(server, 'Office address', 'https://nd.pacheriya.com'),
            _f(lan, 'Office Wi-Fi address (optional)', 'http://192.168.0.70:8787 - works with no internet'),
            _f(key, 'Report key', 'from Network Doctor on the IT PC'),
            _f(device, 'Phone name', 'Sales phone 1'),
            _f(owner, 'Used by', 'name'),
            _f(dept, 'Department', 'Sales'),
          ]),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Save')),
        ],
      ),
    );
    if (ok != true) return;
    s
      ..serverUrl = server.text
      ..lanUrl = lan.text
      ..reportKey = key.text
      ..deviceId = device.text
      ..owner = owner.text
      ..dept = dept.text;
    await s.save();
    setState(() => _status = s.paired ? 'Set up. Press Start.' : 'Address, key and phone name are all needed.');
  }

  Widget _f(TextEditingController c, String label, String hint) => Padding(
        padding: const EdgeInsets.only(bottom: 8),
        child: TextField(
            controller: c,
            decoration: InputDecoration(labelText: label, hintText: hint, border: const OutlineInputBorder())),
      );

  Future<void> _checkNow() async {
    setState(() => _status = 'Looking for a fix...');
    final f = await _agent?.currentFix();
    setState(() {
      _where = f;
      _status = f == null ? 'No location yet - is permission set to "Allow all the time"?' : 'Location updated.';
    });
    if (f != null) await _agent?.flush();
  }

  Future<void> _checkUpdate() async {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Checking for update...')));
    final r = await upd.manualUpdate(agentVersion);
    if (!mounted) return;
    final msg = r == 'none'
        ? 'You are on the latest version.'
        : r == 'fail'
            ? "Couldn't reach GitHub - try again on a better connection."
            : 'Installing update $r...';
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  // PIN-gate, then open the on-phone controls. These work with NO office network at all - for a home or
  // child phone the parent sets limits here, and the agent enforces them fully offline.
  Future<void> _openLocalControls() async {
    final a = _agent;
    if (a == null) return;
    if (!a.hasPin) {
      final pin = await _askPin('Set a parent PIN',
          'Create a PIN. It locks this whole app so only you can open it and change settings.');
      if (pin == null || pin.length < 4) {
        if (pin != null && mounted) {
          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('PIN must be at least 4 digits')));
        }
        return;
      }
      await a.setParentPin(pin);
      _appUnlocked = true; // the parent who just set it is in
    } else if (!_appUnlocked) {
      final pin = await _askPin('Enter parent PIN', 'Enter your PIN to change the controls on this phone.');
      if (pin == null) return;
      if (!a.checkPin(pin)) {
        if (mounted) ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Wrong PIN')));
        return;
      }
    }
    await _editLocalPolicy();
  }

  Widget _appLockGate() {
    final ctl = TextEditingController();
    Future<void> tryUnlock() async {
      if (_agent?.checkPin(ctl.text.trim()) ?? false) {
        setState(() => _appUnlocked = true);
      } else if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Wrong PIN')));
      }
    }

    return Scaffold(
      body: Center(
        child: Padding(
          padding: const EdgeInsets.all(28),
          child: Column(mainAxisAlignment: MainAxisAlignment.center, children: [
            const Icon(Icons.lock, size: 56, color: Colors.indigo),
            const SizedBox(height: 16),
            const Text('Network Doctor Agent', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
            const SizedBox(height: 6),
            const Text('Locked. Enter the parent PIN to open settings.',
                textAlign: TextAlign.center, style: TextStyle(color: Colors.black54)),
            const SizedBox(height: 16),
            TextField(
              controller: ctl,
              autofocus: true,
              obscureText: true,
              keyboardType: TextInputType.number,
              textAlign: TextAlign.center,
              decoration: const InputDecoration(labelText: 'Parent PIN', border: OutlineInputBorder()),
              onSubmitted: (_) => tryUnlock(),
            ),
            const SizedBox(height: 12),
            FilledButton.icon(onPressed: tryUnlock, icon: const Icon(Icons.lock_open), label: const Text('Unlock')),
            const SizedBox(height: 20),
            const Text('Monitoring and controls keep running while this is locked.',
                textAlign: TextAlign.center, style: TextStyle(fontSize: 11, color: Colors.black38)),
          ]),
        ),
      ),
    );
  }

  Future<String?> _askPin(String title, String blurb) {
    final ctl = TextEditingController();
    return showDialog<String>(
      context: context,
      builder: (c) => AlertDialog(
        title: Text(title),
        content: Column(mainAxisSize: MainAxisSize.min, children: [
          Text(blurb, style: const TextStyle(fontSize: 13)),
          const SizedBox(height: 10),
          TextField(
              controller: ctl,
              autofocus: true,
              obscureText: true,
              keyboardType: TextInputType.number,
              decoration: const InputDecoration(labelText: 'PIN')),
        ]),
        actions: [
          TextButton(onPressed: () => Navigator.pop(c), child: const Text('Cancel')),
          FilledButton(onPressed: () => Navigator.pop(c, ctl.text.trim()), child: const Text('OK')),
        ],
      ),
    );
  }

  Future<void> _editLocalPolicy() async {
    final a = _agent!;
    final p = a.localPolicy;
    bool enabled = p.enabled, safe = p.safeContent, shots = p.screenshots, lock = p.lockUninstall;
    double daily = p.dailyLimitMin.toDouble().clamp(0, 600);
    int bedStart = p.bedtimeStartHour, bedEnd = p.bedtimeEndHour;
    final saved = await showDialog<bool>(
      context: context,
      builder: (c) => StatefulBuilder(builder: (c, setD) {
        Widget hour(String label, int v, void Function(int) on) => Row(children: [
              Expanded(child: Text(label)),
              DropdownButton<int>(
                  value: v,
                  items: [
                    const DropdownMenuItem(value: -1, child: Text('off')),
                    for (var h = 0; h < 24; h++)
                      DropdownMenuItem(value: h, child: Text('${h.toString().padLeft(2, '0')}:00')),
                  ],
                  onChanged: (x) => setD(() => on(x ?? -1))),
            ]);
        return AlertDialog(
          title: const Text('Controls on this phone'),
          content: SingleChildScrollView(
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Controls on'),
                  value: enabled,
                  onChanged: (v) => setD(() => enabled = v)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Safe content (block adult, safe search)'),
                  value: safe,
                  onChanged: (v) => setD(() => safe = v)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Screen check (every minute, in use)'),
                  value: shots,
                  onChanged: (v) => setD(() => shots = v)),
              SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('Stop uninstall (device admin)'),
                  value: lock,
                  onChanged: (v) => setD(() => lock = v)),
              Row(children: [
                const Expanded(child: Text('Daily screen limit')),
                Text(daily < 1 ? 'off' : '${daily.round()} min'),
              ]),
              Slider(min: 0, max: 600, divisions: 40, value: daily, onChanged: (v) => setD(() => daily = v)),
              hour('Bedtime from', bedStart, (x) => bedStart = x),
              hour('Bedtime to', bedEnd, (x) => bedEnd = x),
            ]),
          ),
          actions: [
            TextButton(onPressed: () => Navigator.pop(c, false), child: const Text('Cancel')),
            FilledButton(onPressed: () => Navigator.pop(c, true), child: const Text('Save')),
          ],
        );
      }),
    );
    if (saved != true) return;
    await a.setLocalPolicy(Policy(
      enabled: enabled,
      safeContent: safe,
      screenshots: shots,
      shotEveryMin: p.shotEveryMin < 1 ? 1 : p.shotEveryMin,
      lockUninstall: lock,
      dailyLimitMin: daily.round(),
      bedtimeStartHour: bedStart,
      bedtimeEndHour: bedEnd,
      perAppLimitMin: p.perAppLimitMin,
      blocked: p.blocked,
      allowDuringBedtime: p.allowDuringBedtime,
    ));
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(content: Text('Saved - active on this phone now')));
      setState(() {});
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    if (s == null) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    // Whole-app PIN lock: once the parent sets a PIN, the child cannot open the agent to change the office
    // address, stop reporting, or touch the controls (Rakesh, 20 Dec). Monitoring keeps running in the
    // background regardless - this only locks the screen.
    if ((_agent?.hasPin ?? false) && !_appUnlocked) return _appLockGate();
    final w = _where;
    return Scaffold(
      appBar: AppBar(title: const Text('Network Doctor Agent')),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        Card(
          child: ListTile(
            leading: Icon(s.running ? Icons.location_on : Icons.location_off,
                color: s.running ? Colors.green : Colors.grey),
            title: Text(s.running ? 'Reporting to the office' : 'Not reporting'),
            subtitle: Text(_status),
          ),
        ),
        const SizedBox(height: 8),
        Card(
          child: Column(children: [
            ListTile(
                title: const Text('Office address'),
                subtitle: Text(s.serverUrl.isEmpty ? 'not set' : s.serverUrl)),
            ListTile(title: const Text('This phone'), subtitle: Text(s.deviceId.isEmpty ? 'not set' : s.deviceId)),
            ListTile(
                title: const Text('Used by'),
                subtitle: Text([s.owner, s.dept].where((x) => x.isNotEmpty).join(' - '))),
            Align(
              alignment: Alignment.centerRight,
              child: Padding(
                padding: const EdgeInsets.all(8),
                child: TextButton.icon(
                    onPressed: _edit, icon: const Icon(Icons.edit), label: const Text('Change')),
              ),
            ),
          ]),
        ),
        const SizedBox(height: 8),
        if (w != null)
          Card(
            child: ListTile(
              leading: const Icon(Icons.place),
              title: Text(w.site.isEmpty ? 'Away from every office site' : 'At ${w.site}'),
              subtitle: Text('${w.lat.toStringAsFixed(5)}, ${w.lon.toStringAsFixed(5)}  '
                  '(±${w.accuracyM.round()} m)   battery ${w.battery}%'),
            ),
          ),
        const SizedBox(height: 8),
        if ((_agent?.needsScreenConsent ?? false))
          Card(
            color: const Color(0xFFFFF4E5),
            child: ListTile(
              leading: const Icon(Icons.screenshot_monitor, color: Colors.orange),
              title: const Text('Screen check needs one tap'),
              subtitle: const Text('The office asked for periodic screen checks on this phone. Tap to allow '
                  'it once - you will not be asked again (until the phone restarts).'),
              trailing: FilledButton(
                  onPressed: () async {
                    await _agent?.enableScreenCheck();
                    setState(() {});
                  },
                  child: const Text('Allow')),
            ),
          ),
        if ((_agent?.needsBattery ?? false))
          Card(
            color: const Color(0xFFFFF4E5),
            child: ListTile(
              leading: const Icon(Icons.battery_alert, color: Colors.orange),
              title: const Text('Keep running needs one tap'),
              subtitle: const Text('Let the agent run without battery optimisation so monitoring and controls '
                  'do not stop in the background. Tap, then choose "Allow".'),
              trailing: FilledButton(
                  onPressed: () async {
                    await _agent?.enableBatterySaverExempt();
                    setState(() {});
                  },
                  child: const Text('Allow')),
            ),
          ),
        if ((_agent?.needsAdmin ?? false))
          Card(
            color: const Color(0xFFFFF4E5),
            child: ListTile(
              leading: const Icon(Icons.lock_outline, color: Colors.orange),
              title: const Text('Uninstall lock needs one tap'),
              subtitle: const Text('The office asked that this app not be removable from this phone. Tap to turn '
                  'on device admin once - after that, uninstalling is blocked until it is turned off again.'),
              trailing: FilledButton(
                  onPressed: () async {
                    await _agent?.enableUninstallLock();
                    setState(() {});
                  },
                  child: const Text('Allow')),
            ),
          ),
        Row(children: [
          Expanded(
            child: FilledButton.icon(
              onPressed: !s.paired
                  ? null
                  : () async {
                      if (s.running) {
                        await _agent?.stop();
                      } else {
                        await _agent?.start();
                      }
                      setState(() {});
                    },
              icon: Icon(s.running ? Icons.stop : Icons.play_arrow),
              label: Text(s.running ? 'Stop' : 'Start'),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: OutlinedButton.icon(
                onPressed: s.paired ? _checkNow : null,
                icon: const Icon(Icons.my_location),
                label: const Text('Check now')),
          ),
        ]),
        const SizedBox(height: 10),
        OutlinedButton.icon(
          onPressed: _openLocalControls,
          icon: const Icon(Icons.shield_moon),
          label: const Text('Controls on this phone (works offline)'),
        ),
        const SizedBox(height: 4),
        Row(children: [
          const Expanded(
            child: Text('Updates itself automatically (checks daily).',
                style: TextStyle(fontSize: 12, color: Colors.black54)),
          ),
          TextButton(onPressed: _checkUpdate, child: const Text('Check now')),
        ]),
        const SizedBox(height: 16),
        const Card(
          child: Padding(
            padding: EdgeInsets.all(14),
            child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
              Text('What this phone sends', style: TextStyle(fontWeight: FontWeight.bold)),
              SizedBox(height: 6),
              Text('• Where the phone is, when it moves - and which office / branch / client site that is.\n'
                  '• Battery level, so a phone about to die is not mistaken for one switched off.\n'
                  '• How long each app is used and how much data it uses (time on WhatsApp, Instagram, '
                  'YouTube and the rest).\n'
                  '• Call and SMS records: the number, in or out, the time and how long - a log that a call '
                  'or text happened.\n'
                  '• The phone name, the person and the department it was given to.\n\n'
                  'It does NOT read the words of your messages or WhatsApp/Instagram chats, does NOT record '
                  'calls, and does NOT see your photos or your screen. Nothing is sent while it is stopped, '
                  'and everything waits on the phone until it can reach the office.'),
            ]),
          ),
        ),
      ]),
    );
  }
}
