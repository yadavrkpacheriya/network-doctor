/// Network Doctor - the app a company/child phone runs.
///
/// Zero-config: it installs with the office address and key already baked in, grants permission once, and is
/// never touched again. The home screen is deliberately compact - it shows only whether the agent is Live and
/// an update control; office details and on-phone controls sit behind the menu, and permission prompts appear
/// only while a permission is still needed.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'core/agent.dart';
import 'core/parental.dart';
import 'core/phone_data.dart';
import 'core/update.dart' as upd;
import 'screens/permissions.dart';

void main() => runApp(const AgentApp());

class AgentApp extends StatelessWidget {
  const AgentApp({super.key});
  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Network Doctor',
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
  bool _appUnlocked = false;
  bool _showPerms = false; // first-launch wizard; also shown whenever a critical permission is missing // the parent has entered the PIN this session (whole-app lock)
  bool _manualPerms = false; // true when the user opened the wizard themselves from the ⋮ menu; makes it NOT auto-fire the one-tap cascade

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
      unawaited(_agent?.currentFix() ?? Future.value()); // always send on resume, so opening always reports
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
    // First-launch gate: if any critical permission is missing (location/battery/notifications/admin, plus
    // OEM auto-start on Realme/Oppo/Xiaomi/Vivo), show the Permissions wizard before anything else, so the
    // user grants everything from one page instead of hunting through Settings (Rakesh, 23 Dec).
    if (await _needsPermissions()) {
      if (mounted) setState(() => _showPerms = true);
      return; // agent waits until the user finishes the wizard
    }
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
            _f(server, 'Office address', 'https://ndcloud.pacheriya.com'),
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
            const Text('Network Doctor', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18)),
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

  // Should the one-page wizard open on its own at launch? Rakesh, 23 Dec: "it should be only one time
  // process do not need to do it again and again after every update". So:
  //   - On the VERY FIRST launch (no 'perms_setup_done' flag in SharedPreferences), yes.
  //   - After the user has gone through it once, NEVER open it automatically again - even if a permission
  //     is missing (e.g. the user intentionally revoked something). They can still re-open it manually
  //     from the ⋮ menu → Permissions, and that manual open passes autoStart: false so the automatic
  //     cascade doesn't fire unasked.
  // The flag survives app updates (SharedPreferences is preserved), so bumping to 1.14.21, 1.14.22… does
  // NOT trigger the wizard again.
  Future<bool> _needsPermissions() async {
    try {
      final p = await SharedPreferences.getInstance();
      if (p.getBool('perms_setup_done') ?? false) return false; // already set up once; never auto-open again
    } catch (_) {}
    try { if (!(await PhoneData.ignoringBattery())) return true; } catch (_) {}
    try { if (!(await PhoneData.adminActive())) return true; } catch (_) {}
    return false;
  }

  @override
  Widget build(BuildContext context) {
    final s = _s;
    if (s == null) return const Scaffold(body: Center(child: CircularProgressIndicator()));
    if (_showPerms) {
      return PermissionsPage(
        // autoStart: only the automatic first-launch invocation (_showPerms set by _needsPermissions)
        // should cascade on its own. A manual re-open from the ⋮ menu passes autoStart: false and the
        // user picks which item they want to re-grant from the list. _manualPerms distinguishes the two.
        autoStart: !_manualPerms,
        onDone: () async {
          // Permanent flag so the wizard never auto-opens again at launch, even if a permission is later
          // revoked, even after any number of app updates (Rakesh, 23 Dec: one-time setup only).
          try {
            final p = await SharedPreferences.getInstance();
            await p.setBool('perms_setup_done', true);
          } catch (_) {}
          setState(() { _showPerms = false; _manualPerms = false; });
          if (_agent != null) {
            await _agent!.start();
            if (_agent!.needsBattery) await _agent!.enableBatterySaverExempt();
            unawaited(_agent!.currentFix());
          }
        },
      );
    }
    // Whole-app PIN lock: once the parent sets a PIN, the child cannot open the agent to change the office
    // address, stop reporting, or touch the controls (Rakesh, 20 Dec). Monitoring keeps running in the
    // background regardless - this only locks the screen.
    if ((_agent?.hasPin ?? false) && !_appUnlocked) return _appLockGate();
    final live = s.running;
    return Scaffold(
      appBar: AppBar(
        title: const Text('Network Doctor'),
        actions: [
          PopupMenuButton<String>(
            onSelected: (v) {
              if (v == 'details') _edit();
              if (v == 'controls') _openLocalControls();
              if (v == 'check') _checkNow();
              if (v == 'perms') setState(() { _showPerms = true; _manualPerms = true; });
            },
            itemBuilder: (_) => const [
              PopupMenuItem(value: 'check', child: Text('Check location now')),
              PopupMenuItem(value: 'controls', child: Text('Controls on this phone')),
              PopupMenuItem(value: 'perms', child: Text('Set up permissions')),
              PopupMenuItem(value: 'details', child: Text('Office details')),
            ],
          ),
        ],
      ),
      body: ListView(padding: const EdgeInsets.all(16), children: [
        // 1) Live or not - the one thing that matters at a glance.
        Card(
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 22, horizontal: 18),
            child: Row(children: [
              Icon(live ? Icons.check_circle : Icons.pause_circle_filled,
                  size: 46, color: live ? Colors.green : Colors.grey),
              const SizedBox(width: 16),
              Expanded(
                child: Column(crossAxisAlignment: CrossAxisAlignment.start, children: [
                  Text(live ? 'Live' : 'Not live',
                      style: TextStyle(
                          fontSize: 24,
                          fontWeight: FontWeight.bold,
                          color: live ? Colors.green.shade700 : Colors.grey.shade700)),
                  const SizedBox(height: 2),
                  Text(_status, style: const TextStyle(color: Colors.black54)),
                ]),
              ),
            ]),
          ),
        ),
        const SizedBox(height: 14),
        // One-tap permission prompts: shown ONLY when something is actually needed, hidden otherwise.
        ..._permissionCards(),
        // 2) Start / Stop.
        FilledButton.icon(
          onPressed: !s.paired
              ? null
              : () async {
                  if (live) {
                    await _agent?.stop();
                  } else {
                    await _agent?.start();
                  }
                  setState(() {});
                },
          icon: Icon(live ? Icons.stop : Icons.play_arrow),
          label: Text(live ? 'Stop' : 'Start'),
          style: FilledButton.styleFrom(minimumSize: const Size.fromHeight(50)),
        ),
        const SizedBox(height: 18),
        // 3) Update.
        Card(
          child: ListTile(
            leading: const Icon(Icons.system_update),
            title: const Text('App updates'),
            subtitle: const Text('Updates itself automatically every day'),
            trailing: TextButton(onPressed: _checkUpdate, child: const Text('Check')),
          ),
        ),
      ]),
    );
  }

  // The one-tap permission prompts, each shown only while that permission is still pending.
  List<Widget> _permissionCards() {
    Widget tap(IconData ic, String title, VoidCallback on) => Card(
          color: const Color(0xFFFFF4E5),
          child: ListTile(
            leading: Icon(ic, color: Colors.orange),
            title: Text(title),
            trailing: FilledButton(onPressed: on, child: const Text('Allow')),
          ),
        );
    final cards = <Widget>[];
    if (_agent?.needsScreenConsent ?? false) {
      cards.add(tap(Icons.screenshot_monitor, 'Allow screen check',
          () async { await _agent?.enableScreenCheck(); setState(() {}); }));
    }
    if (_agent?.needsBattery ?? false) {
      cards.add(tap(Icons.battery_alert, 'Allow it to keep running',
          () async { await _agent?.enableBatterySaverExempt(); setState(() {}); }));
    }
    if (_agent?.needsAdmin ?? false) {
      cards.add(tap(Icons.lock_outline, 'Allow uninstall lock',
          () async { await _agent?.enableUninstallLock(); setState(() {}); }));
    }
    if (cards.isNotEmpty) cards.add(const SizedBox(height: 14));
    return cards;
  }
}
